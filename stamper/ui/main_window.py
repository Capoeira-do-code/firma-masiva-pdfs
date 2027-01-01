"""Ventana principal: una sola ventana para todo el trabajo.

Reparto de la pantalla, de izquierda a derecha: la cola de documentos, el visor
donde se coloca el sello y la columna de ajustes. La barra inferior permite
elegir el modo de colocación y exportar el lote.

Esta clase no manipula PDFs. Traduce gestos de la interfaz en llamadas al
``AppController`` y refleja en los widgets lo que el controlador informa.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QLocale, Qt, QTimer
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
from .i18n import LANGUAGES, set_language, tr
from .language_dialog import LanguageCombo
from .menus import MainMenuBar
from .tutorial import TutorialDialog, TOPICS
from .unsaved_dialog import UnsavedDialog
from .signature_dialog import SignatureImportDialog
from .ink_dialog import InkDialog
from .canvas_items import ElementItem
from .canvas_view import PageView
from .controller import AppController
from .dialogs import (ErrorsDialog, HistoryDialog, LogDialog, SettingsDialog,
                      TemplateManagerDialog, WhiteRemovalDialog)
from .documents_model import DocumentEntry
from .editor_controls import ExportArea, StepIndicator, ViewerBar, ZoomMenu
from .panels.documents_panel import DocumentsPanel
from .panels.elements_panel import ElementsPanel
from .panels.inspector_panel import InspectorPanel
from .panels.insert_panel import DrawButton, EditorSwitch, InsertPanel
from .panels.output_panel import OutputPanel
from .panels.progress_panel import ProgressPanel
from .panels.stamps_panel import StampsPanel
from .panels.start_panel import Cover, StartPanel, Workspace
from .theme import Space
from .widgets import DropZone, FileNameLabel, IconButton, LabeledButton, PageNumber, Toast
from .window_chrome import WindowHeader, configure_title
from .workers import ImagePreviewTask, PreviewTask, TextPreviewTask


def image_filter() -> str:
    formats = " ".join(f"*{s}" for s in sorted(SUPPORTED_SUFFIXES))
    return tr("Imágenes ({0});;Todos los archivos (*)", formats)


NUDGE_PT = 1.0
NUDGE_BIG_PT = mm_to_pt(2.0)


class MainWindow(QMainWindow):
    """La ventana de la aplicación."""

    def __init__(self, controller: AppController) -> None:
        super().__init__()
        self.controller = controller
        self._tutorial: TutorialDialog | None = None
        set_language(controller.settings.language)
        self._previews: dict[str, PreviewTask] = {}
        self._images: dict[str, tuple[tuple, QPixmap]] = {}
        self._last_batch_size = 0
        self._discovering = False
        self._library_open = False
        self._closing = False
        self._log_dialog: LogDialog | None = None
        self._history_dialog: HistoryDialog | None = None
        self._template_dialog: TemplateManagerDialog | None = None
        self._settings_dialog: SettingsDialog | None = None
        self._pending_update = None
        self._update_install_started = False

        self.integrated_title = configure_title(self, APP_NAME)
        self.setMinimumSize(1000, 620)
        available = self.screen().availableGeometry()
        self.resize(min(1440, available.width()), min(900, available.height() - 52))

        self._build_ui()
        self._build_shortcuts()
        self._connect_controller()
        self._connect_panels()
        self._restore_state()
        self._refresh_all()
        QTimer.singleShot(1500, self, self.controller.check_for_updates)

    # ==================================================================
    # Construcción de la interfaz
    # ==================================================================
    def _build_ui(self) -> None:
        QApplication.setLayoutDirection(QLocale(self.controller.settings.language).textDirection())
        self._workspace_mode = None
        central = Workspace(self)
        spread = QHBoxLayout(central)
        spread.setContentsMargins(0, 0, 0, 0)
        spread.setSpacing(0)
        layout = QVBoxLayout()
        layout.setSpacing(0)
        spread.addLayout(layout, 1)
        self.cover = Cover()
        spread.addWidget(self.cover, 1)

        self.header = self._build_header()
        layout.addWidget(self.header)
        self.start = StartPanel()
        layout.addWidget(self.start, 1)
        self.library_view = self._build_library_view()
        layout.addWidget(self.library_view, 1)

        self.splitter = QSplitter(Qt.Orientation.Horizontal, central)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(1)

        self.documents_panel = DocumentsPanel(self.controller.documents, self.splitter,
                                              pool=self.controller.pdf_pool)
        self.documents_panel.setMinimumWidth(212)
        self.documents_panel.setMaximumWidth(460)
        self.splitter.addWidget(self.documents_panel)

        self.splitter.addWidget(self._build_center())
        self.splitter.addWidget(self._build_inspector_column())
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)
        self._panel_sizes = [258, 710, 386]
        self.splitter.setSizes(self._panel_sizes)
        layout.addWidget(self.splitter, 1)

        self.footer = self._build_footer()
        layout.addWidget(self.footer)
        self.setCentralWidget(central)
        self._sync_workspace()

        # Capas: progreso y avisos breves.
        self.progress_panel = ProgressPanel(self)
        self.toast = Toast(self)

    def _build_header(self) -> QWidget:
        header = WindowHeader(self)
        header.setObjectName("Header")
        header.setFixedHeight(60)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(Space.MD, Space.SM, Space.MD, Space.SM)
        layout.setSpacing(Space.SM)

        self._logo = QLabel(header)
        layout.addWidget(self._logo)

        title = QLabel(APP_NAME, header)
        title.setObjectName("Title")
        layout.addWidget(title)

        self.edit_tools = QWidget(header)
        tools = QHBoxLayout(self.edit_tools)
        tools.setContentsMargins(Space.LG, 0, 0, 0)
        tools.setSpacing(Space.XS)
        layout.addWidget(self.edit_tools, 1)
        self.template_combo = QComboBox(header)
        self.template_combo.setMinimumWidth(130)
        self.template_combo.setMinimumContentsLength(16)
        self.template_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.template_combo.setToolTip(
            tr("Carga una configuración guardada: elementos, posición, páginas y salida"))
        self.template_combo.activated.connect(self._on_template_selected)
        tools.addWidget(self.template_combo)

        self.template_button = IconButton("template", tr("Administrar plantillas (Ctrl+S para guardar)"), header)
        self.template_button.clicked.connect(self._open_templates)
        tools.addWidget(self.template_button)
        tools.addSpacing(Space.SM)
        self.filename = FileNameLabel()
        self.filename.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tools.addWidget(self.filename, 1)
        tools.addSpacing(Space.SM)

        self.undo_button = IconButton("undo", tr("Deshacer (Ctrl+Z)"), header)
        self.undo_button.clicked.connect(self.controller.undo_stack.undo)
        self.redo_button = IconButton("redo", tr("Rehacer (Ctrl+Shift+Z)"), header)
        self.redo_button.clicked.connect(self.controller.undo_stack.redo)
        tools.addWidget(self.undo_button)
        tools.addWidget(self.redo_button)
        divider = QFrame(header)
        divider.setObjectName("Separator")
        divider.setFixedSize(1, 18)
        tools.addSpacing(Space.SM)
        tools.addWidget(divider)
        self.header_space = QWidget(header)
        layout.addWidget(self.header_space, 1)
        self.tutorial_button = LabeledButton("book", tr("Tutorial"), header)
        self.tutorial_button.setObjectName("Tutorial")
        self.tutorial_menu = QMenu(self.tutorial_button)
        for index, (name, _steps) in enumerate(TOPICS):
            action = self.tutorial_menu.addAction(tr(name))
            action.triggered.connect(lambda _checked=False, i=index: self._open_tutorial(i))
        self.tutorial_button.setMenu(self.tutorial_menu)
        layout.addWidget(self.tutorial_button)

        self.language_combo = LanguageCombo(header)
        self.language_combo.setCurrentIndex(
            self.language_combo.findData(self.controller.settings.language))
        self.language_combo.currentIndexChanged.connect(self._change_language)
        layout.addWidget(self.language_combo)
        self.theme_button = IconButton("moon", tr("Cambiar entre claro y oscuro"), header)
        self.theme_button.clicked.connect(self._cycle_theme)
        layout.addWidget(self.theme_button)
        self.settings_button = IconButton("settings", tr("Configuración"), header)
        self.settings_button.clicked.connect(self._open_settings)
        layout.addWidget(self.settings_button)
        return header

    def _build_library_view(self) -> QWidget:
        view = QFrame()
        view.setObjectName("Library")
        layout = QVBoxLayout(view)
        layout.setContentsMargins(44, 0, 44, 0)
        layout.setSpacing(Space.LG)
        layout.addStretch()
        self.library_draw = DrawButton(self.cover.image)
        self.library_draw.set_compact(True)
        self.library_draw.clicked.connect(self._draw_signature)
        layout.addWidget(self.library_draw)
        actions = QHBoxLayout()
        actions.setContentsMargins(Space.MD, 0, Space.MD, 0)
        close = LabeledButton("close", tr("Cerrar"))
        close.clicked.connect(self._close_library)
        actions.addWidget(close)
        actions.addStretch()
        self.use_stamp_button = LabeledButton("signature", tr("Usar este sello"), primary=True)
        self.use_stamp_button.setEnabled(False)
        self.use_stamp_button.clicked.connect(self._use_library_stamp)
        actions.addWidget(self.use_stamp_button)
        layout.addLayout(actions)
        layout.addStretch()
        return view

    def _build_center(self) -> QWidget:
        container = QWidget(self.splitter)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # --- barra de herramientas del visor --------------------------
        self.canvas_toolbar = ViewerBar(container)
        top = QHBoxLayout(self.canvas_toolbar)
        top.setContentsMargins(4, 0, 4, 0)
        toolbar = QFrame()
        toolbar.setObjectName("PageTools")
        top.addWidget(toolbar)
        bar = QHBoxLayout(toolbar)
        bar.setContentsMargins(4, 0, 4, 0)
        bar.setSpacing(1)

        def divider() -> None:
            rule = QFrame()
            rule.setObjectName("Separator")
            rule.setFixedSize(1, 16)
            bar.addStretch()
            bar.addSpacing(3)
            bar.addWidget(rule)
            bar.addSpacing(3)
            bar.addStretch()

        self.zoom_out_button = IconButton("minus", tr("Reducir (Ctrl+-)"), toolbar)
        self.zoom_out_button.clicked.connect(lambda: self.page_view.zoom_out())
        self.zoom_label = ZoomMenu(toolbar)
        self.zoom_label.zoom_requested.connect(lambda value: self.page_view.set_zoom(value))
        self.zoom_label.fit_requested.connect(lambda mode: self.page_view.apply_fit(mode))
        self.zoom_in_button = IconButton("plus", tr("Ampliar (Ctrl++)"), toolbar)
        self.zoom_in_button.clicked.connect(lambda: self.page_view.zoom_in())
        self.fit_page_button = IconButton("fit-page", tr("Ajustar la página (Ctrl+0)"),
                                          toolbar)
        self.fit_page_button.clicked.connect(lambda: self.page_view.apply_fit("page"))
        self.fit_width_button = self.canvas_toolbar.fit_width
        self.fit_width_button.clicked.connect(lambda: self.page_view.apply_fit("width"))
        for widget in (self.zoom_out_button, self.zoom_label, self.zoom_in_button,
                       self.fit_page_button, self.fit_width_button):
            bar.addWidget(widget)

        divider()
        back = "chevron-right" if self.isRightToLeft() else "chevron-left"
        forward = "chevron-left" if self.isRightToLeft() else "chevron-right"
        self.prev_page_button = IconButton(back, tr("Página anterior"), toolbar)
        self.prev_page_button.clicked.connect(self._previous_page)
        self.page_label = PageNumber(toolbar)
        self.page_label.setMaximumWidth(110)
        self.next_page_button = IconButton(forward, tr("Página siguiente"), toolbar)
        self.next_page_button.clicked.connect(self._next_page)
        bar.addWidget(self.prev_page_button)
        bar.addWidget(self.page_label)
        bar.addWidget(self.next_page_button)

        divider()

        self.original_button = IconButton("eye-off", tr("Ocultar los sellos para ver el original"), toolbar, checkable=True)
        self.original_button.toggled.connect(self._on_original_toggled)
        self.final_preview_button = self.canvas_toolbar.preview
        self.final_preview_button.setToolTip(
            tr("Vista previa final: dibuja la página tal y como quedará una vez estampada"))
        self.final_preview_button.toggled.connect(self._on_final_preview_toggled)
        bar.addWidget(self.original_button)
        bar.addWidget(self.final_preview_button)
        for button in toolbar.findChildren(IconButton):
            button.setFixedSize(28, 30)
        layout.addWidget(self.canvas_toolbar)

        # --- visor o estado vacío -------------------------------------
        self.canvas_stack = QStackedWidget(container)

        self.canvas_empty = DropZone("file", tr("Arrastra aquí tus PDFs"),
                                     tr("También puedes soltar una carpeta completa"),
                                     accepts=(".pdf",))
        self.canvas_empty.clicked.connect(self._add_files)
        self.canvas_empty.files_dropped.connect(self._on_paths_dropped)
        self.canvas_empty.layout().addSpacing(Space.MD)
        empty_actions = QHBoxLayout()
        empty_actions.setSpacing(Space.SM)
        choose = LabeledButton("plus", tr("Elegir PDFs"), self.canvas_empty, primary=True)
        choose.clicked.connect(self._add_files)
        folder = LabeledButton("folder", tr("Abrir carpeta"), self.canvas_empty)
        folder.clicked.connect(self._add_folder)
        empty_actions.addStretch()
        empty_actions.addWidget(choose)
        empty_actions.addWidget(folder)
        empty_actions.addStretch()
        self.canvas_empty.layout().addLayout(empty_actions)
        empty_holder = QWidget()
        empty_layout = QVBoxLayout(empty_holder)
        empty_layout.setContentsMargins(Space.XXL, Space.XXL, Space.XXL, Space.XXL)
        empty_layout.addWidget(self.canvas_empty)
        self.canvas_stack.addWidget(empty_holder)

        self.page_view = PageView(self.controller.engine, container, pool=self.controller.pdf_pool)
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
        self.canvas_strip = strip = QFrame(container)
        strip.setObjectName("StatusStrip")
        strip.setFixedHeight(30)
        strip_layout = QHBoxLayout(strip)
        strip_layout.setContentsMargins(Space.SM, 0, Space.SM, 0)
        strip_layout.setSpacing(Space.SM)
        self.geometry_label = FileNameLabel()
        self.geometry_label.setStyleSheet("")
        self.geometry_label.setObjectName("Hint")
        self.geometry_label.setMinimumWidth(0)
        self.geometry_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.page_info_label = QLabel("", strip)
        self.page_info_label.setObjectName("Hint")
        strip_layout.addWidget(self.geometry_label, 1)
        strip_layout.addWidget(self.page_info_label)
        layout.addWidget(strip)
        return container

    def _build_inspector_column(self) -> QWidget:
        column = QFrame(self.splitter)
        column.setObjectName("Inspector")
        # El ancho mínimo lo marca el contenido: por debajo de esto, los
        # campos de márgenes y de tamaño se quedarían cortados.
        column.setMinimumWidth(368)
        column.setMaximumWidth(520)
        outer = QVBoxLayout(column)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.editor_switch = EditorSwitch()
        self.editor_switch.add.clicked.connect(self._show_insert)
        self.editor_switch.edit.clicked.connect(self._show_edit)
        self._last_edited_id: str | None = None
        outer.addWidget(self.editor_switch)
        self.inspector_scroll = scroll = QScrollArea(column)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        holder = QWidget()
        self.inspector_layout = holder_layout = QVBoxLayout(holder)
        holder_layout.setContentsMargins(0, 0, 0, 0)
        holder_layout.setSpacing(0)

        self.insert_panel = InsertPanel(self.cover.image)
        self.elements_panel = ElementsPanel(holder)
        self.inspector_panel = InspectorPanel(holder)
        self.pages_panel = self.inspector_panel.pages
        self.pages_panel.hide()
        self.stamps_panel = StampsPanel(holder)
        geometry = self.inspector_panel._geometry_card
        geometry.expanded.connect(lambda: self._reveal_section(geometry))
        for panel in (self.insert_panel, self.stamps_panel, self.elements_panel,
                      self.inspector_panel):
            holder_layout.addWidget(panel)
        holder_layout.addStretch(1)
        scroll.setWidget(holder)
        scroll.setMinimumHeight(106)
        outer.addWidget(scroll, 1)

        # El destino y el ejemplo de nombre siguen al alcance aunque se
        # desplace la lista de capas. En ventanas bajas se desplazan por separado.
        self.output_panel = OutputPanel(column, documents=self.controller.documents)
        self.output_panel.setProperty("output", True)
        self.export_area = ExportArea(self.output_panel)
        outer.addWidget(self.export_area)
        return column

    def _build_footer(self) -> QWidget:
        footer = QFrame(self)
        footer.setObjectName("Footer")
        footer.setFixedHeight(68)
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(Space.LG, Space.SM, Space.LG, Space.SM)
        layout.setSpacing(Space.MD)

        self.step_indicator = StepIndicator()
        layout.addWidget(self.step_indicator)
        status = QVBoxLayout()
        status.setSpacing(2)
        status.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(status, 1)
        self.step_label = QLabel(footer)
        self.step_label.setObjectName("Step")
        status.addWidget(self.step_label)
        self.status_label = QLabel("", footer)
        self.status_label.setObjectName("Hint")
        self.status_label.setWordWrap(True)
        self.status_label.setSizePolicy(QSizePolicy.Policy.Expanding,
                                       QSizePolicy.Policy.Preferred)
        status.addWidget(self.status_label)

        self.placement_mode_button = LabeledButton("layers", tr("Misma posición"), footer)
        self.placement_mode_button.clicked.connect(self._toggle_placement_mode)
        self.placement_mode_button.setObjectName("PositionMode")
        self.placement_mode_button.setFixedHeight(40)
        layout.addWidget(self.placement_mode_button)
        self.process_button = LabeledButton("signature", tr("Firmar y exportar"), footer,
                                           primary=True)
        self.process_button.setToolTip(
            tr("Firma todos los documentos de la lista y los guarda en la carpeta de destino (Ctrl+Entrar).\nSi todavía no has elegido carpeta, se pedirá al pulsar."))
        self.process_button.clicked.connect(self._on_process)
        self.process_button.setMinimumWidth(232)
        self.process_button.setFixedHeight(42)
        layout.addWidget(self.process_button)
        return footer

    # ==================================================================
    # Atajos
    # ==================================================================
    def _add_action(self, text: str, shortcut, slot, *,
                    target: QWidget | None = None) -> QAction:
        action = QAction(text, self)
        self._shortcuts.append(action)
        action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(slot)
        (target or self).addAction(action)
        if target is not None:
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        return action

    def _build_shortcuts(self) -> None:
        self._shortcuts: list[QAction] = []
        close_library = self._add_action(tr("Cerrar"), "Esc", self._close_library,
                                         target=self.library_view)
        close_library.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        if self.menuWidget() is None:
            self.setMenuBar(MainMenuBar(self))
        else:
            self.menuBar().rebuild()

        # Supr borra el elemento cuando el foco está en el lienzo; en la lista de
        # documentos, el propio panel quita los documentos seleccionados.
        self._add_action(tr("Eliminar elemento"), QKeySequence.StandardKey.Delete,
                         self._delete_selected_element, target=self.page_view)
        for key, dx, dy in (("Left", -NUDGE_PT, 0.0), ("Right", NUDGE_PT, 0.0),
                            ("Up", 0.0, -NUDGE_PT), ("Down", 0.0, NUDGE_PT)):
            self._add_action(tr("Mover {0}", key), key,
                             lambda _=False, x=dx, y=dy: self._nudge(x, y),
                             target=self.page_view)
        for key, dx, dy in (("Left", -NUDGE_BIG_PT, 0.0), ("Right", NUDGE_BIG_PT, 0.0),
                            ("Up", 0.0, -NUDGE_BIG_PT), ("Down", 0.0, NUDGE_BIG_PT)):
            self._add_action(tr("Mover mucho {0}", key), f"Shift+{key}",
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
        c.placement_mode_changed.connect(self._set_placement_mode_button)
        c.readiness_changed.connect(self._on_readiness)
        c.discovery_progress.connect(self._on_discovery)
        c.batch_started.connect(self._on_batch_started)
        c.batch_progress.connect(self._on_batch_progress)
        c.batch_finished.connect(self._on_batch_finished)
        c.batch_failed.connect(self._on_batch_failed)
        c.update_status.connect(self._on_update_status)
        c.update_ready.connect(self._on_update_ready)

        c.undo_stack.undoTextChanged.connect(
            lambda text: self.undo_button.setToolTip(
                tr("Deshacer {0} (Ctrl+Z)", text) if text else tr("Deshacer (Ctrl+Z)")))
        c.undo_stack.redoTextChanged.connect(
            lambda text: self.redo_button.setToolTip(
                tr("Rehacer {0} (Ctrl+Shift+Z)", text) if text else tr("Rehacer (Ctrl+Shift+Z)")))

    def _connect_panels(self) -> None:
        c = self.controller
        c.output_changed.connect(self.output_panel.set_config)
        c.discovery_progress.connect(self.documents_panel.set_discovery_progress)
        c.undo_stack.canUndoChanged.connect(self.undo_button.setEnabled)
        c.undo_stack.canRedoChanged.connect(self.redo_button.setEnabled)
        self.undo_button.setEnabled(c.undo_stack.canUndo())
        self.redo_button.setEnabled(c.undo_stack.canRedo())
        self.progress_panel.cancel_requested.connect(c.cancel_batch)
        self.progress_panel.close_requested.connect(self._hide_progress)
        self.progress_panel.open_folder_requested.connect(self._open_output_folder)
        self.progress_panel.show_errors_requested.connect(self._show_errors)
        self.progress_panel.process_again_requested.connect(self._process_again)

        d = self.documents_panel
        d.add_files_requested.connect(self._add_files)
        d.add_folder_requested.connect(self._add_folder)
        d.paths_dropped.connect(self._on_paths_dropped)
        d.selection_changed.connect(self.controller.select_document)
        d.cleared.connect(self.controller.cancel_imports)
        d.open_requested.connect(self.controller.open_document)
        d.reveal_requested.connect(self.controller.reveal_document)
        d.subfolders_toggled.connect(self.start.subfolders.setChecked)
        self.start.subfolders.setChecked(c.settings.include_subfolders)
        self.start.subfolders.toggled.connect(d.set_include_subfolders)
        self.start.subfolders.toggled.connect(
            lambda value: setattr(c.settings, "include_subfolders", value))
        self.centralWidget().files_dropped.connect(self._on_paths_dropped)
        for button in (self.start.files, self.start.headline, self.cover):
            button.clicked.connect(self._add_files)
        self.start.folder.clicked.connect(self._add_folder)
        self.start.signatures.clicked.connect(self._import_signatures)
        self.start.library.clicked.connect(self._open_library)
        self.start.templates.clicked.connect(self._open_templates)
        self.start.history.clicked.connect(self._open_history)
        self.stamps_panel.list.currentRowChanged.connect(
            lambda row: self.use_stamp_button.setEnabled(row >= 0))

        e = self.elements_panel
        e.element_selected.connect(self._edit_item)
        e.element_toggled.connect(self.controller.toggle_element)
        self.insert_panel.image.clicked.connect(self._add_image_element)
        self.insert_panel.text.clicked.connect(self._add_text_element)
        self.insert_panel.draw.clicked.connect(self._draw_signature)
        e.duplicate_requested.connect(self.controller.duplicate_element)
        e.delete_requested.connect(self.controller.remove_element)
        e.reorder_requested.connect(self.controller.reorder)
        e.rename_requested.connect(self.controller.rename_element)

        i = self.inspector_panel
        i.placement_preview.connect(self._preview_slider)
        i.placement_edited.connect(
            lambda eid, placement: self.controller.commit_placement(
                eid, placement, text=tr("Ajustar el elemento")))
        i.text_edited.connect(self.controller.update_text)
        i.font_edited.connect(self.controller.update_font)
        i.colour_edited.connect(self.controller.update_colour)
        i.image_change_requested.connect(self._change_element_image)
        i.white_removal_requested.connect(self._open_white_removal)
        i.center_requested.connect(self.controller.center_element)

        self.pages_panel.view_requested.connect(c.set_page_index)
        self.pages_panel.selection_edited.connect(c.update_pages)
        self.pages_panel.policy_edited.connect(self.controller.set_missing_page_policy)

        s = self.stamps_panel
        s.stamp_chosen.connect(self._apply_stamp_on_current_page)
        s.add_requested.connect(self._add_stamp_files)
        s.import_requested.connect(self._import_signatures)
        s.paste_requested.connect(self._paste_stamp)
        s.paths_dropped.connect(self.controller.add_stamp_files)
        s.edit_requested.connect(lambda stamp_id: self._draw_signature(edit_id=stamp_id))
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
            self._panel_sizes = sizes
            self.splitter.setSizes(sizes)
        self.documents_panel.set_include_subfolders(settings.include_subfolders)
        self.output_panel.set_config(self.controller.output)
        self._set_placement_mode_button(self.controller.placement_mode)
        self.pages_panel.set_policy(self.controller.missing_page_policy)
        self.inspector_panel.set_unit(settings.unit)
        self._apply_guide_settings()

    def _editor_sizes(self) -> list[int]:
        # Qt asigna un ancho provisional de 100 px al divisor aún oculto.
        if self.splitter.isVisible():
            self._panel_sizes = self.splitter.sizes()
        return self._panel_sizes

    def _save_state(self) -> None:
        settings = self.controller.settings
        settings.update({
            "window_geometry": bytes(self.saveGeometry().toBase64()).decode("ascii"),
            "splitter_sizes": self._editor_sizes(),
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
    def _open_library(self) -> None:
        self._library_open = True
        self._sync_workspace()

    def _close_library(self) -> None:
        self._library_open = False
        self._sync_workspace()

    def _use_library_stamp(self) -> None:
        stamp_id = self.stamps_panel.selected_id()
        if stamp_id:
            self._apply_stamp_on_current_page(stamp_id)

    def _on_discovery(self, active: bool, files: int, folders: int) -> None:
        if self._discovering != active:
            self._discovering = active
            self._sync_workspace()

    def _sync_workspace(self) -> None:
        home = not (self.controller.documents.rowCount() or self.controller.elements
                    or self._discovering)
        if not home:
            self._library_open = False
        mode = "library" if self._library_open else ("home" if home else "editor")
        if mode == self._workspace_mode:
            return
        if self._workspace_mode == "editor":
            self._editor_sizes()
        self._workspace_mode = mode

        # La biblioteca es la misma en la portada y en el inspector. Mover el
        # panel conserva la selección y evita decodificar dos veces cada imagen.
        panel = self.stamps_panel
        if self._library_open and panel.parentWidget() is not self.library_view:
            self.library_view.layout().insertWidget(2, panel)
            panel.set_standalone(True)
            panel.show()
        elif not self._library_open and panel.parentWidget() is self.library_view:
            index = self.inspector_layout.indexOf(self.insert_panel)
            self.inspector_layout.insertWidget(index + 1, panel)
            panel.set_standalone(False)
            panel.show()
        self.library_view.setVisible(self._library_open)
        self.start.setVisible(home and not self._library_open)

        self.header.setProperty("home", home)
        self.header.style().unpolish(self.header)
        self.header.style().polish(self.header)
        self.centralWidget().setAcceptDrops(home)
        margin = 24 if home else 16
        if self.integrated_title:
            # Los tres botones de macOS permanecen a la izquierda, incluso
            # al cambiar el idioma de la aplicación a uno de derecha a izquierda.
            inset = margin if home and self.isRightToLeft() else 88
            self.header.setFixedHeight(46)
            self.header.layout().setContentsMargins(inset, 0, margin, 4)
        else:
            self.header.setFixedHeight(78 if home else 56)
            self.header.layout().setContentsMargins(margin, 0, margin, 0)
        self.header_space.setVisible(home)
        self.cover.setVisible(home and not self.cover.image.isNull())
        for widget in (self.edit_tools, self.splitter, self.footer):
            widget.setVisible(not home)
        if not home:
            self.documents_panel.list_view.setFocus()
        elif self._library_open:
            target = panel.list if panel.list.count() else panel.import_button
            target.setFocus()
        else:
            self.start.files.setFocus()

    def _refresh_all(self) -> None:
        self._refresh_logo()
        self._refresh_templates()
        self._refresh_stamps()
        self._sync_elements()
        self._on_document_changed(self.controller.entry)
        self.controller.refresh_readiness()

    def _refresh_logo(self) -> None:
        ratio = self.devicePixelRatioF() or 1.0
        self._logo.setPixmap(icons.pixmap("signature", theme.active_palette().handle,
                                          33, ratio, 1.65))
        self.theme_button.set_icon_name(
            "sun" if theme.active_palette().dark else "moon")

    def _refresh_templates(self) -> None:
        entries = self.controller.templates.list()
        names = [entry.name for entry in entries]
        blocked = self.template_combo.blockSignals(True)
        self.template_combo.clear()
        self.template_combo.addItem(tr("Sin plantilla"), "")
        self.template_combo.addItems(names)
        current = self.controller.template_name
        if current and current in names:
            self.template_combo.setCurrentIndex(names.index(current) + 1)
        else:
            self.template_combo.setCurrentIndex(0)
        self.template_combo.blockSignals(blocked)
        if self._template_dialog is not None:
            self._template_dialog.refresh(entries, current)

    def _refresh_stamps(self) -> None:
        selected = self.controller.selected
        stamp_id = getattr(selected, "stamp_id", None) if selected else None
        self.stamps_panel.set_stamps(self.controller.library.stamps,
                                     stamp_id or self.stamps_panel.selected_id())

    # ==================================================================
    # Elementos y lienzo
    # ==================================================================
    def _sync_elements(self) -> None:
        """Pone los items del lienzo en correspondencia con los elementos."""
        self._sync_workspace()
        elements = self.controller.elements
        self._update_editor_mode()
        self.insert_panel.draw.set_compact(bool(elements))
        wanted = {e.id for e in elements}
        scene = self.page_view.page_scene

        for item in scene.element_items():
            if item.element_id not in wanted:
                scene.removeItem(item)
                self._images.pop(item.element_id, None)
                pending = self._previews.pop(item.element_id, None)
                if pending:
                    pending.cancelled.set()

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

        if self.page_view.final_preview:
            if self.controller.active_elements:
                self.page_view.set_final_preview(True, self.controller.active_elements,
                                                 self.controller.missing_page_policy)
            else:
                self.final_preview_button.setChecked(False)
        self.pages_panel.set_policy(self.controller.missing_page_policy)
        self._apply_guide_settings()
        self.elements_panel.set_elements(elements, self.controller.selected_id)
        self._refresh_selection()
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
            self._refresh_selection()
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
            cached = self._images.get(element.id)
            if cached and cached[0] == self._image_key(element):
                item.set_pixmap(cached[1])
                self.elements_panel.set_thumbnail(element.id, cached[1])
            else:
                self._images.pop(element.id, None)
                self.elements_panel.set_thumbnail(element.id, None)
                item.set_pixmap(None)
                item.set_placeholder(tr("Leyendo…"))
                self._queue_preview(element.id, ImagePreviewTask(element))
        elif isinstance(element, TextElement):
            self._request_text_preview(element)

    def _request_text_preview(self, element: TextElement) -> None:
        """Rasteriza el texto en segundo plano con el motor del PDF."""
        from ..core.variables import VariableContext
        source = self.controller.entry.path if self.controller.entry else None
        count = self.controller.entry.page_count if self.controller.entry else 1
        page = element.pages.resolve(max(count, 1), self.controller.missing_page_policy)
        context = VariableContext(
            source=source, page_number=(page.index or 0) + 1,
            page_count=max(count, 1), index=self.controller.batch_index,
            total=max(self.controller.documents.usable_count, 1))
        task = TextPreviewTask(self.controller.engine, element.copy(), 288.0, context)
        self._queue_preview(element.id, task)

    @staticmethod
    def _image_key(element: ImageElement) -> tuple:
        removal = element.white_removal
        return (element.image_path, removal.enabled, removal.tolerance, removal.softness)

    def _queue_preview(self, element_id: str, task: PreviewTask) -> None:
        previous = self._previews.get(element_id)
        if previous is not None:
            previous.cancelled.set()
        self._previews[element_id] = task
        task.signals.finished.connect(self._on_preview_ready)
        self.controller.pdf_pool.start(task, 1)

    def _on_preview_ready(self, element_id: str, task, image) -> None:
        if self._previews.get(element_id) is not task:
            return
        del self._previews[element_id]
        item = self.page_view.page_scene.item_for(element_id)
        element = self.controller.element(element_id)
        if item is None or element is None:
            return
        pixmap = QPixmap.fromImage(image) if image is not None else None
        item.set_pixmap(pixmap)
        self.elements_panel.set_thumbnail(element_id, pixmap)
        if isinstance(task, ImagePreviewTask):
            if pixmap is None:
                item.set_placeholder(tr("Imagen no disponible"))
            else:
                self._images[element_id] = (self._image_key(element), pixmap)
        elif pixmap is None:
            item.set_placeholder(tr("Texto no válido"))

    # --- gestos del lienzo ---------------------------------------------
    def _preview_slider(self, element_id: str, placement) -> None:
        """El arrastre solo cambia el dibujo. Al soltar se guarda un paso deshacible."""
        element = self.controller.element(element_id)
        item = self.page_view.page_scene.item_for(element_id)
        if element is not None and item is not None:
            preview = element.copy()
            preview.placement = placement
            item.set_element(preview)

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
        text = tr("Mover el elemento")
        if abs(before.width - after.width) > 1e-6:
            text = tr("Redimensionar el elemento")
        elif abs(before.rotation - after.rotation) > 1e-6:
            text = tr("Girar el elemento")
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
        heading = menu.addAction(element.name or tr("Elemento"))
        heading.setEnabled(False)

        page_menu = menu.addMenu(tr("Aplicar en página"))
        first = page_menu.addAction(tr("Primera"))
        last = page_menu.addAction(tr("Última"))
        visible_number = self.controller.page_index + 1
        current = page_menu.addAction(tr("Página visible ({0})", visible_number))
        specific = page_menu.addAction(tr("Página concreta…"))
        page_menu.addSeparator()
        policy_menu = page_menu.addMenu(tr("Si esa página no existe"))
        skip = policy_menu.addAction(tr("Omitir el elemento y avisar"))
        use_last = policy_menu.addAction(tr("Usar la última disponible"))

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
        duplicate = menu.addAction(tr("Duplicar"))
        change = (menu.addAction(tr("Cambiar imagen…"))
                  if isinstance(element, ImageElement) else None)
        delete = menu.addAction(tr("Eliminar elemento"))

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
                self, tr("Página concreta"), tr("Número de página:"), initial,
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
        element = self.controller.selected
        if self._item_should_be_visible(element):
            self.controller.remove_element(element.id)

    def _nudge(self, dx: float, dy: float) -> None:
        element = self.controller.selected
        if self._item_should_be_visible(element):
            self.controller.nudge_element(element.id, dx, dy)

    # ==================================================================
    # Documento y página
    # ==================================================================
    def _on_document_changed(self, entry: DocumentEntry | None) -> None:
        self.filename.set_name(entry.name if entry is not None else "")
        has = entry is not None and entry.is_usable()
        self.canvas_stack.setCurrentIndex(1 if has else 0)
        self.canvas_toolbar.setVisible(has)
        self.canvas_strip.setVisible(has)
        for widget in (self.zoom_in_button, self.zoom_out_button,
                       self.fit_page_button, self.fit_width_button,
                       self.original_button, self.final_preview_button,
                       self.prev_page_button, self.next_page_button):
            widget.setEnabled(has)

        if not has:
            self.page_view.set_document(None, 0)
            self.page_info_label.clear()
            self.geometry_label.set_name("")
            self.output_panel.set_sample_source(None)
            self._refresh_selection()
        if entry is None:
            self.canvas_empty.set_texts(tr("Arrastra aquí tus PDFs"),
                                        tr("También puedes soltar una carpeta completa"))
            self.page_label.set_page(0, 0)
            return
        if not has:
            self.canvas_empty.set_texts(
                entry.name,
                entry.metadata_error or tr("Leyendo documentos…"))
            self.page_label.set_page(0, 0)
            return

        geometry = self.controller.page_geometry()
        self.page_view.set_batch_context(self.controller.batch_index,
                                         self.controller.documents.usable_count)
        self.page_view.set_document(
            entry.path, entry.page_count, geometry,
            page_index=self.controller.page_index)
        for item in self.page_view.page_scene.element_items():
            item.set_page_geometry(geometry)
            item.setVisible(self._item_should_be_visible(
                self.controller.element(item.element_id)))
        self.inspector_panel.set_page_geometry(geometry)
        self.output_panel.set_sample_source(entry.path)
        self._update_page_labels()
        self._refresh_selection()
        self.page_view.select_element(self.controller.selected_id)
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
        self._refresh_selection()
        self.page_view.select_element(self.controller.selected_id)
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
            self.placement_mode_button.setText(tr("Misma posición"))
            self.placement_mode_button.setToolTip(
                tr("Colocación en el lote: una misma posición para todos los PDFs.\nHaz clic para ajustar cada documento por separado."))
        else:
            self.placement_mode_button.setText(tr("Por documento"))
            self.placement_mode_button.setToolTip(
                tr("Colocación en el lote: cada PDF conserva su posición y página.\nHaz clic para volver a una misma posición para todos."))

    def _update_page_labels(self) -> None:
        entry = self.controller.entry
        if entry is None or not entry.page_count:
            self.page_label.set_page(0, 0)
            return
        index = self.controller.page_index
        self.page_label.set_page(index + 1, entry.page_count)
        self.prev_page_button.setEnabled(index > 0)
        self.next_page_button.setEnabled(index < entry.page_count - 1)

        geometry = self.controller.page_geometry()
        info = describe_page_size(geometry.width, geometry.height)
        if geometry.rotation:
            info += tr("  ·  girada {0}°", geometry.rotation)
        self.page_info_label.setText(info)

    def _on_zoom_changed(self, zoom: float) -> None:
        self.zoom_label.setText(f"{zoom * 100:.0f} %")

    def _update_geometry_label(self) -> None:
        element = self.controller.selected
        if element is None:
            self.page_info_label.show()
            self.geometry_label.set_name("")
            return
        # Las coordenadas exactas se consultan en los ajustes avanzados.
        detail = PlacementEngine.describe(element.placement, self.controller.page_geometry(),
                                          self.controller.natural_aspect(element),
                                          self.controller.unit)
        notice = ""
        if not self.controller.element_applies_to_page(element):
            notice = self.controller.element_page_label(element)
        elif element.enabled and not PlacementEngine.fits_in_page(
                element.placement, self.controller.page_geometry(),
                self.controller.natural_aspect(element)):
            notice = tr("    ⚠ sobresale de la página").strip()
        # Con poco espacio la prioridad es el aviso. El nombre ya se ve en
        # Editar y no debe desplazar la advertencia fuera de la ventana.
        self.page_info_label.setVisible(not notice)
        self.geometry_label.set_name(notice or (element.name if element.enabled else ""))
        self.geometry_label.setToolTip(f"{element.name}\n{notice or detail}")

    def _show_insert(self) -> None:
        self.controller.select_element(None)
        self.stamps_panel.set_collapsed(False)

    def _show_edit(self) -> None:
        c = self.controller
        if c.selected:
            self._jump_to_element_page(c.selected)
            return
        if not c.elements:
            return
        # Al volver de Añadir, preferir una firma de la hoja que se ve ahora.
        last = c.element(self._last_edited_id) if self._last_edited_id else None
        if last is None or not c.element_applies_to_page(last):
            last = next((el for el in reversed(c.elements)
                         if el.enabled and c.element_applies_to_page(el)), last or c.elements[-1])
        c.select_element(last.id)

    def _edit_item(self, element_id: str) -> None:
        if element_id == self.controller.selected_id:
            self._jump_to_element_page(self.controller.selected)
        else:
            self.controller.select_element(element_id)

    def _reveal_section(self, section: QWidget) -> None:
        # Esperar al cálculo de la nueva altura para que el título se quede
        # en pantalla, incluso al desplegar los ajustes con una ventana baja.
        def reveal():
            if section.isVisible():
                pos = section.mapTo(self.inspector_scroll.widget(), section.rect().topLeft())
                self.inspector_scroll.verticalScrollBar().setValue(pos.y())
        QTimer.singleShot(0, section, reveal)

    def _update_editor_mode(self) -> None:
        c = self.controller
        editing = c.selected is not None
        self.editor_switch.set_state(len(c.elements), editing)
        self.insert_panel.setVisible(not editing)
        self.elements_panel.setVisible(editing)
        self.stamps_panel.setVisible(not editing)

    def _refresh_selection(self) -> None:
        """Las propiedades siempre corresponden al PDF en curso, también por documento."""
        c = self.controller
        element = c.selected
        self.inspector_panel.set_element(element, c.natural_aspect(element) if element else None)
        self.pages_panel.set_element(c.selected_id, element.pages if element else PageSelection())
        self._update_page_controls()

    def _update_page_controls(self) -> None:
        c = self.controller
        element = c.selected
        count = c.documents.usable_count
        pages = c.entry.page_count if c.entry else 0
        self.elements_panel.set_page_context(pages, c.missing_page_policy)
        self.pages_panel.set_context(c.page_index, pages, c.documents.shortest_page_count())
        # En un lote de hojas sueltas no hay que elegir página. Conservar
        # siempre el selector si una plantilla trae otra regla de destino.
        single = count and not c.documents.pending_count and c.documents.total_pages() == count
        self.pages_panel.setVisible(element is not None and element.enabled and
                                    (not single or element.pages.scope is not PageScope.FIRST))
        self.inspector_panel.show_controls(
            element is not None and element.enabled and c.element_applies_to_page(element))
        self.placement_mode_button.setVisible(count > 1 or
                                              c.placement_mode is BatchPlacementMode.PER_DOCUMENT)

    def _on_selection_changed(self, element_id: object, *, jump: bool = True) -> None:
        c = self.controller
        element = c.selected
        changed = element_id != self._last_edited_id or not self.editor_switch.edit.isChecked()
        if element is not None:
            self._last_edited_id = element.id
            if jump:
                # Una edición desde la barra de menús debe verse de inmediato.
                self.original_button.setChecked(False)
                self.final_preview_button.setChecked(False)
                self._jump_to_element_page(element)
        self._update_editor_mode()
        if changed:
            self.inspector_scroll.verticalScrollBar().setValue(0)
            self.inspector_panel._geometry_card.set_collapsed(True)
        self.page_view.select_element(c.selected_id)
        self.elements_panel.select(c.selected_id)
        self._refresh_selection()
        if element is not None:
            self.stamps_panel.select(getattr(element, "stamp_id", None))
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
            self._show_toast(tr("Añade un elemento para ver el resultado."), "info")
            return
        self.page_view.set_batch_context(self.controller.batch_index,
                                         self.controller.documents.usable_count)
        self.page_view.set_final_preview(enabled, self.controller.active_elements,
                                        self.controller.missing_page_policy)
        if not enabled:
            for item in self.page_view.page_scene.element_items():
                element = self.controller.element(item.element_id)
                item.setVisible(self._item_should_be_visible(element))
        self._show_toast(
            tr("Vista previa final: es la página realmente estampada.") if enabled
            else tr("Vuelves al modo de edición."), "info", 1800)

    # ==================================================================
    # Acciones de archivo
    # ==================================================================
    def _add_files(self) -> None:
        start = (self.controller.settings.folder("last_pdf_folder")
                 or str(Path.home()))
        files, _ = QFileDialog.getOpenFileNames(
            self, tr("Añadir documentos PDF"), start, tr("Documentos PDF (*.pdf)"))
        if files:
            self.controller.add_paths_async(files)

    def _add_folder(self) -> None:
        start = (self.controller.settings.folder("last_pdf_folder")
                 or str(Path.home()))
        folder = QFileDialog.getExistingDirectory(self, tr("Añadir una carpeta"), start)
        if folder:
            self.controller.add_paths_async([folder])

    @staticmethod
    def _split_dropped(paths: list) -> tuple[list, list]:
        """Separa lo soltado en documentos (y carpetas) e imágenes."""
        pdfs, images = [], []
        for raw in paths:
            path = Path(raw)
            if path.suffix.lower() == ".pdf":
                pdfs.append(raw)
            elif path.suffix.lower() in SUPPORTED_SUFFIXES:
                images.append(raw)
            else:
                # El recorrido decide si es una carpeta o un archivo ajeno.
                pdfs.append(raw)
        return pdfs, images

    def _on_paths_dropped(self, paths: list) -> None:
        """Reparte lo que se ha soltado: PDFs a la lista, imágenes a los sellos."""
        pdfs, images = self._split_dropped(paths)
        if pdfs:
            self.controller.add_paths_async(pdfs)
        if images:
            created = self.controller.add_stamp_files(images)
            if created and not self.controller.elements:
                self._apply_stamp_on_current_page(created[0])

    def _apply_stamp_on_current_page(self, stamp_id: str):
        """Coloca desde la biblioteca en la página que se está viendo."""
        page_number = (self.controller.page_index + 1
                       if self.controller.entry is not None else None)
        return self.controller.apply_stamp(stamp_id, page_number=page_number if page_number != 1 else None,
                                            force_new=True)

    def _on_library_stamp_drop(self, stamp_id: str, point: object) -> None:
        """Crea una capa al arrastrar un sello guardado sobre el documento."""
        if point is None:
            self._show_toast(tr("Suelta la firma dentro de la página."), "info")
            return
        target = self.controller.apply_stamp(
            stamp_id, page_number=(self.controller.page_index + 1 if self.controller.page_index else None),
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
            self.controller.add_paths_async(pdfs)
        if not images:
            return

        created = self.controller.add_stamp_files(images)
        if not created:
            return
        target = self.controller.apply_stamp(
            created[0], page_number=(self.controller.page_index + 1 if self.controller.page_index else None),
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
                                         text=tr("Colocar el sello"))

    def _add_text_element(self) -> None:
        page = self.controller.page_index
        target = PageSelection(PageScope.SPECIFIC, page + 1) if page else PageSelection()
        self.controller.add_text_element(pages=target)
        self.inspector_panel._text_edit.setFocus()
        self.inspector_panel._text_edit.selectAll()

    def _add_image_element(self) -> None:
        start = (self.controller.settings.folder("last_image_folder")
                 or str(Path.home()))
        files, _ = QFileDialog.getOpenFileNames(
            self, tr("Elegir la imagen de la firma o el sello"), start, image_filter())
        if not files:
            return
        created = self.controller.add_stamp_files(files)
        if created:
            self._apply_stamp_on_current_page(created[0])

    def _add_stamp_files(self) -> None:
        start = (self.controller.settings.folder("last_image_folder")
                 or str(Path.home()))
        files, _ = QFileDialog.getOpenFileNames(
            self, tr("Añadir sellos a la biblioteca"), start, image_filter())
        if files:
            if self.controller.add_stamp_files(files):
                if self.start.isVisible():
                    self._open_library()
                else:
                    self._show_insert()

    def _draw_signature(self, *, edit_id: str | None = None) -> None:
        c = self.controller
        entry = c.entry
        source = entry.path if entry is not None and entry.is_usable() else None
        dialog = InkDialog(c.library, c.pdf_pool, self, document=source,
                           page_index=c.page_index, settings=c.settings)
        if edit_id is not None:
            original = c.library.get(edit_id)
            if original is None or not dialog.restore_stamp(original):
                dialog.deleteLater()
                c.message.emit(tr("No se ha podido abrir la firma."), "error")
                return
        if dialog.exec() and dialog.stamp is not None:
            stamp = dialog.stamp
            c.stamps_changed.emit()
            if not dialog.place_after.isChecked() and c.elements:
                self._show_insert()
            self.stamps_panel.set_collapsed(False)
            self.stamps_panel.select(stamp.id)
            if dialog.place_after.isChecked() and c.entry is entry:
                # Elegir dibujar no debe sustituir la imagen que estuviera seleccionada.
                rect = None
                if dialog.signed_page is not None:
                    c.set_page_index(dialog.signed_page)
                    page = c.page_geometry()
                    ink = dialog.canvas.relative_ink_bounds()
                    rect = Rect(ink.x() * page.width, ink.y() * page.height,
                                ink.width() * page.width, ink.height() * page.height)
                page_number = c.page_index + 1 if c.page_index else None
                c.apply_stamp(stamp.id, page_number=page_number, force_new=True, initial_rect=rect)
            c.message.emit(tr("Añadidos a la biblioteca · {0}", 1), "success")
        dialog.deleteLater()

    def _import_signatures(self) -> None:
        dialog = SignatureImportDialog(self.controller.library, self.controller.pdf_pool, self,
                                       settings=self.controller.settings)
        if dialog.exec() and dialog.added:
            self.controller.stamps_changed.emit()
            if self.controller.elements:
                self._show_insert()
            self.stamps_panel.select(dialog.added[0])
            if self.start.isVisible():
                self._open_library()
            self.controller.message.emit(
                tr("Firmas importadas · {0}", len(dialog.added)), "success")
        dialog.deleteLater()

    def _paste_stamp(self) -> None:
        stamp_id = self.controller.paste_stamp_from_clipboard()
        if stamp_id:
            self._apply_stamp_on_current_page(stamp_id)

    def _change_element_image(self, element_id: str) -> None:
        start = (self.controller.settings.folder("last_image_folder")
                 or str(Path.home()))
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Elegir otra imagen"), start, image_filter())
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
            self, tr("Elegir la carpeta donde guardar los PDFs firmados"), start)
        if not folder:
            return False
        self.controller.set_output_folder(folder)
        self.output_panel.set_config(self.controller.output)
        return True

    def _open_output_folder(self) -> None:
        folder = self.progress_panel.selected_folder() if self.progress_panel.isVisible() else None
        folder = folder or self.controller.output_folder_for_current()
        if folder is None:
            self._show_toast(tr("Todavía no hay una carpeta de destino."), "info")
            return
        if not Path(folder).is_dir():
            self._show_toast(tr("La carpeta de destino aún no existe."), "info")
            return
        reveal.open_folder(folder)

    # ==================================================================
    # Plantillas, configuración y registro
    # ==================================================================
    def _on_template_selected(self, index: int) -> None:
        if index <= 0:
            return
        if not self.controller.load_template(self.template_combo.itemText(index)):
            self._refresh_templates()

    def _open_templates(self) -> None:
        dialog = TemplateManagerDialog(self.controller.templates.list(),
                                       self.controller.template_name, self,
                                       can_save=bool(self.controller.elements))
        self._template_dialog = dialog

        def save(name: str) -> None:
            if self.controller.save_template(name):
                dialog.accept()

        def load(name: str) -> None:
            if self.controller.load_template(name):
                self._refresh_templates()
                dialog.accept()

        dialog.save_requested.connect(save)
        dialog.load_requested.connect(load)
        dialog.delete_requested.connect(self.controller.delete_template)
        dialog.export_requested.connect(self.controller.export_template)
        dialog.import_requested.connect(self.controller.import_template)
        dialog.exec()
        self._template_dialog = None
        dialog.deleteLater()

    def _open_tutorial(self, topic: int = 0) -> None:
        if self._tutorial is None:
            self._tutorial = TutorialDialog(self)
        self._tutorial.show_topic(topic)
        self._tutorial.show()
        self._tutorial.raise_()

    def _change_language(self, index: int) -> None:
        code = self.language_combo.itemData(index)
        c = self.controller
        if code not in LANGUAGES or code == c.settings.language or c.batch_running:
            return

        # Se reconstruyen solo los controles. Los documentos, las capas, la
        # selección y la pila de deshacer pertenecen al mismo controlador.
        c.settings.language = code
        set_language(code)
        sizes = self._editor_sizes()
        selected_stamp = self.stamps_panel.selected_id()
        rows = self.documents_panel.selected_rows()
        selected = c.entry
        zoom, fit = self.page_view.zoom, self.page_view.fit_mode
        original, final = self.original_button.isChecked(), self.page_view.final_preview
        output_collapsed = self.output_panel.is_collapsed()
        stamps_collapsed = self.stamps_panel.is_collapsed()
        tutorial = (self._tutorial.topics.currentRow()
                    if self._tutorial and self._tutorial.isVisible() else None)
        for dialog in (self._tutorial, self._history_dialog, self._log_dialog):
            if dialog:
                dialog.close()
                dialog.deleteLater()
        self._tutorial = self._history_dialog = self._log_dialog = None
        self.page_view.cancel_render()
        for action in self._shortcuts:
            self.removeAction(action)
            action.deleteLater()
        for overlay in (self.progress_panel, self.toast):
            overlay.hide()
            overlay.deleteLater()
        self._build_ui()
        self._build_shortcuts()
        self._panel_sizes = sizes
        self.splitter.setSizes(sizes)
        self.documents_panel.restore_selection(rows, selected)
        self._connect_panels()
        self.documents_panel.set_include_subfolders(c.settings.include_subfolders)
        c.refresh_discovery_progress()
        self.output_panel.set_config(c.output)
        self.output_panel.set_collapsed(output_collapsed)
        self.stamps_panel.set_collapsed(stamps_collapsed)
        self._set_placement_mode_button(c.placement_mode)
        self.inspector_panel.set_unit(c.unit)
        self._refresh_all()
        if selected_stamp:
            self.stamps_panel.select(selected_stamp)
        self._on_selection_changed(c.selected_id, jump=False)
        self.original_button.setChecked(original)
        self.final_preview_button.setChecked(final)
        if fit:
            self.page_view.apply_fit(fit)
        else:
            self.page_view.set_zoom(zoom)
        if tutorial is not None:
            self._open_tutorial(tutorial)

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self.controller.settings, self.controller.log, self)
        self._settings_dialog = dialog
        dialog.import_signatures_requested.connect(self._import_signatures)
        dialog.theme_changed.connect(self._apply_theme)
        dialog.unit_changed.connect(self._apply_unit)
        dialog.show_log_requested.connect(self._open_log)
        dialog.show_history_requested.connect(self._open_history)
        dialog.check_updates_requested.connect(
            lambda: self.controller.check_for_updates(manual=True))
        if self._pending_update:
            self._show_pending_update()
        elif self.controller.update_busy:
            dialog.set_update_status(tr("Ya se está comprobando la actualización."), "info", True)
        else:
            dialog.check_updates.setEnabled(self.controller.updater.supported)
        dialog.exec()
        self._settings_dialog = None
        dialog.deleteLater()
        self._apply_guide_settings()
        self.controller.engine.max_stamp_dpi = self.controller.settings.max_stamp_dpi

    def _open_log(self) -> None:
        if self._log_dialog is None:
            self._log_dialog = LogDialog(self.controller.log, self)
        else:
            self._log_dialog.reload()
        self._log_dialog.show()
        self._log_dialog.raise_()

    def _open_history(self) -> None:
        if self._history_dialog is None:
            self._history_dialog = HistoryDialog(self.controller.history, self)
        else:
            self._history_dialog.reload()
        self._history_dialog.show()
        self._history_dialog.raise_()

    def _cycle_theme(self) -> None:
        # La luna y el sol siempre cambian el aspecto visible. Al volver al
        # aspecto del sistema recuperamos el seguimiento automático.
        nxt = Theme.LIGHT if theme.active_palette().dark else Theme.DARK
        if theme.resolve_palette(Theme.SYSTEM).name == nxt:
            nxt = Theme.SYSTEM
        self._apply_theme(nxt)
        self._show_toast(tr("Tema elegido · {0}", tr(Theme.LABELS[nxt])), "info", 1500)

    def _system_theme_changed(self) -> None:
        if self.controller.settings.theme == Theme.SYSTEM and not self._closing:
            self._refresh_theme(Theme.SYSTEM)

    def _apply_theme(self, value: str) -> None:
        self.controller.settings.theme = value
        self._refresh_theme(value)

    def _refresh_theme(self, value: str) -> None:
        app = QApplication.instance()
        if app is not None:
            theme.apply_theme(app, value)
        from .widgets import refresh_icons
        refresh_icons(self)
        self.documents_panel.fit_title()
        self.elements_panel.set_elements(self.controller.elements, self.controller.selected_id)
        self._refresh_logo()
        self._refresh_stamps()
        self.page_view.page_scene.update()
        self.page_view.viewport().update()
        self.controller.refresh_readiness()

    def _apply_unit(self, unit: Unit) -> None:
        self.controller.set_unit(unit)
        self.inspector_panel.set_unit(unit)
        self._update_geometry_label()

    # ==================================================================
    # Proceso del lote
    # ==================================================================
    def _on_readiness(self, ready: bool, reason: str) -> None:
        self._sync_workspace()
        count = self.controller.documents.usable_count
        self._update_page_controls()
        if count != self._last_batch_size and not self.controller.documents.pending_count:
            self._last_batch_size = count
            for element in self.controller.elements:
                if isinstance(element, TextElement) and any(
                        var in element.text for var in ("{count}", "{index}")):
                    self._request_text_preview(element)
            self.page_view.set_batch_context(self.controller.batch_index, count)
            if self.page_view.final_preview:
                self.page_view.request_render()
        step = 1 if not count else (2 if not self.controller.active_elements else 3)
        self.step_label.setText(tr("Paso {0} de 3", step))
        self.step_indicator.set_step(step, ready and not self.controller.needs_output_folder())
        self.process_button.setEnabled(ready)
        if count > 1:
            self.process_button.setText(tr("Firmar y exportar {0} PDFs", count))
        elif count == 1:
            self.process_button.setText(tr("Firmar y exportar 1 PDF"))
        else:
            self.process_button.setText(tr("Firmar y exportar"))

        if not ready:
            self.status_label.setText(reason)
            self.status_label.setObjectName("Hint" if step < 3 else "Warning")
        elif self.controller.needs_output_folder():
            # Se puede pulsar: la carpeta se pregunta en ese momento.
            self.status_label.setText(tr("Elige la carpeta de destino al exportar."))
            self.status_label.setObjectName("Hint")
        else:
            self.status_label.setText(tr("Todo listo. Los originales no se modifican."))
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
        if self._closing:
            return
        self._set_editing_enabled(True)
        self.progress_panel.show_result(report)
        self.progress_panel.center_in(self)
        if self._history_dialog is not None and self._history_dialog.isVisible():
            self._history_dialog.reload()
        if self.controller.settings.get("open_folder_when_done") and report.succeeded:
            self._open_output_folder()

    def _on_batch_failed(self, message: str) -> None:
        if self._closing:
            return
        self._set_editing_enabled(True)
        self.progress_panel.hide()
        QMessageBox.warning(self, tr("No se ha podido procesar"), message)

    def _on_update_status(self, text: str, kind: str, notify: bool) -> None:
        if self._settings_dialog is not None and self._settings_dialog.isVisible():
            self._settings_dialog.set_update_status(text, kind, self.controller.update_busy)
        elif notify:
            self._show_toast(text, kind)

    def _show_pending_update(self) -> None:
        text = tr("Actualización {0} lista; se instalará al cerrar.",
                  self._pending_update.info.version)
        if self._settings_dialog is not None:
            self._settings_dialog.set_update_status(text, "success", False)
            self._settings_dialog.check_updates.setEnabled(False)
        else:
            self._show_toast(text, "success", 6000)

    def _on_update_ready(self, prepared) -> None:
        """Instala al momento si no hay trabajo abierto; si lo hay, al cerrar."""
        self._pending_update = prepared
        if not self.controller.busy_for_update and not QApplication.activeModalWidget():
            self._show_toast(
                tr("Actualización {0} verificada. Reiniciando…", prepared.info.version),
                "success", 5000)
            QTimer.singleShot(900, self._install_pending_update)
        else:
            self._show_pending_update()

    def _install_pending_update(self, *, closing: bool = False) -> bool:
        if self._pending_update is None or self._update_install_started:
            return False
        # Entre la descarga y el temporizador de reinicio el usuario todavía
        # puede empezar a editar. En ese caso se aplaza hasta que cierre y haya
        # elegido Guardar o Descartar en el aviso correspondiente.
        if not closing and (self.controller.busy_for_update or QApplication.activeModalWidget()):
            self._show_pending_update()
            return False
        if not self.controller.install_update(self._pending_update):
            return False
        self._update_install_started = True
        if not closing:
            self.close()
        return True

    def _set_editing_enabled(self, enabled: bool) -> None:
        self.centralWidget().setEnabled(enabled)
        for action in self.actions():
            action.setEnabled(enabled)
        if enabled:
            self.controller.refresh_readiness()

    def _hide_progress(self) -> None:
        self.progress_panel.hide()

    def _show_errors(self) -> None:
        report = self.progress_panel.report()
        if report is None:
            return
        dialog = ErrorsDialog(report, self)
        dialog.exec()
        dialog.deleteLater()

    # ==================================================================
    # Avisos y eventos de ventana
    # ==================================================================
    def _show_toast(self, text: str, kind: str = "info",
                    duration: int = 2600) -> None:
        if self._template_dialog is not None:
            self._template_dialog.show_message(text, kind)
        self.toast.show_message(text, kind=kind, duration=duration)

    def resizeEvent(self, event: QResizeEvent) -> None:        # noqa: N802
        super().resizeEvent(event)
        if self.progress_panel.isVisible():
            self.progress_panel.center_in(self)

    def _confirm_close_with_unsaved_changes(self) -> bool:
        if not self.controller.has_unsaved_changes:
            return True
        dialog = UnsavedDialog(self, controller=self.controller)
        try:
            return dialog.exec() == UnsavedDialog.DialogCode.Accepted
        finally:
            dialog.deleteLater()

    def closeEvent(self, event: QCloseEvent) -> None:          # noqa: N802
        if not self._closing and self.controller.batch_running:
            answer = QMessageBox.question(
                self, tr("Proceso en curso"),
                tr("Se está procesando un lote. Si cierras ahora se detendrá después del documento actual.\n\nLos documentos ya generados se conservan."),
                QMessageBox.StandardButton.Cancel
                | QMessageBox.StandardButton.Close,
                QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Close:
                event.ignore()
                return
        if not self._closing:
            if not self._confirm_close_with_unsaved_changes():
                event.ignore()
                return
            self._closing = True
            self.controller.prepare_close()
            self.page_view.cancel_render()
            for task in self._previews.values():
                task.cancelled.set()
            self._previews.clear()
            self._set_editing_enabled(False)
            if self.controller.batch_running:
                self.progress_panel.mark_cancelling()
        # Dejar que Qt entregue el último resultado y termine la escritura.
        if self.controller.batch_running or self.controller.pdf_pool.activeThreadCount():
            event.ignore()
            QTimer.singleShot(60, self, self.close)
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
                       self.controller.update_status,
                       self.controller.update_ready):
            try:
                signal.disconnect()
            except (RuntimeError, TypeError):
                pass
        self.controller.shutdown()
        super().closeEvent(event)
