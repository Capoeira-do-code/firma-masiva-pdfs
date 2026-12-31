"""Firmas gráficas de aplicaciones locales y carpetas elegidas. La exploración solo lee originales."""

from __future__ import annotations

import hashlib
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Iterator

from PIL import Image, ImageOps

from ..core.images import SUPPORTED_SUFFIXES, remove_white_background, to_png_bytes
from ..core.models import WhiteRemoval
from ..core.pdf_engine import PDFEngine
from .settings_store import SignatureSources

# No recorrer perfiles completos ni abrir certificados, claves o almacenes de confianza.
_APPEARANCES = "appearances.acrodata"
_FILL_SIGN = "acrobat_fss_signature_initials"
_FOXIT = {"foxitphantompdf", "phantompdf", "foxitpdfeditor", "foxitpdfreader", "foxitreader"}
_MAX_PAGES = 48
_MAX_BYTES = 48 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Signature:
    source: Path
    provider: str
    page: int | None
    width: int
    height: int
    png: bytes = field(repr=False)
    preview: bytes = field(repr=False)
    filename: str = field(init=False)

    def __post_init__(self) -> None:
        # Mismo identificador que image_fingerprint en la biblioteca.
        object.__setattr__(self, "filename", hashlib.sha256(self.png).hexdigest()[:16] + ".png")


@dataclass(slots=True)
class SearchResult:
    signatures: list[Signature] = field(default_factory=list)
    unreadable: int = 0
    limited: bool = False
    private_adobe: bool = False
    unavailable: int = 0


def _children(folder: Path) -> Iterator[Path]:
    """Evita seguir enlaces hacia carpetas ajenas a las aplicaciones."""
    try:
        if folder.is_symlink():
            return
        for path in folder.iterdir():
            if not path.is_symlink() and not path.name.startswith("."):
                yield path
    except OSError:
        return


def _key(path: Path) -> str:
    return path.name.casefold().replace(" ", "")


def _graphics(folder: Path, provider: str) -> Iterator[tuple[str, Path]]:
    for path in _children(folder):
        if path.suffix.lower() in SUPPORTED_SUFFIXES | {".pdf"}:
            yield provider, path


def _foxit(folder: Path) -> Iterator[tuple[str, Path]]:
    if not folder.is_symlink():
        yield from _graphics(folder, "Foxit")
        yield from _graphics(folder / "UserSign", "Foxit")


def _adobe(security: Path) -> Iterator[tuple[str, Path]]:
    for path in _children(security):
        if path.name.casefold() in (_APPEARANCES, _FILL_SIGN):
            yield "Adobe", path


def _profile(root: Path, apps: frozenset[str]) -> Iterator[tuple[str, Path]]:
    for vendor in _children(root):
        if "Foxit" in apps and _key(vendor) == "foxitsoftware":
            for product in _children(vendor):
                programs = (_children(product) if _key(product) in {"classic", "continuous"}
                            else (product,))
                for app in programs:
                    if _key(app) in _FOXIT:
                        yield from _foxit(app / "InstaSign")
                        yield from _graphics(app / "Stamps/UserStamps", "Foxit")
        elif "Adobe" in apps and _key(vendor) == "adobe":
            for app in _children(vendor):
                if _key(app) in {"acrobat", "acrobatreader", "reader"}:
                    for version in _children(app):
                        if _key(version) == "security":
                            yield from _adobe(version)
                        elif version.is_dir():
                            yield from _adobe(version / "Security")
                            yield from _graphics(version / "Stamps", "Adobe")
        elif "Nitro" in apps and _key(vendor) in {"pdfpen", "pdfpenpro", "nitropdfpro"}:
            yield from _graphics(vendor / "Library", "Nitro")


def _windows_stamps(root: Path, apps: frozenset[str]) -> Iterator[tuple[str, Path]]:
    if "PDF-XChange" in apps:
        for folder in ("PDF-XChange/PDF Editor/Stamps",
                       "PDF-XChange/PDF-XChange Viewer/2.0/Stamps",
                       "Tracker Software/PDFXEditor/3.0/Stamps",
                       "Tracker Software/PDF-XChange Viewer/2.0/Stamps"):
            yield from _graphics(root / folder, "PDF-XChange")
    if "Nitro" in apps:
        for version in _children(root / "Nitro/Pro"):
            if version.name[0].isdigit():
                yield from _graphics(version / "Stamps", "Nitro")


def local_sources(*, platform: str | None = None, home: Path | None = None,
                  appdata: Path | None = None,
                  apps: frozenset[str] = SignatureSources().apps) -> Iterator[tuple[str, Path]]:
    """Busca exclusivamente en el perfil del usuario que abre el importador."""
    if not apps:
        return
    system = platform or sys.platform
    user = home or Path.home()
    if system == "win32":
        root = appdata or Path(os.environ.get("APPDATA") or user / "AppData" / "Roaming")
        yield from _profile(root, apps)
        yield from _windows_stamps(root, apps)
    elif system == "darwin":
        yield from _profile(user / "Library/Application Support", apps)
        prefixes = {
            "Foxit": ("com.foxit.", "com.foxitsoftware."),
            "Adobe": ("com.adobe.acrobat", "com.adobe.reader"),
            "Nitro": ("com.smileonmymac.pdfpen", "com.gonitro."),
        }
        for container in _children(user / "Library/Containers"):
            if any(_key(container).startswith(prefixes.get(key, ())) for key in apps):
                yield from _profile(container / "Data/Library/Application Support", apps)


def _configured(sources: SignatureSources, result: SearchResult,
                cancelled: Callable[[], bool]) -> Iterator[tuple[str, Path]]:
    # Los directorios elegidos tienen prioridad sobre las bibliotecas de las apps.
    for folder in sources.folders:
        if cancelled():
            return
        try:
            if folder.is_symlink() or not folder.is_dir():
                result.unavailable += 1
                continue
            for path in folder.iterdir():
                if cancelled():
                    return
                if not path.is_symlink() and not path.name.startswith("."):
                    yield from _manual_file(path)
        except OSError:
            result.unavailable += 1
    if not cancelled():
        yield from local_sources(apps=sources.apps)


def _manual(paths: Iterable[Path]) -> Iterator[tuple[str, Path]]:
    for path in paths:
        if path.is_dir():
            if _key(path) == "security":
                yield from _adobe(path)
                continue
            if _key(path) in ("instasign", "usersign"):
                yield from _foxit(path)
                continue
            # Solo el nivel elegido y las subcarpetas conocidas de una copia de seguridad.
            yield from _foxit(path / "InstaSign")
            yield from _adobe(path / "Security")
            for child in _children(path):
                yield from _manual_file(child)
        else:
            yield from _manual_file(path)


def _manual_file(path: Path) -> Iterator[tuple[str, Path]]:
    if path.name.casefold() in {_APPEARANCES, _FILL_SIGN}:
        yield "Adobe", path
    elif path.suffix.lower() in SUPPORTED_SUFFIXES | {".pdf"}:
        yield ("Foxit" if _key(path.parent) in {"instasign", "usersign"} else ""), path


def _images(path: Path, limit: int,
            cancelled: Callable[[], bool]) -> Iterator[tuple[int | None, Image.Image]]:
    if not path.is_file() or path.stat().st_size > _MAX_BYTES:
        raise ValueError("File too large")
    with path.open("rb") as stream:
        header = stream.read(8)
    if header.startswith(b"%PDF-") or path.suffix.lower() in {".pdf", ".acrodata"}:
        yield from PDFEngine.signature_pages(path, limit, cancelled)
    else:
        with Image.open(path, formats=("PNG", "JPEG", "WEBP", "BMP", "TIFF", "GIF")) as image:
            if image.width * image.height > 20_000_000:
                raise ValueError("Image too large")
            image.thumbnail((2600, 2600))
            yield None, ImageOps.exif_transpose(image).convert("RGBA")


def _prepare(path: Path, provider: str, page: int | None, image: Image.Image) -> Signature | None:
    ink = remove_white_background(image, WhiteRemoval(enabled=True, tolerance=6, softness=14))
    box = ink.getchannel("A").getbbox()
    if not box:
        return None
    ink = ink.crop(box)
    # No conservar metadatos de la fotografía o del documento original.
    ink.info.clear()
    png = to_png_bytes(ink)
    width, height = ink.size
    ink.thumbnail((380, 156))
    return Signature(path, provider, page, width, height, png, to_png_bytes(ink))


def search_signatures(paths: list[Path] | None = None, *,
                      locations: SignatureSources = SignatureSources(),
                      cancelled: Callable[[], bool] = lambda: False) -> SearchResult:
    """Prepara las miniaturas en memoria. Nada se importa sin elegirlo primero."""
    result = SearchResult()
    sources = (_configured(locations, result, cancelled) if paths is None else _manual(paths))
    seen: set[str] = set()
    size = pages = 0
    for number, (provider, path) in enumerate(sources):
        if cancelled():
            break
        if number >= 128 or pages >= _MAX_PAGES:
            result.limited = True
            break
        try:
            for page, image in _images(path, _MAX_PAGES - pages + 1, cancelled):
                if cancelled():
                    return result
                if pages >= _MAX_PAGES:
                    result.limited = True
                    return result
                pages += 1
                item = _prepare(path, provider, page, image)
                if item is None:
                    result.unreadable += 1
                    continue
                if item.filename in seen:
                    continue
                size += len(item.png)
                if size > _MAX_BYTES:
                    result.limited = True
                    return result
                seen.add(item.filename)
                result.signatures.append(item)
        except Exception:
            # Una firma dañada o protegida no debe impedir leer el resto.
            if path.name.casefold() == _FILL_SIGN:
                result.private_adobe = True
            else:
                result.unreadable += 1
    return result
