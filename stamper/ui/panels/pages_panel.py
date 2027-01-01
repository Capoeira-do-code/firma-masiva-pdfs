"""Destino de la selección. Navegar por el PDF no cambia qué página se firma."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QSizePolicy, QSpinBox, QWidget

from ...core.pages import (MAX_PAGE_NUMBER, MissingPagePolicy, PageScope,
                           PageSelection)
from .. import theme
from ..i18n import tr
from ..widgets import Card, ChipGroup, Hint, LabeledButton, labelled


class SegmentedChoice(ChipGroup):
    """Opciones de igual ancho en una sola fila del inspector."""

    def __init__(self, options, parent: QWidget) -> None:
        super().__init__(options, parent, spacing=2, wrap_at=len(options))
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setProperty("segments", True)
        self.layout().setContentsMargins(2, 2, 2, 2)
        for column in range(len(options)):
            self.layout().setColumnStretch(column, 1)
            self._group.button(column).setFixedHeight(28)
        self.refresh_icon()

    def refresh_icon(self) -> None:
        p = theme.active_palette()
        self.setStyleSheet(f"""
            QWidget[segments="true"] {{ background: {p.surface_alt}; border-radius: 5px; }}
            QPushButton#Chip {{
                background: transparent; color: {p.text_muted}; border: 1px solid transparent;
                border-radius: 4px; padding: 2px 3px; font-size: 12px;
            }}
            QPushButton#Chip:hover {{ background: {p.border}; color: {p.text}; }}
            QSpinBox#PageNumber {{ font-size: 13px; }}
            QPushButton#Chip:checked, QSpinBox#PageNumber {{
                background: {p.surface}; color: {p.handle}; border: 1px solid {p.border};
                border-radius: 4px; padding: 2px 3px; font-weight: 600;
            }}
            QPushButton#Chip:focus, QSpinBox#PageNumber:focus {{ border-color: {p.border_strong}; }}
        """)

    def set_value(self, value: object) -> None:
        # Un ángulo intermedio del deslizador no corresponde a ningún segmento.
        if value in self._values:
            super().set_value(value)
        elif button := self._group.checkedButton():
            self._group.setExclusive(False)
            button.setChecked(False)
            self._group.setExclusive(True)


class PagesPanel(Card):
    """El destino se elige por elemento y la política se comparte en todo el lote."""

    selection_edited = Signal(str, object)
    policy_edited = Signal(object)
    view_requested = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(tr("Aplicar en página"), parent, padding=16)
        self._element_id: str | None = None
        self._loading = False
        self._page_count = self._page_index = self._shortest = 0

        self._off_page = QWidget()
        actions = QHBoxLayout(self._off_page)
        actions.setSpacing(6)
        actions.setContentsMargins(0, 0, 0, 0)
        self.view_button = LabeledButton("eye", "")
        self.view_button.clicked.connect(self._view_target)
        self.move_button = LabeledButton("arrow-right" if self.isRightToLeft() else "arrow-left",
                                         tr("Mover aquí"))
        self._off_page.setObjectName("PageActions")
        self.move_button.clicked.connect(self._move_here)
        actions.addWidget(self.view_button, 1)
        actions.addWidget(self.move_button, 1)
        self.add(self._off_page)

        self._scope = SegmentedChoice([(PageScope.FIRST, tr("Primera")),
                                       (PageScope.LAST, tr("Última")),
                                       (PageScope.SPECIFIC, tr("Otra…"))], self)
        self._scope.setObjectName("PageChoice")
        self._scope.changed.connect(self._on_scope_changed)
        for i, scope in enumerate(PageScope):
            button = self._scope._group.button(i)
            button.setToolTip(tr(scope.label))
            button.setAccessibleName(tr(scope.label))
        self.add(self._scope)

        self._number = QSpinBox(self)
        self._number.setRange(1, MAX_PAGE_NUMBER)
        self._number.setKeyboardTracking(False)
        self._number.setAccessibleName(tr("Número de página"))
        self._number.setToolTip(tr("Número de página en la que se estampará"))
        self._number.valueChanged.connect(lambda _: self._emit())
        self._number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._number.setObjectName("PageNumber")
        # Cuando se escribe un número, ocupa el lugar de «Otra…».
        self._number.setFixedHeight(self._scope._group.button(2).height())
        self._scope.layout().addWidget(self._number, 0, 2)

        self._policy = QComboBox(self)
        self._policy.addItem(tr("Omitir el elemento y avisar"), MissingPagePolicy.SKIP_DOCUMENT.value)
        self._policy.addItem(tr("Usar la última página disponible"), MissingPagePolicy.USE_LAST_PAGE.value)
        self._policy.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._policy.setToolTip(tr("Qué hacer cuando un documento del lote tiene menos páginas"))
        self._policy.currentIndexChanged.connect(self._on_policy_changed)
        self._policy_holder = labelled(tr("Si esa página no existe"), self._policy)
        self.add(self._policy_holder)
        self._hint = Hint("")
        self._hint.setObjectName("Warning")
        self.add(self._hint)
        self.set_element(None, PageSelection())

    def set_element(self, element_id: str | None, selection: PageSelection) -> None:
        self._loading = True
        try:
            self._element_id = element_id
            self.setEnabled(element_id is not None)
            self._scope.set_value(selection.scope)
            self._number.setValue(max(int(selection.page_number), 1))
            self._update_visibility()
        finally:
            self._loading = False

    def set_policy(self, policy: MissingPagePolicy) -> None:
        self._loading = True
        try:
            self._policy.setCurrentIndex(self._policy.findData(policy.value))
            self._update_visibility()
        finally:
            self._loading = False

    def set_context(self, page_index: int, page_count: int, shortest: int) -> None:
        self._page_index, self._page_count, self._shortest = page_index, page_count, shortest
        self._update_visibility()

    def current_selection(self) -> PageSelection:
        return PageSelection(scope=self._scope.value() or PageScope.FIRST,
                             page_number=self._number.value())

    def _resolution(self):
        return self.current_selection().resolve(
            self._page_count, MissingPagePolicy(self._policy.currentData()))

    def _update_visibility(self) -> None:
        specific = self._scope.value() is PageScope.SPECIFIC
        result = self._resolution()
        away = self._page_count > 0 and result.index != self._page_index
        self._off_page.setVisible(away)
        self.view_button.setVisible(result.ok)
        if result.ok:
            self.view_button.setText(tr("Ver página {0}", result.index + 1))
        self._scope._group.button(2).setVisible(not specific)
        self._number.setVisible(specific)
        missing = result.has_warning or self._number.value() > self._shortest
        self._policy_holder.setVisible(specific and missing)
        self._hint.setVisible(result.has_warning)
        if result.has_warning:
            self._hint.setText(tr("Página {0} de {1}", self._number.value(), self._page_count)
                               + "  ·  " + self._policy.currentText())

    def _view_target(self) -> None:
        result = self._resolution()
        if result.ok:
            self.view_requested.emit(result.index)

    def _move_here(self) -> None:
        if self._element_id is not None:
            number = self._page_index + 1
            scope = PageScope.SPECIFIC if number > 1 else PageScope.FIRST
            self.selection_edited.emit(self._element_id, PageSelection(scope, number))

    def _emit(self) -> None:
        if self._loading or self._element_id is None:
            return
        self._update_visibility()
        self.selection_edited.emit(self._element_id, self.current_selection())

    def _on_scope_changed(self, scope: PageScope) -> None:
        if scope is PageScope.SPECIFIC and self._number.isHidden():
            # Empezar por la página que se ve, sin saltar de nuevo a la primera.
            self._loading = True
            self._number.setValue(self._page_index + 1)
            self._loading = False
        self._emit()
        if scope is PageScope.SPECIFIC:
            self._number.setFocus()
            self._number.selectAll()

    def _on_policy_changed(self, _index: int) -> None:
        if not self._loading:
            self.policy_edited.emit(MissingPagePolicy(self._policy.currentData()))
