"""Edición local de tinta y recepción de trazos normalizados."""

import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from stamper.services import paths  # noqa: E402
from stamper.services.stamp_library import StampLibrary  # noqa: E402
from stamper.ui.ink_canvas import InkCanvas  # noqa: E402
from stamper.ui.ink_io import InkSaveTask, save_ink  # noqa: E402
from stamper.ui.panels.stamps_panel import StampsPanel  # noqa: E402


@pytest.fixture
def canvas():
    app = QApplication.instance() or QApplication([])
    widget = InkCanvas()
    widget.resize(600, 300)
    widget.show()
    app.processEvents()
    yield widget
    widget.close()


def _sign(canvas):
    canvas.set_pen(QColor("#304286"), 3, fountain=True)
    canvas._press(QPointF(211, 110), .2)
    canvas._move(QPointF(258, 94), .9)
    canvas._move(QPointF(305, 176), .4)
    canvas._release(QPointF(351, 86))
    canvas.set_pen(QColor("#ac2637"), 4)
    canvas._press(QPointF(220, 180), 1)
    canvas._release(QPointF(372, 192))


def test_ink_only_retains_curves_and_pen_but_no_document(canvas, tmp_path):
    base = QImage(1743, 2249, QImage.Format_ARGB32)
    base.fill(QColor("gold"))
    base.setText("Title", "Título confidencial")
    canvas.set_base(base)
    _sign(canvas)
    library = StampLibrary(tmp_path)
    original = canvas.export_image(False)
    task = InkSaveTask(library, original, "Firma", ink=canvas.export_ink())
    canvas.set_base(None)
    saved = []
    task.signals.finished.connect(saved.append)
    task.run()
    [stamp] = saved
    assert stamp.editable
    data = StampLibrary(tmp_path).load_ink(stamp.id)
    assert set(data) == {"version", "strokes"}
    assert len(data["strokes"]) == 2
    assert all(set(s) == {"pen", "width", "fountain", "parts", "color"}
               for s in data["strokes"])
    assert all("confidencial" not in p.read_text() for p in tmp_path.glob("*.json"))
    assert canvas.restore_ink(data)
    assert not canvas.modified and not canvas.can_undo
    assert canvas.last_pen == (QColor("#ac2637"), 4, False)
    assert canvas.export_image(True) == original
    assert canvas.export_ink() == data
    canvas.set_eraser(True)
    # Borrar el subrayado, manteniendo la primera rúbrica.
    point = canvas._transform().map(canvas._state.strokes[-1].last)
    canvas._press(point, 1)
    canvas._release(point)
    assert canvas.modified and canvas.has_ink
    assert canvas.last_pen == (QColor("#304286"), 3, True)
    canvas.undo()
    assert not canvas.modified and canvas.export_image(False) == original
    canvas.set_eraser(False)
    canvas.resize(860, 455)
    canvas._press(QPointF(105, 55), 1)
    canvas._release(QPointF(338, 48))
    added = canvas.export_ink()["strokes"][-1]
    for key in ("pen", "width", "fountain", "color"):
        assert added[key] == data["strokes"][-1][key]


def test_edge_and_single_dot_are_stable_across_edits(canvas):
    canvas.set_pen(QColor("#153ebd"), 3.5, fountain=True)
    canvas._press(QPointF(150, 140), 1)
    canvas._release(QPointF(-35, 115))
    canvas._press(QPointF(120, 110), 1)
    canvas._release(QPointF(120, 110))
    image = canvas.export_image(False)
    for _ in range(3):
        assert canvas.restore_ink(json.loads(json.dumps(canvas.export_ink())))
        assert canvas.export_image(False) == image


def test_library_copies_preserve_preferences_and_remove_only_unused_files(canvas, tmp_path):
    library = StampLibrary(tmp_path)
    _sign(canvas)
    image, ink = canvas.export_image(False), canvas.export_ink()
    source = save_ink(library, image, "Firma", ink=ink)
    library.remember_use(source.id, width_pt=80., opacity=.78)
    duplicate = library.duplicate(source.id)
    assert library.load_ink(duplicate.id) == ink
    copy = save_ink(library, image, "Firma", source=source, ink=ink)
    assert copy.name != source.name and copy.id != source.id
    assert (copy.width_pt, copy.opacity) == (80, .78)
    assert source.filename == copy.filename
    canvas.add_normalized_strokes([[(.4, .2), (.5, .7)]], 2)
    changed = save_ink(library, canvas.export_image(False), "Variante",
                       source=source, ink=canvas.export_ink())
    assert library.load_ink(source.id) == ink
    assert library.load_ink(changed.id) != ink
    assert changed.filename != source.filename
    library = StampLibrary(tmp_path)
    library.remove(source.id)
    assert library.load_ink(duplicate.id) == ink
    library.remove(duplicate.id)
    assert library.load_ink(copy.id) == ink
    assert (tmp_path / copy.filename).is_file()
    library.remove(copy.id)
    assert not (tmp_path / copy.filename).exists()
    library.remove(changed.id)
    assert list(tmp_path.iterdir()) == [library.index_file]


def test_copy_failure_leaves_original_untouched(canvas, tmp_path, monkeypatch):
    _sign(canvas)
    library = StampLibrary(tmp_path)
    stamp = save_ink(library, canvas.export_image(False), "Firma", ink=canvas.export_ink())
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    monkeypatch.setattr(library, "save", lambda: False)
    canvas.undo()
    with pytest.raises(OSError):
        save_ink(library, canvas.export_image(False), "Nueva", source=stamp,
                 ink=canvas.export_ink())
    assert library.duplicate(stamp.id) is None
    assert not library.remove(stamp.id)
    assert library.stamps == [stamp]
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_missing_or_damaged_vectors_do_not_prevent_using_the_png(canvas, tmp_path):
    _sign(canvas)
    library = StampLibrary(tmp_path)
    stamp = save_ink(library, canvas.export_image(False), "Firma", ink=canvas.export_ink())
    [drawing] = tmp_path.glob("*.ink.json")
    drawing.write_bytes(b"broken")
    assert library.load_ink(stamp.id) is None
    drawing.unlink()
    reloaded = StampLibrary(tmp_path).get(stamp.id)
    assert not reloaded.editable
    assert not QImage(str(tmp_path / reloaded.filename)).isNull()


def test_iphone_signature_is_cropped_centered_and_undoable_in_one_step(canvas):
    canvas.set_zoom(2)
    canvas.set_pen(QColor("#36287c"), 3.5, fountain=True)
    events = []
    canvas.changed.connect(lambda: events.append(canvas.has_ink))
    assert canvas.add_normalized_strokes(
        [[(.34, .1), (.44, .1)], [(.34, .15), (.44, .15)]], 2)
    assert events == [True]
    assert canvas.last_pen == (QColor("#36287c"), 3.5, True)
    bounds = canvas.relative_ink_bounds()
    assert bounds.center().x() == pytest.approx(.5, abs=.005)
    assert bounds.center().y() == pytest.approx(.5, abs=.005)
    assert .38 < bounds.width() < .43
    assert .19 < bounds.height() < .25
    assert canvas.modified
    canvas.undo()
    assert not canvas.has_ink and not canvas.modified
    canvas.redo()
    assert len(canvas.export_ink()["strokes"]) == 2


def test_invalid_geometry_does_not_replace_a_signature(canvas):
    _sign(canvas)
    original = canvas.export_image(False)
    for strokes, aspect in (([], 1), ([[]], 1), ([[(.2, .4)]], 0),
                            ([[(1.2, .5)]], 3), ([[(float("nan"), .1)]], 1)):
        assert not canvas.add_normalized_strokes(strokes, aspect)
    data = canvas.export_ink()
    data["strokes"][0]["parts"][0][1] = float("inf")
    for invalid in (None, {}, {"version": 1, "strokes": [0]}, data):
        assert not canvas.restore_ink(invalid)
    assert canvas.export_image(False) == original


def test_edit_action_only_applies_to_vector_stamps(canvas, tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "stamps_dir", lambda: tmp_path)
    library = StampLibrary(tmp_path)
    _sign(canvas)
    image = canvas.export_image(False)
    raster = save_ink(library, image, "Imagen")
    stamp = save_ink(library, image, "Firma", ink=canvas.export_ink())
    assert stamp.id != raster.id and not raster.editable
    panel = StampsPanel()
    requests = []
    panel.edit_requested.connect(requests.append)
    panel.set_stamps(library.stamps, raster.id)
    panel.set_standalone(True)
    panel.show()
    QApplication.processEvents()
    assert panel.edit_button.isVisible() and not panel.edit_button.isEnabled()
    panel.select(stamp.id)
    panel.edit_button.click()
    panel.setLayoutDirection(Qt.RightToLeft)
    panel.set_standalone(False)
    panel.grab()
    panel.edit_button.click()
    assert requests == [stamp.id, stamp.id]
    panel.set_stamps([raster], raster.id)
    assert panel.edit_button.isHidden()
    panel.close()
