"""Surface hierarchy, selection and activity regressions for the desktop shell."""

import pytest
from PySide6.QtCore import QPoint, QRectF
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QLabel, QPushButton

from bilibili_downloader.core.downloader import TransferMetrics
from bilibili_downloader.core.models import TaskStatus
from bilibili_downloader.gui import main_window
from bilibili_downloader.gui.main_window import (
    _activity_pill_content,
    _apply_activity_button,
)
from bilibili_downloader.gui.resources import load_stylesheet
from bilibili_downloader.gui.resources.styles import contrast_ratio, theme_palette
from bilibili_downloader.gui.resources.theme import ThemeManager
from bilibili_downloader.gui.widgets.components import (
    IconButton,
    WorkspaceTabs,
    paint_raised_selection,
)
from bilibili_downloader.gui.widgets.feedback import FeedbackBar
from tests.test_ui_refresh import restore_theme as restore_theme
from tests.test_workspaces import room as room
from tests.test_workspaces import workspace as workspace


def _pixel_at(image, point):
    ratio = image.devicePixelRatio()
    return image.pixelColor(round(point.x() * ratio), round(point.y() * ratio))


@pytest.mark.parametrize("theme_id", ["star_trail", "bilibili_blue"])
@pytest.mark.parametrize("dark", [False, True])
def test_card_outline_stays_quieter_than_control_boundaries(theme_id, dark):
    colors = theme_palette(dark, theme_id)
    assert contrast_ratio(colors.border, colors.surface) >= 3
    card = contrast_ratio(colors.card_border, colors.surface)
    assert 1.15 <= card < contrast_ratio(colors.border, colors.surface)
    assert contrast_ratio(colors.active_text, colors.surface) >= 4.5


@pytest.mark.parametrize("theme_id", ["star_trail", "bilibili_blue"])
@pytest.mark.parametrize("dark", [False, True])
def test_raised_selection_is_opaque_on_a_busy_background(theme_id, dark):
    colors = theme_palette(dark, theme_id)
    image = QImage(120, 60, QImage.Format_ARGB32_Premultiplied)
    image.fill(QColor("#ff00ff"))
    painter = QPainter(image)
    paint_raised_selection(painter, QRectF(12, 10, 80, 30), colors, dark=dark)
    painter.end()

    assert image.pixelColor(52, 25).name() == colors.surface
    assert image.pixelColor(50, 10).name() == colors.card_border
    assert image.pixelColor(52, 41) != QColor("#ff00ff")
    assert image.pixelColor(112, 8) == QColor("#ff00ff")

    untouched = QImage(120, 60, QImage.Format_ARGB32_Premultiplied)
    untouched.fill(QColor("#ff00ff"))
    painter = QPainter(untouched)
    paint_raised_selection(painter, QRectF(12, 10, 80, 30), colors, progress=0, dark=dark)
    painter.end()
    assert untouched.pixelColor(52, 25) == QColor("#ff00ff")


def test_selected_navigation_uses_the_raised_surface(qapp, qtbot):
    manager = ThemeManager(qapp)
    try:
        manager.set_color_theme("star_trail")
        manager.apply_theme(False)
        button = IconButton("下载", "download", "NavButton")
        button.resize(180, 42)
        qtbot.addWidget(button)
        button.show()
        button.setObjectName("NavButtonActive")
        qtbot.waitUntil(lambda: button._nav_transition.value >= .999)
        image = button.grab().toImage()
        colors = theme_palette(False)
        point = QPoint(button.width() - 20, button.height() // 2)
        assert _pixel_at(image, point).name() == colors.surface
        assert _pixel_at(image, point).name() != colors.subtle_selection

        button.set_compact(True)
        button.resize(72, 42)
        qtbot.waitUntil(lambda: button._nav_transition.value >= .999)
        image = button.grab().toImage()
        point = QPoint(button.width() - 12, button.height() // 2)
        assert _pixel_at(image, point).name() == colors.surface
    finally:
        manager.deleteLater()


def test_workspace_tabs_paint_the_raised_selection(qapp, qtbot):
    manager = ThemeManager(qapp)
    try:
        manager.set_color_theme("star_trail")
        manager.apply_theme(False)
        tabs = WorkspaceTabs()
        tabs.addTab(QPushButton(), "单个解析")
        tabs.addTab(QPushButton(), "批量导入")
        tabs.resize(260, 100)
        qtbot.addWidget(tabs)
        tabs.show()
        tabs.setCurrentIndex(1)
        qapp.processEvents()
        bar = tabs.tabBar()
        rect = bar.tabRect(1)
        image = bar.grab().toImage()
        assert _pixel_at(image, QPoint(rect.left() + 8, rect.center().y())).name() == theme_palette(False).surface
    finally:
        manager.deleteLater()


def test_appearance_preview_uses_the_shared_selection_painter(qapp, qtbot, monkeypatch):
    from bilibili_downloader.gui.widgets import appearance_preview

    manager = ThemeManager(qapp)
    try:
        manager.set_color_theme("star_trail")
        manager.apply_theme(False)
        calls = []
        monkeypatch.setattr(
            appearance_preview,
            "paint_raised_selection",
            lambda *args, **kwargs: calls.append((args, kwargs)),
        )
        preview = appearance_preview.WorkspacePreview("下载", QPixmap(), "star_trail", workspace="download")
        qtbot.addWidget(preview)
        preview.resize(640, 420)
        preview.show()
        qapp.processEvents()
        preview.grab()
        assert len(calls) >= 2
    finally:
        manager.deleteLater()


def test_activity_pill_content_describes_state_without_decorative_bullets():
    speed = 14.2 * 1024**2
    assert _activity_pill_content(
        "下载", "下载中", 3, speed, active=True, unit="项", rate_caption="总速率",
    ) == ("● 下载中 3 · 14.2 MB/s", "下载中，3 项，总速率 14.2 MB/s")
    assert _activity_pill_content(
        "下载", "下载中", 2, speed, active=False, unit="项", rate_caption="总速率",
    ) == ("下载 2", "下载，2 项")
    assert _activity_pill_content(
        "录制", "录制中", 1, 0, active=True, unit="场", rate_caption="写入速率",
    ) == ("● 录制中 1", "录制中，1 场")
    assert "●" not in _activity_pill_content(
        "录制", "录制中", 1, 1024, active=True, unit="场", rate_caption="写入速率",
    )[1]


def test_activity_button_repolishes_only_when_its_tone_changes(qtbot, monkeypatch):
    calls = []
    monkeypatch.setattr(main_window, "repolish", lambda button: calls.append(button))
    button = QPushButton()
    qtbot.addWidget(button)
    _apply_activity_button(button, "下载 1", "下载，1 项", "idle")
    _apply_activity_button(button, "下载 2", "下载，2 项", "idle")
    assert len(calls) == 1
    _apply_activity_button(button, "下载中 2", "下载中，2 项", "active")
    assert len(calls) == 2
    _apply_activity_button(button, "录制中 1", "录制中，1 场", "recording")
    assert len(calls) == 3


def test_activity_buttons_follow_queued_transfer_and_recording_states(workspace):
    window = workspace
    window._download_list._states[1] = TaskStatus.QUEUED
    window._live_controller.service.rows = [room("recording")]
    window._live_controller.refresh()
    window._refresh_activity()

    assert window._download_activity.text() == "下载 1"
    assert window._download_activity.property("activityTone") == "idle"
    assert window._record_activity.property("activityTone") == "recording"
    assert window._record_activity.text().startswith("● 录制中 1")
    assert "写入速率" in window._record_activity.accessibleName()

    window._download_list._states[1] = TaskStatus.DOWNLOADING
    window._download_list.transfer_metrics[1] = TransferMetrics(
        speed_bytes_per_second=14.2 * 1024**2,
    )
    window._refresh_activity()
    assert window._download_activity.text() == "● 下载中 1 · 14.2 MB/s"
    assert window._download_activity.property("activityTone") == "active"
    assert window._download_activity.accessibleName() == "下载中，1 项，总速率 14.2 MB/s"

    window._download_list._states.clear()
    window._download_list.transfer_metrics.clear()
    window._live_controller.service.rows = []
    window._live_controller.refresh()
    window._refresh_activity()
    assert window._download_activity.text() == "下载 0"
    assert window._download_activity.property("activityTone") == "idle"
    assert window._record_activity.text() == "录制 0"
    assert window._record_activity.property("activityTone") == "idle"


def test_status_message_hides_ordinary_widgets_across_theme_changes(qapp, qtbot):
    manager = ThemeManager(qapp)
    try:
        bar = FeedbackBar()
        engine = QLabel("引擎与空间")
        bar.addWidget(engine)
        bar.showMessage("临时消息")
        qtbot.addWidget(bar)
        bar.show()
        qapp.processEvents()
        assert bar.currentMessage() == "临时消息"
        assert not engine.isVisible()

        manager.apply_theme(True)
        qapp.processEvents()
        assert bar.currentMessage() == "临时消息"
        assert not engine.isVisible()

        bar.clearMessage()
        qapp.processEvents()
        assert engine.isVisible()
        bar.showMessage("另一条消息")
        qapp.processEvents()
        assert not engine.isVisible()
    finally:
        manager.deleteLater()


@pytest.mark.parametrize("scale", [1.25, 1.5])
def test_activity_pills_fit_the_compact_status_bar_at_larger_fonts(workspace, qapp, qtbot, scale):
    manager = ThemeManager(qapp, "star_trail", "light")
    try:
        qapp.setStyleSheet(load_stylesheet(False, manager._font_scale * scale, manager._font_family))
        window = workspace
        window.resize(900, 640)
        window.show()
        window._download_list._states[1] = TaskStatus.DOWNLOADING
        window._download_list.transfer_metrics[1] = TransferMetrics(
            speed_bytes_per_second=14.2 * 1024**2,
        )
        window._live_controller.service.rows = [room("recording")]
        window._live_controller.refresh()
        window._refresh_activity()
        buttons = (window._download_activity, window._record_activity)
        # The font stylesheet invalidates several nested layouts at once. On
        # Windows the permanent status widgets can be positioned on a later
        # event-loop turn, so inspect the settled geometry rather than the
        # first synchronous pass.
        qtbot.waitUntil(
            lambda: all(
                button.width() >= button.sizeHint().width()
                and button.visibleRegion().boundingRect().contains(button.rect())
                for button in buttons
            ),
            timeout=3000,
        )
    finally:
        manager.deleteLater()
