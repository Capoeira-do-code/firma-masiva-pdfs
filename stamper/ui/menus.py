"""Menús de la ventana y atajos compartidos por las tres plataformas."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Slot
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QComboBox, QLineEdit, QMenu,
                               QMenuBar, QPlainTextEdit, QTextEdit)

from ..core.models import ImageElement
from ..core.pages import MissingPagePolicy, PageScope
from .canvas_view import MAX_ZOOM, MIN_ZOOM
from .i18n import tr

if TYPE_CHECKING:
    from .main_window import MainWindow

Key = QKeySequence.StandardKey
Role = QAction.MenuRole


class MainMenuBar(QMenuBar):
    """Una acción por comando, tanto para el menú nativo como para el teclado."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.setNativeMenuBar(sys.platform == "darwin")
        self._window = window
        self._controller = c = window.controller
        self._menus: list[QMenu] = []
        self._editor = None
        self._edit_connections = []
        self._clipboard_text = self._clipboard_image = False
        self.rebuild()
        for signal in (c.selection_changed, c.element_changed, c.elements_changed,
                       c.document_changed, c.page_changed, c.output_changed,
                       c.documents.countChanged):
            signal.connect(self.refresh)
        c.undo_stack.canUndoChanged.connect(self._edit_state)
        c.undo_stack.canRedoChanged.connect(self._edit_state)
        QApplication.instance().focusChanged.connect(self._focus_changed)
        QApplication.clipboard().dataChanged.connect(self._clipboard_changed)

    def rebuild(self) -> None:
        """Conservar la barra nativa y su foco al cambiar de idioma."""
        if self._menus:
            self._workspace.removeEventFilter(self)
            self._commands.setEnabled(False)
            self._commands.deleteLater()
            self.clear()
            self._menus.clear()
        window = self._window
        self._workspace = window.centralWidget()
        self._commands = QActionGroup(self)
        self._commands.setExclusive(False)
        self._file_menu()
        self._edit_menu()
        self._selection_menu()
        self._insert_menu()
        self._view_menu()
        self._help_menu()

        self._workspace.installEventFilter(self)
        self._commands.setEnabled(self._workspace.isEnabled())
        for signal in (window.page_view.zoom_changed,
                       window.original_button.toggled, window.final_preview_button.toggled,
                       window.documents_panel.list_view.selectionModel().selectionChanged):
            signal.connect(self.refresh)
        self._controller.readiness_changed.connect(self.export.setEnabled)
        self._focus_changed()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self._workspace and event.type() == QEvent.Type.EnabledChange:
            self._commands.setEnabled(watched.isEnabled())
        return super().eventFilter(watched, event)

    def _menu(self, title: str) -> QMenu:
        menu = self.addMenu(title)
        self._menus.append(menu)
        menu.aboutToShow.connect(self.refresh)
        return menu

    def _action(self, menu: QMenu, text: str, callback, keys=None, *,
                role=Role.NoRole, checkable: bool = False) -> QAction:
        action = QAction(text, menu)
        action.setMenuRole(role)
        action.setCheckable(checkable)
        if isinstance(keys, tuple):
            action.setShortcuts([QKeySequence(key) for key in keys])
        elif keys is not None:
            action.setShortcut(QKeySequence(keys))
        action.triggered.connect(lambda: callback())
        self._commands.addAction(action)
        menu.addAction(action)
        return action

    def _file_menu(self) -> None:
        w = self._window
        menu = self._menu(tr("Archivo"))
        self._action(menu, tr("Añadir PDFs"), w._add_files, Key.Open)
        self._action(menu, tr("Añadir carpeta…"), w._add_folder, "Ctrl+Shift+O")
        self.remove_files = self._action(menu, tr("Quitar de la lista"),
                                         w.documents_panel.remove_selected)
        self.clear_files = self._action(menu, tr("Vaciar la lista"),
                                        w.documents_panel._confirm_clear)
        menu.addSeparator()
        self._action(menu, tr("Plantillas"), w._open_templates, Key.Save)
        self._action(menu, tr("Lotes recientes"), w._open_history)
        menu.addSeparator()
        self._action(menu, tr("Elegir la carpeta de destino"), w._choose_output_folder)
        self.open_output = self._action(menu, tr("Abrir la carpeta de destino"),
                                        w._open_output_folder)
        self.export = self._action(menu, tr("Firmar y exportar"), w._on_process,
                                   ("Ctrl+Return", "Ctrl+Enter"))
        self.export.setEnabled(False)
        menu.addSeparator()
        self._action(menu, tr("Configuración"), w._open_settings, "Ctrl+,",
                     role=Role.PreferencesRole)
        if self.isNativeMenuBar():
            # Cocoa mueve el comando con PreferencesRole al menú de la app.
            # Mantener también la entrada en Archivo sin duplicar el atajo.
            self._action(menu, tr("Configuración"), w._open_settings)
        menu.addSeparator()
        self._action(menu, tr("Cerrar"), w.close, Key.Close)
        self._action(menu, tr("Salir"), w.close, "Ctrl+Q", role=Role.QuitRole)

    def _edit_menu(self) -> None:
        menu = self._menu(tr("Edición"))
        menu.aboutToShow.connect(self._clipboard_changed)
        self.undo = self._action(menu, tr("Deshacer"), lambda: self._edit("undo"), Key.Undo)
        self.redo = self._action(menu, tr("Rehacer"), lambda: self._edit("redo"),
                                 ("Ctrl+Shift+Z", "Ctrl+Y"))
        menu.addSeparator()
        self.cut = self._action(menu, tr("Cortar"), lambda: self._edit("cut"), Key.Cut)
        self.copy = self._action(menu, tr("Copiar"), lambda: self._edit("copy"), Key.Copy)
        self.paste = self._action(menu, tr("Pegar"), lambda: self._edit("paste"), Key.Paste)

    def _selection_menu(self) -> None:
        w, c = self._window, self._controller
        menu = self._menu(tr("Selección"))
        self.select_all = self._action(menu, tr("Seleccionar todo"), self._select_all,
                                       Key.SelectAll)
        self.deselect = self._action(menu, tr("Deseleccionar"), self._deselect, "Ctrl+Shift+A")
        menu.addSeparator()
        self.previous = self._action(menu, tr("Elemento anterior"),
                                     lambda: self._cycle(-1), "Ctrl+[")
        self.next = self._action(menu, tr("Elemento siguiente"),
                                 lambda: self._cycle(1), "Ctrl+]")
        self.duplicate = self._action(menu, tr("Duplicar"),
                                      lambda: c.duplicate_element(c.selected_id), "Ctrl+D")
        self.delete = self._action(menu, tr("Eliminar elemento"), w._delete_selected_element)
        menu.addSeparator()
        self.center = self._action(menu, tr("Centrar en la página"),
                                   lambda: c.center_element(c.selected_id, True, True))
        self.change = self._action(menu, tr("Cambiar imagen…"),
                                   lambda: w._change_element_image(c.selected_id))
        self.page = menu.addMenu(tr("Aplicar en página"))
        self.first = self._action(self.page, tr("Primera página"),
                                  lambda: self._apply_page(PageScope.FIRST), checkable=True)
        self.last = self._action(self.page, tr("Última página"),
                                 lambda: self._apply_page(PageScope.LAST), checkable=True)
        self.current = self._action(self.page, tr("Página visible ({0})", 1),
                                    lambda: self._apply_page(PageScope.SPECIFIC), checkable=True)
        self.page.addSeparator()
        policy = self.page.addMenu(tr("Si esa página no existe"))
        self.skip = self._action(policy, tr("Omitir el elemento y avisar"),
                                 lambda: c.set_missing_page_policy(MissingPagePolicy.SKIP_DOCUMENT),
                                 checkable=True)
        self.use_last = self._action(policy, tr("Usar la última disponible"),
                                     lambda: c.set_missing_page_policy(MissingPagePolicy.USE_LAST_PAGE),
                                     checkable=True)

    def _insert_menu(self) -> None:
        w = self._window
        menu = self._menu(tr("Insertar"))
        self._action(menu, tr("Dibujar firma"), w._draw_signature, "Ctrl+Shift+D")
        self._action(menu, tr("Firma o sello"), w._add_image_element, "Ctrl+Shift+I")
        self._action(menu, tr("Texto o fecha"), w._add_text_element, "Ctrl+Shift+T")
        menu.addSeparator()
        self._action(menu, tr("Sellos y firmas"), self._show_library)
        self._action(menu, tr("Importar firmas…"), w._import_signatures)
        self._action(menu, tr("Añadir sellos a la biblioteca"), w._add_stamp_files)

    def _view_menu(self) -> None:
        w = self._window
        menu = self._menu(tr("Ver"))
        self.zoom_in = self._action(menu, tr("Ampliar"), w.page_view.zoom_in,
                                    ("Ctrl++", "Ctrl+=", "+"))
        self.zoom_out = self._action(menu, tr("Reducir"), w.page_view.zoom_out,
                                     ("Ctrl+-", "-"))
        self.fit = self._action(menu, tr("Ajustar la página"),
                                lambda: w.page_view.apply_fit("page"), "Ctrl+0")
        self.width_fit = self._action(menu, tr("Ajustar al ancho"),
                                      lambda: w.page_view.apply_fit("width"), "Ctrl+1")
        menu.addSeparator()
        self.page_back = self._action(menu, tr("Página anterior"), w._previous_page, "PgUp")
        self.page_forward = self._action(menu, tr("Página siguiente"), w._next_page, "PgDown")
        self.original = self._action(menu, tr("Ocultar los sellos para ver el original"),
                                      w.original_button.click, checkable=True)
        self.preview = self._action(menu, tr("Vista previa"), w.final_preview_button.click,
                                     "Ctrl+Shift+P", checkable=True)
        menu.addSeparator()
        self._action(menu, tr("Cambiar entre claro y oscuro"), w._cycle_theme)
        self._action(menu, tr("Cambiar idioma…"), w.language_combo.showPopup)

    def _help_menu(self) -> None:
        w = self._window
        menu = self._menu(tr("Ayuda"))
        self._action(menu, tr("Tutorial"), w._open_tutorial, "F1")
        menu.addSeparator()
        for action in w.tutorial_menu.actions():
            self._commands.addAction(action)
            menu.addAction(action)
        menu.addSeparator()
        self._action(menu, tr("Ver el registro"), w._open_log, "Ctrl+L")
        self.update_check = self._action(menu, tr("Buscar actualizaciones…"),
                                         lambda: self._controller.check_for_updates(manual=True))

    def _apply_page(self, scope: PageScope) -> None:
        c = self._controller
        self._window._set_element_page(c.selected_id, scope,
                                       c.page_index + 1 if scope is PageScope.SPECIFIC else 1)
        self.refresh()

    def _show_library(self) -> None:
        w = self._window
        if w.splitter.isVisible():
            w._show_insert()
            w._reveal_section(w.stamps_panel)
        else:
            w._open_library()

    def _cycle(self, direction: int) -> None:
        c = self._controller
        ids = c.element_order()[::-1]  # La lista presenta primero lo dibujado encima.
        if ids:
            index = ids.index(c.selected_id) if c.selected_id in ids else (-1 if direction > 0 else 0)
            c.select_element(ids[(index + direction) % len(ids)])

    def _select_all(self) -> None:
        if self._editor is not None:
            self._editor.selectAll()
        else:
            view = self._window.documents_panel.list_view
            view.setFocus()
            view.selectAll()

    def _deselect(self) -> None:
        if isinstance(self._editor, QLineEdit):
            self._editor.deselect()
        elif self._editor is not None:
            cursor = self._editor.textCursor()
            cursor.clearSelection()
            self._editor.setTextCursor(cursor)
        elif self._controller.selected_id:
            self._controller.select_element(None)
        else:
            self._window.documents_panel.list_view.clearSelection()

    @Slot()
    def _focus_changed(self) -> None:
        # El menú emergente puede tomar el foco. El panel central recuerda
        # el editor al que deben enviarse Cmd+Z, Cmd+V y los demás comandos.
        focus = self._workspace.focusWidget()
        if isinstance(focus, (QAbstractSpinBox, QComboBox)):
            focus = focus.lineEdit()
        editor = focus if isinstance(focus, (QLineEdit, QPlainTextEdit, QTextEdit)) else None
        if editor is not self._editor:
            for connection in self._edit_connections:
                QObject.disconnect(connection)
            self._edit_connections.clear()
            self._editor = editor
            if editor is not None:
                for signal in (editor.selectionChanged, editor.textChanged):
                    self._edit_connections.append(signal.connect(self._edit_state))
        self._clipboard_changed()
        self.refresh()

    @Slot()
    def _clipboard_changed(self) -> None:
        # Consultar formatos al cambiar el portapapeles, no al teclear o mover
        # el zoom. Los datos se leen únicamente al ejecutar Pegar.
        if self._window.isActiveWindow():
            mime = QApplication.clipboard().mimeData()
            self._clipboard_text = bool(mime and mime.hasText())
            self._clipboard_image = bool(mime and (mime.hasImage() or mime.hasUrls()))
            self._edit_state()

    def _edit(self, command: str) -> None:
        if self._editor is not None:
            getattr(self._editor, command)()
        elif command == "paste":
            self._window._paste_stamp()
        elif command in ("undo", "redo"):
            getattr(self._controller.undo_stack, command)()

    @Slot()
    def _edit_state(self) -> None:
        target = self._editor
        if target is not None:
            line = isinstance(target, QLineEdit)
            history = target if line else target.document()
            selected = target.hasSelectedText() if line else target.textCursor().hasSelection()
            writable = not target.isReadOnly()
            self.undo.setEnabled(writable and history.isUndoAvailable())
            self.redo.setEnabled(writable and history.isRedoAvailable())
            self.copy.setEnabled(selected)
            self.cut.setEnabled(selected and writable)
            self.paste.setEnabled(writable and self._clipboard_text)
            self.paste.setText(tr("Pegar"))
            self.select_all.setEnabled(bool(target.text()) if line else not history.isEmpty())
            self.deselect.setEnabled(selected)
        else:
            c = self._controller
            self.undo.setEnabled(c.undo_stack.canUndo())
            self.redo.setEnabled(c.undo_stack.canRedo())
            self.copy.setEnabled(False)
            self.cut.setEnabled(False)
            self.paste.setEnabled(self._clipboard_image)
            self.paste.setText(tr("Pegar sello"))
            self.select_all.setEnabled(c.documents.rowCount() > 0)
            self.deselect.setEnabled(c.selected_id is not None or self.remove_files.isEnabled())

    @Slot()
    def refresh(self) -> None:
        c, w = self._controller, self._window
        if self._workspace is not w.centralWidget():
            return  # Se está reconstruyendo la ventana en otro idioma.
        editing_text = self._editor is not None
        element = c.selected
        page = c.entry is not None and c.entry.is_usable()
        self.remove_files.setEnabled(w.documents_panel.list_view.selectionModel().hasSelection())
        self.clear_files.setEnabled(c.documents.rowCount() > 0)
        self.open_output.setEnabled(c.output_folder_for_current() is not None)
        self._edit_state()
        cycle = not editing_text and len(c.elements) > (1 if element else 0)
        self.previous.setEnabled(cycle)
        self.next.setEnabled(cycle)
        editable = not editing_text and w._item_should_be_visible(element)
        for action in (self.duplicate, self.delete, self.center):
            action.setEnabled(editable)
        self.page.setEnabled(element is not None)
        self.change.setEnabled(editable and isinstance(element, ImageElement))
        pages = element.pages if element else None
        self.first.setChecked(bool(pages and pages.scope is PageScope.FIRST))
        self.last.setChecked(bool(pages and pages.scope is PageScope.LAST))
        self.current.setEnabled(page)
        self.current.setText(tr("Página visible ({0})", c.page_index + 1))
        self.current.setChecked(bool(pages and pages.scope is PageScope.SPECIFIC
                                     and pages.page_number == c.page_index + 1))
        self.skip.setChecked(c.missing_page_policy is MissingPagePolicy.SKIP_DOCUMENT)
        self.use_last.setChecked(c.missing_page_policy is MissingPagePolicy.USE_LAST_PAGE)
        self.zoom_in.setEnabled(page and not editing_text and w.page_view.zoom < MAX_ZOOM)
        self.zoom_out.setEnabled(page and not editing_text and w.page_view.zoom > MIN_ZOOM)
        self.fit.setEnabled(page)
        self.width_fit.setEnabled(page)
        self.page_back.setEnabled(page and not editing_text and c.page_index > 0)
        self.page_forward.setEnabled(page and not editing_text and c.page_index + 1 < c.entry.page_count)
        self.original.setEnabled(page and bool(c.active_elements))
        self.preview.setEnabled(page and bool(c.active_elements))
        self.original.setChecked(w.original_button.isChecked())
        self.preview.setChecked(w.final_preview_button.isChecked())
        self.update_check.setEnabled(c.updater.supported)
