"""Tests del procesamiento masivo.

Lo que se comprueba aquí es la promesa de robustez: un documento roto no puede
tumbar el lote, los originales siguen intactos y cancelar deja las cosas en un
estado coherente.
"""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from stamper.core.batch import BatchProcessor, ItemStatus
from stamper.core.errors import NoElementsError
from stamper.core.models import (ConflictPolicy, ImageElement, OutputConfig,
                                 OutputMode, Placement, TextElement)
from stamper.core.pages import MissingPagePolicy, PageScope, PageSelection
from stamper.core.pdf_engine import PDFEngine
from stamper.core.units import mm_to_pt

from conftest import make_marker, make_pdf, measured_rect_pt


def _output(folder: Path, **kwargs) -> OutputConfig:
    base = dict(mode=OutputMode.CUSTOM_FOLDER, folder=str(folder),
                filename_template="{filename}_firmado",
                conflict=ConflictPolicy.SUFFIX)
    base.update(kwargs)
    return OutputConfig(**base)


def _element(marker: Path) -> ImageElement:
    return ImageElement(name="Firma", image_path=str(marker),
                        placement=Placement(rel_x=0.75, rel_y=0.85,
                                            width=mm_to_pt(40.0)))


@pytest.fixture
def batch_setup(tmp_path):
    marker = make_marker(tmp_path / "firma.png")
    sources = tmp_path / "entrada"
    out = tmp_path / "salida"
    sources.mkdir()
    out.mkdir()
    files = [make_pdf(sources / f"documento{n}.pdf", pages=2) for n in range(1, 6)]
    return marker, files, out


# ---------------------------------------------------------------------------
# Camino normal
# ---------------------------------------------------------------------------
def test_processes_every_document_and_keeps_originals_untouched(batch_setup):
    marker, files, out = batch_setup
    before = {f: f.read_bytes() for f in files}

    processor = BatchProcessor(PDFEngine(), [_element(marker)], _output(out))
    report = processor.run(files)

    assert len(report.succeeded) == len(files)
    assert not report.failed
    assert not report.cancelled
    for produced in report.succeeded:
        assert produced.destination.exists()
        assert produced.destination.parent == out
    # Los originales byte a byte identicos.
    for path, content in before.items():
        assert path.read_bytes() == content, f"{path.name} ha sido modificado"


def test_progress_reaches_one_hundred_percent(batch_setup):
    marker, files, out = batch_setup
    seen = []
    processor = BatchProcessor(PDFEngine(), [_element(marker)], _output(out),
                              on_progress=seen.append)
    processor.run(files)
    assert seen
    assert seen[-1].processed == len(files)
    assert seen[-1].percent == pytest.approx(100.0)
    assert seen[-1].succeeded == len(files)


def test_item_callback_fires_once_per_document(batch_setup):
    marker, files, out = batch_setup
    items = []
    processor = BatchProcessor(PDFEngine(), [_element(marker)], _output(out),
                              on_item=items.append)
    processor.run(files)
    assert len(items) == len(files)
    assert all(item.status is ItemStatus.DONE for item in items)


def test_can_use_a_different_placement_for_each_document(batch_setup):
    """El procesador debe resolver los elementos por ruta, no por lote."""
    marker, files, out = batch_setup
    common = _element(marker)
    left = common.copy()
    left.placement.rel_x = 0.22
    right = common.copy()
    right.placement.rel_x = 0.78

    processor = BatchProcessor(
        PDFEngine(), [common], _output(out),
        elements_by_source={files[0]: [left], files[1]: [right]})
    report = processor.run(files[:2])

    produced = {result.source: result.destination for result in report.succeeded}
    left_rect = measured_rect_pt(produced[files[0]])
    right_rect = measured_rect_pt(produced[files[1]])
    assert (left_rect[0] + left_rect[2]) / 2 < (right_rect[0] + right_rect[2]) / 2


# ---------------------------------------------------------------------------
# Errores
# ---------------------------------------------------------------------------
def test_a_corrupt_document_does_not_stop_the_batch(batch_setup):
    marker, files, out = batch_setup
    broken = files[2].parent / "roto.pdf"
    broken.write_bytes(b"esto no es un PDF en absoluto")
    queue = files[:2] + [broken] + files[2:]

    processor = BatchProcessor(PDFEngine(), [_element(marker)], _output(out))
    report = processor.run(queue)

    assert len(report.succeeded) == len(files)
    assert len(report.failed) == 1
    assert report.failed[0].source == broken
    assert "dañado" in report.failed[0].message.lower()


def test_an_encrypted_document_is_reported_and_skipped(batch_setup, tmp_path):
    marker, files, out = batch_setup
    protected = tmp_path / "entrada" / "protegido.pdf"
    doc = pymupdf.open()
    doc.new_page(width=595, height=842)
    doc.save(str(protected), encryption=pymupdf.PDF_ENCRYPT_AES_256,
             user_pw="secreto", owner_pw="secreto")
    doc.close()

    processor = BatchProcessor(PDFEngine(), [_element(marker)], _output(out))
    report = processor.run(files + [protected])

    assert len(report.succeeded) == len(files)
    assert len(report.failed) == 1
    assert "contraseña" in report.failed[0].message.lower()


def test_a_missing_file_is_reported(batch_setup):
    marker, files, out = batch_setup
    ghost = files[0].parent / "no-existe.pdf"
    processor = BatchProcessor(PDFEngine(), [_element(marker)], _output(out))
    report = processor.run([ghost] + files)
    assert len(report.failed) == 1
    assert len(report.succeeded) == len(files)


def test_missing_image_is_caught_by_validation(batch_setup):
    marker, files, out = batch_setup
    element = ImageElement(name="Firma", image_path=str(marker.parent / "nope.png"))
    processor = BatchProcessor(PDFEngine(), [element], _output(out))
    problems = processor.validate(files)
    assert problems and any("no se encuentra" in p.lower() for p in problems)


def test_validation_passes_for_a_correct_setup(batch_setup):
    marker, files, out = batch_setup
    processor = BatchProcessor(PDFEngine(), [_element(marker)], _output(out))
    assert processor.validate(files) == []


def test_running_without_elements_raises(batch_setup):
    marker, files, out = batch_setup
    processor = BatchProcessor(PDFEngine(), [], _output(out))
    with pytest.raises(NoElementsError):
        processor.run(files)


def test_disabled_elements_are_ignored(batch_setup):
    marker, files, out = batch_setup
    element = _element(marker)
    element.enabled = False
    processor = BatchProcessor(PDFEngine(), [element], _output(out))
    with pytest.raises(NoElementsError):
        processor.run(files)


# ---------------------------------------------------------------------------
# Páginas que no existen
# ---------------------------------------------------------------------------
def test_page_beyond_the_document_warns_without_failing(batch_setup):
    marker, files, out = batch_setup
    element = _element(marker)
    element.pages = PageSelection(PageScope.SPECIFIC, 9)   # los PDFs tienen 2
    processor = BatchProcessor(PDFEngine(), [element], _output(out),
                               missing_page_policy=MissingPagePolicy.SKIP_DOCUMENT)
    report = processor.run(files)
    assert not report.failed
    assert len(report.skipped) == len(files)
    assert all(r.warnings for r in report.skipped)


def test_use_last_page_policy_still_stamps(batch_setup):
    marker, files, out = batch_setup
    element = _element(marker)
    element.pages = PageSelection(PageScope.SPECIFIC, 9)
    processor = BatchProcessor(PDFEngine(), [element], _output(out),
                               missing_page_policy=MissingPagePolicy.USE_LAST_PAGE)
    report = processor.run(files)
    assert len(report.succeeded) == len(files)
    assert all(r.pages_stamped == (2,) for r in report.succeeded)


def test_skip_document_policy_leaves_no_output(batch_setup):
    marker, files, out = batch_setup
    element = _element(marker)
    element.pages = PageSelection(PageScope.SPECIFIC, 9)
    processor = BatchProcessor(PDFEngine(), [element], _output(out),
                               missing_page_policy=MissingPagePolicy.SKIP_DOCUMENT)
    report = processor.run(files)
    assert len(report.skipped) == len(files)
    assert list(out.glob("*.pdf")) == []


# ---------------------------------------------------------------------------
# Cancelación
# ---------------------------------------------------------------------------
def test_cancelling_keeps_finished_files_and_stops_cleanly(batch_setup):
    marker, files, out = batch_setup
    state = {"count": 0}

    def should_cancel() -> bool:
        # Se pide cancelar después del segundo documento.
        return state["count"] >= 2

    def on_item(_result) -> None:
        state["count"] += 1

    processor = BatchProcessor(PDFEngine(), [_element(marker)], _output(out),
                               on_item=on_item, should_cancel=should_cancel)
    report = processor.run(files)

    assert report.cancelled
    assert len(report.results) == 2
    assert len(list(out.glob("*.pdf"))) == 2
    # Los documentos no procesados siguen en su sitio, sin tocar.
    for path in files:
        assert path.exists()


# ---------------------------------------------------------------------------
# Varios elementos y texto
# ---------------------------------------------------------------------------
def test_several_elements_are_applied_in_order(batch_setup):
    marker, files, out = batch_setup
    image = _element(marker)
    text = TextElement(name="Fecha", text="Firmado el {date}", font_size=10.0,
                       placement=Placement(rel_x=0.3, rel_y=0.5))
    processor = BatchProcessor(PDFEngine(), [image, text], _output(out))
    report = processor.run(files[:2])

    assert len(report.succeeded) == 2
    produced = report.succeeded[0].destination
    doc = pymupdf.open(str(produced))
    try:
        extracted = doc[0].get_text("text")
    finally:
        doc.close()
    assert "Firmado el" in extracted
    assert measured_rect_pt(produced) is not None


def test_filename_variable_differs_per_document(batch_setup):
    marker, files, out = batch_setup
    text = TextElement(name="Nombre", text="{filename}", font_size=12.0,
                       placement=Placement(rel_x=0.5, rel_y=0.3))
    processor = BatchProcessor(PDFEngine(), [text], _output(out))
    report = processor.run(files[:3])

    for result in report.succeeded:
        doc = pymupdf.open(str(result.destination))
        try:
            extracted = doc[0].get_text("text")
        finally:
            doc.close()
        assert result.source.stem in extracted


# ---------------------------------------------------------------------------
# Informe
# ---------------------------------------------------------------------------
def test_report_summary_counts_everything(batch_setup):
    marker, files, out = batch_setup
    broken = files[0].parent / "roto.pdf"
    broken.write_bytes(b"no soy un pdf")
    processor = BatchProcessor(PDFEngine(), [_element(marker)], _output(out))
    report = processor.run(files + [broken])

    assert report.total == len(files) + 1
    assert "correctos" in report.summary()
    assert "con error" in report.summary()
    assert report.elapsed >= 0
    assert out in report.output_folders
