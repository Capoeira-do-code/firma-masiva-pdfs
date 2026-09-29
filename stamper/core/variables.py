"""Variables sustituibles en textos y en nombres de archivo.

Se resuelven en el momento de procesar, no cuando se configura la plantilla:
así una plantilla guardada con "Firmado el {date}" pone la fecha del día en que
se ejecuta el lote, que es justo lo que se espera de un sello de fecha.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

# Formatos pensados para Espana: día/mes/año y reloj de 24 horas.
DATE_FORMAT = "%d/%m/%Y"
TIME_FORMAT = "%H:%M"
DATETIME_FORMAT = "%d/%m/%Y %H:%M"
DATE_COMPACT_FORMAT = "%Y-%m-%d"

_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


@dataclass(frozen=True, slots=True)
class VariableSpec:
    """Descripción de una variable, para poder listarlas en la interfaz."""

    name: str
    description: str
    example: str


VARIABLES: tuple[VariableSpec, ...] = (
    VariableSpec("date", "Fecha del proceso", "29/09/2026"),
    VariableSpec("time", "Hora del proceso", "09:41"),
    VariableSpec("datetime", "Fecha y hora", "29/09/2026 09:41"),
    VariableSpec("date_iso", "Fecha en formato año-mes-día", "2026-09-29"),
    VariableSpec("year", "Año", "2026"),
    VariableSpec("month", "Mes", "09"),
    VariableSpec("day", "Día", "29"),
    VariableSpec("filename", "Nombre del PDF sin extensión", "contrato001"),
    VariableSpec("ext", "Extensión del PDF original", "pdf"),
    VariableSpec("parent", "Carpeta que contiene el PDF", "Albaranes"),
    VariableSpec("page", "Número de la página sellada", "1"),
    VariableSpec("pages", "Total de páginas del documento", "4"),
    VariableSpec("index", "Posición del documento en el lote", "7"),
    VariableSpec("count", "Documentos del lote", "148"),
)

VARIABLE_NAMES: frozenset[str] = frozenset(spec.name for spec in VARIABLES)


@dataclass(frozen=True, slots=True)
class VariableContext:
    """Todo lo que hace falta para resolver las variables de un documento."""

    source: Path | None = None
    page_number: int = 1          # 1-based, la página que se está sellando
    page_count: int = 1
    index: int = 1                # 1-based dentro del lote
    total: int = 1
    moment: datetime | None = None

    @classmethod
    def for_preview(cls, source: Path | None = None, page_count: int = 1) -> "VariableContext":
        """Contexto de ejemplo para la previsualización del lienzo."""
        return cls(source=source, page_number=1, page_count=max(page_count, 1),
                   index=1, total=1, moment=datetime.now())

    def as_mapping(self) -> dict[str, str]:
        now = self.moment or datetime.now()
        stem = self.source.stem if self.source else "documento"
        suffix = self.source.suffix.lstrip(".").lower() if self.source else "pdf"
        parent = self.source.parent.name if self.source else ""
        return {
            "date": now.strftime(DATE_FORMAT),
            "time": now.strftime(TIME_FORMAT),
            "datetime": now.strftime(DATETIME_FORMAT),
            "date_iso": now.strftime(DATE_COMPACT_FORMAT),
            "year": now.strftime("%Y"),
            "month": now.strftime("%m"),
            "day": now.strftime("%d"),
            "filename": stem,
            "ext": suffix,
            "parent": parent,
            "page": str(self.page_number),
            "pages": str(self.page_count),
            "index": str(self.index),
            "count": str(self.total),
        }


def expand(template: str, context: VariableContext) -> str:
    """Sustituye las variables conocidas y deja intactas las desconocidas.

    Dejar ``{loquesea}`` tal cual es deliberado: si el usuario se equivoca al
    escribir una variable preferimos que lo vea en la previsualización antes de
    procesar 500 documentos, en lugar de que desaparezca sin avisar.
    """
    if not template:
        return ""
    mapping = context.as_mapping()

    def substitute(match: re.Match[str]) -> str:
        key = match.group(1)
        return mapping.get(key, match.group(0))

    return _PLACEHOLDER_RE.sub(substitute, template)


def unknown_variables(template: str) -> list[str]:
    """Variables escritas en la plantilla que no existen (para avisar en la UI)."""
    found = _PLACEHOLDER_RE.findall(template or "")
    seen: list[str] = []
    for name in found:
        if name not in VARIABLE_NAMES and name not in seen:
            seen.append(name)
    return seen
