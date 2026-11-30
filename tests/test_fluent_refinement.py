"""Content, focus and action regressions for the third Fluent refinement."""

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QApplication, QBoxLayout, QMessageBox, QPushButton

from bilibili_downloader.core.models import (
    DownloadItem,
    OutputMode,
    TaskStatus,
    VideoInfo,
)
from bilibili_downloader.gui.resources.styles import UI_METRICS
from bilibili_downloader.gui.resources.theme import ThemeManager
from bilibili_downloader.gui.widgets.download_list import DownloadListWidget
from tests.test_ui_refresh import restore_theme as restore_theme
from tests.test_workspaces import workspace as workspace


def flush():
    for _ in range(6):
        QApplication.processEvents()


def resolve(window, title="城市夜航"):
    window._url_input.setText("BV1DEMO2026A")
    window._on_resolve_success(VideoInfo(bvid="BV1DEMO2026A", title=title), [], [], True)


@pytest.mark.parametrize("theme_id", ["star_trail", "bilibili_blue"])
@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("height", [840, 860])
def test_resolved_download_is_complete_in_standard_window(workspace, qapp, qtbot, theme_id, dark, height):
    theme = ThemeManager(qapp, theme_id, "dark" if dark else "light")
    resolve(workspace)
    workspace.resize(1320, height)
    workspace.show()
    flush()
    assert workspace._resolve_btn.text() == "重新解析"
    assert workspace._hero.isHidden()
    assert workspace._resolved_source_row.isVisible()
    assert workspace._resolved_source_row.height() < 52
    cover = workspace._video_info._cover_label
    assert 160 <= cover.width() <= 176
    assert cover.mapTo(workspace._video_info, QPoint()).x() < workspace._video_info._title_label.mapTo(workspace._video_info, QPoint()).x()
    assert workspace._workspace_scroll.horizontalScrollBar().maximum() == 0
    for control in (workspace._video_info, workspace._choose_pages_btn, workspace._quality_combo,
                    workspace._output_summary,
                    workspace._danmaku_check, workspace._subtitle_check,
                    workspace._all_subtitles_check, workspace._cover_check,
                    workspace._metadata_check, workspace._download_btn):
        # The body may scroll with the platform's font metrics; each field must
        # remain fully reachable while the fixed queue action stays visible.
        if workspace._workspace_scroll.widget().isAncestorOf(control):
            workspace._workspace_scroll.ensureWidgetVisible(control, 0, 8)
        qtbot.waitUntil(lambda: control.visibleRegion().boundingRect().contains(control.rect()), timeout=1000)
        assert workspace._download_btn.visibleRegion().boundingRect().contains(workspace._download_btn.rect())
    theme.deleteLater()


def test_resolved_source_can_be_edited_without_losing_selection_until_changed(workspace, qtbot):
    source = workspace._url_input
    source.setText("BV1GJ411x7h7")
    resolve(workspace)
    workspace.resize(900, 640)
    workspace.show()
    flush()
    assert workspace._hero.isHidden()
    assert workspace._resolved_source.toolTip() == source.text()
    old = workspace._current_video
    workspace._focus_download_input()
    assert source.isVisible() and source.selectedText() == source.text()
    workspace._collapse_source.click()
    assert workspace._current_video is old and workspace._download_btn.isEnabled()
    workspace._edit_source.click()
    qtbot.keyClicks(source, "BV1xxx")
    assert not workspace._download_btn.isEnabled() and workspace._current_video is None
    assert workspace._hero.isVisible() and workspace._resolved_source_row.isHidden()


def test_reflow_uses_viewport_and_preserves_controls_selection_and_audio_mode(workspace):
    resolve(workspace, "非常长的作品标题🌠" * 35)
    workspace._output_mode_combo.setCurrentIndex(workspace._output_mode_combo.findData(OutputMode.AUDIO))
    workspace._danmaku_check.setChecked(True)
    original = tuple(workspace._download_fields._rows)
    workspace.show()
    flush()
    workspace._output_summary.setSelection(2, 5)
    selected = workspace._output_summary.selectedText()
    for size in ((1320, 860), (900, 640), (1120, 760), (1320, 860)):
        workspace.resize(*size)
        flush()
        split = workspace._output_sections
        wide = split.width() >= 920
        assert split.row.direction() == (QBoxLayout.LeftToRight if wide else QBoxLayout.TopToBottom)
        assert workspace._download_fields._columns == (2 if workspace._download_fields.width() >= 560 else 1)
        assert tuple(workspace._download_fields._rows) == original
        assert workspace._output_summary.selectedText() == selected
        assert workspace._audio_combo.parentWidget() is workspace._audio_common_host
        assert not workspace._quality_combo.isEnabled()
        assert workspace._danmaku_check.isChecked()
        assert workspace._workspace_scroll.horizontalScrollBar().maximum() == 0
        title = workspace._video_info._title_label
        assert title.height() <= title.fontMetrics().lineSpacing() * 2
        assert title.toolTip() == "非常长的作品标题🌠" * 35
        # Painting very long UTF-16 text must not split an emoji surrogate pair.
        assert not title.grab().isNull()


@pytest.mark.parametrize("mode", [OutputMode.VIDEO, OutputMode.AUDIO])
def test_directory_follows_extras_in_keyboard_order(workspace, qtbot, mode):
    resolve(workspace)
    workspace._output_mode_combo.setCurrentIndex(workspace._output_mode_combo.findData(mode))
    workspace._configuration.advanced.set_expanded(True)
    workspace.show()
    flush()
    QApplication.setActiveWindow(workspace)
    workspace._metadata_check.setFocus()
    qtbot.keyClick(workspace._metadata_check, Qt.Key_Tab)
    assert QApplication.focusWidget() is workspace._configuration.advanced.toggle
    sequence = ([workspace._codec_combo, workspace._audio_combo, workspace._aspect_combo]
                if mode == OutputMode.VIDEO else [])
    sequence += [workspace._match_policy, workspace._configuration_review,
                 workspace._output_summary, workspace._download_actions.directory_button]
    for control in sequence:
        qtbot.keyClick(QApplication.focusWidget(), Qt.Key_Tab)
        assert QApplication.focusWidget() is control


def test_policy_keyboard_route_with_text_only_system_tabs(workspace, qtbot, qapp):
    hints = qapp.styleHints()
    original = hints.tabFocusBehavior()
    try:
        hints.setTabFocusBehavior(Qt.TabFocusTextControls)
        resolve(workspace)
        workspace._configuration.advanced.set_expanded(True)
        workspace.show()
        flush()
        QApplication.setActiveWindow(workspace)
        workspace._configuration.advanced.toggle.setFocus()
        sequence = [workspace._codec_combo, workspace._audio_combo,
                    workspace._aspect_combo, workspace._match_policy]
        for control in sequence:
            qtbot.keyClick(QApplication.focusWidget(), Qt.Key_Tab)
            assert QApplication.focusWidget() is control
        for control in [workspace._aspect_combo, workspace._audio_combo,
                        workspace._codec_combo, workspace._configuration.advanced.toggle,
                        workspace._metadata_check]:
            qtbot.keyClick(QApplication.focusWidget(), Qt.Key_Backtab)
            assert QApplication.focusWidget() is control
    finally:
        hints.setTabFocusBehavior(original)


def test_settings_bar_stays_compact_and_actions_remain_visible(workspace):
    workspace.resize(900, 640)
    workspace._show_workspace(3)
    workspace.show()
    flush()
    panel = workspace._settings_page
    before = panel._action_bar.geometry()
    panel._path_template.setText("draft/{title}")
    flush()
    assert panel.dirty
    assert panel._action_bar.geometry() == before
    assert before.height() == UI_METRICS.settings_bar_height
    for control in (panel._draft_label, panel._reset_btn, panel._save_btn):
        rect = QRect(control.mapTo(panel._action_bar, QPoint()), control.size())
        assert panel._action_bar.rect().contains(rect)
    panel.load_settings(panel._settings)


def test_row_menu_retains_task_identity_after_row_removal(qtbot):
    table = DownloadListWidget()
    qtbot.addWidget(table)
    deleted, retried = [], []
    table.delete_requested.connect(deleted.append)
    table.retry_requested.connect(retried.append)
    for task_id in (10, 20):
        table.add_item(DownloadItem(video_info=VideoInfo(bvid=f"BV{task_id}")),
                       download_id=task_id, status=TaskStatus.FAILED)
    table.remove_item(10)
    controls = table.cellWidget(0, 4).findChildren(QPushButton)
    assert [button.text() for button in controls] == ["重试", "更多"]
    controls[0].click()
    controls[1].menu().actions()[0].trigger()
    assert retried == deleted == [20]


def test_bulk_menu_keeps_filter_scope_and_context_toolbar_fits(workspace, monkeypatch):
    monkeypatch.setattr(QMessageBox, "exec", lambda _: QMessageBox.Yes)
    page = workspace._task_page
    for task_id, state in ((1, TaskStatus.COMPLETED), (2, TaskStatus.PAUSED)):
        workspace._download_list.add_item(DownloadItem(video_info=VideoInfo(bvid=f"BV{task_id}")),
                                          download_id=task_id, status=state)
    page.filter.setCurrentIndex(page.filter.findData("paused"))
    page.refresh_downloads()
    assert not page._clear_completed_action.isEnabled()
    assert page._visible_bulk_actions[-1].isEnabled()
    page.filter.setCurrentIndex(page.filter.findData("all"))
    assert page._clear_completed_action.isEnabled()
    called = []
    page.clear_completed_requested.connect(lambda: called.append(True))
    page._clear_completed_action.trigger()
    assert called == [True]
    assert 1 not in workspace._download_list._states
    assert 2 in workspace._download_list._states
    workspace._show_workspace(2)
    workspace.show()
    flush()
    bar = page._download_tools
    # Exercise wrapping independently of the main window's 900px minimum.
    bar.setFixedWidth(540)
    flush()
    assert bar._filters.isVisible() and not bar._actions.isVisible()
    workspace._download_list.selection.toggle(2)
    flush()
    assert bar.wrapped and bar._actions.isVisible() and not bar._filters.isVisible()
    for button in bar.findChildren(QPushButton):
        if not button.isVisible():
            continue
        rect = QRect(button.mapTo(bar, QPoint()), button.size())
        assert bar.rect().contains(rect), (button.text(), rect, bar.rect())
