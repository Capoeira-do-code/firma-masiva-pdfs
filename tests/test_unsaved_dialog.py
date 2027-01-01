"""Decisiones de cierre con teclado y nombres de plantilla en conflicto."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QWidget  # noqa: E402

from stamper.core.models import Template  # noqa: E402
from stamper.services import paths  # noqa: E402
from stamper.services.settings_store import SettingsStore  # noqa: E402
from stamper.ui.controller import AppController  # noqa: E402
from stamper.ui.i18n import tr  # noqa: E402
from stamper.ui.unsaved_dialog import UnsavedDialog  # noqa: E402


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv(paths.ENV_OVERRIDE, str(tmp_path))
    paths.reset_cache()
    SettingsStore().auto_updates = False
    controller = AppController()
    controller.add_text_element()
    owner = QWidget()
    yield owner, controller
    for dialog in owner.findChildren(UnsavedDialog):
        dialog.reject()
    controller.shutdown()
    owner.deleteLater()
    app.processEvents()
    paths.reset_cache()


def _open(owner, controller=None):
    dialog = UnsavedDialog(owner, controller=controller)
    dialog.show()
    QApplication.processEvents()
    return dialog


def test_return_saves_a_named_template_only(workspace):
    owner, controller = workspace
    dialog = _open(owner, controller)
    assert dialog.name_input.selectedText() == tr("Mi plantilla")
    dialog.name_input.setText("   ")
    assert not dialog.save_button.isEnabled()
    QTest.keyClick(dialog.name_input, Qt.Key_Return)
    assert dialog.isVisible() and controller.has_unsaved_changes
    dialog.name_input.setText("  Concursos  ")
    QTest.keyClick(dialog.name_input, Qt.Key_Return)
    assert dialog.result() == QDialog.Accepted
    assert controller.template_name == "Concursos"


@pytest.mark.parametrize("name", ["Convención", "CONVENCIÓN", "Convencion"])
def test_name_collision_keeps_the_first_template_and_allows_renaming(workspace, name):
    owner, controller = workspace
    original = controller.templates.save(Template(name="Convención"))
    before = original.path.read_bytes()
    dialog = _open(owner, controller)
    dialog.name_input.setText(name)
    dialog.save_button.click()
    assert dialog.isVisible() and dialog.error.isVisible()
    assert controller.has_unsaved_changes
    assert original.path.read_bytes() == before
    dialog.name_input.setText("Mi segunda plantilla")
    assert dialog.error.isHidden()
    dialog.save_button.click()
    assert dialog.result() == QDialog.Accepted
    assert len(controller.templates.names()) == 2


@pytest.mark.parametrize("action", ["escape", "close", "cancel"])
def test_cancel_never_changes_the_template(workspace, action):
    owner, controller = workspace
    dialog = _open(owner, controller)
    if action == "escape":
        QTest.keyClick(dialog.name_input, Qt.Key_Escape)
    elif action == "close":
        dialog.close()
    else:
        dialog.cancel_button.setFocus()
        QTest.keyClick(dialog.cancel_button, Qt.Key_Return)
    assert not dialog.isVisible() and dialog.result() == QDialog.Rejected
    assert controller.has_unsaved_changes and controller.templates.names() == []


def test_default_action_in_the_notebook_preserves_strokes(workspace):
    owner, _ = workspace
    dialog = _open(owner)
    assert dialog.cancel_button.isDefault()
    assert dialog.save_button.isHidden() and dialog.name_input.isHidden()
    QTest.keyClick(dialog, Qt.Key_Return)
    assert not dialog.isVisible() and dialog.result() == QDialog.Rejected


@pytest.mark.parametrize("language", ["nl", "el", "hy", "ar"])
def test_wrapped_title_and_distinct_actions(workspace, language):
    from PySide6.QtCore import QLocale
    from PySide6.QtWidgets import QLabel
    from stamper.ui import i18n

    owner, controller = workspace
    owner.setLayoutDirection(QLocale(language).textDirection())
    previous = i18n.current_language()
    try:
        i18n.set_language(language)
        dialog = _open(owner, controller)
        buttons = (dialog.save_button, dialog.discard_button, dialog.cancel_button)
        assert len({button.text() for button in buttons}) == 3
        for label in dialog.findChildren(QLabel):
            if label.isVisible() and label.wordWrap():
                assert label.height() >= label.heightForWidth(label.width())
    finally:
        i18n.set_language(previous)
