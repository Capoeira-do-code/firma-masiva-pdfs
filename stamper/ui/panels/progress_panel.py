"""Panel de progreso y resultado del lote.

Es una capa sobre la ventana, no un diálogo modal: el usuario sigue viendo su
trabajo detrás y la aplicación no queda bloqueada. Tiene dos estados, progreso y
resultado, y se pasa de uno a otro sin abrir ni cerrar ventanas.

Durante el proceso se muestra porcentaje, archivo actual, contadores, tiempo
transcurrido y una estimación de lo que queda; al terminar, el resumen y las
acciones útiles.
"""

from __future__ import annotations


from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QProgressBar,
                               QStackedWidget, QVBoxLayout, QWidget)

from ..i18n import tr
from ...core.batch import BatchProgress, BatchReport
from .. import icons, theme
from ..theme import Space
from ..widgets import Hint, LabeledButton, SectionTitle


def format_duration(seconds: float) -> str:
    """Duración en un formato corto y legible."""
    total = int(max(seconds, 0))
    if total < 60:
        return f"{total} s"
    minutes, remainder = divmod(total, 60)
    if minutes < 60:
        return f"{minutes} min {remainder:02d} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min"


class _Counter(QWidget):
    """Número grande con su etiqueta, para el resumen final."""

    def __init__(self, label: str, kind: str = "neutral",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._value = QLabel("0")
        self._value.setObjectName("BigNumber")
        self._value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label = Hint(label)
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._value)
        layout.addWidget(self._label)
        self._kind = kind
        self.refresh()

    def refresh(self) -> None:
        p = theme.active_palette()
        colour = {"success": p.success, "danger": p.danger,
                  "warning": p.warning}.get(self._kind, p.text)
        self._value.setStyleSheet(
            f"font-size: 26px; font-weight: 700; color: {colour};")

    def set_value(self, value: int) -> None:
        self._value.setText(str(value))


class ProgressPanel(QFrame):
    """Capa de progreso y resultado."""

    cancel_requested = Signal()
    close_requested = Signal()
    open_folder_requested = Signal()
    show_errors_requested = Signal()
    process_again_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ProgressBackdrop")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(Space.XL, Space.XL, Space.XL, Space.XL)
        outer.setSpacing(0)
        outer.addStretch(1)

        row = QHBoxLayout()
        row.addStretch(1)
        self._card = QFrame(self)
        self._card.setObjectName("ProgressCard")
        self._card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        card_layout = QVBoxLayout(self._card)
        card_layout.setContentsMargins(Space.XL, Space.XL, Space.XL, Space.XL)

        self._stack = QStackedWidget(self._card)
        self._stack.addWidget(self._build_progress())
        self._stack.addWidget(self._build_result())
        card_layout.addWidget(self._stack)
        row.addWidget(self._card)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(1)

        self._report: BatchReport | None = None
        self.hide()

    # ------------------------------------------------------------------
    def _build_progress(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(Space.SM)

        layout.addWidget(SectionTitle(tr("Procesando documentos")))

        self._counter_label = QLabel("0 / 0")
        self._counter_label.setObjectName("Title")
        layout.addWidget(self._counter_label)

        self._bar = QProgressBar(page)
        self._bar.setRange(0, 100)
        self._bar.setTextVisible(False)
        layout.addWidget(self._bar)

        self._current = Hint("")
        self._current.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._current)

        self._stats = Hint("")
        layout.addWidget(self._stats)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self._cancel = LabeledButton("close", tr("Cancelar"), page)
        self._cancel.setToolTip(
            tr("Se detiene después del documento actual; lo ya generado se conserva"))
        self._cancel.clicked.connect(self._on_cancel)
        buttons.addWidget(self._cancel)
        layout.addLayout(buttons)
        return page

    def _build_result(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(Space.MD)

        header = QHBoxLayout()
        header.setSpacing(Space.SM)
        self._result_icon = QLabel()
        header.addWidget(self._result_icon)
        self._result_title = QLabel()
        self._result_title.setObjectName("Title")
        header.addWidget(self._result_title)
        header.addStretch(1)
        layout.addLayout(header)

        counters = QHBoxLayout()
        counters.setSpacing(Space.XL)
        self._done_counter = _Counter(tr("Correctos"), "success", page)
        self._error_counter = _Counter(tr("Con error"), "danger", page)
        self._skipped_counter = _Counter(tr("Omitidos"), "warning", page)
        counters.addWidget(self._done_counter)
        counters.addWidget(self._error_counter)
        counters.addWidget(self._skipped_counter)
        counters.addStretch(1)
        layout.addLayout(counters)

        self._result_detail = Hint("")
        layout.addWidget(self._result_detail)

        buttons = QHBoxLayout()
        buttons.setSpacing(Space.SM)
        self._open_folder = LabeledButton("folder", tr("Abrir carpeta"), page,
                                         primary=True)
        self._open_folder.clicked.connect(self.open_folder_requested.emit)
        self._errors_button = LabeledButton("alert", tr("Ver errores"), page)
        self._errors_button.clicked.connect(self.show_errors_requested.emit)
        self._again = LabeledButton("refresh", tr("Procesar de nuevo"), page)
        self._again.clicked.connect(self.process_again_requested.emit)
        self._close = LabeledButton("close", tr("Cerrar"), page)
        self._close.clicked.connect(self.close_requested.emit)
        buttons.addWidget(self._open_folder)
        buttons.addWidget(self._errors_button)
        buttons.addWidget(self._again)
        buttons.addStretch(1)
        buttons.addWidget(self._close)
        layout.addLayout(buttons)
        return page

    # ------------------------------------------------------------------
    # Progreso
    # ------------------------------------------------------------------
    def start(self, total: int) -> None:
        self._report = None
        self._stack.setCurrentIndex(0)
        self._bar.setRange(0, 100)
        self._bar.setValue(0)
        unit = tr("documento") if total == 1 else tr("documentos")
        self._counter_label.setText(f"0 / {total} {unit}")
        self._current.setText(tr("Preparando…"))
        self._stats.setText("")
        self._cancel.setEnabled(True)
        self._cancel.setText(tr("Cancelar"))
        self.show()
        self.raise_()

    def update_progress(self, progress: BatchProgress) -> None:
        self._bar.setValue(int(progress.percent))
        unit = tr("documento") if progress.total == 1 else tr("documentos")
        self._counter_label.setText(
            f"{progress.processed} / {progress.total} {unit}"
            f"    ·    {progress.percent:.0f} %")
        if progress.current_name:
            self._current.setText(progress.current_name)

        parts = [tr("Tiempo: {0}", format_duration(progress.elapsed))]
        remaining = progress.estimated_remaining_seconds()
        if remaining is not None and progress.remaining:
            parts.append(tr("quedan unos {0}", format_duration(remaining)))
        if progress.failed:
            parts.append(tr("{0} con error", progress.failed))
        if progress.skipped:
            parts.append(tr("{0} omitidos", progress.skipped))
        self._stats.setText("    ·    ".join(parts))

    def mark_cancelling(self) -> None:
        self._cancel.setEnabled(False)
        self._cancel.setText(tr("Cancelando…"))
        self._current.setText(
            tr("Terminando el documento actual para no dejarlo a medias…"))

    def _on_cancel(self) -> None:
        self.mark_cancelling()
        self.cancel_requested.emit()

    # ------------------------------------------------------------------
    # Resultado
    # ------------------------------------------------------------------
    def show_result(self, report: BatchReport) -> None:
        self._report = report
        p = theme.active_palette()
        ratio = self.devicePixelRatioF() or 1.0

        errors = len(report.failed)
        skipped = len(report.skipped)
        done = len(report.succeeded)

        if report.cancelled:
            title, icon_name, colour = tr("Proceso cancelado"), "alert", p.warning
        elif errors:
            title, icon_name, colour = tr("Terminado con errores"), "alert", p.warning
        else:
            title, icon_name, colour = tr("Todo listo"), "check", p.success
        self._result_title.setText(title)
        self._result_icon.setPixmap(icons.pixmap(icon_name, colour, 22, ratio))

        self._done_counter.set_value(done)
        self._error_counter.set_value(errors)
        self._skipped_counter.set_value(skipped)
        self._error_counter.setVisible(errors > 0)
        self._skipped_counter.setVisible(skipped > 0)

        detail = [tr("Tiempo total: {0}", format_duration(report.elapsed))]
        if report.output_folders:
            detail.append(str(report.output_folders[0]))
        warnings = len(report.with_warnings)
        if warnings:
            detail.append(tr("{0} con avisos", warnings))
        self._result_detail.setText("\n".join(detail))

        self._errors_button.setVisible(bool(errors or warnings))
        self._open_folder.setEnabled(bool(report.output_folders))
        self._stack.setCurrentIndex(1)
        self.show()
        self.raise_()

    def report(self) -> BatchReport | None:
        return self._report

    # ------------------------------------------------------------------
    def center_in(self, parent: QWidget) -> None:
        """Cubre la ventana y centra una tarjeta opaca sobre el fondo."""
        width = min(max(int(parent.width() * 0.52), 420), 620)
        self._card.setFixedWidth(width)
        self.setGeometry(parent.rect())
