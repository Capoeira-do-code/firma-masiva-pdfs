"""PDFEngine: la única parte de la aplicación que habla con PyMuPDF.

Se encarga de abrir documentos, medir páginas, renderizar previsualizaciones,
incrustar imágenes y texto, y guardar el resultado. Nada de esto sabe de Qt.

La conversión de coordenadas
----------------------------
PyMuPDF escribe contenido en el espacio *sin rotar* de la página (relativo al
CropBox y sin aplicar ``/Rotate``), mientras que el usuario coloca el sello en
el espacio *visual* (lo que ve, con la rotación aplicada). Se comprobó
experimentalmente que la traducción correcta es:

    rect_sin_rotar = rect_visual * page.derotation_matrix
    rotate         = (rotación_de_página - giro_del_sello) % 360

Con esa pareja, un sello colocado a 20 pt del borde superior izquierdo aparece
exactamente ahí en el PDF final tanto en páginas a 0 grados como a 90, 180 y
270, y también cuando el CropBox no coincide con el MediaBox. El signo de
``rotate`` es antihorario, igual que en Pillow, de modo que las dos rutas de
escritura comparten convenio.

Lo que NO hace
--------------
No rasteriza nunca la página original. El sello se añade como objeto gráfico
encima del contenido existente, por lo que texto, vectores, marcadores,
enlaces, metadatos y número de páginas se conservan intactos.
"""

from __future__ import annotations

import math
import os
import shutil
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Iterator, Sequence

import pymupdf
from PIL import Image

from . import images as img_utils
from .errors import (CorruptPdfError, EmptyPdfError, EncryptedPdfError, ImageLoadError,
                     OutputError, PdfOpenError, StamperError, classify_os_error)
from .geometry import PageGeometry, Rect
from .images import DEFAULT_MAX_DPI
from .models import (Element, ImageElement, Placement, TextElement)
from .pages import MissingPagePolicy
from .placement import PlacementEngine
from .variables import VariableContext, expand

# Interlineado de un sello de texto multilinea, como factor del alto de línea.
LINE_SPACING = 1.12


# ---------------------------------------------------------------------------
# Resultados
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class DocumentInfo:
    """Metadatos de un PDF, suficientes para la lista y para colocar el sello."""

    path: Path
    page_count: int
    file_size: int
    pages: tuple[PageGeometry, ...]
    title: str = ""
    was_encrypted: bool = False
    modification_restricted: bool = False

    def geometry(self, index: int) -> PageGeometry:
        if not self.pages:
            raise EmptyPdfError()
        return self.pages[min(max(index, 0), len(self.pages) - 1)]

    @property
    def first(self) -> PageGeometry:
        return self.geometry(0)


@dataclass(frozen=True, slots=True)
class RenderedPage:
    """Página rasterizada en RGB, lista para construir una ``QImage`` sin copias."""

    samples: bytes
    width: int          # píxeles
    height: int         # píxeles
    stride: int
    scale: float        # píxeles por punto PDF
    geometry: PageGeometry


@dataclass(slots=True)
class StampOutcome:
    """Qué ha pasado al sellar un documento."""

    pages_stamped: tuple[int, ...] = ()        # números 1-based
    elements_applied: int = 0
    warnings: list[str] = field(default_factory=list)
    skipped: bool = False                      # ningún elemento aplicable

    @property
    def ok(self) -> bool:
        return self.elements_applied > 0


# ---------------------------------------------------------------------------
# Motor
# ---------------------------------------------------------------------------
class PDFEngine:
    """Operaciones sobre PDFs. Sin estado compartido, seguro de usar por hilo."""

    def __init__(self, *, max_stamp_dpi: float = DEFAULT_MAX_DPI) -> None:
        self.max_stamp_dpi = float(max_stamp_dpi)

    # ------------------------------------------------------------------
    # Apertura
    # ------------------------------------------------------------------
    @staticmethod
    @contextmanager
    def open(path: str | os.PathLike[str]) -> Iterator[pymupdf.Document]:
        """Abre un PDF traduciendo cualquier fallo a un error de dominio.

        El documento se abre siempre en modo lectura y se guarda a otra ruta:
        el archivo original no se toca en ningún momento.
        """
        file_path = Path(path)
        doc: pymupdf.Document | None = None
        try:
            doc = pymupdf.open(file_path)
        except FileNotFoundError as exc:
            raise PdfOpenError(f"No se encuentra el archivo '{file_path.name}'.",
                               detail=str(exc)) from exc
        except pymupdf.EmptyFileError as exc:
            raise CorruptPdfError(f"'{file_path.name}' está vacío.",
                                  detail=str(exc)) from exc
        except pymupdf.FileDataError as exc:
            raise CorruptPdfError(
                f"'{file_path.name}' está dañado o no es un PDF válido.",
                detail=str(exc)) from exc
        except OSError as exc:
            raise classify_os_error(exc, path=str(file_path)) from exc
        except (RuntimeError, ValueError) as exc:
            raise PdfOpenError(f"No se ha podido abrir '{file_path.name}'.",
                               detail=f"{type(exc).__name__}: {exc}") from exc

        try:
            if doc.needs_pass and not doc.authenticate(""):
                raise EncryptedPdfError(
                    f"'{file_path.name}' está protegido con contraseña.")
            if doc.page_count <= 0:
                raise EmptyPdfError(f"'{file_path.name}' no contiene páginas.")
            yield doc
        finally:
            try:
                doc.close()
            except Exception:       # pragma: no cover - cierre best effort
                pass

    @staticmethod
    def page_geometry(page: pymupdf.Page) -> PageGeometry:
        """Geometría visual de una página: ``page.rect`` más la rotación."""
        rect = page.rect
        cropbox = page.cropbox
        return PageGeometry(
            index=page.number,
            width=float(rect.width),
            height=float(rect.height),
            rotation=int(page.rotation) % 360,
            unrotated_width=float(cropbox.width),
            unrotated_height=float(cropbox.height),
        )

    def inspect(self, path: str | os.PathLike[str]) -> DocumentInfo:
        """Lee todo lo necesario para la lista de documentos y la colocación."""
        file_path = Path(path)
        try:
            file_size = file_path.stat().st_size
        except OSError as exc:
            raise PdfOpenError(f"No se encuentra el archivo '{file_path.name}'.",
                               detail=str(exc)) from exc

        with self.open(file_path) as doc:
            geometries = tuple(self.page_geometry(page) for page in doc)
            metadata = doc.metadata or {}
            restricted = not bool(doc.permissions & pymupdf.PDF_PERM_MODIFY)
            return DocumentInfo(
                path=file_path,
                page_count=doc.page_count,
                file_size=file_size,
                pages=geometries,
                title=str(metadata.get("title") or ""),
                was_encrypted=bool(doc.is_encrypted),
                modification_restricted=restricted,
            )

    # ------------------------------------------------------------------
    # Renderizado para previsualización
    # ------------------------------------------------------------------
    def render_page(self, path: str | os.PathLike[str], index: int,
                    scale: float) -> RenderedPage:
        """Rasteriza una página a ``scale`` píxeles por punto.

        La escala la decide la interfaz multiplicando zoom por la densidad del
        monitor, de modo que en pantallas Retina se renderiza al doble y se ve
        nítido sin que las coordenadas dependan de los píxeles físicos.
        """
        with self.open(path) as doc:
            page = doc[min(max(index, 0), doc.page_count - 1)]
            return self._render(page, scale)

    def render_stamped_page(self, path: str | os.PathLike[str], index: int,
                            elements: Sequence[Element], scale: float, *,
                            missing_page_policy: MissingPagePolicy = MissingPagePolicy.SKIP_DOCUMENT,
                            context: VariableContext | None = None) -> RenderedPage:
        """Rasteriza una página **con los sellos ya aplicados**.

        Es la "vista previa final": no se estima nada, se estampa de verdad en
        memoria y se rasteriza el resultado. Sirve para verificar antes de lanzar
        un lote de cientos de documentos.
        """
        source = Path(path)
        with self.open(source) as doc:
            page_index = min(max(index, 0), doc.page_count - 1)
            ctx = context or VariableContext.for_preview(source, doc.page_count)
            self._apply_elements(doc, elements, missing_page_policy, ctx,
                                 only_page=page_index)
            return self._render(doc[page_index], scale)

    @staticmethod
    def _preview_scale(page: pymupdf.Page, scale: float, pixels: int) -> float:
        """Limita memoria y lado máximo antes de pedir el mapa a MuPDF."""
        width, height = page.rect.width, page.rect.height
        if not (width > 0 and height > 0 and math.isfinite(width * height)):
            raise PdfOpenError("La página no tiene un tamaño válido.")
        return min(max(float(scale), 0.05), math.sqrt(pixels / (width * height)),
                   16384 / max(width, height))

    def _render(self, page: pymupdf.Page, scale: float) -> RenderedPage:
        safe_scale = self._preview_scale(page, scale, 16_000_000)
        matrix = pymupdf.Matrix(safe_scale, safe_scale)
        try:
            pixmap = page.get_pixmap(matrix=matrix, alpha=False, annots=True)
        except (RuntimeError, ValueError, MemoryError) as exc:
            raise PdfOpenError("No se ha podido dibujar la página.",
                               detail=f"{type(exc).__name__}: {exc}") from exc
        return RenderedPage(
            samples=pixmap.samples,
            width=pixmap.width,
            height=pixmap.height,
            stride=pixmap.stride,
            scale=safe_scale,
            geometry=self.page_geometry(page),
        )

    # ------------------------------------------------------------------
    @staticmethod
    def blank_signature_sheet() -> bytes:
        """Hoja vacía para colocar una firma guardada en otro editor."""
        with pymupdf.open() as doc:
            doc.new_page(width=540, height=270)
            return doc.tobytes()

    @classmethod
    def signature_pages(cls, path: Path, limit: int,
                        cancelled: Callable[[], bool]) -> Iterator[tuple[int, Image.Image]]:
        """Lee la parte visible de cada página de un archivo de firmas."""
        with cls.open(path) as doc:
            if not doc.is_pdf:
                raise CorruptPdfError()
            for index in range(min(limit, doc.page_count)):
                if cancelled():
                    return
                page = doc[index]
                scale = cls._preview_scale(page, 6, 4_000_000)
                pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale),
                                      colorspace=pymupdf.csRGB, alpha=True, annots=True)
                # MuPDF entrega RGB premultiplicado por el canal alfa.
                image = Image.frombytes("RGBa", (pix.width, pix.height), pix.samples)
                del pix
                yield index + 1, image.convert("RGBA")

    # ------------------------------------------------------------------
    # Texto: medidas y baldosa vectorial
    # ------------------------------------------------------------------
    @staticmethod
    def _font_for(element: TextElement) -> pymupdf.Font:
        try:
            return pymupdf.Font(element.pdf_font_name)
        except Exception:                       # pragma: no cover - base-14 siempre existe
            return pymupdf.Font("helv")

    @classmethod
    def text_natural_size(cls, element: TextElement,
                          context: VariableContext | None = None) -> tuple[float, float]:
        """Tamaño real que ocupará el texto, en puntos.

        Se mide con la misma fuente que se va a escribir en el PDF, así que el
        recuadro del lienzo coincide con el resultado hasta el último punto.
        """
        text = expand(element.text, context) if context else element.text
        lines = (text or " ").split("\n")
        font = cls._font_for(element)
        size = max(float(element.font_size), 1.0)
        width = max((font.text_length(line or " ", fontsize=size) for line in lines),
                    default=size)
        line_height = (font.ascender - font.descender) * size
        height = line_height * (1 + LINE_SPACING * (len(lines) - 1))
        return (max(width, 1.0), max(height, 1.0))

    @staticmethod
    def _fits_standard_font(text: str) -> bool:
        """Si el texto se puede escribir con una fuente estándar del PDF.

        Las catorce fuentes estándar no se incrustan en el archivo, pero solo
        cubren Latin-1. Se midió que incrustar un subconjunto de fuente añade
        unos 26 KB **por página sellada**, así que merece la pena comprobarlo:
        un sello de fecha pasa de 99 KB a 3 KB. El euro, el guion largo o
        cualquier alfabeto no latino quedan fuera de Latin-1 y usan la otra
        ruta, que sí incrusta pero representa cualquier carácter.
        """
        try:
            (text or "").encode("latin-1")
            return True
        except UnicodeEncodeError:
            return False

    @classmethod
    def build_text_tile(cls, element: TextElement,
                        context: VariableContext | None = None,
                        rotation_cw: float = 0.0
                        ) -> tuple[pymupdf.Document, float, float]:
        """PDF de una página con el texto vectorial, del tamaño exacto del texto.

        Se coloca después con ``show_pdf_page``, lo que mantiene el texto como
        texto (sigue siendo seleccionable y buscable en el PDF final) en lugar
        de convertirlo en imagen.

        Si ``rotation_cw`` no es cero, el giro se aplica **dentro** de la
        baldosa, que crece hasta la envolvente del texto girado. Se hace así
        porque ``show_pdf_page`` reescala el contenido cuando se le pide un
        ángulo libre, mientras que girar aquí y colocar la baldosa con un ángulo
        múltiplo de 90 es la ruta exacta y verificada.
        """
        text = expand(element.text, context) if context else element.text
        lines = (text or " ").split("\n")
        font = cls._font_for(element)
        size = max(float(element.font_size), 1.0)
        width, height = cls.text_natural_size(element, context)

        bounds = Rect(0.0, 0.0, width, height).rotated_bounds(rotation_cw)
        tile = pymupdf.open()
        page = tile.new_page(width=bounds.width, height=bounds.height)

        # El bloque de texto se centra en la baldosa; al girar alrededor de ese
        # mismo centro, la envolvente coincide exactamente con el tamaño de la
        # baldosa y no hace falta ningún ajuste posterior.
        offset_x = (bounds.width - width) / 2.0
        offset_y = (bounds.height - height) / 2.0
        line_height = (font.ascender - font.descender) * size
        opacity = max(min(element.placement.opacity, 1.0), 0.0)
        colour = tuple(element.color)

        morph = None
        if rotation_cw % 360 != 0:
            pivot = pymupdf.Point(bounds.width / 2.0, bounds.height / 2.0)
            # prerotate() gira en sentido antihorario; el giro del usuario es
            # horario, de ahí el signo negativo.
            morph = (pivot, pymupdf.Matrix(1, 0, 0, 1, 0, 0).prerotate(-rotation_cw))

        def baseline(number: int) -> float:
            return (offset_y + font.ascender * size
                    + number * line_height * LINE_SPACING)

        if all(cls._fits_standard_font(line) for line in lines):
            written = True
            for number, line in enumerate(lines):
                result = page.insert_text(
                    (offset_x, baseline(number)), line or " ", fontsize=size,
                    fontname=element.pdf_font_name, color=colour,
                    fill_opacity=opacity, morph=morph)
                if result < 0:
                    written = False
                    break
            if written:
                return (tile, bounds.width, bounds.height)
            # Si la fuente estándar no ha podido con el texto se empieza de cero
            # con la ruta que incrusta, para no dejar medio texto escrito.
            tile.close()
            tile = pymupdf.open()
            page = tile.new_page(width=bounds.width, height=bounds.height)

        writer = pymupdf.TextWriter(page.rect)
        for number, line in enumerate(lines):
            writer.append((offset_x, baseline(number)), line or " ",
                          font=font, fontsize=size)
        writer.write_text(page, color=colour, opacity=opacity, morph=morph)
        return (tile, bounds.width, bounds.height)

    def render_text_preview(self, element: TextElement, dpi: float = 300.0,
                            context: VariableContext | None = None) -> RenderedPage:
        """Rasteriza el texto para dibujarlo en el lienzo.

        El lienzo pinta esta imagen en lugar de usar las fuentes de Qt: al venir
        del mismo motor que escribe el PDF, no hay forma de que la tipografía
        del editor y la del resultado se separen.

        Se rasteriza siempre a opacidad total y sin giro: de eso se encarga el
        lienzo al dibujar, para que mover el deslizador de opacidad o el de giro
        se vea al instante sin volver a rasterizar.
        """
        opaque = element.copy()
        opaque.placement.opacity = 1.0
        tile, _, _ = self.build_text_tile(opaque, context)
        try:
            page = tile[0]
            scale = self._preview_scale(page, max(dpi, 36.0) / 72.0, 4_000_000)
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=True)
            return RenderedPage(
                samples=pixmap.samples,
                width=pixmap.width,
                height=pixmap.height,
                stride=pixmap.stride,
                scale=scale,
                geometry=self.page_geometry(page),
            )
        finally:
            tile.close()

    # ------------------------------------------------------------------
    # Tamaño natural de cualquier elemento
    # ------------------------------------------------------------------
    def natural_aspect(self, element: Element,
                       context: VariableContext | None = None) -> float | None:
        """Relación ancho/alto propia del contenido, o ``None`` si no aplica."""
        if isinstance(element, TextElement):
            width, height = self.text_natural_size(element, context)
            return width / height if height else None
        if isinstance(element, ImageElement) and element.image_path:
            try:
                return img_utils.inspect_image(element.image_path).aspect
            except ImageLoadError:
                return None
        return None

    # ------------------------------------------------------------------
    # Escritura del sello
    # ------------------------------------------------------------------
    @staticmethod
    def visual_to_unrotated(rect: Rect, matrix: pymupdf.Matrix) -> pymupdf.Rect:
        """Pasa un rectángulo del espacio visual al espacio que escribe PyMuPDF."""
        visual = pymupdf.Rect(*rect.edges())
        return (visual * matrix).normalize()

    @staticmethod
    @contextmanager
    def _writing_unrotated(page: pymupdf.Page) -> Iterator[tuple[int, pymupdf.Matrix]]:
        """Pone la página temporalmente a 0 grados para escribir contenido.

        Se comprobó que PyMuPDF coloca el contenido en un sitio equivocado
        cuando una página tiene a la vez ``/Rotate`` y un CropBox distinto del
        MediaBox: el desplazamiento no coincide con lo que indica
        ``derotation_matrix``. En cambio, escribir con la página sin rotar es
        exacto en todos los casos, incluido el CropBox recortado.

        Así que se captura la matriz de derotación con la rotación original
        (que es geométricamente correcta), se escribe en el espacio sin rotar y
        se devuelve la rotación a su valor. El documento en disco conserva su
        ``/Rotate`` intacto, y el original nunca se toca porque siempre se
        guarda en otra ruta.
        """
        rotation = int(page.rotation) % 360
        matrix = pymupdf.Matrix(page.derotation_matrix)
        if rotation:
            page.set_rotation(0)
        try:
            yield (rotation, matrix)
        finally:
            if rotation:
                page.set_rotation(rotation)

    def stamp_page(self, page: pymupdf.Page, element: Element, *,
                   context: VariableContext,
                   tile_cache: dict | None = None) -> None:
        """Escribe un elemento sobre una página concreta.

        Aquí converge todo: ``PlacementEngine`` dice dónde va en el espacio
        visual, y esta función lo traduce al espacio del PDF compensando la
        rotación de la página.
        """
        geometry = self.page_geometry(page)
        placement = element.placement

        if isinstance(element, TextElement):
            self._stamp_text(page, element, geometry, context, tile_cache)
            return
        if isinstance(element, ImageElement):
            self._stamp_image(page, element, geometry, placement)
            return
        raise StamperError(f"Tipo de elemento no soportado: {element.kind}")

    def _stamp_image(self, page: pymupdf.Page, element: ImageElement,
                     geometry: PageGeometry, placement: Placement) -> None:
        if not element.image_path:
            raise ImageLoadError(f"El elemento '{element.name}' no tiene imagen.")

        aspect = self.natural_aspect(element)
        box = PlacementEngine.resolve(placement, geometry, aspect)
        bounds = box.rotated_bounds(placement.rotation)

        # Giro total en sentido antihorario: compensa la rotación de la página y
        # aplica el giro que ha pedido el usuario (que es horario).
        total_ccw = (geometry.rotation - placement.rotation) % 360.0

        prepared = img_utils.prepare_image(
            element.image_path,
            white_removal=element.white_removal,
            opacity=placement.opacity,
            extra_rotation_ccw=total_ccw,
            target_width_pt=bounds.width,
            target_height_pt=bounds.height,
            max_dpi=self.max_stamp_dpi,
        )

        try:
            with self._writing_unrotated(page) as (_, matrix):
                target = self.visual_to_unrotated(bounds, matrix)
                page.insert_image(target, stream=prepared.data, keep_proportion=False,
                                  overlay=True, rotate=prepared.rotate_hint)
        except (RuntimeError, ValueError) as exc:
            raise ImageLoadError(
                f"No se ha podido insertar '{element.name}' en la página "
                f"{geometry.number}.", detail=f"{type(exc).__name__}: {exc}") from exc

    def _stamp_text(self, page: pymupdf.Page, element: TextElement,
                    geometry: PageGeometry, context: VariableContext,
                    tile_cache: dict | None = None) -> None:
        # El tamaño del texto lo manda siempre la tipografía, no la caja
        # guardada: así "11 pt" significa 11 pt aunque {filename} cambie de
        # longitud entre documentos, y el texto nunca sale estirado.
        width, height = self.text_natural_size(element, context)
        placement = element.placement.copy()
        placement.width = width
        placement.height = height
        placement.keep_aspect = False

        box = PlacementEngine.resolve(placement, geometry, None)
        bounds = box.rotated_bounds(placement.rotation)

        # Una misma baldosa se reutiliza en todas las páginas del documento que
        # lleven ese texto: colocar la misma fuente varias veces duplicaría sus
        # recursos en el archivo de salida.
        key = (element.id, expand(element.text, context),
               round(placement.rotation, 4), round(element.font_size, 4),
               element.pdf_font_name, tuple(element.color),
               round(placement.opacity, 4))
        cached = tile_cache.get(key) if tile_cache is not None else None
        if cached is not None:
            tile, owns_tile = cached, False
        else:
            # El giro del sello ya viene aplicado dentro de la baldosa; aquí
            # solo queda compensar la rotación de la página (múltiplo de 90).
            tile, _, _ = self.build_text_tile(element, context, placement.rotation)
            if tile_cache is not None:
                tile_cache[key] = tile
                owns_tile = False
            else:
                owns_tile = True
        try:
            with self._writing_unrotated(page) as (rotation, matrix):
                target = self.visual_to_unrotated(bounds, matrix)
                page.show_pdf_page(target, tile, 0, rotate=rotation,
                                   keep_proportion=False, overlay=True)
        except (RuntimeError, ValueError) as exc:
            raise StamperError(
                f"No se ha podido escribir el texto '{element.name}' en la "
                f"página {geometry.number}.",
                detail=f"{type(exc).__name__}: {exc}") from exc
        finally:
            if owns_tile:
                tile.close()

    # ------------------------------------------------------------------
    # Aplicación a un documento completo
    # ------------------------------------------------------------------
    def _apply_elements(self, doc: pymupdf.Document, elements: Sequence[Element],
                        missing_page_policy: MissingPagePolicy,
                        context: VariableContext,
                        only_page: int | None = None) -> StampOutcome:
        outcome = StampOutcome()
        stamped_pages: set[int] = set()
        applied = 0

        active = [e for e in elements if e.enabled]
        if not active:
            outcome.skipped = True
            return outcome

        # Las baldosas de texto se comparten entre páginas de este documento.
        tile_cache: dict = {}
        try:
            for element in active:
                resolution = element.pages.resolve(doc.page_count,
                                                   missing_page_policy)
                warning = resolution.warning_text()
                if warning:
                    outcome.warnings.append(f"{element.name}: {warning}")
                if not resolution.indices:
                    continue

                for page_index in resolution.indices:
                    if only_page is not None and page_index != only_page:
                        continue
                    page = doc[page_index]
                    page_context = VariableContext(
                        source=context.source,
                        page_number=page_index + 1,
                        page_count=doc.page_count,
                        index=context.index,
                        total=context.total,
                        moment=context.moment,
                    )
                    self.stamp_page(page, element, context=page_context,
                                    tile_cache=tile_cache)
                    stamped_pages.add(page_index + 1)
                    applied += 1
        finally:
            for tile in tile_cache.values():
                try:
                    tile.close()
                except Exception:      # pragma: no cover - cierre best effort
                    pass

        outcome.pages_stamped = tuple(sorted(stamped_pages))
        outcome.elements_applied = applied
        outcome.skipped = applied == 0
        return outcome

    def stamp_document(self, source: str | os.PathLike[str],
                       destination: str | os.PathLike[str],
                       elements: Sequence[Element], *,
                       missing_page_policy: MissingPagePolicy = MissingPagePolicy.SKIP_DOCUMENT,
                       optimize: bool = False,
                       index: int = 1, total: int = 1,
                       moment: datetime | None = None) -> StampOutcome:
        """Sella un PDF y escribe el resultado en ``destination``.

        Nunca escribe sobre el origen: se comprueba explícitamente y, además, se
        escribe primero en un temporal de la carpeta de destino que se renombra
        al final. Si algo falla a mitad no queda un PDF truncado con el nombre
        bueno.
        """
        src = Path(source).resolve()
        dst = Path(destination)
        try:
            dst_resolved = dst.resolve()
        except OSError:
            dst_resolved = dst

        if os.path.normcase(str(src)) == os.path.normcase(str(dst_resolved)):
            from .errors import WouldOverwriteSourceError
            raise WouldOverwriteSourceError()

        context = VariableContext(source=src, page_number=1, page_count=1,
                                  index=index, total=total,
                                  moment=moment or datetime.now())

        with self.open(src) as doc:
            context = VariableContext(source=src, page_number=1,
                                      page_count=doc.page_count,
                                      index=index, total=total,
                                      moment=context.moment)
            outcome = self._apply_elements(doc, elements, missing_page_policy, context)
            if outcome.skipped:
                return outcome
            self._save(doc, dst, optimize=optimize)
        return outcome

    def _save(self, doc: pymupdf.Document, destination: Path, *,
              optimize: bool) -> None:
        """Guarda una copia completa del documento de forma atómica."""
        folder = destination.parent
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise classify_os_error(exc, path=str(folder)) from exc

        temp = folder / f".{destination.stem}.parcial-{os.getpid()}.tmp"
        options: dict[str, object] = {"incremental": False}
        if optimize:
            options.update(garbage=3, deflate=True, deflate_images=True,
                           deflate_fonts=True)
        else:
            # Ajuste conservador: se comprimen los flujos nuevos pero no se
            # reorganiza nada del documento original. Preservar tiene prioridad
            # sobre ahorrar bytes.
            options.update(garbage=0, deflate=True, clean=False)

        try:
            doc.save(str(temp), **options)
        except OSError as exc:
            temp.unlink(missing_ok=True)
            raise classify_os_error(exc, path=str(temp)) from exc
        except (RuntimeError, ValueError) as exc:
            temp.unlink(missing_ok=True)
            raise OutputError("No se ha podido generar el PDF resultante.",
                              detail=f"{type(exc).__name__}: {exc}") from exc

        try:
            os.replace(temp, destination)
        except OSError as exc:
            # En Windows os.replace falla si el destino está abierto en otro
            # programa; se intenta una copia antes de rendirse.
            try:
                shutil.copyfile(temp, destination)
                temp.unlink(missing_ok=True)
            except OSError:
                temp.unlink(missing_ok=True)
                raise classify_os_error(exc, path=str(destination)) from exc

    # ------------------------------------------------------------------
    # Utilidades
    # ------------------------------------------------------------------
    @staticmethod
    def iter_pdfs(
        folder: str | os.PathLike[str], *, recursive: bool = False,
        on_directory: Callable[[Path], None] | None = None,
        on_error: Callable[[Path, OSError], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> Iterator[Path]:
        """Recorre una carpeta produciendo PDFs en cuanto se encuentran.

        ``os.scandir`` evita el coste de ``Path.glob("**/*")``, que construía
        y comprobaba todos los elementos del árbol antes de que la interfaz
        pudiera mostrar el primer resultado. No se siguen enlaces de carpetas
        para impedir ciclos y se omiten subcarpetas ocultas.
        """
        base = Path(folder)
        if not base.is_dir():
            return

        pending = [base]
        while pending:
            if should_stop is not None and should_stop():
                return
            current = pending.pop()
            if on_directory is not None:
                on_directory(current)
            subdirectories: list[Path] = []
            try:
                with os.scandir(current) as entries:
                    for entry in entries:
                        if should_stop is not None and should_stop():
                            return
                        name = entry.name
                        if name.startswith(".") or name.startswith("~$"):
                            continue
                        try:
                            if (entry.is_file(follow_symlinks=True)
                                    and name.lower().endswith(".pdf")):
                                yield Path(entry.path)
                            elif (recursive
                                  and entry.is_dir(follow_symlinks=False)):
                                subdirectories.append(Path(entry.path))
                        except OSError as exc:
                            if on_error is not None:
                                on_error(Path(entry.path), exc)
            except OSError as exc:
                if on_error is not None:
                    on_error(current, exc)
                continue

            # Solo se ordenan las carpetas, no todos los archivos del árbol.
            # La pila se invierte para recorrerlas en orden natural.
            subdirectories.sort(key=lambda path: path.name.lower(), reverse=True)
            pending.extend(subdirectories)

    @staticmethod
    def find_pdfs(folder: str | os.PathLike[str], *, recursive: bool = False
                  ) -> list[Path]:
        """Busca PDFs en una carpeta, opcionalmente con subcarpetas.

        Ignora los archivos ocultos y los temporales que dejan otros programas
        (``~$`` de Office, ``.`` inicial), que de otro modo aparecerán en la
        lista como documentos dañados.
        """
        return sorted(PDFEngine.iter_pdfs(folder, recursive=recursive),
                      key=lambda path: str(path).lower())

    @staticmethod
    def iter_collect_pdfs(
        paths: Iterable[str | os.PathLike[str]], *, recursive: bool = True,
        on_directory: Callable[[Path], None] | None = None,
        on_error: Callable[[Path, OSError], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> Iterator[Path]:
        """Normaliza archivos y carpetas y entrega cada PDF progresivamente."""
        seen: set[str] = set()
        for raw in paths:
            if should_stop is not None and should_stop():
                return
            candidate = Path(raw)
            if candidate.is_dir():
                found = PDFEngine.iter_pdfs(
                    candidate, recursive=recursive,
                    on_directory=on_directory, on_error=on_error,
                    should_stop=should_stop)
            elif candidate.suffix.lower() == ".pdf" and candidate.is_file():
                found = iter((candidate,))
            else:
                continue
            for item in found:
                key = os.path.normcase(os.path.abspath(os.fspath(item)))
                if key not in seen:
                    seen.add(key)
                    yield item

    @staticmethod
    def collect_pdfs(paths: Iterable[str | os.PathLike[str]], *,
                     recursive: bool = True) -> list[Path]:
        """Normaliza una mezcla de archivos y carpetas a una lista de PDFs."""
        return sorted(
            PDFEngine.iter_collect_pdfs(paths, recursive=recursive),
            key=lambda path: str(path).lower())
