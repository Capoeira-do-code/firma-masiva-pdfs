"""Las miniaturas se cargan por demanda, sin lecturas durante el cierre."""

import os
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt, QThreadPool  # noqa: E402
from PySide6.QtWidgets import QApplication, QListView  # noqa: E402

from conftest import make_pdf  # noqa: E402
from stamper.core.pdf_engine import PDFEngine  # noqa: E402
from stamper.ui.documents_model import DocumentDelegate, DocumentsModel  # noqa: E402


@pytest.fixture
def queue():
    app = QApplication.instance() or QApplication([])
    pool = QThreadPool()
    pool.setMaxThreadCount(1)
    view = QListView()
    view.resize(280, 130)
    view.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
    view.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    model = DocumentsModel(view)
    view.setModel(model)
    view.setItemDelegate(DocumentDelegate(view, pool=pool))
    yield app, pool, view, model
    view.close()
    assert pool.waitForDone(3000)


def test_visible_rows_only_and_cached_failures(queue, tmp_path, monkeypatch):
    app, pool, view, model = queue
    files = [make_pdf(tmp_path / f"{n}.pdf", rotation=90 if n == 1 else 0)
             for n in range(5)]
    files.append(make_pdf(tmp_path / "plano.pdf", size=(6000, 8000)))
    model.add_paths(files)
    for path in files:
        model.set_metadata(path, PDFEngine().inspect(path))
    files[0].unlink()  # Desaparece después de obtener los metadatos.

    calls = []
    render = PDFEngine.render_page

    def record(engine, path, index, scale):
        calls.append((path, index, threading.get_ident()))
        return render(engine, path, index, scale)

    def paint_rows():
        # Alternar los eventos de pintura y la entrega de las miniaturas.
        for _ in range(12):
            app.processEvents()
            assert pool.waitForDone(3000)

    monkeypatch.setattr(PDFEngine, "render_page", record)
    view.show()
    paint_rows()
    assert {path for path, _, _ in calls} == set(files[:2])
    assert all(index == 0 and thread != threading.get_ident()
               for _, index, thread in calls)
    cache = view.itemDelegate()._thumbnails
    assert cache[files[0]][1] is None
    landscape = cache[files[1]][1]
    assert landscape.width() > landscape.height()

    view.viewport().repaint()
    assert len(calls) == 2
    view.scrollToBottom()
    paint_rows()
    assert files[-2] in cache
    assert files[-1] not in cache
    assert len(calls) == 3
    model.clear()
    assert not cache


def test_disabling_view_cancels_waiting_thumbnail(queue, tmp_path, monkeypatch):
    app, pool, view, model = queue
    path = make_pdf(tmp_path / "contrato.pdf")
    model.add_paths([path])
    model.set_metadata(path, PDFEngine().inspect(path))
    jobs = []
    monkeypatch.setattr(pool, "start", lambda task, priority: jobs.append((task, priority)))
    view.show()
    app.processEvents()
    view.viewport().repaint()
    assert len(jobs) == 1
    task, priority = jobs[0]
    assert priority == -1
    view.setEnabled(False)
    view.viewport().repaint()
    assert task.cancelled.is_set()
    assert len(jobs) == 1
