"""Decide el nombre y la ruta de cada PDF resultante.

Una sola regla domina todo este módulo: **el original no se sobrescribe
jamás**. Ni por descuido de plantilla, ni eligiendo "misma carpeta", ni con la
política de sobrescritura activada. Si el destino coincide con el origen se
lanza un error y ese documento se marca como fallido, pero el archivo de
entrada queda intacto.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .errors import OutputExistsError, WouldOverwriteSourceError
from .models import ConflictPolicy, OutputConfig, OutputMode
from .variables import VariableContext, expand

# Caracteres que Windows prohibe y que en macOS causan problemas al compartir.
_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

# Nombres reservados por Windows para dispositivos: un archivo "CON.pdf" no se
# puede crear ni siquiera con extensión.
_RESERVED_STEMS = {
    "con", "prn", "aux", "nul",
    *{f"com{n}" for n in range(1, 10)},
    *{f"lpt{n}" for n in range(1, 10)},
}

# A partir de aquí Windows necesita el prefijo de ruta larga.
_WINDOWS_PATH_LIMIT = 255
MAX_STEM_LENGTH = 150


def sanitize_filename(name: str, *, fallback: str = "documento") -> str:
    """Convierte cualquier texto en un nombre de archivo válido y portable."""
    cleaned = _INVALID_CHARS.sub("_", name or "")
    cleaned = cleaned.replace("\n", " ").replace("\r", " ").strip()
    # Windows no admite puntos ni espacios al final del nombre.
    cleaned = cleaned.rstrip(". ")
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    if len(cleaned) > MAX_STEM_LENGTH:
        cleaned = cleaned[:MAX_STEM_LENGTH].rstrip(". ")
    # Un nombre que solo tiene separadores (por ejemplo "///" convertido en
    # "___") no identifica nada: es mejor el nombre de reserva.
    if not cleaned or not any(char.isalnum() for char in cleaned):
        return fallback
    if cleaned.lower() in _RESERVED_STEMS:
        return f"{cleaned}_"
    return cleaned


def long_path(path: Path) -> str:
    """Ruta lista para el sistema, con prefijo de ruta larga si hace falta.

    En Windows las APIs clasicas cortan en 260 caracteres salvo que se use el
    prefijo ``\\\\?\\``. Sin esto, una carpeta de destino profunda hace fallar
    todo el lote sin motivo aparente.
    """
    text = str(path)
    if sys.platform != "win32" or len(text) < _WINDOWS_PATH_LIMIT:
        return text
    if text.startswith("\\\\?\\"):
        return text
    absolute = os.path.abspath(text)
    if absolute.startswith("\\\\"):
        return "\\\\?\\UNC\\" + absolute.lstrip("\\")
    return "\\\\?\\" + absolute


def same_file(first: Path, second: Path) -> bool:
    """Compara rutas teniendo en cuenta que Windows ignora mayusculas."""
    try:
        left = first.resolve()
    except OSError:
        left = first.absolute()
    try:
        right = second.resolve()
    except OSError:
        right = second.absolute()
    return os.path.normcase(str(left)) == os.path.normcase(str(right))


@dataclass(slots=True)
class OutputPlan:
    """Destino calculado para un documento concreto."""

    destination: Path
    skipped: bool = False              # ya existía y la política es omitir
    overwrites: bool = False           # se va a sustituir un archivo existente
    renamed: bool = False              # se ha añadido (1), (2)...
    note: str | None = None

    @property
    def ok(self) -> bool:
        return not self.skipped


@dataclass(slots=True)
class OutputNamer:
    """Aplica la configuración de salida a cada documento del lote."""

    config: OutputConfig
    # Nombres ya asignados en este lote. Evita que dos documentos distintos
    # acaben escribiendo en el mismo archivo cuando la plantilla no incluye
    # {filename} (por ejemplo "sellado_{date}").
    reserved: set[str] = field(default_factory=set)

    def reset(self) -> None:
        self.reserved.clear()

    # ------------------------------------------------------------------
    def target_folder(self, source: Path) -> Path:
        """Carpeta donde se escribirá el resultado."""
        if self.config.mode is OutputMode.SAME_FOLDER or not self.config.folder.strip():
            folder = source.parent
        else:
            folder = Path(self.config.folder)
        subfolder = self.config.subfolder.strip()
        if subfolder:
            folder = folder / sanitize_filename(subfolder, fallback="Firmados")
        return folder

    def build_stem(self, source: Path, *, index: int = 1, total: int = 1,
                   moment: datetime | None = None, page_count: int = 1) -> str:
        """Nombre (sin extensión) que resulta de aplicar la plantilla."""
        template = self.config.filename_template.strip() or "{filename}"
        context = VariableContext(source=source, page_number=1,
                                  page_count=page_count, index=index,
                                  total=total, moment=moment or datetime.now())
        expanded = expand(template, context)
        # Si el usuario escribió la extensión en la plantilla, se quita para no
        # acabar con "documento.pdf.pdf".
        if expanded.lower().endswith(".pdf"):
            expanded = expanded[:-4]
        return sanitize_filename(expanded, fallback=source.stem or "documento")

    def plan(self, source: Path, *, index: int = 1, total: int = 1,
             moment: datetime | None = None, page_count: int = 1) -> OutputPlan:
        """Calcula el destino definitivo y reserva el nombre para el lote."""
        src = Path(source)
        folder = self.target_folder(src)
        stem = self.build_stem(src, index=index, total=total, moment=moment,
                               page_count=page_count)
        candidate = folder / f"{stem}.pdf"

        # Barrera principal: nunca escribir sobre el archivo de entrada.
        if same_file(candidate, src):
            raise WouldOverwriteSourceError()

        key = os.path.normcase(str(candidate))
        collides_in_batch = key in self.reserved

        if self.config.conflict is ConflictPolicy.OVERWRITE and not collides_in_batch:
            existed = candidate.exists()
            self.reserved.add(key)
            return OutputPlan(candidate, overwrites=existed,
                              note="Se ha sustituido el archivo existente." if existed else None)

        if self.config.conflict is ConflictPolicy.SKIP and not collides_in_batch:
            if candidate.exists():
                return OutputPlan(candidate, skipped=True,
                                  note="Ya existía un archivo con ese nombre.")
            self.reserved.add(key)
            return OutputPlan(candidate)

        # Política por defecto (y salida forzosa cuando hay choque dentro del
        # lote): buscar el primer " (n)" libre.
        if not candidate.exists() and not collides_in_batch:
            self.reserved.add(key)
            return OutputPlan(candidate)

        for number in range(1, 10000):
            alternative = folder / f"{stem} ({number}).pdf"
            if same_file(alternative, src):
                continue
            alt_key = os.path.normcase(str(alternative))
            if alternative.exists() or alt_key in self.reserved:
                continue
            self.reserved.add(alt_key)
            note = (f"Ya existía '{candidate.name}'; se ha guardado como "
                    f"'{alternative.name}'.")
            return OutputPlan(alternative, renamed=True, note=note)

        raise OutputExistsError(
            f"Hay demasiados archivos llamados '{stem}' en la carpeta de destino.")

    # ------------------------------------------------------------------
    def preview(self, source: Path, *, moment: datetime | None = None) -> Path:
        """Nombre de ejemplo para mostrarlo en la interfaz, sin reservar nada.

        No comprueba colisiones en disco a propósito: es un rótulo informativo y
        no debe tocar el sistema de archivos mientras el usuario escribe.
        """
        src = Path(source)
        stem = self.build_stem(src, moment=moment)
        return self.target_folder(src) / f"{stem}.pdf"
