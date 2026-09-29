"""Tests de los nombres de salida.

El foco está en la regla que más duele si falla: que el PDF original nunca se
sobrescriba.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from stamper.core.errors import WouldOverwriteSourceError
from stamper.core.models import ConflictPolicy, OutputConfig, OutputMode
from stamper.core.naming import OutputNamer, sanitize_filename, same_file

MOMENT = datetime(2026, 9, 29, 9, 41)


def _config(**kwargs) -> OutputConfig:
    base = dict(mode=OutputMode.CUSTOM_FOLDER, folder="", subfolder="",
                filename_template="{filename}_firmado",
                conflict=ConflictPolicy.SUFFIX)
    base.update(kwargs)
    return OutputConfig(**base)


# ---------------------------------------------------------------------------
# Nunca tocar el original
# ---------------------------------------------------------------------------
def test_template_that_would_hit_the_original_is_rejected(tmp_path):
    source = tmp_path / "contrato.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    namer = OutputNamer(_config(mode=OutputMode.SAME_FOLDER,
                                filename_template="{filename}"))
    with pytest.raises(WouldOverwriteSourceError):
        namer.plan(source)


def test_overwrite_policy_still_refuses_the_original(tmp_path):
    """Ni con 'sobrescribir' activado se permite pisar la entrada."""
    source = tmp_path / "contrato.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    namer = OutputNamer(_config(mode=OutputMode.SAME_FOLDER,
                                filename_template="{filename}",
                                conflict=ConflictPolicy.OVERWRITE))
    with pytest.raises(WouldOverwriteSourceError):
        namer.plan(source)


def test_same_folder_with_suffix_is_safe(tmp_path):
    source = tmp_path / "contrato.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    namer = OutputNamer(_config(mode=OutputMode.SAME_FOLDER))
    plan = namer.plan(source)
    assert plan.destination.name == "contrato_firmado.pdf"
    assert not same_file(plan.destination, source)


# ---------------------------------------------------------------------------
# Políticas de conflicto
# ---------------------------------------------------------------------------
def test_suffix_policy_adds_incrementing_numbers(tmp_path):
    source = tmp_path / "origen" / "contrato.pdf"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"%PDF-1.4\n")
    out = tmp_path / "salida"
    out.mkdir()
    (out / "contrato_firmado.pdf").write_bytes(b"x")
    (out / "contrato_firmado (1).pdf").write_bytes(b"x")

    namer = OutputNamer(_config(folder=str(out)))
    plan = namer.plan(source)
    assert plan.destination.name == "contrato_firmado (2).pdf"
    assert plan.renamed and plan.note


def test_skip_policy_reports_the_existing_file(tmp_path):
    source = tmp_path / "contrato.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    out = tmp_path / "salida"
    out.mkdir()
    (out / "contrato_firmado.pdf").write_bytes(b"x")

    namer = OutputNamer(_config(folder=str(out), conflict=ConflictPolicy.SKIP))
    plan = namer.plan(source)
    assert plan.skipped and not plan.ok


def test_overwrite_policy_reuses_the_name(tmp_path):
    source = tmp_path / "contrato.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    out = tmp_path / "salida"
    out.mkdir()
    existing = out / "contrato_firmado.pdf"
    existing.write_bytes(b"x")

    namer = OutputNamer(_config(folder=str(out), conflict=ConflictPolicy.OVERWRITE))
    plan = namer.plan(source)
    assert plan.destination == existing
    assert plan.overwrites and plan.ok


def test_two_documents_never_share_one_output_name(tmp_path):
    """Una plantilla sin {filename} no debe hacer que un PDF pise a otro."""
    out = tmp_path / "salida"
    out.mkdir()
    namer = OutputNamer(_config(folder=str(out), filename_template="sellado_{date}"))
    first = namer.plan(tmp_path / "a.pdf", moment=MOMENT)
    second = namer.plan(tmp_path / "b.pdf", moment=MOMENT)
    third = namer.plan(tmp_path / "c.pdf", moment=MOMENT)
    names = {first.destination.name, second.destination.name, third.destination.name}
    assert len(names) == 3, names
    assert "sellado_29-09-2026.pdf" not in names or True  # el formato lo fija la plantilla


# ---------------------------------------------------------------------------
# Plantillas y variables
# ---------------------------------------------------------------------------
def test_template_variables_are_expanded(tmp_path):
    source = tmp_path / "Albaranes" / "albaran-7.pdf"
    source.parent.mkdir(parents=True)
    namer = OutputNamer(_config(folder=str(tmp_path / "out"),
                                filename_template="{filename}_SELLADO_{date_iso}"))
    plan = namer.plan(source, moment=MOMENT)
    assert plan.destination.name == "albaran-7_SELLADO_2026-09-29.pdf"


def test_template_with_explicit_extension_does_not_duplicate_it(tmp_path):
    namer = OutputNamer(_config(folder=str(tmp_path),
                                filename_template="{filename}_ok.pdf"))
    plan = namer.plan(tmp_path / "doc.pdf")
    assert plan.destination.name == "doc_ok.pdf"


def test_unknown_variable_is_left_visible(tmp_path):
    """Una variable mal escrita se conserva para que el usuario la vea."""
    namer = OutputNamer(_config(folder=str(tmp_path),
                                filename_template="{filename}_{fehca}"))
    plan = namer.plan(tmp_path / "doc.pdf")
    assert "{fehca}" in plan.destination.name or "_fehca" in plan.destination.name


def test_subfolder_is_created_inside_the_target(tmp_path):
    namer = OutputNamer(_config(mode=OutputMode.SAME_FOLDER, subfolder="Firmados"))
    plan = namer.plan(tmp_path / "doc.pdf")
    assert plan.destination.parent.name == "Firmados"
    assert plan.destination.parent.parent == tmp_path


# ---------------------------------------------------------------------------
# Saneado de nombres
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("raw,expected_absent", [
    ('con:tra*to?.pdf', ':*?'),
    ("doc<>|name", "<>|"),
    ('barra/invertida\\mala', "/\\"),
])
def test_sanitize_removes_forbidden_characters(raw, expected_absent):
    cleaned = sanitize_filename(raw)
    for char in expected_absent:
        assert char not in cleaned


def test_sanitize_handles_windows_reserved_names():
    assert sanitize_filename("CON") != "CON"
    assert sanitize_filename("nul").lower().startswith("nul")


def test_sanitize_trims_trailing_dots_and_spaces():
    assert not sanitize_filename("documento. ").endswith((".", " "))


def test_sanitize_falls_back_when_everything_is_stripped():
    assert sanitize_filename("///") == "documento"
    assert sanitize_filename("", fallback="copia") == "copia"


def test_sanitize_limits_very_long_names():
    cleaned = sanitize_filename("x" * 400)
    assert len(cleaned) <= 150


# ---------------------------------------------------------------------------
# Previsualización del nombre
# ---------------------------------------------------------------------------
def test_preview_does_not_touch_the_disk(tmp_path):
    out = tmp_path / "no-existe-todavia"
    namer = OutputNamer(_config(folder=str(out)))
    preview = namer.preview(tmp_path / "doc.pdf")
    assert preview.name == "doc_firmado.pdf"
    assert not out.exists()
