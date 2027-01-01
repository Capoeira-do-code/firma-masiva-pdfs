"""Tests de la interfaz: que la ventana monta, reacciona y no miente.

Se ejecutan con el backend ``offscreen`` de Qt, así que funcionan en un servidor
de integración continua sin pantalla. No comprueban el aspecto (para eso están
las capturas), sino el comportamiento: que el rectángulo del lienzo coincide con
el del motor de colocación, que deshacer devuelve el sello a su sitio y que el
lote actualiza los estados de la lista.

El test más valioso del archivo es
``test_canvas_rect_matches_the_placement_engine``: si el item del lienzo y
``PlacementEngine`` discrepasen, la previsualización estaria engañando al
usuario.
"""

from __future__ import annotations

import os
import threading
import time

import pytest

# Qt debe estar en modo sin pantalla antes de importar cualquier cosa de PySide6.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtCore import QThreadPool                          # noqa: E402
from PySide6.QtWidgets import QApplication                      # noqa: E402

from stamper.core.batch import ItemStatus                        # noqa: E402
from stamper.core.models import (Anchor, PositionMode,   # noqa: E402
                                 BatchPlacementMode)
from stamper.core.pages import PageScope, PageSelection          # noqa: E402
from stamper.core.placement import PlacementEngine               # noqa: E402
from stamper.core.units import Unit, mm_to_pt          # noqa: E402
from stamper.services import paths as app_paths                  # noqa: E402

from conftest import make_marker, make_pdf                       # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    from stamper.ui import theme
    app = QApplication.instance() or QApplication([])
    theme.apply_theme(app, "light")
    yield app


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """Carpeta de datos aislada y material de prueba."""
    monkeypatch.setenv(app_paths.ENV_OVERRIDE, str(tmp_path / "datos-app"))
    app_paths.reset_cache()
    # Las pruebas de interfaz no deben hacer consultas de red.
    from stamper.services.settings_store import SettingsStore
    SettingsStore().auto_updates = False

    sources = tmp_path / "entrada"
    output = tmp_path / "salida"
    sources.mkdir()
    output.mkdir()
    documents = [make_pdf(sources / f"contrato{n}.pdf", pages=2) for n in range(1, 5)]
    (sources / "roto.pdf").write_bytes(b"esto no es un pdf")
    marker = make_marker(tmp_path / "firma.png")

    yield {"sources": sources, "output": output, "documents": documents,
           "marker": marker, "broken": sources / "roto.pdf"}
    app_paths.reset_cache()


@pytest.fixture
def window(qapp, workspace):
    from stamper.ui.controller import AppController
    from stamper.ui.main_window import MainWindow

    controller = AppController()
    win = MainWindow(controller)
    win.show()
    yield win
    # Los tests generan configuraciones deliberadamente; al desmontar la
    # ventana no deben abrir el diálogo interactivo que se prueba aparte.
    win._confirm_close_with_unsaved_changes = lambda: True
    win.close()
    # El cierre puede aplazarse hasta que termine la última vista previa.
    assert wait_for(qapp, lambda: not win.isVisible(), timeout=8)
    win.deleteLater()


def pump(qapp, rounds: int = 30, wait_ms: int = 2500) -> None:
    """Deja avanzar los hilos de fondo y el bucle de eventos."""
    QThreadPool.globalInstance().waitForDone(wait_ms)
    for _ in range(rounds):
        qapp.processEvents()
        time.sleep(0.005)


def wait_for(qapp, predicate, timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return False


# ---------------------------------------------------------------------------
# Arranque
# ---------------------------------------------------------------------------
def test_window_starts_empty_and_says_what_to_do(window):
    assert window.canvas_stack.currentIndex() == 0        # estado vacío
    assert not window.process_button.isEnabled()
    assert "documentos" in window.status_label.text().lower()


def test_home_import_hover_stops_at_the_button_edge(qapp, window):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    window.resize(1220, 760)
    pump(qapp, rounds=2)
    library, button = window.start.library, window.start.signatures
    row = button.parentWidget()
    x = button.geometry().right() + 4 if row.isRightToLeft() else button.x() - 4
    gap = QPoint(x, button.geometry().center().y())
    assert not library.geometry().contains(gap)
    assert not button.geometry().contains(gap)
    for action in (button, library):
        QTest.mouseMove(action, action.rect().center())
        QTest.mouseMove(row, gap)
        qapp.processEvents()
        assert not button.underMouse() and not library.underMouse()
    QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=gap)
    assert window.start.isVisible()


def test_zoom_presets_and_pinned_export_in_compact_editor(qapp, window, workspace):
    window.resize(1000, 620)
    controller = window.controller
    controller.add_paths([workspace["documents"][0]])
    assert wait_for(qapp, lambda: window.canvas_toolbar.isVisible())
    controller.add_text_element()
    pump(qapp, rounds=4)
    actions = window.zoom_label.menu().actions()
    next(a for a in actions if a.text() == "125 %").trigger()
    assert window.page_view.zoom == pytest.approx(1.25)
    assert window.page_view.fit_mode is None
    actions[-1].trigger()
    assert window.page_view.fit_mode == "width"
    assert window.final_preview_button.isVisible()
    assert window.final_preview_button.accessibleName()

    panel = window.output_panel
    panel.set_collapsed(True)
    pump(qapp, rounds=3)
    bottom = window.export_area.geometry().bottom()
    height = window.export_area.height()
    panel.set_collapsed(False)
    assert wait_for(qapp, lambda: window.export_area.height() > height)
    scroll = window.inspector_scroll.verticalScrollBar()
    assert scroll.maximum() > 0
    scroll.setValue(scroll.maximum())
    qapp.processEvents()
    assert window.export_area.geometry().bottom() == bottom
    assert panel._template.isVisible() and window.process_button.isVisible()
    assert window.inspector_scroll.height() >= 106


def test_adding_documents_fills_the_list_and_reads_metadata(qapp, window, workspace):
    controller = window.controller
    controller.add_paths([str(workspace["sources"])])
    assert controller.documents.rowCount() == 5           # 4 válidos + 1 roto

    assert wait_for(qapp, lambda: all(
        entry.info is not None or entry.metadata_error
        for entry in controller.documents.entries))

    usable = controller.documents.usable_paths()
    assert len(usable) == 4
    broken = next(e for e in controller.documents.entries
                  if e.path.name == "roto.pdf")
    assert broken.metadata_error
    assert not broken.is_usable()
    # El documento roto se marca, pero no impide trabajar con el resto.
    assert "2 pag." in next(e for e in controller.documents.entries
                            if e.is_usable()).subtitle()


def test_folder_discovery_does_not_block_the_interface(
        qapp, window, workspace, monkeypatch):
    controller = window.controller
    original = controller.engine.iter_collect_pdfs
    started = threading.Event()
    release = threading.Event()

    def delayed(paths, *, recursive=True, **callbacks):
        started.set()
        release.wait(5.0)
        yield from original(paths, recursive=recursive, **callbacks)

    monkeypatch.setattr(controller.engine, "iter_collect_pdfs", delayed)
    before = time.monotonic()
    controller.add_paths_async([str(workspace["sources"])])
    elapsed = time.monotonic() - before

    assert elapsed < 0.2
    assert started.wait(2.0)
    assert controller.documents.rowCount() == 0

    release.set()
    assert wait_for(qapp, lambda: controller.documents.rowCount() == 5)


def test_folder_discovery_adds_results_before_the_scan_finishes(
        qapp, window, tmp_path, monkeypatch):
    """Un árbol grande enseña los primeros PDFs mientras sigue recorriéndose."""
    controller = window.controller
    first_batch_ready = threading.Event()
    release = threading.Event()
    paths = [tmp_path / f"documento-{index:03}.pdf" for index in range(70)]

    def progressive(_paths, **_callbacks):
        for index, path in enumerate(paths):
            yield path
            if index == 31:
                first_batch_ready.set()
                release.wait(5.0)

    monkeypatch.setattr(controller.engine, "iter_collect_pdfs", progressive)
    monkeypatch.setattr(controller, "_scan_metadata", lambda _paths: None)
    controller.add_paths_async([tmp_path])

    assert first_batch_ready.wait(2.0)
    assert wait_for(qapp, lambda: controller.documents.rowCount() == 32)
    assert window.documents_panel._discovery_active is True

    release.set()
    assert wait_for(qapp, lambda: controller.documents.rowCount() == 70)
    assert wait_for(qapp, lambda: not window.documents_panel._discovery_active)


def test_start_accepts_a_drop_on_the_cover_and_returns_after_clear(qapp, window, workspace):
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDropEvent

    central = window.centralWidget()
    assert window.start.isVisible() and window.cover.isVisible()
    assert not window.cover.image.isNull()
    assert not window.splitter.isVisible() and not window.footer.isVisible()
    assert central.acceptDrops()
    point = window.cover.geometry().center()
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(workspace["documents"][0]))])
    args = (Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier)
    enter = QDragEnterEvent(point, *args)
    qapp.sendEvent(central, enter)
    assert enter.isAccepted() and central.property("dragging")
    drop = QDropEvent(QPointF(point), *args)
    qapp.sendEvent(central, drop)
    assert drop.isAccepted() and not central.property("dragging")
    assert wait_for(qapp, lambda: window.controller.documents.usable_count == 1)
    assert window.splitter.isVisible() and window.footer.isVisible()
    assert not window.cover.isVisible() and not central.acceptDrops()
    window.controller.documents.clear()
    assert wait_for(qapp, window.start.isVisible)
    assert central.acceptDrops()


def test_start_library_uses_one_stamp_before_opening_pdfs(qapp, window, workspace):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    controller = window.controller
    panel = window.stamps_panel
    QTest.mouseClick(window.start.library, Qt.MouseButton.LeftButton)
    assert window.library_view.isVisible() and window.cover.isVisible()
    assert panel.isVisible() and not window.use_stamp_button.isEnabled()
    pump(qapp, rounds=3)
    QTest.keyClick(panel.import_button, Qt.Key.Key_Escape)
    assert wait_for(qapp, window.start.isVisible, timeout=1)
    stamp_id = controller.add_stamp_files([workspace["marker"]])[0]
    window.start.library.click()
    panel.select(stamp_id)
    assert window.use_stamp_button.isEnabled()
    window.use_stamp_button.click()
    assert controller.selected.stamp_id == stamp_id
    assert window.splitter.isVisible() and not window.library_view.isVisible()
    assert window.inspector_layout.indexOf(panel) >= 0
    assert window.canvas_stack.currentIndex() == 0
    controller.add_paths(workspace["documents"][:1])
    assert wait_for(qapp, lambda: window.canvas_stack.currentIndex() == 1)
    assert controller.selected.stamp_id == stamp_id


def test_start_remembers_subfolders_and_editor_widths_after_language_change(qapp, window,
                                                                            workspace):
    value = not window.start.subfolders.isChecked()
    window.start.subfolders.click()
    assert window.controller.settings.include_subfolders == value
    assert window.documents_panel.include_subfolders() == value
    sizes = [276, 650, 404]
    window.controller.settings.update({"splitter_sizes": sizes})
    window._restore_state()
    try:
        window.language_combo.setCurrentIndex(window.language_combo.findData("en"))
        pump(qapp, rounds=3)
        assert window.start.files.text() == "Choose PDFs"
        assert window.start.subfolders.isChecked() == value
        window._save_state()
        assert window.controller.settings.get("splitter_sizes") == sizes
        window.controller.add_paths(workspace["documents"][:1])
        assert wait_for(qapp, window.splitter.isVisible)
        window.documents_panel._subfolders.click()
        assert window.start.subfolders.isChecked() != value
        assert window.controller.settings.include_subfolders != value
    finally:
        window.language_combo.setCurrentIndex(window.language_combo.findData("es"))


def test_selecting_a_document_shows_the_page(qapp, window, workspace):
    controller = window.controller
    controller.add_paths([str(workspace["sources"])])
    wait_for(qapp, lambda: len(controller.documents.usable_paths()) == 4)
    window.documents_panel.select_row(0)
    pump(qapp)

    assert window.canvas_stack.currentIndex() == 1
    assert "Página 1 de 2" in window.page_label.text()
    assert "A4" in window.page_info_label.text()
    assert window.page_view.source is not None


def test_switching_documents_keeps_the_visible_page(qapp, window, workspace):
    controller = window.controller
    controller.add_paths([str(workspace["documents"][0]),
                          str(workspace["documents"][1])])
    assert wait_for(qapp, lambda: len(controller.documents.usable_paths()) == 2)

    controller.select_document(controller.documents.entry(0))
    controller.set_page_index(1)
    pump(qapp)
    assert window.page_view.page_index == 1

    controller.select_document(controller.documents.entry(1))
    pump(qapp)
    assert controller.page_index == 1
    assert window.page_view.page_index == 1
    assert "Página 2 de 2" in window.page_label.text()


# ---------------------------------------------------------------------------
# El invariante que importa
# ---------------------------------------------------------------------------
def test_canvas_rect_matches_the_placement_engine(qapp, window, workspace):
    """El rectángulo del lienzo y el del motor tienen que ser el mismo.

    Si no lo fueran, lo que el usuario ve no sería lo que se va a escribir.
    """
    controller = window.controller
    controller.add_paths([str(workspace["documents"][0])])
    wait_for(qapp, lambda: controller.documents.usable_paths())
    window.documents_panel.select_row(0)
    pump(qapp)

    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    pump(qapp)

    element = controller.elements[0]
    item = window.page_view.page_scene.item_for(element.id)
    assert item is not None

    expected = PlacementEngine.resolve(element.placement,
                                       controller.page_geometry(),
                                       controller.natural_aspect(element))
    assert item.current_rect().rounded(3) == expected.rounded(3)

    # Y sigue coincidiendo después de mover el elemento.
    moved = expected.moved(-mm_to_pt(20.0), -mm_to_pt(15.0))
    controller.commit_placement(
        element.id,
        PlacementEngine.apply_rect(element.placement, moved,
                                   controller.page_geometry()))
    pump(qapp)
    item = window.page_view.page_scene.item_for(element.id)
    again = PlacementEngine.resolve(controller.element(element.id).placement,
                                    controller.page_geometry(),
                                    controller.natural_aspect(element))
    assert item.current_rect().rounded(3) == again.rounded(3)
    assert again.x == pytest.approx(moved.x, abs=0.01)


def test_zoom_does_not_change_the_stored_position(qapp, window, workspace):
    """Cambiar el zoom no puede mover el sello ni un punto."""
    controller = window.controller
    controller.add_paths([str(workspace["documents"][0])])
    wait_for(qapp, lambda: controller.documents.usable_paths())
    window.documents_panel.select_row(0)
    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    pump(qapp)

    element = controller.elements[0]
    before = PlacementEngine.resolve(element.placement,
                                     controller.page_geometry(),
                                     controller.natural_aspect(element))
    for zoom in (0.25, 1.0, 3.0, 0.5):
        window.page_view.set_zoom(zoom)
        pump(qapp, rounds=6)
    after = PlacementEngine.resolve(controller.element(element.id).placement,
                                    controller.page_geometry(),
                                    controller.natural_aspect(element))
    assert after.rounded(6) == before.rounded(6)
    item = window.page_view.page_scene.item_for(element.id)
    assert item.current_rect().rounded(3) == after.rounded(3)


# ---------------------------------------------------------------------------
# Elementos e inspector
# ---------------------------------------------------------------------------
def test_elements_panel_reflects_the_layers(qapp, window, workspace):
    controller = window.controller
    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    controller.add_text_element()
    pump(qapp)

    assert window.elements_panel.list.count() == 2
    # La capa de arriba se muestra en la primera fila.
    assert window.elements_panel.list.item(0).text() == controller.elements[-1].name

    controller.toggle_element(controller.elements[0].id, False)
    pump(qapp)
    assert not controller.element(controller.elements[0].id).enabled
    assert len(controller.active_elements) == 1


def test_inspector_shows_measurements_in_millimetres(qapp, window, workspace):
    controller = window.controller
    controller.add_paths([str(workspace["documents"][0])])
    wait_for(qapp, lambda: controller.documents.usable_paths())
    window.documents_panel.select_row(0)
    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    pump(qapp)

    inspector = window.inspector_panel
    assert inspector._width.value_pt() == pytest.approx(
        controller.elements[0].placement.width, abs=0.2)
    assert "mm" in inspector._width.suffix()

    window._apply_unit(Unit.CM)
    pump(qapp)
    assert "cm" in inspector._width.suffix()
    # Cambiar de unidad no cambia la medida real.
    assert inspector._width.value_pt() == pytest.approx(
        controller.elements[0].placement.width, abs=0.2)
    window._apply_unit(Unit.MM)


def test_anchor_mode_shows_the_right_margin_labels(qapp, window, workspace):
    controller = window.controller
    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    pump(qapp)

    element = controller.elements[0]
    placement = element.placement.copy()
    placement.position_mode = PositionMode.ANCHOR
    placement.anchor = Anchor.BOTTOM_RIGHT
    controller.commit_placement(element.id, placement)
    pump(qapp)

    from stamper.ui.widgets import FieldLabel
    label = window.inspector_panel._margin_x_label.findChild(FieldLabel)
    assert label.text() == "Margen derecho"


def test_undo_and_redo_restore_the_position(qapp, window, workspace):
    controller = window.controller
    controller.add_paths([str(workspace["documents"][0])])
    wait_for(qapp, lambda: controller.documents.usable_paths())
    window.documents_panel.select_row(0)
    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    pump(qapp)

    element_id = controller.elements[0].id
    geometry = controller.page_geometry()
    original = PlacementEngine.resolve(controller.element(element_id).placement,
                                       geometry,
                                       controller.natural_aspect(
                                           controller.element(element_id)))

    controller.nudge_element(element_id, mm_to_pt(10.0), mm_to_pt(10.0))
    pump(qapp)
    moved = PlacementEngine.resolve(controller.element(element_id).placement,
                                    geometry, None)
    assert moved.x > original.x

    controller.undo_stack.undo()
    pump(qapp)
    restored = PlacementEngine.resolve(controller.element(element_id).placement,
                                       geometry, None)
    assert restored.x == pytest.approx(original.x, abs=0.01)
    assert restored.y == pytest.approx(original.y, abs=0.01)

    controller.undo_stack.redo()
    pump(qapp)
    assert PlacementEngine.resolve(
        controller.element(element_id).placement, geometry, None
    ).x == pytest.approx(moved.x, abs=0.01)


def test_deleting_and_undoing_brings_the_element_back(qapp, window, workspace):
    controller = window.controller
    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    pump(qapp)
    element_id = controller.elements[0].id

    controller.remove_element(element_id)
    pump(qapp)
    assert controller.elements == []
    assert window.page_view.page_scene.item_for(element_id) is None

    controller.undo_stack.undo()
    pump(qapp)
    assert len(controller.elements) == 1
    assert window.page_view.page_scene.item_for(element_id) is not None


# ---------------------------------------------------------------------------
# Salida y comprobaciones previas
# ---------------------------------------------------------------------------
def test_action_button_says_how_many_and_only_waits_for_real_blockers(
        qapp, window, workspace):
    """El botón se apaga solo por lo que el usuario tiene que resolver.

    La carpeta de destino NO lo bloquea: se pregunta al pulsar. Tener el botón
    apagado por eso era lo que hacía que la aplicación pareciera estropeada.
    """
    controller = window.controller
    controller.add_paths([str(workspace["sources"])])
    wait_for(qapp, lambda: len(controller.documents.usable_paths()) == 4)
    assert not window.process_button.isEnabled()          # aún sin elementos
    assert "firma" in window.status_label.text().lower()

    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    pump(qapp)

    # Ya se puede pulsar aunque no haya carpeta, y se avisa de que se pedirá.
    assert controller.needs_output_folder()
    assert window.process_button.isEnabled()
    assert window.process_button.text() == "Firmar y exportar 4 PDFs"
    assert "carpeta" in window.status_label.text().lower()

    controller.set_output_folder(str(workspace["output"]))
    pump(qapp)
    assert not controller.needs_output_folder()
    assert window.process_button.isEnabled()
    assert "no se modifican" in window.status_label.text()


def test_action_button_is_blocked_only_by_missing_documents_or_elements(
        qapp, window, workspace):
    controller = window.controller
    assert not window.process_button.isEnabled()
    assert controller.blocking_problems()

    controller.add_paths([str(workspace["documents"][0])])
    wait_for(qapp, lambda: controller.documents.usable_paths())
    assert not window.process_button.isEnabled()          # falta el elemento

    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    pump(qapp)
    assert controller.blocking_problems() == []
    assert window.process_button.isEnabled()

    # Un elemento de texto vacío si es un bloqueo real.
    text = controller.add_text_element()
    controller.update_text(text.id, "   ")
    pump(qapp)
    assert controller.blocking_problems()
    assert not window.process_button.isEnabled()


def test_output_panel_previews_the_generated_name(qapp, window, workspace):
    controller = window.controller
    controller.add_paths([str(workspace["documents"][0])])
    wait_for(qapp, lambda: controller.documents.usable_paths())
    window.documents_panel.select_row(0)
    controller.set_output_folder(str(workspace["output"]))
    window.output_panel.set_config(controller.output)
    window.output_panel.set_sample_source(workspace["documents"][0])
    pump(qapp)
    assert "contrato1_firmado.pdf" in window.output_panel._preview.text()


def test_apply_to_all_reports_without_changing_anything(qapp, window, workspace):
    controller = window.controller
    controller.add_paths([str(workspace["sources"])])
    wait_for(qapp, lambda: len(controller.documents.usable_paths()) == 4)
    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    pump(qapp)

    summary = controller.validate_all_documents()
    assert "4 documentos" in summary
    assert "encajan correctamente" in summary
    # No ha tocado ningún archivo.
    assert list(workspace["output"].glob("*.pdf")) == []


def test_overflow_is_reported_in_the_status_strip(qapp, window, workspace):
    controller = window.controller
    controller.add_paths([str(workspace["documents"][0])])
    wait_for(qapp, lambda: controller.documents.usable_paths())
    window.documents_panel.select_row(0)
    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    pump(qapp)

    element = controller.elements[0]
    placement = element.placement.copy()
    placement.position_mode = PositionMode.RELATIVE
    placement.rel_x = 0.99
    placement.rel_y = 0.99
    controller.commit_placement(element.id, placement)
    pump(qapp)
    assert "sobresale" in window.geometry_label.text()


# ---------------------------------------------------------------------------
# Lote completo desde la interfaz
# ---------------------------------------------------------------------------
def test_full_batch_from_the_interface(qapp, window, workspace):
    controller = window.controller
    controller.add_paths([str(workspace["sources"])])
    wait_for(qapp, lambda: len(controller.documents.usable_paths()) == 4)

    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    text = controller.add_text_element()
    controller.update_text(text.id, "Firmado el {date}")
    controller.set_output_folder(str(workspace["output"]))
    pump(qapp)

    reports = []
    controller.batch_finished.connect(reports.append)
    assert controller.start_batch()
    assert window.progress_panel.isVisible()

    assert wait_for(qapp, lambda: bool(reports), timeout=60.0)
    report = reports[0]

    assert len(report.succeeded) == 4
    assert not report.failed
    assert len(list(workspace["output"].glob("*.pdf"))) == 4

    # La lista refleja el resultado.
    statuses = {e.path.name: e.status for e in controller.documents.entries}
    assert statuses["contrato1.pdf"] is ItemStatus.DONE
    # El documento roto no se envía al lote, así que sigue pendiente.
    assert statuses["roto.pdf"] is ItemStatus.PENDING

    # Los originales intactos.
    for document in workspace["documents"]:
        assert document.exists()

    # El panel de resultado está a la vista con los números correctos.
    assert window.progress_panel.isVisible()
    assert window.progress_panel.report() is report
    assert "4 correctos" in report.summary()


def test_history_records_the_batch(qapp, window, workspace):
    controller = window.controller
    controller.add_paths([str(workspace["documents"][0])])
    wait_for(qapp, lambda: controller.documents.usable_paths())
    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    controller.set_output_folder(str(workspace["output"]))
    pump(qapp)

    reports = []
    controller.batch_finished.connect(reports.append)
    controller.start_batch()
    assert wait_for(qapp, lambda: bool(reports), timeout=60.0)
    pump(qapp)

    from stamper.services.history import BatchHistory
    assert BatchHistory().entries, "el lote no se ha registrado en el historial"
    assert "1 completados" in BatchHistory().entries[0].describe()


# ---------------------------------------------------------------------------
# Plantillas y temas
# ---------------------------------------------------------------------------
def test_template_round_trip_through_the_controller(qapp, window, workspace):
    controller = window.controller
    controller.add_paths([str(workspace["documents"][0])])
    wait_for(qapp, lambda: controller.documents.usable_paths())
    window.documents_panel.select_row(0)
    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    text = controller.add_text_element()
    controller.update_text(text.id, "Revisado el {date}")
    controller.set_output_folder(str(workspace["output"]))
    pump(qapp)
    assert controller.has_unsaved_changes

    geometry = controller.page_geometry()
    before = [PlacementEngine.resolve(e.placement, geometry,
                                      controller.natural_aspect(e))
              for e in controller.elements]

    assert controller.save_template("Albaranes")
    assert not controller.has_unsaved_changes
    assert "Albaranes" in controller.templates.names()

    # Se borra todo y se vuelve a cargar.
    for element in list(controller.elements):
        controller.remove_element(element.id)
    pump(qapp)
    assert controller.elements == []
    assert controller.has_unsaved_changes

    assert controller.load_template("Albaranes")
    pump(qapp)
    assert len(controller.elements) == 2
    assert not controller.has_unsaved_changes

    after = [PlacementEngine.resolve(e.placement, geometry,
                                     controller.natural_aspect(e))
             for e in controller.elements]
    for original, restored in zip(before, after):
        assert restored.x == pytest.approx(original.x, abs=0.05)
        assert restored.y == pytest.approx(original.y, abs=0.05)
        assert restored.width == pytest.approx(original.width, abs=0.05)

    # Y los items del lienzo se han vuelto a crear.
    assert len(window.page_view.page_scene.element_items()) == 2


def _answer_unsaved(trigger, respond):
    """Actúa sobre el aviso modal real y devuelve los fallos de Qt a pytest."""
    from PySide6.QtCore import QTimer
    from stamper.ui.unsaved_dialog import UnsavedDialog

    errors = []

    def answer():
        dialog = QApplication.activeModalWidget()
        try:
            assert isinstance(dialog, UnsavedDialog)
            respond(dialog)
            assert not dialog.isVisible(), "La acción no cerró el aviso"
        except Exception as exc:
            errors.append(exc)
            if dialog is not None:
                dialog.reject()

    def reject_if_stuck():
        dialog = QApplication.activeModalWidget()
        if dialog is not None:
            dialog.reject()

    action = QTimer(singleShot=True)
    action.timeout.connect(answer)
    guard = QTimer(singleShot=True)
    guard.timeout.connect(reject_if_stuck)
    action.start(0)
    guard.start(5000)
    try:
        result = trigger()
        if errors:
            raise errors[0]
        assert not action.isActive(), "No apareció el aviso"
        assert guard.isActive(), "El aviso quedó bloqueado"
        return result
    finally:
        action.stop()
        guard.stop()


def test_close_warning_offers_save_discard_and_cancel(window):
    window.controller.add_text_element()

    def choose_cancel(dialog):
        buttons = (dialog.save_button, dialog.discard_button, dialog.cancel_button)
        assert all(button.isVisible() for button in buttons)
        assert [button.text() for button in buttons] == ["Guardar", "Descartar", "Cancelar"]
        dialog.cancel_button.click()

    assert not _answer_unsaved(window._confirm_close_with_unsaved_changes, choose_cancel)
    assert window.controller.has_unsaved_changes


def test_save_from_close_warning_creates_a_template(window):
    element = window.controller.add_text_element()
    window.controller.update_text(element.id, "Trabajo en curso")

    def save(dialog):
        assert dialog.name_input.isVisible()
        dialog.name_input.setText("Trabajo pendiente")
        dialog.save_button.click()

    assert _answer_unsaved(window._confirm_close_with_unsaved_changes, save)
    stored = window.controller.templates.get("Trabajo pendiente")
    assert stored.elements[0].text == "Trabajo en curso"
    assert not window.controller.has_unsaved_changes


@pytest.mark.parametrize("remove_last_layer", [False, True])
def test_save_from_close_warning_updates_the_active_template(window, remove_last_layer):
    element = window.controller.add_text_element()
    assert window.controller.save_template("Plantilla activa")
    if remove_last_layer:
        window.controller.remove_element(element.id)
    else:
        window.controller.update_text(element.id, "Texto modificado")

    def save(dialog):
        assert not dialog.name_input.isVisible()
        assert dialog.active_label.isVisible() and dialog.active_label.text() == "Plantilla activa"
        dialog.save_button.click()

    assert _answer_unsaved(window._confirm_close_with_unsaved_changes, save)
    assert window.controller.templates.names() == ["Plantilla activa"]
    stored = window.controller.templates.get("Plantilla activa")
    if remove_last_layer:
        assert not stored.elements
    else:
        assert stored.elements[0].text == "Texto modificado"
    assert not window.controller.has_unsaved_changes


def test_failed_save_keeps_the_same_close_warning_open_for_retry(qapp, window, monkeypatch):
    controller = window.controller
    element = controller.add_text_element()
    controller.update_text(element.id, "No perder")
    save = controller.templates.save
    attempts = []

    def fail_once(template):
        attempts.append(template.name)
        return None if len(attempts) == 1 else save(template)

    monkeypatch.setattr(controller.templates, "save", fail_once)

    def retry(dialog):
        dialog.name_input.setText("Pendiente")
        dialog.save_button.click()
        assert attempts == ["Pendiente"]
        assert window.isVisible() and controller.has_unsaved_changes
        assert not controller.templates.exists("Pendiente")
        assert QApplication.activeModalWidget() is dialog
        assert dialog.isVisible() and dialog.name_input.text() == "Pendiente"
        assert dialog.error.isVisible() and dialog.error.text() == "No se ha podido guardar la plantilla."
        assert dialog.save_button.isEnabled()
        dialog.save_button.click()

    _answer_unsaved(window.close, retry)
    assert attempts == ["Pendiente", "Pendiente"]
    assert wait_for(qapp, lambda: not window.isVisible())
    assert controller.templates.get("Pendiente").elements[0].text == "No perder"
    assert not controller.has_unsaved_changes


def test_discard_from_close_warning_allows_closing(window):
    window.controller.add_text_element()
    assert _answer_unsaved(window._confirm_close_with_unsaved_changes,
                           lambda dialog: dialog.discard_button.click())
    assert window.controller.has_unsaved_changes
    assert not window.controller.templates.names()


def test_cancel_unsaved_warning_rejects_the_close_event(window):
    from PySide6.QtGui import QCloseEvent

    window.controller.add_text_element()
    event = QCloseEvent()
    _answer_unsaved(lambda: window.closeEvent(event), lambda dialog: dialog.cancel_button.click())
    assert not event.isAccepted()
    assert window.isVisible() and window.controller.has_unsaved_changes


def test_theme_switch_keeps_everything_working(qapp, window, workspace):
    from stamper.ui import theme
    controller = window.controller
    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    pump(qapp)

    for mode in ("dark", "light", "system"):
        window._apply_theme(mode)
        pump(qapp, rounds=8)
        assert theme.active_palette().name in ("light", "dark")
    assert len(controller.elements) == 1
    assert window.page_view.page_scene.item_for(controller.elements[0].id)


def test_paste_without_an_image_does_not_crash(qapp, window):
    assert window.controller.paste_stamp_from_clipboard() is None


# ---------------------------------------------------------------------------
# El sello se ve solo en su página
# ---------------------------------------------------------------------------
def test_stamp_is_only_drawn_on_the_page_it_applies_to(qapp, window, workspace):
    """La previsualización no puede mostrar la firma en páginas que no la llevan.

    Los documentos de prueba tienen 2 páginas. Con el elemento en la primera, la
    segunda página debe verse limpia.
    """
    from stamper.core.pages import PageScope

    controller = window.controller
    controller.add_paths([str(workspace["documents"][0])])
    wait_for(qapp, lambda: controller.documents.usable_paths())
    window.documents_panel.select_row(0)
    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    pump(qapp)

    element = controller.elements[0]
    controller.update_pages(element.id, PageSelection(PageScope.FIRST))
    pump(qapp)

    item = window.page_view.page_scene.item_for(element.id)
    assert item is not None
    assert controller.page_index == 0
    assert item.isVisible(), "el sello debería verse en su propia página"

    # Segunda página: el sello no se aplica ahí, así que no se dibuja.
    controller.set_page_index(1)
    pump(qapp)
    assert not item.isVisible(), (
        "el sello se está dibujando en una página en la que no se aplica")
    assert "no se aplica" in window.geometry_label.text() or \
           "página 1" in window.geometry_label.text()

    # Y al volver, reaparece.
    controller.set_page_index(0)
    pump(qapp)
    assert item.isVisible()


def test_last_page_scope_shows_the_stamp_on_the_last_page(qapp, window, workspace):
    from stamper.core.pages import PageScope

    controller = window.controller
    controller.add_paths([str(workspace["documents"][0])])
    wait_for(qapp, lambda: controller.documents.usable_paths())
    window.documents_panel.select_row(0)
    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    pump(qapp)

    element = controller.elements[0]
    controller.update_pages(element.id, PageSelection(PageScope.LAST))
    pump(qapp)

    # Al cambiar la página del elemento, el visor salta a donde se aplica.
    assert controller.page_index == 1
    item = window.page_view.page_scene.item_for(element.id)
    assert item.isVisible()

    controller.set_page_index(0)
    pump(qapp)
    assert not item.isVisible()


def test_two_elements_on_different_pages_each_show_on_theirs(qapp, window,
                                                             workspace):
    """La forma de firmar en varias páginas es añadir varios elementos."""
    from stamper.core.pages import PageScope

    controller = window.controller
    controller.add_paths([str(workspace["documents"][0])])
    wait_for(qapp, lambda: controller.documents.usable_paths())
    window.documents_panel.select_row(0)
    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    first = controller.elements[0]
    controller.update_pages(first.id, PageSelection(PageScope.FIRST))
    controller.apply_stamp(stamps[0])          # crea un segundo elemento
    pump(qapp)
    assert len(controller.elements) == 1 or len(controller.elements) == 2

    if len(controller.elements) == 1:
        # apply_stamp reutiliza el elemento seleccionado si es de imagen; se
        # añade uno nuevo de forma explicita.
        controller.select_element(None)
        controller.add_image_element(workspace["marker"])
        pump(qapp)
    second = controller.elements[-1]
    controller.update_pages(second.id, PageSelection(PageScope.SPECIFIC, 2))
    pump(qapp)

    items = {e.id: window.page_view.page_scene.item_for(e.id)
             for e in controller.elements}
    controller.set_page_index(0)
    pump(qapp)
    assert items[first.id].isVisible()
    assert not items[second.id].isVisible()

    controller.set_page_index(1)
    pump(qapp)
    assert not items[first.id].isVisible()
    assert items[second.id].isVisible()


def test_batch_only_stamps_the_chosen_page(qapp, window, workspace):
    """Lo que promete la previsualización es lo que hace el lote."""
    import pymupdf
    from stamper.core.pages import PageScope

    controller = window.controller
    controller.add_paths([str(workspace["documents"][0])])
    wait_for(qapp, lambda: controller.documents.usable_paths())
    stamps = controller.add_stamp_files([str(workspace["marker"])])
    controller.apply_stamp(stamps[0])
    controller.update_pages(controller.elements[0].id,
                            PageSelection(PageScope.SPECIFIC, 2))
    controller.set_output_folder(str(workspace["output"]))
    pump(qapp)

    reports = []
    controller.batch_finished.connect(reports.append)
    controller.start_batch()
    assert wait_for(qapp, lambda: bool(reports), timeout=60.0)
    assert len(reports[0].succeeded) == 1

    produced = reports[0].succeeded[0].destination
    doc = pymupdf.open(str(produced))
    try:
        assert doc.page_count == 2
        assert not doc[0].get_images(), "se ha sellado una página no pedida"
        assert len(doc[1].get_images()) == 1
    finally:
        doc.close()


# ---------------------------------------------------------------------------
# Arrastrar y soltar
# ---------------------------------------------------------------------------
def _drop_on_canvas(window, path, view_point):
    """Simula soltar un archivo sobre el lienzo."""
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDropEvent

    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path))])
    view = window.page_view
    enter = QDragEnterEvent(view_point, Qt.DropAction.CopyAction, mime,
                            Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.NoModifier)
    view.dragEnterEvent(enter)
    drop = QDropEvent(QPointF(view_point), Qt.DropAction.CopyAction, mime,
                      Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    view.dropEvent(drop)
    return enter.isAccepted(), drop.isAccepted()


def test_dropping_an_image_creates_the_stamp_where_it_was_dropped(qapp, window,
                                                                  workspace):
    """Apuntar a un sitio y soltar debe poner el sello justo ahí."""
    controller = window.controller
    controller.add_paths([str(workspace["documents"][0])])
    wait_for(qapp, lambda: controller.documents.usable_paths())
    window.documents_panel.select_row(0)
    pump(qapp)

    centre = window.page_view.viewport().rect().center()
    accepted_enter, accepted_drop = _drop_on_canvas(
        window, workspace["marker"], centre)
    pump(qapp)

    assert accepted_enter and accepted_drop
    assert len(controller.elements) == 1
    assert len(controller.library) == 1

    element = controller.elements[0]
    rect = PlacementEngine.resolve(element.placement, controller.page_geometry(),
                                   controller.natural_aspect(element))
    expected = window.page_view.mapToScene(centre)
    assert rect.center_x == pytest.approx(expected.x(), abs=1.0)
    assert rect.center_y == pytest.approx(expected.y(), abs=1.0)


def test_dropping_a_pdf_on_the_canvas_adds_it_to_the_list(qapp, window, workspace):
    controller = window.controller
    controller.add_paths([str(workspace["documents"][0])])
    wait_for(qapp, lambda: controller.documents.usable_paths())
    window.documents_panel.select_row(0)
    pump(qapp)

    before = controller.documents.rowCount()
    _drop_on_canvas(window, workspace["documents"][1],
                    window.page_view.viewport().rect().center())
    pump(qapp)
    assert controller.documents.rowCount() == before + 1


def test_dropping_a_folder_of_pdfs_on_the_panel(qapp, window, workspace):
    controller = window.controller
    window.documents_panel.paths_dropped.emit([str(workspace["sources"])])
    wait_for(qapp, lambda: controller.documents.rowCount() == 5)
    assert wait_for(qapp, lambda: len(controller.documents.usable_paths()) == 4)


def test_dropping_a_text_file_is_ignored(qapp, window, workspace, tmp_path):
    controller = window.controller
    rubbish = tmp_path / "notas.txt"
    rubbish.write_text("hola", encoding="utf-8")
    window._on_paths_dropped([str(rubbish)])
    pump(qapp)
    assert controller.documents.rowCount() == 0
    assert len(controller.library) == 0


def test_library_double_click_places_stamp_on_visible_page(qapp, window,
                                                           workspace):
    """La biblioteca debe usar la página que se ve, no volver a la primera."""
    controller = window.controller
    controller.add_paths([str(workspace["documents"][0])])
    wait_for(qapp, lambda: controller.documents.usable_paths())
    window.documents_panel.select_row(0)
    controller.set_page_index(1)
    controller.add_stamp_files([str(workspace["marker"])])
    pump(qapp)

    item = window.stamps_panel.list.item(0)
    window.stamps_panel._on_item_activated(item)
    pump(qapp)

    assert len(controller.elements) == 1
    assert controller.elements[0].pages.scope is PageScope.SPECIFIC
    assert controller.elements[0].pages.page_number == 2
    assert controller.page_index == 1


def test_dragging_a_saved_stamp_to_canvas_creates_it_at_drop_point(
        qapp, window, workspace):
    from PySide6.QtCore import QMimeData, QPointF, Qt
    from PySide6.QtGui import QDragEnterEvent, QDropEvent
    from stamper.ui.canvas_view import STAMP_MIME_TYPE

    controller = window.controller
    controller.add_paths([str(workspace["documents"][0])])
    wait_for(qapp, lambda: controller.documents.usable_paths())
    window.documents_panel.select_row(0)
    controller.set_page_index(1)
    stamp_id = controller.add_stamp_files([str(workspace["marker"])])[0]
    pump(qapp)

    point = window.page_view.viewport().rect().center()
    mime = QMimeData()
    mime.setData(STAMP_MIME_TYPE, stamp_id.encode("utf-8"))
    enter = QDragEnterEvent(point, Qt.DropAction.CopyAction, mime,
                            Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.NoModifier)
    window.page_view.dragEnterEvent(enter)
    drop = QDropEvent(QPointF(point), Qt.DropAction.CopyAction, mime,
                      Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    window.page_view.dropEvent(drop)
    pump(qapp)

    assert enter.isAccepted() and drop.isAccepted()
    element = controller.elements[0]
    assert element.pages.page_number == 2
    rect = PlacementEngine.resolve(element.placement, controller.page_geometry(),
                                   controller.natural_aspect(element))
    expected = window.page_view.mapToScene(point)
    assert rect.center_x == pytest.approx(expected.x(), abs=1.0)
    assert rect.center_y == pytest.approx(expected.y(), abs=1.0)


def test_preview_page_action_can_send_stamp_to_last_page(
        qapp, window, workspace):
    controller = window.controller
    controller.add_paths([str(workspace["documents"][0])])
    wait_for(qapp, lambda: controller.documents.usable_paths())
    window.documents_panel.select_row(0)
    stamp_id = controller.add_stamp_files([str(workspace["marker"])])[0]
    element = controller.apply_stamp(stamp_id)
    pump(qapp)

    window._set_element_page(element.id, PageScope.LAST)
    pump(qapp)

    assert controller.element(element.id).pages.scope is PageScope.LAST
    assert controller.page_index == 1


def test_right_panel_is_compact_and_progress_has_a_backdrop(qapp, window):
    assert window.elements_panel.title_label.text() == "En el PDF"
    assert not window.editor_switch.isVisible()
    assert window.output_panel.is_collapsed()
    assert window.inspector_panel._geometry_card.is_collapsed()
    assert not window.pages_panel.isVisible()

    window.progress_panel.start(3)
    window.progress_panel.center_in(window)
    pump(qapp)
    assert window.progress_panel.objectName() == "ProgressBackdrop"
    assert window.progress_panel._card.objectName() == "ProgressCard"
    assert window.progress_panel.geometry() == window.rect()
    window.progress_panel.hide()


def test_each_layer_row_has_copy_and_delete_actions(qapp, window, workspace):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    controller = window.controller
    stamp_id = controller.add_stamp_files([str(workspace["marker"])])[0]
    controller.apply_stamp(stamp_id)
    pump(qapp)

    layers = window.elements_panel.list
    rect = layers.visualItemRect(layers.item(0))
    QTest.mouseClick(layers.viewport(), Qt.MouseButton.LeftButton,
                     pos=QPoint(rect.right() - 40, rect.center().y()))
    pump(qapp)
    assert len(controller.elements) == 2

    rect = layers.visualItemRect(layers.item(0))
    QTest.mouseClick(layers.viewport(), Qt.MouseButton.LeftButton,
                     pos=QPoint(rect.right() - 14, rect.center().y()))
    pump(qapp)
    assert len(controller.elements) == 1


def test_collapsible_card_opens_from_the_whole_header(qapp, window):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    card = window.output_panel
    assert card.is_collapsed()
    QTest.mouseClick(card._header_widget, Qt.MouseButton.LeftButton,
                     pos=card._header_widget.rect().center())
    pump(qapp)
    assert not card.is_collapsed()


def test_per_document_mode_remembers_each_pdf_position(qapp, window, workspace):
    controller = window.controller
    controller.add_paths([str(workspace["documents"][0]),
                          str(workspace["documents"][1])])
    wait_for(qapp, lambda: len(controller.documents.usable_paths()) == 2)
    controller.select_document(controller.documents.entry(0))
    stamp_id = controller.add_stamp_files([str(workspace["marker"])])[0]
    element = controller.apply_stamp(stamp_id)
    pump(qapp)

    assert controller.placement_mode is BatchPlacementMode.SAME_POSITION
    controller.set_placement_mode(BatchPlacementMode.PER_DOCUMENT)
    original = PlacementEngine.resolve(
        element.placement, controller.page_geometry(),
        controller.natural_aspect(element))
    controller.nudge_element(element.id, mm_to_pt(20), 0)
    first = PlacementEngine.resolve(
        controller.element(element.id).placement, controller.page_geometry(),
        controller.natural_aspect(controller.element(element.id)))

    controller.select_document(controller.documents.entry(1))
    pump(qapp)
    second_default = PlacementEngine.resolve(
        controller.element(element.id).placement, controller.page_geometry(),
        controller.natural_aspect(controller.element(element.id)))
    assert second_default.x == pytest.approx(original.x, abs=0.1)
    controller.nudge_element(element.id, -mm_to_pt(15), 0)

    controller.select_document(controller.documents.entry(0))
    pump(qapp)
    restored = PlacementEngine.resolve(
        controller.element(element.id).placement, controller.page_geometry(),
        controller.natural_aspect(controller.element(element.id)))
    assert restored.x == pytest.approx(first.x, abs=0.1)

    layouts = controller.elements_by_source(controller.documents.usable_paths())
    assert layouts is not None
    first_x = layouts[workspace["documents"][0]][0].placement.margin_x
    second_x = layouts[workspace["documents"][1]][0].placement.margin_x
    assert first_x != pytest.approx(second_x)


def test_toolbar_button_toggles_batch_placement_mode(qapp, window):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    controller = window.controller
    assert controller.placement_mode is BatchPlacementMode.SAME_POSITION
    assert window.placement_mode_button.text() == "Misma posición"

    QTest.mouseClick(window.placement_mode_button, Qt.MouseButton.LeftButton)
    pump(qapp, rounds=3)
    assert controller.placement_mode is BatchPlacementMode.PER_DOCUMENT
    assert window.placement_mode_button.text() == "Por documento"

    QTest.mouseClick(window.placement_mode_button, Qt.MouseButton.LeftButton)
    pump(qapp, rounds=3)
    assert controller.placement_mode is BatchPlacementMode.SAME_POSITION
    assert window.placement_mode_button.text() == "Misma posición"


def test_macos_icon_uses_the_system_visual_margin(qapp):
    from build.make_icon import render
    from stamper.ui.icons import MACOS_APP_ICON_INSET_RATIO

    image = render(1024, canvas_inset_ratio=MACOS_APP_ICON_INSET_RATIO)
    bounds = image.getchannel("A").getbbox()
    assert bounds is not None
    coverage = (bounds[2] - bounds[0]) / image.width
    assert coverage == pytest.approx(824 / 1024, abs=1 / 1024)
    assert bounds == (100, 100, 924, 924)


def test_language_switch_preserves_work_and_undo(qapp, window, workspace):
    from stamper.services.settings_store import SettingsStore

    controller = window.controller
    controller.add_paths(workspace["documents"])
    assert wait_for(qapp, lambda: controller.documents.usable_count == 4)
    window.documents_panel.select_row(2)
    layer = controller.add_text_element()
    controller.update_text(layer.id, "Mi texto {date}")
    controller.set_page_index(1)
    window.page_view.set_zoom(1.45)
    window.output_panel.set_collapsed(False)
    original = controller.current_template().to_dict()
    for lang, label in (("en", "Sign and export 4 PDFs"),
                        ("pt", "Assinar e exportar 4 PDFs"),
                        ("es", "Firmar y exportar 4 PDFs")):
        window.language_combo.setCurrentIndex(window.language_combo.findData(lang))
        pump(qapp, rounds=4)
        assert window.process_button.text() == label
        assert SettingsStore().language == lang
        assert controller.entry.path == workspace["documents"][2]
        assert window.documents_panel.current_entry() is controller.entry
        assert window.page_view.page_index == 1
        assert window.page_view.zoom == pytest.approx(1.45)
        assert not window.output_panel.is_collapsed()
        assert window.inspector_panel._text_edit.toPlainText() == "Mi texto {date}"
        assert controller.selected_id == layer.id
        assert controller.current_template().to_dict()["elements"] == original["elements"]
    window.undo_button.click()
    assert controller.selected.text == "Firmado el {date}"
    window.redo_button.click()
    assert controller.selected.text == "Mi texto {date}"


def test_tutorial_is_non_modal_and_navigable(qapp, window):
    from stamper.ui.tutorial import TOPICS
    from stamper.ui.translations import TRANSLATIONS
    from string import Formatter

    assert len(window.tutorial_menu.actions()) == len(TOPICS)
    for index, (name, instructions) in enumerate(TOPICS):
        assert name in TRANSLATIONS
        assert all(text in TRANSLATIONS for text in instructions)
        window.tutorial_menu.actions()[index].trigger()
        assert window._tutorial.isVisible()
        assert not window._tutorial.isModal()
        assert window._tutorial.title.text() == name
        assert all(label.text() for label in window._tutorial.steps)
        assert all(not card.picture.image.isNull() for card in window._tutorial.cards)
    window._tutorial.back.click()
    assert window._tutorial.topics.currentRow() == len(TOPICS) - 2
    window._tutorial.next.click()
    window._tutorial.next.click()
    assert not window._tutorial.isVisible()

    def placeholders(text):
        return sorted(field for _, field, _, _ in Formatter().parse(text) if field)

    for source, translations in TRANSLATIONS.items():
        assert len(translations) == 2
        for translation in translations:
            assert translation
            assert placeholders(translation) == placeholders(source), source


def test_tutorial_screenshots_and_zoom(qapp, window):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest
    from stamper.ui.tutorial import TOPICS, capture_path

    for mode in ("light", "dark"):
        for topic, (_, instructions) in enumerate(TOPICS):
            for step in range(len(instructions)):
                assert not QImage(str(capture_path(topic, step, mode))).isNull()
    window._open_tutorial(2)
    dialog = window._tutorial
    dialog.resize(924, 620)
    qapp.processEvents()
    card = dialog.cards[1]
    original = card.picture.size()
    card.picture.click()
    qapp.processEvents()
    assert card.picture.height() > original.height()
    assert card.picture.width() > original.width()
    assert dialog.reduce.isVisible() and not dialog.cards[0].isVisible()
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert dialog.isVisible() and all(item.isVisible() for item in dialog.cards)
    card.picture.click()
    window._open_tutorial(7)
    assert not dialog.reduce.isVisible()
    assert all(item.isVisible() for item in dialog.cards)
    dialog.close()


def test_template_dialog_returns_to_editor_with_saved_or_loaded_selection(window):
    from PySide6.QtCore import QTimer

    controller = window.controller
    layer = controller.add_text_element()
    controller.update_text(layer.id, "Original")

    def save():
        dialog = window._template_dialog
        dialog._name.setText("Contratos")
        QTimer.singleShot(2000, dialog, dialog.reject)
        dialog._save.click()

    QTimer.singleShot(0, window, save)
    window._open_templates()
    assert window.template_combo.currentText() == "Contratos"
    controller.update_text(layer.id, "Otro modelo")
    controller.save_template("Modelo")

    def load():
        dialog = window._template_dialog
        dialog._search.setText("CONTRATOS")
        QTimer.singleShot(2000, dialog, dialog.reject)
        dialog._load.click()

    QTimer.singleShot(0, window, load)
    window._open_templates()
    assert window._template_dialog is None
    assert window.template_combo.currentText() == controller.template_name == "Contratos"
    assert controller.elements[0].text == "Original"


def test_clear_during_import_ignores_late_results(qapp, window, workspace, monkeypatch):
    controller = window.controller
    release = threading.Event()
    started = threading.Event()
    original = controller.engine.iter_collect_pdfs

    def slow_iter(paths, **kwargs):
        started.set()
        release.wait(5)
        yield from original(paths, **kwargs)

    monkeypatch.setattr(controller.engine, "iter_collect_pdfs", slow_iter)
    controller.add_paths_async([workspace["sources"]])
    assert started.wait(2)
    try:
        assert window.documents_panel._clear_button.isEnabled()
        window.documents_panel._clear_button.click()
        assert not window.documents_panel._discovery_active
    finally:
        release.set()
    pump(qapp)
    assert not controller.documents.rowCount()
    assert not controller.documents.pending_count


def test_cannot_export_partial_batch(qapp, window, workspace, monkeypatch):
    controller = window.controller
    controller.add_text_element()
    controller.add_paths(workspace["documents"][:1])
    assert wait_for(qapp, lambda: window.process_button.isEnabled())
    release = threading.Event()
    original = controller.engine.inspect

    def delayed(path):
        release.wait(5)
        return original(path)

    monkeypatch.setattr(controller.engine, "inspect", delayed)
    controller.add_paths(workspace["documents"][1:])
    try:
        assert not window.process_button.isEnabled()
        assert not controller.start_batch()
    finally:
        release.set()
    assert wait_for(qapp, lambda: window.process_button.isEnabled())
    assert controller.documents.usable_count == 4
    assert controller.documents.total_pages() == 8
    controller.documents.remove_rows([0, 2])
    assert controller.documents.total_pages() == 4
    assert controller.documents.row_of(workspace["documents"][3]) == 1
    assert controller.documents.usable_count == 2


def test_slow_output_check_and_close_do_not_block(qapp, window, workspace, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from stamper.core.batch import BatchProcessor

    c = window.controller
    c.add_paths(workspace["documents"])
    assert wait_for(qapp, lambda: c.documents.usable_count == 4)
    c.add_text_element()
    c.set_output_folder(str(workspace["output"]))
    started, release = threading.Event(), threading.Event()

    def slow_check(self, sources):
        started.set()
        release.wait(5)
        return []

    monkeypatch.setattr(BatchProcessor, "validate", slow_check)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Close)
    monkeypatch.setattr(window, "_confirm_close_with_unsaved_changes", lambda: True)
    try:
        before = time.monotonic()
        assert c.start_batch()
        assert started.wait(2)
        assert not window.close()
        assert time.monotonic() - before < 2.5
        assert c.batch_running
        assert window.isVisible()
    finally:
        release.set()
    assert wait_for(qapp, lambda: not window.isVisible())
    assert not c.batch_running
    assert not list(workspace["output"].glob("*.pdf"))


def test_superseded_previews_do_not_queue_rasters(qapp, window, workspace, monkeypatch):
    c = window.controller
    c.add_paths(workspace["documents"][:1])
    assert wait_for(qapp, lambda: c.documents.usable_count == 1)
    started, release = threading.Event(), threading.Event()
    calls = []
    original = c.engine.render_page

    def delayed(*args):
        calls.append(args[1])
        started.set()
        release.wait(5)
        return original(*args)

    monkeypatch.setattr(c.engine, "render_page", delayed)
    try:
        window.page_view.request_render(immediate=True)
        assert started.wait(2)
        for i in range(25):
            c.set_page_index((i + 1) % 2)
    finally:
        release.set()
    assert wait_for(qapp, lambda: not c.pdf_pool.activeThreadCount())
    pump(qapp, rounds=5)
    assert calls[-1] == 1
    assert len(calls) <= 3
    assert not window.page_view.page_scene.page_item.pixmap().isNull()


def test_combo_changes_can_be_saved_and_exported(qapp, window, workspace):
    """Qt entrega cadenas en currentData incluso si addItem recibió un Enum."""
    from stamper.core.models import ConflictPolicy, FontFamily
    from stamper.core.pages import MissingPagePolicy
    from stamper.ui.dialogs import SettingsDialog

    c = window.controller
    c.add_paths(workspace["documents"][:1])
    assert wait_for(qapp, lambda: c.documents.usable_count == 1)
    c.add_text_element()
    window.inspector_panel._family.setCurrentIndex(1)
    assert c.selected.family is FontFamily.SERIF
    window.inspector_panel._bold.click()
    assert c.selected.bold

    dialog = SettingsDialog(c.settings, c.log, window)
    dialog.unit_changed.connect(window._apply_unit)
    dialog._unit.setCurrentIndex(dialog._unit.findData(Unit.CM.value))
    assert c.unit is Unit.CM
    assert "cm" in window.inspector_panel._width.suffix()
    dialog.close()

    window.pages_panel._scope._group.button(2).click()
    window.pages_panel._number.setValue(5)
    window.pages_panel._policy.setCurrentIndex(1)
    assert c.missing_page_policy is MissingPagePolicy.USE_LAST_PAGE
    assert c.selected.pages.page_number == 5

    c.set_output_folder(workspace["output"])
    window.output_panel._conflict.setCurrentIndex(1)
    assert c.output.conflict is ConflictPolicy.SKIP
    assert c.save_template("Exportación")
    assert c.start_batch()
    assert wait_for(qapp, lambda: not c.batch_running)
    assert len(list(workspace["output"].glob("*.pdf"))) == 1


def test_image_preview_runs_off_ui_thread(qapp, window, workspace, monkeypatch):
    from stamper.ui import workers
    controller = window.controller
    stamp = controller.add_stamp_files([workspace["marker"]])[0]
    started, release = threading.Event(), threading.Event()
    operation = workers.remove_white_background

    def slow_preview(*args):
        started.set()
        release.wait(5)
        return operation(*args)

    monkeypatch.setattr(workers, "remove_white_background", slow_preview)
    try:
        start = time.monotonic()
        element = controller.apply_stamp(stamp)
        assert started.wait(2)
        assert time.monotonic() - start < 2.5
        window._open_tutorial()
        assert window._tutorial.isVisible()
        window._tutorial.close()
    finally:
        release.set()
    assert wait_for(qapp, lambda: element.id in window._images)
    assert not window._images[element.id][1].isNull()


def test_preview_scale_is_bounded_even_for_oversized_pages():
    from types import SimpleNamespace
    from stamper.core.pdf_engine import PDFEngine
    page = SimpleNamespace(rect=SimpleNamespace(width=1_000_000, height=800_000))
    scale = PDFEngine._preview_scale(page, 8, 16_000_000)
    assert page.rect.width * page.rect.height * scale ** 2 <= 16_000_001


def test_slider_drag_and_keyboard_changes_are_undoable(qapp, window, workspace):
    c = window.controller
    c.add_paths(workspace["documents"][:1])
    assert wait_for(qapp, lambda: c.documents.usable_count == 1)
    layer = c.add_text_element()
    original = layer.placement.opacity
    slider = window.inspector_panel._opacity.slider
    slider.setSliderDown(True)
    slider.setValue(60)
    slider.setValue(45)
    assert c.selected.placement.opacity == original
    item = window.page_view.page_scene.item_for(layer.id)
    assert item.element.placement.opacity == pytest.approx(0.45)
    slider.setSliderDown(False)
    assert c.selected.placement.opacity == pytest.approx(0.45)
    c.undo_stack.undo()
    assert c.selected.placement.opacity == original

    window.inspector_panel._rotation.slider.setValue(25)
    assert c.selected.placement.rotation == 25
    c.undo_stack.undo()
    assert c.selected.placement.rotation == 0


def test_public_updates_are_optional_and_run_in_background(qapp, window, monkeypatch):
    from stamper.ui.dialogs import SettingsDialog

    c = window.controller
    started, release = threading.Event(), threading.Event()

    def delayed_check():
        started.set()
        release.wait(3)
        return None

    monkeypatch.setattr(c.updater, "check", delayed_check)
    dialog = SettingsDialog(c.settings, c.log, window)
    dialog.check_updates_requested.connect(lambda: c.check_for_updates(manual=True))
    assert not c.check_for_updates()
    assert not dialog._auto_updates.isChecked()
    assert not hasattr(dialog, "_update_token")
    try:
        dialog.check_updates.click()
        assert started.wait(1)
        assert not c.check_for_updates(manual=True)
        assert c._update_busy
    finally:
        release.set()
    assert wait_for(qapp, lambda: not c._update_busy)
    assert not c.settings.auto_updates


def test_update_defers_if_user_started_work_during_restart_timer(window, workspace, monkeypatch):
    from types import SimpleNamespace
    window._pending_update = SimpleNamespace(info=SimpleNamespace(version="2.0.0"))
    window.controller.add_paths(workspace["documents"])
    monkeypatch.setattr(window.controller, "install_update", lambda *_: pytest.fail("restart"))
    assert not window._install_pending_update()
    window._pending_update = None


def _write_signature(canvas):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    at = canvas.rect().center()
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=at - QPoint(56, 0))
    QTest.mouseMove(canvas, at + QPoint(0, -23))
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=at + QPoint(56, 2))


def test_draw_signature_places_new_layer_and_signs_batch(qapp, window, workspace):
    from PIL import Image
    from PySide6.QtCore import QTimer
    from stamper.ui.ink_dialog import InkDialog

    c = window.controller
    originals = [p.read_bytes() for p in workspace["documents"]]
    c.add_paths(workspace["documents"])
    assert wait_for(qapp, lambda: c.documents.usable_count == 4)
    previous = c.apply_stamp(c.add_stamp_files([workspace["marker"]])[0])
    c.set_page_index(1)
    results = []

    def sign():
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, InkDialog):
            results.append((dialog.place_after.isChecked(), dialog.save_button.isEnabled()))
            dialog.name.setText("Azul")
            dialog.document_button.click()
            if wait_for(qapp, lambda: dialog._load_job is None, timeout=4):
                _write_signature(dialog.canvas)
                dialog.save_button.click()

    guard = QTimer(window, singleShot=True)
    guard.timeout.connect(lambda: QApplication.activeModalWidget().done(0)
                          if QApplication.activeModalWidget() else None)
    guard.start(8000)
    QTimer.singleShot(40, sign)
    window.insert_panel.draw.click()
    guard.stop()
    assert results == [(True, False)]
    assert len(c.elements) == len(c.library) == 2
    assert c.element(previous.id).image_path == previous.image_path
    assert c.selected.id != previous.id
    assert c.selected.pages.page_number == 2
    page = c.page_geometry()
    position = PlacementEngine.resolve(c.selected.placement, page, c.natural_aspect(c.selected))
    assert position.center_x / page.width == pytest.approx(.5, abs=.015)
    assert position.center_y / page.height == pytest.approx(.5, abs=.055)
    stamp = c.library.get(c.selected.stamp_id)
    assert stamp.name == "Azul" and stamp.exists()
    with Image.open(stamp.path()) as image:
        assert image.getchannel("A").getextrema() == (0, 255)
        assert image.width > image.height
    c.undo_stack.undo()
    assert len(c.elements) == 1 and stamp.exists()
    c.undo_stack.redo()
    c.set_output_folder(workspace["output"])
    assert c.start_batch()
    assert wait_for(qapp, lambda: not c.batch_running)
    assert len(list(workspace["output"].glob("*.pdf"))) == 4
    assert [p.read_bytes() for p in workspace["documents"]] == originals


def test_draw_on_current_pdf_crop_save_and_switch_pages(qapp, window, workspace):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest
    from stamper.ui.ink_dialog import InkDialog

    c = window.controller
    source = workspace["documents"][1]
    original = source.read_bytes()
    dialog = InkDialog(c.library, c.pdf_pool, window, document=source, page_index=1)
    dialog.show()
    dialog.document_button.click()
    assert wait_for(qapp, lambda: dialog.previous.isEnabled() and dialog._load_job is None)
    assert dialog.page.text() == "Página 2 de 2"
    assert not dialog.include_base.isChecked()
    dialog.previous.click()
    assert wait_for(qapp, lambda: dialog.page.text() == "Página 1 de 2")
    _write_signature(dialog.canvas)
    assert dialog.save_button.isEnabled()
    ink = dialog.canvas.export_image(False)

    def cancel(warning):
        assert warning.parentWidget() is dialog
        assert not warning.save_button.isVisible() and not warning.name_input.isVisible()
        assert warning.discard_button.isVisible() and warning.cancel_button.isVisible()
        warning.cancel_button.click()

    _answer_unsaved(dialog.next.click, cancel)
    assert dialog.page.text() == "Página 1 de 2"
    assert dialog.canvas.export_image(False) == ink and dialog._load_job is None
    _answer_unsaved(dialog.next.click, lambda warning: warning.discard_button.click())
    assert wait_for(qapp, lambda: dialog.page.text() == "Página 2 de 2")
    assert not dialog.canvas.has_ink
    _write_signature(dialog.canvas)
    ink = dialog.canvas.export_image(False)
    _answer_unsaved(lambda: dialog.load_base(workspace["broken"]),
                    lambda warning: warning.discard_button.click())
    assert wait_for(qapp, lambda: dialog._load_job is None)
    assert dialog.notice.text()
    assert dialog.canvas.export_image(False) == ink and dialog._source == source

    dialog.crop_button.click()
    center = dialog.canvas.rect().center()
    QTest.mousePress(dialog.canvas, Qt.MouseButton.LeftButton, pos=center - QPoint(75, 38))
    QTest.mouseRelease(dialog.canvas, Qt.MouseButton.LeftButton, pos=center + QPoint(75, 38))
    assert dialog.canvas.has_crop and dialog.include_base.isChecked()
    expected = dialog.canvas.export_image(True)
    dialog.place_after.setChecked(False)
    dialog.save_button.click()
    assert wait_for(qapp, lambda: not dialog.isVisible())
    assert dialog.stamp is not None
    actual = QImage(str(dialog.stamp.path()))
    assert actual.size() == expected.size() and actual.pixelColor(0, 0).alpha() == 255
    assert source.read_bytes() == original
    dialog.deleteLater()


def test_signature_picture_can_be_saved_whole_or_as_ink(qapp, window, workspace):
    from PySide6.QtGui import QImage
    from stamper.ui.ink_dialog import InkDialog

    c = window.controller
    source = workspace["marker"]
    before = source.read_bytes()
    dialog = InkDialog(c.library, c.pdf_pool, window)
    dialog.show()
    dialog.load_base(workspace["documents"][0])
    dialog.load_base(source)  # Una respuesta anterior no debe cambiar la base.
    assert wait_for(qapp, lambda: dialog._source == source)
    assert dialog.include_base.isChecked() and not dialog.place_after.isVisible()
    _write_signature(dialog.canvas)
    expected = dialog.canvas.export_image(True)
    assert expected.size() == QImage(str(source)).size()
    dialog.include_base.click()
    assert dialog.canvas.export_image(False).size() != expected.size()
    dialog.include_base.click()
    dialog.save_button.click()
    assert wait_for(qapp, lambda: dialog.stamp is not None)
    saved = QImage(str(dialog.stamp.path())).convertToFormat(expected.format())
    assert saved == expected
    assert source.read_bytes() == before and not c.elements
    dialog.deleteLater()


def test_import_signatures_from_panel_and_export(qapp, window, workspace, monkeypatch):
    from PySide6.QtCore import QTimer, Qt
    from stamper.services import signature_import as si
    from stamper.ui.signature_dialog import SignatureImportDialog

    c = window.controller
    c.add_paths(workspace["documents"][:1])
    assert wait_for(qapp, lambda: c.documents.usable_count == 1)
    monkeypatch.setattr(si, "local_sources", lambda **kwargs: [
        ("Foxit", workspace["marker"]), ("Adobe", workspace["documents"][1])])
    states = []

    def choose():
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, SignatureImportDialog):
            return
        if dialog._busy:
            QTimer.singleShot(20, choose)
            return
        states.append((dialog.list.count(), dialog.confirm.isEnabled(), len(c.library)))
        if dialog.list.count():
            dialog.list.item(0).setCheckState(Qt.CheckState.Checked)
            dialog.confirm.click()
        else:
            dialog.reject()

    QTimer.singleShot(20, choose)
    guard = QTimer(window)
    guard.setSingleShot(True)
    guard.timeout.connect(lambda: QApplication.activeModalWidget().reject()
                          if QApplication.activeModalWidget() else None)
    guard.start(8000)
    window.stamps_panel.import_button.click()
    guard.stop()
    assert states == [(3, False, 0)]
    assert len(c.library) == 1
    stamp = c.library.stamps[0]
    assert stamp.name == "Firma de Foxit" and stamp.exists()
    assert window.stamps_panel.selected_id() == stamp.id
    window.stamps_panel._on_item_activated(window.stamps_panel.list.item(0))
    assert c.selected.stamp_id == stamp.id
    c.set_output_folder(workspace["output"])
    assert c.start_batch()
    assert wait_for(qapp, lambda: not c.batch_running)
    assert len(list(workspace["output"].glob("*.pdf"))) == 1


def test_import_new_sheet_and_rescan(qapp, window, workspace, monkeypatch):
    import pymupdf
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QFileDialog
    from stamper.services import signature_import as si
    from stamper.ui.signature_dialog import SignatureImportDialog

    monkeypatch.setattr(si, "local_sources", lambda **kwargs: [])
    target = workspace["output"] / "Mi firma.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(target), "PDF"))
    c = window.controller
    dialog = SignatureImportDialog(c.library, c.pdf_pool, window)
    dialog.show()
    assert wait_for(qapp, lambda: not dialog._busy)
    assert not dialog.confirm.isEnabled()
    dialog.blank.click()
    assert wait_for(qapp, lambda: dialog.reread.isVisible())
    with pymupdf.open(target) as doc:
        doc[0].draw_line((30, 44), (200, 125), width=3)
        doc.saveIncr()
    original = target.read_bytes()
    dialog.blank.click()
    assert wait_for(qapp, lambda: not dialog._busy)
    assert target.read_bytes() == original
    dialog.reread.click()
    assert wait_for(qapp, lambda: dialog.list.count() == 1)
    assert not dialog.list.item(0).icon().isNull()
    dialog.list.item(0).setCheckState(Qt.CheckState.Checked)
    assert dialog.confirm.isEnabled()
    dialog.reject()
    assert not len(c.library)


def test_signature_search_can_be_cancelled(qapp, window, monkeypatch):
    from stamper.ui import signature_dialog
    from stamper.services.signature_import import SearchResult

    started = threading.Event()
    release = threading.Event()
    stopped = threading.Event()

    def slow(*args, cancelled, **kwargs):
        started.set()
        release.wait(5)
        if cancelled():
            stopped.set()
        return SearchResult()

    monkeypatch.setattr(signature_dialog, "search_signatures", slow)
    c = window.controller
    dialog = signature_dialog.SignatureImportDialog(c.library, c.pdf_pool, window)
    dialog.show()
    try:
        assert started.wait(1)
        assert dialog.cancel.isEnabled()
        dialog.reject()
        dialog.deleteLater()
    finally:
        release.set()
    assert wait_for(qapp, stopped.is_set)
    assert not len(c.library)


def test_signature_source_settings_survive_reopening(qapp, window, workspace, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from stamper.services.settings_store import SettingsStore, SignatureSources
    from stamper.ui.signature_dialog import SignatureImportDialog, SignatureSourcesDialog

    folder = workspace["output"]
    ink = make_marker(folder / "firma.png")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(folder))
    controller = window.controller
    settings = controller.settings
    dialog = SignatureSourcesDialog(settings, window)
    for check in dialog.checks.values():
        check.setChecked(False)
    dialog._choose()
    dialog._choose()
    assert dialog.folders.count() == 1
    dialog.save.click()
    assert SettingsStore().signature_sources == SignatureSources(frozenset(), (folder,))
    importer = SignatureImportDialog(controller.library, controller.pdf_pool, window,
                                     settings=SettingsStore())
    importer.show()
    assert wait_for(qapp, lambda: importer.list.count() == 1)
    assert importer.list.item(0).toolTip() == str(ink)
    assert not controller.library.stamps
    importer.reject()
    again = SignatureSourcesDialog(SettingsStore(), window)
    assert all(not check.isChecked() for check in again.checks.values())
    again.folders.setCurrentRow(0)
    again.remove.click()
    again.checks["Nitro"].setChecked(True)
    again.save.click()
    assert SettingsStore().signature_sources == SignatureSources(frozenset({"Nitro"}), ())
    assert ink.is_file()


def test_language_search_and_rtl_keep_canvas_coordinates(qapp, window):
    from PySide6.QtCore import QTimer, Qt
    from stamper.services.settings_store import SettingsStore
    from stamper.ui.language_dialog import LanguageDialog

    dialog = LanguageDialog("es", window)
    for query, code in (("ingles", "en"), ("de", "de"), ("Basque", "eu"),
                        ("chino tradicional", "zh-Hant"), ("فارسی", "fa"), ("zzzz", "")):
        dialog.search.setText(query)
        assert dialog.code == code
        assert dialog.apply.isEnabled() == bool(code)
    dialog.reject()

    def choose():
        picker = qapp.activeModalWidget()
        picker.search.setText("arabe")
        picker.apply.click()

    QTimer.singleShot(20, choose)
    window.language_combo.showPopup()
    try:
        assert SettingsStore().language == "ar"
        assert window.layoutDirection() == Qt.LayoutDirection.RightToLeft
        assert window.page_view.layoutDirection() == Qt.LayoutDirection.LeftToRight
    finally:
        window.language_combo.setCurrentIndex(window.language_combo.findData("es"))
    assert window.layoutDirection() == Qt.LayoutDirection.LeftToRight


def test_add_edit_and_page_navigation_keep_signatures_independent(qapp, window, workspace):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from stamper.ui.panels.elements_panel import PAGE_ROLE

    c = window.controller
    c.add_paths(workspace["documents"][:1])
    assert wait_for(qapp, lambda: c.documents.usable_count == 1)
    stamp = c.add_stamp_files([workspace["marker"]])[0]
    assert window.insert_panel.isVisible() and not window.editor_switch.isVisible()
    window.stamps_panel.select(stamp)
    window.stamps_panel.use_button.click()
    pump(qapp, 3)
    first = c.selected
    assert first.pages.scope is PageScope.FIRST
    assert window.editor_switch.edit.isChecked()
    assert window.inspector_panel.quick.isVisible()
    assert not window.insert_panel.isVisible() and not window.stamps_panel.isVisible()

    panel = window.pages_panel
    window.next_page_button.click()
    assert c.page_index == 1 and panel.move_button.isVisible()
    assert not window.inspector_panel.quick.isVisible()
    before = first.to_dict()
    window._nudge(4, 5)
    window._delete_selected_element()
    assert c.selected.to_dict() == before
    panel.view_button.click()
    assert c.page_index == 0 and not panel.move_button.isVisible()
    window.next_page_button.click()
    rows = window.elements_panel.list
    QTest.mouseClick(rows.viewport(), Qt.MouseButton.LeftButton,
                     pos=rows.visualItemRect(rows.item(0)).center())
    assert c.page_index == 0

    window.next_page_button.click()
    window.editor_switch.add.click()
    assert c.selected is None and window.stamps_panel.isVisible()
    window.stamps_panel.use_button.click()
    assert len(c.elements) == 2 and c.element(first.id).to_dict() == before
    assert c.selected.pages == PageSelection(PageScope.SPECIFIC, 2)
    assert rows.item(0).data(PAGE_ROLE) == "Página 2"
    assert rows.item(1).data(PAGE_ROLE) == "Página 1"
    assert not panel._policy_holder.isVisible()
    window.prev_page_button.click()
    panel.move_button.click()
    assert c.page_index == 0 and c.selected.pages.scope is PageScope.FIRST
    c.undo_stack.undo()
    assert c.selected.pages.page_number == 2 and c.page_index == 1
    window.editor_switch.add.click()
    window.insert_panel.text.click()
    assert c.selected.pages.page_number == 2 and c.page_index == 1
    assert window.inspector_panel._text_edit.textCursor().hasSelection()
    window.inspector_panel.insert_variable.menu().actions()[-1].trigger()
    assert c.selected.text == "{page}"
    assert window.elements_panel.list.count() == 3


def test_page_rule_and_short_document_controls_follow_the_batch(qapp, window, workspace):
    c = window.controller
    one_page = make_pdf(workspace["sources"] / "solo.pdf", pages=1)
    c.add_paths([one_page])
    assert wait_for(qapp, lambda: c.documents.usable_count == 1)
    c.add_text_element()
    panel = window.pages_panel
    assert not panel.isVisible() and not window.placement_mode_button.isVisible()
    c.add_paths(workspace["documents"][:1])
    assert wait_for(qapp, lambda: c.documents.usable_count == 2)
    assert panel.isVisible() and window.placement_mode_button.isVisible()
    window.documents_panel.select_row(1)
    panel._scope._group.button(1).click()
    assert c.page_index == 1
    panel._scope._group.button(2).click()
    assert c.page_index == 1 and panel._number.isVisible()
    assert panel._number.value() == 2 and panel._policy_holder.isVisible()
    assert not panel._hint.isVisible()
    window.documents_panel.select_row(0)
    assert panel._hint.isVisible() and panel.move_button.isVisible()
    assert not panel.view_button.isVisible()
    panel._policy.setCurrentIndex(1)
    assert not panel.move_button.isVisible() and window.inspector_panel.quick.isVisible()
    c.documents.remove_rows([0])
    assert c.documents.shortest_page_count() == 2
    assert not panel._policy_holder.isVisible()


def test_editor_uses_current_document_values_and_undo_separates_gestures(qapp, window, workspace):
    c = window.controller
    c.add_paths(workspace["documents"][:2])
    assert wait_for(qapp, lambda: c.documents.usable_count == 2)
    window.documents_panel.select_row(0)
    c.add_image_element(workspace["marker"])
    c.set_placement_mode(BatchPlacementMode.PER_DOCUMENT)
    panel = window.pages_panel
    inspector = window.inspector_panel
    old_width = inspector.quick.value.text()
    panel._scope._group.button(1).click()
    inspector.quick.page.points[Anchor.TOP_LEFT].click()
    aligned = c.selected.placement.to_dict()
    inspector.quick.larger.click()
    assert inspector.quick.value.text() != old_width
    c.undo_stack.undo()
    assert c.selected.placement.to_dict() == aligned
    c.undo_stack.redo()
    new_width = inspector.quick.value.text()
    window.documents_panel.select_row(1)
    assert panel.current_selection().scope is PageScope.FIRST
    panel.view_button.click()
    assert inspector.quick.value.text() == old_width
    window.documents_panel.select_row(0)
    assert panel.current_selection().scope is PageScope.LAST
    panel.view_button.click()
    assert c.page_index == 1 and inspector.quick.value.text() == new_width
    inspector._geometry_card.set_collapsed(False)
    before = PlacementEngine.resolve(c.selected.placement, c.page_geometry())
    inspector._anchor.setCurrentIndex(inspector._anchor.findData(Anchor.BOTTOM_RIGHT.value))
    inspector._anchor.activated.emit(inspector._anchor.currentIndex())
    after = PlacementEngine.resolve(c.selected.placement, c.page_geometry())
    assert before.rounded(3) == after.rounded(3)
    assert c.selected.placement.anchor == Anchor.BOTTOM_RIGHT


def test_item_checkbox_changes_inclusion_and_can_restore_it(qapp, window, workspace):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    c = window.controller
    c.add_image_element(workspace["marker"])
    pump(qapp, 3)
    rows = window.elements_panel.list
    for active in (False, True):
        pos = QPoint(16, rows.visualItemRect(rows.item(0)).center().y())
        QTest.mouseClick(rows.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        pump(qapp, 3)
        assert c.selected.enabled is active
        assert window.inspector_panel.quick.isVisible() is active
        assert bool(c.active_elements) is active


def test_ink_dialog_switches_tools_and_keeps_custom_colour(qapp, window, workspace, monkeypatch):
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QColorDialog
    from stamper.ui.ink_dialog import InkDialog

    c = window.controller
    editor = InkDialog(c.library, c.pdf_pool, window, document=workspace["documents"][0])
    editor.show()
    pump(qapp, rounds=2)
    editor.ball.click()
    editor.eraser.click()
    monkeypatch.setattr(QColorDialog, "getColor", lambda *_: QColor())
    editor.custom.click()
    assert editor.eraser.isChecked() and editor.colours.checkedId() == 1
    monkeypatch.setattr(QColorDialog, "getColor", lambda *_: QColor("#9f174a"))
    editor.custom.click()
    assert editor.ball.isChecked() and editor.custom.isChecked()
    _write_signature(editor.canvas)
    result = editor.canvas.export_image(False)
    assert f"{result.width()} × {result.height()} px" in editor.notice.text()
    assert editor.save_button.isEnabled()
    editor.guides.button(2).click()
    assert result == editor.canvas.export_image(False)
    editor.clear.click()
    assert not editor.save_button.isEnabled()
    editor.document_button.click()
    assert wait_for(qapp, lambda: editor._source is not None)
    assert all(not button.isVisible() for button in editor.guides.buttons())
    editor.crop_button.click()
    assert editor.canvas.crop_mode
    editor.eraser.click()
    assert not editor.canvas.crop_mode and editor.eraser.isChecked()
    editor.blank_button.click()
    assert editor.ball.isChecked() and not editor.include_base.isChecked()
    editor.reject()
    editor.deleteLater()


def test_mobile_signature_favorite_and_editable_copy(qapp, window, workspace, monkeypatch):
    from PySide6.QtGui import QColor
    from stamper.services.mobile_ink import Drawing
    from stamper.ui import mobile_dialog
    from stamper.ui.ink_dialog import InkDialog

    c = window.controller
    monkeypatch.setattr(mobile_dialog, "network_options", lambda: [("Test", "127.0.0.1")])
    editor = InkDialog(c.library, c.pdf_pool, window, settings=c.settings)
    editor.show()
    editor._apply_style(False, QColor("#932721"), 5.2)
    editor.favorites.star.click()
    pump(qapp, rounds=2)
    received = Drawing([[(.1, .9), (.44, .1), (.77, .35)], [(.15, .95), (.78, .88)]], 2.1)

    def simulate_phone(dialog):
        dialog.show()
        qapp.processEvents()
        assert dialog._session.active and not dialog.code.pixmap().isNull()
        first = dialog._session
        page = first.assets[first.path][0]
        assert b'data-colour="#932721" data-width="5.2" data-fountain="0"' in page
        dialog.refresh.click()
        assert not first.active and dialog._session.url != first.url
        assert dialog._session.accept(received)
        dialog._poll()
        assert not dialog.isVisible() and dialog._session is None
        return dialog.result()

    monkeypatch.setattr(mobile_dialog.MobileDialog, "exec", simulate_phone)
    editor._sign_from_mobile()
    assert editor.canvas.has_ink and editor.save_button.isEnabled()
    editor.undo.click()
    assert not editor.canvas.has_ink
    editor.redo.click()
    assert editor.canvas.has_ink
    editor.name.setText("Móvil")
    editor.save_button.click()
    assert wait_for(qapp, lambda: editor.stamp is not None)
    original = editor.stamp
    ink = c.library.load_ink(original.id)
    assert original.editable and ink
    copy = InkDialog(c.library, c.pdf_pool, window, settings=c.settings)
    assert copy.favorites.star.isChecked() and copy.custom.isChecked()
    assert copy.ball.isChecked() and copy.width_slider.value() == 52
    assert copy.restore_stamp(original)
    copy.show()
    assert not copy.canvas.modified and not copy.place_after.isChecked()
    assert copy.canvas.last_pen == (QColor("#932721"), 5.2, False)
    assert copy.canvas.add_normalized_strokes([[(0, 0), (1, 0)]], 1)
    copy.save_button.click()
    assert wait_for(qapp, lambda: copy.stamp is not None)
    assert copy.stamp.id != original.id and copy.stamp.editable
    assert c.library.load_ink(copy.stamp.id) != ink
    assert c.library.load_ink(original.id) == ink


def test_mobile_no_network_shows_retry_without_starting_listener(qapp, window, monkeypatch):
    from stamper.ui import mobile_dialog
    monkeypatch.setattr(mobile_dialog, "network_options", lambda: [])
    dialog = mobile_dialog.MobileDialog(window)
    dialog.show()
    qapp.processEvents()
    assert dialog._session is None and not dialog._timer.isActive()
    assert dialog.code.text() and dialog.refresh.isEnabled()
    dialog.reject()
