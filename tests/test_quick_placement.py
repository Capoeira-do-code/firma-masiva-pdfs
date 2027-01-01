"""Comprobaciones del selector de posición y tamaño en el inspector."""

import os

import pytest
from PySide6.QtCore import QEvent, QLocale
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QVBoxLayout

from stamper.core.geometry import PageGeometry
from stamper.core.models import (
    Anchor,
    ImageElement,
    Placement,
    PositionMode,
    SizeMode,
    TextElement,
)
from stamper.core.placement import PlacementEngine
from stamper.core.units import Unit, format_pt, mm_to_pt
from stamper.languages import LANGUAGES
from stamper.services import paths
from stamper.ui import i18n, theme
from stamper.ui.panels.quick_placement import QuickPlacement

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
PAGE = PageGeometry(0, 595.28, 841.89)


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(paths.ENV_OVERRIDE, str(tmp_path_factory.mktemp("ajustes")))
        paths.reset_cache()
        instance = QApplication.instance() or QApplication([])
        previous = theme.active_palette().name
        theme.apply_theme(instance, "light")
        yield instance
        theme.apply_theme(instance, previous)
        paths.reset_cache()


def _inspector():
    host = QFrame()
    host.setObjectName("Inspector")
    host.setFixedWidth(348)
    layout = QVBoxLayout(host)
    layout.setContentsMargins(0, 0, 0, 0)
    quick = QuickPlacement(host)
    layout.addWidget(quick)
    return host, quick


@pytest.fixture
def panel(app):
    host, quick = _inspector()
    host.show()
    yield quick
    host.close()
    host.deleteLater()


@pytest.mark.parametrize("mode", list(PositionMode))
@pytest.mark.parametrize("rotation", [0, 35, 90, 275])
def test_nine_destinations_respect_visual_margins_and_rotation(panel, mode, rotation):
    image = ImageElement(placement=Placement(position_mode=mode, rotation=rotation))
    before = image.to_dict()
    changes = []
    panel.placement_edited.connect(lambda eid, value: changes.append((eid, value)))
    panel.refresh(image, PAGE, 2.5, Unit.MM)
    for anchor, button in panel.page.points.items():
        button.click()
        eid, placement = changes[-1]
        assert eid == image.id
        assert placement.position_mode is mode
        assert placement.rotation == rotation
        assert placement.width == pytest.approx(image.placement.width)
        bounds = PlacementEngine.visual_bounds(placement, PAGE, 2.5)
        fx, fy = anchor.factors
        assert bounds.x == pytest.approx(mm_to_pt(14) + fx * (PAGE.width - bounds.width - mm_to_pt(28)))
        assert bounds.y == pytest.approx(mm_to_pt(14) + fy * (PAGE.height - bounds.height - mm_to_pt(28)))
        assert button.isChecked()
        assert button.accessibleName() == i18n.tr(anchor.label)
    assert len(changes) == 9
    assert image.to_dict() == before


def test_drag_previews_without_mutating_the_model_and_commits_once(panel):
    image = ImageElement(placement=Placement(position_mode=PositionMode.ANCHOR, rotation=37))
    before = image.placement.copy()
    original = PlacementEngine.visual_bounds(before, PAGE, 3)
    previews, edits = [], []
    panel.placement_preview.connect(lambda eid, value: previews.append(value))
    panel.placement_edited.connect(lambda eid, value: edits.append(value))
    panel.refresh(image, PAGE, 3, Unit.MM)
    assert not edits and not previews
    panel.slider.setSliderDown(True)
    panel.slider.setValue(panel.slider.maximum())
    assert PlacementEngine.fits_in_page(previews[-1], PAGE, 3)
    panel.slider.setValue(panel.slider.maximum() // 3)
    assert len(previews) == 2 and not edits
    panel.slider.setSliderDown(False)
    assert edits == [previews[-1]]
    after = PlacementEngine.visual_bounds(edits[0], PAGE, 3)
    assert after.right == pytest.approx(original.right)
    assert after.bottom == pytest.approx(original.bottom)
    assert image.placement == before


def test_drag_back_to_initial_width_keeps_exact_values(panel):
    edits = []
    panel.placement_edited.connect(lambda eid, value: edits.append(value))
    panel.refresh(ImageElement(placement=Placement(width=124.123)), PAGE, 2, Unit.MM)
    start = panel.slider.value()
    panel.slider.setSliderDown(True)
    panel.slider.setValue(panel.slider.maximum())
    panel.slider.setValue(start)
    panel.slider.setSliderDown(False)
    assert not edits


@pytest.mark.parametrize("unit", list(Unit))
def test_plus_minus_use_current_unit_and_preserve_unlocked_aspect(panel, unit):
    image = ImageElement(placement=Placement(
        position_mode=PositionMode.RELATIVE, rel_x=.42, rel_y=.47,
        size_mode=SizeMode.RELATIVE, rel_width=.28, keep_aspect=False,
        width=180, height=60))
    rect = PlacementEngine.resolve(image.placement, PAGE, 1)
    edits = []
    panel.placement_edited.connect(lambda eid, value: edits.append(value))
    panel.refresh(image, PAGE, 1, unit)
    assert panel.value.text() == format_pt(rect.width, unit)
    assert panel.page.points[Anchor.CENTER].isChecked()
    panel.larger.click()
    panel.smaller.click()
    assert len(edits) == 2
    assert edits[0].width > edits[1].width
    for value in edits:
        assert value.size_mode is SizeMode.RELATIVE
        assert not value.keep_aspect
        resized = PlacementEngine.resolve(value, PAGE, 1)
        assert resized.center == pytest.approx(rect.center)
        assert resized.width / resized.height == pytest.approx(3)
    assert panel.value.text() == format_pt(rect.width, unit)


def test_large_rotated_image_fits_small_landscape_page(panel):
    page = PageGeometry(1, 150, 88, rotation=90)
    image = ImageElement(placement=Placement(width=680, height=340, rotation=58))
    edits = []
    panel.placement_edited.connect(lambda eid, value: edits.append(value))
    panel.refresh(image, page, 2, Unit.MM)
    panel.page.points[Anchor.BOTTOM_RIGHT].click()
    assert PlacementEngine.fits_in_page(edits[-1], page, 2, tolerance=1e-6)
    assert edits[-1].aspect == pytest.approx(2)
    actual = PlacementEngine.resolve(edits[-1], page, 2)
    assert panel.page.points[PlacementEngine.best_anchor_for(actual, page)].isChecked()


def test_text_hides_size_and_changing_selection_cancels_the_preview(panel):
    edits = []
    panel.placement_edited.connect(lambda eid, value: edits.append(eid))
    panel.refresh(ImageElement(), PAGE, 1, Unit.MM)
    panel.slider.setSliderDown(True)
    panel.slider.setValue(panel.slider.maximum())
    text = TextElement()
    panel.refresh(text, PAGE, None, Unit.MM)
    panel.slider.setSliderDown(False)
    assert not edits
    assert not panel.slider.isVisible() and panel.hint.isVisible()
    panel.page.points[Anchor.TOP_CENTER].click()
    assert edits == [text.id]
    panel.refresh(None, PAGE, None, Unit.MM)
    assert not panel.isVisible()


def test_panel_fits_narrow_inspector_and_positions_are_physical_in_rtl(app):
    original = app.layoutDirection()
    language = i18n._language
    try:
        for code in LANGUAGES:
            i18n.set_language(code)
            app.setLayoutDirection(QLocale(code).textDirection())
            host, quick = _inspector()
            quick.refresh(ImageElement(), PAGE, 2.5, Unit.INCH)
            host.show()
            app.processEvents()
            assert host.minimumSizeHint().width() <= 348, code
            left = quick.page.points[Anchor.TOP_LEFT]
            assert left.x() < quick.page.points[Anchor.TOP_RIGHT].x()
            assert quick.isRightToLeft() == (quick.page.x() > quick.sizing.x())
            for label in quick.findChildren(QLabel):
                if label.wordWrap():
                    assert label.height() >= label.heightForWidth(label.width()), code
            host.close()
            host.deleteLater()
    finally:
        app.setLayoutDirection(original)
        i18n.set_language(language)


def test_long_hint_keeps_all_lines_in_a_compact_inspector(app):
    host, quick = _inspector()
    try:
        quick.refresh(ImageElement(), PAGE, 2.5, Unit.INCH)
        quick.hint.setText("Faites glisser pour déplacer. Tirez sur un coin pour redimensionner.")
        quick.hint.setStyleSheet("font-size: 15px;")
        quick.hint.setMaximumWidth(158)
        host.resize(348, 110)
        host.show()
        app.processEvents()
        # El ajuste de la etiqueta solicita una segunda distribución al padre.
        app.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        assert quick.hint.height() >= quick.hint.heightForWidth(quick.hint.width())
        assert quick.hint.geometry().bottom() < quick.height() <= host.height()
        narrow = quick.hint.minimumHeight()
        quick.hint.setMaximumWidth(400)
        host.setFixedWidth(560)
        app.processEvents()
        app.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        assert quick.hint.minimumHeight() < narrow
        assert quick.hint.height() >= quick.hint.heightForWidth(quick.hint.width())
    finally:
        host.close()
        host.deleteLater()
