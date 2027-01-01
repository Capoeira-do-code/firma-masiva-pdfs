"""Interacción con lotes recientes, sin abrir el gestor de archivos real."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from stamper.services import reveal  # noqa: E402
from stamper.services.history import BatchHistory, BatchHistoryEntry  # noqa: E402
from stamper.ui.dialogs import HistoryDialog  # noqa: E402
from stamper.ui.i18n import tr  # noqa: E402


@pytest.fixture
def history_dialog(tmp_path):
    app = QApplication.instance() or QApplication([])
    history = BatchHistory(tmp_path / "history.json")
    (tmp_path / "Firmados").mkdir()
    history.add(BatchHistoryEntry("2026-03-20T08:30", 5, 3, 1, 1, "Nóminas",
                                  str(tmp_path / "Firmados")))
    history.add(BatchHistoryEntry("2026-03-21T17:00", 2, 0, 0, 0, cancelled=True))
    dialog = HistoryDialog(history)
    dialog.show()
    app.processEvents()
    yield dialog
    dialog.close()
    dialog.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_search_selects_matching_batch_and_opens_its_folder(history_dialog, tmp_path, monkeypatch):
    dialog = history_dialog
    opened = []
    monkeypatch.setattr(reveal, "open_folder", opened.append)
    assert not dialog._open_button.isEnabled()
    assert tr("Proceso cancelado") in dialog._list.item(0).toolTip()
    for term in ("NOMINAS", "firmados", "20/03/2026"):
        dialog._search.setText(term)
        assert dialog._list.currentRow() == 1
        assert dialog._open_button.isEnabled()
    QTest.keyClick(dialog._search, Qt.Key.Key_Return)
    assert opened == [tmp_path / "Firmados"]
    dialog._search.setText("sin coincidencias")
    assert dialog._empty.isVisible() and dialog._list.currentItem() is None
    assert not dialog._open_button.isEnabled()
    dialog._search.clear()
    assert dialog._list.isVisible() and dialog._list.currentRow() == 0


def test_folder_removed_while_open(history_dialog, tmp_path, monkeypatch):
    dialog = history_dialog
    dialog._list.setCurrentRow(1)
    (tmp_path / "Firmados").rmdir()
    warnings = []
    monkeypatch.setattr(QMessageBox, "information", lambda *args: warnings.append(args))
    monkeypatch.setattr(reveal, "open_folder", lambda *_: pytest.fail("Carpeta ausente"))
    dialog._open_button.click()
    assert len(warnings) == 1
    dialog._list.setCurrentRow(1)
    assert not dialog._open_button.isEnabled()


def test_live_reload_keeps_filter_and_complete_details(history_dialog):
    dialog = history_dialog
    dialog._search.setText("nóminas")
    dialog._history.add(BatchHistoryEntry("2026-03-22T17:00", 8, 8, 0, 0))
    dialog.reload()
    assert dialog._list.currentRow() == 2
    assert dialog._count.text() == "1 / 3"
    details = dialog._list.currentItem().data(Qt.ItemDataRole.AccessibleTextRole)
    assert tr("{0} completados", 3) in details
    assert tr("{0} con error", 1) in details
    assert tr("Omitido").lower() in details


def test_error_filter_combines_with_search_and_selection(history_dialog):
    dialog = history_dialog
    first, second = [dialog._list.itemWidget(dialog._list.item(i)) for i in range(2)]
    assert first.selected and not second.selected
    dialog._errors.click()
    assert not first.selected and second.selected
    assert dialog._count.text() == "1 / 2"
    assert dialog._open_button.isEnabled()
    dialog._search.setText("21/03")
    assert dialog._empty.isVisible() and not dialog._open_button.isEnabled()
    dialog._errors.click()
    assert dialog._list.isVisible() and first.selected
    assert not dialog._open_button.isEnabled()


def test_clear_requires_confirmation_and_preserves_output(history_dialog, tmp_path, monkeypatch):
    dialog = history_dialog
    target = tmp_path / "Firmados" / "ejemplo.pdf"
    target.write_bytes(b"PDF")
    answers = iter([QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Yes])
    monkeypatch.setattr(QMessageBox, "question", lambda *args: next(answers))
    dialog._clear_button.click()
    assert dialog._list.count() == 2
    dialog._clear_button.click()
    assert not BatchHistory(tmp_path / "history.json").entries
    assert dialog._empty.isVisible() and dialog._search.isHidden()
    assert dialog._open_button.isHidden() and dialog._clear_button.isHidden()
    assert target.exists()
