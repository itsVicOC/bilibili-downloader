"""Tests for stream downloader retry helpers."""

import logging
from types import SimpleNamespace

import httpx
import pytest

from bilibili_downloader.api.client import BilibiliAPIClient
from bilibili_downloader.core import downloader as downloader_module
from bilibili_downloader.core.downloader import (
    StreamDownloader,
    _create_ssl_context,
    _reserved_download_cache,
    _reserved_output_path,
    _response_total_size,
    _stream_urls,
)
from bilibili_downloader.core.errors import classify_error
from bilibili_downloader.core.models import (
    DownloadItem,
    OutputMode,
    StreamInfo,
    VideoInfo,
)
from bilibili_downloader.utils.network import UntrustedResourceURLError


def test_media_ssl_context_loads_bundled_certifi_ca(monkeypatch, tmp_path):
    ca_bundle = tmp_path / "cacert.pem"
    expected_context = object()
    observed = {}

    monkeypatch.setattr(downloader_module.certifi, "where", lambda: str(ca_bundle))

    def fake_create_default_context(*, cafile=None):
        observed["cafile"] = cafile
        return expected_context

    monkeypatch.setattr(
        downloader_module.ssl,
        "create_default_context",
        fake_create_default_context,
    )

    assert _create_ssl_context() is expected_context
    assert observed["cafile"] == str(ca_bundle)


def test_stream_urls_deduplicates_base_and_backups():
    stream = StreamInfo(base_url="base", backup_url=["base", "backup", "backup"])

    assert _stream_urls(stream) == ["base", "backup"]


def test_download_stream_falls_back_to_backup_url(monkeypatch, tmp_path):
    downloader = StreamDownloader(api_client=object(), output_dir=str(tmp_path), max_retries=1)
    calls = []

    def fake_download_url(client, url, dest, progress_callback, **_kwargs):
        calls.append(url)
        if url == "base":
            raise OSError("primary failed")
        progress_callback(1.0)

    monkeypatch.setattr(downloader, "_download_url", fake_download_url)

    downloader._download_stream(
        StreamInfo(base_url="base", backup_url=["backup"]),
        tmp_path / "video.m4s",
        lambda progress: None,
    )

    assert calls == ["base", "backup"]


def test_download_stream_skips_untrusted_primary_url(monkeypatch, tmp_path):
    downloader = StreamDownloader(
        api_client=object(), output_dir=str(tmp_path), max_retries=1
    )
    calls = []

    def fake_download_url(client, url, dest, progress_callback, **_kwargs):
        calls.append(url)
        if url == "https://mcdn.bilivideo.cn:8082/audio.m4s":
            raise UntrustedResourceURLError("仅允许 HTTPS 443 地址")
        progress_callback(1.0)

    monkeypatch.setattr(downloader, "_download_url", fake_download_url)

    downloader._download_stream(
        StreamInfo(
            base_url="https://mcdn.bilivideo.cn:8082/audio.m4s",
            backup_url=["https://upos-sz.bilivideo.com/audio.m4s"],
        ),
        tmp_path / "audio.m4s",
        lambda _progress: None,
    )

    assert calls == [
        "https://mcdn.bilivideo.cn:8082/audio.m4s",
        "https://upos-sz.bilivideo.com/audio.m4s",
    ]


@pytest.mark.parametrize("redirect", [False, True])
def test_download_stream_accepts_akamai_without_leaking_auth_cookies(
    monkeypatch, tmp_path, redirect
):
    signed_url = (
        "https://upos-hz-mirrorakam.akamaized.net/video.m4s"
        "?deadline=1&token=test%2Fsignature%2Bvalue"
    )
    initial_url = "https://upos-sz.bilivideo.com/video.m4s" if redirect else signed_url
    requests = []

    def handler(request):
        requests.append(request)
        if redirect and str(request.url) == initial_url:
            return httpx.Response(302, headers={"location": signed_url})
        assert str(request.url) == signed_url
        return httpx.Response(200, content=b"media")

    api_client = BilibiliAPIClient(
        auth_cookies={"SESSDATA": "session-secret", "bili_jct": "csrf-secret"}
    )
    monkeypatch.setattr(
        downloader_module.httpx, "HTTPTransport",
        lambda **_kwargs: httpx.MockTransport(handler),
    )
    downloader = StreamDownloader(api_client, str(tmp_path), max_retries=1)
    dest = tmp_path / "video.m4s"
    progress = []
    try:
        downloader._download_stream(StreamInfo(base_url=initial_url), dest, progress.append)
    finally:
        api_client.close()

    assert dest.read_bytes() == b"media"
    assert progress[-1] == 1.0
    expected_urls = [initial_url, signed_url] if redirect else [signed_url]
    assert [str(request.url) for request in requests] == expected_urls
    for request in requests:
        assert "cookie" not in request.headers
        assert request.headers["referer"] == "https://www.bilibili.com/"


def test_download_failure_log_does_not_expose_signed_url(
    monkeypatch, tmp_path, caplog
):
    signed_url = (
        "https://upos-sz.bilivideo.com/video.m4s?deadline=1&token=secret"
    )
    downloader = StreamDownloader(
        api_client=object(), output_dir=str(tmp_path), max_retries=1
    )

    def fail(*_args, **_kwargs):
        raise OSError(f"request failed for {signed_url}")

    monkeypatch.setattr(downloader, "_download_url", fail)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(RuntimeError, match="下载失败"):
            downloader._download_stream(
                StreamInfo(base_url=signed_url),
                tmp_path / "video.m4s",
                lambda _progress: None,
            )

    assert "upos-sz.bilivideo.com" in caplog.text
    assert "token=secret" not in caplog.text


def test_invalid_media_candidates_are_tried_once(tmp_path, caplog):
    api = BilibiliAPIClient()
    try:
        downloader = StreamDownloader(api, str(tmp_path), max_retries=5)
        stream = StreamInfo(
            base_url="https://[bad",
            backup_url=["https://a.bilivideo.cn:4483/video.m4s?token=private"],
        )
        with caplog.at_level(logging.DEBUG, logger=downloader_module.__name__):
            with pytest.raises(RuntimeError) as failure:
                downloader._download_stream(stream, tmp_path / "video.m4s", [].append)
    finally:
        api.close()

    attempts = [r for r in caplog.records if r.name == downloader_module.__name__]
    assert len(attempts) == 2
    assert all("attempt 1 " in record.getMessage() for record in attempts)
    message = classify_error(failure.value).user_message
    assert "4483" in message and "重新解析" in message
    assert "private" not in message + caplog.text
    assert not (tmp_path / "video.m4s").exists()


def test_download_stream_requires_at_least_one_url(tmp_path):
    downloader = StreamDownloader(api_client=object(), output_dir=str(tmp_path), max_retries=1)

    with pytest.raises(RuntimeError, match="流地址为空"):
        downloader._download_stream(StreamInfo(), tmp_path / "video.m4s", lambda progress: None)


def test_response_total_size_ignores_invalid_content_length():
    class Response:
        status_code = 200
        headers = {"content-length": "not-a-number"}

    assert _response_total_size(Response(), 0) == 0


def test_transfer_metrics_report_speed_and_eta_before_completion(tmp_path):
    request = httpx.Request(
        "GET", "https://upos-sz.bilivideo.com/video.m4s"
    )
    response = httpx.Response(
        200,
        headers={"content-length": str(128 * 1024)},
        content=b"x" * (128 * 1024),
        request=request,
    )
    downloader = StreamDownloader(api_client=object(), output_dir=str(tmp_path))
    observed = []

    downloader._write_response(
        response,
        tmp_path / "video.m4s",
        0,
        lambda _progress: observed.append(downloader.transfer_metrics),
    )

    assert any(metric.speed_bytes_per_second > 0 for metric in observed)
    assert any(metric.eta_seconds is not None for metric in observed)
    assert downloader.transfer_metrics.downloaded_bytes == 128 * 1024


def test_disk_space_preflight_rejects_insufficient_capacity(monkeypatch, tmp_path):
    downloader = StreamDownloader(api_client=object(), output_dir=str(tmp_path))
    monkeypatch.setattr(
        "bilibili_downloader.core.downloader.shutil.disk_usage",
        lambda _path: SimpleNamespace(free=1),
    )

    with pytest.raises(RuntimeError, match="磁盘空间不足"):
        downloader._ensure_disk_space(
            60,
            StreamInfo(bandwidth=8_000_000),
            StreamInfo(bandwidth=192_000),
        )


def test_retry_wait_is_cancellable(tmp_path):
    downloader = StreamDownloader(api_client=object(), output_dir=str(tmp_path))
    downloader.cancel()

    with pytest.raises(RuntimeError, match="cancelled"):
        downloader._wait_for_retry(1.0)


def test_output_path_reservation_avoids_existing_and_concurrent_files(tmp_path):
    requested = tmp_path / "episode.mp4"
    requested.write_bytes(b"existing")

    with _reserved_output_path(requested) as first:
        with _reserved_output_path(requested) as second:
            assert first.name == "episode (2).mp4"
            assert second.name == "episode (3).mp4"


def test_download_cache_is_stable_and_audio_specific(tmp_path):
    base = DownloadItem(video_info=VideoInfo(bvid="BV1xx", cid=123))
    alternate_audio = base.model_copy(update={"selected_audio_quality": 30216})

    with _reserved_download_cache(tmp_path, base) as first:
        first_path = first
    with _reserved_download_cache(tmp_path, base) as second:
        second_path = second
    with _reserved_download_cache(tmp_path, alternate_audio) as third:
        third_path = third

    assert first_path == second_path
    assert third_path != first_path


@pytest.mark.parametrize(
    "source_url",
    [
        "https://upos-sz.bilivideo.com/video.m4s",
        "https://upos-hz-mirrorakam.akamaized.net/video.m4s",
    ],
)
def test_download_url_rejects_redirect_to_untrusted_host(tmp_path, source_url):
    requested_urls = []

    def handler(request):
        requested_urls.append(str(request.url))
        return httpx.Response(
            302,
            headers={"location": "https://example.org/private"},
            request=request,
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    downloader = StreamDownloader(api_client=object(), output_dir=str(tmp_path))
    try:
        with pytest.raises(ValueError, match="不受信任"):
            downloader._download_url(
                client,
                source_url,
                tmp_path / "video.m4s",
                lambda _progress: None,
            )
    finally:
        client.close()
    assert requested_urls == [source_url]


def test_write_response_resumes_valid_partial_content(tmp_path):
    request = httpx.Request("GET", "https://upos-sz.bilivideo.com/video.m4s")
    response = httpx.Response(
        206,
        headers={"content-range": "bytes 3-5/6"},
        content=b"def",
        request=request,
    )
    dest = tmp_path / "video.m4s"
    dest.write_bytes(b"abc")
    downloader = StreamDownloader(api_client=object(), output_dir=str(tmp_path))

    downloader._write_response(response, dest, 3, lambda _progress: None)

    assert dest.read_bytes() == b"abcdef"


def test_write_response_rejects_mismatched_partial_range(tmp_path):
    request = httpx.Request("GET", "https://upos-sz.bilivideo.com/video.m4s")
    response = httpx.Response(
        206,
        headers={"content-range": "bytes 2-4/6"},
        content=b"cde",
        request=request,
    )
    dest = tmp_path / "video.m4s"
    dest.write_bytes(b"abc")
    downloader = StreamDownloader(api_client=object(), output_dir=str(tmp_path))

    with pytest.raises(httpx.ProtocolError, match="续传起点"):
        downloader._write_response(response, dest, 3, lambda _progress: None)

    assert dest.read_bytes() == b"abc"


def test_download_stream_reuses_only_matching_completion_marker(
    monkeypatch, tmp_path
):
    downloader = StreamDownloader(api_client=object(), output_dir=str(tmp_path))
    dest = tmp_path / "video.m4s"
    marker = tmp_path / "video.m4s.complete"
    dest.write_bytes(b"complete")
    marker.write_text(str(dest.stat().st_size), encoding="ascii")
    calls = []
    monkeypatch.setattr(
        downloader,
        "_download_url",
        lambda *_args, **_kwargs: calls.append("downloaded"),
    )

    downloader._download_stream(
        StreamInfo(base_url="https://upos-sz.bilivideo.com/video.m4s"),
        dest,
        lambda _progress: None,
    )
    assert calls == []

    dest.write_bytes(b"changed")
    downloader._download_stream(
        StreamInfo(base_url="https://upos-sz.bilivideo.com/video.m4s"),
        dest,
        lambda _progress: None,
    )
    assert calls == ["downloaded"]


def test_audio_only_download_skips_video_and_remuxes(monkeypatch, tmp_path):
    class FakeAPI:
        def get_play_url(self, **_kwargs):
            return {
                "video_streams": [StreamInfo(id=80, base_url="video")],
                "audio_streams": [StreamInfo(id=30251, base_url="audio")],
            }

    downloader = StreamDownloader(FakeAPI(), str(tmp_path))
    downloaded = []

    def fake_download(stream, destination, callback):
        downloaded.append(stream.base_url)
        destination.write_bytes(b"media")
        callback(1.0)

    def fake_remux(audio, output, **_kwargs):
        assert audio.read_bytes() == b"media"
        output.write_bytes(b"audio-only")
        return True, "ok"

    monkeypatch.setattr(downloader, "_download_stream", fake_download)
    monkeypatch.setattr(
        "bilibili_downloader.core.downloader.FFmpegManager.remux_audio",
        fake_remux,
    )
    item = DownloadItem(
        video_info=VideoInfo(bvid="BV1GJ411x7h7", cid=1, title="Song"),
        output_mode=OutputMode.AUDIO,
    )

    output = downloader.download(item, lambda _progress, _text: None)

    assert downloaded == ["audio"]
    assert output.endswith("Song.flac")
    assert (tmp_path / "Song.flac").read_bytes() == b"audio-only"
