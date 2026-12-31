"""Perfiles simulados de aplicaciones de firma. No se toca el perfil real del usuario."""

from io import BytesIO

import pymupdf
import pytest
from PIL import Image

from stamper.core.pdf_engine import PDFEngine
from stamper.services import signature_import as signatures
from stamper.services.stamp_library import StampLibrary


def _pdf(path, pages=1, *, password=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as doc:
        for index in range(pages):
            page = doc.new_page(width=280, height=140)
            page.draw_line((50, 60), (150, 100 - index * 10), color=(0, 0, 0.8), width=3)
        options = {}
        if password:
            options.update(encryption=pymupdf.PDF_ENCRYPT_AES_256,
                           user_pw=password, owner_pw=password)
        path.write_bytes(doc.tobytes(**options))
    return path


@pytest.mark.parametrize("platform", ["darwin", "win32"])
@pytest.mark.parametrize("app", [
    "Foxit PhantomPDF", "Foxit Reader", "Foxit PDF Reader", "Foxit PDF Editor",
    "Classic/Foxit PDF Editor", "Continuous/Foxit PDF Editor"])
def test_profile_discovery_is_scoped(tmp_path, platform, app):
    root = tmp_path / ("Library/Application Support" if platform == "darwin" else "Perfil móvil")
    foxit = root / "Foxit Software" / app / "InstaSign"
    adobe = root / "Adobe/Acrobat/DC/Security"
    foxit_file = _pdf(foxit / "UserSign/Mi firma.PDF")
    direct = _pdf(foxit / "another.pdf")
    appearances = _pdf(adobe / "appearances.acrodata")
    fss = adobe / "acrobat_fss_signature_initials"
    for filename in (fss.name, fss.name + "i", fss.name + "k",
                     "addressbook.acrodata", "password.p12", "document.pdf", "other.png"):
        (adobe / filename).write_bytes(b"private")
    _pdf(root / "Other App/InstaSign/private.pdf")
    found = signatures.local_sources(platform=platform, home=tmp_path, appdata=root)
    assert set(found) == {("Foxit", foxit_file), ("Foxit", direct),
                          ("Adobe", appearances), ("Adobe", fss)}


def test_macos_container_and_older_acrobat_version(tmp_path):
    base = tmp_path / "Library/Containers/com.foxit.mac/Data/Library/Application Support"
    ink = _pdf(base / "Foxit Software/Foxit PhantomPDF/InstaSign/sign.pdf")
    appearance = _pdf(tmp_path / "Library/Application Support/Adobe/Acrobat Reader/2020/Security/appearances.acrodata")
    assert set(signatures.local_sources(platform="darwin", home=tmp_path)) == {
        ("Foxit", ink), ("Adobe", appearance)}


def test_appearance_pages_are_cropped_transparent_and_reusable(tmp_path):
    path = _pdf(tmp_path / "Security/appearances.acrodata", 2)
    original = path.read_bytes()
    result = signatures.search_signatures([path.parent, path])
    assert [s.page for s in result.signatures] == [1, 2]
    first = result.signatures[0]
    assert first.provider == "Adobe"
    with Image.open(BytesIO(first.png)) as im:
        assert im.width < 700 and im.height < 300
        assert im.getchannel("A").getextrema() == (0, 255)
        assert im.getchannel("B").getextrema()[1] > 170
    lib = StampLibrary(tmp_path / "local")
    assert not len(lib) and not lib.index_file.exists()
    selected = [("Firma", item) for item in result.signatures]
    assert len(lib.import_signatures(selected)) == 2
    assert path.read_bytes() == original
    assert lib.import_signatures(selected) == []
    assert [stamp.name for stamp in StampLibrary(lib.folder)] == ["Firma", "Firma 2"]
    assert (lib.folder / first.filename).read_bytes() == first.png


def test_private_cache_and_protected_or_broken_files_do_not_block(tmp_path):
    private = tmp_path / "acrobat_fss_signature_initials"
    private.write_bytes(b"not a readable image")
    encrypted = _pdf(tmp_path / "locked.pdf", password="test")
    broken = tmp_path / "bad.pdf"
    broken.write_bytes(b"broken")
    blank = tmp_path / "blank.pdf"
    blank.write_bytes(PDFEngine.blank_signature_sheet())
    good = _pdf(tmp_path / "UserSign/firma.pdf")
    result = signatures.search_signatures([private, encrypted, broken, blank, good])
    assert result.private_adobe and result.unreadable == 3
    assert [s.source for s in result.signatures] == [good]
    assert private.read_bytes() == b"not a readable image"


def test_readable_fill_sign_image_and_duplicate(tmp_path):
    path = tmp_path / "acrobat_fss_signature_initials"
    Image.new("RGB", (77, 29), "#103870").save(path, "PNG")
    duplicate = tmp_path / "firma.png"
    duplicate.write_bytes(path.read_bytes())
    result = signatures.search_signatures([path, duplicate])
    assert not result.private_adobe
    assert len(result.signatures) == 1
    assert result.signatures[0].provider == "Adobe"


def test_failed_index_does_not_leave_signature_copies(tmp_path, monkeypatch):
    item = signatures.search_signatures([_pdf(tmp_path / "firma.pdf")]).signatures[0]
    lib = StampLibrary(tmp_path / "local")
    monkeypatch.setattr(lib, "save", lambda: False)
    with pytest.raises(OSError):
        lib.import_signatures([("Firma", item)])
    assert not list(lib.folder.iterdir()) and len(lib) == 0


def test_import_limits_and_cancellation(tmp_path, monkeypatch):
    monkeypatch.setattr(signatures, "_MAX_PAGES", 2)
    pdf = _pdf(tmp_path / "tres.pdf", 3)
    result = signatures.search_signatures([pdf])
    assert result.limited and len(result.signatures) == 2
    assert not signatures.search_signatures([pdf], cancelled=lambda: True).signatures


def test_windows_stamps_can_be_filtered_by_application(tmp_path):
    profiles = {
        "Nitro": ["Nitro/Pro/14.0/Stamps", "Nitro/Pro/13/Stamps"],
        "PDF-XChange": ["PDF-XChange/PDF Editor/Stamps",
                        "Tracker Software/PDFXEditor/3.0/Stamps",
                        "Tracker Software/PDF-XChange Viewer/2.0/Stamps"],
        "Adobe": ["Adobe/Acrobat/DC/Stamps"],
        "Foxit": ["Foxit Software/Foxit PDF Editor/Stamps/UserStamps"],
    }
    known = {(key, _pdf(tmp_path / folder / "Sello.pdf"))
             for key, folders in profiles.items() for folder in folders}
    _pdf(tmp_path / "Nitro/Pro/14.0/Documents/contract.pdf")
    _pdf(tmp_path / "Nitro/Pro/other/Stamps/private.pdf")
    _pdf(tmp_path / "PDF-XChange/PDF Editor/Stamps/backup/private.pdf")
    for apps in (set(), {"Nitro"}, {"Adobe", "PDF-XChange"}, set(profiles)):
        found = signatures.local_sources(platform="win32", appdata=tmp_path, apps=frozenset(apps))
        assert set(found) == {(app, path) for app, path in known if app in apps}


@pytest.mark.parametrize("vendor,product", [("com.smileonmymac.PDFpen", "PDFpen"),
                                             ("com.gonitro.NitroPDFPro", "Nitro PDF Pro")])
def test_macos_nitro_libraries(tmp_path, vendor, product):
    base = tmp_path / "Library/Containers" / vendor / "Data/Library/Application Support"
    ink = _pdf(base / product / "Library/seal.pdf")
    _pdf(base / product / "Private/notes.pdf")
    assert list(signatures.local_sources(platform="darwin", home=tmp_path)) == [("Nitro", ink)]
    assert not list(signatures.local_sources(platform="darwin", home=tmp_path,
                                             apps=frozenset({"Foxit"})))


def test_configured_folders_are_non_recursive_and_read_only(tmp_path, monkeypatch):
    folder = tmp_path / "Mis firmas"
    path = _pdf(folder / "firma.pdf")
    original = path.read_bytes()
    _pdf(folder / "backup/other.pdf", pages=2)
    _pdf(folder / ".private.pdf", pages=2)
    try:
        (folder / "link.pdf").symlink_to(folder / "backup/other.pdf")
    except OSError:
        pass  # Windows puede requerir privilegios para crear enlaces.
    checked = []
    monkeypatch.setattr(signatures, "local_sources", lambda *, apps: checked.append(apps) or [])
    sources = signatures.SignatureSources(frozenset(), (tmp_path / "missing", folder))
    result = signatures.search_signatures(locations=sources)
    assert [s.source for s in result.signatures] == [path]
    assert checked == [frozenset()]
    assert result.unavailable == 1
    assert path.read_bytes() == original
    assert not signatures.search_signatures([], locations=sources).signatures
