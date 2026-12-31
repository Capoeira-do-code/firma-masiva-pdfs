#!/usr/bin/env python3
"""Genera los iconos de la aplicación para el empaquetado.

El dibujo sale del mismo SVG que usa la interfaz (``stamper.ui.icons``), así que
el icono del ejecutable y el de dentro del programa no se pueden desincronizar.

    python build/make_icon.py

Produce, dentro de ``build/``:

    icon.png                imagen de 1024 px
    icon.ico                icono de Windows con todos los tamaños
    icon.iconset/           carpeta que ``iconutil`` convierte en .icns (macOS)
    icon.icns               solo si se ejecuta en macOS con iconutil disponible
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Sin ventana: este script se ejecuta en servidores de compilación sin pantalla.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

OUTPUT = Path(__file__).resolve().parent
SIZES_ICO = (16, 24, 32, 48, 64, 128, 256)
# Tamaños que espera iconutil para un .icns completo.
SIZES_ICNS = ((16, "16x16"), (32, "16x16@2x"), (32, "32x32"), (64, "32x32@2x"),
              (128, "128x128"), (256, "128x128@2x"), (256, "256x256"),
              (512, "256x256@2x"), (512, "512x512"), (1024, "512x512@2x"))


def render(size: int, *, canvas_inset_ratio: float = 0.0) -> "Image.Image":
    """Dibuja el icono al tamaño pedido y lo devuelve como imagen de Pillow."""
    from PIL import Image
    from PySide6.QtCore import QBuffer, QIODevice

    from stamper.ui import icons

    image = icons.app_icon_image(
        size, outer_inset_ratio=canvas_inset_ratio)

    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    data = bytes(buffer.data())
    buffer.close()

    import io
    return Image.open(io.BytesIO(data)).convert("RGBA")


def main() -> int:
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print("Falta PySide6. Instala las dependencias de desarrollo:\n"
              "    python -m pip install -r requirements-dev.txt", file=sys.stderr)
        return 2

    from stamper.ui.icons import MACOS_APP_ICON_INSET_RATIO

    app = QApplication.instance() or QApplication([])

    OUTPUT.mkdir(parents=True, exist_ok=True)
    master = render(1024)
    master.save(OUTPUT / "icon.png")
    print("  icon.png            1024x1024")

    # Windows: un único .ico con todas las resoluciones.
    icons_for_ico = [render(size) for size in SIZES_ICO]
    icons_for_ico[-1].save(OUTPUT / "icon.ico", append_images=icons_for_ico[:-1],
                           sizes=[(s, s) for s in SIZES_ICO])
    print(f"  icon.ico            {', '.join(str(s) for s in SIZES_ICO)}")

    # macOS: carpeta .iconset que iconutil convierte en .icns.
    iconset = OUTPUT / "icon.iconset"
    iconset.mkdir(exist_ok=True)
    for size, name in SIZES_ICNS:
        render(size, canvas_inset_ratio=MACOS_APP_ICON_INSET_RATIO).save(
            iconset / f"icon_{name}.png")
    print(f"  icon.iconset/       {len(SIZES_ICNS)} imágenes")

    if sys.platform == "darwin":
        try:
            subprocess.run(["iconutil", "-c", "icns", str(iconset),
                            "-o", str(OUTPUT / "icon.icns")], check=True)
            print("  icon.icns           generado con iconutil")
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"  icon.icns: no se ha podido generar ({exc})", file=sys.stderr)
    else:
        print("  icon.icns           se generará al compilar en macOS")

    del app
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
