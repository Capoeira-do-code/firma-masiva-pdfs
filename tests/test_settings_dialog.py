"""Navegación, guardado automático y comprobaciones en Configuración."""

import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from stamper import VERSION  # noqa: E402
from stamper.core.units import Unit  # noqa: E402
from stamper.services import paths  # noqa: E402
from stamper.services.log import ActivityLog  # noqa: E402
from stamper.services.settings_store import SettingsStore, Theme  # noqa: E402
from stamper.services.updater import UpdateError  # noqa: E402
from stamper.ui.controller import AppController  # noqa: E402
from stamper.ui.dialogs import SettingsDialog  # noqa: E402
from stamper.ui.main_window import MainWindow  # noqa: E402
from stamper.ui.widgets import IconButton  # noqa: E402


@pytest.fixture
def profile(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv(paths.ENV_OVERRIDE, str(tmp_path / "perfil"))
    paths.reset_cache()
    yield app
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    paths.reset_cache()


@pytest.fixture
def settings_dialog(profile):
    dialog = SettingsDialog(SettingsStore(), ActivityLog())
    yield dialog
    dialog.close()
    dialog.deleteLater()


def test_settings_are_live_across_tabs(settings_dialog):
    dialog = settings_dialog
    themes, units = [], []
    dialog.theme_changed.connect(themes.append)
    dialog.unit_changed.connect(units.append)
    dialog._theme.setCurrentIndex(dialog._theme.findData(Theme.DARK))
    dialog._unit.setCurrentIndex(dialog._unit.findData(Unit.INCH.value))
    dialog._guides.click()
    dialog._snap.click()
    dialog.tabs.setCurrentIndex(1)
    dialog._dpi.slider.setValue(450)
    dialog.tabs.setCurrentIndex(2)
    dialog._auto_updates.click()
    dialog.tabs.setCurrentIndex(0)
    assert themes == [Theme.DARK] and units == [Unit.INCH]
    saved = SettingsStore()
    assert not saved.show_guides and not saved.snap_to_guides
    assert saved.max_stamp_dpi == 450 and not saved.auto_updates


def test_navigation_and_theme_previews_are_keyboard_accessible(settings_dialog):
    dialog = settings_dialog
    dialog.show()
    QApplication.processEvents()
    navigation = dialog.sidebar.group
    navigation.button(0).setFocus()
    QTest.keyClick(navigation.button(0), Qt.Key.Key_Down)
    assert navigation.checkedId() == dialog.tabs.currentIndex() == 1
    assert dialog.heading.text() == navigation.button(1).text()
    QTest.keyClick(navigation.button(1), Qt.Key.Key_Up)
    assert navigation.checkedId() == dialog.tabs.currentIndex() == 0

    picker = dialog._theme
    selected = []
    dialog.theme_changed.connect(selected.append)
    assert picker.currentData() == Theme.SYSTEM
    for value in (Theme.LIGHT, Theme.DARK, Theme.SYSTEM):
        tile = picker.group.button(picker.findData(value))
        assert tile.accessibleName() and not tile.cover.isNull()
        tile.setFocus()
        QTest.keyClick(tile, Qt.Key.Key_Space)
        QTest.mouseClick(tile, Qt.MouseButton.LeftButton)
        assert tile.isChecked() and picker.currentData() == value
    assert selected == [Theme.LIGHT, Theme.DARK, Theme.SYSTEM]
    assert dialog.isVisible()


def test_update_check_and_result_stay_in_settings(settings_dialog):
    dialog = settings_dialog
    dialog.tabs.setCurrentIndex(2)
    dialog.show()
    QApplication.processEvents()
    checks = []

    def check():
        checks.append(True)
        dialog.set_update_status("Buscando…", "info", True)

    dialog.check_updates_requested.connect(check)
    dialog.check_updates.click()
    assert QApplication.activeModalWidget() is dialog
    assert dialog.update_status.isVisible()
    assert dialog.update_status.text() == "Buscando…"
    assert not dialog.check_updates.isEnabled()
    dialog.check_updates.click()
    assert len(checks) == 1
    dialog.tabs.setCurrentIndex(0)
    dialog.set_update_status("Sin conexión", "warning", False)
    assert dialog.tabs.currentIndex() == 0
    dialog.tabs.setCurrentIndex(2)
    assert dialog.update_status.text() == "Sin conexión"
    assert dialog.check_updates.isEnabled()
    dialog.check_updates.click()
    dialog.set_update_status("Al día", "success", False)
    assert len(checks) == 2 and dialog.check_updates.isEnabled()
    assert dialog.isVisible() and dialog.update_status.text() == "Al día"


@pytest.mark.parametrize("fails", [False, True])
def test_main_window_shows_worker_result_in_open_settings(profile, monkeypatch, fails):
    controller = AppController()
    controller.settings.auto_updates = False

    def check():
        if fails:
            raise UpdateError("Sin conexión")
        return None

    monkeypatch.setattr(controller.updater, "check", check)
    window = MainWindow(controller)
    window.show()
    states = []

    def start():
        dialog = window._settings_dialog
        dialog.tabs.setCurrentIndex(2)
        QTimer.singleShot(5000, dialog, dialog.reject)
        dialog.check_updates.click()

    def record():
        dialog = window._settings_dialog
        if dialog and profile.activeModalWidget() is dialog and dialog.update_status.isVisible():
            states.append((controller.update_busy, dialog.check_updates.isEnabled(),
                           dialog.update_status.text()))
            if not controller.update_busy:
                dialog.accept()

    controller.update_status.connect(record)
    try:
        QTimer.singleShot(0, start)
        window._open_settings()
        result = "Sin conexión" if fails else f"Ya tienes la versión más reciente ({VERSION})."
        assert states == [(True, False, "Buscando actualizaciones…"), (False, True, result)]
        assert not controller.settings.auto_updates
    finally:
        window.close()
        window.deleteLater()


def test_prepared_update_waits_for_app_exit_while_settings_are_open(profile):
    controller = AppController()
    controller.settings.auto_updates = False
    window = MainWindow(controller)
    window.show()
    prepared = SimpleNamespace(info=SimpleNamespace(version="9.9.9"))
    results = []

    def finish_download():
        dialog = window._settings_dialog
        dialog.tabs.setCurrentIndex(2)
        controller._update_manual = True
        controller._on_update_prepared(prepared)
        results.append((profile.activeModalWidget() is dialog, dialog.update_status.text(),
                        dialog.check_updates.isEnabled()))
        dialog.accept()

    try:
        QTimer.singleShot(0, window, finish_download)
        window._open_settings()
        assert results == [(True, "Actualización 9.9.9 lista; se instalará al cerrar.", False)]
        assert window._pending_update is prepared and not window._update_install_started
    finally:
        window._pending_update = None
        window.close()
        window.deleteLater()


@pytest.mark.parametrize(("tab", "button", "request_name"), [
    (1, "import_signatures", "import_signatures_requested"),
    (3, "log_button", "show_log_requested"),
    (3, "history_button", "show_history_requested"),
])
def test_modal_closes_before_request(settings_dialog, tab, button, request_name):
    dialog = settings_dialog
    dialog.tabs.setCurrentIndex(tab)
    events = []
    getattr(dialog, request_name).connect(
        lambda: events.append((dialog.isVisible(), QApplication.activeModalWidget())))
    timeout = QTimer(dialog)
    timeout.setSingleShot(True)
    timeout.timeout.connect(dialog.reject)
    timeout.start(2000)
    QTimer.singleShot(0, getattr(dialog, button).click)
    assert dialog.exec() == QDialog.DialogCode.Accepted
    assert events == [(False, None)]


def test_copy_uses_full_location_even_when_elided(settings_dialog, monkeypatch):
    dialog = settings_dialog
    dialog.tabs.setCurrentIndex(3)
    copied = []
    monkeypatch.setattr(QApplication.clipboard(), "setText", copied.append)
    for button in dialog.tabs.currentWidget().findChildren(IconButton):
        button.click()
    assert copied == [str(path) for path in paths.describe_locations().values()]


def test_theme_follows_system_unless_user_fixed_appearance(profile, monkeypatch):
    from stamper.ui import theme

    SettingsStore().auto_updates = False
    controller = AppController()
    assert controller.settings.theme == Theme.SYSTEM
    original = theme.active_palette().name
    window = MainWindow(controller)
    try:
        monkeypatch.setattr(theme, "system_prefers_dark", lambda: True)
        window._system_theme_changed()
        assert theme.active_palette().dark and controller.settings.theme == Theme.SYSTEM
        window._cycle_theme()
        assert not theme.active_palette().dark and controller.settings.theme == Theme.LIGHT
        window._system_theme_changed()
        assert not theme.active_palette().dark
        window._cycle_theme()
        assert theme.active_palette().dark and controller.settings.theme == Theme.SYSTEM
        monkeypatch.setattr(theme, "system_prefers_dark", lambda: False)
        window._system_theme_changed()
        assert not theme.active_palette().dark and controller.settings.theme == Theme.SYSTEM
        window._apply_theme(Theme.DARK)
        window._system_theme_changed()
        assert theme.active_palette().dark and controller.settings.theme == Theme.DARK
    finally:
        window.close()
        window.deleteLater()
        theme.apply_theme(profile, original)
