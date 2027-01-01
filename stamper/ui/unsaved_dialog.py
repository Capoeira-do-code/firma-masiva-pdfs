"""Confirmación de cierre para las plantillas y la libreta de firmas."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QKeyEvent
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout,
                               QWidget)

from . import icons, theme
from .document_rows import PaperArt, row_label
from .i18n import tr
from .widgets import Hint, LabeledButton, SectionTitle
from .window_chrome import ToolDialog

if TYPE_CHECKING:
    from .controller import AppController


class UnsavedDialog(ToolDialog):
    """Aceptar significa que se puede continuar. Esc y cerrar siempre cancelan."""

    def __init__(self, parent: QWidget, *, controller: AppController | None = None,
                 ink: QImage | None = None) -> None:
        super().__init__(tr("Cambios sin guardar"), parent)
        self.setObjectName("UnsavedDialog")
        self._controller = controller
        self._active = ""
        if controller is None:
            message = tr("Se perderán los cambios de la firma.")
        elif controller.can_update_active_template:
            self._active = controller.template_name
            message = tr("¿Quieres guardar los cambios en esta plantilla antes de salir?")
        else:
            message = tr("Guarda la configuración como plantilla antes de salir.")
        self.setAccessibleDescription(message)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        body = QVBoxLayout()
        body.setContentsMargins(26, self.top_margin, 26, 24)
        body.setSpacing(17)
        header = QHBoxLayout()
        header.setSpacing(14)
        copy = QVBoxLayout()
        copy.setSpacing(6)
        copy.addStretch()
        title = QLabel(self.accessibleName())
        title.setFont(theme.display_font(31))
        title.setWordWrap(True)
        copy.addWidget(title)
        caption = Hint(message)
        caption.setObjectName("Prompt")
        copy.addWidget(caption)
        copy.addStretch()
        header.addLayout(copy, 1)
        header.addWidget(PaperArt("draft", ink=ink), 0, Qt.AlignVCenter)
        body.addLayout(header)

        self.name_input = QLineEdit(self)
        self.name_input.setVisible(False)
        if self._active:
            row = QFrame()
            row.setObjectName("ActiveTemplate")
            info = QHBoxLayout(row)
            info.setContentsMargins(13, 12, 13, 12)
            info.setSpacing(10)
            symbol = QLabel()
            symbol.setPixmap(icons.pixmap("template", theme.active_palette().handle,
                                          20, self.devicePixelRatioF()))
            info.addWidget(symbol)
            self.active_label = row_label(self._active, title=True)
            info.addWidget(self.active_label, 1)
            body.addWidget(row)
        elif controller is not None:
            field = QVBoxLayout()
            field.setSpacing(7)
            label = SectionTitle(tr("Nombre de la plantilla"))
            label.setWordWrap(True)
            label.setBuddy(self.name_input)
            field.addWidget(label)
            self.name_input.setAccessibleName(label.text())
            self.name_input.setText(controller.templates.unique_name(tr("Mi plantilla")))
            self.name_input.setPlaceholderText(tr("Mi plantilla"))
            self.name_input.setClearButtonEnabled(True)
            self.name_input.setMinimumHeight(40)
            field.addWidget(self.name_input)
            self.name_input.setVisible(True)
            body.addLayout(field)
        self.error = Hint(parent=self)
        self.error.setObjectName("Danger")
        self.error.hide()
        body.addWidget(self.error)
        layout.addLayout(body)

        bar = QFrame()
        bar.setObjectName("DecisionBar")
        actions = QHBoxLayout(bar)
        actions.setSpacing(9)
        actions.setContentsMargins(14, 15, 22, 15)
        self.discard_button = LabeledButton("", tr("Descartar"), danger=True)
        self.discard_button.clicked.connect(self.accept)
        self.cancel_button = LabeledButton("", tr("Cancelar"), primary=controller is None)
        self.cancel_button.clicked.connect(self.reject)
        self.save_button = LabeledButton("", tr("Guardar"), primary=True)
        self.save_button.clicked.connect(self._save)
        actions.addWidget(self.discard_button)
        actions.addStretch()
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.save_button)
        self.save_button.setVisible(controller is not None)
        layout.addWidget(bar)

        for button in (self.discard_button, self.cancel_button, self.save_button):
            button.setAutoDefault(False)
            button.setMinimumSize(94, 37)
        primary = self.cancel_button if controller is None else self.save_button
        primary.setDefault(True)
        self.name_input.textChanged.connect(self._validate)
        self.ensurePolished()
        self.setFixedWidth(max(488, actions.minimumSize().width() + 24))
        self._fit()
        if controller is not None and not self._active:
            self.name_input.setFocus()
            self.name_input.selectAll()
        else:
            primary.setFocus()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        # Al recorrer los botones con Tab, Intro respeta el foco visible.
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            focused = self.focusWidget()
            if isinstance(focused, LabeledButton):
                focused.click()
                return
        super().keyPressEvent(event)

    def _fit(self) -> None:
        layout = self.layout()
        layout.invalidate()
        self.setFixedHeight(max(layout.minimumSize().height(),
                                layout.totalHeightForWidth(self.width())))

    def _show_error(self, message: str) -> None:
        self.error.setText(message)
        self.error.setVisible(bool(message))
        self.name_input.setProperty("invalid", bool(message))
        self.name_input.style().unpolish(self.name_input)
        self.name_input.style().polish(self.name_input)
        self._fit()

    def _validate(self, text: str) -> None:
        self.save_button.setEnabled(bool(text.strip()))
        if not self.error.isHidden():
            self._show_error("")

    def _save(self) -> None:
        controller = self._controller
        name = self._active or self.name_input.text().strip()
        if controller is None or not name:
            return
        try:
            # Tampoco reemplazar otro archivo si solo cambian los acentos.
            if not self._active and controller.templates.path_for(name).exists():
                self._show_error(tr("Ya existe una plantilla con ese nombre. Elige otro."))
                self.name_input.setFocus()
                self.name_input.selectAll()
                return
            # Una plantilla activa puede quedar vacía al eliminar su última capa.
            saved = controller.save_template(name, allow_empty=True)
        except OSError:
            saved = False
        if saved:
            self.accept()
        else:
            self._show_error(tr("No se ha podido guardar la plantilla."))
