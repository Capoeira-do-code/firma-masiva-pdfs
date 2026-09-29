"""Registro de actividad.

Discreto por diseño: escribe en un archivo y no interrumpe nunca al usuario. Se
consulta desde Configuración cuando algo no ha salido como se esperaba, y se
puede exportar para enviarlo.

Formato de una línea por evento, legible sin herramientas:

    2026-09-29 09:41:23  OK       contrato001.pdf -> contrato001_firmado.pdf (pag. 1)
    2026-09-29 09:41:24  ERROR    contrato002.pdf  El PDF está protegido con contraseña.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from threading import RLock

from ..core.batch import BatchReport, ItemResult, ItemStatus
from . import paths

# Al superar este tamaño se rota el archivo. Un lote de 1000 documentos genera
# unas 100 KB, así que 2 MB guardan bastante historia sin crecer sin control.
MAX_BYTES = 2 * 1024 * 1024
TIMESTAMP = "%Y-%m-%d %H:%M:%S"

_STATUS_TAG = {
    ItemStatus.DONE: "OK",
    ItemStatus.SKIPPED: "OMITIDO",
    ItemStatus.ERROR: "ERROR",
    ItemStatus.PENDING: "PENDIENTE",
    ItemStatus.RUNNING: "EN CURSO",
}


class ActivityLog:
    """Escritor de registro seguro entre hilos y tolerante a fallos.

    Si el registro no se puede escribir (disco lleno, carpeta sin permisos) se
    desactiva en silencio: perder el registro es aceptable, impedir que el
    usuario selle sus documentos no lo es.
    """

    def __init__(self, path: Path | None = None, *, enabled: bool = True) -> None:
        self.path = path or paths.log_file()
        self.enabled = enabled
        self._lock = RLock()
        self._broken = False

    # ------------------------------------------------------------------
    def _write(self, line: str) -> None:
        if not self.enabled or self._broken:
            return
        with self._lock:
            try:
                paths.ensure(self.path.parent)
                self._rotate_if_needed()
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(line.rstrip("\n") + "\n")
            except OSError:
                self._broken = True

    def _rotate_if_needed(self) -> None:
        try:
            if self.path.exists() and self.path.stat().st_size > MAX_BYTES:
                previous = self.path.with_suffix(self.path.suffix + ".1")
                previous.unlink(missing_ok=True)
                os.replace(self.path, previous)
        except OSError:
            pass

    @staticmethod
    def _stamp() -> str:
        return datetime.now().strftime(TIMESTAMP)

    # ------------------------------------------------------------------
    # Eventos
    # ------------------------------------------------------------------
    def info(self, message: str) -> None:
        self._write(f"{self._stamp()}  INFO     {message}")

    def warning(self, message: str) -> None:
        self._write(f"{self._stamp()}  AVISO    {message}")

    def error(self, message: str) -> None:
        self._write(f"{self._stamp()}  ERROR    {message}")

    def batch_started(self, total: int, *, template: str = "",
                      destination: str = "") -> None:
        unit = "documento" if total == 1 else "documentos"
        detail = [f"Inicio de lote: {total} {unit}"]
        if template:
            detail.append(f"plantilla '{template}'")
        if destination:
            detail.append(f"destino {destination}")
        self.info(" | ".join(detail))

    def item(self, result: ItemResult) -> None:
        """Una línea por documento procesado."""
        tag = _STATUS_TAG.get(result.status, "?")
        parts = [f"{self._stamp()}  {tag:<8} {result.source.name}"]
        if result.destination is not None:
            parts.append(f"-> {result.destination.name}")
        if result.pages_stamped:
            pages = ", ".join(str(p) for p in result.pages_stamped)
            label = "pag." if len(result.pages_stamped) == 1 else "pags."
            parts.append(f"({label} {pages})")
        if result.message:
            parts.append(f" {result.message}")
        self._write(" ".join(parts))
        for warning in result.warnings:
            self._write(f"{self._stamp()}  AVISO    {result.source.name}: {warning}")

    def batch_finished(self, report: BatchReport) -> None:
        self.info(f"Fin de lote: {report.summary()} en {report.elapsed:.1f} s")
        self._write("")     # línea en blanco para separar lotes

    # ------------------------------------------------------------------
    # Consulta y exportación
    # ------------------------------------------------------------------
    def read(self, max_lines: int = 3000) -> str:
        """Últimas líneas del registro, para la ventana "Ver registro"."""
        try:
            with self.path.open("r", encoding="utf-8", errors="replace") as handle:
                lines = handle.readlines()
        except OSError:
            return "Todavía no hay nada registrado."
        if not lines:
            return "Todavía no hay nada registrado."
        return "".join(lines[-max_lines:])

    def size(self) -> int:
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    def export(self, destination: Path) -> bool:
        """Copia el registro a la ruta elegida por el usuario."""
        try:
            destination = Path(destination)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(self.read(max_lines=100_000), encoding="utf-8")
            return True
        except OSError:
            return False

    def clear(self) -> bool:
        with self._lock:
            try:
                self.path.unlink(missing_ok=True)
                self._broken = False
                return True
            except OSError:
                return False
