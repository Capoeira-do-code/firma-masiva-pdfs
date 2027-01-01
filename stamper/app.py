"""Arranque de la aplicación.

Aquí se configura Qt antes de crear cualquier ventana: escalado de pantalla,
tipografía del sistema, tema e icono. El orden importa, porque algunas de estas
opciones solo tienen efecto si se aplican antes de que exista la ventana.
"""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from . import APP_ID, APP_NAME, ORG_DOMAIN, ORG_NAME, VERSION
from .services import paths as app_paths
from .services.settings_store import Theme
from .ui import icons, theme
from .ui.controller import AppController
from .ui.main_window import MainWindow


def configure_high_dpi() -> None:
    """Escalado correcto al 100, 125, 150 y 200 %, y en Retina.

    ``PassThrough`` evita que Qt redondee el factor de escala: sin esto, al 125 %
    o al 150 % la interfaz se ve con un punto de desenfoque porque Qt escala a
    un entero y después el sistema vuelve a escalar.
    """
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)


def configure_windows_taskbar() -> None:
    """Hace que Windows agrupe la ventana bajo su propio icono.

    Sin declarar un identificador de aplicación, Windows muestra el icono del
    intérprete de Python en la barra de tareas en lugar del de la aplicación.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(  # type: ignore[attr-defined]
            f"{ORG_NAME}.{APP_ID}.{VERSION}")
    except Exception:
        pass        # puramente cosmético: nunca debe impedir el arranque


def create_application(argv: list[str] | None = None) -> QApplication:
    """Crea y configura la ``QApplication``."""
    configure_high_dpi()
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(VERSION)
    app.setOrganizationName(ORG_NAME)
    app.setOrganizationDomain(ORG_DOMAIN)
    app.setFont(theme.ui_font())
    return app


def run(argv: list[str] | None = None, *, smoke_test: bool = False) -> int:
    """Punto de entrada: monta todo y entra en el bucle de eventos."""
    args = (sys.argv if argv is None else argv)[1:]
    if args[:1] == ["--capture-tutorial"]:
        from .ui.tutorial_capture import run_worker
        return run_worker(args[1:])
    app = create_application(argv)
    configure_windows_taskbar()
    app_paths.ensure(app_paths.config_dir())

    controller = AppController()
    palette = theme.apply_theme(app, controller.settings.theme)
    app.setWindowIcon(icons.app_icon(palette.accent))

    window = MainWindow(controller)

    # Esperar a que Qt haya actualizado también la paleta nativa del estilo.
    app.styleHints().colorSchemeChanged.connect(
        window._system_theme_changed, Qt.ConnectionType.QueuedConnection)

    window.show()
    if smoke_test:
        from PySide6.QtCore import QTimer
        from PySide6.QtGui import QPixmap
        from .ui.mobile_dialog import mobile_assets
        from .ui.tutorial import TOPICS, capture_path
        if not all(data for data, _mime in mobile_assets().values()):
            raise RuntimeError("Faltan recursos para firmar con el móvil")
        if window.cover.image.isNull():
            raise RuntimeError("Falta la imagen de portada")
        for mode in (Theme.LIGHT, Theme.DARK):
            for topic, (_, steps) in enumerate(TOPICS):
                for step in range(len(steps)):
                    image = capture_path(topic, step, mode)
                    if QPixmap(str(image)).isNull():
                        raise RuntimeError(f"Falta una captura del tutorial: {image}")
        QTimer.singleShot(100, window.close)

    # Los PDFs pasados por la línea de órdenes se añaden a la lista, lo que
    # permite "Abrir con" desde el explorador de archivos.
    extra = [arg for arg in (argv if argv is not None else sys.argv)[1:]
             if not arg.startswith("-")]
    if extra:
        controller.add_paths_async(extra)

    return app.exec()
