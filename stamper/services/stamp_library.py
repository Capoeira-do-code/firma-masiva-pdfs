"""Biblioteca de sellos y firmas.

Las imágenes se **copian** a la carpeta de datos de la aplicación en lugar de
guardar solo la ruta. Así la biblioteca sigue funcionando cuando el usuario
mueve, renombra o borra el archivo original, que es lo que acaba pasando siempre
con un PNG suelto en Descargas.

Cada sello recuerda su tamaño habitual, su opacidad, si se le quita el fondo
blanco y la última posición en la que se uso, de modo que volver a colocarlo no
obliga a repetir los ajustes.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from ..core.errors import ImageLoadError
from ..core.images import (SUPPORTED_SUFFIXES, image_fingerprint, inspect_image,
                           is_supported_image)
from ..core.models import Placement, WhiteRemoval
from ..core.units import mm_to_pt
from . import paths
from .jsonstore import read_json, write_json

if TYPE_CHECKING:
    from .signature_import import Signature

LIBRARY_VERSION = 1
_MAX_INK_BYTES = 32 * 1024 * 1024


@dataclass(slots=True)
class Stamp:
    """Una entrada de la biblioteca."""

    id: str
    name: str
    filename: str                       # nombre dentro de la carpeta de sellos
    original_name: str = ""             # nombre del archivo que importo el usuario
    width_pt: float = mm_to_pt(45.0)    # tamaño habitual
    opacity: float = 1.0
    white_removal: WhiteRemoval = field(default_factory=WhiteRemoval)
    last_placement: dict | None = None
    pixel_width: int = 0
    pixel_height: int = 0
    created_at: str = ""
    used_at: str = ""
    ink_id: str = ""                    # dibujo local, independiente del PNG

    @property
    def editable(self) -> bool:
        return bool(re.fullmatch(r"[a-f0-9]{12}", self.ink_id))

    @property
    def aspect(self) -> float:
        if self.pixel_height:
            return self.pixel_width / self.pixel_height
        return 1.0

    def path(self) -> Path:
        return paths.stamps_dir() / self.filename

    def exists(self) -> bool:
        return self.path().is_file()

    def describe(self) -> str:
        from ..core.units import pt_to_mm
        parts = [f"{pt_to_mm(self.width_pt):.0f} mm"]
        if self.opacity < 1.0:
            parts.append(f"{self.opacity * 100:.0f}%")
        if self.white_removal.enabled:
            parts.append("sin fondo")
        return " · ".join(parts)

    def placement(self) -> Placement | None:
        """Última colocación utilizada, si se guardó alguna."""
        if not self.last_placement:
            return None
        try:
            return Placement.from_dict(self.last_placement)
        except (TypeError, ValueError):
            return None

    def copy(self) -> "Stamp":
        return replace(self, white_removal=self.white_removal.copy(),
                       last_placement=dict(self.last_placement) if self.last_placement else None)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "filename": self.filename,
            "original_name": self.original_name,
            "width_pt": round(float(self.width_pt), 3),
            "opacity": round(float(self.opacity), 4),
            "white_removal": self.white_removal.to_dict(),
            "last_placement": self.last_placement,
            "pixel_width": int(self.pixel_width),
            "pixel_height": int(self.pixel_height),
            "created_at": self.created_at,
            "used_at": self.used_at,
            **({"ink_id": self.ink_id} if self.editable else {}),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Stamp":
        placement = data.get("last_placement")
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex[:12]),
            name=str(data.get("name", "Sello")),
            filename=str(data.get("filename", "")),
            original_name=str(data.get("original_name", "")),
            width_pt=float(data.get("width_pt", mm_to_pt(45.0))),
            opacity=float(data.get("opacity", 1.0)),
            white_removal=WhiteRemoval.from_dict(data.get("white_removal", {})),
            last_placement=placement if isinstance(placement, dict) else None,
            pixel_width=int(data.get("pixel_width", 0)),
            pixel_height=int(data.get("pixel_height", 0)),
            created_at=str(data.get("created_at", "")),
            used_at=str(data.get("used_at", "")),
            ink_id=str(data.get("ink_id", "")),
        )


class StampLibrary:
    """Alta, baja y modificación de sellos, con persistencia en JSON."""

    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder or paths.stamps_dir()
        self.index_file = self.folder / "biblioteca.json"
        self._stamps: list[Stamp] = []
        self.load()

    # ------------------------------------------------------------------
    def load(self) -> None:
        payload = read_json(self.index_file, default={}) or {}
        raw = payload.get("stamps") if isinstance(payload, dict) else None
        self._stamps = []
        for entry in raw or []:
            if not isinstance(entry, dict):
                continue
            stamp = Stamp.from_dict(entry)
            # Se descartan las entradas cuyo archivo ha desaparecido: mostrar un
            # sello que no se puede dibujar solo genera confusión.
            if stamp.filename and (self.folder / stamp.filename).is_file():
                if stamp.editable and not self._ink_path(stamp).is_file():
                    stamp.ink_id = ""
                self._stamps.append(stamp)

    def save(self) -> bool:
        paths.ensure(self.folder)
        return write_json(self.index_file, {
            "version": LIBRARY_VERSION,
            "stamps": [s.to_dict() for s in self._stamps],
        })

    # ------------------------------------------------------------------
    @property
    def stamps(self) -> list[Stamp]:
        return list(self._stamps)

    def __len__(self) -> int:
        return len(self._stamps)

    def __iter__(self):
        return iter(self._stamps)

    def get(self, stamp_id: str) -> Stamp | None:
        return next((s for s in self._stamps if s.id == stamp_id), None)

    def by_name(self, name: str) -> Stamp | None:
        lowered = name.strip().lower()
        return next((s for s in self._stamps if s.name.lower() == lowered), None)

    def unique_name(self, wanted: str) -> str:
        """Nombre libre, añadiendo un número si ya existe."""
        base = (wanted or "Sello").strip() or "Sello"
        if not self.by_name(base):
            return base
        for number in range(2, 1000):
            candidate = f"{base} {number}"
            if not self.by_name(candidate):
                return candidate
        return f"{base} {uuid.uuid4().hex[:4]}"

    # ------------------------------------------------------------------
    def add_file(self, source: str | os.PathLike[str], *,
                 name: str | None = None) -> Stamp:
        """Copia una imagen a la biblioteca y devuelve el sello creado."""
        path = Path(source)
        if not path.is_file():
            raise ImageLoadError(f"No se encuentra la imagen: {path.name}")
        if not is_supported_image(path):
            formats = ", ".join(sorted(s.lstrip(".").upper() for s in SUPPORTED_SUFFIXES))
            raise ImageLoadError(
                f"'{path.name}' no es un formato de imagen admitido. "
                f"Se admiten: {formats}.")

        info = inspect_image(path)          # valida que se puede decodificar
        paths.ensure(self.folder)
        fingerprint = image_fingerprint(path)
        stored_name = f"{fingerprint}{path.suffix.lower()}"
        destination = self.folder / stored_name
        if not destination.exists():
            try:
                shutil.copy2(path, destination)
            except OSError as exc:
                raise ImageLoadError(
                    f"No se ha podido copiar '{path.name}' a la biblioteca.",
                    detail=str(exc)) from exc

        # Si esa misma imagen ya estaba, se reutiliza en lugar de duplicarla.
        existing = next((s for s in self._stamps if s.filename == stored_name), None)
        if existing is not None and name is None:
            return existing

        stamp = Stamp(
            id=uuid.uuid4().hex[:12],
            name=self.unique_name(name or path.stem),
            filename=stored_name,
            original_name=path.name,
            pixel_width=info.width,
            pixel_height=info.height,
            created_at=datetime.now().isoformat(timespec="seconds"),
        )
        self._stamps.append(stamp)
        self.save()
        return stamp

    def import_signatures(self, selected: list[tuple[str, Signature]]) -> list[str]:
        """Copia solo las imágenes marcadas y guarda el índice una única vez."""
        return [s.id for s in self._store_signatures(selected)]

    def _ink_path(self, stamp: Stamp) -> Path:
        if not stamp.editable:
            raise ValueError("Identificador de tinta no válido")
        return self.folder / f"{stamp.ink_id}.ink.json"

    def load_ink(self, stamp_id: str) -> dict | None:
        """Cargar solo al editar. El PNG sigue disponible si falla el dibujo."""
        stamp = self.get(stamp_id)
        if not stamp or not stamp.editable:
            return None
        path = self._ink_path(stamp)
        try:
            if path.stat().st_size > _MAX_INK_BYTES:
                return None
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            return None
        return data if isinstance(data, dict) else None

    def add_drawing(self, name: str, image: Signature, *, ink: dict | None = None,
                    source: Stamp | None = None) -> Stamp:
        """Una edición crea otra entrada, incluso si el PNG no ha cambiado."""
        if source is None and (self.folder / image.filename).is_file():
            for existing in self._stamps:
                if (existing.filename == image.filename and
                        existing.editable == (ink is not None) and
                        self.load_ink(existing.id) == ink):
                    return existing
        return self._store_signatures([(name, image)], drawing=True, ink=ink, source=source)[0]

    def _store_signatures(self, selected: list[tuple[str, Signature]], *,
                          drawing: bool = False, ink: dict | None = None,
                          source: Stamp | None = None) -> list[Stamp]:
        self.folder.mkdir(parents=True, exist_ok=True)
        existing = {s.filename for s in self._stamps}
        start = len(self._stamps)
        created: list[Path] = []
        try:
            for name, image in selected:
                if not drawing and image.filename in existing:
                    continue
                dest = self.folder / image.filename
                if not dest.exists():
                    with dest.open("xb") as handle:
                        created.append(dest)
                        handle.write(image.png)
                stamp = Stamp(
                    id=uuid.uuid4().hex[:12], name=self.unique_name(name),
                    filename=image.filename, original_name=image.source.name,
                    pixel_width=image.width, pixel_height=image.height,
                    created_at=datetime.now().isoformat(timespec="seconds"),
                )
                if source is not None:
                    stamp.width_pt = source.width_pt
                    stamp.opacity = source.opacity
                    stamp.white_removal = source.white_removal.copy()
                if ink is not None:
                    stamp.ink_id = stamp.id
                    drawing_path = self._ink_path(stamp)
                    if drawing_path.exists() or not write_json(drawing_path, ink):
                        raise OSError(drawing_path.name)
                    created.append(drawing_path)
                    if drawing_path.stat().st_size > _MAX_INK_BYTES:
                        raise OSError(drawing_path.name)
                self._stamps.append(stamp)
                existing.add(image.filename)
            if len(self._stamps) > start and not self.save():
                raise OSError("biblioteca.json")
        except (OSError, ValueError, TypeError):
            del self._stamps[start:]
            for dest in created:
                dest.unlink(missing_ok=True)
            raise
        return self._stamps[start:]

    def add_bytes(self, data: bytes, *, name: str = "Sello pegado",
                  suffix: str = ".png") -> Stamp:
        """Crea un sello a partir de bytes (por ejemplo, del portapapeles)."""
        if not data:
            raise ImageLoadError("El portapapeles no contiene ninguna imagen.")
        paths.ensure(self.folder)
        temp = self.folder / f".pegado-{uuid.uuid4().hex[:8]}{suffix}"
        try:
            temp.write_bytes(data)
            stamp = self.add_file(temp, name=name)
        finally:
            temp.unlink(missing_ok=True)
        # El archivo temporal no es un nombre que le diga nada al usuario.
        stamp.original_name = f"{stamp.name}{suffix}"
        self.save()
        return stamp

    # ------------------------------------------------------------------
    def rename(self, stamp_id: str, new_name: str) -> Stamp | None:
        stamp = self.get(stamp_id)
        if stamp is None:
            return None
        cleaned = (new_name or "").strip()
        if not cleaned or cleaned == stamp.name:
            return stamp
        other = self.by_name(cleaned)
        stamp.name = cleaned if other is None or other.id == stamp_id else self.unique_name(cleaned)
        self.save()
        return stamp

    def duplicate(self, stamp_id: str) -> Stamp | None:
        original = self.get(stamp_id)
        if original is None:
            return None
        copy = original.copy()
        copy.id = uuid.uuid4().hex[:12]
        copy.name = self.unique_name(f"{original.name} copia")
        copy.created_at = datetime.now().isoformat(timespec="seconds")
        self._stamps.insert(self._stamps.index(original) + 1, copy)
        if not self.save():
            self._stamps.remove(copy)
            return None
        return copy

    def remove(self, stamp_id: str) -> bool:
        """Quita el sello de la biblioteca y borra su archivo si nadie más lo usa."""
        stamp = self.get(stamp_id)
        if stamp is None:
            return False
        position = self._stamps.index(stamp)
        self._stamps.pop(position)
        if not self.save():
            self._stamps.insert(position, stamp)
            return False
        unused = []
        if not any(s.filename == stamp.filename for s in self._stamps):
            unused.append(self.folder / stamp.filename)
        if stamp.editable and not any(s.ink_id == stamp.ink_id for s in self._stamps):
            unused.append(self._ink_path(stamp))
        for path in unused:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass            # el índice ya está limpio; el archivo sobra
        return True

    def update(self, stamp: Stamp) -> None:
        """Guarda los cambios hechos sobre un sello existente."""
        for position, existing in enumerate(self._stamps):
            if existing.id == stamp.id:
                self._stamps[position] = stamp
                self.save()
                return

    def remember_use(self, stamp_id: str, placement: Placement | None = None,
                     *, width_pt: float | None = None,
                     opacity: float | None = None,
                     white_removal: WhiteRemoval | None = None) -> None:
        """Anota como se ha usado el sello para proponerlo igual la próxima vez."""
        stamp = self.get(stamp_id)
        if stamp is None:
            return
        stamp.used_at = datetime.now().isoformat(timespec="seconds")
        if placement is not None:
            stamp.last_placement = placement.to_dict()
        if width_pt is not None:
            stamp.width_pt = float(width_pt)
        if opacity is not None:
            stamp.opacity = float(opacity)
        if white_removal is not None:
            stamp.white_removal = white_removal.copy()
        self.save()

    def reorder(self, ordered_ids: list[str]) -> None:
        """Reordena la biblioteca según la lista de identificadores recibida."""
        position = {sid: index for index, sid in enumerate(ordered_ids)}
        self._stamps.sort(key=lambda s: position.get(s.id, len(position)))
        self.save()

    def most_recent(self) -> Stamp | None:
        """Sello usado más recientemente, para preseleccionarlo al arrancar."""
        used = [s for s in self._stamps if s.used_at]
        if used:
            return max(used, key=lambda s: s.used_at)
        return self._stamps[0] if self._stamps else None
