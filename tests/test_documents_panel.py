"""La búsqueda en la cola ubica archivos sin alterar el lote del editor."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from stamper.ui.documents_model import DocumentsModel  # noqa: E402
from stamper.ui.panels.documents_panel import DocumentsPanel  # noqa: E402


@pytest.fixture
def documents(tmp_path):
    app = QApplication.instance() or QApplication([])
    model = DocumentsModel()
    panel = DocumentsPanel(model)
    panel.resize(258, 540)
    panel.show()
    model.add_paths(tmp_path / f"{'Nómina' if n in (2, 8, 15) else 'Acta'} {n}.pdf"
                    for n in range(16))
    app.processEvents()
    yield panel, model
    panel.close()
    panel.deleteLater()


@pytest.mark.parametrize("direction", [Qt.LeftToRight, Qt.RightToLeft])
def test_find_navigates_without_changing_selection_or_batch(documents, direction):
    panel, model = documents
    panel.setLayoutDirection(direction)
    paths = model.paths()
    current = model.entry(1)
    panel.restore_selection([1, 4], current)
    changes = []
    panel.selection_changed.connect(changes.append)
    view = panel.list_view
    scroll_before = view.verticalScrollBar().value()

    panel._find_button.click()
    panel._search.setText(" NOMINA ")
    QApplication.processEvents()
    assert panel._results.text() == "1/3"
    QTest.keyClick(panel._search, Qt.Key_Down)
    assert panel._results.text() == "2/3"
    QTest.keyClick(panel._search, Qt.Key_Return)
    assert panel._results.text() == "3/3"
    panel.resize(212, 450)
    QApplication.processEvents()
    assert view.viewport().rect().contains(view.visualRect(model.index(15, 0)))
    panel._next.click()
    assert panel._results.text() == "1/3"
    QTest.keyClick(panel._search, Qt.Key_Return, Qt.ShiftModifier)
    assert panel._results.text() == "3/3"
    assert all(not view.isRowHidden(i) for i in range(len(paths)))
    QTest.keyClick(panel._search, Qt.Key_Escape)
    assert panel._find_bar.isHidden()
    assert panel._delegate._match_row == -1
    assert view.verticalScrollBar().value() == scroll_before
    assert panel.selected_rows() == [1, 4]
    assert panel.current_entry() is current
    assert not changes
    assert model.paths() == paths


def test_find_tracks_changes_and_delete_in_field_only_edits_query(documents, tmp_path):
    panel, model = documents
    panel._find_button.click()
    panel._search.setText("enero")
    assert panel._results.text() == "0"
    assert not panel._next.isEnabled()
    model.add_paths([tmp_path / "Enero.pdf", tmp_path / "Enero bis.pdf"])
    assert panel._results.text() == "1/2"
    assert panel._next.isEnabled()
    model.remove_rows([16])
    assert panel._results.text() == "1/1"
    assert panel._results.toolTip() == "Enero bis.pdf"
    panel._search.selectAll()
    QTest.keyClick(panel._search, Qt.Key_Delete)
    assert panel._search.text() == ""
    assert model.rowCount() == 17
    panel._search.setText("enero")
    model.clear()
    assert panel._find_bar.isHidden()
    assert not panel._find_button.isEnabled()
    assert panel._delegate._match_row == -1
