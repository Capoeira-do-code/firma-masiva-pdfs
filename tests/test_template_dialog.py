"""Guardar, buscar y usar plantillas con teclado y ratón."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox  # noqa: E402

from stamper.core.models import ImageElement, Template, TextElement  # noqa: E402
from stamper.core.pages import PageScope, PageSelection  # noqa: E402
from stamper.services.template_manager import TemplateEntry  # noqa: E402
from stamper.ui.dialogs import TemplateManagerDialog  # noqa: E402
from stamper.ui.i18n import tr  # noqa: E402


@pytest.fixture
def show_dialog():
    app = QApplication.instance() or QApplication([])
    dialogs = []

    def show(*args, **kwargs):
        dialog = TemplateManagerDialog(*args, **kwargs)
        dialogs.append(dialog)
        dialog.show()
        app.processEvents()
        return dialog

    yield show
    for dialog in dialogs:
        dialog.reject()
        dialog.deleteLater()


def test_save_name_is_separate_from_selected_template(show_dialog):
    dialog = show_dialog(["Contratos", "Facturas"], "Contratos")
    saved, loaded = [], []
    dialog.save_requested.connect(saved.append)
    dialog.load_requested.connect(loaded.append)
    dialog._name.setText("   ")
    assert not dialog._save.isEnabled()
    QTest.keyClick(dialog._name, Qt.Key.Key_Return)
    assert not saved and not loaded
    dialog._name.setText("  Albaranes  ")
    dialog._list.setCurrentRow(1)
    QTest.keyClick(dialog._name, Qt.Key.Key_Return)
    assert saved == ["Albaranes"]
    assert not loaded
    dialog._load.click()
    assert loaded == ["Facturas"]


def test_template_filter_never_acts_on_hidden_selection(show_dialog):
    dialog = show_dialog(["Contratos", "Facturación"], can_save=False)
    loaded = []
    dialog.load_requested.connect(loaded.append)
    assert not dialog._save_card.isVisible()
    dialog._search.setText(" FACTURACION ")
    assert dialog._selected() == "Facturación"
    QTest.keyClick(dialog._search, Qt.Key.Key_Return)
    assert loaded == ["Facturación"]
    dialog._search.setText("nada")
    assert dialog._empty.isVisible() and not dialog._list.isVisible()
    assert dialog._selected() is None
    assert not any(b.isEnabled() for b in (dialog._load, dialog._export, dialog._delete))
    QTest.keyClick(dialog._search, Qt.Key.Key_Return)
    assert loaded == ["Facturación"]
    dialog.refresh(["Albaranes", "Contratos", "Facturación"], "Contratos")
    assert dialog._search.text() == ""
    assert dialog._selected() == "Albaranes"


def test_template_rows_fit_after_resizing(show_dialog):
    dialog = show_dialog([f"Empresa {i}" for i in range(10)])
    third = dialog._list.visualItemRect(dialog._list.item(2))
    assert third.bottom() < dialog._list.viewport().height()
    for width in (dialog.width(), 960, 540):
        dialog.resize(width, dialog.height())
        QApplication.processEvents()
        row = dialog._list.itemWidget(dialog._list.item(0))
        assert row.width() <= dialog._list.viewport().width()


def test_template_filter_uses_description_and_moves_check(show_dialog, tmp_path):
    rows = [TemplateEntry(Template(name=name, elements=[element]), tmp_path / name)
            for name, element in (("Empresa", ImageElement()), ("Facturas", TextElement()))]
    dialog = show_dialog(rows, can_save=False)
    first, second = [dialog._list.itemWidget(dialog._list.item(i)) for i in range(2)]
    assert first.selected and not second.selected
    dialog._search.setText(tr("Texto"))
    assert dialog._selected() == "Facturas"
    assert not first.selected and second.selected
    assert dialog._count.text() == "1 / 2"


def test_template_row_describes_layers_and_loads_on_double_click(show_dialog, tmp_path):
    text = TextElement(pages=PageSelection(PageScope.SPECIFIC, 3))
    template = Template(name="Informes", elements=[ImageElement(), text])
    entry = TemplateEntry(template, tmp_path / "informes.json")
    dialog = show_dialog([entry])
    item = dialog._list.item(0)
    detail = item.data(Qt.ItemDataRole.AccessibleDescriptionRole)
    assert tr("Imagen") in detail and tr("Texto") in detail and tr("Página {0}", 3) in detail
    loaded = []
    dialog.load_requested.connect(loaded.append)
    pos = dialog._list.visualItemRect(item).center()
    QTest.mouseClick(dialog._list.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    QTest.mouseDClick(dialog._list.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    assert loaded == ["Informes"]


def test_import_export_delete_and_empty_state(show_dialog, monkeypatch, tmp_path):
    dialog = show_dialog([], can_save=False)
    assert dialog._empty.isVisible() and dialog._first_import.isVisible()
    assert not dialog._load.isVisible()
    source = tmp_path / "entrada.json"
    target = tmp_path / "salida.json"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(source), ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(target), ""))
    imported, exported, deleted = [], [], []
    dialog.import_requested.connect(imported.append)
    dialog.export_requested.connect(lambda name, path: exported.append((name, path)))
    dialog.delete_requested.connect(deleted.append)
    dialog._first_import.click()
    assert imported == [source]
    dialog.refresh(["Facturas"])
    dialog._export.click()
    assert exported == [("Facturas", target)]
    responses = iter([QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Yes])
    monkeypatch.setattr(QMessageBox, "question", lambda *args: next(responses))
    dialog._delete.click()
    assert deleted == []
    dialog._delete.click()
    assert deleted == ["Facturas"]
    dialog.refresh([])
    assert dialog._empty.isVisible() and dialog._selected() is None
