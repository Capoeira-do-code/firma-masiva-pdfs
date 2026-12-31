"""Iconos vectoriales generados en memoria.

Los iconos se definen como trazados SVG dentro del propio código y se
rasterizan al color y al tamaño que toque. Tiene tres ventajas prácticas: el
repositorio no lleva binarios, se adaptan solos al tema claro u oscuro, y en
pantallas Retina se dibujan a la resolución real sin verse borrosos.
"""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

# Huella medida en las opciones nativas del Dock (824 px de 1024).
MACOS_APP_ICON_INSET_RATIO = (1024 - 824) / (2 * 1024)

# Trazados con caja 0 0 24 24, estilo lineal de 2 px: legibles a 16 px y
# coherentes entre si.
PATHS: dict[str, str] = {
    "book": ('<path d="M12 6Q7 2 2 5v15q5-3 10 1 5-4 10-1V5q-5-3-10 1v15"/>'),
    "globe": ('<circle cx="12" cy="12" r="9.5"/><ellipse cx="12" cy="12" rx="4" ry="9.5"/>'
              '<path d="M2.5 12h19"/>'),
    "plus": '<line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/>',
    "minus": '<line x1="5" y1="12" x2="19" y2="12"/>',
    "close": '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
    "check": '<polyline points="20 6 9 17 4 12"/>',
    "chevron-left": '<polyline points="15 18 9 12 15 6"/>',
    "chevron-right": '<polyline points="9 18 15 12 9 6"/>',
    "chevron-down": '<polyline points="6 9 12 15 18 9"/>',
    "chevron-up": '<polyline points="18 15 12 9 6 15"/>',
    "arrow-up": '<line x1="12" y1="19" x2="12" y2="5"/><polyline points="6 11 12 5 18 11"/>',
    "arrow-down": '<line x1="12" y1="5" x2="12" y2="19"/><polyline points="6 13 12 19 18 13"/>',
    "folder": ('<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5'
               'l2 3h9a2 2 0 0 1 2 2z"/>'),
    "folder-plus": ('<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5'
                    'l2 3h9a2 2 0 0 1 2 2z"/><line x1="12" y1="11" x2="12" y2="17"/>'
                    '<line x1="9" y1="14" x2="15" y2="14"/>'),
    "file": ('<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>'
             '<polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/>'
             '<line x1="16" y1="17" x2="8" y2="17"/>'),
    "trash": ('<polyline points="3 6 5 6 21 6"/>'
              '<path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>'
              '<line x1="10" y1="11" x2="10" y2="17"/>'
              '<line x1="14" y1="11" x2="14" y2="17"/>'
              '<path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/>'),
    "zoom-in": ('<circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>'
                '<line x1="11" y1="8" x2="11" y2="14"/><line x1="8" y1="11" x2="14" y2="11"/>'),
    "zoom-out": ('<circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>'
                 '<line x1="8" y1="11" x2="14" y2="11"/>'),
    "fit-page": ('<rect x="5" y="3" width="14" height="18" rx="2"/>'
                 '<polyline points="9.5 8 12 5.5 14.5 8"/>'
                 '<polyline points="9.5 16 12 18.5 14.5 16"/>'),
    "fit-width": ('<rect x="3" y="5" width="18" height="14" rx="2"/>'
                  '<polyline points="8 9.5 5.5 12 8 14.5"/>'
                  '<polyline points="16 9.5 18.5 12 16 14.5"/>'),
    "sun": ('<circle cx="12" cy="12" r="4.2"/><line x1="12" y1="1.5" x2="12" y2="4"/>'
            '<line x1="12" y1="20" x2="12" y2="22.5"/><line x1="1.5" y1="12" x2="4" y2="12"/>'
            '<line x1="20" y1="12" x2="22.5" y2="12"/>'
            '<line x1="4.6" y1="4.6" x2="6.3" y2="6.3"/>'
            '<line x1="17.7" y1="17.7" x2="19.4" y2="19.4"/>'
            '<line x1="4.6" y1="19.4" x2="6.3" y2="17.7"/>'
            '<line x1="17.7" y1="6.3" x2="19.4" y2="4.6"/>'),
    "moon": '<path d="M21 12.8A8.5 8.5 0 1 1 11.2 3a6.6 6.6 0 0 0 9.8 9.8z"/>',
    # Lucide "settings", descargado del repositorio oficial (licencia ISC):
    # https://github.com/lucide-icons/lucide/blob/main/icons/settings.svg
    "settings": ('<path d="M9.671 4.136a2.34 2.34 0 0 1 4.659 0 2.34 2.34 0 0 0 '
                 '3.319 1.915 2.34 2.34 0 0 1 2.33 4.033 2.34 2.34 0 0 0 0 '
                 '3.831 2.34 2.34 0 0 1-2.33 4.033 2.34 2.34 0 0 0-3.319 '
                 '1.915 2.34 2.34 0 0 1-4.659 0 2.34 2.34 0 0 0-3.32-1.915 '
                 '2.34 2.34 0 0 1-2.33-4.033 2.34 2.34 0 0 0 0-3.831A2.34 '
                 '2.34 0 0 1 6.35 6.051a2.34 2.34 0 0 0 3.319-1.915"/>'
                 '<circle cx="12" cy="12" r="3"/>'),
    "image": ('<rect x="3" y="3" width="18" height="18" rx="2"/>'
              '<circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/>'),
    "text": ('<polyline points="4 7 4 4 20 4 20 7"/><line x1="9" y1="20" x2="15" y2="20"/>'
             '<line x1="12" y1="4" x2="12" y2="20"/>'),
    "eye": ('<path d="M1.5 12S5.5 5 12 5s10.5 7 10.5 7-4 7-10.5 7S1.5 12 1.5 12z"/>'
            '<circle cx="12" cy="12" r="3"/>'),
    "eye-off": ('<path d="M17.9 17.9A10 10 0 0 1 12 19.8C5.5 19.8 1.5 12 1.5 12'
                'a18.4 18.4 0 0 1 5-5.9"/>'
                '<path d="M9.9 4.4A9.1 9.1 0 0 1 12 4.2c6.5 0 10.5 7.8 10.5 7.8'
                'a18.5 18.5 0 0 1-2.2 3.2"/>'
                '<path d="M14.1 14.1a3 3 0 1 1-4.2-4.2"/>'
                '<line x1="2" y1="2" x2="22" y2="22"/>'),
    "copy": ('<rect x="9" y="9" width="12" height="12" rx="2"/>'
             '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'),
    "pencil": ('<path d="M12 20h9"/>'
               '<path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4z"/>'),
    "alert": ('<path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9'
              'a2 2 0 0 0-3.4 0z"/><line x1="12" y1="9" x2="12" y2="13.5"/>'
              '<line x1="12" y1="17" x2="12.01" y2="17"/>'),
    "info": ('<circle cx="12" cy="12" r="9"/><line x1="12" y1="11" x2="12" y2="16.5"/>'
             '<line x1="12" y1="7.8" x2="12.01" y2="7.8"/>'),
    "play": '<polygon points="7 4.5 19 12 7 19.5"/>',
    "refresh": ('<polyline points="21 4 21 9.5 15.5 9.5"/>'
                '<polyline points="3 20 3 14.5 8.5 14.5"/>'
                '<path d="M4.2 9.5A8 8 0 0 1 17.6 6.4L21 9.5"/>'
                '<path d="M19.8 14.5A8 8 0 0 1 6.4 17.6L3 14.5"/>'),
    "external": ('<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>'
                 '<polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/>'),
    "layers": ('<polygon points="12 2.5 2.5 7 12 11.5 21.5 7"/>'
               '<polyline points="2.5 16.5 12 21 21.5 16.5"/>'
               '<polyline points="2.5 11.8 12 16.3 21.5 11.8"/>'),
    "rotate": ('<path d="M21 3.5v5.5h-5.5"/>'
               '<path d="M20.5 9A8.5 8.5 0 1 0 12 20.5"/>'),
    "center": ('<rect x="3" y="3" width="18" height="18" rx="2"/>'
               '<line x1="12" y1="3" x2="12" y2="21"/>'
               '<line x1="3" y1="12" x2="21" y2="12"/>'),
    "save": ('<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/>'
             '<polyline points="17 21 17 13 7 13 7 21"/><polyline points="7 3 7 8 15 8"/>'),
    "undo": ('<polyline points="9 14 4 9 9 4"/>'
             '<path d="M20 20v-5a6 6 0 0 0-6-6H4"/>'),
    "redo": ('<polyline points="15 14 20 9 15 4"/>'
             '<path d="M4 20v-5a6 6 0 0 1 6-6h10"/>'),
    "search": '<circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>',
    "grid": ('<rect x="3" y="3" width="7.5" height="7.5" rx="1"/>'
             '<rect x="13.5" y="3" width="7.5" height="7.5" rx="1"/>'
             '<rect x="13.5" y="13.5" width="7.5" height="7.5" rx="1"/>'
             '<rect x="3" y="13.5" width="7.5" height="7.5" rx="1"/>'),
    "lock": ('<rect x="3.5" y="11" width="17" height="10.5" rx="2"/>'
             '<path d="M7.5 11V7a4.5 4.5 0 0 1 9 0v4"/>'),
    "unlock": ('<rect x="3.5" y="11" width="17" height="10.5" rx="2"/>'
               '<path d="M7.5 11V7a4.5 4.5 0 0 1 8.7-1.5"/>'),
    "clock": '<circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15.5 14"/>',
    "list": ('<line x1="8.5" y1="6" x2="21" y2="6"/><line x1="8.5" y1="12" x2="21" y2="12"/>'
             '<line x1="8.5" y1="18" x2="21" y2="18"/>'
             '<line x1="3.5" y1="6" x2="3.6" y2="6"/>'
             '<line x1="3.5" y1="12" x2="3.6" y2="12"/>'
             '<line x1="3.5" y1="18" x2="3.6" y2="18"/>'),
    "clipboard": ('<rect x="8" y="2.5" width="8" height="4" rx="1"/>'
                  '<path d="M16 4.5h2a2 2 0 0 1 2 2v13a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2'
                  'v-13a2 2 0 0 1 2-2h2"/>'),
    "droplet": '<path d="M12 2.7l5.3 5.3a7.5 7.5 0 1 1-10.6 0z"/>',
    "stamp": ('<path d="M6 21h12"/>'
              '<path d="M5 18h14v-2a2 2 0 0 0-2-2h-2.2l.9-5.3a3.8 3.8 0 0 0-7.4 0'
              'L9.2 14H7a2 2 0 0 0-2 2z"/>'),
    "template": ('<rect x="3" y="3" width="18" height="18" rx="2"/>'
                 '<line x1="3" y1="9" x2="21" y2="9"/><line x1="10" y1="9" x2="10" y2="21"/>'),
    "compare": ('<rect x="3" y="4" width="18" height="16" rx="2"/>'
                '<line x1="12" y1="4" x2="12" y2="20"/>'
                '<line x1="6" y1="10" x2="9" y2="10"/><line x1="6" y1="14" x2="9" y2="14"/>'),
}

_SVG_TEMPLATE = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
    'fill="{fill}" stroke="{stroke}" stroke-width="{width}" '
    'stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
)

# Iconos que se ven mejor rellenos que con trazo.
_FILLED = {"play"}


def svg_source(name: str, colour: str, *, stroke_width: float = 2.0) -> str:
    """Devuelve el SVG completo de un icono, ya con su color."""
    body = PATHS.get(name)
    if body is None:
        # Un icono que falta se dibuja como un cuadrado: se ve el hueco en la
        # interfaz en lugar de provocar un fallo.
        body = '<rect x="5" y="5" width="14" height="14" rx="2"/>'
    if name in _FILLED:
        return _SVG_TEMPLATE.format(fill=colour, stroke="none", width=0, body=body)
    return _SVG_TEMPLATE.format(fill="none", stroke=colour, width=stroke_width,
                                body=body)


@lru_cache(maxsize=512)
def pixmap(name: str, colour: str, size: int = 18,
           device_ratio: float = 1.0, stroke_width: float = 2.0) -> QPixmap:
    """Rasteriza un icono al tamaño lógico indicado y a la densidad real."""
    ratio = max(float(device_ratio), 1.0)
    physical = max(int(round(size * ratio)), 1)
    renderer = QSvgRenderer(QByteArray(
        svg_source(name, colour, stroke_width=stroke_width).encode("utf-8")))

    image = QImage(physical, physical, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter, QRectF(0, 0, physical, physical))
    painter.end()

    result = QPixmap.fromImage(image)
    result.setDevicePixelRatio(ratio)
    return result


@lru_cache(maxsize=512)
def icon(name: str, colour: str, size: int = 18,
         device_ratio: float = 1.0, stroke_width: float = 2.0) -> QIcon:
    """``QIcon`` de un icono, cacheado por nombre, color y tamaño."""
    result = QIcon()
    base = pixmap(name, colour, size, device_ratio, stroke_width)
    result.addPixmap(base, QIcon.Mode.Normal, QIcon.State.Off)
    # Versión atenuada para los botones deshabilitados.
    faded = QPixmap(base.size())
    faded.setDevicePixelRatio(base.devicePixelRatio())
    faded.fill(Qt.GlobalColor.transparent)
    painter = QPainter(faded)
    painter.setOpacity(0.4)
    painter.drawPixmap(0, 0, base)
    painter.end()
    result.addPixmap(faded, QIcon.Mode.Disabled, QIcon.State.Off)
    return result


def app_icon(accent: str, background: str = "#FFFFFF") -> QIcon:
    """Icono de la aplicación, generado para la barra de tareas y el Dock."""
    import sys

    del accent, background       # el icono de marca no cambia con el tema
    result = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256, 512, 1024):
        inset = MACOS_APP_ICON_INSET_RATIO if sys.platform == "darwin" else 0.0
        image = app_icon_image(size, outer_inset_ratio=inset)
        result.addPixmap(QPixmap.fromImage(image))
    return result


# El plumín y la rúbrica comparten el mismo dibujo en la ventana, el Dock
# y los paquetes de cada plataforma. Las coordenadas usan una caja de 100 × 100.
_APP_SVG = b"""<svg xmlns:xlink="http://www.w3.org/1999/xlink" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">
  <defs>
    <linearGradient id="tile" x1="24%" y1="0%" x2="61%" y2="100%">
      <stop stop-color="#7888FF"/>
      <stop offset=".54" stop-color="#4840EC"/>
      <stop offset="1" stop-color="#3017AB"/>
    </linearGradient>
    <linearGradient id="rim" x1="0%" y1="0%" x2="10%" y2="100%">
      <stop stop-color="#FFFFFF" stop-opacity=".5"/>
      <stop offset=".5" stop-color="#CED5FF" stop-opacity=".1"/>
      <stop offset="1" stop-color="#110353" stop-opacity=".4"/>
    </linearGradient>
    <linearGradient id="metal" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop stop-color="#E6EEFF"/>
      <stop offset=".32" stop-color="#FFFFFF"/>
      <stop offset=".63" stop-color="#FFFFFF"/>
      <stop offset="1" stop-color="#B6D7FF"/>
    </linearGradient>
    <linearGradient id="aqua" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop stop-color="#C9FFF9"/>
      <stop offset=".48" stop-color="#79F5F0"/>
      <stop offset="1" stop-color="#32CDE7"/>
    </linearGradient>
    <path id="shape" d="M32 0H68C91 0 100 9 100 32V68C100 91 91 100 68 100H32C9 100 0 91 0 68V32C0 9 9 0 32 0Z"/>
    <path id="sign" d="M12 59C22 43 34 23 42 28C50 33 29 66 28 71C35 66 46 55 52 59
        C55 61 54 65 53 68C61 64 74 59 88 64Q89 64.5 88 65C73 65 66 69 55 74
        C48 78 46 74 47 69L48 66C41 69 28 85 22 80C15 75 34 48 36 37
        C28 44 20 55 13 60Q11 61 12 59Z"/>
    <path id="nib" d="M-1.35 -1L-14 -20Q-15 -21.5 -14 -24L-11 -33H11
        L14 -24Q15 -21.5 14 -20L1.35 -1V-13A4.3 4.3 0 1 0 -1.35 -13Z"/>
    <path id="grip" d="M-11 -37V-42Q-11 -47 -6 -47H6Q11 -47 11 -42V-37Z"/>
  </defs>
  <use xlink:href="#shape" fill="url(#tile)"/>
  <use xlink:href="#shape" transform="translate(.6 .6) scale(.988)" stroke="url(#rim)" stroke-width="1" fill="none"/>
  <g fill="#150471" opacity=".22" transform="translate(0 1.6)">
    <use xlink:href="#sign"/>
    <g transform="translate(47 54) rotate(45)">
      <use xlink:href="#nib"/>
      <use xlink:href="#grip"/>
    </g>
  </g>
  <use xlink:href="#sign" fill="white"/>
  <g transform="translate(47 54) rotate(45)">
    <use xlink:href="#nib" fill="url(#metal)"/>
    <use xlink:href="#grip" fill="url(#aqua)"/>
  </g>
</svg>
"""


def app_icon_image(size: int, *, outer_inset_ratio: float = 0.0) -> QImage:
    """Dibuja la marca a la resolución final, respetando el margen del sistema."""
    size = max(int(size), 1)
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    outer = size * max(float(outer_inset_ratio), 0.0)
    side = max(size - 2 * outer, 1.0)
    painter = QPainter(image)
    QSvgRenderer(QByteArray(_APP_SVG)).render(painter, QRectF(outer, outer, side, side))
    painter.end()
    return image


def clear_cache() -> None:
    """Olvida los iconos rasterizados. Se llama al cambiar de tema."""
    pixmap.cache_clear()
    icon.cache_clear()


def document_illustration(p, ratio: float) -> QPixmap:
    """Hojas y rúbrica del estado inicial. Las dibujamos a la escala del monitor."""
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 128">
      <circle cx="80" cy="64" r="61" fill="{p.accent_soft}"/>
      <g stroke="{p.handle}" stroke-width="1.5" stroke-linejoin="round">
        <rect x="41" y="23" width="69" height="88" rx="8" fill="{p.surface_alt}"
              transform="rotate(-13 75 67)" stroke-opacity=".45"/>
        <g transform="rotate(6 87 64)">
          <path d="M60 14H104L124 34V101Q124 109 116 109H60Q52 109 52 101V22Q52 14 60 14Z"
                fill="{p.surface}" stroke-opacity=".7"/>
          <path d="M104 14V28Q104 34 110 34H124" fill="{p.accent_soft}"/>
          <path d="M66 38H88M66 50H109M66 60H101" stroke-width="4"
                stroke-linecap="round" stroke="{p.border_strong}"/>
          <path d="M65 89C82 68 89 62 77 84C64 105 93 71 89 83C85 94 93 83 105 81"
                stroke-width="2.8" stroke-linecap="round" fill="none"/>
        </g>
      </g>
      <circle cx="122" cy="96" r="19" fill="{p.accent}" stroke="{p.surface}" stroke-width="3"/>
      <path d="M114 96L120 102L130 90" fill="none" stroke="white" stroke-width="3"
            stroke-linejoin="round" stroke-linecap="round"/>
    </svg>"""
    result = QPixmap(round(160 * ratio), round(128 * ratio))
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    result.setDevicePixelRatio(ratio)
    return result
