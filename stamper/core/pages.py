"""En que página se aplica un elemento.

**Cada elemento se aplica a una sola página.** Quien necesite la firma en varias
páginas añade otro elemento, que es explicito y se ve en la lista de capas. No
hay ambitos múltiples ("todas", "pares", "impares") a propósito: eran la vía
más fácil de acabar con una firma repetida en sitios donde no se quería, y en un
lote de cientos de documentos eso no se detecta hasta que ya está hecho.

La página se elige de tres formas, y las tres resuelven a una única página:

    primera          la página 1
    última           la última, sea cual sea el número de páginas
    una concreta     un número, con política para los documentos más cortos

La resolución nunca lanza excepciones: devuelve un ``PageResolution`` que dice
si hay página aplicable y, si no, por qué. Así un documento corto se marca con
un aviso y el lote sigue adelante.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

# Límite razonable para el número de página que se puede escribir a mano.
MAX_PAGE_NUMBER = 10_000


class PageScope(str, Enum):
    """Cómo se elige la página del elemento."""

    FIRST = "first"
    LAST = "last"
    SPECIFIC = "specific"

    @property
    def label(self) -> str:
        return {
            PageScope.FIRST: "Primera página",
            PageScope.LAST: "Última página",
            PageScope.SPECIFIC: "Página concreta",
        }[self]

    @property
    def short_label(self) -> str:
        """Etiqueta corta, para los botones del panel."""
        return {
            PageScope.FIRST: "Primera",
            PageScope.LAST: "Última",
            PageScope.SPECIFIC: "Concreta",
        }[self]


class MissingPagePolicy(str, Enum):
    """Qué hacer cuando el documento no llega a la página pedida.

    Solo puede ocurrir con ``PageScope.SPECIFIC``: la primera y la última
    página existen en cualquier PDF.
    """

    SKIP_DOCUMENT = "skip_document"   # no tocar el documento y avisar
    USE_LAST_PAGE = "use_last_page"   # aplicar en la última página disponible

    @property
    def label(self) -> str:
        return {
            MissingPagePolicy.SKIP_DOCUMENT: "Omitir el documento y avisar",
            MissingPagePolicy.USE_LAST_PAGE: "Usar la última página disponible",
        }[self]


@dataclass(frozen=True, slots=True)
class PageResolution:
    """Página concreta que le toca a un elemento en un documento."""

    index: int | None = None      # índice 0-based, o None si no aplica
    requested: int = 0            # número 1-based que se pidió
    substituted: bool = False     # se ha usado la última página como sustituta
    page_count: int = 0

    @property
    def ok(self) -> bool:
        return self.index is not None

    @property
    def indices(self) -> tuple[int, ...]:
        """La página como tupla: vacía o con un solo índice.

        Existe para que el motor PDF recorra las páginas aplicables con un
        bucle, sin tener que distinguir el caso de "ninguna".
        """
        return () if self.index is None else (self.index,)

    @property
    def has_warning(self) -> bool:
        return self.substituted or (self.index is None and self.page_count > 0)

    def warning_text(self) -> str | None:
        if not self.has_warning:
            return None
        unit = "página" if self.page_count == 1 else "páginas"
        base = (f"El documento tiene {self.page_count} {unit} y se ha pedido la "
                f"página {self.requested}")
        if self.substituted:
            return f"{base}. Se ha usado la última página."
        return f"{base}. Documento omitido."


@dataclass(slots=True)
class PageSelection:
    """Página en la que se estampa un elemento. Serializable."""

    scope: PageScope = PageScope.FIRST
    page_number: int = 1          # solo se usa con PageScope.SPECIFIC

    def describe(self) -> str:
        if self.scope is PageScope.SPECIFIC:
            return f"Página {self.page_number}"
        return self.scope.label

    def validate(self) -> str | None:
        """Mensaje de error si la selección no es válida."""
        if self.scope is not PageScope.SPECIFIC:
            return None
        if self.page_number < 1:
            return "Las páginas empiezan en 1."
        if self.page_number > MAX_PAGE_NUMBER:
            return f"El número de página máximo es {MAX_PAGE_NUMBER}."
        return None

    def resolve(self, page_count: int,
                policy: MissingPagePolicy = MissingPagePolicy.SKIP_DOCUMENT
                ) -> PageResolution:
        """Resuelve la página para un documento de ``page_count`` páginas."""
        if page_count <= 0:
            return PageResolution(None, 0, False, 0)

        if self.scope is PageScope.FIRST:
            return PageResolution(0, 1, False, page_count)
        if self.scope is PageScope.LAST:
            return PageResolution(page_count - 1, page_count, False, page_count)

        wanted = max(int(self.page_number), 1)
        if wanted <= page_count:
            return PageResolution(wanted - 1, wanted, False, page_count)

        # El documento es más corto de lo que pide el elemento.
        if policy is MissingPagePolicy.USE_LAST_PAGE:
            return PageResolution(page_count - 1, wanted, True, page_count)
        return PageResolution(None, wanted, False, page_count)

    def applies_to(self, page_index: int, page_count: int,
                   policy: MissingPagePolicy = MissingPagePolicy.SKIP_DOCUMENT
                   ) -> bool:
        """Si el elemento cae en esa página. Lo usa el lienzo para mostrarlo."""
        return self.resolve(page_count, policy).index == page_index

    def copy(self) -> "PageSelection":
        return PageSelection(scope=self.scope, page_number=self.page_number)

    def to_dict(self) -> dict:
        return {"scope": self.scope.value, "page_number": int(self.page_number)}

    @classmethod
    def from_dict(cls, data: dict) -> "PageSelection":
        """Lee una selección, migrando las plantillas guardadas antes.

        Las versiones anteriores permitian "todas", "pares", "impares" y una
        expresión libre. Al pasar a una sola página se traduce a lo más parecido
        en lugar de descartar la plantilla, para no dejar al usuario con presets
        que ya no cargan.
        """
        raw_scope = str(data.get("scope", PageScope.FIRST.value))
        number = data.get("page_number")
        try:
            number = max(int(number), 1) if number is not None else 1
        except (TypeError, ValueError):
            number = 1

        try:
            return cls(scope=PageScope(raw_scope), page_number=number)
        except ValueError:
            pass

        # --- migración de los ambitos retirados --------------------------
        if raw_scope in ("all", "odd"):
            # Ambos empezaban por la página 1.
            return cls(scope=PageScope.FIRST, page_number=1)
        if raw_scope == "even":
            return cls(scope=PageScope.SPECIFIC, page_number=2)
        if raw_scope == "custom":
            first = _first_page_in_expression(str(data.get("expression", "")))
            if first is None:
                return cls(scope=PageScope.LAST, page_number=1)
            return cls(scope=PageScope.SPECIFIC, page_number=first)
        return cls(scope=PageScope.FIRST, page_number=1)


def _first_page_in_expression(expression: str) -> int | None:
    """Primer número de página de una expresión antigua como ``"2-6,8"``.

    Devuelve ``None`` si la expresión se refería a la última página, que es el
    otro caso que se puede representar con el modelo nuevo.
    """
    import re

    text = (expression or "").strip().lower()
    if not text:
        return None
    if text.split(",")[0].strip() in ("ultima", "ultimas", "last", "fin",
                                      "final", "n", "-1"):
        return None
    match = re.search(r"\d+", text)
    if match is None:
        return None
    return max(int(match.group(0)), 1)
