"""Sesión temporal para firmar en el navegador de un teléfono."""

from __future__ import annotations

from html import escape
from io import BytesIO
from pathlib import Path
from string import Template

import segno
from PySide6.QtCore import QLocale, Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtNetwork import QNetworkInterface
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..services.mobile_ink import Drawing, MobileReceiver, local_address
from ..services.settings_store import InkStyle
from . import theme
from .i18n import current_language, tr
from .widgets import Hint, LabeledButton
from .window_chrome import ToolDialog


def mobile_assets(style: InkStyle | None = None) -> dict[str, tuple[bytes, str]]:
    folder = Path(__file__).with_name("assets") / "mobile"
    language = current_language()
    pen = style or InkStyle(True, "#153ebd", 3.0)
    rtl = QLocale(language).textDirection() == Qt.RightToLeft
    page = Template((folder / "index.html").read_text(encoding="utf-8")).substitute(
        colour=escape(pen.colour), width=escape(str(pen.width)), fountain=int(pen.fountain),
        lang=language, direction="rtl" if rtl else "ltr", sign=escape(tr("Firma aquí")),
        undo=escape(tr("Deshacer")), redo=escape(tr("Rehacer")), clear=escape(tr("Vaciar")),
        send=escape(tr("Enviar firma")), success=escape(tr("Firma enviada")),
        error=escape(tr("No se pudo enviar. Comprueba la red o escanea un código nuevo.")))
    return {
        "": (page.encode(), "text/html; charset=utf-8"),
        "mobile.css": ((folder / "mobile.css").read_bytes(), "text/css"),
        "mobile.js": ((folder / "mobile.js").read_bytes(), "text/javascript"),
        "nacl-fast.min.js": ((folder / "nacl-fast.min.js").read_bytes(), "text/javascript"),
    }


def network_options() -> list[tuple[str, str]]:
    kind = QNetworkInterface.InterfaceType
    flag = QNetworkInterface.InterfaceFlag
    options = {}
    for net in sorted(QNetworkInterface.allInterfaces(), key=lambda n: n.type() != kind.Wifi):
        if (net.type() not in (kind.Wifi, kind.Ethernet, kind.Unknown)
                or not net.flags() & flag.IsUp or net.flags() & (flag.IsLoopBack | flag.IsPointToPoint)):
            continue
        for address in net.addressEntries():
            host = address.ip().toString()
            if local_address(host):
                options.setdefault(host, net.humanReadableName())
    return [(name, host) for host, name in options.items()]


class MobileDialog(ToolDialog):
    def __init__(self, parent: QWidget, style: InkStyle | None = None) -> None:
        super().__init__(tr("Firmar con el móvil"), parent)
        self._pen = style
        self.drawing: Drawing | None = None
        self._session: MobileReceiver | None = None
        self._timer = QTimer(self, interval=125)
        self._timer.timeout.connect(self._poll)
        self.setFixedWidth(442)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, self.top_margin, 26, 22)
        layout.setSpacing(14)
        title = QLabel(self.accessibleName())
        title.setAlignment(Qt.AlignCenter)
        title.setFont(theme.display_font(27))
        title.setWordWrap(True)
        layout.addWidget(title)
        self.instructions = Hint(tr("Conecta ambos dispositivos a la misma red Wi-Fi de confianza y escanea el código con la cámara."))
        self.instructions.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.instructions)
        self.code = QLabel()
        self.code.setAlignment(Qt.AlignCenter)
        self.code.setWordWrap(True)
        self.code.setFixedSize(262, 262)
        layout.addWidget(self.code, 0, Qt.AlignCenter)
        self.network = QComboBox()
        self.network.activated.connect(self._start)
        layout.addWidget(self.network)
        self.status = Hint()
        self.status.setAlignment(Qt.AlignCenter)
        self.status.setLayoutDirection(Qt.LeftToRight)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        self.refresh = LabeledButton("redo", tr("Nuevo código"))
        self.refresh.clicked.connect(self._reload)
        actions.addWidget(self.refresh)
        close = LabeledButton("", tr("Cerrar"))
        close.clicked.connect(self.reject)
        actions.addWidget(close)
        layout.addLayout(actions)
        self.finished.connect(self._stop)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._session is None:
            self._reload()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._stop()
        super().hideEvent(event)

    def _stop(self) -> None:
        self._timer.stop()
        if self._session is not None:
            self._session.close()
            self._session = None

    def _reload(self) -> None:
        selected = self.network.currentData()
        self.network.clear()
        for name, address in network_options():
            self.network.addItem(f"{name}   ·   {address}", address)
        if selected and self.network.findData(selected) >= 0:
            self.network.setCurrentIndex(self.network.findData(selected))
        self.network.setVisible(self.network.count() > 1)
        self._start()

    def _start(self) -> None:
        self._stop()
        host = self.network.currentData()
        self.code.clear()
        self.status.clear()
        self.code.setStyleSheet("")
        try:
            if host:
                self._session = MobileReceiver(host, mobile_assets(self._pen))
        except OSError:
            self._session = None
        if self._session is None:
            self.code.setText(tr("No hay una red local disponible."))
            return
        qr = segno.make_qr(self._session.url, error="m")
        width = qr.symbol_size(border=4)[0]
        scale = max(1, int(self.code.width() * self.devicePixelRatioF() / width))
        png = BytesIO()
        qr.save(png, kind="png", scale=scale, border=4, dark="#142038")
        pixmap = QPixmap()
        pixmap.loadFromData(png.getvalue())
        pixmap.setDevicePixelRatio(self.devicePixelRatioF())
        self.code.setStyleSheet("background: white; border-radius: 12px;")
        self.code.setPixmap(pixmap)
        self._timer.start()
        self._poll()

    def _poll(self) -> None:
        session = self._session
        if session is None:
            return
        if not session.active:
            self.drawing = session.take()
            self._stop()
            if self.drawing is not None:
                self.accept()
                return
            self.code.setStyleSheet("")
            self.code.setText(tr("Código caducado"))
            self.status.clear()
            return
        minutes, seconds = divmod(session.remaining, 60)
        self.status.setText(f"{self.network.currentData()}    ·    {minutes:02d}:{seconds:02d}")
