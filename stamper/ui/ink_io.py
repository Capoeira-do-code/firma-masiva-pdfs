"""Lectura del fondo y guardado de la tinta de la mesa de firma."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageOps
from PySide6.QtCore import QObject, QRunnable, Qt, Signal
from PySide6.QtGui import QImage

from ..core.errors import (
    CorruptPdfError,
    ImageLoadError,
    PageOutOfRangeError,
    PdfOpenError,
    StamperError,
)
from ..core.images import to_png_bytes
from ..core.pdf_engine import PDFEngine
from ..services.signature_import import Signature
from ..services.stamp_library import Stamp, StampLibrary
from .i18n import error_text, tr
from .workers import PreviewTask, rendered_to_image

_SIDE = 3200
_MAX_IMAGE_PIXELS = 32_000_000
_MAX_IMAGE_BYTES = 128 * 1024 * 1024
_FORMATS = ("PNG", "JPEG", "WEBP", "BMP", "TIFF", "GIF")


def _check_page(index: int, count: int) -> None:
    if not 0 <= index < count:
        raise PageOutOfRangeError(tr("No se ha podido dibujar la página: {0}",
                                     tr("Página {0} de {1}", index + 1, count)))


def _pdf_background(source: Path, index: int) -> tuple[QImage, int]:
    engine = PDFEngine()
    # Medir y dibujar solo la página elegida, sin recorrer el PDF ni reabrirlo.
    with engine.open(source) as doc:
        if not doc.is_pdf:
            raise CorruptPdfError()
        count = doc.page_count
        _check_page(index, count)
        page = doc[index]
        side = max(page.rect.width, page.rect.height)
        if side <= 0:
            raise PdfOpenError()
        rendered = engine._render(page, _SIDE / side)
    image = rendered_to_image(rendered)
    # El motor impone una escala mínima para planos de gran formato.
    if max(image.width(), image.height()) > _SIDE:
        image = image.scaled(_SIDE, _SIDE, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    return image, count


def _image_background(source: Path, index: int) -> tuple[QImage, int]:
    # Algunos decodificadores, como WebP, leen todo el archivo al abrirlo.
    if source.stat().st_size > _MAX_IMAGE_BYTES:
        raise ImageLoadError()
    with Image.open(source, formats=_FORMATS) as raw:
        count = raw.n_frames if raw.format == "TIFF" else 1
        _check_page(index, count)
        if index:
            raw.seek(index)
        # JPEG puede decodificar a resolución reducida antes de reservar el mapa.
        if raw.format == "JPEG" and max(raw.size) > _SIDE:
            scale = _SIDE / max(raw.size)
            raw.draft(raw.mode, (max(1, int(raw.width * scale)),
                                 max(1, int(raw.height * scale))))
        if raw.width * raw.height > _MAX_IMAGE_PIXELS:
            raise ImageLoadError()
        raw.thumbnail((_SIDE, _SIDE), Image.Resampling.LANCZOS)
        ImageOps.exif_transpose(raw, in_place=True)
        rgba = raw.convert("RGBA")
    image = QImage(rgba.tobytes(), rgba.width, rgba.height, rgba.width * 4,
                   QImage.Format.Format_RGBA8888).copy()
    return image, count


class _BackgroundSignals(QObject):
    finished = Signal(int, QImage, int)  # token, fondo, número de páginas
    failed = Signal(int, str)


class InkBackgroundTask(PreviewTask):
    """Se ejecuta en pdf_pool. Las páginas se numeran desde cero."""

    def __init__(self, source: Path, page_index: int = 0, token: int = 0) -> None:
        super().__init__()
        self.signals = _BackgroundSignals()
        self._source = Path(source)
        self._page_index = page_index
        self._token = token

    def run(self) -> None:
        if self.cancelled.is_set():
            return
        pdf = self._source.suffix.lower() in {".pdf", ".acrodata"}
        try:
            if not self._source.is_file():
                raise FileNotFoundError(self._source)
            load = _pdf_background if pdf else _image_background
            image, count = load(self._source, self._page_index)
            if image.isNull():
                raise MemoryError()
        except StamperError as exc:
            message = error_text(exc)
        except Exception:  # noqa: BLE001 - Todo fallo del decodificador debe liberar el diálogo.
            message = error_text(PdfOpenError() if pdf else ImageLoadError())
        else:
            if not self.cancelled.is_set():
                self.signals.finished.emit(self._token, image, count)
            return
        if not self.cancelled.is_set():
            self.signals.failed.emit(self._token, message)


def save_ink(library: StampLibrary, image: QImage, name: str, *,
             ink: dict | None = None, source: Stamp | None = None) -> Stamp:
    """Guarda el recorte del lienzo con su alfa, sin metadatos de la referencia."""
    if image.isNull() or not image.hasAlphaChannel():
        raise ImageLoadError()
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    pixels = Image.frombuffer("RGBA", (rgba.width(), rgba.height()), rgba.constBits(),
                              "raw", "RGBA", rgba.bytesPerLine(), 1)
    if not pixels.getbbox():
        raise ImageLoadError()
    name = name.strip() or tr("Firma o sello")
    signature = Signature(Path(f"{name}.png"), "", None, pixels.width, pixels.height,
                          to_png_bytes(pixels), b"")
    # Un archivo dañado no debe sustituir el resultado recién dibujado.
    destination = library.folder / signature.filename
    if destination.exists() and (destination.stat().st_size != len(signature.png)
                                 or destination.read_bytes() != signature.png):
        raise OSError(signature.filename)
    return library.add_drawing(name, signature, ink=ink, source=source)


class _SaveSignals(QObject):
    finished = Signal(object)  # Stamp
    failed = Signal(str)


class InkSaveTask(QRunnable):
    """El diálogo conserva los trazos hasta recibir la confirmación de escritura."""

    def __init__(self, library: StampLibrary, image: QImage, name: str, *,
                 ink: dict | None = None, source: Stamp | None = None) -> None:
        super().__init__()
        self.signals = _SaveSignals()
        self._library = library
        self._image = QImage(image)
        self._name = name
        self._ink = ink
        self._source = source

    def run(self) -> None:
        try:
            stamp = save_ink(self._library, self._image, self._name,
                             ink=self._ink, source=self._source)
        except StamperError as exc:
            self.signals.failed.emit(error_text(exc))
        except Exception:  # noqa: BLE001 - El diálogo debe conservar los trazos y permitir reintentar.
            self.signals.failed.emit(tr("No se ha podido escribir el archivo."))
        else:
            self.signals.finished.emit(stamp)
