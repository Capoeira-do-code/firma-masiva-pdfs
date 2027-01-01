"""Captura el tutorial con widgets reales en un proceso Qt sin pantalla.

No se ejecuta en el proceso del editor. Tanto los PDF de entrada como la
biblioteca de firmas, la configuración, los registros y la salida son de prueba.
"""

from __future__ import annotations

from contextlib import chdir
import os
from pathlib import Path
import re
import sys
import tempfile

import pymupdf
from PySide6.QtCore import (QAbstractAnimation, QIODevice, QLocale, QPoint, QPointF,
                            QRect, QSaveFile, Qt, QThreadPool)
from PySide6.QtGui import QPainterPath
from PySide6.QtWidgets import QApplication, QLabel

from ..app import AppController, MainWindow, create_application, theme
from ..core.models import Anchor
from ..services import paths
from ..services.settings_store import SettingsStore, SignatureSources
from .i18n import LANGUAGES, tr
from .ink_dialog import InkDialog
from .signature_dialog import SignatureImportDialog
from .template_dialog import TemplateManagerDialog
from .tutorial import cache_folder


def sample_pdf(folder: Path, name: str, pages: int) -> Path:
    path = folder / f"{name}.pdf"
    with pymupdf.open() as pdf:
        for index in range(pages):
            page = pdf.new_page(width=595, height=842)
            page.insert_text((52, 86), "PDF  /  07", fontname="hebo", fontsize=18,
                             color=(.07, .23, .79))
            page.insert_text((52, 155), name if name.isascii() else "PDF", fontname="tiro", fontsize=36)
            for y in range(220, 578, 36):
                page.draw_line((52, y), (545, y), color=(.77, .77, .8))
            page.draw_line((52, 730), (278, 730), color=(.3, .3, .4))
            page.insert_text((522, 800), f"{index + 1} / {pages}", fontsize=12)
        pdf.save(path)
    return path


def draw_sample(dialog: InkDialog) -> None:
    """Trazo de ejemplo mediante los mismos gestos que un usuario."""
    canvas = dialog.canvas
    x, y = canvas.width() // 2 - 150, canvas.height() // 2 - 45
    for start, segments in [
        ((106, 19), [(83, -19, -10, 87, 72, 43), (18, 54, -20, 118, 112, 42),
                     (70, 104, 158, 9, 126, 50), (103, 94, 146, 23, 147, 54)]),
        ((163, 22), [(110, 150, 236, -36, 245, 16), (247, 25, 218, 48, 177, 52),
                     (227, 33, 161, 98, 231, 42), (212, 80, 260, 42, 284, 30)]),
        ((45, 93), [(115, 77, 212, 70, 262, 63)]),
    ]:
        path = QPainterPath()
        path.moveTo(*start)
        for points in segments:
            path.cubicTo(*points)
        offset = QPointF(x, y)
        canvas._press(offset + path.pointAtPercent(0), 1)
        for index in range(1, 200):
            canvas._move(offset + path.pointAtPercent(index / 200))
        canvas._release(offset + path.pointAtPercent(1))


def _name(label: str) -> str:
    # Una traducción nunca se interpreta como una ruta, ni siquiera en Windows.
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", tr(label)).strip(". ") or "PDF"


def _write_png(path: Path, image) -> None:
    output = QSaveFile(str(path))
    if not output.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(output.errorString())
    if not image.save(output, "PNG") or not output.commit():
        raise OSError(f"{path.name}: {output.errorString()}")


def capture(destination: Path, language: str, mode: str) -> None:
    """Genera un juego completo en un perfil temporal de uso exclusivo."""
    if language not in LANGUAGES or mode not in ("light", "dark"):
        raise ValueError("Idioma o tema no válido")
    if QApplication.instance() is not None:
        raise RuntimeError("La captura requiere un proceso independiente")
    destination = destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as work, chdir(work):
        folder = Path(work)
        os.environ.update(QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR="2",
                          FIRMA_MASIVA_HOME=str(folder / "perfil"))
        paths.reset_cache()
        _render(folder, destination, language, mode)


def _render(folder: Path, destination: Path, language: str, mode: str) -> None:
    QLocale.setDefault(QLocale(language))
    app = create_application([])
    settings = SettingsStore()
    settings.language = language
    settings.theme = mode
    settings.auto_updates = False
    # Nunca buscar en aplicaciones o carpetas del usuario.
    samples = folder / "firmas"
    samples.mkdir()
    settings.signature_sources = SignatureSources(frozenset(), (samples,))
    theme.apply_theme(app, mode)
    controller = AppController()
    window = MainWindow(controller)
    window.resize(1380, 930)
    window.show()
    pictures = {}
    first = os.environ.get("FIRMA_TUTORIAL_TOPIC", "")

    def settle():
        for _ in range(2):
            app.processEvents()
            for pool in (controller.pdf_pool, QThreadPool.globalInstance()):
                if pool.activeThreadCount() and not pool.waitForDone(10000):
                    raise TimeoutError("El ejemplo no terminó de cargarse")
        app.processEvents()
        window.toast.hide()

    def shot(name, widget, region=None):
        settle()
        rect = (region() & widget.rect()) if region else widget.rect()
        if not widget.isVisible() or rect.isEmpty():
            raise RuntimeError(f"No se ve el control del paso {name}")
        image = widget.grab(rect)
        if name.startswith(first):
            _write_png(destination / f"{name}.png", image)
        else:
            pictures[name] = image

    def around(widget, *items, margin=12):
        # Los controles pueden invertirse en árabe y hebreo o saltar de fila.
        box = QRect()
        for item in items:
            box |= QRect(item.mapTo(widget, QPoint()), item.size())
        return box.adjusted(-margin, -margin, margin, margin)

    start = window.start
    intro = start.findChild(QLabel, "Intro")
    shot("01-1", start, lambda: around(start, start.headline, intro, margin=4))
    start.folder.setFocus()
    shot("01-2", start, lambda: around(start, start.files, start.folder, start.subfolders))
    docs = [sample_pdf(folder, f"{_name('Documento')} {i:02}", pages)
            for i, pages in ((1, 3), (2, 1))]
    controller.add_paths(docs)
    settle()
    window.documents_panel.select_row(0)
    docs_list = window.documents_panel.list_view
    shot("01-3", docs_list, lambda: QRect(0, 0, docs_list.width(),
                                        docs_list.visualRect(controller.documents.index(1)).bottom() + 1))

    panel = window.insert_panel
    panel.image.setFocus()
    shot("02-1", panel)
    panel.draw.setFocus()
    shot("03-1", panel, lambda: panel.draw.geometry().adjusted(-10, -10, 10, 10))
    ink = InkDialog(controller.library, controller.pdf_pool, window)
    ink.resize(940, 630)
    ink.show()
    ink.load_base(docs[0])
    settle()
    ink.canvas.set_zoom(2.4)
    draw_sample(ink)
    signature = samples / f"{_name('Mi firma')}.png"
    if not ink.canvas.export_image(False).save(str(signature)):
        raise OSError("No se pudo guardar la firma de ejemplo")
    ink.crop_button.click()
    center = ink.canvas.rect().center()
    ink.canvas._press(QPointF(center) - QPointF(159, 53), 1)
    ink.canvas._release(QPointF(center) + QPointF(156, 62))
    if not ink.canvas.has_crop:
        raise RuntimeError("No se pudo recortar la firma de ejemplo")
    shot("03-2", ink.canvas, lambda: QRect(center - QPoint(196, 87), center + QPoint(196, 87)))
    ink.name.setText(tr("Mi firma"))
    for animation in ink.include_base.findChildren(QAbstractAnimation):
        animation.setCurrentTime(animation.duration())
    # Mantener visibles el nombre y los ajustes de la libreta entre ambos controles.
    shot("03-3", ink, lambda: around(ink, ink.include_base, ink.name, ink.save_button, margin=10))
    ink.hide()

    importer = SignatureImportDialog(controller.library, controller.pdf_pool, window, settings=settings)
    importer.resize(680, 464)
    importer.show()
    settle()
    importer.sources.setFocus()
    shot("04-1", importer, lambda: QRect(0, 0, importer.width(), importer.files.geometry().bottom() + 12))
    if importer.list.count() != 1:
        raise RuntimeError("Falta la imagen de ejemplo")
    importer.list.item(0).setCheckState(Qt.Checked)

    def selected_signature():
        bounds = around(importer, importer.status, importer.list, margin=6)
        width = max(385, importer.list.sizeHintForColumn(0) + 32,
                    importer.status.fontMetrics().horizontalAdvance(importer.status.text()) + 16)
        if importer.isRightToLeft():
            bounds.setLeft(max(bounds.left(), bounds.right() - width))
        else:
            bounds.setWidth(min(bounds.width(), width))
        bounds.setBottom(importer.list.y() + importer.list.sizeHintForRow(0) + 10)
        return bounds

    shot("04-3", importer, selected_signature)
    importer._sheet_ready(folder / _name("Mi firma.pdf"))
    shot("04-2", importer.blank.parentWidget().parentWidget())
    importer.reject()

    stamp_id = controller.add_stamp_files([signature])[0]
    window.stamps_panel.set_collapsed(False)
    window.stamps_panel.select(stamp_id)
    shot("02-3", window.stamps_panel, lambda: QRect(
        0, 0, window.stamps_panel.width(), window.stamps_panel.list.mapTo(
            window.stamps_panel, window.stamps_panel.list.rect().bottomLeft()).y() + 6))
    layer = controller.apply_stamp(stamp_id)
    inspector = window.inspector_panel
    inspector.quick.page.points[Anchor.BOTTOM_LEFT].click()
    shot("02-2", inspector.quick)
    window.editor_switch.add.click()
    panel.text.setFocus()
    shot("05-1", panel, lambda: panel.rect().adjusted(0, panel.image.y() - 8, 0, 0))
    panel.text.click()
    sample_text = tr("Firmado el {date}")
    controller.update_text(controller.selected_id, sample_text + "\n{filename}")
    inspector._text_edit.setFocus()
    shot("05-2", inspector._text_page, lambda: inspector._text_edit.geometry())
    inspector._bold.click()
    inspector._colour.setFocus()
    shot("05-3", inspector._text_page, lambda: QRect(0, inspector._family.y() - 6,
         inspector._text_page.width(), inspector._text_page.height() - inspector._family.y() + 6))

    controller.select_element(layer.id)
    pages = window.pages_panel
    pages._scope._group.button(1).click()
    shot("06-1", pages)
    pages._scope._group.button(2).click()
    pages._number.setValue(2)
    shot("06-2", pages)
    pages._scope._group.button(0).click()
    window.placement_mode_button.click()
    controller.update_text(controller.elements[-1].id, sample_text)
    window.placement_mode_button.setFocus()
    shot("06-3", window.footer,
         lambda: around(window.footer, window.placement_mode_button, window.process_button))
    window.placement_mode_button.click()
    shot("07-1", window.elements_panel)
    templates = TemplateManagerDialog([], parent=window)
    templates.resize(525, 504)
    templates.show()
    templates._name.setText(tr("Mi plantilla"))
    shot("07-2", templates._save_card)
    templates.reject()
    controller.save_template(tr("Mi plantilla"))
    window.template_combo.setFocus()
    shot("07-3", window.header,
         lambda: around(window.header, window.template_combo, window.template_button, margin=7))
    window.final_preview_button.click()
    shot("08-1", window.canvas_toolbar,
         lambda: around(window.canvas_toolbar, window.zoom_out_button, window.final_preview_button))
    window.final_preview_button.click()
    window.output_panel.set_collapsed(False)
    window.output_panel.set_folder(_name("Documentos"))
    window.output_panel._subfolder.setText("PDF")
    window.output_panel._template.setText("{filename}_{date}")
    shot("08-2", window.output_panel, lambda: QRect(
        0, 0, window.output_panel.width(),
        window.output_panel._template.mapTo(window.output_panel,
            window.output_panel._template.rect().bottomLeft()).y() + 8))
    if not controller.start_batch():
        raise RuntimeError("No se inició el lote de ejemplo")
    settle()
    report = window.progress_panel.report()
    if not report or len(report.succeeded) != len(docs):
        raise RuntimeError("No se procesaron los documentos de ejemplo")
    shot("08-3", window.progress_panel._card)
    window._confirm_close_with_unsaved_changes = lambda: True
    window.close()
    # Los tres pasos de la tarea que abrió el usuario ya están disponibles.
    for name, image in pictures.items():
        _write_png(destination / f"{name}.png", image)


def run_worker(args: list[str]) -> int:
    """Entrada del subproceso. No se admiten rutas ni PDF en la línea de órdenes."""
    if len(args) != 2 or args[0] not in LANGUAGES or args[1] not in ("light", "dark"):
        return 2
    language, mode = args
    try:
        capture(cache_folder(language, mode), language, mode)
    except Exception:
        # En la aplicación congelada un error no debe abrir un diálogo invisible.
        if sys.stderr:
            import traceback
            traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(run_worker(sys.argv[1:]))
