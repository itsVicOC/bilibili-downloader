"""Offline regression tests for the redesigned workspaces and issue #43."""

import json
import logging
from pathlib import Path
from threading import Event, get_ident

import httpx
import pytest
from PySide6.QtCore import Qt

from bilibili_downloader.api import endpoints
from bilibili_downloader.api.client import BilibiliAPIClient
from bilibili_downloader.core.downloader import StreamDownloader, TransferMetrics
from bilibili_downloader.core.ffmpeg import FFmpegManager
from bilibili_downloader.core.models import (
    DownloadItem,
    StreamInfo,
    TaskStatus,
    VideoInfo,
    VideoPage,
)
from bilibili_downloader.gui.clipboard_controller import ClipboardController
from bilibili_downloader.gui.settings_sections import SettingsSection
from bilibili_downloader.gui.widgets.recent_sources import RecentSources
from tests.test_clipboard_monitor import Clipboard
from tests.test_workspaces import room
from tests.test_workspaces import workspace as workspace


def test_quick_stream_choices_follow_resolved_specs_and_show_known_size(workspace, qtbot):
    workspace.resize(900, 640)
    workspace.show()
    info = VideoInfo(bvid="BV1GJ411x7h7", title="示例", cid=42)
    audio = StreamInfo(id=30280, size=1024**2)
    workspace._on_resolve_success(info, [
        StreamInfo(id=80, codecid=7),
        StreamInfo(id=80, codecid=13, size=2 * 1024**2),
    ], [audio], True)
    assert [button.text() for button in workspace._quick_codec.buttons] == ["AVC", "AV1"]
    av1 = workspace._quick_codec.buttons[1]
    qtbot.keyClick(av1, Qt.Key_Space)
    assert av1.isChecked()
    assert workspace._codec_combo.currentData() == 13
    assert "约 3.0 MB" in workspace._download_actions.status.text()
    workspace._codec_combo.setCurrentIndex(0)
    assert not av1.isChecked()
    assert "MB" not in workspace._download_actions.status.text()


@pytest.mark.parametrize("endpoint", [endpoints.NAV_ENDPOINT, endpoints.PLAYURL_ENDPOINT])
def test_issue_43_stops_and_restores_safe_diagnostics(workspace, monkeypatch, caplog, endpoint):
    attempts = []

    def respond(request):
        path = request.url.path
        cookies = request.headers.get("Cookie", "")
        if path == endpoint and "SESSDATA=manual-fixture" in cookies:
            return httpx.Response(412, content=b"private-response-body")
        if path == endpoints.NAV_ENDPOINT:
            return httpx.Response(200, json={"code": 0, "data": {"wbi_img": {
                "img_url": "https://i0.hdslb.com/abcdefghijklmnopqrstuvwxyz012345.png",
                "sub_url": "https://i0.hdslb.com/012345abcdefghijklmnopqrstuvwxyz.png",
            }}})
        assert path == endpoints.PLAYURL_ENDPOINT and "SESSDATA=qr-fixture" in cookies
        return httpx.Response(200, json={"code": 0, "data": {"dash": {
            "video": [{"id": 80, "codecid": 12, "baseUrl": "https://cdn.bilivideo.com/video"}],
            "audio": [{"id": 30280, "baseUrl": "https://cdn.bilivideo.com/audio"}],
        }}})

    def use_transport(client, credential):
        client._client.close()
        client._client = httpx.Client(
            base_url=endpoints.BASE_URL, cookies={"SESSDATA": credential},
            transport=httpx.MockTransport(respond),
        )

    use_transport(workspace._api_client, "manual-fixture")
    output = Path(workspace._settings.output_dir)
    item = DownloadItem(video_info=VideoInfo(bvid="BV1GJ411x7h7", cid=42, title="示例"), output_dir=str(output))
    repo, table = workspace._task_repository, workspace._download_list
    task_id = repo.add(item, TaskStatus.PAUSED)
    table.add_item(item, download_id=task_id, status=TaskStatus.PAUSED)
    monkeypatch.setattr(workspace._download_pool, "start", attempts.append)
    workspace._show_tasks(0)
    table.setCurrentCell(table._row_for(task_id), 0)
    caplog.set_level(logging.ERROR)
    workspace._on_retry_download(task_id)
    attempts.pop().run()
    record = repo.get(task_id)
    assert record.status == TaskStatus.FAILED and record.progress == 0
    assert record.item.error_category == "rate_limit" and record.item.retry_at is None
    assert task_id not in workspace._retry_pending
    assert not list(output.iterdir())
    assert endpoint in record.error and "重新扫码" in record.error and "HTTP 412" in record.error
    for secret in ("api.bilibili.com", "w_rid", "manual-fixture", "private-response-body"):
        assert secret not in record.error and secret not in caplog.text
    assert endpoint not in table.item(table._row_for(task_id), 3).text()
    assert endpoint in workspace._task_page.download_detail.toPlainText()

    table.remove_item(task_id)
    workspace._restore_tasks()
    table.setCurrentCell(table._row_for(task_id), 0)
    assert endpoint in workspace._task_page.download_detail.toPlainText()

    def transfer(self, _stream, dest, report):
        dest.write_bytes(b"fixture-media")
        self._transfer_metrics = TransferMetrics(13, 13)
        report(1)

    def merge(video_path, _audio_path, target, **_kwargs):
        target.write_bytes(video_path.read_bytes())
        return True, ""

    monkeypatch.setattr(StreamDownloader, "_download_stream", transfer)
    monkeypatch.setattr(FFmpegManager, "merge_streams", staticmethod(merge))
    fresh = BilibiliAPIClient(sessdata="qr-fixture")
    use_transport(fresh, "qr-fixture")
    monkeypatch.setattr(workspace, "_create_api_client", lambda: fresh)
    workspace._replace_api_client()
    workspace._on_retry_download(task_id)
    attempts.pop().run()
    record = repo.get(task_id)
    assert record.status == TaskStatus.COMPLETED and Path(record.output_path).is_file()


def test_resolved_parts_control_footer_and_recent_history(workspace, qtbot, monkeypatch):
    workspace.resize(900, 640)
    workspace.show()
    assert not workspace._download_footers.isVisible()
    candidates = [VideoPage(cid=n, page=n, part=f"演示 {n}") for n in range(1, 4)]
    info = VideoInfo(bvid="BV1GJ411x7h7", cid=1, title="三段", pages=candidates)
    workspace._on_resolve_success(info, [], [], False)
    assert workspace._download_footers.isVisible()
    parts = workspace._inline_pages
    parts.search.setText("演示 2")
    assert parts.selection.state.selected == {1, 2, 3}
    parts.selection.clear()
    assert not workspace._download_footers.isVisible()
    monkeypatch.setattr(workspace._service_pool, "start", lambda _worker: None)
    parts.selection.select_visible()
    assert [entry.cid for entry in workspace._selected_video_infos()] == [2]
    assert workspace._download_footers.isVisible()

    history = RecentSources(workspace._recent_sources._path)
    qtbot.addWidget(history)
    assert list(history._entries.items()) == [(info.canonical_url, info.title)]
    with qtbot.waitSignal(history.parse_requested) as signal:
        history._rows.itemAt(0).widget().layout().itemAt(1).widget().click()
    assert signal.args == [info.canonical_url]
    history._clear()
    assert json.loads(history._path.read_text()) == {"entries": []}


def test_transient_failure_still_schedules_retry(workspace, monkeypatch):
    client = workspace._api_client
    client._client.close()
    client._client = httpx.Client(
        base_url=endpoints.BASE_URL,
        transport=httpx.MockTransport(lambda _request: httpx.Response(503)),
    )
    item = DownloadItem(video_info=VideoInfo(bvid="BV1GJ411x7h7", cid=42))
    repo, table = workspace._task_repository, workspace._download_list
    task = repo.add(item, TaskStatus.PAUSED)
    table.add_item(item, download_id=task, status=TaskStatus.PAUSED)
    attempts = []
    monkeypatch.setattr(workspace._download_pool, "start", attempts.append)
    workspace._on_retry_download(task)
    attempts.pop().run()
    record = repo.get(task)
    assert record.status == TaskStatus.QUEUED and record.item.retry_count == 1
    assert task in workspace._retry_pending


def test_clipboard_offer_moves_into_download_without_consuming_source(workspace, qtbot):
    workspace.show()
    workspace._show_tasks(0)
    clipboard = Clipboard()
    controller = ClipboardController(workspace, clipboard=clipboard, foreground=lambda: True)
    workspace._clipboard = controller
    try:
        clipboard.set("https://www.bilibili.com/video/BV1GJ411x7h7")
        controller.check()
        assert controller.prompt.parentWidget() == workspace._workspace_pages
        workspace._show_workspace(0)
        assert workspace._workspace_layout.indexOf(controller.prompt) == 0
        assert controller.prompt.confirm.text() == "填入并解析"
        assert not workspace._url_input.text()
        controller.prompt.ignore.click()
        assert not controller.prompt.isVisible()
    finally:
        controller.dispose()
        workspace._clipboard = None


def test_task_context_live_tabs_and_slot_target(workspace, qtbot, monkeypatch):
    workspace.resize(900, 640)
    workspace.show()
    workspace._show_tasks(0)
    page, table = workspace._task_page, workspace._download_list
    task = table.add_item(DownloadItem(video_info=VideoInfo(bvid="BV1GJ411x7h7", title="演示")))
    page.search.setText("演示")
    table.selection.toggle(task)
    assert not page.search.isVisible() and page.selection_bar.isVisible()
    table.selection.clear()
    assert page.search.isVisible() and page.search.text() == "演示"
    table.setCurrentCell(table._row_for(task), 0)
    qtbot.waitUntil(lambda: all(
        value.visibleRegion().boundingRect().contains(value.rect()) for value in page.download_detail.values
    ))

    live = workspace._live_page
    workspace._live_controller.service.rows = [room(enabled=False, room_id=3), room(enabled=True, room_id=4)]
    workspace._live_controller.refresh()
    workspace._record_activity.click()
    assert live.tabs.currentIndex() == 0
    assert live.tabs.tabText(1) == "关注的主播"
    toggle = live.rooms.cellWidget(0, 4)
    monkeypatch.setattr(live, "_confirm_copyright", lambda: True)
    toggle.click()
    assert workspace._live_controller.service.commands[-1] == ("enable", {"room_id": 3})
    workspace._show_tasks(2)
    assert live.tabs.currentWidget() is page.history_page
    assert page.history.isVisible() or page._history_stack.currentIndex() == 1

    def unavailable(_path):
        raise FileNotFoundError("录制引擎未安装")

    monkeypatch.setattr("bilibili_downloader.gui.widgets.live_page.find_recorder", unavailable)
    live.show_rooms()
    live.check_engine()
    assert live.engine_notice.action.isVisible()
    live.engine_notice.action.click()
    assert workspace._settings_page.current_section == SettingsSection.TOOLS


def test_recording_rate_plot_shows_real_samples_and_resets_between_sessions(workspace, monkeypatch):
    live = workspace._live_page
    stamp = iter((100.0, 101.0, 102.0))
    monkeypatch.setattr("bilibili_downloader.gui.widgets.live_page.monotonic", lambda: next(stamp, 102.0))
    first = room("recording", room_id=3) | {"session_id": "first", "speed": 1024}
    live._update_rows([first])
    live.select_room(3)
    live._update_rows([first | {"speed": 3072}])
    assert live._rate_chart._samples == ((100.0, 1024), (101.0, 3072))
    live._update_rows([first | {"session_id": "second", "speed": 2048}])
    assert live._rate_chart._samples == ((102.0, 2048),)


def test_workstation_probe_does_not_run_on_the_gui_thread(workspace, qtbot, monkeypatch):
    workspace.show()
    entered, release = Event(), Event()
    threads = []

    def probe(*_args):
        threads.append(get_ident())
        entered.set()
        release.wait(3)
        return 20 * 1024**3, True, False

    qtbot.waitUntil(lambda: workspace._workstation_pending is None)
    monkeypatch.setattr("bilibili_downloader.gui.main_window._probe_workstation", probe)
    workspace._workstation_checked_at = 0
    workspace._refresh_workstation_status()
    try:
        qtbot.waitUntil(entered.is_set)
        assert threads != [get_ident()]
        assert workspace._show_workspace(1)
    finally:
        release.set()
    qtbot.waitUntil(lambda: "20.0 GB" in workspace._workstation_status.text())
    workspace._status_bar.clearMessage()
    assert workspace._workstation_status.isVisible()
