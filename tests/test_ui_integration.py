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
    # Ningún test de interfaz debe consultar el Llavero real ni hacer red.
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


def test_close_warning_offers_save_discard_and_cancel(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    window.controller.add_text_element()
    seen = {}

    def choose_cancel(dialog):
        seen["save"] = dialog.button(
            QMessageBox.StandardButton.Save).text()
        seen["discard"] = dialog.button(
            QMessageBox.StandardButton.Discard).text()
        seen["cancel"] = dialog.button(
            QMessageBox.StandardButton.Cancel).text()
        return int(QMessageBox.StandardButton.Cancel)

    monkeypatch.setattr(QMessageBox, "exec", choose_cancel)

    assert not window._confirm_close_with_unsaved_changes()
    assert seen == {"save": "Guardar", "discard": "Descartar",
                    "cancel": "Cancelar"}


def test_save_from_close_warning_creates_a_template(window, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    window.controller.add_text_element()
    monkeypatch.setattr(
        QMessageBox, "exec",
        lambda _dialog: int(QMessageBox.StandardButton.Save))
    monkeypatch.setattr(
        QInputDialog, "getText",
        lambda *_args, **_kwargs: ("Trabajo pendiente", True))

    assert window._confirm_close_with_unsaved_changes()
    assert window.controller.templates.exists("Trabajo pendiente")
    assert not window.controller.has_unsaved_changes


def test_save_from_close_warning_updates_the_active_template(window, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    element = window.controller.add_text_element()
    assert window.controller.save_template("Plantilla activa")
    window.controller.update_text(element.id, "Texto modificado")
    monkeypatch.setattr(
        QMessageBox, "exec",
        lambda _dialog: int(QMessageBox.StandardButton.Save))
    monkeypatch.setattr(
        QInputDialog, "getText",
        lambda *_args, **_kwargs: pytest.fail(
            "Una plantilla activa no debe volver a pedir el nombre"))

    assert window._confirm_close_with_unsaved_changes()
    stored = window.controller.templates.get("Plantilla activa")
    assert stored.elements[0].text == "Texto modificado"
    assert not window.controller.has_unsaved_changes


def test_discard_from_close_warning_allows_closing(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    window.controller.add_text_element()
    monkeypatch.setattr(
        QMessageBox, "exec",
        lambda _dialog: int(QMessageBox.StandardButton.Discard))

    assert window._confirm_close_with_unsaved_changes()
    assert window.controller.has_unsaved_changes


def test_cancel_unsaved_warning_rejects_the_close_event(window, monkeypatch):
    from PySide6.QtGui import QCloseEvent

    window.controller.add_text_element()
    monkeypatch.setattr(
        window, "_confirm_close_with_unsaved_changes", lambda: False)
    event = QCloseEvent()

    window.closeEvent(event)

    assert not event.isAccepted()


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
    assert window.elements_panel.title_label.text() == "CAPAS DEL DOCUMENTO"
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
    from types import SimpleNamespace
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

    dialog = SettingsDialog(c.settings, c.log, window,
                            credentials=SimpleNamespace(available=False))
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
