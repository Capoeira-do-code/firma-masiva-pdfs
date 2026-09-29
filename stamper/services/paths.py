"""Carpetas de datos de la aplicación, en el sitio que espera cada sistema.

Se resuelven a mano en lugar de usar ``QStandardPaths`` para que los servicios
sigan siendo probables sin Qt, y para no acabar escribiendo en el registro de
Windows: todo queda en archivos que el usuario puede copiar, respaldar o
borrar.

Windows   %APPDATA%\\FirmaMasivaPDF
macOS     ~/Library/Application Support/FirmaMasivaPDF  (registros en ~/Library/Logs)
Linux     ~/.config/FirmaMasivaPDF y ~/.local/share/FirmaMasivaPDF
"""

from __future__ import annotations

import os
import sys
from functools import lru_cache
from pathlib import Path

from .. import APP_ID

# Variable de entorno para redirigir todo a otra carpeta. La usan los tests y
# permite una instalación portable en un pendrive.
ENV_OVERRIDE = "FIRMA_MASIVA_HOME"


def _home() -> Path:
    return Path(os.path.expanduser("~"))


@lru_cache(maxsize=1)
def _override() -> Path | None:
    raw = os.environ.get(ENV_OVERRIDE, "").strip()
    return Path(raw) if raw else None


def reset_cache() -> None:
    """Olvida la ruta calculada. Necesario en los tests al cambiar el entorno."""
    _override.cache_clear()
    config_dir.cache_clear()
    data_dir.cache_clear()
    log_dir.cache_clear()
    cache_dir.cache_clear()


@lru_cache(maxsize=1)
def config_dir() -> Path:
    """Carpeta de configuración (ajustes, plantillas, historial)."""
    base = _override()
    if base is not None:
        return base
    if sys.platform == "win32":
        root = Path(os.environ.get("APPDATA") or _home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        root = _home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME") or _home() / ".config")
    return root / APP_ID


@lru_cache(maxsize=1)
def data_dir() -> Path:
    """Carpeta de datos pesados (imágenes de la biblioteca de sellos)."""
    base = _override()
    if base is not None:
        return base / "datos"
    if sys.platform in ("win32", "darwin"):
        return config_dir() / "datos"
    root = Path(os.environ.get("XDG_DATA_HOME") or _home() / ".local" / "share")
    return root / APP_ID


@lru_cache(maxsize=1)
def log_dir() -> Path:
    """Carpeta del registro de actividad."""
    base = _override()
    if base is not None:
        return base / "registro"
    if sys.platform == "darwin":
        return _home() / "Library" / "Logs" / APP_ID
    return config_dir() / "registro"


@lru_cache(maxsize=1)
def cache_dir() -> Path:
    """Carpeta de archivos desechables (miniaturas, PDFs de prueba)."""
    base = _override()
    if base is not None:
        return base / "cache"
    if sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA") or _home() / "AppData" / "Local")
        return root / APP_ID / "cache"
    if sys.platform == "darwin":
        return _home() / "Library" / "Caches" / APP_ID
    root = Path(os.environ.get("XDG_CACHE_HOME") or _home() / ".cache")
    return root / APP_ID


# --- subcarpetas concretas ---------------------------------------------
def stamps_dir() -> Path:
    return data_dir() / "sellos"


def templates_dir() -> Path:
    return config_dir() / "plantillas"


def settings_file() -> Path:
    return config_dir() / "ajustes.json"


def history_file() -> Path:
    return config_dir() / "historial.json"


def stamps_index_file() -> Path:
    return stamps_dir() / "biblioteca.json"


def log_file() -> Path:
    return log_dir() / "actividad.log"


def ensure(path: Path) -> Path:
    """Crea la carpeta si no existe y la devuelve.

    Si no se puede crear (disco de solo lectura, perfil sin permisos) se cae a
    una carpeta temporal en vez de impedir que la aplicación arranque: es mejor
    perder los ajustes que no poder trabajar.
    """
    try:
        path.mkdir(parents=True, exist_ok=True)
        return path
    except OSError:
        import tempfile
        fallback = Path(tempfile.gettempdir()) / APP_ID / path.name
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def describe_locations() -> dict[str, Path]:
    """Rutas en uso, para mostrarlas en la ventana de configuración."""
    return {
        "Configuración": config_dir(),
        "Sellos": stamps_dir(),
        "Plantillas": templates_dir(),
        "Registro": log_dir(),
        "Cache": cache_dir(),
    }
