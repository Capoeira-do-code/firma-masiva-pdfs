"""Ventana principal: una sola ventana para todo el trabajo.

Reparto de la pantalla, de izquierda a derecha: la cola de documentos, el visor
donde se coloca el sello y la columna de ajustes. Abajo, las dos acciones que
importan: probar con un documento y procesar el lote.

Esta clase no manipula PDFs. Traduce gestos de la interfaz en llamadas al
``AppController`` y refleja en los widgets lo que el controlador informa.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, Qt, QThreadPool, QTimer
from PySide6.QtGui import (QAction, QCloseEvent, QKeySequence,
                           QPixmap, QResizeEvent)
from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog, QFrame,
                               QHBoxLayout, QInputDialog, QLabel, QMainWindow,
                               QMenu, QMessageBox,
                               QScrollArea, QSizePolicy, QSplitter, QStackedWidget,
                               QVBoxLayout, QWidget)

from .. import APP_NAME
from ..core.batch import BatchProgress, BatchReport
from ..core.geometry import Rect
from ..core.images import SUPPORTED_SUFFIXES
from ..core.models import BatchPlacementMode, ImageElement, TextElement
from ..core.pages import (MAX_PAGE_NUMBER, MissingPagePolicy, PageScope,
                          PageSelection)
from ..core.placement import PlacementEngine
from ..core.units import Unit, describe_page_size, mm_to_pt
from ..services import reveal
from ..services.settings_store import Theme
from . import icons, theme
from .canvas_items import ElementItem
from .canvas_view import PageView
from .controller import AppController
from .dialogs import (ErrorsDialog, HistoryDialog, LogDialog, SettingsDialog,
                      TemplateManagerDialog, WhiteRemovalDialog)
from .documents_model import DocumentEntry
from .panels.documents_panel import DocumentsPanel
from .panels.elements_panel import ElementsPanel
from .panels.inspector_panel import InspectorPanel
from .panels.output_panel import OutputPanel
from .panels.pages_panel import PagesPanel
from .panels.progress_panel import ProgressPanel
from .panels.stamps_panel import StampsPanel
from .theme import Space
from .widgets import (DropZone, Hint, IconButton, LabeledButton, SectionTitle,
                      Separator, Toast)
from .workers import TextPreviewTask

IMAGE_FILTER = ("Imágenes (" + " ".join(f"*{s}" for s in sorted(SUPPORTED_SUFFIXES))
                + ");;Todos los archivos (*)")
NUDGE_PT = 1.0
NUDGE_BIG_PT = mm_to_pt(2.0)


class MainWindow(QMainWindow):
    """La ventana de la aplicación."""

    def __init__(self, controller: AppController) -> None:
        super().__init__()
        self.controller = controller
        self._text_preview_pending: set[str] = set()
        self._log_dialog: LogDialog | None = None
        self._history_dialog: HistoryDialog | None = None
        self._template_dialog: TemplateManagerDialog | None = None
        self._pending_update = None
        self._update_install_started = False

        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(1080, 700)
        self.resize(1440, 900)

        self._build_ui()
        self._build_shortcuts()
        self._connect_controller()
        self._connect_panels()
        self._restore_state()
        self._refresh_all()
        QTimer.singleShot(1500, self.controller.check_for_updates)

    # ==================================================================
    # Construcción de la interfaz
    # ==================================================================
    def _build_ui(self) -> None:
        central = QWidget(self)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        layout.addWidget(self._build_header())

        self.splitter = QSplitter(Qt.Orientation.Horizontal, central)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(1)

        self.documents_panel = DocumentsPanel(self.controller.documents, self.splitter)
        self.documents_panel.setMinimumWidth(250)
        self.documents_panel.setMaximumWidth(460)
        self.splitter.addWidget(self.documents_panel)

        self.splitter.addWidget(self._build_center())
        self.splitter.addWidget(self._build_inspector_column())
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)
        self.splitter.setSizes([300, 700, 400])
        layout.addWidget(self.splitter, 1)

        layout.addWidget(self._build_footer())
        self.setCentralWidget(central)

        # Capas: progreso y avisos breves.
        self.progress_panel = ProgressPanel(self)
        self.toast = Toast(self)

    def _build_header(self) -> QWidget:
        header = QFrame(self)
        header.setObjectName("Header")
        header.setFixedHeight(52)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(Space.MD, Space.SM, Space.MD, Space.SM)
        layout.setSpacing(Space.SM)

        self._logo = QLabel(header)
        layout.addWidget(self._logo)

        title = QLabel(APP_NAME, header)
        title.setObjectName("Title")
        layout.addWidget(title)

        layout.addSpacing(Space.LG)
        layout.addWidget(SectionTitle("Plantilla"))
        self.template_combo = QComboBox(header)
        self.template_combo.setMinimumWidth(190)
        self.template_combo.setToolTip(
            "Carga una configuración guardada: elementos, posición, páginas y salida")
        self.template_combo.activated.connect(self._on_template_selected)
        layout.addWidget(self.template_combo)

        self.template_button = IconButton("template", "Administrar plantillas "
                                          "(Ctrl+S para guardar)", header)
        self.template_button.clicked.connect(self._open_templates)
        layout.addWidget(self.template_button)

        layout.addStretch(1)

        self.undo_button = IconButton("undo", "Deshacer (Ctrl+Z)", header)
        self.undo_button.clicked.connect(self.controller.undo_stack.undo)
        self.redo_button = IconButton("redo", "Rehacer (Ctrl+Shift+Z)", header)
        self.redo_button.clicked.connect(self.controller.undo_stack.redo)
        layout.addWidget(self.undo_button)
        layout.addWidget(self.redo_button)

        layout.addWidget(Separator())
        self.theme_button = IconButton("moon", "Cambiar entre claro y oscuro", header)
        self.theme_button.clicked.connect(self._cycle_theme)
        layout.addWidget(self.theme_button)
        self.settings_button = IconButton("settings", "Configuración", header)
        self.settings_button.clicked.connect(self._open_settings)
        layout.addWidget(self.settings_button)
        return header

    def _build_center(self) -> QWidget:
        container = QWidget(self.splitter)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # --- barra de herramientas del visor --------------------------
        toolbar = QFrame(container)
        toolbar.setObjectName("CanvasToolbar")
        toolbar.setFixedHeight(44)
        bar = QHBoxLayout(toolbar)
        bar.setContentsMargins(Space.SM, Space.XS, Space.SM, Space.XS)
        bar.setSpacing(Space.XS)

        self.zoom_out_button = IconButton("zoom-out", "Reducir (Ctrl+-)", toolbar)
        self.zoom_out_button.clicked.connect(lambda: self.page_view.zoom_out())
        self.zoom_label = QLabel("100 %", toolbar)
        self.zoom_label.setObjectName("Hint")
        self.zoom_label.setFixedWidth(52)
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_in_button = IconButton("zoom-in", "Ampliar (Ctrl++)", toolbar)
        self.zoom_in_button.clicked.connect(lambda: self.page_view.zoom_in())
        self.fit_page_button = IconButton("fit-page", "Ajustar la página (Ctrl+0)",
                                          toolbar)
        self.fit_page_button.clicked.connect(lambda: self.page_view.apply_fit("page"))
        self.fit_width_button = IconButton("fit-width", "Ajustar al ancho", toolbar)
        self.fit_width_button.clicked.connect(lambda: self.page_view.apply_fit("width"))
        for widget in (self.zoom_out_button, self.zoom_label, self.zoom_in_button,
                       self.fit_page_button, self.fit_width_button):
            bar.addWidget(widget)

        bar.addSpacing(Space.MD)
        self.prev_page_button = IconButton("chevron-left", "Página anterior", toolbar)
        self.prev_page_button.clicked.connect(self._previous_page)
        self.page_label = QLabel("–", toolbar)
        self.page_label.setObjectName("Hint")
        self.page_label.setMinimumWidth(112)
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.next_page_button = IconButton("chevron-right", "Página siguiente", toolbar)
        self.next_page_button.clicked.connect(self._next_page)
        bar.addWidget(self.prev_page_button)
        bar.addWidget(self.page_label)
        bar.addWidget(self.next_page_button)

        bar.addStretch(1)

        self.original_button = IconButton("eye-off", "Ocultar los sellos para ver el "
                                          "original", toolbar, checkable=True)
        self.original_button.toggled.connect(self._on_original_toggled)
        self.final_preview_button = IconButton(
            "compare", "Vista previa final: dibuja la página tal y como quedará "
            "una vez estampada", toolbar, checkable=True)
        self.final_preview_button.toggled.connect(self._on_final_preview_toggled)
        self.placement_mode_button = LabeledButton(
            "layers", "Misma posición", toolbar)
        self.placement_mode_button.clicked.connect(self._toggle_placement_mode)
        bar.addWidget(self.original_button)
        bar.addWidget(self.final_preview_button)
        bar.addWidget(self.placement_mode_button)
        layout.addWidget(toolbar)

        # --- visor o estado vacío -------------------------------------
        self.canvas_stack = QStackedWidget(container)

        self.canvas_empty = DropZone("file", "Arrastra aquí tus PDFs",
                                     "También puedes soltar una carpeta completa",
                                     accepts=(".pdf",))
        self.canvas_empty.clicked.connect(self._add_files)
        self.canvas_empty.files_dropped.connect(self._on_paths_dropped)
        empty_holder = QWidget()
        empty_layout = QVBoxLayout(empty_holder)
        empty_layout.setContentsMargins(Space.XXL, Space.XXL, Space.XXL, Space.XXL)
        empty_layout.addWidget(self.canvas_empty)
        self.canvas_stack.addWidget(empty_holder)

        self.page_view = PageView(self.controller.engine, container)
        self.page_view.setAcceptDrops(True)
        self.page_view.zoom_changed.connect(self._on_zoom_changed)
        self.page_view.render_failed.connect(
            lambda text: self._show_toast(text, "warning"))
        self.page_view.background_clicked.connect(
            lambda: self.controller.select_element(None))
        self.page_view.paths_dropped.connect(self._on_canvas_drop)
        self.page_view.stamp_dropped.connect(self._on_library_stamp_drop)
        self.canvas_stack.addWidget(self.page_view)
        layout.addWidget(self.canvas_stack, 1)

        # --- franja de estado -----------------------------------------
        strip = QFrame(container)
        strip.setObjectName("StatusStrip")
        strip.setFixedHeight(30)
        strip_layout = QHBoxLayout(strip)
        strip_layout.setContentsMargins(Space.MD, 0, Space.MD, 0)
        strip_layout.setSpacing(Space.MD)
        self.geometry_label = QLabel("", strip)
        self.geometry_label.setObjectName("Hint")
        self.page_info_label = QLabel("", strip)
        self.page_info_label.setObjectName("Hint")
        strip_layout.addWidget(self.geometry_label)
        strip_layout.addStretch(1)
        strip_layout.addWidget(self.page_info_label)
        layout.addWidget(strip)
        return container

    def _build_inspector_column(self) -> QWidget:
        column = QFrame(self.splitter)
        column.setObjectName("Inspector")
        # El ancho mínimo lo marca el contenido: por debajo de esto, los
        # campos de márgenes y de tamaño se quedarían cortados.
        column.setMinimumWidth(384)
        column.setMaximumWidth(520)
        outer = QVBoxLayout(column)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea(column)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        holder_layout = QVBoxLayout(holder)
        holder_layout.setContentsMargins(Space.MD, Space.MD, Space.MD, Space.MD)
        holder_layout.setSpacing(Space.SM)

        self.elements_panel = ElementsPanel(holder)
        self.inspector_panel = InspectorPanel(holder)
        # La página se elige desde el menú contextual del elemento. Este
        # panel queda como adaptador interno para plantillas y políticas.
        self.pages_panel = PagesPanel(holder)
        self.pages_panel.hide()
        self.stamps_panel = StampsPanel(holder)
        self.output_panel = OutputPanel(holder)
        for panel in (self.elements_panel, self.stamps_panel,
                      self.inspector_panel, self.output_panel):
            holder_layout.addWidget(panel)
        holder_layout.addStretch(1)

        scroll.setWidget(holder)
        outer.addWidget(scroll)
        return column

    def _build_footer(self) -> QWidget:
        footer = QFrame(self)
        footer.setObjectName("Footer")
        footer.setFixedHeight(64)
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(Space.MD, Space.SM, Space.MD, Space.SM)
        layout.setSpacing(Space.MD)

        self.status_label = QLabel("", footer)
        self.status_label.setObjectName("Hint")
        self.status_label.setWordWrap(True)
        self.status_label.setSizePolicy(QSizePolicy.Policy.Expanding,
                                       QSizePolicy.Policy.Preferred)
        layout.addWidget(self.status_label, 1)

        self.process_button = LabeledButton("stamp", "Firmar y exportar", footer,
                                           primary=True)
        self.process_button.setToolTip(
            "Firma todos los documentos de la lista y los guarda en la carpeta "
            "de destino (Ctrl+Entrar).\n"
            "Si todavía no has elegido carpeta, se pedirá al pulsar.")
        self.process_button.clicked.connect(self._on_process)
        layout.addWidget(self.process_button)
        return footer

    # ==================================================================
    # Atajos
    # ==================================================================
    def _add_action(self, text: str, shortcut, slot, *,
                    target: QWidget | None = None) -> QAction:
        action = QAction(text, self)
        if isinstance(shortcut, (list, tuple)):
            action.setShortcuts([QKeySequence(s) for s in shortcut])
        else:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(slot)
        (target or self).addAction(action)
        if target is not None:
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        return action

    def _build_shortcuts(self) -> None:
        self._add_action("Añadir PDFs", QKeySequence.StandardKey.Open, self._add_files)
        self._add_action("Añadir carpeta", "Ctrl+Shift+O", self._add_folder)
        self._add_action("Guardar plantilla", QKeySequence.StandardKey.Save,
                         self._open_templates)
        self._add_action("Deshacer", QKeySequence.StandardKey.Undo,
                         self.controller.undo_stack.undo)
        self._add_action("Rehacer", ["Ctrl+Shift+Z", "Ctrl+Y"],
                         self.controller.undo_stack.redo)
        self._add_action("Pegar sello", QKeySequence.StandardKey.Paste,
                         self._paste_stamp)
        self._add_action("Ampliar", ["Ctrl++", "Ctrl+=", "+"],
                         lambda: self.page_view.zoom_in())
        self._add_action("Reducir", ["Ctrl+-", "-"],
                         lambda: self.page_view.zoom_out())
        self._add_action("Ajustar la página", "Ctrl+0",
                         lambda: self.page_view.apply_fit("page"))
        self._add_action("Ajustar al ancho", "Ctrl+1",
                         lambda: self.page_view.apply_fit("width"))
        self._add_action("Procesar", ["Ctrl+Return", "Ctrl+Enter"], self._on_process)
        self._add_action("Configuración", ["Ctrl+,"], self._open_settings)
        self._add_action("Ver el registro", "Ctrl+L", self._open_log)
        self._add_action("Página siguiente", ["PgDown"], self._next_page)
        self._add_action("Página anterior", ["PgUp"], self._previous_page)

        # Supr borra el elemento cuando el foco está en el lienzo; en la lista de
        # documentos, el propio panel quita los documentos seleccionados.
        self._add_action("Eliminar elemento", QKeySequence.StandardKey.Delete,
                         self._delete_selected_element, target=self.page_view)
        for key, dx, dy in (("Left", -NUDGE_PT, 0.0), ("Right", NUDGE_PT, 0.0),
                            ("Up", 0.0, -NUDGE_PT), ("Down", 0.0, NUDGE_PT)):
            self._add_action(f"Mover {key}", key,
                             lambda _=False, x=dx, y=dy: self._nudge(x, y),
                             target=self.page_view)
        for key, dx, dy in (("Left", -NUDGE_BIG_PT, 0.0), ("Right", NUDGE_BIG_PT, 0.0),
                            ("Up", 0.0, -NUDGE_BIG_PT), ("Down", 0.0, NUDGE_BIG_PT)):
            self._add_action(f"Mover mucho {key}", f"Shift+{key}",
                             lambda _=False, x=dx, y=dy: self._nudge(x, y),
                             target=self.page_view)

    # ==================================================================
    # Conexiones
    # ==================================================================
    def _connect_controller(self) -> None:
        c = self.controller
        c.elements_changed.connect(self._sync_elements)
        c.element_changed.connect(self._sync_element)
        c.selection_changed.connect(self._on_selection_changed)
        c.document_changed.connect(self._on_document_changed)
        c.page_changed.connect(self._on_page_changed)
        c.message.connect(self._show_toast)
        c.templates_changed.connect(self._refresh_templates)
        c.stamps_changed.connect(self._refresh_stamps)
        c.output_changed.connect(self.output_panel.set_config)
        c.placement_mode_changed.connect(self._set_placement_mode_button)
        c.readiness_changed.connect(self._on_readiness)
        c.batch_started.connect(self._on_batch_started)
        c.batch_progress.connect(self._on_batch_progress)
        c.batch_finished.connect(self._on_batch_finished)
        c.batch_failed.connect(self._on_batch_failed)
        c.discovery_progress.connect(
            self.documents_panel.set_discovery_progress)
        c.update_ready.connect(self._on_update_ready)

        c.undo_stack.canUndoChanged.connect(self.undo_button.setEnabled)
        c.undo_stack.canRedoChanged.connect(self.redo_button.setEnabled)
        c.undo_stack.undoTextChanged.connect(
            lambda text: self.undo_button.setToolTip(
                f"Deshacer {text} (Ctrl+Z)" if text else "Deshacer (Ctrl+Z)"))
        c.undo_stack.redoTextChanged.connect(
            lambda text: self.redo_button.setToolTip(
                f"Rehacer {text} (Ctrl+Shift+Z)" if text else "Rehacer (Ctrl+Shift+Z)"))
        self.undo_button.setEnabled(False)
        self.redo_button.setEnabled(False)

        self.progress_panel.cancel_requested.connect(c.cancel_batch)
        self.progress_panel.close_requested.connect(self._hide_progress)
        self.progress_panel.open_folder_requested.connect(self._open_output_folder)
        self.progress_panel.show_errors_requested.connect(self._show_errors)
        self.progress_panel.process_again_requested.connect(self._process_again)

    def _connect_panels(self) -> None:
        d = self.documents_panel
        d.add_files_requested.connect(self._add_files)
        d.add_folder_requested.connect(self._add_folder)
        d.paths_dropped.connect(self._on_paths_dropped)
        d.selection_changed.connect(self.controller.select_document)
        d.open_requested.connect(self.controller.open_document)
        d.reveal_requested.connect(self.controller.reveal_document)
        d.subfolders_toggled.connect(
            lambda value: setattr(self.controller.settings, "include_subfolders", value))

        e = self.elements_panel
        e.element_selected.connect(self.controller.select_element)
        e.element_toggled.connect(self.controller.toggle_element)
        e.add_image_requested.connect(self._add_image_element)
        e.add_text_requested.connect(self.controller.add_text_element)
        e.duplicate_requested.connect(self.controller.duplicate_element)
        e.delete_requested.connect(self.controller.remove_element)
        e.reorder_requested.connect(self.controller.reorder)
        e.rename_requested.connect(self.controller.rename_element)

        i = self.inspector_panel
        i.placement_preview.connect(self.controller.preview_placement)
        i.placement_edited.connect(
            lambda eid, placement: self.controller.commit_placement(
                eid, placement, text="Ajustar el elemento"))
        i.text_edited.connect(self.controller.update_text)
        i.font_edited.connect(self.controller.update_font)
        i.colour_edited.connect(self.controller.update_colour)
        i.image_change_requested.connect(self._change_element_image)
        i.white_removal_requested.connect(self._open_white_removal)
        i.center_requested.connect(self.controller.center_element)

        self.pages_panel.selection_edited.connect(self.controller.update_pages)
        self.pages_panel.policy_edited.connect(
            self.controller.set_missing_page_policy)

        s = self.stamps_panel
        s.stamp_chosen.connect(self._apply_stamp_on_current_page)
        s.add_requested.connect(self._add_stamp_files)
        s.paste_requested.connect(self._paste_stamp)
        s.paths_dropped.connect(self.controller.add_stamp_files)
        s.rename_requested.connect(self.controller.rename_stamp)
        s.duplicate_requested.connect(self.controller.duplicate_stamp)
        s.delete_requested.connect(self.controller.delete_stamp)

        o = self.output_panel
        o.config_edited.connect(self.controller.set_output)
        o.folder_requested.connect(self._choose_output_folder)
        o.open_folder_requested.connect(self._open_output_folder)

    # ==================================================================
    # Estado guardado
    # ==================================================================
    def _restore_state(self) -> None:
        settings = self.controller.settings
        geometry = settings.get("window_geometry", "")
        if geometry:
            self.restoreGeometry(QByteArray.fromBase64(
                QByteArray(str(geometry).encode("ascii"))))
        sizes = settings.get("splitter_sizes") or []
        if isinstance(sizes, list) and len(sizes) == 3 and all(
                isinstance(v, int) and v > 0 for v in sizes):
            self.splitter.setSizes(sizes)
        self.documents_panel.set_include_subfolders(settings.include_subfolders)
        self.output_panel.set_config(self.controller.output)
        self._set_placement_mode_button(self.controller.placement_mode)
        self.pages_panel.set_policy(self.controller.missing_page_policy)
        self.inspector_panel.set_unit(settings.unit)
        self._apply_guide_settings()

    def _save_state(self) -> None:
        settings = self.controller.settings
        settings.update({
            "window_geometry": bytes(self.saveGeometry().toBase64()).decode("ascii"),
            "splitter_sizes": list(self.splitter.sizes()),
        })

    def _apply_guide_settings(self) -> None:
        settings = self.controller.settings
        for item in self.page_view.page_scene.element_items():
            item.set_snapping(settings.snap_to_guides, settings.show_guides)
        self.page_view.page_scene.set_margin_guides(
            [mm_to_pt(10.0), mm_to_pt(15.0), mm_to_pt(20.0)])

    # ==================================================================
    # Refresco general
    # ==================================================================
    def _refresh_all(self) -> None:
        self._refresh_logo()
        self._refresh_templates()
        self._refresh_stamps()
        self._sync_elements()
        self._on_document_changed(None)
        self._on_readiness(False, "Añade documentos a la lista.")

    def _refresh_logo(self) -> None:
        p = theme.active_palette()
        ratio = self.devicePixelRatioF() or 1.0
        self._logo.setPixmap(icons.pixmap("stamp", p.accent, 22, ratio, 2.0))
        self.theme_button.set_icon_name(
            "sun" if theme.active_palette().dark else "moon")

    def _refresh_templates(self) -> None:
        names = self.controller.templates.names()
        blocked = self.template_combo.blockSignals(True)
        self.template_combo.clear()
        self.template_combo.addItem("Sin plantilla", "")
        self.template_combo.addItems(names)
        current = self.controller.template_name
        if current and current in names:
            self.template_combo.setCurrentIndex(names.index(current) + 1)
        else:
            self.template_combo.setCurrentIndex(0)
        self.template_combo.blockSignals(blocked)
        if self._template_dialog is not None:
            self._template_dialog.refresh(names, current)

    def _refresh_stamps(self) -> None:
        selected = self.controller.selected
        stamp_id = getattr(selected, "stamp_id", None) if selected else None
        self.stamps_panel.set_stamps(self.controller.library.stamps, stamp_id)

    # ==================================================================
    # Elementos y lienzo
    # ==================================================================
    def _sync_elements(self) -> None:
        """Pone los items del lienzo en correspondencia con los elementos."""
        elements = self.controller.elements
        wanted = {e.id for e in elements}
        scene = self.page_view.page_scene

        for item in scene.element_items():
            if item.element_id not in wanted:
                scene.removeItem(item)

        for z, element in enumerate(elements):
            item = scene.item_for(element.id)
            if item is None:
                item = ElementItem(element, self.controller.page_geometry(),
                                   self.controller.natural_aspect(element))
                item.signals.geometry_preview.connect(self._on_item_preview)
                item.signals.geometry_committed.connect(self._on_item_committed)
                item.signals.rotation_preview.connect(self._on_item_rotated)
                item.signals.selected.connect(self.controller.select_element)
                item.signals.double_clicked.connect(self._on_item_double_clicked)
                item.signals.context_requested.connect(
                    self._show_element_context_menu)
                self.page_view.add_element_item(item)
            item.setZValue(float(z))
            self._refresh_item(item, element)

        self._apply_guide_settings()
        self.elements_panel.set_elements(elements, self.controller.selected_id)
        self.page_view.select_element(self.controller.selected_id)
        self._update_geometry_label()

    def _sync_element(self, element_id: str) -> None:
        element = self.controller.element(element_id)
        item = self.page_view.page_scene.item_for(element_id)
        if element is None or item is None:
            self._sync_elements()
            return
        self._refresh_item(item, element)
        self.elements_panel.set_elements(self.controller.elements,
                                        self.controller.selected_id)
        if element_id == self.controller.selected_id:
            self.inspector_panel.set_element(
                element, self.controller.natural_aspect(element))
            self._refresh_inspector_content(element)
            self.pages_panel.set_element(element.id, element.pages)
        self._update_geometry_label()
        if self.page_view.final_preview:
            self.page_view.set_final_preview(
                True, self.controller.active_elements,
                self.controller.missing_page_policy)

    def _item_should_be_visible(self, element) -> bool:
        """Si el sello debe dibujarse ahora mismo sobre la página.

        Se exige, además de estar activo, que la página que hay delante sea la
        suya. Antes se dibujaba en todas, de modo que la previsualización
        prometía firmas que el resultado no iba a tener.
        """
        if element is None or not element.enabled:
            return False
        if self.original_button.isChecked() or self.page_view.final_preview:
            return False
        return self.controller.element_applies_to_page(element)

    def _refresh_item(self, item: ElementItem, element) -> None:
        item.set_element(element)
        item.set_natural_aspect(self.controller.natural_aspect(element))
        item.setVisible(self._item_should_be_visible(element))
        if isinstance(element, ImageElement):
            pixmap = self.controller.element_pixmap(element)
            item.set_pixmap(pixmap)
            if pixmap is None:
                item.set_placeholder("Imagen no disponible")
        elif isinstance(element, TextElement):
            self._request_text_preview(element)

    def _request_text_preview(self, element: TextElement) -> None:
        """Rasteriza el texto en segundo plano con el motor del PDF."""
        from ..core.variables import VariableContext
        source = self.controller.entry.path if self.controller.entry else None
        context = VariableContext.for_preview(
            source, self.controller.entry.page_count if self.controller.entry else 1)
        task = TextPreviewTask(self.controller.engine, element.copy(), 288.0, context)
        task.signals.finished.connect(self._on_text_preview_ready)
        task.signals.failed.connect(
            lambda eid, text: self._set_item_placeholder(eid, "Texto no válido"))
        QThreadPool.globalInstance().start(task)

    def _on_text_preview_ready(self, element_id: str, image, _scale: float) -> None:
        item = self.page_view.page_scene.item_for(element_id)
        if item is not None:
            item.set_pixmap(QPixmap.fromImage(image))

    def _set_item_placeholder(self, element_id: str, text: str) -> None:
        item = self.page_view.page_scene.item_for(element_id)
        if item is not None:
            item.set_pixmap(None)
            item.set_placeholder(text)

    def _refresh_inspector_content(self, element) -> None:
        if not isinstance(element, ImageElement):
            return
        pixmap = self.controller.element_pixmap(element)
        detail = ""
        if element.image_path:
            try:
                from ..core.images import inspect_image
                info = inspect_image(element.image_path)
                detail = f"{info.width} x {info.height} px"
                if element.white_removal.enabled:
                    detail += "  ·  sin fondo"
            except Exception:
                detail = "Archivo no disponible"

        # La biblioteca guarda las imágenes con un nombre interno; al usuario se
        # le muestra el nombre con el que las importo.
        label = ""
        if element.stamp_id:
            stamp = self.controller.library.get(element.stamp_id)
            if stamp is not None:
                label = stamp.original_name or stamp.name
        if not label and element.image_path:
            label = Path(element.image_path).name
        self.inspector_panel.set_image_preview(pixmap, label, detail)

    # --- gestos del lienzo ---------------------------------------------
    def _on_item_preview(self, element_id: str, rect: Rect) -> None:
        element = self.controller.element(element_id)
        if element is None:
            return
        placement = PlacementEngine.apply_rect(element.placement, rect,
                                              self.controller.page_geometry())
        placement.rotation = element.placement.rotation
        element.placement = placement
        self.inspector_panel.set_element(element,
                                         self.controller.natural_aspect(element))
        self._update_geometry_label()

    def _on_item_rotated(self, element_id: str, rotation: float) -> None:
        element = self.controller.element(element_id)
        if element is None:
            return
        element.placement.rotation = rotation
        self.inspector_panel.set_element(element,
                                         self.controller.natural_aspect(element))
        self._update_geometry_label()

    def _on_item_committed(self, element_id: str, before, after) -> None:
        text = "Mover el elemento"
        if abs(before.width - after.width) > 1e-6:
            text = "Redimensionar el elemento"
        elif abs(before.rotation - after.rotation) > 1e-6:
            text = "Girar el elemento"
        self.controller.commit_placement(element_id, after, before=before, text=text)

    def _on_item_double_clicked(self, element_id: str) -> None:
        element = self.controller.element(element_id)
        if isinstance(element, ImageElement):
            self._change_element_image(element_id)

    def _show_element_context_menu(self, element_id: str, global_position) -> None:
        """Muestra las acciones habituales justo donde se está trabajando."""
        element = self.controller.element(element_id)
        if element is None:
            return
        self.controller.select_element(element_id)

        menu = QMenu(self)
        heading = menu.addAction(element.name or "Capa")
        heading.setEnabled(False)

        page_menu = menu.addMenu("Aplicar en página")
        first = page_menu.addAction("Primera")
        last = page_menu.addAction("Última")
        visible_number = self.controller.page_index + 1
        current = page_menu.addAction(f"Página visible ({visible_number})")
        specific = page_menu.addAction("Página concreta…")
        page_menu.addSeparator()
        policy_menu = page_menu.addMenu("Si esa página no existe")
        skip = policy_menu.addAction("Omitir el documento y avisar")
        use_last = policy_menu.addAction("Usar la última disponible")

        for action in (first, last, current, skip, use_last):
            action.setCheckable(True)
        first.setChecked(element.pages.scope is PageScope.FIRST)
        last.setChecked(element.pages.scope is PageScope.LAST)
        current.setChecked(
            element.pages.scope is PageScope.SPECIFIC
            and element.pages.page_number == visible_number)
        skip.setChecked(
            self.controller.missing_page_policy is MissingPagePolicy.SKIP_DOCUMENT)
        use_last.setChecked(
            self.controller.missing_page_policy is MissingPagePolicy.USE_LAST_PAGE)

        menu.addSeparator()
        duplicate = menu.addAction("Duplicar capa")
        change = (menu.addAction("Cambiar imagen…")
                  if isinstance(element, ImageElement) else None)
        delete = menu.addAction("Eliminar capa")

        chosen = menu.exec(global_position)
        if chosen is first:
            self._set_element_page(element_id, PageScope.FIRST)
        elif chosen is last:
            self._set_element_page(element_id, PageScope.LAST)
        elif chosen is current:
            self._set_element_page(
                element_id, PageScope.SPECIFIC, visible_number)
        elif chosen is specific:
            initial = (element.pages.page_number
                       if element.pages.scope is PageScope.SPECIFIC
                       else visible_number)
            number, accepted = QInputDialog.getInt(
                self, "Página concreta", "Número de página:", initial,
                1, MAX_PAGE_NUMBER)
            if accepted:
                self._set_element_page(element_id, PageScope.SPECIFIC, number)
        elif chosen is skip:
            self.controller.set_missing_page_policy(
                MissingPagePolicy.SKIP_DOCUMENT)
        elif chosen is use_last:
            self.controller.set_missing_page_policy(
                MissingPagePolicy.USE_LAST_PAGE)
        elif chosen is duplicate:
            self.controller.duplicate_element(element_id)
        elif change is not None and chosen is change:
            self._change_element_image(element_id)
        elif chosen is delete:
            self.controller.remove_element(element_id)

    def _set_element_page(self, element_id: str, scope: PageScope,
                          page_number: int = 1) -> None:
        self.controller.update_pages(
            element_id, PageSelection(scope, max(int(page_number), 1)))

    def _delete_selected_element(self) -> None:
        element_id = self.controller.selected_id
        if element_id:
            self.controller.remove_element(element_id)

    def _nudge(self, dx: float, dy: float) -> None:
        element_id = self.controller.selected_id
        if element_id:
            self.controller.nudge_element(element_id, dx, dy)

    # ==================================================================
    # Documento y página
    # ==================================================================
    def _on_document_changed(self, entry: DocumentEntry | None) -> None:
        has = entry is not None and entry.is_usable()
        self.canvas_stack.setCurrentIndex(1 if has else 0)
        for widget in (self.zoom_in_button, self.zoom_out_button,
                       self.fit_page_button, self.fit_width_button,
                       self.original_button, self.final_preview_button,
                       self.prev_page_button, self.next_page_button):
            widget.setEnabled(has)

        if entry is None:
            self.canvas_empty.set_texts("Arrastra aquí tus PDFs",
                                        "También puedes soltar una carpeta completa")
            self.page_label.setText("–")
            self.page_info_label.setText("")
            self.output_panel.set_sample_source(None)
            self.pages_panel.set_page_count(0)
            return
        if not has:
            self.canvas_empty.set_texts(
                entry.name,
                entry.metadata_error or "Este documento no se puede previsualizar.")
            self.page_label.setText("–")
            return

        geometry = self.controller.page_geometry()
        self.page_view.set_document(
            entry.path, entry.page_count, geometry,
            page_index=self.controller.page_index)
        for item in self.page_view.page_scene.element_items():
            item.set_page_geometry(geometry)
            item.setVisible(self._item_should_be_visible(
                self.controller.element(item.element_id)))
        self.inspector_panel.set_page_geometry(geometry)
        self.output_panel.set_sample_source(entry.path)
        self.pages_panel.set_page_count(entry.page_count)
        self._update_page_labels()
        self._update_geometry_label()
        # El texto con variables cambia de contenido según el documento.
        for element in self.controller.elements:
            if isinstance(element, TextElement):
                self._request_text_preview(element)

    def _on_page_changed(self, index: int) -> None:
        self.page_view.set_page_index(index)
        geometry = self.controller.page_geometry()
        self.page_view.set_page_geometry(geometry)
        for item in self.page_view.page_scene.element_items():
            item.set_page_geometry(geometry)
            # Cada página muestra solo los sellos que le tocan.
            item.setVisible(self._item_should_be_visible(
                self.controller.element(item.element_id)))
        self.inspector_panel.set_page_geometry(geometry)
        self._update_page_labels()
        self._update_geometry_label()

    def _next_page(self) -> None:
        self.controller.set_page_index(self.controller.page_index + 1)

    def _previous_page(self) -> None:
        self.controller.set_page_index(self.controller.page_index - 1)

    def _toggle_placement_mode(self) -> None:
        mode = (BatchPlacementMode.PER_DOCUMENT
                if self.controller.placement_mode is BatchPlacementMode.SAME_POSITION
                else BatchPlacementMode.SAME_POSITION)
        self.controller.set_placement_mode(mode)

    def _set_placement_mode_button(self, mode: BatchPlacementMode) -> None:
        mode = BatchPlacementMode(mode)
        if mode is BatchPlacementMode.SAME_POSITION:
            self.placement_mode_button.setText("Misma posición")
            self.placement_mode_button.setToolTip(
                "Colocación en el lote: una misma posición para todos los PDFs.\n"
                "Haz clic para ajustar cada documento por separado.")
        else:
            self.placement_mode_button.setText("Por documento")
            self.placement_mode_button.setToolTip(
                "Colocación en el lote: cada PDF conserva su posición y página.\n"
                "Haz clic para volver a una misma posición para todos.")

    def _update_page_labels(self) -> None:
        entry = self.controller.entry
        if entry is None or not entry.page_count:
            self.page_label.setText("–")
            return
        index = self.controller.page_index
        self.page_label.setText(f"Página {index + 1} de {entry.page_count}")
        self.prev_page_button.setEnabled(index > 0)
        self.next_page_button.setEnabled(index < entry.page_count - 1)

        geometry = self.controller.page_geometry()
        info = describe_page_size(geometry.width, geometry.height)
        if geometry.rotation:
            info += f"  ·  girada {geometry.rotation}°"
        self.page_info_label.setText(info)

    def _on_zoom_changed(self, zoom: float) -> None:
        self.zoom_label.setText(f"{zoom * 100:.0f} %")

    def _update_geometry_label(self) -> None:
        element = self.controller.selected
        if element is None:
            self.geometry_label.setText("")
            return
        text = PlacementEngine.describe(element.placement,
                                        self.controller.page_geometry(),
                                        self.controller.natural_aspect(element),
                                        self.controller.unit)
        if not PlacementEngine.fits_in_page(element.placement,
                                            self.controller.page_geometry(),
                                            self.controller.natural_aspect(element)):
            text += "    ⚠ sobresale de la página"
        if not self.controller.element_applies_to_page(element):
            # Si el elemento no se dibuja, hay que decir por qué; un sello que
            # desaparece sin explicación parece un fallo.
            text = (f"⚠ '{element.name}' "
                    f"{self.controller.element_page_label(element)}")
        self.geometry_label.setText(text)

    def _on_selection_changed(self, element_id: object) -> None:
        element = self.controller.element(element_id if isinstance(element_id, str)
                                         else None)
        self.page_view.select_element(element.id if element else None)
        self.elements_panel.select(element.id if element else None)
        self.inspector_panel.set_element(
            element, self.controller.natural_aspect(element) if element else None)
        if element is not None:
            self._refresh_inspector_content(element)
            self.pages_panel.set_element(element.id, element.pages)
            self._jump_to_element_page(element)
        else:
            self.pages_panel.set_element(None, self.pages_panel.current_selection())
        self._refresh_stamps()
        self._update_geometry_label()

    def _jump_to_element_page(self, element) -> None:
        """Lleva el visor a la página del elemento que se acaba de seleccionar.

        Si no, seleccionar un sello que va en la página 1 mientras se mira la
        página 3 no muestra nada y parece que el elemento se ha perdido.
        """
        entry = self.controller.entry
        if entry is None or entry.info is None:
            return
        resolution = element.pages.resolve(entry.info.page_count,
                                           self.controller.missing_page_policy)
        if resolution.index is None or resolution.index == self.controller.page_index:
            return
        self.controller.set_page_index(resolution.index)

    # ==================================================================
    # Vistas comparativas
    # ==================================================================
    def _on_original_toggled(self, hidden: bool) -> None:
        self.original_button.set_icon_name("eye" if hidden else "eye-off")
        if hidden and self.final_preview_button.isChecked():
            self.final_preview_button.setChecked(False)
        for item in self.page_view.page_scene.element_items():
            element = self.controller.element(item.element_id)
            item.setVisible(self._item_should_be_visible(element))

    def _on_final_preview_toggled(self, enabled: bool) -> None:
        if enabled and self.original_button.isChecked():
            self.original_button.setChecked(False)
        if enabled and not self.controller.active_elements:
            self.final_preview_button.setChecked(False)
            self._show_toast("Añade un elemento para ver el resultado.", "info")
            return
        self.page_view.set_final_preview(enabled, self.controller.active_elements,
                                        self.controller.missing_page_policy)
        if not enabled:
            for item in self.page_view.page_scene.element_items():
                element = self.controller.element(item.element_id)
                item.setVisible(self._item_should_be_visible(element))
        self._show_toast(
            "Vista previa final: es la página realmente estampada." if enabled
            else "Vuelves al modo de edición.", "info", 1800)

    # ==================================================================
    # Acciones de archivo
    # ==================================================================
    def _add_files(self) -> None:
        start = (self.controller.settings.folder("last_pdf_folder")
                 or str(Path.home()))
        files, _ = QFileDialog.getOpenFileNames(
            self, "Añadir documentos PDF", start, "Documentos PDF (*.pdf)")
        if files:
            self.controller.add_paths(files)

    def _add_folder(self) -> None:
        start = (self.controller.settings.folder("last_pdf_folder")
                 or str(Path.home()))
        folder = QFileDialog.getExistingDirectory(self, "Añadir una carpeta", start)
        if folder:
            self.controller.add_paths_async([folder])

    @staticmethod
    def _split_dropped(paths: list) -> tuple[list, list]:
        """Separa lo soltado en documentos (y carpetas) e imágenes."""
        pdfs, images = [], []
        for raw in paths:
            path = Path(raw)
            if path.is_dir() or path.suffix.lower() == ".pdf":
                pdfs.append(raw)
            elif path.suffix.lower() in SUPPORTED_SUFFIXES:
                images.append(raw)
        return pdfs, images

    def _on_paths_dropped(self, paths: list) -> None:
        """Reparte lo que se ha soltado: PDFs a la lista, imágenes a los sellos."""
        pdfs, images = self._split_dropped(paths)
        if pdfs:
            if any(Path(path).is_dir() for path in pdfs):
                self.controller.add_paths_async(pdfs)
            else:
                self.controller.add_paths(pdfs)
        if images:
            created = self.controller.add_stamp_files(images)
            if created and not self.controller.elements:
                self._apply_stamp_on_current_page(created[0])

    def _apply_stamp_on_current_page(self, stamp_id: str):
        """Coloca desde la biblioteca en la página que se está viendo."""
        page_number = (self.controller.page_index + 1
                       if self.controller.entry is not None else None)
        return self.controller.apply_stamp(stamp_id, page_number=page_number)

    def _on_library_stamp_drop(self, stamp_id: str, point: object) -> None:
        """Crea una capa al arrastrar un sello guardado sobre el documento."""
        if point is None:
            self._show_toast("Suelta la firma dentro de la página.", "info")
            return
        target = self.controller.apply_stamp(
            stamp_id, page_number=self.controller.page_index + 1,
            force_new=True)
        if target is not None:
            self._move_element_to_point(target, point)

    def _on_canvas_drop(self, paths: list, point: object) -> None:
        """Algo se ha soltado sobre la página.

        Una imagen soltada encima del documento crea el sello **justo ahí**, que
        es lo que uno espera al apuntar a un sitio concreto. Un PDF se añade a la
        lista como en cualquier otra parte de la ventana.
        """
        pdfs, images = self._split_dropped(paths)
        if pdfs:
            if any(Path(path).is_dir() for path in pdfs):
                self.controller.add_paths_async(pdfs)
            else:
                self.controller.add_paths(pdfs)
        if not images:
            return

        created = self.controller.add_stamp_files(images)
        if not created:
            return
        target = self.controller.apply_stamp(
            created[0], page_number=self.controller.page_index + 1,
            force_new=True)
        if point is None or target is None:
            return
        self._move_element_to_point(target, point)

    def _move_element_to_point(self, target, point: object) -> None:
        placement = PlacementEngine.move_center_to(
            target.placement, point.x(), point.y(),
            self.controller.page_geometry(),
            self.controller.natural_aspect(target))
        self.controller.commit_placement(target.id, placement,
                                         text="Colocar el sello")

    def _add_image_element(self) -> None:
        start = (self.controller.settings.folder("last_image_folder")
                 or str(Path.home()))
        files, _ = QFileDialog.getOpenFileNames(
            self, "Elegir la imagen de la firma o el sello", start, IMAGE_FILTER)
        if not files:
            return
        created = self.controller.add_stamp_files(files)
        if created:
            self._apply_stamp_on_current_page(created[0])

    def _add_stamp_files(self) -> None:
        start = (self.controller.settings.folder("last_image_folder")
                 or str(Path.home()))
        files, _ = QFileDialog.getOpenFileNames(
            self, "Añadir sellos a la biblioteca", start, IMAGE_FILTER)
        if files:
            self.controller.add_stamp_files(files)

    def _paste_stamp(self) -> None:
        stamp_id = self.controller.paste_stamp_from_clipboard()
        if stamp_id:
            self._apply_stamp_on_current_page(stamp_id)

    def _change_element_image(self, element_id: str) -> None:
        start = (self.controller.settings.folder("last_image_folder")
                 or str(Path.home()))
        path, _ = QFileDialog.getOpenFileName(
            self, "Elegir otra imagen", start, IMAGE_FILTER)
        if path:
            self.controller.change_element_image(element_id, Path(path))

    def _open_white_removal(self, element_id: str) -> None:
        element = self.controller.element(element_id)
        if not isinstance(element, ImageElement) or not element.image_path:
            return
        dialog = WhiteRemovalDialog(Path(element.image_path),
                                    element.white_removal, self)
        if dialog.exec() == WhiteRemovalDialog.DialogCode.Accepted:
            self.controller.update_white_removal(element_id, dialog.result_settings())

    def _choose_output_folder(self) -> bool:
        """Pide la carpeta de destino. Devuelve si el usuario ha elegido una."""
        start = (self.controller.settings.folder("last_output_folder")
                 or self.controller.output.folder or str(Path.home()))
        folder = QFileDialog.getExistingDirectory(
            self, "Elegir la carpeta donde guardar los PDFs firmados", start)
        if not folder:
            return False
        self.controller.set_output_folder(folder)
        self.output_panel.set_config(self.controller.output)
        return True

    def _open_output_folder(self) -> None:
        folder = self.controller.output_folder_for_current()
        if folder is None:
            self._show_toast("Todavía no hay una carpeta de destino.", "info")
            return
        if not Path(folder).is_dir():
            self._show_toast("La carpeta de destino aún no existe.", "info")
            return
        reveal.open_folder(folder)

    # ==================================================================
    # Plantillas, configuración y registro
    # ==================================================================
    def _on_template_selected(self, index: int) -> None:
        if index <= 0:
            return
        self.controller.load_template(self.template_combo.itemText(index))

    def _open_templates(self) -> None:
        dialog = TemplateManagerDialog(self.controller.templates.names(),
                                      self.controller.template_name, self)
        self._template_dialog = dialog
        dialog.save_requested.connect(
            lambda name: self.controller.save_template(name))
        dialog.load_requested.connect(self.controller.load_template)
        dialog.delete_requested.connect(self.controller.delete_template)
        dialog.export_requested.connect(self.controller.export_template)
        dialog.import_requested.connect(self.controller.import_template)
        dialog.exec()
        self._template_dialog = None

    def _open_settings(self) -> None:
        dialog = SettingsDialog(
            self.controller.settings, self.controller.log, self,
            credentials=self.controller.updater.credentials)
        dialog.theme_changed.connect(self._apply_theme)
        dialog.unit_changed.connect(self._apply_unit)
        dialog.show_log_requested.connect(self._open_log)
        dialog.show_history_requested.connect(self._open_history)
        dialog.check_updates_requested.connect(
            lambda: self.controller.check_for_updates(manual=True))
        dialog.exec()
        self._apply_guide_settings()
        self.controller.engine.max_stamp_dpi = self.controller.settings.max_stamp_dpi

    def _open_log(self) -> None:
        if self._log_dialog is None:
            self._log_dialog = LogDialog(self.controller.log, self)
        self._log_dialog.reload()
        self._log_dialog.show()
        self._log_dialog.raise_()

    def _open_history(self) -> None:
        if self._history_dialog is None:
            self._history_dialog = HistoryDialog(self.controller.history, self)
        self._history_dialog.reload()
        self._history_dialog.show()
        self._history_dialog.raise_()

    def _cycle_theme(self) -> None:
        current = self.controller.settings.theme
        nxt = {Theme.SYSTEM: Theme.LIGHT, Theme.LIGHT: Theme.DARK,
               Theme.DARK: Theme.SYSTEM}[current]
        self._apply_theme(nxt)
        self._show_toast(f"Tema: {Theme.LABELS[nxt]}", "info", 1500)

    def _apply_theme(self, value: str) -> None:
        self.controller.settings.theme = value
        app = QApplication.instance()
        if app is not None:
            theme.apply_theme(app, value)
        from .widgets import refresh_icons
        refresh_icons(self)
        self._refresh_logo()
        self._refresh_stamps()
        self.page_view.page_scene.update()
        self.page_view.viewport().update()

    def _apply_unit(self, unit: Unit) -> None:
        self.controller.set_unit(unit)
        self.inspector_panel.set_unit(unit)
        self._update_geometry_label()

    # ==================================================================
    # Proceso del lote
    # ==================================================================
    def _on_readiness(self, ready: bool, reason: str) -> None:
        count = len(self.controller.documents.usable_paths())
        self.process_button.setEnabled(ready)
        if count > 1:
            self.process_button.setText(f"Firmar y exportar {count} PDFs")
        elif count == 1:
            self.process_button.setText("Firmar y exportar 1 PDF")
        else:
            self.process_button.setText("Firmar y exportar")

        if not ready:
            self.status_label.setText(reason)
            self.status_label.setObjectName("Warning")
        elif self.controller.needs_output_folder():
            # Se puede pulsar: la carpeta se pregunta en ese momento.
            self.status_label.setText(
                f"{count} documentos listos. Al pulsar se te preguntará "
                "en qué carpeta guardarlos.")
            self.status_label.setObjectName("Hint")
        else:
            elements = len(self.controller.active_elements)
            unit = "elemento" if elements == 1 else "elementos"
            self.status_label.setText(
                f"Listo: {elements} {unit} sobre {count} documentos. "
                "Los originales no se modifican.")
            self.status_label.setObjectName("Hint")
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)

    def _on_process(self) -> None:
        """Firma y exporta. Si falta la carpeta de destino, la pregunta."""
        if self.controller.batch_running:
            return
        problems = self.controller.blocking_problems()
        if problems:
            self._show_toast(problems[0], "warning")
            return
        if self.controller.needs_output_folder():
            if not self._choose_output_folder():
                return          # el usuario ha cancelado el diálogo
        self.controller.start_batch()

    def _process_again(self) -> None:
        self._hide_progress()
        self.controller.documents.reset_statuses()
        QTimer.singleShot(60, self._on_process)

    def _on_batch_started(self, total: int) -> None:
        self.progress_panel.start(total)
        self.progress_panel.center_in(self)
        self._set_editing_enabled(False)

    def _on_batch_progress(self, progress: BatchProgress) -> None:
        self.progress_panel.update_progress(progress)

    def _on_batch_finished(self, report: BatchReport) -> None:
        self._set_editing_enabled(True)
        self.progress_panel.show_result(report)
        self.progress_panel.center_in(self)
        if self.controller.settings.get("open_folder_when_done") and report.succeeded:
            self._open_output_folder()

    def _on_batch_failed(self, message: str) -> None:
        self._set_editing_enabled(True)
        self.progress_panel.hide()
        QMessageBox.warning(self, "No se ha podido procesar", message)

    def _on_update_ready(self, prepared) -> None:
        """Instala al momento si no hay trabajo abierto; si lo hay, al cerrar."""
        self._pending_update = prepared
        if (not self.controller.documents.rowCount()
                and not self.controller.batch_running
                and not self.controller.has_unsaved_changes):
            self._show_toast(
                f"Actualización {prepared.info.version} verificada. Reiniciando…",
                "success", 5000)
            QTimer.singleShot(900, self._install_pending_update)
        else:
            self._show_toast(
                f"Actualización {prepared.info.version} lista; se instalará al cerrar.",
                "success", 6000)

    def _install_pending_update(self, *, closing: bool = False) -> bool:
        if self._pending_update is None or self._update_install_started:
            return False
        # Entre la descarga y el temporizador de reinicio el usuario todavía
        # puede empezar a editar. En ese caso se aplaza hasta que cierre y haya
        # elegido Guardar o Descartar en el aviso correspondiente.
        if self.controller.has_unsaved_changes and not closing:
            self._show_toast(
                f"Actualización {self._pending_update.info.version} lista; "
                "se instalará al cerrar.", "success", 6000)
            return False
        if not self.controller.install_update(self._pending_update):
            return False
        self._update_install_started = True
        app = QApplication.instance()
        if app is not None:
            QTimer.singleShot(250, app.quit)
        return True

    def _set_editing_enabled(self, enabled: bool) -> None:
        for widget in (self.documents_panel, self.elements_panel,
                       self.placement_mode_button,
                       self.inspector_panel, self.pages_panel, self.stamps_panel,
                       self.output_panel, self.process_button,
                       self.template_combo, self.template_button):
            widget.setEnabled(enabled)

    def _hide_progress(self) -> None:
        self.progress_panel.hide()

    def _show_errors(self) -> None:
        report = self.progress_panel.report()
        if report is None:
            return
        ErrorsDialog(report, self).exec()

    # ==================================================================
    # Avisos y eventos de ventana
    # ==================================================================
    def _show_toast(self, text: str, kind: str = "info",
                    duration: int = 2600) -> None:
        self.toast.show_message(text, kind=kind, duration=duration)

    def resizeEvent(self, event: QResizeEvent) -> None:        # noqa: N802
        super().resizeEvent(event)
        if self.progress_panel.isVisible():
            self.progress_panel.center_in(self)

    def _save_before_close(self) -> bool:
        """Guarda la configuración actual y devuelve si se puede cerrar."""
        name = (self.controller.template_name.strip()
                if self.controller.can_update_active_template else "")
        if not name:
            suggested = self.controller.templates.unique_name("Mi plantilla")
            name, accepted = QInputDialog.getText(
                self, "Guardar antes de salir", "Nombre de la plantilla:",
                text=suggested)
            if not accepted:
                return False
            name = name.strip()
            if not name:
                QMessageBox.warning(
                    self, "Falta el nombre",
                    "Escribe un nombre para guardar la plantilla.")
                return False
        # Una plantilla ya guardada puede quedar vacía si el usuario ha
        # eliminado todos sus elementos; ese cambio también debe conservarse.
        return self.controller.save_template(name, allow_empty=True)

    def _confirm_close_with_unsaved_changes(self) -> bool:
        """Pregunta Guardar/Descartar/Cancelar cuando hay trabajo pendiente."""
        if not self.controller.has_unsaved_changes:
            return True

        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle("Cambios sin guardar")
        dialog.setText("La configuración actual tiene cambios sin guardar.")
        dialog.setInformativeText(
            "Puedes guardarla como plantilla antes de salir.")
        dialog.setStandardButtons(
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel)
        dialog.setDefaultButton(QMessageBox.StandardButton.Save)
        dialog.setEscapeButton(QMessageBox.StandardButton.Cancel)
        dialog.button(QMessageBox.StandardButton.Save).setText("Guardar")
        dialog.button(QMessageBox.StandardButton.Discard).setText("Descartar")
        dialog.button(QMessageBox.StandardButton.Cancel).setText("Cancelar")

        answer = QMessageBox.StandardButton(dialog.exec())
        if answer is QMessageBox.StandardButton.Save:
            return self._save_before_close()
        return answer is QMessageBox.StandardButton.Discard

    def closeEvent(self, event: QCloseEvent) -> None:          # noqa: N802
        if self.controller.batch_running:
            answer = QMessageBox.question(
                self, "Proceso en curso",
                "Se está procesando un lote. Si cierras ahora se detendrá "
                "después del documento actual.\n\n"
                "Los documentos ya generados se conservan.",
                QMessageBox.StandardButton.Cancel
                | QMessageBox.StandardButton.Close,
                QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Close:
                event.ignore()
                return
        if not self._confirm_close_with_unsaved_changes():
            event.ignore()
            return
        if self._pending_update is not None and not self._update_install_started:
            self._install_pending_update(closing=True)
        self._save_state()
        # Se cortan las conexiones antes de destruir los widgets: el
        # controlador vive más que la ventana y, si sigue emitiendo, Qt avisa de
        # que el objeto C++ ya no existe.
        for signal in (self.controller.undo_stack.canUndoChanged,
                       self.controller.undo_stack.canRedoChanged,
                       self.controller.undo_stack.undoTextChanged,
                       self.controller.undo_stack.redoTextChanged,
                       self.controller.undo_stack.indexChanged,
                       self.controller.readiness_changed,
                       self.controller.elements_changed,
                       self.controller.element_changed,
                       self.controller.selection_changed,
                       self.controller.document_changed,
                       self.controller.page_changed,
                       self.controller.message,
                       self.controller.templates_changed,
                       self.controller.stamps_changed,
                       self.controller.output_changed,
                       self.controller.placement_mode_changed,
                       self.controller.discovery_progress,
                       self.controller.update_ready):
            try:
                signal.disconnect()
            except (RuntimeError, TypeError):
                pass
        self.controller.shutdown()
        super().closeEvent(event)
