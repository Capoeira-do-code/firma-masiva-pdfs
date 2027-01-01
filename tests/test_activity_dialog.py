"""Listados, búsqueda y selección de incidencias sin alterar los datos originales."""

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication, QEvent, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from stamper.core.batch import BatchReport, ItemResult, ItemStatus  # noqa: E402
from stamper.services.log import ActivityLog  # noqa: E402
from stamper.ui.controls import Switch  # noqa: E402
from stamper.ui.dialogs import ErrorsDialog, LogDialog  # noqa: E402


@pytest.fixture
def show():
    app = QApplication.instance() or QApplication([])
    widgets = []

    def display(widget):
        widgets.append(widget)
        widget.show()
        app.processEvents()
        return widget

    yield display
    for widget in widgets:
        widget.close()
        widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_log_search_filters_reload_and_copy(show, tmp_path, monkeypatch):
    log = ActivityLog(tmp_path / "activity.log")
    dialog = show(LogDialog(log))
    assert dialog.empty.isVisible() and not dialog.kind.isEnabled()
    log.info("Inicio")
    log.error("Albarán.pdf  Documento protegido")
    log.warning("Albarán.pdf: Omitido")
    original = log.read()
    dialog.reload()
    assert dialog.model.rowCount() == 3
    dialog.search.setText("albaran")
    assert dialog.model.rowCount() == 2
    dialog.kind.setCurrentIndex(dialog.kind.findData("ERROR"))
    assert dialog.model.rowCount() == 1
    index = dialog.model.index(0)
    assert index.data(Qt.ItemDataRole.ToolTipRole)
    dialog.list.setCurrentIndex(index)
    assert "Documento protegido" in dialog.detail.toPlainText()
    copied = []
    monkeypatch.setattr(QApplication.clipboard(), "setText", copied.append)
    dialog._copy_selected()
    assert copied == [original.splitlines()[1]]
    dialog.search.setText("sin coincidencias")
    assert dialog.empty.isVisible() and dialog.detail.isHidden()
    assert log.read() == original
    log.clear()
    dialog.reload()
    assert not dialog.model.rowCount() and not dialog.kind.isEnabled()


def test_issues_keep_all_details_and_prioritize_errors(show):
    report = BatchReport([
        ItemResult(Path("Correcto.pdf"), ItemStatus.DONE),
        ItemResult(Path("Aviso.pdf"), ItemStatus.DONE, warnings=["fuente"]),
        ItemResult(Path("Test.pdf"), ItemStatus.SKIPPED, message="Existe"),
        ItemResult(Path("Árbol.pdf"), ItemStatus.ERROR, message="Protegido", warnings=["Aviso"]),
    ])
    dialog = show(ErrorsDialog(report))
    assert [row.tag for row in dialog.model.visible] == ["ERROR", "OMITIDO", "AVISO"]
    dialog.search.setText("arbol")
    assert dialog.model.rowCount() == 1
    dialog.list.setCurrentIndex(dialog.model.index(0))
    assert "Protegido Aviso" in dialog.detail.toPlainText()
    dialog.search.clear()
    dialog.kind.setCurrentIndex(dialog.kind.findData("AVISO"))
    assert [row.title for row in dialog.model.visible] == ["Aviso.pdf"]


def test_switch_accepts_keyboard_and_pointer_in_both_directions(show):
    switch = show(Switch("Incluir subcarpetas"))
    for direction in (Qt.LeftToRight, Qt.RightToLeft):
        switch.setLayoutDirection(direction)
        QTest.keyClick(switch, Qt.Key.Key_Space)
        assert switch.isChecked()
        QTest.mouseClick(switch, Qt.MouseButton.LeftButton)
        assert not switch.isChecked()
        assert not switch.grab().isNull()
