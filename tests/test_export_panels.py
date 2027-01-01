"""Comprobar el nombre antes de exportar y consultar los archivos creados."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication, QEvent, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from conftest import make_pdf  # noqa: E402
from stamper.core.batch import BatchProgress, BatchReport, ItemResult, ItemStatus  # noqa: E402
from stamper.core.models import DEFAULT_FILENAME_TEMPLATE, OutputConfig, OutputMode  # noqa: E402
from stamper.core.pdf_engine import PDFEngine  # noqa: E402
from stamper.services import reveal  # noqa: E402
from stamper.ui.documents_model import DocumentsModel  # noqa: E402
from stamper.ui.panels.output_panel import OutputPanel  # noqa: E402
from stamper.ui.panels.progress_panel import ProgressPanel  # noqa: E402


@pytest.fixture
def holder():
    app = QApplication.instance() or QApplication([])
    host = QWidget()
    host.resize(1000, 620)
    host.show()
    app.processEvents()
    yield host
    host.close()
    host.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_preview_tracks_metadata_and_batch_position(holder, tmp_path):
    docs = DocumentsModel(holder)
    first, second = docs.add_paths([make_pdf(tmp_path / "uno.pdf"),
                                    make_pdf(tmp_path / "dos.pdf", pages=4)])
    panel = OutputPanel(holder, documents=docs)
    panel.set_config(OutputConfig(mode=OutputMode.SAME_FOLDER, subfolder="Firmados",
                                  filename_template="{index}-{count}-{pages}-{filename}.pdf"))
    panel.set_sample_source(second)
    engine = PDFEngine()
    for path in (first, second):
        docs.set_metadata(path, engine.inspect(path))
    QApplication.processEvents()
    assert panel._preview.text() == "2-2-4-dos.pdf"
    assert panel._path.toolTip() == str(tmp_path / "Firmados")
    assert panel._open.isEnabled() and panel._folder.isHidden()
    assert not (tmp_path / "Firmados").exists()
    docs.remove_rows([0])
    QApplication.processEvents()
    assert panel._preview.text() == "1-1-4-dos.pdf"


def test_folder_picker_token_menu_and_editing(holder, tmp_path):
    panel = OutputPanel(holder)
    panel.set_collapsed(False)
    panel.show()
    requests = []
    panel.folder_requested.connect(lambda: requests.append(True))
    panel.config_edited.connect(panel.set_config)
    assert panel.missing_folder() and not panel._open.isEnabled()
    QTest.mouseClick(panel._folder, Qt.MouseButton.LeftButton)
    assert requests == [True]
    panel.set_folder(str(tmp_path))
    panel._subfolder.setText("Salidas")
    panel._template.clear()
    assert panel._template.text() == ""
    assert panel.config().filename_template == DEFAULT_FILENAME_TEMPLATE
    panel._template.setText("Lote-")
    menu = panel._insert.menu()
    menu.aboutToShow.emit()
    next(a for a in menu.actions() if a.text().startswith("{index}")).trigger()
    assert panel._preview.text() == "Lote-1.pdf"
    panel._template.insert("{desconocida}")
    assert not panel._conflict_warning.isHidden()
    panel.set_collapsed(True)
    assert panel._summary.toolTip() == "Salidas"


def test_result_opens_selected_output_and_handles_issues(holder, tmp_path, monkeypatch):
    opened, errors = [], []
    monkeypatch.setattr(reveal, "open_path", opened.append)
    panel = ProgressPanel(holder)
    panel.show_errors_requested.connect(lambda: errors.append(True))
    first, second = tmp_path / "A" / "uno.pdf", tmp_path / "B" / "dos (1).pdf"
    source = tmp_path / "origen.pdf"
    report = BatchReport([ItemResult(source, ItemStatus.SKIPPED, message="Ya existía"),
                          ItemResult(source, ItemStatus.DONE, first),
                          ItemResult(source, ItemStatus.DONE, second)],
                         output_folders=[first.parent, second.parent])
    panel.show_result(report)
    panel.center_in(holder)
    QApplication.processEvents()
    assert panel.report() is report and panel._errors_button.isVisible()
    assert panel.selected_folder() == first.parent
    panel._files.setCurrentIndex(panel._model.index(2))
    assert panel._files.currentIndex().data() == second.name
    assert panel.selected_folder() == second.parent
    panel._view.click()
    assert opened == [second]
    panel._files.setCurrentIndex(panel._model.index(0))
    assert panel._location.toolTip() == "Ya existía"
    assert panel._view.isHidden()
    panel._files.activated.emit(panel._files.currentIndex())
    assert errors == [True] and opened == [second]


def test_cancelling_preserves_status_and_new_batch_resets_results(holder, tmp_path):
    panel = ProgressPanel(holder)
    panel.start(8)
    panel._cancel.click()
    status = panel._current.toolTip()
    panel.update_progress(BatchProgress(processed=1, total=8, current_name="uno.pdf"))
    assert panel._current.toolTip() == status and not panel._cancel.isEnabled()
    source = tmp_path / "uno.pdf"
    panel.show_result(BatchReport([ItemResult(source, ItemStatus.DONE, source)], cancelled=True))
    assert "1 / 8" in panel._result_detail.text()
    panel.start(4)
    assert panel._cancel.isEnabled() and panel._model.rowCount() == 0
    assert panel.report() is None and panel.selected_folder() is None
    panel.show_result(BatchReport(cancelled=True))
    assert panel._files.isHidden() and not panel._open_folder.isEnabled()
