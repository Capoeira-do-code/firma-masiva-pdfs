"""Favoritos de la libreta de firmas en un perfil temporal."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication, QEvent, QThreadPool, Qt  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from stamper.services.settings_store import InkStyle, SettingsStore  # noqa: E402
from stamper.services.stamp_library import StampLibrary  # noqa: E402
from stamper.ui.ink_favorites import InkFavorites  # noqa: E402


@pytest.fixture
def favorites(tmp_path):
    app = QApplication.instance() or QApplication([])
    widget = InkFavorites(SettingsStore(tmp_path / "preferences.json"))
    widget.resize(250, 34)
    widget.show()
    app.processEvents()
    yield widget
    widget.close()
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_choose_saved_style_and_remove_without_changing_the_tool(favorites, tmp_path):
    f = favorites
    assert f.last_style() is None and not f.star.isEnabled()
    pen = (True, QColor("#1678bf"), 2.4)
    ball = (False, QColor("#1678bf"), 2.4)
    for style in (pen, ball):
        f.set_current(*style)
        assert not f.star.isChecked()
        f.star.click()
        assert f.star.isChecked()
    saved = SettingsStore(tmp_path / "preferences.json")
    assert len(saved.ink_favorites) == 2 and not saved.last_ink_style.fountain
    events = []
    f.selected.connect(lambda *args: events.append(args))
    QTest.mouseClick(f.samples[0], Qt.LeftButton)
    assert events == [pen] and f.last_style() == pen
    assert f.samples[0].isChecked() and not f.samples[1].isChecked()
    QTest.keyClick(f.star, Qt.Key_Space)
    assert not f.star.isChecked() and f.last_style() == pen
    saved.reload()
    assert saved.last_ink_style == InkStyle(True, "#1678bf", 2.4)
    assert saved.ink_favorites == (InkStyle(False, "#1678bf", 2.4),)


def test_four_styles_fit_and_a_fifth_never_overwrites_them(favorites, tmp_path):
    f = favorites
    f.setLayoutDirection(Qt.RightToLeft)
    f.resize(232, 34)
    for n in range(5):
        f.set_current(bool(n % 2), QColor("#fffefb"), 1 + n)
        f.star.click()
    QApplication.processEvents()
    assert not f.star.isEnabled()
    assert f.width() == 232 and f.height() == 34
    assert all(f.rect().contains(b.geometry()) and b.accessibleName() for b in f.samples)
    assert f.samples[0].x() > f.samples[-1].x() > f.star.x()
    assert [b.ink.width for b in f.samples] == [1, 2, 3, 4]
    f.samples[1].setFocus()
    QTest.keyClick(f.samples[1], Qt.Key_Delete)
    assert f.star.isEnabled() and not f.samples[-1].isVisible()
    f.star.click()
    saved = SettingsStore(tmp_path / "preferences.json")
    assert [ink.width for ink in saved.ink_favorites] == [1, 3, 4, 5]


def test_closing_after_a_slider_drag_saves_only_the_final_value(favorites, tmp_path):
    path = tmp_path / "preferences.json"
    for i in range(5, 81):
        favorites.set_current(False, QColor("teal"), i / 10)
    assert not path.exists()
    favorites.hide()
    store = SettingsStore(path)
    assert not store.ink_favorites
    assert store.last_ink_style == InkStyle(False, "#008080", 8.0)
    restored = InkFavorites(store)
    assert restored.last_style() == (False, QColor("teal"), 8.0)
    restored.deleteLater()


def test_invalid_and_duplicate_ink_preferences_are_ignored(tmp_path):
    store = SettingsStore(tmp_path / "preferences.json", autosave=False)
    valid = {"fountain": True, "colour": "#AA82C0", "width": 1.4}
    store.update({
        "last_ink_style": {**valid, "width": True},
        "ink_favorites": [None, "ink", {}, {**valid, "colour": "#xyz"},
                          {**valid, "width": 42}, {**valid, "width": float("nan")},
                          {**valid, "fountain": 1}, valid, valid],
    })
    assert store.last_ink_style is None
    assert store.ink_favorites == (InkStyle(True, "#aa82c0", 1.4),)
    store.reset()
    assert not store.ink_favorites and store.last_ink_style is None


def test_reopening_the_notebook_restores_a_custom_colour_and_the_tool(favorites, tmp_path):
    from stamper.ui.ink_dialog import InkDialog

    custom = (False, QColor("#671675"), 2.7)
    favorites.set_current(*custom)
    favorites.star.click()
    favorites.set_current(True, QColor("#153ebd"), 4.1)
    favorites.hide()
    path = tmp_path / "preferences.json"
    library = StampLibrary(tmp_path / "library")
    pool = QThreadPool()
    dialog = InkDialog(library, pool, favorites, settings=SettingsStore(path))
    dialog.show()
    QApplication.processEvents()
    assert dialog.pen.isChecked() and dialog.width_slider.value() == 41
    dialog.eraser.click()
    QTest.mouseClick(dialog.favorites.samples[0], Qt.LeftButton)
    assert dialog.ball.isChecked() and dialog.custom.isChecked()
    assert dialog.canvas._color == custom[1] and dialog.width_slider.value() == 27
    dialog.close()
    dialog.deleteLater()

    reopened = InkDialog(library, pool, favorites, settings=SettingsStore(path))
    assert reopened.favorites.last_style() == custom
    assert reopened.ball.isChecked() and reopened.custom.isChecked()
    assert reopened.favorites.star.isChecked()
    reopened.deleteLater()
