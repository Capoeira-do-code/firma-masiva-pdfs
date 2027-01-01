#!/usr/bin/env python3
"""Firma Masiva PDF - punto de entrada.

    python main.py                 abre la aplicación
    python main.py a.pdf b.pdf     abre la aplicación con esos PDFs en la lista

Los PDF se procesan en el equipo. La firma opcional por QR recibe únicamente
los trazos desde el teléfono a través de la red local.

Este archivo se encarga también de que un fallo al arrancar **se vea**. En la
versión empaquetada no hay consola: sin esto, cualquier problema de instalación
haría que al hacer doble clic no ocurriera nada, que es lo peor que puede pasar
de cara al usuario. Por eso el error se escribe en un archivo y, si Qt esta
disponible, se muestra en una ventana.
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

# Permite ejecutar el archivo directamente desde cualquier directorio.
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

INSTALL_HINT = ("Instala las dependencias con:\n"
                "    python -m pip install -r requirements.txt")


def _crash_log_path() -> Path:
    """Sitio donde dejar el informe de un fallo de arranque."""
    try:
        from stamper.services import paths
        return paths.ensure(paths.log_dir()) / "error-de-arranque.txt"
    except Exception:
        import tempfile
        return Path(tempfile.gettempdir()) / "FirmaMasivaPDF-error.txt"


def _report(title: str, message: str, detail: str) -> None:
    """Deja constancia del fallo por todos los medios disponibles."""
    body = f"{title}\n\n{message}\n\n{detail}"
    if sys.stderr:
        print(body, file=sys.stderr)
    # Los procesos sin ventana no deben bloquearse ni tocar el perfil real.
    if sys.argv[1:2] in (["--smoke-test"], ["--capture-tutorial"]):
        return

    target = None
    try:
        target = _crash_log_path()
        from datetime import datetime
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        target.write_text(f"{stamp}\n\n{body}\n", encoding="utf-8")
    except Exception:
        target = None

    # Una ventana es lo único que ve el usuario de la versión empaquetada.
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
        app = QApplication.instance() or QApplication(sys.argv)
        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowTitle("Firma Masiva PDF")
        box.setText(message)
        if target is not None:
            box.setInformativeText(f"Se han guardado los detalles en:\n{target}")
        box.setDetailedText(detail)
        box.exec()
        del app
    except Exception:
        pass        # sin Qt no hay ventana posible; ya se ha escrito el archivo


def main() -> int:
    if sys.argv[1:] == ["--finish-update"]:
        from stamper.services.portable_update import finish
        return finish()

    try:
        from stamper.app import run
    except ImportError as exc:
        missing = getattr(exc, "name", None) or "una biblioteca"
        _report(
            "No se ha podido iniciar",
            f"Falta el componente '{missing}'.\n\n"
            "Si has descargado la aplicación ya compilada, vuelve a "
            "descargarla: el archivo puede estar incompleto.",
            f"{INSTALL_HINT}\n\n{traceback.format_exc()}")
        return 2
    except Exception:
        _report("No se ha podido iniciar",
                "Ha ocurrido un error inesperado al cargar la aplicación.",
                traceback.format_exc())
        return 2

    if sys.argv[1:] == ["--smoke-test"]:
        # Evita diálogos y el acceso al perfil real en las pruebas del paquete.
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as home:
            os.environ["FIRMA_MASIVA_HOME"] = home
            os.environ["QT_QPA_PLATFORM"] = "offscreen"
            from stamper.services.settings_store import SettingsStore
            from stamper.ui.i18n import LANGUAGES, catalog
            for code in LANGUAGES.keys() - {"en", "es", "pt"}:
                if catalog(code) == catalog("en"):
                    raise RuntimeError(f"Falta el catálogo de idioma {code}")
            settings = SettingsStore()
            settings.auto_updates = False
            settings.language = "ca"
            return run(sys.argv, smoke_test=True)

    try:
        return run(sys.argv)
    except Exception:
        _report("La aplicación se ha cerrado",
                "Ha ocurrido un error inesperado.",
                traceback.format_exc())
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
