"""AppController: el estado de la aplicación y las operaciones sobre el.

Aquí vive la lista de elementos, el documento seleccionado, la pila de deshacer y
el acceso a los servicios. La interfaz consulta y ordena; nunca abre un PDF ni
calcula coordenadas por su cuenta.

El controlador tampoco hace el trabajo pesado: se lo pasa a ``PDFEngine``,
``PlacementEngine`` y ``BatchProcessor``, y lanza lo que tarda en hilos aparte.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QObject, QThreadPool, Signal
from PySide6.QtGui import QGuiApplication, QUndoStack

from .i18n import error_text, tr
from .. import VERSION
from ..core import images as img_utils
from ..core.batch import BatchReport, ItemResult
from ..core.errors import ImageLoadError
from ..core.geometry import PageGeometry, Rect
from ..core.models import (BatchPlacementMode, Element, FontFamily, ImageElement,
                           OutputConfig, OutputMode, Placement, PositionMode,
                           Template, TextElement, WhiteRemoval)
from ..core.naming import OutputNamer
from ..core.pages import MissingPagePolicy, PageScope, PageSelection
from ..core.pdf_engine import PDFEngine
from ..core.placement import PlacementEngine
from ..core.units import Unit, mm_to_pt
from ..services import paths as app_paths
from ..services import reveal
from ..services.history import BatchHistory
from ..services.log import ActivityLog
from ..services.settings_store import SettingsStore
from ..services.stamp_library import StampLibrary
from ..services.template_manager import TemplateManager
from ..services.updater import (GitHubUpdater, PreparedUpdate, UpdateError,
                                UpdateInfo)
from .documents_model import DocumentEntry, DocumentsModel
from .undo import (AddElementCommand, ElementSnapshotCommand, RemoveElementCommand,
                   ReorderElementsCommand, ReplaceAllCommand)
from .workers import (BatchWorker, MetadataResult, MetadataTask,
                      PdfDiscoveryTask, UpdateCheckTask, UpdateDownloadTask)

# Los metadatos se leen por grupos: 1000 archivos generan 40 tareas en lugar de
# 1000, lo que mantiene la interfaz fluida al soltar una carpeta entera.
METADATA_CHUNK = 8


@dataclass(slots=True)
class _DiscoveryState:
    task: PdfDiscoveryTask
    found: int = 0
    folders: int = 0
    added: int = 0
    skipped: int = 0
    errors: int = 0


class AppController(QObject):
    """Estado y operaciones de la aplicación."""

    elements_changed = Signal()
    element_changed = Signal(str)
    selection_changed = Signal(object)          # str | None
    document_changed = Signal(object)           # DocumentEntry | None
    page_changed = Signal(int)
    message = Signal(str, str)                  # texto, tipo
    templates_changed = Signal()
    stamps_changed = Signal()
    output_changed = Signal(object)             # OutputConfig
    placement_mode_changed = Signal(object)     # BatchPlacementMode
    readiness_changed = Signal(bool, str)       # se puede procesar, motivo
    batch_started = Signal(int)
    batch_progress = Signal(object)
    batch_item = Signal(object)
    batch_finished = Signal(object)
    batch_failed = Signal(str)
    discovery_progress = Signal(bool, int, int)  # activo, PDFs, carpetas
    update_status = Signal(str, str, bool)      # texto, tipo, avisar fuera de Configuración
    update_ready = Signal(object)               # PreparedUpdate

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        app_paths.ensure(app_paths.config_dir())

        self.settings = SettingsStore()
        self.log = ActivityLog()
        self.library = StampLibrary()
        self.templates = TemplateManager()
        self.history = BatchHistory()
        self.updater = GitHubUpdater(VERSION)
        self.engine = PDFEngine(max_stamp_dpi=self.settings.max_stamp_dpi)
        self.documents = DocumentsModel(self)
        self.undo_stack = QUndoStack(self)

        self._elements: list[Element] = []
        self._selected_id: str | None = None
        self._entry: DocumentEntry | None = None
        self._page_index = 0
        self._output = self.settings.output
        self._policy = self.settings.missing_page_policy
        self._placement_mode = self.settings.placement_mode
        self._template_name = str(self.settings.get("active_template", ""))
        self._pool = QThreadPool.globalInstance()
        self.pdf_pool = QThreadPool(self)
        self.pdf_pool.setMaxThreadCount(1)
        self.pdf_pool.setExpiryTimeout(-1)
        self._metadata_cancelled = threading.Event()
        self._closing = False
        self._update_prepared = False
        self._batch: BatchWorker | None = None
        self._discoveries: dict[str, _DiscoveryState] = {}
        self._update_busy = False
        self._update_manual = False
        self._aspect_cache: dict[str, float | None] = {}
        self._individual_defaults: dict[
            str, tuple[Placement, PageSelection]] = {}
        self._document_layouts: dict[
            str, dict[str, tuple[Placement, PageSelection]]] = {}
        # Una plantilla es la unidad persistente del trabajo de edición.  La
        # instantánea permite detectar cambios reales (también al deshacerlos)
        # sin depender del índice de QUndoStack, ya que salida y política de
        # páginas no pasan por esa pila.
        self._saved_template_snapshot = self._template_snapshot()
        self._template_content_is_saved = False

        self.documents.countChanged.connect(lambda _: self.refresh_readiness())
        self.undo_stack.indexChanged.connect(lambda _: self.refresh_readiness())

    # ==================================================================
    # Estado básico
    # ==================================================================
    @property
    def elements(self) -> list[Element]:
        return list(self._elements)

    @property
    def active_elements(self) -> list[Element]:
        return [e for e in self._elements if e.enabled]

    @property
    def selected_id(self) -> str | None:
        return self._selected_id

    @property
    def selected(self) -> Element | None:
        return self.element(self._selected_id) if self._selected_id else None

    @property
    def entry(self) -> DocumentEntry | None:
        return self._entry

    @property
    def batch_index(self) -> int:
        return self.documents.batch_index(self._entry)

    @property
    def page_index(self) -> int:
        return self._page_index

    @property
    def output(self) -> OutputConfig:
        return self._output

    @property
    def missing_page_policy(self) -> MissingPagePolicy:
        return self._policy

    @property
    def placement_mode(self) -> BatchPlacementMode:
        return self._placement_mode

    @property
    def template_name(self) -> str:
        return self._template_name

    @property
    def has_unsaved_changes(self) -> bool:
        """Si la configuración editable difiere de su última plantilla.

        Los PDFs de entrada no forman parte de una plantilla y los ajustes
        generales se guardan al cambiarlos.  Por eso el aviso se limita al
        trabajo que sí se puede conservar: elementos, colocación, páginas y
        configuración de salida.
        """
        # Una sesión vacía no necesita un aviso aunque el usuario haya tocado
        # un ajuste que SettingsStore ya ha persistido por su cuenta.
        if not self._elements and not self._template_content_is_saved:
            return False
        return (not self._template_content_is_saved
                or self._template_snapshot() != self._saved_template_snapshot)

    @property
    def can_update_active_template(self) -> bool:
        """Si Guardar puede sobrescribir con seguridad la plantilla activa."""
        return (self._template_content_is_saved
                and bool(self._template_name)
                and self.templates.exists(self._template_name))

    def _template_snapshot(self) -> dict:
        """Representación estable de todo lo que guarda una plantilla."""
        return {
            "elements": [element.to_dict() for element in self._elements],
            "output": self._output.to_dict(),
            "missing_page_policy": self._policy.value,
        }

    def _mark_template_saved(self) -> None:
        self._saved_template_snapshot = self._template_snapshot()
        self._template_content_is_saved = True

    @property
    def unit(self) -> Unit:
        return self.settings.unit

    def element(self, element_id: str | None) -> Element | None:
        if not element_id:
            return None
        return next((e for e in self._elements if e.id == element_id), None)

    def page_geometry(self) -> PageGeometry:
        """Geometría de la página que se está editando."""
        if self._entry is not None and self._entry.info is not None:
            return self._entry.info.geometry(self._page_index)
        return PageGeometry(0, 595.276, 841.890, 0)

    def natural_aspect(self, element: Element | None) -> float | None:
        """Proporción propia del contenido, con cache."""
        if element is None:
            return None
        key = self._aspect_key(element)
        if key in self._aspect_cache:
            return self._aspect_cache[key]
        aspect = self.engine.natural_aspect(element)
        self._aspect_cache[key] = aspect
        return aspect

    @staticmethod
    def _aspect_key(element: Element) -> str:
        if isinstance(element, TextElement):
            return (f"t:{element.id}:{element.text}:{element.font_size}:"
                    f"{element.family.value}:{element.bold}:{element.italic}")
        if isinstance(element, ImageElement):
            return f"i:{element.image_path}"
        return element.id

    # ==================================================================
    # Documentos
    # ==================================================================
    def add_paths(self, raw_paths: Sequence[str | Path]) -> int:
        """Añade PDFs y carpetas. Devuelve cuantos documentos nuevos hay."""
        recursive = self.settings.include_subfolders
        found = self.engine.collect_pdfs(raw_paths, recursive=recursive)
        return self._add_discovered_paths(found)

    def add_paths_async(self, raw_paths: Sequence[str | Path]) -> None:
        """Busca PDFs en segundo plano y los añade mientras aparecen."""
        paths = list(raw_paths)
        if not paths:
            return
        # El diálogo debe volver a abrirse en la carpeta elegida incluso si el
        # árbol está vacío o tarda bastante en producir el primer PDF.
        first = Path(paths[0])
        # No consultar la ruta en el hilo de Qt. Puede estar en un volumen remoto.
        is_pdf = first.suffix.lower() == ".pdf"
        self.settings.set("last_pdf_folder", str(first.parent if is_pdf else first))
        if not is_pdf:
            self.message.emit(tr("Buscando documentos PDF en la carpeta…"), "info")
        task = PdfDiscoveryTask(
            self.engine, paths, recursive=self.settings.include_subfolders)
        self._discoveries[task.job_id] = _DiscoveryState(task)
        task.signals.batch.connect(self._on_discovery_batch)
        task.signals.progress.connect(self._on_discovery_progress)
        task.signals.finished.connect(self._on_discovery_finished)
        task.signals.failed.connect(self._on_discovery_failed)
        self.refresh_discovery_progress()
        self.refresh_readiness()
        self._pool.start(task)

    def _on_discovery_batch(self, job_id: str, found: list[Path]) -> None:
        """Inserta un lote sin esperar a que termine el árbol completo."""
        state = self._discoveries.get(job_id)
        if state is None or not found:
            return
        added = self.documents.add_paths(found)
        state.added += len(added)
        state.skipped += len(found) - len(added)
        if added:
            self._scan_metadata(added)
        self.refresh_readiness()

    def _on_discovery_progress(self, job_id: str, found: int,
                               folders: int) -> None:
        state = self._discoveries.get(job_id)
        if state is None:
            return
        state.found = found
        state.folders = folders
        self.refresh_discovery_progress()

    def refresh_discovery_progress(self) -> None:
        states = list(self._discoveries.values())
        self.discovery_progress.emit(
            bool(states),
            sum(state.found for state in states),
            sum(state.folders for state in states))

    def _on_discovery_finished(self, job_id: str, found: int, folders: int,
                               errors: int, cancelled: bool) -> None:
        state = self._discoveries.pop(job_id, None)
        if state is None:
            return
        state.found = found
        state.folders = folders
        state.errors = errors
        self.refresh_discovery_progress()
        self.refresh_readiness()
        if cancelled:
            return

        if state.added:
            text = tr("1 documento añadido") if state.added == 1 else tr("{0} documentos añadidos", state.added)
            if state.skipped:
                text += tr(" ({0} ya estaban en la lista)", state.skipped)
            if errors:
                text += tr(" · {0} carpetas no accesibles", errors)
            self.message.emit(text, "warning" if errors else "success")
        elif found:
            self.message.emit(
                tr("Esos documentos ya estaban en la lista."), "info")
        else:
            text = tr("No se ha encontrado ningún PDF en la selección.")
            if errors:
                text += tr(" No se pudieron revisar {0} carpetas.", errors)
            self.message.emit(text, "warning")

    def _on_discovery_failed(self, job_id: str, error: str) -> None:
        if self._discoveries.pop(job_id, None) is None:
            return
        self.refresh_discovery_progress()
        self.refresh_readiness()
        self.message.emit(error, "danger")

    def _add_discovered_paths(self, found: Sequence[Path]) -> int:
        """Incorpora una búsqueda ya terminada y lanza los metadatos."""
        if not found:
            self.message.emit(
                tr("No se ha encontrado ningún PDF en la selección."), "warning")
            return 0
        added = self.documents.add_paths(found)
        skipped = len(found) - len(added)
        if added:
            self.settings.remember_folder("last_pdf_folder", added[0].parent)
            self._scan_metadata(added)
            text = tr("1 documento añadido") if len(added) == 1 else tr("{0} documentos añadidos", len(added))
            if skipped:
                text += tr(" ({0} ya estaban en la lista)", skipped)
            self.message.emit(text, "success")
        elif skipped:
            self.message.emit(tr("Esos documentos ya estaban en la lista."), "info")
        self.refresh_readiness()
        return len(added)

    def _scan_metadata(self, paths: Sequence[Path]) -> None:
        """Lee en segundo plano las páginas y el tamaño de cada PDF."""
        pending = list(paths)
        for start in range(0, len(pending), METADATA_CHUNK):
            chunk = pending[start:start + METADATA_CHUNK]
            task = MetadataTask(self.engine, chunk, self._metadata_cancelled)
            task.signals.batch_ready.connect(self._on_metadata_ready)
            self.pdf_pool.start(task)

    def cancel_imports(self) -> None:
        """Descarta también los resultados que ya esperaban en la cola de Qt."""
        for state in self._discoveries.values():
            state.task.cancel()
        self._discoveries.clear()
        self._metadata_cancelled.set()
        self._metadata_cancelled = threading.Event()
        self.refresh_discovery_progress()
        self.refresh_readiness()

    def _on_metadata_ready(self, cancelled, results: list[MetadataResult]) -> None:
        if cancelled.is_set():
            return
        refresh_current = False
        for result in results:
            self.documents.set_metadata(result.source, result.info, result.error)
            if self._entry is not None and result.source == self._entry.path:
                refresh_current = True
        if refresh_current:
            row = self.documents.row_of(self._entry.path)
            entry = self.documents.entry(row)
            if entry is not None:
                self._entry = entry
                if entry.page_count:
                    self._page_index = min(
                        self._page_index, entry.page_count - 1)
                self.document_changed.emit(entry)
        self.refresh_readiness()

    def select_document(self, entry: DocumentEntry | None) -> None:
        if self._placement_mode is BatchPlacementMode.PER_DOCUMENT:
            self._capture_current_document_layout()
        self._entry = entry
        # Al recorrer el lote interesa comparar la misma página entre PDFs.
        # Solo se limita el índice cuando el nuevo documento tiene menos hojas.
        if entry is not None and entry.page_count:
            self._page_index = min(self._page_index, entry.page_count - 1)
        layout_changed = False
        if (entry is not None
                and self._placement_mode is BatchPlacementMode.PER_DOCUMENT):
            self._load_document_layout(entry)
            layout_changed = True
        self.document_changed.emit(entry)
        if layout_changed:
            self.elements_changed.emit()
        self.refresh_readiness()

    def set_page_index(self, index: int) -> None:
        count = self._entry.page_count if self._entry else 0
        self._page_index = min(max(index, 0), max(count - 1, 0))
        self.page_changed.emit(self._page_index)

    def open_document(self, path: Path) -> None:
        if not reveal.open_path(path):
            self.message.emit(tr("No se ha podido abrir '{0}'.", Path(path).name), "warning")

    def reveal_document(self, path: Path) -> None:
        reveal.reveal_in_file_manager(path)

    # ==================================================================
    # Elementos: implementación de ElementHost (para deshacer)
    # ==================================================================
    def replace_element(self, element: Element) -> None:
        for index, existing in enumerate(self._elements):
            if existing.id == element.id:
                self._elements[index] = element
                self._aspect_cache.pop(self._aspect_key(existing), None)
                self._record_current_element_layout(element)
                self.element_changed.emit(element.id)
                self.refresh_readiness()
                return
        self.insert_element(element, -1)

    def insert_element(self, element: Element, index: int = -1) -> None:
        if index is None or index < 0 or index > len(self._elements):
            self._elements.append(element)
        else:
            self._elements.insert(index, element)
        self._individual_defaults.setdefault(
            element.id, (element.placement.copy(), element.pages.copy()))
        self._record_current_element_layout(element)
        self.elements_changed.emit()
        self.refresh_readiness()

    def take_element(self, element_id: str) -> tuple[Element, int] | None:
        for index, existing in enumerate(self._elements):
            if existing.id == element_id:
                self._elements.pop(index)
                if self._selected_id == element_id:
                    self._selected_id = None
                self._individual_defaults.pop(element_id, None)
                for layout in self._document_layouts.values():
                    layout.pop(element_id, None)
                self.elements_changed.emit()
                self.refresh_readiness()
                return (existing, index)
        return None

    def reorder_elements(self, ordered_ids: Sequence[str]) -> None:
        position = {eid: i for i, eid in enumerate(ordered_ids)}
        self._elements.sort(key=lambda e: position.get(e.id, len(position)))
        self.elements_changed.emit()

    def element_order(self) -> list[str]:
        return [e.id for e in self._elements]

    def focus_element(self, element_id: str | None) -> None:
        if element_id is not None and self.element(element_id) is None:
            element_id = None
        self._selected_id = element_id
        self.selection_changed.emit(element_id)

    # ==================================================================
    # Elementos: operaciones
    # ==================================================================
    def select_element(self, element_id: str | None) -> None:
        if element_id == self._selected_id:
            return
        self.focus_element(element_id)

    def default_placement(self) -> Placement:
        """Colocación inicial: abajo a la derecha, que es lo más habitual."""
        return Placement(
            position_mode=PositionMode.ANCHOR,
            margin_x=mm_to_pt(18.0), margin_y=mm_to_pt(14.0),
            width=mm_to_pt(45.0), height=mm_to_pt(18.0),
            keep_aspect=bool(self.settings.get("keep_aspect_by_default", True)),
        )

    def add_image_element(self, image_path: Path | str, *, name: str | None = None,
                          stamp_id: str | None = None,
                          pages: PageSelection | None = None,
                          initial_rect: Rect | None = None) -> ImageElement | None:
        path = Path(image_path)
        try:
            info = img_utils.inspect_image(path)
        except ImageLoadError as exc:
            self.message.emit(error_text(exc), "danger")
            return None

        placement = self.default_placement()
        white = WhiteRemoval()
        stamp = self.library.get(stamp_id) if stamp_id else None
        if stamp is not None:
            # Se recupera como se uso ese sello la última vez.
            remembered = stamp.placement()
            if remembered is not None:
                placement = remembered
            placement.width = stamp.width_pt
            placement.opacity = stamp.opacity
            white = stamp.white_removal.copy()
        placement.height = max(placement.width / info.aspect, 1.0)
        placement.clamp()
        if initial_rect is not None:
            # Una firma dibujada sobre la propia página nace en su posición
            # final. Deshacer y rehacer siguen siendo una sola operación.
            placement = PlacementEngine.apply_rect(self.default_placement(), initial_rect,
                                                    self.page_geometry())

        element = ImageElement(
            name=name or (stamp.name if stamp else path.stem),
            image_path=str(path), stamp_id=stamp_id,
            placement=placement, white_removal=white,
            pages=pages.copy() if pages is not None else PageSelection(),
        )
        self.undo_stack.push(AddElementCommand(self, element, None,
                                               tr("Añadir {0}", element.name)))
        self.settings.remember_folder("last_image_folder", path.parent)
        return element

    def add_text_element(self, *, pages: PageSelection | None = None) -> TextElement:
        placement = self.default_placement()
        placement.keep_aspect = False
        element = TextElement(name=tr("Texto"), text=tr("Firmado el {date}"),
                              font_size=11.0, placement=placement,
                              pages=pages.copy() if pages else PageSelection())
        width, height = self.engine.text_natural_size(element)
        element.placement.width = width
        element.placement.height = height
        self.undo_stack.push(AddElementCommand(self, element, None, tr("Añadir texto")))
        return element

    def remove_element(self, element_id: str) -> None:
        element = self.element(element_id)
        if element is not None:
            self.undo_stack.push(RemoveElementCommand(self, element))

    def duplicate_element(self, element_id: str) -> None:
        element = self.element(element_id)
        if element is None:
            return
        copy = element.copy(new_id=True)
        copy.name = tr("{0} copia", element.name)
        # Se desplaza un poco para que no quede exactamente encima y se vea que
        # hay dos elementos.
        offset = mm_to_pt(4.0)
        geometry = self.page_geometry()
        rect = PlacementEngine.resolve(copy.placement, geometry,
                                       self.natural_aspect(copy))
        copy.placement = PlacementEngine.apply_rect(
            copy.placement, rect.moved(offset, offset), geometry)
        index = self._elements.index(element) + 1
        self.undo_stack.push(AddElementCommand(self, copy, index,
                                               tr("Duplicar {0}", element.name)))

    def toggle_element(self, element_id: str, enabled: bool) -> None:
        element = self.element(element_id)
        if element is None or element.enabled == enabled:
            return
        before = element.copy()
        after = element.copy()
        after.enabled = bool(enabled)
        self._push_snapshot(before, after,
                            tr("Activar elemento") if enabled else tr("Desactivar elemento"))

    def rename_element(self, element_id: str, name: str) -> None:
        element = self.element(element_id)
        cleaned = (name or "").strip()
        if element is None or not cleaned or element.name == cleaned:
            return
        before = element.copy()
        after = element.copy()
        after.name = cleaned
        self._push_snapshot(before, after, tr("Renombrar elemento"))

    def reorder(self, ordered_ids: Sequence[str]) -> None:
        current = self.element_order()
        target = [eid for eid in ordered_ids if eid in set(current)]
        if target == current or len(target) != len(current):
            return
        self.undo_stack.push(ReorderElementsCommand(self, current, target))

    # --- cambios de propiedades ---------------------------------------
    def _push_snapshot(self, before: Element, after: Element, text: str,
                       *, typing: bool = False) -> None:
        self.undo_stack.push(ElementSnapshotCommand(self, before, after, text, typing=typing))

    def commit_placement(self, element_id: str, placement: Placement,
                         *, before: Placement | None = None,
                         text: str = "") -> None:
        element = self.element(element_id)
        if element is None:
            return
        snapshot = element.copy()
        if before is not None:
            snapshot.placement = before.copy()
        after = element.copy()
        after.placement = placement.copy()
        if isinstance(after, TextElement):
            # El tamaño del texto lo manda la tipografía; si el usuario ha
            # arrastrado una esquina se traduce a tamaño de letra.
            after = self._rescale_text(after, placement)
        self._push_snapshot(snapshot, after, text or tr("Mover el elemento"))

    def _rescale_text(self, element: TextElement, placement: Placement) -> TextElement:
        """Convierte un cambio de caja de un texto en un cambio de tamaño de letra."""
        natural_w, natural_h = self.engine.text_natural_size(element)
        if natural_w <= 0:
            return element
        factor = placement.width / natural_w
        if abs(factor - 1.0) > 0.01:
            element.font_size = max(min(element.font_size * factor, 400.0), 4.0)
        new_w, new_h = self.engine.text_natural_size(element)
        element.placement.width = new_w
        element.placement.height = new_h
        self._aspect_cache.pop(self._aspect_key(element), None)
        return element

    def update_text(self, element_id: str, text: str) -> None:
        element = self.element(element_id)
        if not isinstance(element, TextElement) or element.text == text:
            return
        before = element.copy()
        after = element.copy()
        after.text = text
        width, height = self.engine.text_natural_size(after)
        after.placement.width = width
        after.placement.height = height
        if after.name in (tr("Texto"), before.describe()):
            after.name = after.describe() or tr("Texto")
        self._push_snapshot(before, after, tr("Editar el texto"), typing=True)

    def update_font(self, element_id: str, family: FontFamily, size: float,
                    bold: bool, italic: bool) -> None:
        element = self.element(element_id)
        if not isinstance(element, TextElement):
            return
        if (element.family is family and abs(element.font_size - size) < 1e-6
                and element.bold == bold and element.italic == italic):
            return
        before = element.copy()
        after = element.copy()
        after.family = family
        after.font_size = max(float(size), 1.0)
        after.bold = bold
        after.italic = italic
        width, height = self.engine.text_natural_size(after)
        after.placement.width = width
        after.placement.height = height
        self._push_snapshot(before, after, tr("Cambiar la letra"))

    def update_colour(self, element_id: str,
                      colour: tuple[float, float, float]) -> None:
        element = self.element(element_id)
        if not isinstance(element, TextElement):
            return
        before = element.copy()
        after = element.copy()
        after.color = colour
        self._push_snapshot(before, after, tr("Cambiar el color"))

    def update_pages(self, element_id: str, selection: PageSelection) -> None:
        element = self.element(element_id)
        if element is None:
            return
        if (element.pages.scope is selection.scope
                and element.pages.page_number == selection.page_number):
            return
        before = element.copy()
        after = element.copy()
        after.pages = selection.copy()
        self._push_snapshot(before, after, tr("Cambiar la página"))

    def update_white_removal(self, element_id: str, settings: WhiteRemoval) -> None:
        element = self.element(element_id)
        if not isinstance(element, ImageElement):
            return
        before = element.copy()
        after = element.copy()
        after.white_removal = settings.copy()
        self._push_snapshot(before, after, tr("Ajustar el fondo blanco"))
        if after.stamp_id:
            self.library.remember_use(after.stamp_id, white_removal=settings)
            self.stamps_changed.emit()

    def change_element_image(self, element_id: str, image_path: Path) -> None:
        element = self.element(element_id)
        if not isinstance(element, ImageElement):
            return
        try:
            info = img_utils.inspect_image(image_path)
        except ImageLoadError as exc:
            self.message.emit(error_text(exc), "danger")
            return
        before = element.copy()
        after = element.copy()
        after.image_path = str(image_path)
        after.stamp_id = None
        if after.placement.keep_aspect:
            after.placement.height = max(after.placement.width / info.aspect, 1.0)
        self._aspect_cache.pop(self._aspect_key(before), None)
        self._push_snapshot(before, after, tr("Cambiar la imagen"))

    def center_element(self, element_id: str, horizontal: bool,
                       vertical: bool) -> None:
        element = self.element(element_id)
        if element is None:
            return
        placement = PlacementEngine.center_on_page(
            element.placement, self.page_geometry(), self.natural_aspect(element),
            horizontal=horizontal, vertical=vertical)
        label = (tr("Centrar") if horizontal and vertical
                 else tr("Centrar en X") if horizontal else tr("Centrar en Y"))
        self.commit_placement(element_id, placement, text=label)

    def nudge_element(self, element_id: str, dx: float, dy: float) -> None:
        element = self.element(element_id)
        if element is None:
            return
        placement = PlacementEngine.nudge(element.placement, dx, dy,
                                          self.page_geometry(),
                                          self.natural_aspect(element))
        self.commit_placement(element_id, placement, text=tr("Desplazar el elemento"))

    # ==================================================================
    # Biblioteca de sellos
    # ==================================================================
    def add_stamp_files(self, raw_paths: Sequence[str | Path]) -> list[str]:
        added: list[str] = []
        for raw in raw_paths:
            path = Path(raw)
            if path.is_dir():
                continue
            if not img_utils.is_supported_image(path):
                continue
            try:
                stamp = self.library.add_file(path)
                added.append(stamp.id)
            except ImageLoadError as exc:
                self.message.emit(error_text(exc), "danger")
        if added:
            self.stamps_changed.emit()
            self.settings.remember_folder("last_image_folder", Path(raw_paths[0]).parent)
            self.message.emit(tr("Añadidos a la biblioteca · {0}", len(added)),
                              "success")
        elif raw_paths:
            self.message.emit(
                tr("Ninguno de esos archivos es una imagen que se pueda usar."),
                "warning")
        return added

    def paste_stamp_from_clipboard(self) -> str | None:
        """Crea un sello con la imagen del portapapeles."""
        clipboard = QGuiApplication.clipboard()
        if clipboard is None:
            return None
        mime = clipboard.mimeData()

        if mime is not None and mime.hasUrls():
            local = [u.toLocalFile() for u in mime.urls() if u.toLocalFile()]
            images = [p for p in local if img_utils.is_supported_image(Path(p))]
            if images:
                created = self.add_stamp_files(images)
                return created[0] if created else None

        image = clipboard.image()
        if image is None or image.isNull():
            self.message.emit(tr("El portapapeles no contiene ninguna imagen."), "info")
            return None

        from PySide6.QtCore import QBuffer, QIODevice
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buffer, "PNG"):
            self.message.emit(tr("No se ha podido leer la imagen del portapapeles."),
                              "danger")
            return None
        data = bytes(buffer.data())
        buffer.close()
        try:
            stamp = self.library.add_bytes(
                data, name=tr("Pegado {0}", datetime.now().strftime('%H:%M')))
        except ImageLoadError as exc:
            self.message.emit(error_text(exc), "danger")
            return None
        self.stamps_changed.emit()
        self.message.emit(tr("Sello creado desde el portapapeles"), "success")
        return stamp.id

    def apply_stamp(self, stamp_id: str, *, page_number: int | None = None,
                    force_new: bool = False, initial_rect: Rect | None = None) -> ImageElement | None:
        """Usa un sello y, si se indica, lo vincula a la página visible.

        ``force_new`` se usa al arrastrar desde la biblioteca: soltar siempre
        crea una capa nueva aunque hubiera otra imagen seleccionada.
        """
        stamp = self.library.get(stamp_id)
        if stamp is None:
            return None
        if not stamp.exists():
            self.message.emit(tr("El archivo del sello '{0}' ya no esta.", stamp.name),
                              "danger")
            return None
        pages = (PageSelection(PageScope.SPECIFIC, max(int(page_number), 1))
                 if page_number is not None else None)
        selected = self.selected
        target: ImageElement | None
        if isinstance(selected, ImageElement) and not force_new and initial_rect is None:
            before = selected.copy()
            after = selected.copy()
            after.image_path = str(stamp.path())
            after.stamp_id = stamp.id
            after.name = stamp.name
            after.white_removal = stamp.white_removal.copy()
            if pages is not None:
                after.pages = pages
            if after.placement.keep_aspect:
                after.placement.height = max(after.placement.width / stamp.aspect, 1.0)
            self._aspect_cache.pop(self._aspect_key(before), None)
            self._push_snapshot(before, after, tr("Usar {0}", stamp.name))
            target = self.element(after.id)  # instantánea ya sustituida
        else:
            target = self.add_image_element(
                stamp.path(), name=stamp.name, stamp_id=stamp.id, pages=pages,
                initial_rect=initial_rect)
        self.library.remember_use(stamp.id)
        return target

    def rename_stamp(self, stamp_id: str, name: str) -> None:
        self.library.rename(stamp_id, name)
        self.stamps_changed.emit()

    def duplicate_stamp(self, stamp_id: str) -> None:
        self.library.duplicate(stamp_id)
        self.stamps_changed.emit()

    def delete_stamp(self, stamp_id: str) -> None:
        self.library.remove(stamp_id)
        self.stamps_changed.emit()

    # ==================================================================
    # Salida y ajustes
    # ==================================================================
    def set_output(self, config: OutputConfig) -> None:
        self._output = config.copy()
        self.settings.output = self._output
        self.output_changed.emit(self._output)
        self.refresh_readiness()

    def set_output_folder(self, folder: str | Path) -> None:
        config = self._output.copy()
        config.folder = str(folder)
        config.mode = OutputMode.CUSTOM_FOLDER
        self.settings.remember_folder("last_output_folder", folder)
        self.set_output(config)

    def set_missing_page_policy(self, policy: MissingPagePolicy) -> None:
        self._policy = policy
        self.settings.missing_page_policy = policy
        self.elements_changed.emit()
        self.refresh_readiness()

    def set_placement_mode(self, mode: BatchPlacementMode) -> None:
        """Cambia entre una colocación común y una por cada PDF."""
        mode = BatchPlacementMode(mode)
        if mode is self._placement_mode:
            return

        if self._placement_mode is BatchPlacementMode.PER_DOCUMENT:
            # La colocación del PDF visible se convierte en la común si se
            # vuelve al modo sencillo.
            self._capture_current_document_layout()

        self._placement_mode = mode
        if mode is BatchPlacementMode.PER_DOCUMENT:
            self._individual_defaults = {
                element.id: (element.placement.copy(), element.pages.copy())
                for element in self._elements
            }
            self._document_layouts = {}
            self._capture_current_document_layout()
            message = (tr("Modo por documento: selecciona cada PDF y coloca sus firmas donde corresponda."))
        else:
            self._individual_defaults.clear()
            self._document_layouts.clear()
            message = tr("La posición visible se aplicará a todos los documentos.")

        self.settings.placement_mode = mode
        self.placement_mode_changed.emit(mode)
        self.elements_changed.emit()
        self.message.emit(message, "info")

    def _record_current_element_layout(self, element: Element) -> None:
        if (self._placement_mode is not BatchPlacementMode.PER_DOCUMENT
                or self._entry is None):
            return
        state = (element.placement.copy(), element.pages.copy())
        self._individual_defaults.setdefault(
            element.id, (state[0].copy(), state[1].copy()))
        self._document_layouts.setdefault(self._entry.key, {})[element.id] = state

    def _capture_current_document_layout(self) -> None:
        if (self._placement_mode is not BatchPlacementMode.PER_DOCUMENT
                or self._entry is None):
            return
        self._document_layouts[self._entry.key] = {
            element.id: (element.placement.copy(), element.pages.copy())
            for element in self._elements
        }

    def _load_document_layout(self, entry: DocumentEntry) -> None:
        layout = self._document_layouts.setdefault(entry.key, {})
        loaded: list[Element] = []
        for element in self._elements:
            state = layout.get(element.id) or self._individual_defaults.get(element.id)
            copy = element.copy()
            if state is not None:
                copy.placement = state[0].copy()
                copy.pages = state[1].copy()
            layout[element.id] = (copy.placement.copy(), copy.pages.copy())
            loaded.append(copy)
        self._elements = loaded

    @staticmethod
    def _document_key(path: Path | str) -> str:
        return os.path.normcase(str(Path(path)))

    def elements_by_source(self, sources: Sequence[Path]
                           ) -> dict[Path, list[Element]] | None:
        """Instantáneas de elementos con la colocación propia de cada PDF."""
        if self._placement_mode is BatchPlacementMode.SAME_POSITION:
            return None
        self._capture_current_document_layout()
        result: dict[Path, list[Element]] = {}
        for source in sources:
            layout = self._document_layouts.get(self._document_key(source), {})
            elements: list[Element] = []
            for element in self._elements:
                copy = element.copy()
                state = (layout.get(element.id)
                         or self._individual_defaults.get(element.id))
                if state is not None:
                    copy.placement = state[0].copy()
                    copy.pages = state[1].copy()
                elements.append(copy)
            result[Path(source)] = elements
        return result

    def set_unit(self, unit: Unit) -> None:
        self.settings.unit = unit

    def output_folder_for_current(self) -> Path | None:
        source = self._entry.path if self._entry else None
        if source is None and self.documents.rowCount():
            source = self.documents.paths()[0]
        if source is None:
            return Path(self._output.folder) if self._output.folder else None
        return OutputNamer(self._output).target_folder(source)

    # ==================================================================
    # Actualizaciones
    # ==================================================================
    @property
    def busy_for_update(self) -> bool:
        return bool(self.documents.rowCount() or self._discoveries or self.batch_running
                    or self.has_unsaved_changes or self.pdf_pool.activeThreadCount())

    @property
    def update_busy(self) -> bool:
        return self._update_busy

    def check_for_updates(self, *, manual: bool = False) -> bool:
        """Consulta GitHub y prepara el paquete estable compatible."""
        if self._closing:
            return False
        if self._update_busy or self._update_prepared:
            if manual:
                self.update_status.emit(tr("Ya se está comprobando la actualización."), "info", True)
            return False
        if not self.settings.auto_updates and not manual:
            return False
        if not self.updater.supported or (not manual and not self.updater.can_install):
            return False
        self._update_busy = True
        self._update_manual = bool(manual)
        self.update_status.emit(tr("Buscando actualizaciones…"), "info", manual)
        task = UpdateCheckTask(self.updater)
        task.signals.finished.connect(self._on_update_checked)
        task.signals.failed.connect(self._on_update_failed)
        self._pool.start(task)
        return True

    def _on_update_checked(self, info: UpdateInfo | None) -> None:
        if self._closing:
            return
        if info is None:
            self._update_busy = False
            self.update_status.emit(tr("Ya tienes la versión más reciente ({0}).", VERSION),
                                    "success", self._update_manual)
            self._update_manual = False
            return
        if not self.updater.can_install:
            self._update_busy = False
            self._update_manual = False
            self.update_status.emit(f"GitHub Releases · v{info.version}", "info", True)
            return
        if not self.settings.auto_updates and not self._update_manual:
            self._update_busy = False
            self.update_status.emit("", "info", False)
            return
        self.log.info(tr("Actualización {0} disponible; descargando", info.version))
        self.update_status.emit(
            tr("Descargando la actualización {0}…", info.version), "info", True)
        task = UpdateDownloadTask(self.updater, info)
        task.signals.finished.connect(self._on_update_prepared)
        task.signals.failed.connect(self._on_update_failed)
        self._pool.start(task)

    def _on_update_prepared(self, prepared: PreparedUpdate) -> None:
        if self._closing or (not self.settings.auto_updates and not self._update_manual):
            self._update_busy = False
            self.updater.discard(prepared)
            self.update_status.emit("", "info", False)
            return
        self._update_prepared = True
        self._update_busy = False
        self._update_manual = False
        self.log.info(
            tr("Actualización {0} descargada y verificada", prepared.info.version))
        self.update_ready.emit(prepared)

    def _on_update_failed(self, message: str) -> None:
        manual = self._update_manual
        self._update_busy = False
        self._update_manual = False
        self.log.warning(tr("Actualizador: {0}", message))
        self.update_status.emit(message, "warning", manual)

    def install_update(self, prepared: PreparedUpdate) -> bool:
        try:
            self.updater.launch_installer(prepared)
        except (UpdateError, OSError) as exc:
            self._update_prepared = False
            self.log.error(tr("Actualizador: {0}", exc))
            self.message.emit(str(exc), "danger")
            return False
        self.log.info(
            tr("Instalando la actualización {0} al cerrar", prepared.info.version))
        return True

    # ==================================================================
    # Plantillas
    # ==================================================================
    def current_template(self, name: str = "") -> Template:
        return Template(name=name or self._template_name or tr("Sin título"),
                        elements=[e.copy() for e in self._elements],
                        output=self._output.copy(),
                        missing_page_policy=self._policy)

    def save_template(self, name: str, *, allow_empty: bool = False) -> bool:
        cleaned = (name or "").strip()
        if not cleaned:
            return False
        if not self._elements and not allow_empty:
            self.message.emit(tr("Añade al menos un elemento antes de guardar la plantilla."), "warning")
            return False
        entry = self.templates.save(self.current_template(cleaned))
        if entry is None:
            self.message.emit(tr("No se ha podido guardar la plantilla."), "danger")
            return False
        self._template_name = entry.name
        self.settings.set("active_template", entry.name)
        self._mark_template_saved()
        self.templates_changed.emit()
        self.message.emit(tr("Plantilla '{0}' guardada", entry.name), "success")
        return True

    def load_template(self, name: str) -> bool:
        template = self.templates.get(name)
        if template is None:
            self.message.emit(tr("No se encuentra la plantilla '{0}'.", name), "warning")
            return False

        missing = self.templates.relink_images(template, self._resolve_stamp_image)
        before = [e.copy() for e in self._elements]
        after = [e.copy() for e in template.elements]
        self.undo_stack.push(ReplaceAllCommand(self, before, after,
                                              tr("Cargar '{0}'", template.name)))
        self._policy = template.missing_page_policy
        self.settings.missing_page_policy = self._policy
        output = template.output.copy()
        # La carpeta de destino guardada puede no existir en este equipo; en ese
        # caso se conserva la que ya estaba configurada.
        if output.mode is OutputMode.CUSTOM_FOLDER and output.folder:
            if not Path(output.folder).is_dir():
                output.folder = self._output.folder
        self.set_output(output)

        self._template_name = template.name
        self.settings.set("active_template", template.name)
        self._aspect_cache.clear()
        self._mark_template_saved()
        if missing:
            names = ", ".join(missing)
            self.message.emit(
                tr("La plantilla se ha cargado, pero faltan las imágenes de: {0}", names),
                "warning")
        else:
            self.message.emit(tr("Plantilla '{0}' cargada", template.name), "success")
        return True

    def _resolve_stamp_image(self, stamp_id: str | None,
                             image_path: str) -> Path | None:
        """Busca la imagen de un elemento al cargar una plantilla."""
        if stamp_id:
            stamp = self.library.get(stamp_id)
            if stamp is not None and stamp.exists():
                return stamp.path()
        if image_path and Path(image_path).is_file():
            return Path(image_path)
        # Último intento: un sello de la biblioteca con el mismo nombre de archivo.
        if image_path:
            wanted = Path(image_path).name.lower()
            for stamp in self.library:
                if stamp.filename.lower() == wanted and stamp.exists():
                    return stamp.path()
        return None

    def delete_template(self, name: str) -> None:
        if self.templates.delete(name):
            if self._template_name == name:
                self._template_name = ""
                self.settings.set("active_template", "")
                self._template_content_is_saved = False
            self.templates_changed.emit()
            self.message.emit(tr("Plantilla '{0}' eliminada", name), "info")

    def export_template(self, name: str, destination: Path) -> None:
        if self.templates.export(name, destination):
            self.message.emit(tr("Plantilla exportada a '{0}'", destination.name),
                              "success")
        else:
            self.message.emit(tr("No se ha podido exportar la plantilla."), "danger")

    def import_template(self, source: Path) -> None:
        entry = self.templates.import_file(source)
        if entry is None:
            self.message.emit(tr("Ese archivo no contiene una plantilla válida."),
                              "danger")
            return
        self.templates_changed.emit()
        self.message.emit(tr("Plantilla '{0}' importada", entry.name), "success")

    # ==================================================================
    # Comprobaciones y proceso
    # ==================================================================
    def needs_output_folder(self) -> bool:
        """Si falta elegir la carpeta de destino.

        No es un motivo para bloquear el botón: la interfaz pregunta la carpeta
        al pulsar y sigue adelante. Tener el botón apagado sin decir por qué era
        justo lo que hacía que la aplicación pareciera estropeada.
        """
        return (self._output.mode is OutputMode.CUSTOM_FOLDER
                and not self._output.folder.strip())

    def blocking_problems(self) -> list[str]:
        """Motivos por los que todavía no se puede firmar.

        La carpeta de destino **no** está aquí a propósito: se pide al pulsar.
        """
        problems: list[str] = []
        if self._discoveries or self.documents.pending_count:
            problems.append(tr("Leyendo documentos…"))
        elif not self.documents.rowCount():
            problems.append(tr("Añade documentos a la lista."))
        elif not self.documents.usable_count:
            problems.append(tr("Ninguno de los documentos se puede procesar."))
        if not self.active_elements:
            problems.append(tr("Añade una firma, un sello o un texto."))
        if problems:
            return problems

        for element in self.active_elements:
            if isinstance(element, ImageElement):
                if not element.image_path:
                    problems.append(tr("El elemento '{0}' no tiene imagen.", element.name))
                elif not Path(element.image_path).is_file():
                    problems.append(
                        tr("No se encuentra la imagen de '{0}'.", element.name))
            elif isinstance(element, TextElement) and not element.text.strip():
                problems.append(tr("El texto '{0}' está vacío.", element.name))
            page_problem = element.pages.validate()
            if page_problem:
                problems.append(tr("Página de '{0}': {1}", element.name, page_problem))
        return problems

    def refresh_readiness(self) -> None:
        problems = self.blocking_problems()
        self.readiness_changed.emit(not problems,
                                    problems[0] if problems else "")

    # ------------------------------------------------------------------
    # Que elementos se ven en la página que hay delante
    # ------------------------------------------------------------------
    def element_applies_to_page(self, element: Element,
                                page_index: int | None = None) -> bool:
        """Si el elemento cae en esa página del documento seleccionado.

        El lienzo lo usa para mostrar el sello solo donde se va a estampar de
        verdad. Antes se dibujaba en todas las páginas, que es exactamente la
        clase de mentira que hace desconfiar de una previsualización.
        """
        entry = self._entry
        if entry is None or entry.info is None:
            return True        # sin documento, se muestra para poder colocarlo
        index = self._page_index if page_index is None else page_index
        return element.pages.applies_to(index, entry.info.page_count, self._policy)

    def element_page_label(self, element: Element) -> str:
        """Dónde se aplica el elemento, en texto, para avisar en el lienzo."""
        entry = self._entry
        if entry is None or entry.info is None:
            return element.pages.describe()
        resolution = element.pages.resolve(entry.info.page_count, self._policy)
        if resolution.index is None:
            return (tr("no se aplica en este documento (solo tiene {0} páginas)", resolution.page_count))
        return tr("se aplica en la página {0}", resolution.index + 1)

    def validate_all_documents(self) -> str:
        """Comprueba la configuración contra todos los documentos de la lista.

        Revisa que la posición común o las colocaciones individuales y la
        selección de páginas tengan sentido en cada documento. La misma
        comprobación se ejecuta automáticamente antes de procesar el lote.
        """
        entries = [e for e in self.documents.entries if e.is_usable()]
        if not entries:
            return tr("Todavía no hay documentos con información leída.")

        without_pages: list[str] = []
        substituted: list[str] = []
        overflowing: list[str] = []
        layouts = self.elements_by_source([entry.path for entry in entries]) or {}
        for entry in entries:
            info = entry.info
            assert info is not None
            any_page = False
            elements = layouts.get(entry.path, self.active_elements)
            for element in (e for e in elements if e.enabled):
                resolution = element.pages.resolve(info.page_count, self._policy)
                if resolution.index is None:
                    continue
                any_page = True
                if resolution.substituted and entry.name not in substituted:
                    substituted.append(entry.name)
                geometry = info.geometry(resolution.index)
                if not PlacementEngine.fits_in_page(
                        element.placement, geometry,
                        self.natural_aspect(element), tolerance=1.0):
                    if entry.name not in overflowing:
                        overflowing.append(entry.name)
            if not any_page:
                without_pages.append(entry.name)

        self.documents.reset_statuses()
        parts = [tr("Configuración comprobada en {0} documentos.", len(entries))]
        if without_pages:
            parts.append(tr("{0} se omitirán por no tener la página pedida.", len(without_pages)))
        if substituted:
            parts.append(tr("En {0} se usará la última página.", len(substituted)))
        if overflowing:
            parts.append(tr("En {0} el sello sobresale de la página.", len(overflowing)))
        if not without_pages and not substituted and not overflowing:
            parts.append(tr("Todos encajan correctamente."))
        return " ".join(parts)

    def start_batch(self) -> bool:
        """Lanza el proceso del lote en un hilo aparte."""
        if self._batch is not None:
            return False
        problems = self.blocking_problems()
        if problems:
            self.message.emit(problems[0], "warning")
            return False

        sources = self.documents.usable_paths()
        if not sources:
            self.message.emit(tr("Ninguno de los documentos se puede procesar."),
                              "warning")
            return False

        # La comprobación de escritura puede acceder a discos de red.
        # BatchWorker la ejecuta antes del primer documento.
        layouts = self.elements_by_source(sources)
        self.documents.reset_statuses()
        folder = self.output_folder_for_current()
        self.log.batch_started(len(sources), template=self._template_name,
                               destination=str(folder) if folder else "")

        self._batch = BatchWorker(self.engine, self.active_elements, self._output,
                                  sources, missing_page_policy=self._policy,
                                  elements_by_source=layouts,
                                  log=self.log)
        self._batch.signals.progress.connect(self.batch_progress.emit)
        self._batch.signals.item_done.connect(self._on_item_done)
        self._batch.signals.completed.connect(self._on_batch_completed)
        self._batch.signals.failed.connect(self._on_batch_failed)
        self.batch_started.emit(len(sources))
        self.pdf_pool.start(self._batch, 2)
        self._remember_stamp_usage()
        return True

    def _remember_stamp_usage(self) -> None:
        """Guarda como se han usado los sellos para la próxima vez."""
        for element in self.active_elements:
            if isinstance(element, ImageElement) and element.stamp_id:
                self.library.remember_use(
                    element.stamp_id, element.placement,
                    width_pt=element.placement.width,
                    opacity=element.placement.opacity,
                    white_removal=element.white_removal)
        self.stamps_changed.emit()

    def _on_item_done(self, result: ItemResult) -> None:
        self.documents.set_status(result.source, result.status,
                                  message=result.message or "",
                                  destination=result.destination,
                                  warnings=result.warnings)
        self.batch_item.emit(result)

    def _on_batch_completed(self, report: BatchReport) -> None:
        self.history.record(report, template=self._template_name)
        self._batch = None
        self.batch_finished.emit(report)

    def _on_batch_failed(self, message: str) -> None:
        self.log.error(message)
        self._batch = None
        self.batch_failed.emit(message)

    def cancel_batch(self) -> None:
        if self._batch is not None:
            self._batch.cancel()
            self.log.warning(tr("Cancelación solicitada por el usuario"))

    @property
    def batch_running(self) -> bool:
        return self._batch is not None

    def prepare_close(self) -> None:
        self._closing = True
        self.cancel_imports()
        self.cancel_batch()

    def shutdown(self) -> None:
        """La ventana deja de recibir avisos sin bloquear el bucle de Qt."""
        if not self._closing:
            self.prepare_close()
        # Puede que la ventana ya las haya desconectado al cerrarse; desconectar
        # dos veces solo produce un aviso de Qt que aquí no aporta nada.
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            for signal in (self.documents.countChanged, self.undo_stack.indexChanged):
                try:
                    signal.disconnect()
                except (RuntimeError, TypeError):
                    pass
        self.settings.save()
        img_utils.clear_caches()
