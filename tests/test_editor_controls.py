"""Comportamiento de las herramientas del panel derecho."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QPixmap  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFrame, QVBoxLayout  # noqa: E402

from stamper.core.models import ImageElement, Placement  # noqa: E402
from stamper.ui.panels.elements_panel import ElementsPanel  # noqa: E402
from stamper.ui.panels.insert_panel import EditorSwitch, InsertPanel  # noqa: E402
from stamper.ui.panels.inspector_panel import InspectorPanel  # noqa: E402


@pytest.fixture
def sidebar():
    app = QApplication.instance() or QApplication([])
    frame = QFrame()
    frame.setObjectName("Inspector")
    frame.setFixedWidth(368)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    yield frame
    frame.close()
    frame.deleteLater()
    app.processEvents()


def test_switch_takes_the_place_of_the_heading_without_moving_draw(sidebar):
    switch = EditorSwitch()
    insert = InsertPanel(QPixmap())
    sidebar.layout().addWidget(switch)
    sidebar.layout().addWidget(insert)
    sidebar.layout().addStretch()
    sidebar.show()
    QApplication.processEvents()
    initial = insert.draw.mapTo(sidebar, QPoint())
    assert not switch.isVisible()
    insert.draw.set_compact(True)
    switch.set_state(1, False)
    QApplication.processEvents()
    assert switch.isVisible() and switch.add.isChecked()
    assert insert.draw.mapTo(sidebar, QPoint()) == initial
    switch.set_state(2, True)
    assert switch.edit.isChecked() and not switch.add.isChecked()
    switch.set_state(0, False)
    insert.draw.set_compact(False)
    QApplication.processEvents()
    assert not switch.isVisible()
    assert insert.draw.mapTo(sidebar, QPoint()) == initial


def test_angle_presets_follow_the_slider_and_the_current_layer(sidebar):
    inspector = InspectorPanel()
    sidebar.layout().addWidget(inspector)
    image = ImageElement(placement=Placement(rotation=180))
    edits = []
    inspector.placement_edited.connect(lambda eid, placement: edits.append((eid, placement.rotation)))
    inspector.set_element(image, 2)
    assert not edits and inspector._angles.value() == 180
    inspector._rotation.slider.setValue(32)
    assert inspector._angles.value() is None
    inspector._angles._group.button(1).click()
    assert inspector._rotation.value() == inspector._angles.value() == 90
    inspector.set_element(ImageElement(placement=Placement(rotation=43)), 2)
    assert inspector._angles.value() is None
    assert edits == [(image.id, 32), (image.id, 90)]


@pytest.mark.parametrize("direction", [Qt.LayoutDirection.LeftToRight, Qt.LayoutDirection.RightToLeft])
def test_layer_controls_mirror_with_the_language(sidebar, direction):
    sidebar.setLayoutDirection(direction)
    panel = ElementsPanel(sidebar)
    sidebar.layout().addWidget(panel)
    image = ImageElement()
    panel.set_elements([image], image.id)
    sidebar.show()
    QApplication.processEvents()
    actions = []
    panel.duplicate_requested.connect(lambda eid: actions.append(("copy", eid)))
    panel.delete_requested.connect(lambda eid: actions.append(("delete", eid)))
    rect = panel.list.visualItemRect(panel.list.currentItem())
    for offset in (45, 15):
        x = rect.left() + offset if panel.isRightToLeft() else rect.right() - offset
        QTest.mouseClick(panel.list.viewport(), Qt.MouseButton.LeftButton,
                         pos=QPoint(x, rect.center().y()))
    assert actions == [("copy", image.id), ("delete", image.id)]
