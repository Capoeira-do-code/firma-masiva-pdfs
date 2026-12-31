"""Trabajo en segundo plano: renderizado, lectura de metadatos y proceso del lote.

Los trabajos de MuPDF comparten una cola de un solo hilo. Las vistas previas
tienen prioridad sobre los bloques de metadatos. La búsqueda de archivos y
las descargas usan otra cola para no retener el visor.

Las tareas de renderizado llevan un *token* creciente. Cuando el usuario mueve
el zoom varias veces seguidas llegan varios resultados, y la vista solo acepta
el del token más alto: así nunca se pinta una imagen vieja encima de la nueva.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Sequence

from PIL import Image
from PySide6.QtCore import QObject, QRunnable, Signal
from PySide6.QtGui import QImage

from .i18n import error_text, tr
from ..core.batch import BatchProcessor, BatchReport, ItemResult
from ..core.errors import StamperError
from ..core.images import remove_white_background
from ..core.models import Element, ImageElement, OutputConfig
from ..core.pages import MissingPagePolicy
from ..core.pdf_engine import DocumentInfo, PDFEngine, RenderedPage
from ..core.variables import VariableContext
from ..services.updater import GitHubUpdater, UpdateError, UpdateInfo


# ---------------------------------------------------------------------------
# Utilidades de conversión
# ---------------------------------------------------------------------------
def rendered_to_image(page: RenderedPage, *, alpha: bool = False) -> QImage:
    """Convierte el mapa de píxeles de PyMuPDF en una ``QImage`` propia.

    Se llama a ``copy()`` porque ``QImage`` no duplica el buffer recibido: sin
    la copia, la imagen apuntaría a memoria que PyMuPDF puede liberar en
    cualquier momento y el resultado serían píxeles corruptos o un cierre
    inesperado.
    """
    fmt = QImage.Format.Format_RGBA8888 if alpha else QImage.Format.Format_RGB888
    image = QImage(page.samples, page.width, page.height, page.stride, fmt)
    return image.copy()


# ---------------------------------------------------------------------------
# Renderizado de páginas
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class RenderResult:
    token: int
    image: QImage
    scale: float
    page_index: int
    source: Path
    geometry: object          # PageGeometry
    stamped: bool = False


class _RenderSignals(QObject):
    finished = Signal(object)      # RenderResult
    failed = Signal(int, str)      # token, mensaje


class PreviewTask(QRunnable):
    """Permite omitir una vista obsoleta sin retirar objetos del pool de Qt."""

    def __init__(self) -> None:
        super().__init__()
        self.cancelled = threading.Event()


class RenderTask(PreviewTask):
    """Rasteriza una página, con o sin los sellos aplicados."""

    def __init__(self, engine: PDFEngine, source: Path, page_index: int,
                 scale: float, token: int, *,
                 elements: Sequence[Element] | None = None,
                 missing_page_policy: MissingPagePolicy = MissingPagePolicy.SKIP_DOCUMENT,
                 context: VariableContext | None = None) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self.signals = _RenderSignals()
        self._engine = engine
        self._source = Path(source)
        self._page_index = page_index
        self._scale = scale
        self._token = token
        self._elements = list(elements or [])
        self._policy = missing_page_policy
        self._context = context

    def run(self) -> None:          # se ejecuta en un hilo del pool
        try:
            if self.cancelled.is_set():
                return
            if self._elements:
                page = self._engine.render_stamped_page(
                    self._source, self._page_index, self._elements, self._scale,
                    missing_page_policy=self._policy, context=self._context)
            else:
                page = self._engine.render_page(self._source, self._page_index,
                                                self._scale)
            result = RenderResult(
                token=self._token,
                image=rendered_to_image(page),
                scale=page.scale,
                page_index=self._page_index,
                source=self._source,
                geometry=page.geometry,
                stamped=bool(self._elements),
            )
            self.signals.finished.emit(result)
        except StamperError as exc:
            self.signals.failed.emit(self._token, error_text(exc))
        except Exception as exc:        # una vista rota no debe cerrar la app
            self.signals.failed.emit(self._token,
                                     tr("No se ha podido dibujar la página: {0}", exc))


class _ElementPreviewSignals(QObject):
    finished = Signal(str, object, object)  # id, tarea, QImage o None


class ImagePreviewTask(PreviewTask):
    """Decodifica una sola copia para el inspector y el lienzo, sin tocar QtWidgets."""

    def __init__(self, element: ImageElement) -> None:
        super().__init__()
        self.signals = _ElementPreviewSignals()
        self._element = element.copy()
        self.size = (0, 0)

    def run(self) -> None:
        if self.cancelled.is_set():
            return
        try:
            with Image.open(self._element.image_path) as source:
                self.size = source.size
                source.thumbnail((1600, 1600))
                rgba = remove_white_background(
                    source.convert("RGBA"), self._element.white_removal)
                image = QImage(rgba.tobytes(), rgba.width, rgba.height,
                               rgba.width * 4, QImage.Format.Format_RGBA8888).copy()
        except Exception:
            image = None
        self.signals.finished.emit(self._element.id, self, image)


class TextPreviewTask(PreviewTask):
    """Rasteriza un sello de texto para dibujarlo en el lienzo.

    El texto se pinta con el mismo motor que lo escribirá en el PDF, de modo que
    la tipografía del editor y la del resultado no pueden separarse.
    """

    def __init__(self, engine: PDFEngine, element, dpi: float,
                 context: VariableContext | None = None) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self.signals = _ElementPreviewSignals()
        self._engine = engine
        self._element = element
        self._dpi = dpi
        self._context = context

    def run(self) -> None:
        try:
            if self.cancelled.is_set():
                return
            page = self._engine.render_text_preview(self._element, self._dpi,
                                                    self._context)
            image = rendered_to_image(page, alpha=True)
        except Exception:
            image = None
        self.signals.finished.emit(self._element.id, self, image)


# ---------------------------------------------------------------------------
# Lectura de metadatos
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class MetadataResult:
    source: Path
    info: DocumentInfo | None
    error: str | None = None


class _MetadataSignals(QObject):
    batch_ready = Signal(object, list)     # list[MetadataResult]


class MetadataTask(QRunnable):
    """Lee el número de páginas y el tamaño de un grupo de PDFs.

    Se procesan por grupos en lugar de uno por uno porque al soltar 1000
    archivos el coste de crear 1000 tareas y 1000 señales se nota más que la
    lectura en si.
    """

    def __init__(self, engine: PDFEngine, sources: Sequence[Path],
                 cancelled: threading.Event) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self.signals = _MetadataSignals()
        self._cancelled = cancelled
        self._engine = engine
        self._sources = [Path(p) for p in sources]

    def run(self) -> None:
        results: list[MetadataResult] = []
        for source in self._sources:
            if self._cancelled.is_set():
                return
            try:
                results.append(MetadataResult(source, self._engine.inspect(source)))
            except StamperError as exc:
                results.append(MetadataResult(source, None, error_text(exc)))
            except Exception as exc:
                results.append(MetadataResult(source, None,
                                              f"{type(exc).__name__}: {exc}"))
        self.signals.batch_ready.emit(self._cancelled, results)


# ---------------------------------------------------------------------------
# Descubrimiento de PDFs en carpetas
# ---------------------------------------------------------------------------
class _PdfDiscoverySignals(QObject):
    batch = Signal(str, list)                 # trabajo, list[Path]
    progress = Signal(str, int, int)          # trabajo, PDFs, carpetas
    finished = Signal(str, int, int, int, bool)  # + errores, cancelado
    failed = Signal(str, str)                 # trabajo, mensaje


class PdfDiscoveryTask(QRunnable):
    """Busca PDFs y los entrega por lotes mientras continúa el recorrido."""

    BATCH_SIZE = 32
    PROGRESS_INTERVAL = 0.20

    def __init__(self, engine: PDFEngine, paths: Sequence[str | Path], *,
                 recursive: bool = True) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self.signals = _PdfDiscoverySignals()
        self.job_id = uuid.uuid4().hex
        self._engine = engine
        self._paths = [Path(path) for path in paths]
        self._recursive = bool(recursive)
        self._cancelled = threading.Event()

    def cancel(self) -> None:
        self._cancelled.set()

    def run(self) -> None:
        found_count = 0
        folder_count = 0
        error_count = 0
        batch: list[Path] = []
        last_progress = 0.0

        def emit_progress(*, force: bool = False) -> None:
            nonlocal last_progress
            now = time.monotonic()
            if force or now - last_progress >= self.PROGRESS_INTERVAL:
                self.signals.progress.emit(
                    self.job_id, found_count, folder_count)
                last_progress = now

        def on_directory(_path: Path) -> None:
            nonlocal folder_count
            folder_count += 1
            emit_progress()

        def on_error(_path: Path, _error: OSError) -> None:
            nonlocal error_count
            error_count += 1

        try:
            for path in self._engine.iter_collect_pdfs(
                    self._paths, recursive=self._recursive,
                    on_directory=on_directory, on_error=on_error,
                    should_stop=self._cancelled.is_set):
                if self._cancelled.is_set():
                    break
                batch.append(path)
                found_count += 1
                if len(batch) >= self.BATCH_SIZE:
                    self.signals.batch.emit(self.job_id, batch)
                    batch = []
                    emit_progress()
        except Exception as exc:
            self.signals.failed.emit(self.job_id,
                tr("No se ha podido revisar la carpeta: {0}", exc))
            return
        if batch and not self._cancelled.is_set():
            self.signals.batch.emit(self.job_id, batch)
        emit_progress(force=True)
        self.signals.finished.emit(
            self.job_id, found_count, folder_count, error_count,
            self._cancelled.is_set())


# ---------------------------------------------------------------------------
# Importación de firmas y actualizaciones
# ---------------------------------------------------------------------------
class _TaskSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)


class SignatureTask(QRunnable):
    """Lectura de firmas y escritura de las copias fuera del hilo de la ventana."""

    def __init__(self, operation: Callable[[], object]) -> None:
        super().__init__()
        self.operation = operation
        self.signals = _TaskSignals()

    def run(self) -> None:
        try:
            result = self.operation()
        except FileExistsError:
            self.signals.failed.emit(tr("Ese archivo ya existe. Elige otro nombre."))
        except Exception:
            self.signals.failed.emit(tr("No se pudo completar la operación. Revisa los permisos de la carpeta."))
        else:
            self.signals.finished.emit(result)


class UpdateCheckTask(QRunnable):
    """Consulta GitHub sin retrasar el arranque de la ventana."""

    def __init__(self, updater: GitHubUpdater) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self.signals = _TaskSignals()
        self._updater = updater

    def run(self) -> None:
        try:
            result = self._updater.check()
        except UpdateError as exc:
            self.signals.failed.emit(str(exc))
        except Exception as exc:
            self.signals.failed.emit(
                tr("No se ha podido comprobar la actualización: {0}", exc))
        else:
            self.signals.finished.emit(result)


class UpdateDownloadTask(QRunnable):
    """Descarga, verifica y extrae una release en segundo plano."""

    def __init__(self, updater: GitHubUpdater, info: UpdateInfo) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self.signals = _TaskSignals()
        self._updater = updater
        self._info = info

    def run(self) -> None:
        try:
            result = self._updater.download_and_prepare(self._info)
        except UpdateError as exc:
            self.signals.failed.emit(str(exc))
        except Exception as exc:
            self.signals.failed.emit(
                tr("No se ha podido preparar la actualización: {0}", exc))
        else:
            self.signals.finished.emit(result)


# ---------------------------------------------------------------------------
# Proceso del lote
# ---------------------------------------------------------------------------
class _BatchSignals(QObject):
    progress = Signal(object)
    item_done = Signal(object)
    completed = Signal(object)
    failed = Signal(str)


class BatchWorker(QRunnable):
    """Ejecuta ``BatchProcessor`` fuera del hilo de la interfaz.

    La cancelación es cooperativa: se marca una bandera y el procesador la
    consulta entre documentos, de modo que el archivo que se está escribiendo
    termina de escribirse bien en lugar de quedarse a medias.
    """

    def __init__(self, engine: PDFEngine, elements: Sequence[Element],
                 output: OutputConfig, sources: Sequence[Path], *,
                 missing_page_policy: MissingPagePolicy = MissingPagePolicy.SKIP_DOCUMENT,
                 elements_by_source: Mapping[Path, Sequence[Element]] | None = None,
                 log=None) -> None:
        super().__init__()
        self.signals = _BatchSignals()
        self._engine = engine
        self._elements = [e.copy() for e in elements]
        self._output = output.copy()
        self._sources = [Path(p) for p in sources]
        self._elements_by_source = {
            Path(source): [element.copy() for element in source_elements]
            for source, source_elements in (elements_by_source or {}).items()
        }
        self._policy = missing_page_policy
        self._log = log
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def run(self) -> None:
        def on_log(result: ItemResult) -> None:
            if self._log is not None:
                self._log.item(result)

        processor = BatchProcessor(
            self._engine, self._elements, self._output,
            missing_page_policy=self._policy,
            on_progress=self.signals.progress.emit,
            on_item=self.signals.item_done.emit,
            should_cancel=lambda: self._cancelled,
            on_log=on_log if self._log is not None else None,
            elements_by_source=self._elements_by_source,
        )
        try:
            problems = processor.validate(self._sources)
            if problems:
                self.signals.failed.emit(problems[0])
                return
            report: BatchReport = processor.run(self._sources)
            if self._log is not None:
                self._log.batch_finished(report)
            self.signals.completed.emit(report)
        except StamperError as exc:
            self.signals.failed.emit(error_text(exc))
        except Exception as exc:
            self.signals.failed.emit(tr("Error inesperado al procesar: {0}: {1}", type(exc).__name__, exc))
