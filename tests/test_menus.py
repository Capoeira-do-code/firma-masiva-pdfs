"""Menús de escritorio, atajos y edición del control con foco."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication, QEvent, Qt  # noqa: E402
from PySide6.QtGui import QAction, QKeySequence  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit  # noqa: E402

from conftest import make_pdf  # noqa: E402
from stamper.core.pages import MissingPagePolicy, PageScope  # noqa: E402
from stamper.services import paths  # noqa: E402
from stamper.services.settings_store import SettingsStore  # noqa: E402
from stamper.ui import window_chrome  # noqa: E402
from stamper.ui.controller import AppController  # noqa: E402
from stamper.ui.i18n import set_language  # noqa: E402
from stamper.ui.main_window import MainWindow  # noqa: E402


@pytest.fixture
def window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv(paths.ENV_OVERRIDE, str(tmp_path / "perfil"))
    paths.reset_cache()
    settings = SettingsStore()
    settings.auto_updates = False
    settings.language = "es"
    widget = MainWindow(AppController())
    widget.show()
    widget.activateWindow()
    app.processEvents()
    yield widget
    widget.controller.undo_stack.clear()
    widget._confirm_close_with_unsaved_changes = lambda: True
    widget.close()
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    set_language("es")
    paths.reset_cache()


def action(window, label):
    for menu in window.menuBar().actions():
        for item in menu.menu().actions():
            if item.text() == label:
                return item
    raise AssertionError(label)


def test_integrated_title_keeps_native_window_buttons(window, monkeypatch):
    if not hasattr(Qt.WindowType, "NoTitleBarBackgroundHint"):
        pytest.skip("La integración requiere Qt 6.9")
    monkeypatch.setattr(window_chrome, "QApplication", SimpleNamespace(platformName=lambda: "cocoa"))
    assert window_chrome.configure_title(window, "Firma")
    assert window.accessibleName() == "Firma"
    flags = window.windowFlags()
    assert flags & Qt.WindowType.ExpandedClientAreaHint
    assert flags & Qt.WindowType.NoTitleBarBackgroundHint
    assert flags & Qt.WindowType.WindowCloseButtonHint
    assert flags & Qt.WindowType.WindowMinimizeButtonHint
    assert flags & Qt.WindowType.WindowMaximizeButtonHint
    assert not flags & Qt.WindowType.FramelessWindowHint


def test_menus_and_platform_roles_are_localized_without_duplicate_shortcuts(window):
    assert [a.text() for a in window.menuBar().actions()] == [
        "Archivo", "Edición", "Selección", "Insertar", "Ver", "Ayuda"]
    settings = action(window, "Configuración")
    assert settings in window.menuBar().actions()[0].menu().actions()
    assert settings.menuRole() == QAction.MenuRole.PreferencesRole
    assert settings.shortcut() == QKeySequence("Ctrl+,")
    assert action(window, "Salir").menuRole() == QAction.MenuRole.QuitRole
    assert action(window, "Añadir PDFs").shortcut() == QKeySequence(QKeySequence.StandardKey.Open)
    assert action(window, "Dibujar firma").isEnabled()
    assert not action(window, "Firmar y exportar").isEnabled()
    assert not action(window, "Ampliar").isEnabled()
    assert not action(window, "Duplicar").isEnabled()
    for language in ("en", "es", "en"):
        combo = window.language_combo
        combo.setCurrentIndex(combo.findData(language))
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QApplication.processEvents()
    assert [a.text() for a in window.menuBar().actions()] == [
        "File", "Edit", "Selection", "Insert", "View", "Help"]
    window.activateWindow()
    QApplication.processEvents()
    QTest.keySequence(window, QKeySequence("Ctrl+Shift+T"))
    assert len(window.controller.elements) == 1


def test_selection_commands_follow_the_selected_element_and_undo(window):
    bar, c = window.menuBar(), window.controller
    first = c.add_text_element()
    window.documents_panel.setFocus()
    bar.duplicate.trigger()
    second = c.selected
    assert len(c.elements) == 2 and second.id != first.id
    bar.previous.trigger()
    assert c.selected_id == first.id
    bar.next.trigger()
    assert c.selected_id == second.id
    bar.last.trigger()
    assert c.selected.pages.scope is PageScope.LAST and bar.last.isChecked()
    bar.use_last.trigger()
    assert c.missing_page_policy is MissingPagePolicy.USE_LAST_PAGE
    bar.delete.trigger()
    assert len(c.elements) == 1
    bar.undo.trigger()
    assert len(c.elements) == 2 and bar.redo.isEnabled()
    bar.redo.trigger()
    assert len(c.elements) == 1
    bar.deselect.trigger()
    assert not bar.delete.isEnabled() and not bar.page.isEnabled()


def test_document_actions_follow_pages_and_batch_lock(window, tmp_path):
    c, bar = window.controller, window.menuBar()
    c.add_paths([make_pdf(tmp_path / "ejemplo.pdf", pages=2)])
    c.pdf_pool.waitForDone(4000)
    QApplication.processEvents()
    window.documents_panel.select_row(0)
    assert bar.page_forward.isEnabled() and not bar.page_back.isEnabled()
    bar.page_forward.trigger()
    assert c.page_index == 1 and not bar.page_forward.isEnabled()
    assert bar.page_back.isEnabled() and bar.zoom_in.isEnabled()
    window._add_text_element()
    window.page_view.setFocus()
    assert bar.export.isEnabled()
    bar.page_back.trigger()
    assert not bar.duplicate.isEnabled() and not bar.center.isEnabled()
    assert not bar.delete.isEnabled() and bar.page.isEnabled()
    bar.page_forward.trigger()
    assert bar.duplicate.isEnabled() and bar.center.isEnabled()
    bar.original.trigger()
    assert window.original_button.isChecked() and bar.original.isChecked()
    assert not bar.duplicate.isEnabled() and bar.page.isEnabled()
    bar.preview.trigger()
    assert not bar.original.isChecked() and bar.preview.isChecked()
    window._set_editing_enabled(False)
    c.refresh_readiness()
    assert not bar.export.isEnabled() and not bar.duplicate.isEnabled()
    assert not action(window, "Añadir PDFs").isEnabled()
    window._set_editing_enabled(True)
    assert bar.export.isEnabled() and not bar.page_forward.isEnabled()


def test_library_action_opens_the_right_workspace(window):
    library = action(window, "Sellos y firmas")
    library.trigger()
    assert window.library_view.isVisible()
    window._close_library()
    window.controller.add_text_element()
    library.trigger()
    assert not window.library_view.isVisible()
    assert window.stamps_panel.isVisible() and not window.stamps_panel.is_collapsed()


def test_line_edit_owns_cut_copy_paste_and_undo(window):
    bar = window.menuBar()
    field = QLineEdit(window.centralWidget())
    field.show()
    field.setFocus()
    QTest.keyClicks(field, "PDF")
    bar.select_all.trigger()
    assert bar.copy.isEnabled() and bar.cut.isEnabled()
    bar.cut.trigger()
    assert field.text() == "" and bar.paste.isEnabled()
    bar.paste.trigger()
    assert field.text() == "PDF"
    bar.undo.trigger()
    assert not field.text() and not window.controller.elements
    assert not window.controller.library.stamps
    field.setReadOnly(True)
    bar.refresh()
    assert not bar.paste.isEnabled() and not bar.cut.isEnabled()


def test_editing_text_keeps_canvas_shortcuts_out_of_the_editor(window):
    c, bar = window.controller, window.menuBar()
    c.add_text_element()
    field = window.inspector_panel._text_edit
    field.setFocus()
    field.selectAll()
    QApplication.clipboard().setText("Firma + fecha")
    bar.paste.trigger()
    assert field.toPlainText() == "Firma + fecha"
    assert not bar.duplicate.isEnabled() and not bar.delete.isEnabled()
    assert not bar.zoom_in.isEnabled()
    QTest.keyClick(field, Qt.Key.Key_Minus)
    assert field.toPlainText().endswith("-")
    assert len(c.elements) == 1 and not c.library.stamps
    bar.undo.trigger()
    assert len(c.elements) == 1 and not field.toPlainText().endswith("-")
