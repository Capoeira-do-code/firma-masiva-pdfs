"""Panel de página: en que página se estampa el elemento activo.

Un elemento va en **una** página. Si hace falta la firma en varias, se añade
otro elemento, que queda a la vista en la lista de capas. Aquí solo se elige
cual: la primera, la última o un número concreto.

La política para documentos más cortos de lo pedido solo aparece cuando se elige
una página concreta, porque es el único caso en el que puede faltar: la primera
y la última existen en cualquier PDF.
"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QSpinBox, QWidget

from ..i18n import tr
from ...core.pages import (MAX_PAGE_NUMBER, MissingPagePolicy, PageScope,
                           PageSelection)
from ..widgets import Card, ChipGroup, Hint, labelled


class PagesPanel(Card):
    """Página del elemento activo."""

    selection_edited = Signal(str, object)         # id de elemento, PageSelection
    policy_edited = Signal(object)                 # MissingPagePolicy

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(tr("Página"), parent)
        self._element_id: str | None = None
        self._loading = False
        self._page_count = 0

        self._scope = ChipGroup([(scope, tr(scope.short_label)) for scope in PageScope],
                                self)
        self._scope.changed.connect(self._on_scope_changed)
        self._scope.setToolTip(
            tr("Cada elemento se aplica a una sola página.\nPara firmar en varias páginas, añade otro elemento."))
        self.add(self._scope)

        self._number = QSpinBox(self)
        self._number.setRange(1, MAX_PAGE_NUMBER)
        self._number.setValue(1)
        self._number.setKeyboardTracking(False)
        self._number.setToolTip(tr("Número de página en la que se estampará"))
        self._number.valueChanged.connect(lambda _: self._emit())
        self._number_holder = labelled(tr("Número de página"), self._number)
        self.add(self._number_holder)

        self._policy = QComboBox(self)
        for policy in MissingPagePolicy:
            self._policy.addItem(tr(policy.label), policy.value)
        self._policy.setToolTip(
            tr("Qué hacer cuando un documento del lote tiene menos páginas"))
        self._policy.currentIndexChanged.connect(self._on_policy_changed)
        self._policy_holder = labelled(tr("Si el documento es más corto"), self._policy)
        self.add(self._policy_holder)

        self._hint = Hint("")
        self.add(self._hint)

        self.set_element(None, PageSelection())

    # ------------------------------------------------------------------
    def set_element(self, element_id: str | None, selection: PageSelection) -> None:
        self._loading = True
        try:
            self._element_id = element_id
            self.setEnabled(element_id is not None)
            self._scope.set_value(selection.scope)
            self._number.setValue(max(int(selection.page_number), 1))
            self._update_visibility(selection.scope)
        finally:
            self._loading = False

    def set_policy(self, policy: MissingPagePolicy) -> None:
        self._loading = True
        try:
            index = self._policy.findData(policy.value)
            if index >= 0:
                self._policy.setCurrentIndex(index)
        finally:
            self._loading = False

    def set_page_count(self, page_count: int) -> None:
        """Número de páginas del documento visible, para el texto de ayuda."""
        self._page_count = max(int(page_count), 0)
        self._update_hint(self._scope.value() or PageScope.FIRST)

    def current_selection(self) -> PageSelection:
        return PageSelection(scope=self._scope.value() or PageScope.FIRST,
                             page_number=self._number.value())

    # ------------------------------------------------------------------
    def _update_visibility(self, scope: PageScope) -> None:
        specific = scope is PageScope.SPECIFIC
        self._number_holder.setVisible(specific)
        self._policy_holder.setVisible(specific)
        self._update_hint(scope)

    def _update_hint(self, scope: PageScope) -> None:
        if scope is PageScope.FIRST:
            self._hint.setText(tr("Se estampará en la página 1 de cada documento."))
            return
        if scope is PageScope.LAST:
            if self._page_count:
                self._hint.setText(
                    tr("Se estampará en la última página de cada documento (la {0} en el que estás viendo).", self._page_count))
            else:
                self._hint.setText(
                    tr("Se estampará en la última página de cada documento."))
            return
        number = self._number.value()
        if self._page_count and number > self._page_count:
            self._hint.setText(
                tr("El documento que estás viendo solo tiene {0} páginas: se aplicará la opción anterior.", self._page_count))
        else:
            self._hint.setText(
                tr("Se estampará en la página {0} de cada documento.", number))

    def _emit(self) -> None:
        if self._loading or self._element_id is None:
            return
        selection = self.current_selection()
        self._update_hint(selection.scope)
        self.selection_edited.emit(self._element_id, selection)

    def _on_scope_changed(self, scope: PageScope) -> None:
        self._update_visibility(scope)
        if scope is PageScope.SPECIFIC:
            self._number.setFocus()
            self._number.selectAll()
        self._emit()

    def _on_policy_changed(self, _index: int) -> None:
        if self._loading:
            return
        policy = self._policy.currentData()
        if policy is not None:
            self.policy_edited.emit(MissingPagePolicy(policy))
