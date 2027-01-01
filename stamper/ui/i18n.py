"""Catálogos locales. Solo se traducen textos propios, nunca datos de usuario."""

from functools import lru_cache
import json
import sys
import unicodedata
from pathlib import Path

from ..core.errors import StamperError
from ..languages import LANGUAGES
from .translations import TRANSLATIONS

_language = "es"
_catalog: dict[str, str] = {}


def fold(text: str) -> str:
    """Clave de búsqueda sin distinción de mayúsculas ni tildes."""
    return "".join(char for char in unicodedata.normalize("NFD", text.casefold())
                   if not unicodedata.combining(char))


@lru_cache(maxsize=3)
def catalog(code: str) -> dict[str, str]:
    if code not in LANGUAGES or code == "es":
        return {}
    if code in {"en", "pt"}:
        column = 0 if code == "en" else 1
        return {source: row[column] for source, row in TRANSLATIONS.items()}
    path = Path(__file__).with_name("locales") / f"{code}.json"
    try:
        extra = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        extra = {}
    return {**catalog("en"), **extra}


def set_language(code: str) -> None:
    global _language, _catalog
    _language = code if code in LANGUAGES else "es"
    _catalog = catalog(_language)


def current_language() -> str:
    return _language


def tr(source: str, *values) -> str:
    text = _catalog.get(source, source)
    # Solo se adaptan atajos del catálogo. Los nombres de archivos y el
    # contenido introducido por el usuario se interpolan después.
    if sys.platform == "darwin" and "Ctrl+" in source:
        text = text.replace("Ctrl+Shift+", "⇧⌘").replace("Ctrl+", "⌘")
    return text.format(*values) if values else text


def error_text(error: StamperError) -> str:
    """Conserva el detalle de diagnóstico cuando falta un mensaje traducido."""
    if _language != "es" and error.default_message in _catalog:
        return tr(error.default_message)
    return error.user_message
