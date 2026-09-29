"""BatchProcessor: recorre la cola de documentos, informa y sobrevive a errores.

No sabe nada de Qt: recibe funciones de aviso y una función que consulta si hay
que cancelar. Eso permite probarlo sin interfaz y, en la aplicación, ejecutarlo
tal cual dentro de un ``QThread`` sin duplicar lógica.

Principio de funcionamiento: **un documento que falla no detiene el lote**.
Cualquier error se captura, se registra con un mensaje comprensible y se pasa al
siguiente. Al final se entrega un informe con lo que ha salido bien, lo que se
ha omitido y lo que ha fallado.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Callable, Iterable, Mapping, Sequence

from .errors import (CancelledError, NoElementsError, StamperError,
                     classify_os_error)
from .models import Element, ElementKind, ImageElement, OutputConfig
from .naming import OutputNamer, OutputPlan
from .pages import MissingPagePolicy
from .pdf_engine import PDFEngine


class ItemStatus(str, Enum):
    """Estado de un documento en la lista."""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    SKIPPED = "skipped"
    ERROR = "error"

    @property
    def label(self) -> str:
        return {
            ItemStatus.PENDING: "Pendiente",
            ItemStatus.RUNNING: "Procesando",
            ItemStatus.DONE: "Completado",
            ItemStatus.SKIPPED: "Omitido",
            ItemStatus.ERROR: "Error",
        }[self]


@dataclass(slots=True)
class ItemResult:
    """Resultado de procesar un documento."""

    source: Path
    status: ItemStatus
    destination: Path | None = None
    message: str | None = None
    warnings: list[str] = field(default_factory=list)
    pages_stamped: tuple[int, ...] = ()
    duration: float = 0.0
    error_code: str = ""

    @property
    def ok(self) -> bool:
        return self.status is ItemStatus.DONE


@dataclass(slots=True)
class BatchProgress:
    """Foto del avance, tal y como la muestra el panel de progreso."""

    processed: int = 0
    total: int = 0
    succeeded: int = 0
    failed: int = 0
    skipped: int = 0
    current_name: str = ""
    elapsed: float = 0.0

    @property
    def percent(self) -> float:
        return (self.processed / self.total * 100.0) if self.total else 0.0

    @property
    def remaining(self) -> int:
        return max(self.total - self.processed, 0)

    def estimated_remaining_seconds(self) -> float | None:
        """Tiempo restante estimado, o ``None`` si aún no hay datos fiables."""
        if self.processed < 2 or self.elapsed <= 0:
            return None
        per_item = self.elapsed / self.processed
        return per_item * self.remaining


@dataclass(slots=True)
class BatchReport:
    """Informe final del lote."""

    results: list[ItemResult] = field(default_factory=list)
    cancelled: bool = False
    started_at: datetime | None = None
    finished_at: datetime | None = None
    output_folders: list[Path] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def succeeded(self) -> list[ItemResult]:
        return [r for r in self.results if r.status is ItemStatus.DONE]

    @property
    def failed(self) -> list[ItemResult]:
        return [r for r in self.results if r.status is ItemStatus.ERROR]

    @property
    def skipped(self) -> list[ItemResult]:
        return [r for r in self.results if r.status is ItemStatus.SKIPPED]

    @property
    def with_warnings(self) -> list[ItemResult]:
        return [r for r in self.results if r.warnings]

    @property
    def elapsed(self) -> float:
        if not (self.started_at and self.finished_at):
            return 0.0
        return (self.finished_at - self.started_at).total_seconds()

    def summary(self) -> str:
        """Resumen de una línea para el panel de resultado."""
        parts = [f"{len(self.succeeded)} correctos"]
        if self.failed:
            parts.append(f"{len(self.failed)} con error")
        if self.skipped:
            parts.append(f"{len(self.skipped)} omitidos")
        text = ", ".join(parts)
        return f"{text} (cancelado)" if self.cancelled else text


ProgressCallback = Callable[[BatchProgress], None]
ItemCallback = Callable[[ItemResult], None]
CancelCheck = Callable[[], bool]
LogCallback = Callable[[ItemResult], None]


class BatchProcessor:
    """Procesa PDFs con elementos comunes o una colocación por documento."""

    def __init__(self, engine: PDFEngine, elements: Sequence[Element],
                 output: OutputConfig, *,
                 missing_page_policy: MissingPagePolicy = MissingPagePolicy.SKIP_DOCUMENT,
                 on_progress: ProgressCallback | None = None,
                 on_item: ItemCallback | None = None,
                 should_cancel: CancelCheck | None = None,
                 on_log: LogCallback | None = None,
                 elements_by_source: Mapping[Path, Sequence[Element]] | None = None
                 ) -> None:
        self.engine = engine
        self.elements = list(elements)
        self.output = output
        self.missing_page_policy = missing_page_policy
        self.on_progress = on_progress
        self.on_item = on_item
        self.should_cancel = should_cancel or (lambda: False)
        self.on_log = on_log
        self.elements_by_source = {
            Path(source): list(source_elements)
            for source, source_elements in (elements_by_source or {}).items()
        }

    def _elements_for(self, source: Path) -> list[Element]:
        return list(self.elements_by_source.get(Path(source), self.elements))

    # ------------------------------------------------------------------
    # Comprobaciones previas
    # ------------------------------------------------------------------
    def validate(self, sources: Sequence[Path]) -> list[str]:
        """Problemas que impiden empezar. Lista vacía significa "adelante".

        Se comprueba antes de arrancar para no descubrir a mitad de 500
        documentos que la carpeta de destino no existe o que falta el PNG de la
        firma.
        """
        problems: list[str] = []

        active = [e for e in self.elements if e.enabled]
        if not active and not any(
                any(element.enabled for element in elements)
                for elements in self.elements_by_source.values()):
            problems.append("No hay ningún elemento activo que aplicar.")

        for element in active:
            if isinstance(element, ImageElement):
                if not element.image_path:
                    problems.append(f"El elemento '{element.name}' no tiene imagen.")
                elif not Path(element.image_path).is_file():
                    problems.append(
                        f"No se encuentra la imagen de '{element.name}': "
                        f"{Path(element.image_path).name}")
            elif element.kind is ElementKind.TEXT and not getattr(element, "text", "").strip():
                problems.append(f"El elemento de texto '{element.name}' está vacío.")
            page_problem = element.pages.validate()
            if page_problem:
                problems.append(f"Páginas de '{element.name}': {page_problem}")

        if not sources:
            problems.append("No hay documentos en la lista.")

        folder_problem = self._check_output_folder(sources)
        if folder_problem:
            problems.append(folder_problem)

        return problems

    def _check_output_folder(self, sources: Sequence[Path]) -> str | None:
        """Comprueba que se puede escribir realmente en el destino."""
        if not sources:
            return None
        namer = OutputNamer(self.output)
        folder = namer.target_folder(Path(sources[0]))
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return (f"No se puede crear la carpeta de destino "
                    f"'{folder}': {classify_os_error(exc).user_message}")
        probe = folder / f".permiso-{int(time.time() * 1000)}.tmp"
        try:
            probe.write_bytes(b"")
        except OSError as exc:
            return (f"No se puede escribir en '{folder}': "
                    f"{classify_os_error(exc).user_message}")
        finally:
            try:
                probe.unlink(missing_ok=True)
            except OSError:
                pass
        return None

    # ------------------------------------------------------------------
    # Ejecución
    # ------------------------------------------------------------------
    def run(self, sources: Iterable[Path]) -> BatchReport:
        """Procesa todos los documentos y devuelve el informe final."""
        queue = [Path(p) for p in sources]
        active = [e for e in self.elements if e.enabled]
        if not active and not any(
                any(element.enabled for element in elements)
                for elements in self.elements_by_source.values()):
            raise NoElementsError()

        report = BatchReport(started_at=datetime.now())
        namer = OutputNamer(self.output)
        moment = report.started_at
        total = len(queue)
        progress = BatchProgress(total=total)
        start = time.monotonic()
        folders: list[Path] = []

        for position, source in enumerate(queue, start=1):
            if self.should_cancel():
                report.cancelled = True
                break

            progress.current_name = source.name
            progress.elapsed = time.monotonic() - start
            self._emit_progress(progress)

            source_active = [e for e in self._elements_for(source) if e.enabled]
            result = self._process_one(
                source, namer, position, total, moment, source_active)

            report.results.append(result)
            progress.processed += 1
            progress.elapsed = time.monotonic() - start
            if result.status is ItemStatus.DONE:
                progress.succeeded += 1
            elif result.status is ItemStatus.SKIPPED:
                progress.skipped += 1
            else:
                progress.failed += 1

            if result.destination is not None:
                folder = result.destination.parent
                if folder not in folders:
                    folders.append(folder)

            if self.on_item:
                self.on_item(result)
            if self.on_log:
                self.on_log(result)
            self._emit_progress(progress)

        report.finished_at = datetime.now()
        report.output_folders = folders
        return report

    def _process_one(self, source: Path, namer: OutputNamer, position: int,
                     total: int, moment: datetime,
                     active: Sequence[Element]) -> ItemResult:
        """Procesa un documento capturando cualquier fallo."""
        item_start = time.monotonic()
        try:
            info = self.engine.inspect(source)
            plan: OutputPlan = namer.plan(source, index=position, total=total,
                                          moment=moment, page_count=info.page_count)
            if plan.skipped:
                return ItemResult(source, ItemStatus.SKIPPED, plan.destination,
                                  plan.note, duration=time.monotonic() - item_start)

            outcome = self.engine.stamp_document(
                source, plan.destination, active,
                missing_page_policy=self.missing_page_policy,
                optimize=self.output.optimize,
                index=position, total=total, moment=moment)

            warnings = list(outcome.warnings)
            if info.modification_restricted:
                warnings.append(
                    "El documento original declara restricciones de modificación; "
                    "la copia sellada no las conserva.")

            if outcome.skipped:
                message = ("Ninguna página del documento coincide con la selección."
                           if not warnings else " ".join(warnings))
                return ItemResult(source, ItemStatus.SKIPPED, None, message,
                                  warnings=warnings,
                                  duration=time.monotonic() - item_start)

            if plan.note:
                warnings.append(plan.note)

            return ItemResult(source, ItemStatus.DONE, plan.destination,
                              plan.note, warnings=warnings,
                              pages_stamped=outcome.pages_stamped,
                              duration=time.monotonic() - item_start)

        except CancelledError:
            raise
        except StamperError as exc:
            return ItemResult(source, ItemStatus.ERROR, None, exc.user_message,
                              duration=time.monotonic() - item_start,
                              error_code=exc.code)
        except OSError as exc:
            error = classify_os_error(exc, path=str(source))
            return ItemResult(source, ItemStatus.ERROR, None, error.user_message,
                              duration=time.monotonic() - item_start,
                              error_code=error.code)
        except Exception as exc:                  # red de seguridad del lote
            # Un fallo inesperado en un documento no puede tumbar el proceso:
            # se anota con el tipo de excepción para el registro y se continua.
            return ItemResult(source, ItemStatus.ERROR, None,
                              f"Error inesperado: {type(exc).__name__}: {exc}",
                              duration=time.monotonic() - item_start,
                              error_code="unexpected")

    def _emit_progress(self, progress: BatchProgress) -> None:
        if self.on_progress:
            # Se envía una copia: el consumidor puede estar en otro hilo y no
            # debe ver el objeto mutando bajo sus pies.
            self.on_progress(BatchProgress(
                processed=progress.processed, total=progress.total,
                succeeded=progress.succeeded, failed=progress.failed,
                skipped=progress.skipped, current_name=progress.current_name,
                elapsed=progress.elapsed))
