"""Interacción y salida de la mesa de firma, sin pantalla ni archivos de usuario."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QPoint, QPointF, QSize, Qt  # noqa: E402
from PySide6.QtGui import (QColor, QImage, QInputDevice, QPointingDevice,  # noqa: E402
                           QTabletEvent, QWheelEvent)
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from stamper.ui.ink_canvas import InkCanvas  # noqa: E402


@pytest.fixture
def canvas():
    app = QApplication.instance() or QApplication([])
    widget = InkCanvas()
    widget.resize(400, 200)
    widget.show()
    app.processEvents()
    yield widget
    widget.close()


def paper(width=400, height=200):
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor("#ede9c0"))
    return image


def drag(widget, *points, button=Qt.MouseButton.LeftButton):
    QTest.mousePress(widget, button, pos=QPoint(*points[0]))
    for pt in points[1:]:
        QTest.mouseMove(widget, QPoint(*pt))
    QTest.mouseRelease(widget, button, pos=QPoint(*points[-1]))


def test_transparent_ink_is_tightly_cropped_without_guides(canvas):
    assert not canvas.has_ink and not canvas.can_undo
    assert canvas.export_image(False).isNull()
    assert canvas.export_image(True).isNull()
    changes = []
    canvas.changed.connect(lambda: changes.append(canvas.has_ink))
    ink = QColor("#103aa0")
    canvas.set_pen(ink, 4)
    drag(canvas, (80, 144), (110, 144), (190, 144), (230, 144))
    assert changes == [True]
    image = canvas.export_image(False)
    assert 450 < image.width() < 510 and 12 < image.height() < 60
    assert image.pixelColor(image.width() // 2, image.height() // 2) == ink
    assert image.pixelColor(0, 0).alpha() == 0
    assert image == canvas.export_image(True)
    assert canvas.export_image(False, max_side=120).width() == 120
    canvas.set_zoom(3)
    canvas.resize(710, 430)
    assert canvas.export_image(False) == image


def test_tap_clear_undo_and_new_history_branch(canvas):
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QPoint(175, 70))
    dot = canvas.export_image(False)
    assert dot.width() == dot.height() > 0
    assert dot.pixelColor(dot.width() // 2, dot.height() // 2).alpha() == 255
    canvas.set_pen(QColor("red"), 3)
    drag(canvas, (180, 90), (190, 140))
    both = canvas.export_image(False)
    assert both != dot
    canvas.undo()
    assert canvas.can_redo and canvas.export_image(False) == dot
    canvas.redo()
    assert canvas.export_image(False) == both
    canvas.clear()
    assert not canvas.has_ink and canvas.can_undo
    canvas.resize(600, 300)
    drag(canvas, (20, 100), (95, 140))
    canvas.undo()
    canvas.undo()
    assert canvas.export_image(False) == both
    drag(canvas, (150, 100), (220, 100))
    assert not canvas.can_redo


def test_base_is_letterboxed_and_not_altered_by_ink(canvas):
    base = paper(400, 400)
    base.setDevicePixelRatio(2)
    canvas.set_base(base)
    assert canvas.export_image(True).size() == base.size()
    assert canvas.export_image(False).isNull()
    drag(canvas, (35, 40), (50, 90))   # Franja fuera de la hoja.
    assert not canvas.has_ink
    canvas.set_pen(QColor("blue"), 4)
    drag(canvas, (150, 80), (250, 80))
    combined = canvas.export_image(True)
    assert combined.size() == base.size()
    assert combined.pixelColor(0, 0) == base.pixelColor(100, 160)
    assert combined.pixelColor(200, 160) == QColor("blue")
    assert canvas.export_image(False).pixelColor(0, 0).alpha() == 0
    assert base.devicePixelRatio() == 2 and base.pixelColor(200, 160) != QColor("blue")
    canvas.clear()
    assert canvas.export_image(True).size() == base.size()


def test_manual_crop_moves_resizes_and_only_affects_composite(canvas):
    base = paper(800, 400)
    base.setPixelColor(71, 42, QColor("red"))
    canvas.set_base(base)
    canvas.set_crop_mode(True)
    drag(canvas, (180, 110), (35, 20))
    assert canvas.has_crop and canvas.crop_mode
    assert canvas.export_image(True) == base.copy(70, 40, 290, 180)
    assert canvas.export_image(False).isNull()
    canvas.grab()  # La superposición y los tiradores se pintan solo en pantalla.
    drag(canvas, (70, 50), (100, 60))   # Mover desde dentro.
    assert canvas.export_image(True) == base.copy(130, 60, 290, 180)
    drag(canvas, (65, 30), (40, 50))   # Arrastrar una esquina.
    assert canvas.export_image(True).size() == QSize(340, 140)
    canvas.undo()
    assert canvas.export_image(True).size() == QSize(290, 180)
    canvas.set_crop_mode(False)
    drag(canvas, (70, 60), (90, 60))
    assert canvas.export_image(True).size() == QSize(290, 180)
    ink = canvas.export_image(False)
    canvas.clear_crop()
    assert not canvas.has_crop and canvas.export_image(False) == ink
    assert canvas.export_image(True).size() == base.size()
    canvas.undo()
    assert canvas.has_crop and canvas.export_image(False) == ink
    canvas.clear()
    assert not canvas.has_ink and not canvas.has_crop
    canvas.undo()
    assert canvas.has_ink and canvas.has_crop


def test_zoom_pan_crop_coordinates_and_base_reset(canvas):
    base = paper()
    base.setPixelColor(80, 50, QColor("red"))
    canvas.set_base(base)
    zooms = []
    canvas.zoom_changed.connect(zooms.append)
    canvas.set_zoom(2)
    canvas.set_crop_mode(True)
    QTest.keyPress(canvas, Qt.Key.Key_Space)
    drag(canvas, (50, 50), (150, 90))
    QTest.keyRelease(canvas, Qt.Key.Key_Space)
    drag(canvas, (60, 40), (300, 180))
    assert canvas.export_image(True) == base.copy(80, 50, 120, 70)
    drag(canvas, (210, 80), (120, 70), button=Qt.MouseButton.MiddleButton)
    canvas.set_zoom(100)
    assert canvas.export_image(True) == base.copy(80, 50, 120, 70)
    canvas.set_base(None)
    assert zooms == [2, 8, 1] and canvas.zoom == 1
    assert not canvas.has_crop and not canvas.crop_mode and not canvas.has_ink
    assert not canvas.can_undo and not canvas.can_redo
    assert canvas.export_image(True).isNull()


def test_wheel_zoom_stays_anchored_and_escape_cancels_stroke(canvas):
    base = paper()
    base.setPixelColor(100, 40, QColor("red"))
    canvas.set_base(base)
    anchor = QPointF(100, 40)
    event = QWheelEvent(anchor, anchor, QPoint(), QPoint(0, 120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.ScrollUpdate, False)
    QApplication.sendEvent(canvas, event)
    assert canvas.zoom > 1
    canvas.set_crop_mode(True)
    drag(canvas, (100, 40), (220, 100))
    image = canvas.export_image(True)
    assert image.pixelColor(0, 0) == QColor("red")
    canvas.set_crop_mode(False)
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QPoint(100, 90))
    QTest.mouseMove(canvas, QPoint(107, 100))
    QTest.keyClick(canvas, Qt.Key.Key_Escape)
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QPoint(155, 110))
    assert not canvas.has_ink and canvas.export_image(True) == image


def test_tablet_pressure_uses_single_undo_step(canvas):
    stylus = QPointingDevice("Tablet", 42, QInputDevice.DeviceType.Stylus,
                             QPointingDevice.PointerType.Pen,
                             QInputDevice.Capability.Pressure | QInputDevice.Capability.Position,
                             1, 1)
    canvas.set_pen(QColor("black"), 8)
    for x in range(50, 251, 10):
        kind = (QEvent.Type.TabletPress if x == 50 else
                QEvent.Type.TabletRelease if x == 250 else QEvent.Type.TabletMove)
        point = QPointF(x, 100)
        event = QTabletEvent(kind, stylus, point, point, (x - 40) / 210,
                             0, 0, 0, 0, 0, Qt.KeyboardModifier.NoModifier,
                             Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
        QApplication.sendEvent(canvas, event)
        assert event.isAccepted()
    image = canvas.export_image(False)

    def thickness(x):
        return sum(image.pixelColor(x, y).alpha() > 128 for y in range(image.height()))

    assert thickness(image.width() - 70) > thickness(70) > 0
    canvas.undo()
    assert not canvas.has_ink and not canvas.can_undo


def test_oversized_base_and_preview_are_bounded(canvas):
    canvas.set_base(paper(8192, 64))
    assert canvas.export_image(True).size() == QSize(4096, 32)
    assert canvas.export_image(True, max_side=440).size() == QSize(440, 3)
    assert canvas.export_image(True, max_side=1).size() == QSize(1, 1)


def test_stroke_reaching_the_edge_retains_transparent_margin(canvas):
    drag(canvas, (90, 30), (0, 30), (-40, 30))
    result = canvas.export_image(False)
    y = result.height() // 2
    assert result.pixelColor(4, y).alpha() == 0
    assert result.pixelColor(25, y).alpha() == 255


def test_pen_profiles_and_guide_changes_do_not_repaint_existing_ink(canvas):
    def write():
        drag(canvas, (20, 116), (45, 98), (83, 80), (120, 60), (193, 102), (199, 144))

    canvas.set_pen(QColor("#184abc"), 6, fountain=True)
    write()
    fountain = canvas.export_image(False)
    assert fountain.size() == canvas.export_size(False)
    for paper_style in ("lines", "plain", "dots"):
        canvas.set_guide(paper_style)
        canvas.grab()
        assert canvas.export_image(True) == fountain
    canvas.set_pen(QColor("#184abc"), 6)
    assert canvas.export_image(False) == fountain
    canvas.clear()
    write()
    assert canvas.export_image(False) != fountain


def test_eraser_crosses_strokes_as_one_edit_and_preserves_crop(canvas):
    canvas.set_base(paper())
    canvas.set_crop_mode(True)
    drag(canvas, (10, 10), (390, 185))
    canvas.set_crop_mode(False)
    drag(canvas, (30, 50), (100, 50), (240, 50))
    drag(canvas, (30, 130), (130, 130), (240, 130))
    before = canvas.export_image(True)
    canvas.set_eraser(True)
    drag(canvas, (80, 20), (80, 170))
    assert not canvas.has_ink and canvas.has_crop
    assert canvas.export_image(True).size() == canvas.export_size(True) == QSize(380, 175)
    canvas.undo()
    assert canvas.export_image(True) == before
    canvas.redo()
    assert not canvas.has_ink
    canvas.undo()
    QTest.mousePress(canvas, Qt.LeftButton, pos=QPoint(80, 50))
    QTest.keyClick(canvas, Qt.Key_Escape)
    QTest.mouseRelease(canvas, Qt.LeftButton, pos=QPoint(80, 130))
    assert canvas.export_image(True) == before


def test_eraser_only_removes_touched_ink_and_respects_zoom(canvas):
    drag(canvas, (65, 50), (65, 160), (300, 160), (300, 50))
    first = canvas.export_image(False)
    canvas.set_eraser(True)
    QTest.mouseClick(canvas, Qt.LeftButton, pos=QPoint(186, 98))
    assert canvas.export_image(False) == first
    canvas.set_eraser(False)
    QTest.mouseClick(canvas, Qt.LeftButton, pos=QPoint(185, 90))
    assert canvas.export_image(False) != first
    canvas.set_zoom(2)
    canvas.set_eraser(True)
    QTest.mouseClick(canvas, Qt.LeftButton, pos=QPoint(170, 80))
    assert canvas.export_image(False) == first
