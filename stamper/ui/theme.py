"""Tema visual: paleta, tipografía y hoja de estilos.

Todo el aspecto sale de un diccionario de colores y de una plantilla QSS, de
forma que cambiar entre claro y oscuro es recalcular la hoja y aplicarla. No hay
colores escritos a mano repartidos por los widgets.

El tema "sistema" sigue de verdad al sistema operativo: Qt 6.5 expone el esquema
de color elegido por el usuario y avisa cuando cambia, así que la aplicación se
adapta al instante sin reiniciar.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

from ..services.settings_store import Theme


@dataclass(frozen=True, slots=True)
class Palette:
    """Colores del tema. Los nombres describen la función, no el color."""

    name: str
    dark: bool

    window: str            # fondo de la ventana
    surface: str           # tarjetas y paneles
    surface_alt: str       # filas alternas, campos
    elevated: str          # menús y elementos flotantes
    border: str            # bordes discretos
    border_strong: str     # bordes de campos con foco

    text: str              # texto principal
    text_muted: str        # texto secundario
    text_faint: str        # texto terciario, pistas

    accent: str            # color de marca, acciones principales
    accent_hover: str
    accent_pressed: str
    accent_text: str       # texto sobre el acento
    accent_soft: str       # fondo suave del acento (selección)

    success: str
    warning: str
    danger: str

    canvas: str            # fondo del visor, alrededor de la hoja
    page_shadow: str
    guide: str             # guías inteligentes
    handle: str            # tiradores de tamaño
    selection: str         # contorno del elemento seleccionado


LIGHT = Palette(
    name="light", dark=False,
    window="#F4F6FB", surface="#FFFFFF", surface_alt="#F3F5FA",
    elevated="#FFFFFF", border="#DFE4EE", border_strong="#BAC4D7",
    text="#1C243D", text_muted="#515E77", text_faint="#66728B",
    accent="#5146D9", accent_hover="#4338CA", accent_pressed="#3730A3",
    accent_text="#FFFFFF", accent_soft="#EFEEFF",
    success="#15803D", warning="#B45309", danger="#DC2626",
    canvas="#E7EBF4", page_shadow="#00000024",
    guide="#F0308A", handle="#4F46E5", selection="#4F46E5",
)

DARK = Palette(
    name="dark", dark=True,
    window="#15151A", surface="#1C1C22", surface_alt="#23232B",
    elevated="#26262E", border="#2F2F39", border_strong="#464654",
    text="#F2F2F5", text_muted="#C5C6D7", text_faint="#A4A7BC",
    accent="#6259DD", accent_hover="#7068E6", accent_pressed="#4F46E5",
    accent_text="#FFFFFF", accent_soft="#2A2A45",
    success="#4ADE80", warning="#FBBF24", danger="#F87171",
    canvas="#0E0E12", page_shadow="#00000066",
    guide="#FF52A0", handle="#8B8DF8", selection="#8B8DF8",
)


# ---------------------------------------------------------------------------
# Escala de espaciado y radios, para que los paneles no inventen números
# ---------------------------------------------------------------------------
class Space:
    XS = 4
    SM = 8
    MD = 12
    LG = 16
    XL = 20
    XXL = 28


class Radius:
    SM = 6
    MD = 8
    LG = 12
    PILL = 999


# ---------------------------------------------------------------------------
def system_prefers_dark() -> bool:
    """Si el sistema operativo está en modo oscuro."""
    app = QApplication.instance()
    if app is None:
        return False
    try:
        return app.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except AttributeError:      # Qt anterior a 6.5
        window = app.palette().color(QPalette.ColorRole.Window)
        return window.lightness() < 128


def resolve_palette(theme: str) -> Palette:
    """Paleta efectiva a partir del ajuste elegido por el usuario."""
    if theme == Theme.DARK:
        return DARK
    if theme == Theme.LIGHT:
        return LIGHT
    return DARK if system_prefers_dark() else LIGHT


def ui_font() -> QFont:
    """Tipografía de interfaz del sistema, con un tamaño legible.

    El valor por defecto de Qt en Windows (9 pt) queda pequeño en pantallas
    grandes; en macOS 13 pt es lo que usan las aplicaciones nativas.
    """
    if sys.platform == "win32":
        font = QFont("Segoe UI Variable Text")
        if not font.exactMatch():
            font = QFont("Segoe UI")
        font.setPointSizeF(10.0)
    elif sys.platform == "darwin":
        font = QFont(".AppleSystemUIFont")
        font.setPointSizeF(13.0)
    else:
        font = QFont()
        font.setPointSizeF(10.5)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return font


def mono_font() -> QFont:
    """Tipografía monoespaciada para el registro y las rutas."""
    for family in ("Cascadia Mono", "Consolas", "SF Mono", "Menlo",
                   "DejaVu Sans Mono"):
        font = QFont(family)
        if font.exactMatch():
            font.setPointSizeF(9.5)
            return font
    font = QFont()
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPointSizeF(9.5)
    return font


def qcolor(value: str) -> QColor:
    return QColor(value)


def with_alpha(value: str, alpha: float) -> QColor:
    color = QColor(value)
    color.setAlphaF(max(min(alpha, 1.0), 0.0))
    return color


# ---------------------------------------------------------------------------
# Hoja de estilos
# ---------------------------------------------------------------------------
def _indicator_url(p: Palette, name: str) -> str:
    """Ruta del SVG de la marca de verificación, para usarla desde el QSS.

    El QSS solo acepta ``url()`` con archivos, no datos en línea, así que la
    marca se escribe una vez en la carpeta de cache. Si no se puede escribir se
    devuelve cadena vacía y la casilla se queda con el relleno de color, que
    sigue distinguiéndose perfectamente.
    """
    from ..services import paths
    try:
        folder = paths.ensure(paths.cache_dir())
        target = folder / f"{name}-{p.name}.svg"
        source = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" '
            f'fill="none" stroke="{p.accent_text}" stroke-width="2.4" '
            'stroke-linecap="round" stroke-linejoin="round">'
            '<polyline points="3.2 8.4 6.4 11.6 12.8 4.8"/></svg>'
        )
        if name != "check":
            from .icons import svg_source
            source = svg_source(name, p.text_muted, stroke_width=2.4)
        if not target.exists() or target.read_text(encoding="utf-8") != source:
            target.write_text(source, encoding="utf-8")
        return target.as_posix()
    except OSError:
        return ""


def build_stylesheet(p: Palette) -> str:
    """Genera el QSS completo a partir de la paleta."""
    up = _indicator_url(p, "chevron-up")
    down = _indicator_url(p, "chevron-down")
    check_url = _indicator_url(p, "check")
    check_image = f"image: url({check_url});" if check_url else ""
    return f"""
/* ---------- base ---------- */
QWidget {{
    color: {p.text};
    background: transparent;
}}
QMainWindow, QDialog {{
    background: {p.window};
}}
QToolTip {{
    background: {p.elevated};
    color: {p.text};
    border: 1px solid {p.border};
    border-radius: {Radius.SM}px;
    padding: 6px 9px;
}}

/* ---------- tarjetas ---------- */
QFrame#Card {{
    background: {p.surface};
    border: 1px solid {p.border};
    border-radius: {Radius.LG}px;
}}
QFrame#Sidebar {{
    background: {p.surface};
    border: none;
    border-right: 1px solid {p.border};
}}
QFrame#Inspector {{
    background: {p.window};
    border: none;
    border-left: 1px solid {p.border};
}}
QFrame#Header {{
    background: {p.surface};
    border: none;
    border-bottom: 1px solid {p.border};
}}
QFrame#Footer {{
    background: {p.surface};
    border: none;
    border-top: 1px solid {p.border};
}}
QFrame#Separator {{
    background: {p.border};
    border: none;
    max-height: 1px;
}}
QFrame#CanvasToolbar {{
    background: {p.surface};
    border: none;
    border-bottom: 1px solid {p.border};
}}
QFrame#StatusStrip {{
    background: {p.surface};
    border: none;
    border-top: 1px solid {p.border};
}}

/* ---------- textos ---------- */
QLabel#SectionTitle {{
    color: {p.text_muted};
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.8px;
}}
QLabel#Title {{
    color: {p.text};
    font-size: 15px;
    font-weight: 600;
}}
QLabel#Subtitle {{
    color: {p.text_muted};
    font-size: 12px;
}}
QLabel#Hint {{
    color: {p.text_muted};
    font-size: 12px;
}}
QLabel#FieldLabel {{
    color: {p.text_muted};
    font-size: 11px;
}}
QLabel#Danger {{ color: {p.danger}; font-size: 11px; }}
QLabel#Warning {{ color: {p.warning}; font-size: 11px; }}
QLabel#Success {{ color: {p.success}; font-size: 11px; }}
QLabel#BigNumber {{ font-size: 26px; font-weight: 700; color: {p.text}; }}

/* ---------- botones ---------- */
QPushButton {{
    background: {p.surface_alt};
    color: {p.text};
    border: 1px solid {p.border};
    border-radius: {Radius.MD}px;
    padding: 8px 11px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton:hover {{ background: {p.elevated}; border-color: {p.border_strong}; }}
QPushButton:pressed {{ background: {p.border}; }}
QPushButton:disabled {{ color: {p.text_faint}; background: {p.surface_alt}; border-color: {p.border}; }}

QPushButton#Primary {{
    background: {p.accent};
    color: {p.accent_text};
    border: 1px solid {p.accent};
    font-weight: 600;
    padding: 10px 20px;
    font-size: 13px;
}}
QPushButton#Primary:hover {{ background: {p.accent_hover}; border-color: {p.accent_hover}; }}
QPushButton#Primary:pressed {{ background: {p.accent_pressed}; }}
QPushButton#Primary:disabled {{
    background: {p.surface_alt}; color: {p.text_faint}; border-color: {p.border};
}}

QPushButton#Ghost {{
    background: transparent;
    border: 1px solid transparent;
    color: {p.text_muted};
    padding: 6px 10px;
}}
QPushButton#Ghost:hover {{ background: {p.surface_alt}; color: {p.text}; }}
QPushButton#Ghost:pressed {{ background: {p.border}; }}
QPushButton#Ghost:checked {{ background: {p.accent_soft}; color: {p.accent}; }}

QPushButton#Danger {{ color: {p.danger}; }}
QPushButton#Danger:hover {{ background: {p.danger}; color: #FFFFFF; border-color: {p.danger}; }}

QPushButton#IconButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: {Radius.MD}px;
    padding: 6px;
}}
QPushButton#IconButton:hover {{ background: {p.surface_alt}; }}
QPushButton#IconButton:pressed {{ background: {p.border}; }}
QPushButton#IconButton:checked {{ background: {p.accent_soft}; }}

QPushButton#Chip {{
    background: {p.surface_alt};
    border: 1px solid {p.border};
    border-radius: {Radius.SM}px;
    padding: 5px 8px;
    font-size: 11px;
    color: {p.text_muted};
}}
QPushButton#Chip:checked {{
    background: {p.accent_soft}; color: {p.accent}; border-color: {p.accent};
    font-weight: 600;
}}
QPushButton#Chip:hover {{ border-color: {p.border_strong}; }}

/* ---------- campos ---------- */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {p.surface_alt};
    color: {p.text};
    border: 1px solid {p.border};
    border-radius: {Radius.SM}px;
    padding: 6px 9px;
    font-size: 12px;
    selection-background-color: {p.accent};
    selection-color: {p.accent_text};
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus,
QPlainTextEdit:focus, QTextEdit:focus {{
    border-color: {p.accent};
    background: {p.surface};
}}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{
    color: {p.text_faint};
}}
QLineEdit[invalid="true"], QPlainTextEdit[invalid="true"] {{ border-color: {p.danger}; }}

QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    width: 15px;
    background: transparent;
    border: none;
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url("{up}"); width: 12px; height: 12px;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url("{down}"); width: 12px; height: 12px;
}}

QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox::down-arrow {{
    image: url("{down}"); width: 14px; height: 14px;
}}
QComboBox QAbstractItemView {{
    background: {p.elevated};
    color: {p.text};
    border: 1px solid {p.border};
    border-radius: {Radius.MD}px;
    padding: 4px;
    outline: none;
    selection-background-color: {p.accent_soft};
    selection-color: {p.text};
}}

/* ---------- casillas ---------- */
QCheckBox, QRadioButton {{ font-size: 12px; spacing: 8px; color: {p.text}; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; }}
QCheckBox::indicator {{
    border: 1px solid {p.border_strong};
    border-radius: 4px;
    background: {p.surface_alt};
}}
QCheckBox::indicator:checked {{
    background: {p.accent};
    border-color: {p.accent};
    {check_image}
}}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {p.accent}; }}
QRadioButton::indicator {{
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    background: {p.surface_alt};
}}
QRadioButton::indicator:checked {{
    background: {p.accent};
    border: 4px solid {p.surface};
    outline: 1px solid {p.accent};
}}

/* ---------- deslizadores ---------- */
QSlider::groove:horizontal {{
    height: 4px; background: {p.border}; border-radius: 2px;
}}
QSlider::sub-page:horizontal {{ background: {p.accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    width: 14px; height: 14px; margin: -6px 0;
    background: {p.surface}; border: 2px solid {p.accent}; border-radius: 8px;
}}
QSlider::handle:horizontal:hover {{ background: {p.accent_soft}; }}

/* ---------- listas y tablas ---------- */
QListView, QTreeView, QTableView, QListWidget {{
    background: transparent;
    border: none;
    outline: none;
    font-size: 12px;
}}
QListView::item, QListWidget::item {{
    border-radius: {Radius.MD}px;
    padding: 2px;
    margin: 1px 0;
}}
QListView::item:hover, QListWidget::item:hover {{ background: {p.surface_alt}; }}
QListView::item:selected, QListWidget::item:selected {{
    background: {p.accent_soft};
    color: {p.text};
}}
/* Casillas de las filas de la lista de elementos: mismo aspecto que el resto. */
QListView::indicator, QListWidget::indicator {{
    width: 15px;
    height: 15px;
    border: 1px solid {p.border_strong};
    border-radius: 4px;
    background: {p.surface_alt};
    margin-right: 4px;
}}
QListView::indicator:checked, QListWidget::indicator:checked {{
    background: {p.accent};
    border-color: {p.accent};
    {check_image}
}}
QListView::indicator:hover, QListWidget::indicator:hover {{
    border-color: {p.accent};
}}
QHeaderView::section {{
    background: transparent;
    color: {p.text_muted};
    border: none;
    border-bottom: 1px solid {p.border};
    padding: 5px 8px;
    font-size: 10px;
    font-weight: 700;
}}
QTableView {{ gridline-color: transparent; }}
QTableView::item {{ padding: 4px 8px; }}
QTableView::item:selected {{ background: {p.accent_soft}; color: {p.text}; }}

/* ---------- barras de desplazamiento ---------- */
QScrollBar:vertical {{
    background: transparent; width: 10px; margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {p.border_strong}; border-radius: 5px; min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{ background: {p.text_faint}; }}
QScrollBar:horizontal {{
    background: transparent; height: 10px; margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: {p.border_strong}; border-radius: 5px; min-width: 28px;
}}
QScrollBar::handle:horizontal:hover {{ background: {p.text_faint}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollArea {{ background: transparent; border: none; }}

/* ---------- progreso ---------- */
QProgressBar {{
    background: {p.surface_alt};
    border: none;
    border-radius: {Radius.SM}px;
    height: 8px;
    text-align: center;
    color: transparent;
}}
QProgressBar::chunk {{ background: {p.accent}; border-radius: {Radius.SM}px; }}

/* ---------- pestañas ---------- */
QTabWidget::pane {{ border: none; }}
QTabBar {{ qproperty-drawBase: 0; }}
QTabBar::tab {{
    background: transparent;
    color: {p.text_muted};
    border: none;
    border-bottom: 2px solid transparent;
    padding: 8px 14px;
    font-size: 12px;
    font-weight: 500;
}}
QTabBar::tab:hover {{ color: {p.text}; }}
QTabBar::tab:selected {{ color: {p.accent}; border-bottom-color: {p.accent}; }}

/* ---------- divisor ---------- */
QSplitter::handle {{ background: {p.border}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QSplitter::handle:hover {{ background: {p.accent}; }}

/* ---------- menús ---------- */
QMenu {{
    background-color: {p.elevated};
    color: {p.text};
    border: 1px solid {p.border};
    border-radius: {Radius.MD}px;
    padding: 5px;
}}
QMenu::item {{
    background-color: transparent;
    color: {p.text};
    padding: 7px 26px 7px 12px;
    border-radius: {Radius.SM}px;
    font-size: 12px;
}}
QMenu::item:selected {{ background: {p.accent_soft}; color: {p.text}; }}
QMenu::item:disabled {{ color: {p.text_faint}; }}
QMenu::separator {{ height: 1px; background: {p.border}; margin: 5px 8px; }}

/* ---------- zonas especiales ---------- */
QGraphicsView#PageView {{
    background: {p.canvas};
    border: none;
}}
QLabel#HeroTitle {{ font-size: 23px; font-weight: 700; }}
QLabel#Step {{
    background: {p.accent_soft}; color: {p.handle};
    border-radius: 7px; padding: 6px 10px; font-size: 12px; font-weight: 600;
}}
QLabel#Count {{
    background: {p.accent_soft}; color: {p.handle};
    border-radius: 9px; font-size: 12px; font-weight: 600; padding: 2px 7px;
}}
QPushButton#Tutorial {{ color: {p.handle}; background: {p.accent_soft}; border: none; }}
QPushButton#Tutorial:hover {{ border: 1px solid {p.handle}; }}
QPushButton#Tutorial::menu-indicator {{ width: 0; }}
QPushButton:focus, QComboBox:focus {{ border: 1px solid {p.handle}; }}
QWidget#DropZone {{
    background: {p.surface};
    border: 1px dashed {p.border_strong};
    border-radius: {Radius.LG}px;
}}
QWidget#DropZone:hover, QWidget#DropZone[active="true"] {{
    border-color: {p.accent};
    background: {p.accent_soft};
}}
QFrame#ProgressBackdrop {{
    background: rgba(10, 14, 24, 145);
    border: none;
}}
QFrame#ProgressCard {{
    background: {p.elevated};
    border: 2px solid {p.border_strong};
    border-radius: {Radius.LG}px;
}}
QFrame#Toast {{
    background: {p.elevated};
    border: 1px solid {p.border};
    border-radius: {Radius.MD}px;
}}
"""


# Paleta en uso. Los widgets la consultan para colorear iconos y dibujos
# propios, que el QSS no alcanza.
_ACTIVE: Palette = LIGHT


def active_palette() -> Palette:
    """Paleta aplicada actualmente."""
    return _ACTIVE


def apply_theme(app: QApplication, theme: str) -> Palette:
    """Aplica el tema a toda la aplicación y devuelve la paleta en uso."""
    global _ACTIVE
    palette = resolve_palette(theme)
    _ACTIVE = palette

    # Se ajusta también la QPalette porque algunos widgets nativos (diálogos de
    # archivo, tooltips del sistema) no leen el QSS.
    qp = QPalette()
    qp.setColor(QPalette.ColorRole.Window, qcolor(palette.window))
    qp.setColor(QPalette.ColorRole.WindowText, qcolor(palette.text))
    qp.setColor(QPalette.ColorRole.Base, qcolor(palette.surface_alt))
    qp.setColor(QPalette.ColorRole.AlternateBase, qcolor(palette.surface))
    qp.setColor(QPalette.ColorRole.Text, qcolor(palette.text))
    qp.setColor(QPalette.ColorRole.Button, qcolor(palette.surface_alt))
    qp.setColor(QPalette.ColorRole.ButtonText, qcolor(palette.text))
    qp.setColor(QPalette.ColorRole.Highlight, qcolor(palette.accent))
    qp.setColor(QPalette.ColorRole.HighlightedText, qcolor(palette.accent_text))
    qp.setColor(QPalette.ColorRole.ToolTipBase, qcolor(palette.elevated))
    qp.setColor(QPalette.ColorRole.ToolTipText, qcolor(palette.text))
    qp.setColor(QPalette.ColorRole.PlaceholderText, qcolor(palette.text_faint))
    qp.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text,
                qcolor(palette.text_faint))
    qp.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText,
                qcolor(palette.text_faint))
    app.setPalette(qp)
    app.setStyleSheet(build_stylesheet(palette))
    return palette
