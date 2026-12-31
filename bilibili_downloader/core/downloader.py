"""DASH stream downloader with FFmpeg merge support."""

import hashlib
import logging
import re
import shutil
import ssl
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlsplit

import certifi
import httpx

from bilibili_downloader.api.client import BilibiliAPIClient
from bilibili_downloader.api.endpoints import USER_AGENT
from bilibili_downloader.core.ffmpeg import FFmpegManager
from bilibili_downloader.core.models import (
    DownloadItem,
    OutputMode,
    StreamInfo,
    VideoQuality,
)
from bilibili_downloader.utils.network import (
    UntrustedResourceURLError,
    trusted_media_url,
)

logger = logging.getLogger(__name__)

# Standard headers for stream download
STREAM_HEADERS = {
    "User-Agent": USER_AGENT,
    "Referer": "https://www.bilibili.com/",
}

CHUNK_SIZE = 8192
RANGE_CHUNK_SIZE = 4 * 1024 * 1024
MAX_RETRIES = 5


def _create_ssl_context() -> ssl.SSLContext:
    """Create a TLS context backed by the CA bundle shipped with the app."""
    return ssl.create_default_context(cafile=certifi.where())


SSL_CONTEXT = _create_ssl_context()
_OUTPUT_PATH_LOCK = threading.Lock()
_RESERVED_OUTPUT_PATHS: set[Path] = set()
_CACHE_PATH_LOCK = threading.Lock()
_RESERVED_CACHE_PATHS: set[Path] = set()


@dataclass(frozen=True)
class TransferMetrics:
    downloaded_bytes: int = 0
    total_bytes: int = 0
    speed_bytes_per_second: float = 0.0
    eta_seconds: Optional[int] = None


@dataclass
class _StreamTransfer:
    expected_total: Optional[int] = None
    started_at: Optional[float] = None
    started_bytes: int = 0


class _ResponseBodyError(httpx.ProtocolError):
    """A validated media response stopped before its body was complete."""


class StreamDownloader:
    """Downloads DASH video/audio streams and merges with FFmpeg."""

    def __init__(
        self,
        api_client: BilibiliAPIClient,
        output_dir: str,
        max_retries: int = MAX_RETRIES,
        ffmpeg_path: Optional[str] = None,
    ):
        self._api_client = api_client
        self._output_dir = Path(output_dir)
        self._output_dir.mkdir(parents=True, exist_ok=True)
        self._max_retries = max(1, max_retries)
        self._ffmpeg_path = ffmpeg_path
        self._cancelled = False
        self.last_video_stream: Optional[StreamInfo] = None
        self.last_audio_stream: Optional[StreamInfo] = None
        self.phase_callback = None
        self.media_ready_callback: Optional[Callable[[str], None]] = None
        self._transfer_metrics = TransferMetrics()
        self._completed_transfer_bytes = 0
        self._last_stream = True

    @property
    def transfer_metrics(self) -> TransferMetrics:
        current = self._transfer_metrics
        total = self._completed_transfer_bytes + current.total_bytes if self._last_stream and current.total_bytes else 0
        return TransferMetrics(
            self._completed_transfer_bytes + current.downloaded_bytes,
            total, current.speed_bytes_per_second,
            current.eta_seconds if total else None,
        )

    def _phase(self, stage, label, progress=None):
        if self.phase_callback is not None:
            from bilibili_downloader.core.progress import DownloadPhase
            self.phase_callback(DownloadPhase(stage, label, progress))

    def cancel(self):
        """Signal the downloader to cancel current operation."""
        self._cancelled = True

    def download(
        self,
        item: DownloadItem,
        progress_callback: Callable[[float, str], None],
    ) -> str:
        """Download a video to disk.

        Flow:
            1. Fetch playurl for fresh stream URLs
            2. Download video .m4s
            3. Download audio .m4s
            4. Merge with FFmpeg
            5. Clean up temp files

        Args:
            item: DownloadItem with video info and quality selection.
            progress_callback: Called with (progress 0-1, status_text).

        Returns:
            Path to the merged output file.
        """
        self._cancelled = False
        info = item.video_info
        self._transfer_metrics = TransferMetrics()
        self._completed_transfer_bytes = 0

        self._phase("prepare", "确认可用规格")
        progress_callback(0.0, "正在获取流地址...")

        # Determine fnval flags
        need_hdr = item.selected_quality in (VideoQuality.QHDR,)
        need_dolby = item.selected_quality in (VideoQuality.Q_DOLBY,)

        play_url_for = getattr(self._api_client, "get_play_url_for", None)
        if play_url_for is not None:
            playurl_data = play_url_for(
                info,
                quality=item.selected_quality,
                need_hdr=need_hdr,
                need_dolby=need_dolby,
                preferred_codec=item.selected_video_codec,
            )
        else:  # Compatibility for third-party API client adapters.
            playurl_data = self._api_client.get_play_url(
                bvid=info.bvid,
                cid=info.cid,
                quality=item.selected_quality,
                need_hdr=need_hdr,
                need_dolby=need_dolby,
                preferred_codec=item.selected_video_codec,
            )

        # Select audio stream
        audio_stream = self._select_audio_stream(
            playurl_data["audio_streams"],
            item.selected_audio_quality,
        )
        if not audio_stream:
            raise RuntimeError("No matching audio stream found")
        self.last_audio_stream = audio_stream

        video_stream = None
        if item.output_mode == OutputMode.VIDEO:
            video_stream = self._select_video_stream(
                playurl_data["video_streams"],
                item.selected_quality,
                item.selected_video_codec,
            )
            if not video_stream:
                raise RuntimeError("No matching video stream found")
            self.last_video_stream = video_stream
        else:
            self.last_video_stream = None

        if item.strict_match:
            from bilibili_downloader.core.media_policy import (
                SpecificationMismatchError,
                specification_warnings,
            )
            from bilibili_downloader.core.models import DownloadOutcome
            selected = DownloadOutcome(
                video_path="", actual_quality=video_stream.id if video_stream else None,
                actual_video_codec=video_stream.codecid if video_stream else None,
                actual_audio_quality=audio_stream.id,
            )
            differences = specification_warnings(item, selected)
            if differences:
                raise SpecificationMismatchError("严格匹配未满足：" + "；".join(differences))

        self._ensure_disk_space(info.duration, video_stream, audio_stream)

        relative_output_path = item.relative_output_path
        if item.output_mode == OutputMode.AUDIO:
            relative_output_path = relative_output_path.with_suffix(".flac" if audio_stream.id == 30251 else ".m4a")

        with _reserved_download_cache(self._output_dir, item) as tmp, _reserved_output_path(
            self._output_dir / relative_output_path
        ) as output_path:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            video_path = tmp / "video.m4s"
            audio_path = tmp / "audio.m4s"
            referer = (
                info.canonical_url
                if info.episode_id
                else "https://www.bilibili.com/"
            )

            if video_stream is not None:
                self._last_stream = False
                self._phase("transfer", "传输视频", 0.0)
                progress_callback(0.0, "正在下载视频流...")
                def video_progress(p):
                    self._phase("transfer", "传输视频", p)
                    progress_callback(p * 0.6, "正在下载视频流...")
                if info.episode_id:
                    self._download_stream(
                        video_stream, video_path, video_progress, referer=referer
                    )
                else:
                    self._download_stream(video_stream, video_path, video_progress)
                if self._cancelled:
                    raise RuntimeError("Download cancelled by user")
                self._completed_transfer_bytes = self._transfer_metrics.downloaded_bytes
                audio_start = 0.6
                audio_weight = 0.2
            else:
                audio_start = 0.0
                audio_weight = 0.85

            self._last_stream = True
            self._transfer_metrics = TransferMetrics()
            self._phase("transfer", "传输音频", 0.0)
            progress_callback(audio_start, "正在下载音频流...")
            def audio_progress(p):
                self._phase("transfer", "传输音频", p)
                progress_callback(
                    audio_start + p * audio_weight, "正在下载音频流..."
                )
            if info.episode_id:
                self._download_stream(
                    audio_stream, audio_path, audio_progress, referer=referer
                )
            else:
                self._download_stream(audio_stream, audio_path, audio_progress)

            if self._cancelled:
                raise RuntimeError("Download cancelled by user")

            def mux_progress(p):
                self._phase("mux", "封装媒体", p)
                start, weight = (0.82, 0.16) if video_stream is not None else (0.88, 0.10)
                progress_callback(start + (p or 0) * weight, "正在封装媒体…" + (f" {p:.0%}" if p is not None else ""))

            self._phase("mux", "封装媒体", None)
            if video_stream is not None:
                progress_callback(0.82, "正在合并视频...")
                merged_path = tmp / f"merged{output_path.suffix}"
                success, msg = FFmpegManager.merge_streams(
                    video_path,
                    audio_path,
                    merged_path,
                    custom_path=self._ffmpeg_path,
                    cancel_checker=lambda: self._cancelled,
                    progress_callback=mux_progress,
                    duration_seconds=info.duration,
                    **({"display_aspect_ratio": item.display_aspect_ratio} if item.display_aspect_ratio != "original" else {}),
                )
            else:
                progress_callback(0.88, "正在封装音频...")
                merged_path = tmp / f"audio{output_path.suffix}"
                success, msg = FFmpegManager.remux_audio(
                    audio_path,
                    merged_path,
                    custom_path=self._ffmpeg_path,
                    cancel_checker=lambda: self._cancelled,
                    progress_callback=mux_progress,
                    duration_seconds=info.duration,
                )
            if not success:
                raise RuntimeError(f"FFmpeg processing failed: {msg}")

            merged_path.replace(output_path)
            # Register the committed file before a cancellable progress callback.
            if self.media_ready_callback is not None:
                self.media_ready_callback(str(output_path))
            shutil.rmtree(tmp, ignore_errors=True)
            _remove_empty_cache_root(tmp.parent)

            progress_callback(1.0, "视频下载完成")
            return str(output_path)

    def _ensure_disk_space(
        self,
        duration: int,
        video_stream: Optional[StreamInfo],
        audio_stream: StreamInfo,
    ) -> None:
        streams = [stream for stream in (video_stream, audio_stream) if stream]
        estimate = sum(
            stream.size or int(max(0, stream.bandwidth) * max(0, duration) / 8)
            for stream in streams
        )
        if estimate <= 0:
            return
        free = shutil.disk_usage(self._output_dir).free
        # Muxing temporarily keeps both DASH inputs and the final artifact.
        required = int(estimate * 2.1) + 64 * 1024 * 1024
        if free < required:
            raise RuntimeError(
                f"磁盘空间不足：预计至少需要 {required / 1024 / 1024:.0f} MB"
            )

    def _select_video_stream(
        self,
        streams: list[StreamInfo],
        quality: VideoQuality,
        preferred_codec: int = 12,  # HEVC
    ) -> Optional[StreamInfo]:
        """Find best matching video stream.

        Falls back to best available quality if requested quality not available.
        """
        # Try exact quality match first
        candidates = [s for s in streams if s.id == quality.value]
        if not candidates:
            # Fallback: group by quality, prefer requested codec within each group
            if not streams:
                return None
            # Find the closest available quality (prefer higher)
            available_ids = sorted({s.id for s in streams}, reverse=True)
            closest = None
            for qid in available_ids:
                if qid <= quality.value:
                    closest = qid
                    break
            if closest is None:
                closest = available_ids[-1]  # Fallback to lowest available
            candidates = [s for s in streams if s.id == closest]

        # Prefer requested codec
        for s in candidates:
            if s.codecid == preferred_codec:
                return s

        # Return highest bandwidth
        return max(candidates, key=lambda s: s.bandwidth)

    def _select_audio_stream(
        self,
        streams: list[StreamInfo],
        preferred_id: int = 30280,
    ) -> Optional[StreamInfo]:
        """Find best matching audio stream."""
        for s in streams:
            if s.id == preferred_id:
                return s
        # Fallback to highest quality audio
        if streams:
            return max(streams, key=lambda s: s.bandwidth)
        return None

    def _download_stream(
        self,
        stream: StreamInfo,
        dest: Path,
        progress_callback: Callable[[float], None],
        referer: str = "https://www.bilibili.com/",
    ) -> None:
        """Download a single .m4s stream with progress tracking and retry."""
        last_error = None
        self._transfer_metrics = TransferMetrics()
        complete_marker = dest.with_suffix(f"{dest.suffix}.complete")
        if _has_valid_completion_marker(dest, complete_marker):
            total = dest.stat().st_size
            self._transfer_metrics = TransferMetrics(downloaded_bytes=total, total_bytes=total)
            progress_callback(1.0)
            return
        urls = _stream_urls(stream)
        if not urls:
            raise RuntimeError("下载失败：流地址为空")

        transfer = _StreamTransfer()
        # Reuse a single httpx.Client across all retries for connection pooling
        transport = httpx.HTTPTransport(
            http2=False,
            retries=1,
            verify=SSL_CONTEXT,
        )
        with httpx.Client(transport=transport) as client:
            rejected = set()
            for attempt in range(self._max_retries):
                if self._cancelled:
                    raise RuntimeError("Download cancelled")

                for candidate_index, url in enumerate(urls, start=1):
                    if candidate_index in rejected:
                        continue
                    try:
                        self._download_url(
                            client, url, dest, progress_callback, referer=referer, transfer=transfer,
                        )
                        try:
                            complete_marker.write_text(
                                str(dest.stat().st_size), encoding="ascii"
                            )
                        except OSError:
                            # The media is complete even if the optional resume marker
                            # cannot be persisted (for example on a read-only mount).
                            logger.debug(
                                "Unable to write completion marker %s",
                                complete_marker,
                                exc_info=True,
                            )
                        return
                    except (
                        httpx.HTTPError,
                        ConnectionError,
                        OSError,
                        UntrustedResourceURLError,
                    ) as e:
                        if isinstance(e, UntrustedResourceURLError):
                            rejected.add(candidate_index)
                        else:
                            last_error = e
                        logger.debug(
                            "Download attempt %d failed for CDN candidate %d "
                            "(%s): %s",
                            attempt + 1,
                            candidate_index,
                            "rejected" if candidate_index in rejected else urlsplit(url).hostname,
                            type(e).__name__,
                        )
                        if len(rejected) == len(urls):
                            raise RuntimeError(f"下载失败：{e}") from e

                if attempt < self._max_retries - 1:
                    delay = _retry_delay(attempt, last_error)
                    self._wait_for_retry(delay)

        raise RuntimeError(f"下载失败：{last_error}") from last_error

    def _download_url(
        self,
        client: httpx.Client,
        url: str,
        dest: Path,
        progress_callback: Callable[[float], None],
        referer: str = "https://www.bilibili.com/",
        *,
        transfer: Optional[_StreamTransfer] = None,
    ) -> None:
        """Stream from one CDN, falling back to finite ranges if necessary."""
        transfer = transfer if transfer is not None else _StreamTransfer()
        resume_from = dest.stat().st_size if dest.exists() else 0
        headers = dict(STREAM_HEADERS)
        headers["Referer"] = referer
        # Range offsets describe encoded bytes. Never let transparent content
        # decompression change the offsets written to the partial file.
        headers["Accept-Encoding"] = "identity"
        bounded = False
        body_failures = 0
        current_url = trusted_media_url(url)
        while True:
            if self._cancelled:
                raise RuntimeError("Download cancelled")
            range_end = None
            if bounded:
                range_end = resume_from + RANGE_CHUNK_SIZE - 1
                if transfer.expected_total is not None:
                    # After a dropped EOF, a valid range starting at the local length
                    # lets the server confirm completion with a 416 and its total.
                    range_end = max(resume_from, min(range_end, transfer.expected_total - 1))
                headers["Range"] = f"bytes={resume_from}-{range_end}"
            elif resume_from:
                headers["Range"] = f"bytes={resume_from}-"
            else:
                headers.pop("Range", None)
            for _ in range(8):
                if self._cancelled:
                    raise RuntimeError("Download cancelled")
                with client.stream(
                    "GET",
                    current_url,
                    headers=headers,
                    timeout=120.0,
                    follow_redirects=False,
                ) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            response.raise_for_status()
                        redirected_url = trusted_media_url(location, base=current_url)
                        if redirected_url != current_url:
                            body_failures = 0
                        current_url = redirected_url
                        continue
                    # Some CDNs reject both absent and open-ended Range headers.
                    if response.status_code == 403 and not bounded:
                        bounded = True
                        break
                    try:
                        downloaded, total = self._write_response(
                            response, dest, resume_from, progress_callback,
                            range_end=range_end, transfer=transfer,
                        )
                    except _ResponseBodyError:
                        if bounded:
                            raise
                        body_failures += 1
                        bounded = body_failures >= 2
                        resume_from = dest.stat().st_size
                        break
                    if response.status_code != 206 or downloaded == total:
                        return
                    resume_from = downloaded
                    body_failures = 0
                    break
            else:
                raise RuntimeError("下载失败：媒体地址重定向次数过多")

    def _write_response(
        self,
        response: httpx.Response,
        dest: Path,
        resume_from: int,
        progress_callback: Callable[[float], None],
        *,
        range_end: Optional[int] = None,
        transfer: Optional[_StreamTransfer] = None,
    ) -> tuple[int, int]:
        """Validate one response and return the saved offset and resource size."""
        transfer = transfer if transfer is not None else _StreamTransfer()
        expected_total = transfer.expected_total
        if response.status_code == 416 and _range_already_complete(response, dest):
            total = dest.stat().st_size
            if expected_total is not None and total != expected_total:
                raise httpx.ProtocolError("服务器返回的媒体总大小发生变化", request=response.request)
            self._transfer_metrics = TransferMetrics(downloaded_bytes=total, total_bytes=total)
            progress_callback(1.0)
            return total, total
        response.raise_for_status()
        if response.status_code not in (200, 206):
            raise httpx.ProtocolError("服务器未返回完整媒体或有效分块", request=response.request)
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            raise httpx.ProtocolError("媒体响应使用了不支持的内容编码", request=response.request)

        length = response.headers.get("content-length")
        if length is not None and not length.isdigit():
            raise httpx.ProtocolError("媒体响应长度无效", request=response.request)
        body_size = int(length) if length is not None else None

        append = resume_from > 0 and response.status_code == 206
        if response.status_code == 206:
            byte_range = _content_range(response)
            if byte_range is None:
                raise httpx.ProtocolError("服务器返回的分块范围无效", request=response.request)
            start, end, total = byte_range
            if start != resume_from:
                raise httpx.ProtocolError(
                    "服务器返回的续传起点与本地文件大小不一致",
                    request=response.request,
                )
            if range_end is not None and end > range_end:
                raise httpx.ProtocolError("服务器返回的分块超出请求范围", request=response.request)
            if body_size is not None and body_size != end - start + 1:
                raise httpx.ProtocolError("分块长度与范围不一致", request=response.request)
            body_size = end - start + 1
        else:
            total = body_size if body_size is not None else (expected_total or 0)
            if body_size is None and expected_total is not None:
                body_size = expected_total
        if expected_total is not None and total != expected_total:
            raise httpx.ProtocolError("服务器返回的媒体总大小发生变化", request=response.request)
        transfer.expected_total = total if body_size is not None else None
        downloaded = resume_from if append else 0
        received = 0
        mode = "ab" if append else "wb"

        last_reported = -1.0
        last_reported_at = time.monotonic()
        if transfer.started_at is None or not append:
            transfer.started_at = last_reported_at
            transfer.started_bytes = downloaded
        started_at = transfer.started_at
        started_bytes = transfer.started_bytes
        with open(dest, mode) as f:
            for chunk in _response_chunks(response):
                if self._cancelled:
                    raise RuntimeError("Download cancelled")
                if body_size is not None and received + len(chunk) > body_size:
                    raise httpx.ProtocolError("媒体响应超过声明的长度", request=response.request)
                f.write(chunk)
                received += len(chunk)
                downloaded += len(chunk)
                now = time.monotonic()
                elapsed = max(now - started_at, 0.001)
                speed = max(0.0, (downloaded - started_bytes) / elapsed)
                eta = (
                    max(0, int((total - downloaded) / speed))
                    if total > downloaded and speed > 0
                    else None
                )
                self._transfer_metrics = TransferMetrics(
                    downloaded_bytes=downloaded,
                    total_bytes=total,
                    speed_bytes_per_second=speed,
                    eta_seconds=eta,
                )
                if total > 0:
                    pct = min(downloaded / total, 1.0)
                    if (
                        pct - last_reported >= 0.05
                        or now - last_reported_at >= 0.5
                        or pct >= 1.0
                    ):
                        # A complete-length body is not complete until EOF and
                        # the response length have both been verified below.
                        if downloaded < total:
                            progress_callback(pct)
                        last_reported = pct
                        last_reported_at = now

        if body_size is not None and received != body_size:
            raise _ResponseBodyError("媒体响应未达到声明的长度，已保留断点", request=response.request)
        if self._cancelled:
            raise RuntimeError("Download cancelled")
        progress_callback(downloaded / total if total else 1.0)
        return downloaded, total

    def _wait_for_retry(self, delay: float) -> None:
        """Wait between retries while remaining responsive to cancellation."""
        deadline = time.monotonic() + delay
        while time.monotonic() < deadline:
            if self._cancelled:
                raise RuntimeError("Download cancelled")
            time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))


def _response_chunks(response: httpx.Response):
    try:
        yield from response.iter_bytes(chunk_size=65536)
    except (httpx.ReadTimeout, httpx.ReadError, httpx.RemoteProtocolError) as error:
        raise _ResponseBodyError("读取媒体正文中断，已保留断点", request=response.request) from error


def _stream_urls(stream: StreamInfo) -> list[str]:
    """Return base and backup URLs without duplicates."""
    urls = []
    for url in [stream.base_url, *stream.backup_url]:
        if url and url not in urls:
            urls.append(url)
    return urls


def _response_total_size(response: httpx.Response, downloaded: int) -> int:
    content_range = response.headers.get("content-range", "")
    if "/" in content_range:
        total = content_range.rsplit("/", 1)[-1]
        if total.isdigit():
            return int(total)

    try:
        content_length = int(response.headers.get("content-length", 0))
    except (TypeError, ValueError):
        content_length = 0
    if response.status_code == 206:
        return downloaded + content_length
    return content_length


def _content_range(response: httpx.Response) -> Optional[tuple[int, int, int]]:
    """Require an ordered range and a known, positive total before appending."""
    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("content-range", "").strip(), re.I)
    if match is None:
        return None
    start, end, total = map(int, match.groups())
    return (start, end, total) if 0 <= start <= end < total else None


def _retry_delay(attempt: int, error: Optional[BaseException]) -> float:
    error_msg = str(error or "")
    if "SSL" in error_msg or "UNEXPECTED_EOF" in error_msg:
        return 3 * (attempt + 1)
    return 2 ** attempt


def _range_already_complete(response: httpx.Response, dest: Path) -> bool:
    """Treat a 416 response as success when the partial file is already complete."""
    match = re.fullmatch(r"bytes \*/(\d+)", response.headers.get("content-range", "").strip(), re.I)
    return match is not None and dest.is_file() and dest.stat().st_size == int(match.group(1))


def _has_valid_completion_marker(dest: Path, marker: Path) -> bool:
    if not dest.is_file() or not marker.is_file():
        return False
    try:
        expected_size = int(marker.read_text(encoding="ascii").strip())
        return expected_size > 0 and dest.stat().st_size == expected_size
    except (OSError, ValueError):
        return False


@contextmanager
def _reserved_output_path(requested: Path):
    """Reserve a non-existing output path across concurrent downloads."""
    requested = requested.resolve()
    with _OUTPUT_PATH_LOCK:
        candidate = requested
        counter = 2
        while candidate.exists() or candidate in _RESERVED_OUTPUT_PATHS:
            candidate = requested.with_name(
                f"{requested.stem} ({counter}){requested.suffix}"
            )
            counter += 1
        _RESERVED_OUTPUT_PATHS.add(candidate)
    try:
        yield candidate
    finally:
        with _OUTPUT_PATH_LOCK:
            _RESERVED_OUTPUT_PATHS.discard(candidate)


@contextmanager
def _reserved_download_cache(output_dir: Path, item: DownloadItem):
    """Reserve a stable cache directory so failed downloads can resume later."""
    identity = (
        f"{item.video_info.content_identity}:"
        f"{item.selected_quality.value}:{item.selected_video_codec}:"
        f"{item.selected_audio_quality}"
        f":{item.output_mode.value}"
    )
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]
    root = (output_dir / ".biliflow-parts").resolve()
    requested = root / digest
    with _CACHE_PATH_LOCK:
        candidate = requested
        counter = 2
        while candidate in _RESERVED_CACHE_PATHS:
            candidate = root / f"{digest}-{counter}"
            counter += 1
        candidate.mkdir(parents=True, exist_ok=True)
        _RESERVED_CACHE_PATHS.add(candidate)
    try:
        yield candidate
    finally:
        with _CACHE_PATH_LOCK:
            _RESERVED_CACHE_PATHS.discard(candidate)


def _remove_empty_cache_root(path: Path) -> None:
    try:
        path.rmdir()
    except OSError:
        pass
