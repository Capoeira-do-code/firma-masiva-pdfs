"""Ajustes que se recuerdan entre ejecuciones.

Un único archivo JSON en la carpeta de configuración del sistema. Se elige JSON
en lugar de ``QSettings`` porque en Windows ``QSettings`` escribe en el registro
y aquí interesa que la configuración sea un archivo visible, copiable y
respaldable, además de poder probarse sin Qt.

Los ajustes se guardan solos al cambiar (``autosave``), de modo que un cierre
inesperado no pierde nada.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..core.models import BatchPlacementMode, OutputConfig
from ..languages import LANGUAGES
from ..core.pages import MissingPagePolicy
from ..core.units import Unit
from . import paths
from .jsonstore import read_json, write_json

SETTINGS_VERSION = 1
MAX_INK_FAVORITES = 4
SIGNATURE_APPS = {
    "Foxit": "Foxit PhantomPDF / PDF Editor / Reader",
    "Adobe": "Adobe Acrobat / Reader",
    "Nitro": "Nitro PDF Pro / PDFpen",
    "PDF-XChange": "PDF-XChange Editor / Viewer",
}


@dataclass(frozen=True, slots=True)
class SignatureSources:
    apps: frozenset[str] = frozenset(SIGNATURE_APPS)
    folders: tuple[Path, ...] = ()


@dataclass(frozen=True, slots=True)
class InkStyle:
    """Preferencias de escritura independientes de Qt y de la firma dibujada."""

    fountain: bool
    colour: str
    width: float

    @classmethod
    def from_dict(cls, raw: Any) -> InkStyle | None:
        if not isinstance(raw, dict):
            return None
        fountain, colour, width = raw.get("fountain"), raw.get("colour"), raw.get("width")
        if not isinstance(fountain, bool):
            return None
        if not isinstance(colour, str) or not re.fullmatch(r"#[a-fA-F0-9]{6}", colour):
            return None
        if type(width) not in (float, int) or not 0.5 <= width <= 8:
            return None
        return cls(fountain, colour.lower(), float(width))


class Theme:
    SYSTEM = "system"
    LIGHT = "light"
    DARK = "dark"

    ALL = (SYSTEM, LIGHT, DARK)
    LABELS = {SYSTEM: "Seguir el sistema", LIGHT: "Claro", DARK: "Oscuro"}


DEFAULTS: dict[str, Any] = {
    "version": SETTINGS_VERSION,
    # Apariencia
    "theme": Theme.SYSTEM,
    "language": "es",
    "unit": Unit.MM.value,
    "window_geometry": "",          # QByteArray en base64
    "window_state": "",
    "splitter_sizes": [],
    # Carpetas recordadas
    "last_pdf_folder": "",
    "last_image_folder": "",
    "signature_apps": list(SIGNATURE_APPS),
    "signature_folders": [],
    "last_ink_style": None,
    "ink_favorites": [],
    "last_output_folder": "",
    "include_subfolders": True,
    # Comportamiento
    "output": OutputConfig().to_dict(),
    "missing_page_policy": MissingPagePolicy.SKIP_DOCUMENT.value,
    "placement_mode": BatchPlacementMode.SAME_POSITION.value,
    "active_template": "",
    "max_stamp_dpi": 600.0,
    "show_guides": True,
    "snap_to_guides": True,
    "keep_aspect_by_default": True,
    "open_folder_when_done": False,
    "auto_updates": True,
    "preview_quality": 1.0,         # multiplicador de nitidez del visor
    "confirmed_overwrite_warning": False,
}


@dataclass(slots=True)
class SettingsStore:
    """Acceso tipado a los ajustes, con guardado automático."""

    path: Path | None = None
    autosave: bool = True
    _data: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.path is None:
            self.path = paths.settings_file()
        self._data = None
        self.reload()

    # ------------------------------------------------------------------
    @property
    def data(self) -> dict[str, Any]:
        if self._data is None:
            self.reload()
        return self._data                       # type: ignore[return-value]

    def reload(self) -> None:
        stored = read_json(self.path, default={}) or {}
        merged = dict(DEFAULTS)
        if isinstance(stored, dict):
            for key, value in stored.items():
                if key in DEFAULTS:
                    merged[key] = value
        merged["version"] = SETTINGS_VERSION
        self._data = merged

    def save(self) -> bool:
        paths.ensure(self.path.parent)
        return write_json(self.path, self.data)

    # ------------------------------------------------------------------
    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, DEFAULTS.get(key, default))

    def set(self, key: str, value: Any) -> None:
        if self.data.get(key) == value:
            return
        self.data[key] = value
        if self.autosave:
            self.save()

    def update(self, values: dict[str, Any]) -> None:
        changed = False
        for key, value in values.items():
            if self.data.get(key) != value:
                self.data[key] = value
                changed = True
        if changed and self.autosave:
            self.save()

    def reset(self) -> None:
        """Vuelve a los valores de fabrica sin borrar sellos ni plantillas."""
        self._data = dict(DEFAULTS)
        if self.autosave:
            self.save()

    # ------------------------------------------------------------------
    # Accesos tipados para que la interfaz no manipule cadenas sueltas
    # ------------------------------------------------------------------
    @property
    def language(self) -> str:
        value = self.get("language")
        return value if isinstance(value, str) and value in LANGUAGES else "es"

    @language.setter
    def language(self, value: str) -> None:
        self.set("language", value if isinstance(value, str) and value in LANGUAGES else "es")

    @property
    def signature_sources(self) -> SignatureSources:
        enabled = self.get("signature_apps")
        folders = self.get("signature_folders")
        apps = (frozenset(key for key in SIGNATURE_APPS if key in enabled)
                if isinstance(enabled, list) else frozenset(SIGNATURE_APPS))
        paths = tuple(dict.fromkeys(
            Path(item) for item in (folders if isinstance(folders, list) else [])
            if isinstance(item, str) and "\x00" not in item and Path(item).is_absolute()))
        return SignatureSources(apps, paths)

    @signature_sources.setter
    def signature_sources(self, sources: SignatureSources) -> None:
        self.update({"signature_apps": sorted(sources.apps),
                     "signature_folders": [str(path) for path in sources.folders]})

    @property
    def last_ink_style(self) -> InkStyle | None:
        return InkStyle.from_dict(self.get("last_ink_style"))

    @property
    def ink_favorites(self) -> tuple[InkStyle, ...]:
        values = self.get("ink_favorites")
        if not isinstance(values, list):
            return ()
        favorites: list[InkStyle] = []
        for value in values:
            style = InkStyle.from_dict(value)
            if style is not None and style not in favorites:
                favorites.append(style)
                if len(favorites) == MAX_INK_FAVORITES:
                    break
        return tuple(favorites)

    def save_ink_styles(self, current: InkStyle | None, favorites: tuple[InkStyle, ...]) -> None:
        self.update({
            "last_ink_style": asdict(current) if current else None,
            "ink_favorites": [asdict(style) for style in favorites[:MAX_INK_FAVORITES]],
        })

    @property
    def theme(self) -> str:
        value = str(self.get("theme", Theme.SYSTEM))
        return value if value in Theme.ALL else Theme.SYSTEM

    @theme.setter
    def theme(self, value: str) -> None:
        self.set("theme", value if value in Theme.ALL else Theme.SYSTEM)

    @property
    def unit(self) -> Unit:
        try:
            return Unit(str(self.get("unit", Unit.MM.value)))
        except ValueError:
            return Unit.MM

    @unit.setter
    def unit(self, value: Unit) -> None:
        self.set("unit", Unit(value).value)

    @property
    def output(self) -> OutputConfig:
        raw = self.get("output") or {}
        return OutputConfig.from_dict(raw if isinstance(raw, dict) else {})

    @output.setter
    def output(self, value: OutputConfig) -> None:
        self.set("output", value.to_dict())

    @property
    def missing_page_policy(self) -> MissingPagePolicy:
        try:
            return MissingPagePolicy(str(self.get("missing_page_policy")))
        except ValueError:
            return MissingPagePolicy.SKIP_DOCUMENT

    @missing_page_policy.setter
    def missing_page_policy(self, value: MissingPagePolicy) -> None:
        self.set("missing_page_policy", MissingPagePolicy(value).value)

    @property
    def placement_mode(self) -> BatchPlacementMode:
        try:
            return BatchPlacementMode(str(self.get("placement_mode")))
        except ValueError:
            return BatchPlacementMode.SAME_POSITION

    @placement_mode.setter
    def placement_mode(self, value: BatchPlacementMode) -> None:
        self.set("placement_mode", BatchPlacementMode(value).value)

    @property
    def include_subfolders(self) -> bool:
        return bool(self.get("include_subfolders", True))

    @include_subfolders.setter
    def include_subfolders(self, value: bool) -> None:
        self.set("include_subfolders", bool(value))

    @property
    def max_stamp_dpi(self) -> float:
        try:
            return max(float(self.get("max_stamp_dpi", 600.0)), 72.0)
        except (TypeError, ValueError):
            return 600.0

    @max_stamp_dpi.setter
    def max_stamp_dpi(self, value: float) -> None:
        self.set("max_stamp_dpi", max(float(value), 72.0))

    @property
    def show_guides(self) -> bool:
        return bool(self.get("show_guides", True))

    @show_guides.setter
    def show_guides(self, value: bool) -> None:
        self.set("show_guides", bool(value))

    @property
    def snap_to_guides(self) -> bool:
        return bool(self.get("snap_to_guides", True))

    @snap_to_guides.setter
    def snap_to_guides(self, value: bool) -> None:
        self.set("snap_to_guides", bool(value))

    @property
    def auto_updates(self) -> bool:
        return bool(self.get("auto_updates", True))

    @auto_updates.setter
    def auto_updates(self, value: bool) -> None:
        self.set("auto_updates", bool(value))

    # --- carpetas recordadas -------------------------------------------
    def remember_folder(self, key: str, folder: str | Path | None) -> None:
        """Guarda la última carpeta usada para volver a abrirla ahí."""
        if not folder:
            return
        path = Path(folder)
        target = path if path.is_dir() else path.parent
        self.set(key, str(target))

    def folder(self, key: str) -> str:
        """Última carpeta usada, o cadena vacía si ya no existe."""
        value = str(self.get(key, "") or "")
        return value if value and Path(value).is_dir() else ""
