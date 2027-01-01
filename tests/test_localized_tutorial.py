"""Guía localizada: aislamiento, imágenes reales y cambio de tema."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QElapsedTimer, QProcess  # noqa: E402
from PySide6.QtGui import QPixmap  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from stamper.services import paths  # noqa: E402
from stamper.ui import i18n, theme  # noqa: E402
from stamper.ui.tutorial import TOPICS, TutorialDialog, cache_folder, capture_path  # noqa: E402
from stamper.ui.tutorial_capture import run_worker  # noqa: E402


@pytest.fixture
def parent(monkeypatch, tmp_path):
    monkeypatch.setenv(paths.ENV_OVERRIDE, str(tmp_path))
    paths.reset_cache()
    app = QApplication.instance() or QApplication([])
    old_language, old_theme = i18n._language, theme.active_palette().name
    i18n.set_language("en")
    theme.apply_theme(app, "light")
    owner = QWidget()
    yield owner
    for dialog in owner.findChildren(TutorialDialog):
        dialog.close()
    owner.close()
    owner.deleteLater()
    app.processEvents()
    i18n.set_language(old_language)
    theme.apply_theme(app, old_theme)
    paths.reset_cache()


def test_real_captures_are_localized_cached_and_do_not_use_the_live_profile(parent):
    settings = paths.settings_file()
    sentinel = b'{"language":"fr","auto_updates":true}'
    settings.write_bytes(sentinel)
    before = {p for p in paths.config_dir().rglob("*") if p.is_file()}
    dialog = TutorialDialog(parent)
    dialog.show_topic(4)
    assert dialog._generator.state() == QProcess.NotRunning
    dialog.show()
    original = QPixmap(str(capture_path(4, 1, "light")))
    assert dialog.cards[1].picture.image.toImage() == original.toImage()
    assert dialog._preparing.isVisible()
    assert dialog._generator.processEnvironment().value("FIRMA_TUTORIAL_TOPIC") == "05-"
    dialog.cards[1].picture.click()
    timer = QElapsedTimer()
    timer.start()
    while dialog._generator.state() != QProcess.NotRunning and timer.elapsed() < 61000:
        QTest.qWait(20)
    assert dialog._generator.state() == QProcess.NotRunning
    assert dialog._generator.exitCode() == 0
    assert not dialog._preparing.isVisible()
    assert dialog._expanded is dialog.cards[1]
    for topic, (_, steps) in enumerate(TOPICS):
        for step in range(len(steps)):
            file = capture_path(topic, step, "light", "en")
            assert file.is_file() and not QPixmap(str(file)).isNull(), file.name
    localized = QPixmap(str(capture_path(4, 1, "light", "en")))
    assert localized.toImage() != original.toImage()
    assert dialog.cards[1].picture.image.toImage() == localized.toImage()
    assert not cache_folder("en", "dark").exists()
    assert not cache_folder("fr", "light").exists()
    assert settings.read_bytes() == sentinel and i18n._language == "en"
    created = {p for p in paths.config_dir().rglob("*") if p.is_file()} - before
    assert created and all(p.parent == cache_folder("en", "light") for p in created)
    dialog.close()
    again = TutorialDialog(parent)
    again.show()
    assert again._generator.state() == QProcess.NotRunning
    assert not again._attempted


def test_theme_change_and_close_cancel_a_capture_in_progress(parent):
    i18n.set_language("ar")
    dialog = TutorialDialog(parent)
    dialog.show()
    assert dialog._generator.waitForStarted(5000)
    original_pid = dialog._generator.processId()
    theme.apply_theme(QApplication.instance(), "dark")
    dialog.refresh_icon()
    assert dialog._generator.waitForStarted(5000)
    assert dialog._generator.processId() != original_pid
    assert dialog._generator.arguments()[-2:] == ["ar", "dark"]
    dialog.close()
    assert dialog._generator.state() == QProcess.NotRunning
    assert not dialog._check.isActive() and dialog._work is None


def test_failed_capture_keeps_the_embedded_images(parent, monkeypatch):
    import sys

    monkeypatch.setattr(sys, "executable", str(paths.config_dir() / "missing-program"))
    dialog = TutorialDialog(parent)
    dialog.show()
    dialog._generator.waitForStarted(1500)
    QApplication.processEvents()
    assert dialog._generator.state() == QProcess.NotRunning
    assert not dialog._check.isActive()
    assert not dialog._preparing.isVisible()
    for step, card in enumerate(dialog.cards):
        resource = QPixmap(str(capture_path(0, step, "light")))
        assert not resource.isNull()
        assert card.picture.image.toImage() == resource.toImage()


def test_each_language_and_theme_has_its_own_images(parent):
    images = set()
    for language in i18n.LANGUAGES:
        for mode in ("light", "dark"):
            for topic, (_, steps) in enumerate(TOPICS):
                for step in range(len(steps)):
                    image = capture_path(topic, step, mode, language)
                    assert image not in images
                    assert image.is_relative_to(paths.cache_dir()) == (language != "es")
                    images.add(image)


@pytest.mark.parametrize("arguments", [
    [], ["en"], ["../other", "dark"], ["ar", "../dark"], ["fr", "light", "user.pdf"],
])
def test_worker_rejects_paths_and_unsupported_combinations(arguments):
    assert run_worker(arguments) == 2
