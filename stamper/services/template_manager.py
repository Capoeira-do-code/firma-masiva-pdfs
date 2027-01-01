"""Plantillas (presets): la pieza que hace rápido el trabajo diario.

Cada plantilla es un archivo JSON independiente dentro de la carpeta de
configuración. Un archivo por plantilla en lugar de un único índice permite
copiarlas, enviarlas a un compañero y respaldarlas sueltas, y evita que un
JSON corrupto se lleve por delante todas las demás.

Las plantillas referencian los sellos por identificador y también guardan la
ruta de la imagen, de modo que una plantilla importada de otro equipo puede
resolver el sello por identificador si existe o volver a crearlo desde la ruta.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..core.models import ImageElement, Template
from . import paths
from .jsonstore import read_json, write_json

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify(name: str) -> str:
    """Nombre de archivo estable a partir del nombre visible de la plantilla.

    Se quitan los acentos antes de filtrar porque macOS y Windows normalizan el
    Unicode de forma distinta: sin esto, "Facturación" podría generar dos
    archivos diferentes según el equipo en el que se guarde.
    """
    lowered = (name or "").strip().lower()
    decomposed = unicodedata.normalize("NFKD", lowered)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    slug = _SLUG_RE.sub("-", ascii_only).strip("-")
    if slug:
        return slug
    # Un nombre sin caracteres latinos también debe tener una ruta predecible.
    return "plantilla-" + hashlib.sha256(decomposed.encode("utf-8")).hexdigest()[:16]


@dataclass(slots=True)
class TemplateEntry:
    """Plantilla junto con el archivo del que salió."""

    template: Template
    path: Path

    @property
    def name(self) -> str:
        return self.template.name


class TemplateManager:
    """Listado, guardado, borrado, importación y exportación de plantillas."""

    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder or paths.templates_dir()

    # ------------------------------------------------------------------
    def list(self) -> list[TemplateEntry]:
        """Plantillas disponibles, ordenadas por nombre."""
        if not self.folder.is_dir():
            return []
        entries: list[TemplateEntry] = []
        for path in sorted(self.folder.glob("*.json")):
            payload = read_json(path)
            if not isinstance(payload, dict):
                continue
            try:
                template = Template.from_dict(payload)
            except (TypeError, ValueError, KeyError):
                continue
            if not template.name:
                template.name = path.stem
            entries.append(TemplateEntry(template, path))
        entries.sort(key=lambda e: e.name.lower())
        return entries

    def names(self) -> list[str]:
        return [entry.name for entry in self.list()]

    def _resolve(self, name: str) -> tuple[Template | None, Path]:
        """Las plantillas antiguas pueden tener un nombre de archivo aleatorio."""
        lowered = (name or "").strip().lower()
        for entry in self.list():
            if entry.name.lower() == lowered:
                return entry.template, entry.path
        return None, self.folder / f"{slugify(name)}.json"

    def get(self, name: str) -> Template | None:
        return self._resolve(name)[0]

    def path_for(self, name: str) -> Path:
        return self._resolve(name)[1]

    def exists(self, name: str) -> bool:
        return self.get(name) is not None

    def unique_name(self, wanted: str) -> str:
        base = (wanted or "Plantilla").strip() or "Plantilla"
        if not self.exists(base):
            return base
        for number in range(2, 1000):
            candidate = f"{base} {number}"
            if not self.exists(candidate):
                return candidate
        return f"{base} {uuid.uuid4().hex[:4]}"

    # ------------------------------------------------------------------
    def save(self, template: Template, *, name: str | None = None) -> TemplateEntry | None:
        """Guarda (o sobrescribe) una plantilla y devuelve su entrada."""
        stored = template.copy()
        if name:
            stored.name = name.strip() or stored.name
        stored.name = stored.name.strip() or "Sin título"
        now = datetime.now().isoformat(timespec="seconds")
        existing, target = self._resolve(stored.name)
        if existing:
            stored.name = existing.name
        stored.created_at = (existing.created_at if existing and existing.created_at
                             else stored.created_at or now)
        stored.updated_at = now

        paths.ensure(self.folder)
        if write_json(target, stored.to_dict()):
            return TemplateEntry(stored, target)
        return None

    def delete(self, name: str) -> bool:
        lowered = (name or "").strip().lower()
        for entry in self.list():
            if entry.name.lower() == lowered:
                try:
                    entry.path.unlink(missing_ok=True)
                    return True
                except OSError:
                    return False
        return False

    def rename(self, old_name: str, new_name: str) -> TemplateEntry | None:
        template = self.get(old_name)
        if template is None:
            return None
        cleaned = (new_name or "").strip()
        if not cleaned or cleaned.lower() == old_name.strip().lower():
            return TemplateEntry(template, self.path_for(old_name))
        template.name = self.unique_name(cleaned)
        entry = self.save(template)
        if entry is not None:
            self.delete(old_name)
        return entry

    def duplicate(self, name: str) -> TemplateEntry | None:
        template = self.get(name)
        if template is None:
            return None
        copy = template.copy(new_ids=True)
        copy.name = self.unique_name(f"{template.name} copia")
        copy.created_at = ""
        return self.save(copy)

    # ------------------------------------------------------------------
    # Importación y exportación
    # ------------------------------------------------------------------
    def export(self, name: str, destination: Path) -> bool:
        """Escribe una plantilla en una ruta elegida por el usuario."""
        template = self.get(name)
        if template is None:
            return False
        return write_json(Path(destination), template.to_dict())

    def import_file(self, source: Path, *, rename_on_clash: bool = True
                    ) -> TemplateEntry | None:
        """Lee una plantilla de un archivo externo y la incorpora."""
        payload = read_json(Path(source))
        if not isinstance(payload, dict):
            return None
        try:
            template = Template.from_dict(payload)
        except (TypeError, ValueError, KeyError):
            return None
        if not template.name:
            template.name = Path(source).stem
        if rename_on_clash and self.exists(template.name):
            template.name = self.unique_name(template.name)
        template.created_at = ""
        return self.save(template)

    # ------------------------------------------------------------------
    def relink_images(self, template: Template,
                      resolver) -> list[str]:
        """Reconecta los sellos de una plantilla con la biblioteca local.

        ``resolver`` recibe ``(stamp_id, image_path)`` y devuelve la ruta válida
        o ``None``. Sirve para que una plantilla traída de otro equipo siga
        siendo utilizable: si el identificador no está en la biblioteca local se
        intenta con la ruta, y si tampoco existe se avisa en lugar de fallar en
        silencio a mitad de un lote.
        """
        problems: list[str] = []
        for element in template.elements:
            if not isinstance(element, ImageElement):
                continue
            resolved = resolver(element.stamp_id, element.image_path)
            if resolved:
                element.image_path = str(resolved)
            else:
                problems.append(element.name)
        return problems
