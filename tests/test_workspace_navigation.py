"""Exercise navigation through real workspace widgets and persisted settings."""

import pytest
from PySide6.QtWidgets import QApplication

from bilibili_downloader.core.models import AppSettings
from bilibili_downloader.gui.main_window import MainWindow
from bilibili_downloader.gui.widgets.components import line_icon, palette
from bilibili_downloader.utils.config import ConfigManager


@pytest.fixture
def window(qtbot, tmp_path):
    config = ConfigManager(tmp_path / "config.json")
    settings = AppSettings(output_dir=str(tmp_path / "downloads"))
    settings.appearance.backgrounds.download = "builtin:download-pixel-station"
    settings.appearance.backgrounds.tasks = ""
    settings.appearance.backgrounds.settings = "builtin:settings-anime-workshop"
    config.save(settings)
    widget = MainWindow(config, startup_paused=True)
    widget._set_shell_enabled(True)

    def prepare_close(target):
        target._settings_page.load_settings(target._settings)
        target._live_controller.shutdown()

    qtbot.addWidget(widget, before_close_func=prepare_close)
    widget.show()
    QApplication.processEvents()
    return widget


def test_inactive_navigation_icon_follows_wallpaper(window):
    button = window._live_nav
    for index in (0, 2, 3, 2, 0):
        assert window._show_workspace(index)
        QApplication.processEvents()
        assert window.property("customBackground") == (index != 2)
        expected = line_icon(button.icon_name, palette(button).muted)
        assert button.icon().pixmap(button.iconSize()).toImage() == expected.pixmap(button.iconSize()).toImage()


def test_settings_return_restores_clean_text_and_syncs_changed_config(window, tmp_path):
    assert window._show_workspace(3)
    page = window._settings_page
    saved = window._settings.output_dir
    page._output_dir.setText(saved + "  ")
    assert not page.dirty
    assert window._show_workspace(0)
    assert window._show_workspace(3)
    assert page._output_dir.text() == saved
    assert page._output_dir.toolTip() == saved
    assert page._output_dir.cursorPosition() == 0
    assert window._show_workspace(0)
    window._settings.output_dir = str(tmp_path / "changed")
    window._config.save(window._settings)
    assert window._show_workspace(3)
    assert page._output_dir.text() == window._config.load().output_dir
    assert not page.dirty
    page._output_dir.setText(str(tmp_path / "draft"))
    assert page.dirty
    assert window._show_workspace(3)
    assert page._output_dir.text() == str(tmp_path / "draft")


def start_preparation(window):
    loader = window._preloader
    loader.timer.stop()
    window._settings.appearance.backgrounds.live = "builtin:live-anime-neon"
    loader.pending = ["live"]
    loader.advance()
    assert loader.running is not None
    return loader.running[1]


def test_prepared_glass_reused_on_first_visit(window, qtbot):
    scene = start_preparation(window)
    qtbot.waitUntil(lambda: window._preloader.running is None)
    backdrop = window.backdrop
    key = scene.key(backdrop.images[scene.file])
    assert backdrop.glass.contains(key)
    prepared = next(images[0] for saved, images, *_ in backdrop.glass._history if saved == key)
    assert window._show_workspace(1)
    QApplication.processEvents()
    assert backdrop.glass.key == key
    assert backdrop.glass.image.cacheKey() == prepared.cacheKey()


@pytest.mark.parametrize("action", ["blur", "close"])
def test_discard_late_preparation(window, qtbot, action):
    scene = start_preparation(window)
    if action == "blur":
        window._settings.appearance.glass_blur = (scene.blur + 1) % 20
    else:
        window.close()
        assert window._shutdown_started
    qtbot.waitUntil(lambda: window._preloader.running is None)
    assert scene.file not in window.backdrop.images
