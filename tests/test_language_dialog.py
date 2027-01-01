"""Selector de idioma. La elección solo se aplica al confirmar."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QKeySequence  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from stamper.languages import LANGUAGES  # noqa: E402
from stamper.ui.i18n import tr  # noqa: E402
from stamper.ui.language_dialog import LanguageCombo, LanguageDialog  # noqa: E402


@pytest.fixture
def picker():
    app = QApplication.instance() or QApplication([])
    dialog = LanguageDialog("es", None)
    dialog.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    dialog.show()
    dialog.activateWindow()
    app.processEvents()
    yield dialog
    dialog.close()
    dialog.deleteLater()


def test_language_variants_are_searchable_and_accessible(picker):
    assert picker.list.count() == picker.PAGE_SIZE < len(LANGUAGES)
    assert picker.code == "es" and picker.count.text() == f"{picker.PAGE_SIZE} / {len(LANGUAGES)}"
    for tag, native in LANGUAGES.items():
        picker.search.setText(tag.upper())
        assert picker.code == tag
        item = picker.list.currentItem()
        assert item.data(Qt.ItemDataRole.AccessibleTextRole) == native
        assert picker.apply.isEnabled()
        assert bool(picker.note.text()) == (tag not in {"es", "en", "pt"})
    picker.search.setText("PORTUGUES")
    assert picker.count.text() == f"2 / {len(LANGUAGES)}"
    picker.search.setText("chino simplificado")
    assert picker.code == "zh-Hans"
    picker.search.setText("Traditional Chinese")
    assert picker.code == "zh-Hant"


def test_loads_more_at_bottom_and_finds_languages_before_scrolling(picker):
    for query, tag in (("հայերեն", "hy"), ("armenio", "hy"), ("Armenian", "hy"),
                       ("georgiano", "ka"), ("Hrvatski", "hr")):
        picker.search.setText(query)
        assert picker.code == tag
    picker.search.clear()
    QApplication.processEvents()
    assert picker.code == "es"
    while picker.list.count() < len(LANGUAGES):
        bar = picker.list.verticalScrollBar()
        before = picker.list.count()
        bar.setValue(bar.maximum())
        QApplication.processEvents()
        assert picker.list.count() > before
        assert picker.code == "es"
    assert picker.list.count() == len(LANGUAGES)
    assert len({picker.list.item(i).data(Qt.ItemDataRole.UserRole)
                for i in range(picker.list.count())}) == len(LANGUAGES)


def test_language_grid_reflows_and_mirrors(picker):
    rows = picker.list
    for direction in (Qt.LayoutDirection.LeftToRight, Qt.LayoutDirection.RightToLeft):
        picker.setLayoutDirection(direction)
        for width, columns in ((688, 2), (490, 1)):
            picker.resize(width, 560)
            QApplication.processEvents()
            first, second = [rows.visualItemRect(rows.item(i)) for i in range(2)]
            assert rows.viewport().rect().contains(first)
            assert not first.intersects(second)
            assert (first.y() == second.y()) == (columns == 2)
            if columns == 2:
                assert (first.x() > second.x()) == rows.isRightToLeft()


def test_language_keyboard_and_no_match(picker):
    picker.search.setText("----")
    assert picker.code == "" and not picker.apply.isEnabled()
    assert not picker.list.isVisible() and picker._empty.isVisible()
    QTest.keyClick(picker.search, Qt.Key.Key_Return)
    assert picker.isVisible()
    picker.search.setText("pt")
    assert picker.code == "pt"
    QTest.keyClick(picker.search, Qt.Key.Key_Down)
    QApplication.processEvents()
    assert picker.list.hasFocus()
    QTest.keyClick(picker.list, Qt.Key.Key_Down)
    assert picker.code == "pt-BR" and picker.note.text() == tr("Traducción automática")
    QTest.keySequence(picker.list, QKeySequence(QKeySequence.StandardKey.Find))
    assert picker.search.hasFocus() and picker.search.selectedText() == "pt"
    QTest.keyClick(picker.search, Qt.Key.Key_Return)
    assert picker.result() == QDialog.DialogCode.Accepted


def test_language_cancel_does_not_change_combo(picker, monkeypatch):
    combo = LanguageCombo(picker)
    combo.setCurrentIndex(combo.findData("ca"))

    def cancel(dialog):
        dialog.search.setText("arabe")
        assert dialog.code == "ar"
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(LanguageDialog, "exec", cancel)
    combo.showPopup()
    assert combo.currentData() == "ca"
    assert combo.accessibleDescription() == LANGUAGES["ca"]
