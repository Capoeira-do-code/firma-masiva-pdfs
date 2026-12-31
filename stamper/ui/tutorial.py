"""Guía integrada. Puede permanecer abierta mientras se sigue en el editor."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QListWidget,
                               QVBoxLayout, QWidget)

from .i18n import tr
from .widgets import LabeledButton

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
        "Pulsa Añadir para colocar una firma o un texto. Para editarlo, haz clic sobre él en el PDF.",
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


class TutorialDialog(QDialog):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Tutorial"))
        self.resize(742, 430)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(22)
        self.topics = QListWidget(self)
        self.topics.setFixedWidth(244)
        self.topics.setWordWrap(True)
        self.topics.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for index, (name, _) in enumerate(TOPICS, 1):
            self.topics.addItem(f"  {index}   {tr(name)}")
        self.topics.setSpacing(4)
        layout.addWidget(self.topics)
        content = QVBoxLayout()
        content.setSpacing(18)
        layout.addLayout(content, 1)
        self.title = QLabel()
        self.title.setObjectName("Title")
        content.addWidget(self.title)
        self.steps = []
        for number in range(1, 4):
            row = QHBoxLayout()
            row.setSpacing(10)
            count = QLabel(str(number))
            count.setObjectName("Step")
            row.addWidget(count, 0, Qt.AlignmentFlag.AlignTop)
            label = QLabel()
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.steps.append(label)
            row.addWidget(label, 1)
            content.addLayout(row)
        content.addStretch()
        actions = QHBoxLayout()
        self.back = LabeledButton("chevron-left", tr("Anterior"))
        self.back.clicked.connect(lambda: self.topics.setCurrentRow(self.topics.currentRow() - 1))
        self.next = LabeledButton("chevron-right", "", primary=True)
        self.next.clicked.connect(self._advance)
        actions.addWidget(self.back)
        actions.addStretch()
        actions.addWidget(self.next)
        content.addLayout(actions)
        self.topics.currentRowChanged.connect(self._display)
        self.topics.setCurrentRow(0)

    def _display(self, row: int) -> None:
        title, instructions = TOPICS[row]
        self.title.setText(tr(title))
        for label, step in zip(self.steps, instructions):
            label.setText(tr(step))
        self.back.setEnabled(row > 0)
        self.next.setText(tr("Cerrar") if row == len(TOPICS) - 1 else tr("Siguiente"))

    def _advance(self) -> None:
        row = self.topics.currentRow()
        if row == len(TOPICS) - 1:
            self.close()
        else:
            self.topics.setCurrentRow(row + 1)
