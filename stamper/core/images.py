"""Preparación de las imágenes de sello, con Pillow y con cache.

Dos caminos deliberadamente distintos:

*Camino sin perdidas.* Si el sello no necesita ningún tratamiento (opacidad
100 %, sin eliminar fondo y con un giro múltiplo de 90 grados) se entregan los
bytes del archivo original tal cual. PyMuPDF los incrusta sin recodificar, así
que la perdida de calidad es exactamente cero.

*Camino con tratamiento.* Solo cuando hace falta (opacidad, fondo blanco o giro
libre) se pasa por Pillow y se codifica en PNG. Sigue siendo sin perdidas como
formato, y la única operación que remuestrea es el giro libre.

Ambos resultados se guardan en una cache acotada porque en un lote de 500
documentos el mismo sello se prepara 500 veces y no tiene sentido repetir el
trabajo.
"""

from __future__ import annotations

import hashlib
import io
import math
import os
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from threading import RLock

from PIL import Image, ImageChops

from .errors import ImageLoadError
from .models import WhiteRemoval

# Pillow protege contra "decompression bombs"; un escaneo A3 a 1200 ppp es
# legítimo y supera el límite por defecto, así que lo subimos de forma acotada.
Image.MAX_IMAGE_PIXELS = 300_000_000

SUPPORTED_SUFFIXES: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"})

# Formatos que PyMuPDF incrusta sin tocar cuando no hay que procesar nada.
PASSTHROUGH_SUFFIXES: frozenset[str] = frozenset({".png", ".jpg", ".jpeg"})

# Resolución máxima útil de un sello. Por encima de 600 ppp en el tamaño final
# no hay ganancia visible ni impresa, y si un coste importante en tamaño de
# archivo multiplicado por cada PDF del lote.
DEFAULT_MAX_DPI = 600.0

# Cuánto puede pasarse una imagen del límite de resolución antes de que valga la
# pena reducirla. Es generoso porque reducir obliga a recodificar y, en firmas
# con transparencia, el resultado suele pesar más que el original.
PASSTHROUGH_SLACK = 2.5


def is_supported_image(path: str | os.PathLike[str]) -> bool:
    return Path(path).suffix.lower() in SUPPORTED_SUFFIXES


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------
class _BoundedCache:
    """LRU sencilla y segura entre hilos, acotada por número de entradas y bytes."""

    def __init__(self, max_items: int = 24, max_bytes: int = 96 * 1024 * 1024) -> None:
        self._data: OrderedDict[tuple, tuple[object, int]] = OrderedDict()
        self._max_items = max_items
        self._max_bytes = max_bytes
        self._bytes = 0
        self._lock = RLock()

    def get(self, key: tuple):
        with self._lock:
            hit = self._data.get(key)
            if hit is None:
                return None
            self._data.move_to_end(key)
            return hit[0]

    def put(self, key: tuple, value: object, size: int) -> None:
        with self._lock:
            if key in self._data:
                self._bytes -= self._data[key][1]
                del self._data[key]
            self._data[key] = (value, size)
            self._bytes += size
            while self._data and (len(self._data) > self._max_items
                                  or self._bytes > self._max_bytes):
                _, (_, dropped) = self._data.popitem(last=False)
                self._bytes -= dropped

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self._bytes = 0


_source_cache = _BoundedCache(max_items=12, max_bytes=64 * 1024 * 1024)
_prepared_cache = _BoundedCache(max_items=48, max_bytes=64 * 1024 * 1024)


def clear_caches() -> None:
    """Libera la memoria de imágenes. La interfaz la llama al cambiar de sello."""
    _source_cache.clear()
    _prepared_cache.clear()


def _file_signature(path: Path) -> tuple:
    """Identidad del archivo: ruta + tamaño + fecha.

    Incluir tamaño y fecha evita servir de cache un sello que el usuario acaba
    de reemplazar por otro con el mismo nombre.
    """
    try:
        stat = path.stat()
        return (str(path).lower(), stat.st_size, int(stat.st_mtime_ns))
    except OSError as exc:
        raise ImageLoadError(f"No se encuentra la imagen: {path.name}",
                             detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Carga
# ---------------------------------------------------------------------------
def load_image(path: str | os.PathLike[str]) -> Image.Image:
    """Carga una imagen como RGBA, con cache. Devuelve una copia intocable."""
    file_path = Path(path)
    key = ("src",) + _file_signature(file_path)
    cached = _source_cache.get(key)
    if cached is not None:
        return cached  # type: ignore[return-value]

    try:
        with Image.open(file_path) as raw:
            raw.load()
            image = raw.convert("RGBA")
    except ImageLoadError:
        raise
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ImageLoadError(
            f"La imagen '{file_path.name}' está dañada o no se reconoce.",
            detail=f"{type(exc).__name__}: {exc}") from exc

    _source_cache.put(key, image, image.width * image.height * 4)
    return image


@dataclass(frozen=True, slots=True)
class ImageInfo:
    """Datos de un sello que la interfaz necesita sin volver a decodificarlo."""

    path: Path
    width: int
    height: int
    has_alpha: bool
    file_size: int

    @property
    def aspect(self) -> float:
        return self.width / self.height if self.height else 1.0


def inspect_image(path: str | os.PathLike[str]) -> ImageInfo:
    """Lee dimensiones y transparencia sin decodificar toda la imagen si se puede."""
    file_path = Path(path)
    try:
        size = file_path.stat().st_size
        with Image.open(file_path) as raw:
            width, height = raw.size
            has_alpha = raw.mode in ("RGBA", "LA", "PA") or "transparency" in raw.info
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ImageLoadError(
            f"No se ha podido leer la imagen '{file_path.name}'.",
            detail=f"{type(exc).__name__}: {exc}") from exc
    if width <= 0 or height <= 0:
        raise ImageLoadError(f"La imagen '{file_path.name}' no tiene dimensiones válidas.")
    return ImageInfo(file_path, width, height, has_alpha, size)


# ---------------------------------------------------------------------------
# Transformaciones
# ---------------------------------------------------------------------------
def remove_white_background(image: Image.Image, settings: WhiteRemoval) -> Image.Image:
    """Hace transparente el fondo claro, con una transición suave.

    Trabaja sobre el canal más oscuro de cada píxel: un píxel es "fondo" cuando
    sus tres componentes están cerca del blanco. La banda ``softness`` evita el
    borde recortado y dentado que produce un umbral duro, que es exactamente lo
    que hace que un sello se vea pegado y artificial.

    Nunca modifica el archivo en disco ni la imagen recibida.
    """
    if not settings.enabled:
        return image

    rgba = image if image.mode == "RGBA" else image.convert("RGBA")
    red, green, blue, alpha = rgba.split()

    # min(R, G, B): alto = claro = candidato a fondo.
    darkest = ImageChops.darker(ImageChops.darker(red, green), blue)

    tolerance = int(min(max(settings.tolerance, 0), 255))
    softness = int(min(max(settings.softness, 0), 128))
    threshold = 255 - tolerance          # por encima de esto es fondo puro

    lut: list[int] = []
    for value in range(256):
        if value >= threshold:
            lut.append(0)
        elif softness > 0 and value >= threshold - softness:
            lut.append(int(round(255.0 * (threshold - value) / softness)))
        else:
            lut.append(255)
    mask = darkest.point(lut)

    new_alpha = ImageChops.darker(alpha, mask)
    return Image.merge("RGBA", (red, green, blue, new_alpha))


def apply_opacity(image: Image.Image, opacity: float) -> Image.Image:
    """Multiplica el canal alfa. Es la vía portable para la opacidad en PDF."""
    if opacity >= 0.999:
        return image
    factor = max(min(float(opacity), 1.0), 0.0)
    rgba = image if image.mode == "RGBA" else image.convert("RGBA")
    red, green, blue, alpha = rgba.split()
    lut = [int(round(v * factor)) for v in range(256)]
    return Image.merge("RGBA", (red, green, blue, alpha.point(lut)))


def rotate_expand(image: Image.Image, degrees_ccw: float) -> Image.Image:
    """Gira la imagen ampliando el lienzo, en sentido antihorario.

    Se usa ``degrees_ccw`` porque es el convenio de Pillow y también el del
    parámetro ``rotate`` de PyMuPDF, de modo que las dos rutas de escritura
    comparten signo y no hay forma de equivocarse al pasar de una a otra.
    """
    if degrees_ccw % 360 == 0:
        return image
    rgba = image if image.mode == "RGBA" else image.convert("RGBA")
    return rgba.rotate(degrees_ccw, resample=Image.Resampling.BICUBIC,
                       expand=True, fillcolor=(0, 0, 0, 0))


def downscale_for_target(image: Image.Image, target_width_pt: float,
                         target_height_pt: float,
                         max_dpi: float = DEFAULT_MAX_DPI) -> Image.Image:
    """Reduce la imagen si supera ``max_dpi`` en el tamaño final impreso.

    Reducir es una decisión de rendimiento, no de calidad: a 600 ppp no hay
    diferencia visible ni en pantalla ni impresa, y en cambio evita arrastrar
    varios megabytes en cada uno de los cientos de PDFs del lote.
    """
    if max_dpi <= 0 or target_width_pt <= 0 or target_height_pt <= 0:
        return image
    max_width = int(math.ceil(target_width_pt / 72.0 * max_dpi))
    max_height = int(math.ceil(target_height_pt / 72.0 * max_dpi))
    if image.width <= max_width and image.height <= max_height:
        return image
    scale = min(max_width / image.width, max_height / image.height)
    new_size = (max(1, int(image.width * scale)), max(1, int(image.height * scale)))
    return image.resize(new_size, Image.Resampling.LANCZOS)


def to_png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=False, compress_level=6)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# Punto de entrada usado por el motor PDF y por el lienzo
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class PreparedImage:
    """Sello listo para incrustar.

    ``rotate_hint`` es el giro (antihorario, múltiplo de 90) que aún debe
    aplicar quien incrusta la imagen. Cuando el giro es libre ya viene aplicado
    en los bytes y el valor es 0.
    """

    data: bytes
    width: int
    height: int
    rotate_hint: int = 0
    lossless_passthrough: bool = False

    @property
    def aspect(self) -> float:
        return self.width / self.height if self.height else 1.0


def prepare_image(path: str | os.PathLike[str], *,
                  white_removal: WhiteRemoval | None = None,
                  opacity: float = 1.0,
                  extra_rotation_ccw: float = 0.0,
                  target_width_pt: float = 0.0,
                  target_height_pt: float = 0.0,
                  max_dpi: float = DEFAULT_MAX_DPI) -> PreparedImage:
    """Devuelve los bytes del sello listos para ``insert_image``.

    ``extra_rotation_ccw`` es el giro total que hay que aplicar (giro del
    elemento más compensación de la rotación de la página). Si es múltiplo de
    90 no se toca la imagen y se delega en PyMuPDF; si no, se gira aquí.
    """
    file_path = Path(path)
    signature = _file_signature(file_path)
    removal = white_removal or WhiteRemoval()
    rotation = float(extra_rotation_ccw) % 360.0
    is_quarter_turn = abs(rotation % 90.0) < 1e-6

    key = ("prep", *signature,
           removal.enabled, removal.tolerance, removal.softness,
           round(float(opacity), 4),
           0.0 if is_quarter_turn else round(rotation, 3),
           round(float(target_width_pt), 1), round(float(target_height_pt), 1),
           round(float(max_dpi), 1))
    cached = _prepared_cache.get(key)
    if cached is not None:
        return cached  # type: ignore[return-value]

    needs_processing = (removal.enabled or opacity < 0.999 or not is_quarter_turn)
    suffix = file_path.suffix.lower()

    if not needs_processing and suffix in PASSTHROUGH_SUFFIXES:
        # Camino sin perdidas: los bytes originales, sin recodificar.
        info = inspect_image(file_path)
        oversized = False
        if max_dpi > 0 and target_width_pt > 0 and target_height_pt > 0:
            limit_w = target_width_pt / 72.0 * max_dpi
            limit_h = target_height_pt / 72.0 * max_dpi
            # El margen es amplio a propósito. Se midió que reducir una firma
            # empeora la compresión: el remuestreo suaviza los bordes del canal
            # alfa y genera muchos valores intermedios, de modo que el PNG
            # reducido ocupa MAS que el original. Solo compensa reducir cuando
            # la imagen es desproporcionada de verdad (un escaneo a 1200 ppp
            # para un sello de 45 mm), donde manda el número de píxeles.
            oversized = (info.width > limit_w * PASSTHROUGH_SLACK
                         or info.height > limit_h * PASSTHROUGH_SLACK)
        if not oversized:
            try:
                data = file_path.read_bytes()
            except OSError as exc:
                raise ImageLoadError(
                    f"No se ha podido leer '{file_path.name}'.",
                    detail=str(exc)) from exc
            prepared = PreparedImage(data, info.width, info.height,
                                     int(rotation) % 360, True)
            _prepared_cache.put(key, prepared, len(data))
            return prepared

    image = load_image(file_path)
    image = remove_white_background(image, removal)
    image = apply_opacity(image, opacity)
    if target_width_pt > 0 and target_height_pt > 0:
        image = downscale_for_target(image, target_width_pt, target_height_pt, max_dpi)
    rotate_hint = int(rotation) % 360
    if not is_quarter_turn:
        image = rotate_expand(image, rotation)
        rotate_hint = 0

    data = to_png_bytes(image)
    prepared = PreparedImage(data, image.width, image.height, rotate_hint, False)
    _prepared_cache.put(key, prepared, len(data))
    return prepared


def image_fingerprint(path: str | os.PathLike[str]) -> str:
    """Huella corta y estable de un archivo de imagen.

    Se usa para detectar duplicados al añadir sellos a la biblioteca y para dar
    nombre a las copias que se guardan en la carpeta de datos.
    """
    file_path = Path(path)
    digest = hashlib.sha256()
    try:
        with file_path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 256), b""):
                digest.update(chunk)
    except OSError as exc:
        raise ImageLoadError(f"No se ha podido leer '{file_path.name}'.",
                             detail=str(exc)) from exc
    return digest.hexdigest()[:16]
