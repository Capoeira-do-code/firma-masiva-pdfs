"""Fondos de la mesa de firma y persistencia de la tinta transparente."""

import pymupdf
import pytest
from PIL import Image
from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtGui import QColor, QImage

from stamper.core.errors import EncryptedPdfError, ImageLoadError
from stamper.services.stamp_library import StampLibrary
from stamper.ui import ink_io
from stamper.ui.i18n import error_text
from stamper.ui.ink_io import InkBackgroundTask, InkSaveTask, save_ink


def _run(task, pool=None):
    results, errors = [], []
    task.signals.finished.connect(lambda *args: results.append(args), Qt.DirectConnection)
    task.signals.failed.connect(lambda *args: errors.append(args), Qt.DirectConnection)
    if pool is None:
        task.run()
    else:
        pool.start(task, 1)
        assert pool.waitForDone(10_000)
    return results, errors


def _ink():
    image = QImage(134, 67, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    image.setPixelColor(60, 35, QColor("#1257ef"))
    image.setPixelColor(61, 35, QColor(0, 0, 255, 96))
    return image


def test_background_renders_only_requested_visual_pdf_page(tmp_path):
    source = tmp_path / "contrato.PDF"
    with pymupdf.open() as pdf:
        pdf.new_page()
        page = pdf.new_page(width=500, height=300)
        page.draw_rect((110, 60, 150, 100), color=None, fill=(1, 0, 0))
        page.set_cropbox(pymupdf.Rect(100, 50, 400, 250))
        page.set_rotation(90)
        pdf.save(source)
    original = source.read_bytes()
    pool = QThreadPool()
    pool.setMaxThreadCount(1)
    results, errors = _run(InkBackgroundTask(source, page_index=1, token=17), pool)
    assert not errors
    [(token, image, count)] = results
    assert (token, count) == (17, 2)
    assert image.height() == 3200
    assert image.width() == pytest.approx(3200 * 2 / 3, abs=1)
    assert image.pixelColor(image.width() - 320, 320).name() == "#ff0000"
    assert image.pixelColor(320, 320).name() == "#ffffff"
    assert source.read_bytes() == original


def test_photo_respects_orientation_and_limits_size(tmp_path):
    source = tmp_path / "foto.jpg"
    photo = Image.new("RGB", (6500, 800), "white")
    photo.paste("blue", (0, 0, 1000, 800))
    exif = Image.Exif()
    exif[274] = 6  # 90° en el sentido de las agujas del reloj
    photo.save(source, exif=exif)
    original = source.read_bytes()
    results, errors = _run(InkBackgroundTask(source))
    assert not errors
    [(token, image, count)] = results
    assert (token, count) == (0, 1)
    assert image.height() == 3200
    assert image.width() == pytest.approx(3200 * 800 / 6500, abs=1)
    assert image.pixelColor(100, 100).red() < 5
    assert image.pixelColor(100, 3000).red() > 250
    assert source.read_bytes() == original


def test_tiff_page_index_and_alpha(tmp_path):
    source = tmp_path / "escaneo.tif"
    page = Image.new("RGBA", (90, 45), (8, 41, 90, 145))
    Image.new("RGBA", (20, 20)).save(source, save_all=True, append_images=[page])
    results, errors = _run(InkBackgroundTask(source, 1))
    assert not errors
    [(_, image, count)] = results
    assert (count, image.width(), image.height()) == (2, 90, 45)
    assert image.pixelColor(30, 25).getRgb() == (8, 41, 90, 145)
    for index in (-1, 2):
        results, errors = _run(InkBackgroundTask(source, index, 99))
        assert not results and errors[0][0] == 99 and errors[0][1]


def test_background_cancellation_before_and_during_load(marker, monkeypatch):
    task = InkBackgroundTask(marker)
    task.cancelled.set()
    assert _run(task) == ([], [])
    task = InkBackgroundTask(marker)
    load = ink_io._image_background

    def cancel(*args):
        image, count = load(*args)
        task.cancelled.set()
        return image, count

    monkeypatch.setattr(ink_io, "_image_background", cancel)
    assert _run(task) == ([], [])


def test_read_errors_preserve_token_and_source(tmp_path, marker, monkeypatch):
    source = tmp_path / "protegido.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.save(source, encryption=pymupdf.PDF_ENCRYPT_AES_256,
                 owner_pw="owner", user_pw="secret")
    original = source.read_bytes()
    results, errors = _run(InkBackgroundTask(source, token=73))
    assert not results and errors[0][0] == 73
    assert errors[0][1] == error_text(EncryptedPdfError(
        "'protegido.pdf' está protegido con contraseña."))
    assert source.read_bytes() == original
    for suffix in (".pdf", ".png"):
        broken = tmp_path / f"roto{suffix}"
        broken.write_bytes(b"broken")
        results, errors = _run(InkBackgroundTask(broken, token=64))
        assert not results and errors[0][0] == 64 and errors[0][1]
    for limit in ("_MAX_IMAGE_PIXELS", "_MAX_IMAGE_BYTES"):
        with monkeypatch.context() as patch:
            patch.setattr(ink_io, limit, 100)
            assert _run(InkBackgroundTask(marker)) == ([], [(0, error_text(ImageLoadError()))])


def test_save_task_keeps_ink_snapshot_transparency_and_name(tmp_path):
    library = StampLibrary(tmp_path)
    image = _ink()
    image.setText("Comment", "private")
    task = InkSaveTask(library, image, "  Firma de José  ")
    image.fill(Qt.GlobalColor.transparent)
    pool = QThreadPool()
    pool.setMaxThreadCount(1)
    results, errors = _run(task, pool)
    assert not errors
    [(stamp,)] = results
    assert stamp.name == "Firma de José"
    assert StampLibrary(tmp_path).get(stamp.id).to_dict() == stamp.to_dict()
    with Image.open(tmp_path / stamp.filename) as saved:
        assert saved.format == "PNG" and saved.size == (134, 67)
        assert saved.getpixel((0, 0)) == (0, 0, 0, 0)
        assert saved.getpixel((60, 35)) == (18, 87, 239, 255)
        assert saved.getpixel((61, 35)) == (0, 0, 255, 96)
        assert "Comment" not in saved.info
    assert save_ink(library, _ink(), stamp.name).id == stamp.id
    assert len(library) == 1


def test_failed_save_preserves_previous_library_and_allows_retry(tmp_path, monkeypatch):
    library = StampLibrary(tmp_path)
    first = save_ink(library, _ink(), "Firma")
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    ink = _ink()
    ink.setPixelColor(62, 35, QColor("red"))
    with monkeypatch.context() as patch:
        patch.setattr(library, "save", lambda: False)
        results, errors = _run(InkSaveTask(library, ink, "Firma"))
        assert not results and errors[0][0]
    assert library.stamps == [first]
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before
    second = save_ink(library, ink, "Firma")
    assert second.name == "Firma 2"
    assert len(StampLibrary(tmp_path)) == 2


def test_rejects_missing_or_invisible_ink(tmp_path):
    library = StampLibrary(tmp_path)
    transparent = _ink()
    transparent.fill(Qt.GlobalColor.transparent)
    for image in (QImage(), transparent, QImage(10, 10, QImage.Format.Format_RGB32)):
        with pytest.raises(ImageLoadError):
            save_ink(library, image, "Firma")
    assert not list(tmp_path.iterdir())


def test_existing_damaged_copy_is_not_reported_as_saved(tmp_path):
    library = StampLibrary(tmp_path)
    stamp = save_ink(library, _ink(), "Firma")
    destination = tmp_path / stamp.filename
    destination.write_bytes(b"partial")
    results, errors = _run(InkSaveTask(library, _ink(), "Firma"))
    assert not results and errors[0][0]
    assert destination.read_bytes() == b"partial"
    assert library.stamps == [stamp]
