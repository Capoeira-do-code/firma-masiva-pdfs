"""Guía por tareas con capturas locales ampliables de la propia aplicación."""

from pathlib import Path
import sys

from PySide6.QtCore import (QProcess, QProcessEnvironment, QRectF, QSize, Qt,
                            QTemporaryDir, QTimer)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractButton, QApplication, QBoxLayout, QFrame, QHBoxLayout,
                               QLabel, QListWidget, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

from .. import VERSION
from ..services import paths
from . import i18n, icons, theme
from .i18n import tr
from .theme import Space
from .window_chrome import ToolDialog
from .widgets import Badge, DialogHeader, LabeledButton

TOPICS = (
    ("Añadir documentos", (
        "Pulsa Elegir PDFs o arrastra los documentos al centro de la ventana.",
        "Para importar una carpeta, pulsa Carpeta. Marca Incluir subcarpetas si quieres buscar también en su interior.",
        "Selecciona un PDF de la lista para verlo. Si aparece un error, pasa el cursor por su nombre para conocer el motivo.",
    )),
    ("Colocar una firma", (
        "Pulsa Firma o sello y elige una imagen. También puedes arrastrarla al punto exacto del PDF.",
        "Arrastra la firma o usa la cuadrícula de posición. Ajusta el tamaño con el deslizador o arrastrando una esquina.",
        "Para reutilizar una firma, haz doble clic en su miniatura. La firma es visual y no utiliza un certificado digital.",
    )),
    ("Crear firma", (
        "Pulsa Dibujar firma para escribir a mano. Puedes usar una página de PDF o una imagen como fondo.",
        "Arrastra para recortar. Usa la rueda para ampliar y espacio para mover.",
        "Activa Incluir fondo para conservar el área elegida. Pulsa Guardar firma para reutilizarla.",
    )),
    ("Importar firmas guardadas", (
        "En Sellos y firmas, pulsa Importar firmas. En Orígenes elige las aplicaciones o añade una carpeta de firmas.",
        "Si falta alguna, crea una hoja en blanco y ábrela en la aplicación que la guarda. Coloca solo tu firma, guarda el PDF y pulsa Leer hoja firmada.",
        "Revisa las miniaturas, marca tus firmas y pulsa Importar. Haz doble clic en una firma de la biblioteca para usarla.",
    )),
    ("Añadir texto o fecha", (
        "Pulsa Texto o fecha y escribe el contenido de la nueva capa.",
        "Usa {date} para insertar la fecha o {filename} para incluir el nombre de cada archivo.",
        "Ajusta la letra y el color. Puedes desmarcar una capa para excluirla de la exportación.",
    )),
    ("Elegir página y posición", (
        "En Editar, elige la página. Para repetir la firma en otra página, duplícala y cambia la página de la copia.",
        "Si eliges un número, indica qué hacer con los documentos más cortos.",
        "Pulsa Misma posición para pasar a Por documento. Recorre los PDFs y ajusta cada firma por separado.",
    )),
    ("Guardar una plantilla", (
        "Prepara las capas, las páginas y las opciones de salida que quieras reutilizar.",
        "Pulsa el icono junto a Plantilla, escribe un nombre y guarda la configuración.",
        "En otro lote, elige esa plantilla en la barra superior. Revisa la carpeta de destino antes de exportar.",
    )),
    ("Revisar y exportar", (
        "En la barra del visor, pulsa el icono de comparación para ver el resultado. Vuelve a pulsarlo para editar.",
        "Abre Opciones de exportación para elegir la carpeta y el nombre de los archivos. Los originales se conservan.",
        "Pulsa Firmar y exportar. Puedes cancelar después del documento actual. Al terminar, revisa el resumen y abre la carpeta.",
    )),
)


_SYMBOLS = ("file-plus", "signature", "pencil", "arrow-down",
            "text", "layers", "template", "compare")
_CAPTURES = Path(__file__).with_name("assets") / "tutorial"


def cache_folder(language: str, mode: str) -> Path:
    return paths.cache_dir() / "tutorial" / VERSION / language / mode


def capture_path(topic: int, step: int, mode: str, language: str = "es") -> Path:
    directory = _CAPTURES / mode if language == "es" else cache_folder(language, mode)
    return directory / f"{topic + 1:02d}-{step + 1}.png"


class _Capture(QAbstractButton):
    """El botón conserva el recorte original, incluso al cambiar de pantalla."""

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(150, 110)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.image = QPixmap()
        self.expanded = False

    def paintEvent(self, event) -> None:  # noqa: N802
        palette = theme.active_palette()
        active = self.underMouse() or self.hasFocus()
        area = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        with QPainter(self) as painter:
            painter.setRenderHints(QPainter.RenderHint.Antialiasing |
                                   QPainter.RenderHint.SmoothPixmapTransform)
            clip = QPainterPath()
            clip.addRoundedRect(area, 8, 8)
            painter.fillPath(clip, QColor(palette.window))
            painter.setClipPath(clip)
            if not self.image.isNull():
                # El filtrado de QPixmap.scaled conserva los trazos finos de
                # las letras al reducir capturas de alta resolución.
                ratio = self.devicePixelRatioF()
                size = (area.size() * ratio).toSize()
                preview = self.image.scaled(size, Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation)
                target = QRectF(0, 0, preview.width() / ratio, preview.height() / ratio)
                target.moveCenter(area.center())
                painter.drawPixmap(target, preview, QRectF(preview.rect()))
            painter.setClipping(False)
            painter.setPen(QPen(QColor(palette.handle if active else palette.border),
                                1.5 if active else 1))
            painter.drawPath(clip)
            if active:
                symbol = "zoom-out" if self.expanded else "zoom-in"
                x = 7 if self.isRightToLeft() else self.width() - 33
                painter.fillRect(x, 7, 26, 26, QColor(palette.elevated))
                painter.drawPixmap(x + 4, 11, icons.pixmap(
                    symbol, palette.handle, 18, self.devicePixelRatioF()))


class _Step(QFrame):
    def __init__(self, number: int) -> None:
        super().__init__()
        self.setObjectName("Card")
        self.box = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.box.setContentsMargins(Space.LG, Space.MD, Space.MD, Space.MD)
        self.box.setSpacing(Space.LG)
        caption = QHBoxLayout()
        caption.setSpacing(Space.MD)
        number_label = QLabel(str(number))
        number_label.setObjectName("StepNumber")
        number_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        number_label.setFixedSize(26, 26)
        caption.addWidget(number_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.text = QLabel()
        self.text.setObjectName("Instruction")
        self.text.setWordWrap(True)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.text.setMinimumWidth(146)
        caption.addWidget(self.text, 1)
        self.box.addLayout(caption, 5)
        self.picture = _Capture()
        self.box.addWidget(self.picture, 6)

    def set_expanded(self, expanded: bool) -> None:
        self.box.setDirection(QBoxLayout.Direction.TopToBottom if expanded
                              else QBoxLayout.Direction.LeftToRight)
        self.box.setStretch(0, 0 if expanded else 5)
        self.picture.expanded = expanded
        action = tr("Reducir") if expanded else tr("Ampliar")
        self.picture.setToolTip(action)
        self.picture.setAccessibleName(f"{action} · {self.text.text()}")
        self.picture.update()


class TutorialDialog(ToolDialog):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(tr("Tutorial"), parent)
        self._language = i18n.current_language()
        self._mode = ""
        self._attempted = False
        self._generator = QProcess(self)
        self._generator.setStandardOutputFile(QProcess.nullDevice())
        self._generator.setStandardErrorFile(QProcess.nullDevice())
        self._generator.finished.connect(self._finished)
        self._generator.errorOccurred.connect(self._failed)
        self._check = QTimer(self, interval=150)
        self._check.timeout.connect(self._pictures)
        self._timeout = QTimer(self, interval=60000, singleShot=True)
        self._timeout.timeout.connect(self._stop)
        QApplication.instance().aboutToQuit.connect(self._stop)
        self._work: QTemporaryDir | None = None
        self.setObjectName("TutorialDialog")
        screen = parent.screen().availableGeometry()
        self.resize(min(982, screen.width() - 40), min(668, screen.height() - 68))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(Space.XL, self.top_margin, Space.XL, Space.XL)
        layout.setSpacing(Space.XL)
        sidebar = QVBoxLayout()
        sidebar.setSpacing(Space.LG)
        sidebar.addWidget(DialogHeader("book", self.accessibleName()))
        self.topics = QListWidget()
        self.topics.setAccessibleName(self.accessibleName())
        self.topics.setFixedWidth(228)
        self.topics.setIconSize(QSize(20, 18))
        self.topics.setWordWrap(True)
        self.topics.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for name, _ in TOPICS:
            self.topics.addItem(tr(name))
        sidebar.addWidget(self.topics, 1)
        layout.addLayout(sidebar)

        content = QVBoxLayout()
        content.setSpacing(Space.MD)
        layout.addLayout(content, 1)
        heading = QHBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("HeroTitle")
        self.title.setWordWrap(True)
        self.title.setMinimumHeight(44)
        heading.addWidget(self.title, 1)
        self.reduce = LabeledButton("zoom-out", tr("Reducir"))
        self.reduce.clicked.connect(lambda: self._zoom(None))
        heading.addWidget(self.reduce)
        self.counter = Badge()
        heading.addWidget(self.counter, 0, Qt.AlignmentFlag.AlignVCenter)
        content.addLayout(heading)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setMinimumSize(402, 220)
        body = QWidget()
        rows = QVBoxLayout(body)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(Space.MD)
        self.cards = [_Step(i + 1) for i in range(len(TOPICS[0][1]))]
        self.steps = [card.text for card in self.cards]
        self._expanded = None
        for card in self.cards:
            card.picture.clicked.connect(lambda checked=False, item=card: self._zoom(item))
            rows.addWidget(card, 1)
        self.scroll.setWidget(body)
        content.addWidget(self.scroll, 1)

        actions = QHBoxLayout()
        rtl = self.isRightToLeft()
        self.back = LabeledButton("chevron-right" if rtl else "chevron-left", tr("Anterior"))
        self.back.clicked.connect(lambda: self.topics.setCurrentRow(self.topics.currentRow() - 1))
        self.next = LabeledButton("chevron-left" if rtl else "chevron-right", "", primary=True)
        self.next.clicked.connect(self._advance)
        actions.addWidget(self.back)
        actions.addStretch()
        self._preparing = QLabel(tr("Preparando…"))
        self._preparing.setObjectName("Hint")
        self._preparing.setWordWrap(True)
        self._preparing.hide()
        actions.addWidget(self._preparing)
        actions.addStretch()
        actions.addWidget(self.next)
        content.addLayout(actions)
        self.topics.currentRowChanged.connect(self._display)
        self.topics.setCurrentRow(0)

    def _zoom(self, card: _Step | None) -> None:
        self._expanded = None if card is self._expanded else card
        for item in self.cards:
            item.setVisible(self._expanded is None or item is self._expanded)
            item.set_expanded(item is self._expanded)
        self.reduce.setVisible(self._expanded is not None)
        self.scroll.verticalScrollBar().setValue(0)

    def show_topic(self, topic: int) -> None:
        if self.topics.currentRow() == topic:
            self._zoom(None)
        else:
            self.topics.setCurrentRow(topic)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self._expanded is not None:
            self._zoom(None)
            return
        super().keyPressEvent(event)

    def refresh_icon(self) -> None:
        p = theme.active_palette()
        current = self.topics.currentRow()
        for i, symbol in enumerate(_SYMBOLS):
            self.topics.item(i).setIcon(icons.icon(symbol, p.handle if i == current else p.text_muted,
                                                   17, self.devicePixelRatioF()))
        if self._mode != p.name:
            self._stop()
            self._mode = p.name
            self._attempted = False
        self._pictures()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._attempted = False
        self.refresh_icon()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._stop()
        super().hideEvent(event)

    def _pictures(self) -> None:
        """Las imágenes incluidas siguen disponibles durante la primera generación."""
        current = self.topics.currentRow()
        if current < 0:
            return
        missing = False
        for i, card in enumerate(self.cards):
            image = QPixmap(str(capture_path(current, i, self._mode, self._language)))
            if image.isNull() and self._language != "es":
                missing = True
                image = QPixmap(str(capture_path(current, i, self._mode)))
            if image.cacheKey() != card.picture.image.cacheKey():
                card.picture.image = image
                card.picture.setVisible(not image.isNull())
                card.picture.update()
        if missing and self.isVisible() and not self._attempted:
            self._generate(current)
        self._preparing.setVisible(missing and self._check.isActive())

    def _generate(self, current: int) -> None:
        self._attempted = True
        self._work = QTemporaryDir()
        if not self._work.isValid():
            self._work = None
            return
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("QT_QPA_PLATFORM", "offscreen")
        environment.insert("FIRMA_TUTORIAL_TOPIC", f"{current + 1:02d}-")
        # Si se cierra la guía a mitad del trabajo, también desaparece el perfil
        # de prueba aunque el hijo no haya podido ejecutar su limpieza.
        for variable in ("TMPDIR", "TEMP", "TMP"):
            environment.insert(variable, self._work.path())
        self._generator.setProcessEnvironment(environment)
        if getattr(sys, "frozen", False):
            arguments = ["--capture-tutorial"]
        else:
            self._generator.setWorkingDirectory(str(Path(__file__).resolve().parents[2]))
            arguments = ["-m", "stamper.ui.tutorial_capture"]
        self._check.start()
        self._timeout.start()
        self._generator.start(sys.executable, [*arguments, self._language, self._mode])

    def _failed(self, error) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._finished()

    def _finished(self) -> None:
        self._check.stop()
        self._timeout.stop()
        self._work = None
        self._pictures()

    def _stop(self) -> None:
        if self._generator.state() != QProcess.ProcessState.NotRunning:
            self._generator.kill()
            self._generator.waitForFinished(1000)

    def _display(self, row: int) -> None:
        if row < 0:
            return
        title, instructions = TOPICS[row]
        self.title.setText(tr(title))
        self.counter.set_state(f"{row + 1} / {len(TOPICS)}", "accent")
        for label, step in zip(self.steps, instructions):
            label.setText(tr(step))
        self._zoom(None)
        self.refresh_icon()
        self.back.setEnabled(row > 0)
        last = row == len(TOPICS) - 1
        self.next.setText(tr("Cerrar") if last else tr("Siguiente"))
        self.next.set_icon_name("close" if last else (
            "chevron-left" if self.isRightToLeft() else "chevron-right"))

    def _advance(self) -> None:
        row = self.topics.currentRow()
        if row == len(TOPICS) - 1:
            self.accept()
        else:
            self.topics.setCurrentRow(row + 1)
