"""Tests del PlacementEngine: la parte de la que depende todo lo demás."""

from __future__ import annotations

import pytest

from stamper.core.geometry import PageGeometry, Rect
from stamper.core.models import (Anchor, Placement, PositionMode, SizeMode)
from stamper.core.placement import MIN_SIZE_PT, PlacementEngine
from stamper.core.units import mm_to_pt, pt_to_mm

from conftest import A4, A4_LANDSCAPE, LETTER

A4_PAGE = PageGeometry(0, A4[0], A4[1], 0)
A4_LAND = PageGeometry(0, A4_LANDSCAPE[0], A4_LANDSCAPE[1], 0)
LETTER_PAGE = PageGeometry(0, LETTER[0], LETTER[1], 0)
ROT90_PAGE = PageGeometry(0, A4[1], A4[0], 90)
ROT180_PAGE = PageGeometry(0, A4[0], A4[1], 180)

ALL_PAGES = [A4_PAGE, A4_LAND, LETTER_PAGE, ROT90_PAGE, ROT180_PAGE]


# ---------------------------------------------------------------------------
# Geometría de página
# ---------------------------------------------------------------------------
def test_rotated_page_reports_swapped_dimensions():
    """En una página a 90 grados el ancho visual es el alto del papel."""
    assert ROT90_PAGE.width == pytest.approx(A4[1])
    assert ROT90_PAGE.height == pytest.approx(A4[0])
    assert ROT90_PAGE.unrotated_width == pytest.approx(A4[0])
    assert ROT90_PAGE.unrotated_height == pytest.approx(A4[1])
    assert ROT90_PAGE.is_landscape


def test_rotated_bounds_grows_but_keeps_centre():
    rect = Rect(100.0, 200.0, 80.0, 40.0)
    for angle in (15, 30, 45, 90, 137, 180, 250, 330):
        bounds = rect.rotated_bounds(angle)
        assert bounds.center_x == pytest.approx(rect.center_x)
        assert bounds.center_y == pytest.approx(rect.center_y)
        assert bounds.width >= min(rect.width, rect.height) - 1e-9
    # A 90 grados exactos la caja es la original con los lados intercambiados.
    quarter = rect.rotated_bounds(90)
    assert quarter.width == pytest.approx(rect.height)
    assert quarter.height == pytest.approx(rect.width)
    # A 0 grados no se toca nada.
    assert rect.rotated_bounds(0) == rect


# ---------------------------------------------------------------------------
# Invariantes de ida y vuelta
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("page", ALL_PAGES, ids=lambda p: f"{p.width:.0f}x{p.height:.0f}r{p.rotation}")
@pytest.mark.parametrize("mode", list(PositionMode))
@pytest.mark.parametrize("anchor", list(Anchor))
def test_apply_rect_is_the_exact_inverse_of_resolve(page, mode, anchor):
    """El ciclo colocar -> arrastrar -> colocar no debe mover nada.

    Es el invariante que garantiza que arrastrar el sello no lo descoloca poco a
    poco, y que la posición guardada describe exactamente lo que se ve.
    """
    placement = Placement(position_mode=mode, anchor=anchor,
                          margin_x=mm_to_pt(12.0), margin_y=mm_to_pt(9.0),
                          width=mm_to_pt(40.0), height=mm_to_pt(15.0),
                          keep_aspect=False, rel_x=0.31, rel_y=0.77)
    original = PlacementEngine.resolve(placement, page)
    recovered = PlacementEngine.apply_rect(placement, original, page)
    again = PlacementEngine.resolve(recovered, page)

    assert again.x == pytest.approx(original.x, abs=1e-6)
    assert again.y == pytest.approx(original.y, abs=1e-6)
    assert again.width == pytest.approx(original.width, abs=1e-6)
    assert again.height == pytest.approx(original.height, abs=1e-6)


@pytest.mark.parametrize("page", ALL_PAGES, ids=lambda p: f"r{p.rotation}")
def test_resolve_of_apply_rect_reproduces_the_rect(page):
    """La otra dirección del invariante: un rectángulo cualquiera se reproduce."""
    target = Rect(page.width * 0.4, page.height * 0.62, 90.0, 36.0)
    for mode in PositionMode:
        placement = Placement(position_mode=mode, anchor=Anchor.BOTTOM_RIGHT,
                              keep_aspect=False)
        updated = PlacementEngine.apply_rect(placement, target, page)
        result = PlacementEngine.resolve(updated, page)
        assert result.x == pytest.approx(target.x, abs=1e-6)
        assert result.y == pytest.approx(target.y, abs=1e-6)
        assert result.width == pytest.approx(target.width, abs=1e-6)
        assert result.height == pytest.approx(target.height, abs=1e-6)


# ---------------------------------------------------------------------------
# Modo ancla
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("page", [A4_PAGE, A4_LAND, LETTER_PAGE, ROT90_PAGE],
                         ids=lambda p: f"{p.width:.0f}x{p.height:.0f}")
def test_anchor_margins_are_respected_on_every_page_size(page):
    """"18 mm del borde derecho" significa lo mismo en A4, Letter y horizontal."""
    placement = Placement(position_mode=PositionMode.ANCHOR,
                          anchor=Anchor.BOTTOM_RIGHT,
                          margin_x=mm_to_pt(18.0), margin_y=mm_to_pt(14.0),
                          width=mm_to_pt(45.0), height=mm_to_pt(18.0),
                          keep_aspect=False)
    rect = PlacementEngine.resolve(placement, page)
    assert pt_to_mm(page.width - rect.right) == pytest.approx(18.0, abs=0.01)
    assert pt_to_mm(page.height - rect.bottom) == pytest.approx(14.0, abs=0.01)
    # Y el tamaño real no cambia con la página.
    assert pt_to_mm(rect.width) == pytest.approx(45.0, abs=0.01)
    assert pt_to_mm(rect.height) == pytest.approx(18.0, abs=0.01)


def test_every_anchor_lands_on_its_corner():
    page = A4_PAGE
    size = mm_to_pt(30.0)
    expectations = {
        Anchor.TOP_LEFT: (0.0, 0.0),
        Anchor.TOP_CENTER: (0.5, 0.0),
        Anchor.TOP_RIGHT: (1.0, 0.0),
        Anchor.MIDDLE_LEFT: (0.0, 0.5),
        Anchor.CENTER: (0.5, 0.5),
        Anchor.MIDDLE_RIGHT: (1.0, 0.5),
        Anchor.BOTTOM_LEFT: (0.0, 1.0),
        Anchor.BOTTOM_CENTER: (0.5, 1.0),
        Anchor.BOTTOM_RIGHT: (1.0, 1.0),
    }
    for anchor, (fx, fy) in expectations.items():
        placement = Placement(position_mode=PositionMode.ANCHOR, anchor=anchor,
                              margin_x=0.0, margin_y=0.0,
                              width=size, height=size, keep_aspect=False)
        rect = PlacementEngine.resolve(placement, page)
        if fx == 0.0:
            assert rect.x == pytest.approx(0.0)
        elif fx == 1.0:
            assert rect.right == pytest.approx(page.width)
        else:
            assert rect.center_x == pytest.approx(page.width / 2)
        if fy == 0.0:
            assert rect.y == pytest.approx(0.0)
        elif fy == 1.0:
            assert rect.bottom == pytest.approx(page.height)
        else:
            assert rect.center_y == pytest.approx(page.height / 2)


# ---------------------------------------------------------------------------
# Modo relativo
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("page", ALL_PAGES, ids=lambda p: f"r{p.rotation}")
def test_relative_position_survives_page_size_changes(page):
    placement = Placement(position_mode=PositionMode.RELATIVE,
                          rel_x=0.76, rel_y=0.88,
                          width=mm_to_pt(45.0), keep_aspect=False)
    rect = PlacementEngine.resolve(placement, page)
    assert rect.center_x / page.width == pytest.approx(0.76)
    assert rect.center_y / page.height == pytest.approx(0.88)


# ---------------------------------------------------------------------------
# Tamaño
# ---------------------------------------------------------------------------
def test_keep_aspect_uses_the_natural_ratio_of_the_content():
    placement = Placement(width=mm_to_pt(40.0), height=mm_to_pt(99.0),
                          keep_aspect=True)
    width, height = PlacementEngine.resolve_size(placement, A4_PAGE,
                                                 natural_aspect=3.0)
    assert width / height == pytest.approx(3.0)
    assert pt_to_mm(width) == pytest.approx(40.0, abs=0.01)


def test_absolute_size_is_identical_across_page_sizes():
    placement = Placement(size_mode=SizeMode.ABSOLUTE, width=mm_to_pt(45.0),
                          keep_aspect=True)
    sizes = {PlacementEngine.resolve_size(placement, page, 2.5)
             for page in (A4_PAGE, LETTER_PAGE, A4_LAND)}
    assert len(sizes) == 1


def test_relative_size_scales_with_the_page_width():
    placement = Placement(size_mode=SizeMode.RELATIVE, rel_width=0.25,
                          keep_aspect=True)
    for page in (A4_PAGE, LETTER_PAGE, A4_LAND):
        width, height = PlacementEngine.resolve_size(placement, page, 2.5)
        assert width / page.width == pytest.approx(0.25)
        assert width / height == pytest.approx(2.5)


def test_size_never_collapses_to_zero():
    placement = Placement(width=0.0, height=0.0, keep_aspect=False)
    width, height = PlacementEngine.resolve_size(placement, A4_PAGE)
    assert width >= MIN_SIZE_PT and height >= MIN_SIZE_PT


# ---------------------------------------------------------------------------
# Conversiones de modo y utilidades
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("page", ALL_PAGES, ids=lambda p: f"r{p.rotation}")
def test_switching_modes_does_not_move_the_element(page):
    """Cambiar de relativo a ancla (o al revés) no debe dar ningún salto visual."""
    start = Placement(position_mode=PositionMode.RELATIVE, rel_x=0.68,
                      rel_y=0.82, width=mm_to_pt(42.0), keep_aspect=False)
    before = PlacementEngine.resolve(start, page)

    to_anchor = PlacementEngine.convert_position_mode(
        start, page, PositionMode.ANCHOR, anchor=Anchor.BOTTOM_RIGHT)
    after = PlacementEngine.resolve(to_anchor, page)
    assert after.x == pytest.approx(before.x, abs=1e-6)
    assert after.y == pytest.approx(before.y, abs=1e-6)

    back = PlacementEngine.convert_position_mode(to_anchor, page,
                                                 PositionMode.RELATIVE)
    final = PlacementEngine.resolve(back, page)
    assert final.x == pytest.approx(before.x, abs=1e-6)
    assert final.y == pytest.approx(before.y, abs=1e-6)


def test_switching_size_mode_keeps_the_current_size():
    placement = Placement(size_mode=SizeMode.ABSOLUTE, width=mm_to_pt(45.0),
                          keep_aspect=True)
    before = PlacementEngine.resolve_size(placement, A4_PAGE, 2.5)
    converted = PlacementEngine.convert_size_mode(placement, A4_PAGE,
                                                  SizeMode.RELATIVE, 2.5)
    after = PlacementEngine.resolve_size(converted, A4_PAGE, 2.5)
    assert after[0] == pytest.approx(before[0], abs=1e-6)
    assert after[1] == pytest.approx(before[1], abs=1e-6)


def test_centring_puts_the_element_in_the_middle():
    placement = Placement(rel_x=0.1, rel_y=0.1, width=100.0, height=50.0,
                          keep_aspect=False)
    centred = PlacementEngine.center_on_page(placement, A4_PAGE)
    rect = PlacementEngine.resolve(centred, A4_PAGE)
    assert rect.center_x == pytest.approx(A4_PAGE.width / 2)
    assert rect.center_y == pytest.approx(A4_PAGE.height / 2)


def test_nudge_moves_by_exact_points():
    placement = Placement(rel_x=0.5, rel_y=0.5, width=100.0, height=50.0,
                          keep_aspect=False)
    before = PlacementEngine.resolve(placement, A4_PAGE)
    moved = PlacementEngine.resolve(
        PlacementEngine.nudge(placement, 7.0, -3.0, A4_PAGE), A4_PAGE)
    assert moved.x == pytest.approx(before.x + 7.0)
    assert moved.y == pytest.approx(before.y - 3.0)


def test_best_anchor_reflects_where_the_element_sits():
    assert PlacementEngine.best_anchor_for(
        Rect(A4_PAGE.width - 120, A4_PAGE.height - 60, 100, 40), A4_PAGE) is Anchor.BOTTOM_RIGHT
    assert PlacementEngine.best_anchor_for(Rect(10, 10, 100, 40), A4_PAGE) is Anchor.TOP_LEFT
    assert PlacementEngine.best_anchor_for(
        Rect(A4_PAGE.width / 2 - 50, A4_PAGE.height / 2 - 20, 100, 40),
        A4_PAGE) is Anchor.CENTER


def test_ensure_visible_keeps_a_grabbable_part_on_the_page():
    far_away = Rect(-500.0, -500.0, 80.0, 40.0)
    fixed = PlacementEngine.ensure_visible(far_away, A4_PAGE)
    assert fixed.right > 0 and fixed.bottom > 0
    assert fixed.x < A4_PAGE.width and fixed.y < A4_PAGE.height


def test_fits_in_page_detects_overflow():
    inside = Placement(rel_x=0.5, rel_y=0.5, width=100.0, height=50.0,
                       keep_aspect=False)
    outside = Placement(rel_x=0.99, rel_y=0.99, width=300.0, height=120.0,
                        keep_aspect=False)
    assert PlacementEngine.fits_in_page(inside, A4_PAGE)
    assert not PlacementEngine.fits_in_page(outside, A4_PAGE)


def test_describe_uses_real_units():
    placement = Placement(position_mode=PositionMode.ANCHOR,
                          anchor=Anchor.BOTTOM_RIGHT,
                          margin_x=mm_to_pt(18.0), margin_y=mm_to_pt(14.0),
                          width=mm_to_pt(45.0), height=mm_to_pt(18.0),
                          keep_aspect=False, rotation=12.0, opacity=0.5)
    text = PlacementEngine.describe(placement, A4_PAGE)
    assert "45.0 mm" in text and "18.0 mm" in text
    assert "12" in text and "50% opacidad" in text
