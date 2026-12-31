"""Comandos de deshacer y rehacer.

En lugar de un comando distinto por cada propiedad (mover, redimensionar, girar,
cambiar opacidad, editar el texto...), se guarda una **instantánea serializada**
del elemento antes y después. Deshacer es volver a poner la instantánea anterior.

La ventaja no es solo escribir menos código: es que resulta imposible que un
comando olvide restaurar un campo, que es el error típico de los comandos
específicos y el que hace que deshacer deje el documento en un estado raro.
"""

from __future__ import annotations

from typing import Protocol, Sequence

from PySide6.QtGui import QUndoCommand

from .i18n import tr
from ..core.models import Element, element_from_dict


class ElementHost(Protocol):
    """Lo que un comando necesita del controlador."""

    def replace_element(self, element: Element) -> None: ...
    def insert_element(self, element: Element, index: int) -> None: ...
    def take_element(self, element_id: str) -> tuple[Element, int] | None: ...
    def reorder_elements(self, ordered_ids: Sequence[str]) -> None: ...
    def element_order(self) -> list[str]: ...
    def focus_element(self, element_id: str | None) -> None: ...


class ElementSnapshotCommand(QUndoCommand):
    """Cambio de propiedades de un elemento, guardado como instantánea."""

    def __init__(self, host: ElementHost, before: Element, after: Element,
                 text: str) -> None:
        super().__init__(text)
        self._host = host
        self._element_id = after.id
        self._before = before.to_dict()
        self._after = after.to_dict()
        self._first_redo = True

    def redo(self) -> None:
        # La primera llamada la hace Qt al apilar el comando, cuando el cambio ya
        # está aplicado en el modelo; repetirlo es inofensivo y mantiene el
        # código con un solo camino.
        self._host.replace_element(element_from_dict(self._after))
        self._host.focus_element(self._element_id)
        self._first_redo = False

    def undo(self) -> None:
        self._host.replace_element(element_from_dict(self._before))
        self._host.focus_element(self._element_id)

    def id(self) -> int:
        return 0x5731

    def mergeWith(self, other: QUndoCommand) -> bool:      # noqa: N802
        """Fusiona cambios seguidos sobre el mismo elemento y la misma acción.

        Evita que teclear una fecha letra a letra genere veinte pasos de
        deshacer.
        """
        if not isinstance(other, ElementSnapshotCommand):
            return False
        if other._element_id != self._element_id or other.text() != self.text():
            return False
        self._after = other._after
        return True


class AddElementCommand(QUndoCommand):
    """Añadir un elemento."""

    def __init__(self, host: ElementHost, element: Element,
                 index: int | None = None, text: str = "") -> None:
        super().__init__(text or tr("Añadir {0}", element.name))
        self._host = host
        self._data = element.to_dict()
        self._index = index
        self._element_id = element.id

    def redo(self) -> None:
        element = element_from_dict(self._data)
        index = self._index if self._index is not None else -1
        self._host.insert_element(element, index)
        self._host.focus_element(self._element_id)

    def undo(self) -> None:
        taken = self._host.take_element(self._element_id)
        if taken is not None:
            self._index = taken[1]
        self._host.focus_element(None)


class RemoveElementCommand(QUndoCommand):
    """Eliminar un elemento."""

    def __init__(self, host: ElementHost, element: Element, text: str = "") -> None:
        super().__init__(text or tr("Eliminar {0}", element.name))
        self._host = host
        self._data = element.to_dict()
        self._element_id = element.id
        self._index: int | None = None

    def redo(self) -> None:
        taken = self._host.take_element(self._element_id)
        if taken is not None:
            self._index = taken[1]
        self._host.focus_element(None)

    def undo(self) -> None:
        element = element_from_dict(self._data)
        self._host.insert_element(element,
                                  self._index if self._index is not None else -1)
        self._host.focus_element(self._element_id)


class ReorderElementsCommand(QUndoCommand):
    """Cambiar el orden de las capas."""

    def __init__(self, host: ElementHost, before: Sequence[str],
                 after: Sequence[str]) -> None:
        super().__init__(tr("Cambiar el orden de las capas"))
        self._host = host
        self._before = list(before)
        self._after = list(after)

    def redo(self) -> None:
        self._host.reorder_elements(self._after)

    def undo(self) -> None:
        self._host.reorder_elements(self._before)


class ReplaceAllCommand(QUndoCommand):
    """Sustituir todos los elementos de golpe (al cargar una plantilla)."""

    def __init__(self, host: ElementHost, before: Sequence[Element],
                 after: Sequence[Element], text: str) -> None:
        super().__init__(text)
        self._host = host
        self._before = [e.to_dict() for e in before]
        self._after = [e.to_dict() for e in after]

    def _apply(self, payload: list[dict]) -> None:
        for element_id in list(self._host.element_order()):
            self._host.take_element(element_id)
        for data in payload:
            self._host.insert_element(element_from_dict(data), -1)
        order = self._host.element_order()
        self._host.focus_element(order[-1] if order else None)

    def redo(self) -> None:
        self._apply(self._after)

    def undo(self) -> None:
        self._apply(self._before)
