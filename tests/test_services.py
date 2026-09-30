"""Tests de los servicios: ajustes, biblioteca de sellos, plantillas, historial y log.

Todos redirigen la carpeta de datos a un directorio temporal mediante la
variable de entorno ``FIRMA_MASIVA_HOME``, así que no tocan la configuración
real de quien ejecuta los tests.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image

from stamper.core.batch import BatchReport, ItemResult, ItemStatus
from stamper.core.errors import ImageLoadError
from stamper.core.models import (Anchor, ConflictPolicy, ImageElement, OutputConfig,
                                 OutputMode, Placement, PositionMode, Template,
                                 TextElement)
from stamper.core.pages import MissingPagePolicy, PageScope, PageSelection
from stamper.core.units import Unit, mm_to_pt
from stamper.services import paths as app_paths
from stamper.services.history import BatchHistory, BatchHistoryEntry
from stamper.services.jsonstore import read_json, write_json
from stamper.services.log import ActivityLog
from stamper.services.settings_store import SettingsStore, Theme
from stamper.services.stamp_library import StampLibrary
from stamper.services.template_manager import TemplateManager, slugify


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    """Redirige toda la configuración a una carpeta temporal."""
    monkeypatch.setenv(app_paths.ENV_OVERRIDE, str(tmp_path / "datos-app"))
    app_paths.reset_cache()
    yield tmp_path
    app_paths.reset_cache()


@pytest.fixture
def signature(tmp_path) -> Path:
    path = tmp_path / "firma.png"
    Image.new("RGBA", (400, 160), (10, 20, 120, 255)).save(path)
    return path


# ---------------------------------------------------------------------------
# Almacen JSON
# ---------------------------------------------------------------------------
def test_json_write_is_atomic_and_readable(tmp_path):
    target = tmp_path / "sub" / "datos.json"
    assert write_json(target, {"a": 1, "texto": "acentos: cañón"})
    assert read_json(target)["texto"] == "acentos: cañón"
    # No se dejan temporales por el camino.
    assert not list(target.parent.glob("*.tmp*"))


def test_corrupt_json_is_set_aside_instead_of_crashing(tmp_path):
    target = tmp_path / "datos.json"
    target.write_text("{esto no es json", encoding="utf-8")
    assert read_json(target, default={"ok": True}) == {"ok": True}
    assert (tmp_path / "datos.json.corrupto").exists()


def test_missing_json_returns_the_default(tmp_path):
    assert read_json(tmp_path / "nada.json", default=[]) == []


# ---------------------------------------------------------------------------
# Ajustes
# ---------------------------------------------------------------------------
def test_settings_persist_between_instances(home):
    first = SettingsStore()
    first.theme = Theme.DARK
    first.unit = Unit.CM
    first.include_subfolders = False
    first.max_stamp_dpi = 900.0
    first.auto_updates = False
    output = first.output
    output.filename_template = "{filename}_SELLADO"
    output.conflict = ConflictPolicy.SKIP
    first.output = output

    second = SettingsStore()
    assert second.theme == Theme.DARK
    assert second.unit is Unit.CM
    assert second.include_subfolders is False
    assert second.max_stamp_dpi == 900.0
    assert second.auto_updates is False
    assert second.output.filename_template == "{filename}_SELLADO"
    assert second.output.conflict is ConflictPolicy.SKIP


def test_settings_are_stored_in_the_system_folder(home):
    store = SettingsStore()
    store.theme = Theme.LIGHT
    assert store.path.exists()
    assert store.path.parent == app_paths.config_dir()
    payload = json.loads(store.path.read_text(encoding="utf-8"))
    assert payload["theme"] == Theme.LIGHT


def test_unknown_settings_keys_are_ignored(home):
    store = SettingsStore()
    store.save()                      # crea la carpeta de configuración
    store.path.write_text(json.dumps({"theme": "dark", "invento": 42}),
                          encoding="utf-8")
    store.reload()
    assert store.theme == Theme.DARK
    assert "invento" not in store.data


def test_invalid_values_fall_back_to_defaults(home):
    store = SettingsStore()
    store.set("theme", "fucsia")
    store.set("unit", "leguas")
    assert store.theme == Theme.SYSTEM
    assert store.unit is Unit.MM


def test_remembered_folder_is_forgotten_if_it_disappears(home, tmp_path):
    store = SettingsStore()
    folder = tmp_path / "carpeta"
    folder.mkdir()
    store.remember_folder("last_pdf_folder", folder)
    assert store.folder("last_pdf_folder") == str(folder)
    folder.rmdir()
    assert store.folder("last_pdf_folder") == ""


def test_remember_folder_accepts_a_file_path(home, tmp_path):
    store = SettingsStore()
    document = tmp_path / "x.pdf"
    document.write_bytes(b"%PDF")
    store.remember_folder("last_pdf_folder", document)
    assert store.folder("last_pdf_folder") == str(tmp_path)


def test_reset_restores_defaults(home):
    store = SettingsStore()
    store.theme = Theme.DARK
    store.reset()
    assert store.theme == Theme.SYSTEM


# ---------------------------------------------------------------------------
# Biblioteca de sellos
# ---------------------------------------------------------------------------
def test_stamp_is_copied_into_the_library(home, signature):
    library = StampLibrary()
    stamp = library.add_file(signature, name="Firma Roberto")
    assert stamp.name == "Firma Roberto"
    assert stamp.original_name == "firma.png"
    assert stamp.exists()
    assert (stamp.pixel_width, stamp.pixel_height) == (400, 160)
    assert stamp.aspect == pytest.approx(2.5)

    # Sigue funcionando aunque desaparezca el archivo original.
    signature.unlink()
    assert StampLibrary().get(stamp.id).exists()


def test_the_same_image_is_not_duplicated_on_disk(home, signature):
    library = StampLibrary()
    first = library.add_file(signature)
    second = library.add_file(signature)
    assert second.id == first.id
    assert len(list(library.folder.glob("*.png"))) == 1


def test_stamp_names_never_collide(home, signature):
    library = StampLibrary()
    library.add_file(signature, name="Firma")
    duplicate = library.duplicate(library.stamps[0].id)
    assert duplicate.name != "Firma"
    library.rename(duplicate.id, "Firma")
    assert library.get(duplicate.id).name != "Firma"


def test_stamp_crud(home, signature):
    library = StampLibrary()
    stamp = library.add_file(signature, name="Sello empresa")
    assert len(library) == 1

    library.rename(stamp.id, "Sello SEMSA")
    assert StampLibrary().get(stamp.id).name == "Sello SEMSA"

    copy = library.duplicate(stamp.id)
    assert len(StampLibrary()) == 2

    library.remove(copy.id)
    assert len(StampLibrary()) == 1
    # Al quedar otro sello con el mismo archivo, el archivo no se borra.
    assert StampLibrary().get(stamp.id).exists()

    library.remove(stamp.id)
    assert len(StampLibrary()) == 0


def test_stamp_remembers_how_it_was_used(home, signature):
    library = StampLibrary()
    stamp = library.add_file(signature)
    placement = Placement(position_mode=PositionMode.ANCHOR,
                          anchor=Anchor.BOTTOM_LEFT,
                          margin_x=mm_to_pt(12.0), margin_y=mm_to_pt(8.0),
                          width=mm_to_pt(38.0), opacity=0.7)
    library.remember_use(stamp.id, placement, width_pt=mm_to_pt(38.0),
                         opacity=0.7)

    reloaded = StampLibrary().get(stamp.id)
    remembered = reloaded.placement()
    assert remembered is not None
    assert remembered.anchor is Anchor.BOTTOM_LEFT
    assert remembered.margin_x == pytest.approx(mm_to_pt(12.0), abs=1e-3)
    assert reloaded.opacity == pytest.approx(0.7)
    assert reloaded.used_at


def test_stamp_from_clipboard_bytes(home):
    import io
    library = StampLibrary()
    buffer = io.BytesIO()
    Image.new("RGBA", (120, 60), (200, 10, 10, 255)).save(buffer, "PNG")
    stamp = library.add_bytes(buffer.getvalue(), name="Pegado")
    assert stamp.exists()
    assert stamp.original_name == "Pegado.png"
    assert not list(library.folder.glob(".pegado-*"))


def test_unsupported_file_is_rejected_with_a_clear_message(home, tmp_path):
    library = StampLibrary()
    document = tmp_path / "notas.txt"
    document.write_text("hola", encoding="utf-8")
    with pytest.raises(ImageLoadError) as info:
        library.add_file(document)
    assert "admitido" in str(info.value)


def test_entries_whose_file_vanished_are_dropped(home, signature):
    library = StampLibrary()
    stamp = library.add_file(signature)
    stamp.path().unlink()
    assert len(StampLibrary()) == 0


def test_most_recent_stamp_is_the_last_used(home, signature, tmp_path):
    other = tmp_path / "otra.png"
    Image.new("RGBA", (100, 100), (0, 200, 0, 255)).save(other)
    library = StampLibrary()
    first = library.add_file(signature, name="A")
    second = library.add_file(other, name="B")
    library.remember_use(second.id)
    assert library.most_recent().id == second.id


# ---------------------------------------------------------------------------
# Plantillas
# ---------------------------------------------------------------------------
def _template() -> Template:
    return Template(
        name="Albaranes",
        elements=[
            ImageElement(name="Firma", image_path="C:/x/firma.png",
                         stamp_id="abc123",
                         placement=Placement(position_mode=PositionMode.ANCHOR,
                                             anchor=Anchor.BOTTOM_RIGHT,
                                             margin_x=mm_to_pt(18.0),
                                             margin_y=mm_to_pt(14.0),
                                             rotation=8.0, opacity=0.85),
                         pages=PageSelection(PageScope.LAST, "1")),
            TextElement(name="Fecha", text="Firmado el {date}", font_size=10.5,
                        bold=True, color=(0.1, 0.1, 0.5)),
        ],
        output=OutputConfig(mode=OutputMode.CUSTOM_FOLDER, folder="C:/salida",
                            filename_template="{filename}_SELLADO",
                            conflict=ConflictPolicy.SKIP),
        missing_page_policy=MissingPagePolicy.USE_LAST_PAGE,
    )


def test_template_round_trip_keeps_everything(home):
    manager = TemplateManager()
    manager.save(_template())

    loaded = manager.get("Albaranes")
    assert loaded is not None
    assert len(loaded.elements) == 2

    image, text = loaded.elements
    assert image.placement.anchor is Anchor.BOTTOM_RIGHT
    assert image.placement.margin_x == pytest.approx(mm_to_pt(18.0))
    assert image.placement.rotation == pytest.approx(8.0)
    assert image.placement.opacity == pytest.approx(0.85)
    assert image.pages.scope is PageScope.LAST
    assert image.stamp_id == "abc123"

    assert text.text == "Firmado el {date}"
    assert text.font_size == pytest.approx(10.5)
    assert text.bold is True
    assert text.color == pytest.approx((0.1, 0.1, 0.5))

    assert loaded.output.filename_template == "{filename}_SELLADO"
    assert loaded.output.conflict is ConflictPolicy.SKIP
    assert loaded.missing_page_policy is MissingPagePolicy.USE_LAST_PAGE


def test_template_names_with_accents_produce_stable_filenames(home):
    manager = TemplateManager()
    entry = manager.save(Template(name="Documentación SEMSA",
                                  elements=[TextElement()]))
    assert entry is not None
    assert entry.path.name == "documentacion-semsa.json"
    assert manager.get("Documentación SEMSA") is not None
    assert slugify("Facturación 2026") == "facturacion-2026"


def test_template_crud(home):
    manager = TemplateManager()
    manager.save(_template())
    assert manager.names() == ["Albaranes"]

    copy = manager.duplicate("Albaranes")
    assert copy.name == "Albaranes copia"
    assert len(manager.names()) == 2

    renamed = manager.rename("Albaranes copia", "Facturas")
    assert renamed.name == "Facturas"
    assert "Albaranes copia" not in manager.names()

    assert manager.delete("Facturas")
    assert manager.names() == ["Albaranes"]


def test_template_export_and_import(home, tmp_path):
    manager = TemplateManager()
    manager.save(_template())
    exported = tmp_path / "albaranes.json"
    assert manager.export("Albaranes", exported)

    imported = manager.import_file(exported)
    assert imported is not None
    # Se renombra para no pisar la que ya existe.
    assert imported.name != "Albaranes"
    assert len(manager.names()) == 2


def test_importing_rubbish_returns_none(home, tmp_path):
    manager = TemplateManager()
    bad = tmp_path / "bad.json"
    bad.write_text("[]", encoding="utf-8")
    assert manager.import_file(bad) is None


def test_corrupt_template_file_does_not_hide_the_others(home):
    manager = TemplateManager()
    manager.save(_template())
    app_paths.ensure(manager.folder)
    (manager.folder / "roto.json").write_text("{sin cerrar", encoding="utf-8")
    assert manager.names() == ["Albaranes"]


def test_relink_images_reports_what_is_missing(home):
    manager = TemplateManager()
    template = _template()
    problems = manager.relink_images(template, lambda stamp_id, path: None)
    assert problems == ["Firma"]

    resolved = manager.relink_images(template,
                                     lambda stamp_id, path: Path("D:/nueva.png"))
    assert resolved == []
    assert template.elements[0].image_path == str(Path("D:/nueva.png"))


# ---------------------------------------------------------------------------
# Historial
# ---------------------------------------------------------------------------
def test_history_records_only_process_information(home):
    history = BatchHistory()
    report = BatchReport(
        results=[ItemResult(Path("a.pdf"), ItemStatus.DONE, Path("a_firmado.pdf")),
                 ItemResult(Path("b.pdf"), ItemStatus.ERROR, None, "roto")],
        started_at=datetime(2026, 9, 29, 9, 0),
        finished_at=datetime(2026, 9, 29, 9, 2),
        output_folders=[Path("C:/salida")])
    entry = history.record(report, template="Albaranes")

    assert entry.total == 2 and entry.succeeded == 1 and entry.failed == 1
    assert entry.template == "Albaranes"
    assert "Albaranes" in entry.describe()
    assert "1 completados" in entry.describe()

    # Se persiste y no guarda ninguna ruta de documento individual.
    payload = json.loads(history.path.read_text(encoding="utf-8"))
    blob = json.dumps(payload)
    assert "a.pdf" not in blob and "b.pdf" not in blob
    assert BatchHistory().entries[0].total == 2


def test_history_is_capped(home):
    history = BatchHistory()
    for number in range(60):
        history.add(BatchHistoryEntry(
            timestamp=f"2026-09-{(number % 28) + 1:02d}T09:00:00",
            total=1, succeeded=1, failed=0, skipped=0))
    assert len(BatchHistory().entries) <= 40


def test_history_can_be_cleared(home):
    history = BatchHistory()
    history.add(BatchHistoryEntry(timestamp="2026-09-29T09:00:00", total=1,
                                  succeeded=1, failed=0, skipped=0))
    history.clear()
    assert BatchHistory().entries == []


# ---------------------------------------------------------------------------
# Registro
# ---------------------------------------------------------------------------
def test_log_records_one_line_per_document(home):
    log = ActivityLog()
    log.batch_started(2, template="Albaranes", destination="C:/salida")
    log.item(ItemResult(Path("contrato001.pdf"), ItemStatus.DONE,
                        Path("contrato001_firmado.pdf"), pages_stamped=(1,)))
    log.item(ItemResult(Path("contrato002.pdf"), ItemStatus.ERROR, None,
                        "El PDF está protegido con contraseña."))
    contents = log.read()

    assert "Inicio de lote: 2 documentos" in contents
    assert "OK" in contents and "contrato001_firmado.pdf" in contents
    assert "ERROR" in contents and "contraseña" in contents
    assert "pag. 1" in contents


def test_log_records_warnings(home):
    log = ActivityLog()
    log.item(ItemResult(Path("x.pdf"), ItemStatus.DONE, Path("x_firmado.pdf"),
                        warnings=["Solo tiene 2 páginas"]))
    assert "AVISO" in log.read()
    assert "Solo tiene 2 páginas" in log.read()


def test_log_can_be_exported_and_cleared(home, tmp_path):
    log = ActivityLog()
    log.info("una línea")
    target = tmp_path / "registro.txt"
    assert log.export(target)
    assert "una línea" in target.read_text(encoding="utf-8")

    assert log.clear()
    assert "Todavía no hay nada registrado" in log.read()


def test_log_survives_an_unwritable_location(tmp_path, monkeypatch):
    """Si no se puede escribir el registro, la aplicación sigue funcionando."""
    log = ActivityLog(tmp_path / "carpeta-inexistente" / "sub" / "log.txt")

    def explode(*args, **kwargs):
        raise OSError("sin permisos")

    monkeypatch.setattr(Path, "mkdir", explode)
    log.info("esto no se puede escribir")      # no debe lanzar
    assert log.read()


def test_empty_log_reads_as_a_friendly_message(home):
    assert "Todavía no hay nada" in ActivityLog().read()


# ---------------------------------------------------------------------------
# Rutas del sistema
# ---------------------------------------------------------------------------
def test_paths_respect_the_environment_override(home):
    base = Path(str(home / "datos-app"))
    assert app_paths.config_dir() == base
    assert app_paths.stamps_dir().is_relative_to(base)
    assert app_paths.templates_dir().is_relative_to(base)
    assert app_paths.log_dir().is_relative_to(base)


def test_ensure_creates_the_folder(home):
    target = app_paths.templates_dir()
    assert app_paths.ensure(target).is_dir()


def test_describe_locations_lists_every_folder(home):
    described = app_paths.describe_locations()
    assert set(described) == {"Configuración", "Sellos", "Plantillas",
                              "Registro", "Cache"}
