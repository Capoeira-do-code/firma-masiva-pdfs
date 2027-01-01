"""Cabeceras integradas con los controles de ventana del sistema."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QFrame, QWidget

from .theme import Space


def configure_title(window: QWidget, title: str) -> bool:
    """Dejar un solo título visible y conservar el marco nativo de macOS."""
    window.setAccessibleName(title)
    # Estas dos opciones llegaron en Qt 6.9. En los demás entornos se
    # conserva la barra del sistema, con sus atajos y botones habituales.
    if (QApplication.platformName() != "cocoa"
            or not hasattr(Qt.WindowType, "NoTitleBarBackgroundHint")):
        window.setWindowTitle(title)
        return False

    window.setWindowFlags(window.windowFlags() | Qt.WindowType.ExpandedClientAreaHint
                          | Qt.WindowType.NoTitleBarBackgroundHint)
    # La cabecera reserva el espacio para los controles. El resto de la
    # ventana, incluida la fotografía, puede llegar hasta el borde superior.
    window.setAttribute(Qt.WidgetAttribute.WA_ContentsMarginsRespectsSafeArea, False)
    return True


def _start_move(window: QWidget, event) -> bool:
    if event.button() != Qt.MouseButton.LeftButton or window.isFullScreen():
        return False
    return window.windowHandle().startSystemMove()


class WindowHeader(QFrame):
    """Solo las zonas libres de la barra inician el arrastre."""

    def mousePressEvent(self, event) -> None:  # noqa: N802
        window = self.window()
        if window.integrated_title and _start_move(window, event):
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        window = self.window()
        if (window.integrated_title and event.button() == Qt.MouseButton.LeftButton
                and not window.isFullScreen()):
            if window.isMaximized():
                window.showNormal()
            else:
                window.showMaximized()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class ToolDialog(QDialog):
    """Los diálogos con cabecera propia dejan libre la esquina superior."""

    def __init__(self, title: str, parent: QWidget | None) -> None:
        super().__init__(parent)
        self.integrated_title = configure_title(self, title)
        self.top_margin = 36 if self.integrated_title else Space.XL

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if (self.integrated_title and event.position().y() < self.top_margin + 44
                and _start_move(self, event)):
            event.accept()
            return
        super().mousePressEvent(event)
