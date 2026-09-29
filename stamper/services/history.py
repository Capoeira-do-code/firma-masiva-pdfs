"""Historial de lotes procesados.

Se guarda únicamente información del proceso: cuándo, cuántos documentos, con
qué plantilla y en qué carpeta. **Nunca se copian los documentos** ni su
contenido dentro de la aplicación, que es una de las condiciones del proyecto.

Sirve para responder a "el viernes sellé los albaranes, ¿dónde los dejé?" sin
tener que buscar por el disco.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..core.batch import BatchReport
from . import paths
from .jsonstore import read_json, write_json

# Suficiente para consultar las últimas semanas sin que el archivo crezca.
MAX_ENTRIES = 40
HISTORY_VERSION = 1


@dataclass(slots=True)
class BatchHistoryEntry:
    """Resumen de un lote."""

    timestamp: str
    total: int
    succeeded: int
    failed: int
    skipped: int
    template: str = ""
    output_folder: str = ""
    elapsed: float = 0.0
    cancelled: bool = False

    @property
    def moment(self) -> datetime | None:
        try:
            return datetime.fromisoformat(self.timestamp)
        except (TypeError, ValueError):
            return None

    def date_label(self) -> str:
        moment = self.moment
        return moment.strftime("%d/%m/%Y %H:%M") if moment else self.timestamp

    def describe(self) -> str:
        """Línea de resumen para la lista de recientes."""
        unit = "documento" if self.total == 1 else "documentos"
        parts = [f"{self.total} {unit}"]
        if self.template:
            parts.append(self.template)
        detail = f"{self.succeeded} completados"
        if self.failed:
            detail += f" / {self.failed} con error"
        if self.skipped:
            detail += f" / {self.skipped} omitidos"
        if self.cancelled:
            detail += " (cancelado)"
        parts.append(detail)
        return " · ".join(parts)

    def folder_exists(self) -> bool:
        return bool(self.output_folder) and Path(self.output_folder).is_dir()

    def to_dict(self) -> dict:
        return {
            "timestamp": self.timestamp,
            "total": self.total,
            "succeeded": self.succeeded,
            "failed": self.failed,
            "skipped": self.skipped,
            "template": self.template,
            "output_folder": self.output_folder,
            "elapsed": round(float(self.elapsed), 2),
            "cancelled": bool(self.cancelled),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "BatchHistoryEntry":
        return cls(
            timestamp=str(data.get("timestamp", "")),
            total=int(data.get("total", 0)),
            succeeded=int(data.get("succeeded", 0)),
            failed=int(data.get("failed", 0)),
            skipped=int(data.get("skipped", 0)),
            template=str(data.get("template", "")),
            output_folder=str(data.get("output_folder", "")),
            elapsed=float(data.get("elapsed", 0.0)),
            cancelled=bool(data.get("cancelled", False)),
        )

    @classmethod
    def from_report(cls, report: BatchReport, *, template: str = ""
                    ) -> "BatchHistoryEntry":
        folder = str(report.output_folders[0]) if report.output_folders else ""
        moment = report.finished_at or report.started_at or datetime.now()
        return cls(
            timestamp=moment.isoformat(timespec="seconds"),
            total=report.total,
            succeeded=len(report.succeeded),
            failed=len(report.failed),
            skipped=len(report.skipped),
            template=template,
            output_folder=folder,
            elapsed=report.elapsed,
            cancelled=report.cancelled,
        )


@dataclass(slots=True)
class BatchHistory:
    """Lista de lotes recientes, del más nuevo al más antiguo."""

    path: Path | None = None
    entries: list[BatchHistoryEntry] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.path is None:
            self.path = paths.history_file()
        self.load()

    def load(self) -> None:
        payload = read_json(self.path, default={}) or {}
        raw = payload.get("entries") if isinstance(payload, dict) else None
        self.entries = [BatchHistoryEntry.from_dict(item)
                        for item in (raw or []) if isinstance(item, dict)]
        self.entries.sort(key=lambda e: e.timestamp, reverse=True)

    def save(self) -> bool:
        paths.ensure(self.path.parent)
        return write_json(self.path, {
            "version": HISTORY_VERSION,
            "entries": [entry.to_dict() for entry in self.entries[:MAX_ENTRIES]],
        })

    def add(self, entry: BatchHistoryEntry) -> None:
        self.entries.insert(0, entry)
        del self.entries[MAX_ENTRIES:]
        self.save()

    def record(self, report: BatchReport, *, template: str = "") -> BatchHistoryEntry:
        entry = BatchHistoryEntry.from_report(report, template=template)
        self.add(entry)
        return entry

    def clear(self) -> None:
        self.entries.clear()
        self.save()

    def recent(self, limit: int = 8) -> list[BatchHistoryEntry]:
        return self.entries[:limit]
