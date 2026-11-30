"""Download worker for thread-pooled background downloading."""

import logging
import os
from dataclasses import replace
from typing import Optional

from PySide6.QtCore import QObject, QRunnable, Signal

from bilibili_downloader.api.client import BilibiliAPIClient
from bilibili_downloader.core.download_service import DownloadService
from bilibili_downloader.core.errors import (
    ErrorCategory,
    classify_error,
    redact_sensitive_text,
)
from bilibili_downloader.core.models import DownloadItem
from bilibili_downloader.core.progress import transfer_summary

logger = logging.getLogger(__name__)


class DownloadWorker(QObject):
    """Holds download parameters and signals. Used with DownloadRunner(QRunnable).

    Signals:
        progress: (download_id, progress_float, status_text)
        finished: (download_id, output_path)
        error: (download_id, error_message)
    """

    progress = Signal(int, float, str)
    finished = Signal(int, object)
    error = Signal(int, str)
    cancelled = Signal(int)
    paused = Signal(int)
    metrics = Signal(int, object)
    outcome_saved = Signal(int, object)
    phase = Signal(int, object)
    settled = Signal(int)

    def __init__(
        self,
        api_client: BilibiliAPIClient,
        item: DownloadItem,
        output_dir: str,
        download_id: int = 0,
        ffmpeg_path: Optional[str] = None,
        library_repository=None,
    ):
        super().__init__()
        self._api_client = api_client
        self._item = item
        self._output_dir = output_dir
        self._download_id = download_id
        self._ffmpeg_path = ffmpeg_path
        self._cancelled = False
        self._pause_requested = False
        self._service: Optional[DownloadService] = None
        self._running = False
        self._library_repository = library_repository
        self.retryable = False
        self.error_category = ""

    @property
    def is_running(self) -> bool:
        return self._running

    def run(self):
        """Execute the download. Called by DownloadRunner.run()."""
        self._running = True
        try:
            if self._pause_requested:
                self.paused.emit(self._download_id)
                return
            os.makedirs(self._output_dir, exist_ok=True)

            self._service = DownloadService(
                self._api_client, self._output_dir, ffmpeg_path=self._ffmpeg_path,
                library_repository=self._library_repository,
                outcome_callback=lambda outcome: self.outcome_saved.emit(self._download_id, outcome),
            )

            phase = None
            last_progress = self._item.progress

            def report_phase(current):
                nonlocal phase
                phase = current
                self.phase.emit(self._download_id, current)

            self._service.phase_callback = report_phase

            def progress_cb(pct: float, text: str):
                nonlocal last_progress
                if self._cancelled:
                    self._service.cancel()
                    raise RuntimeError("Cancelled")
                metrics = self._service.transfer_metrics
                transferring = text.startswith(("正在下载视频流", "正在下载音频流"))
                starting_transfer = transferring and phase and phase.progress == 0.0
                # Probing for streams or replaying an already complete stream
                # does not invalidate the recorded download offset.
                cached_transfer = transferring and phase and phase.progress == 1.0 and metrics.speed_bytes_per_second <= 0
                if starting_transfer or cached_transfer or (phase and phase.stage == "prepare"):
                    pct = max(last_progress, pct)
                last_progress = pct
                transferring = transferring and not starting_transfer
                if metrics.speed_bytes_per_second > 0 and transferring:
                    text = _progress_text(
                        text,
                        metrics.speed_bytes_per_second,
                        metrics.eta_seconds,
                    )
                self.progress.emit(self._download_id, pct, text)
                self.metrics.emit(
                    self._download_id,
                    metrics if transferring else replace(metrics, speed_bytes_per_second=0, eta_seconds=None),
                )

            outcome = self._service.download(self._item, progress_cb)

            if self._cancelled:
                raise RuntimeError("Cancelled")
            self.finished.emit(self._download_id, outcome)

        except Exception as e:
            if self._pause_requested:
                logger.info("Download paused for %s", self._item.video_info.title)
                self.paused.emit(self._download_id)
            elif self._cancelled or "cancel" in str(e).lower():
                logger.info("Download cancelled for %s", self._item.video_info.title)
                self.cancelled.emit(self._download_id)
            else:
                details = classify_error(e)
                self.error_category = details.category.value
                self.retryable = self.error_category == ErrorCategory.NETWORK.value
                logger.error(
                    "Download error for %s: %s",
                    self._item.video_info.title,
                    details.diagnostic_message if details.request_path else redact_sensitive_text(e),
                )
                self.error.emit(self._download_id, details.diagnostic_message)
        finally:
            self._running = False
            self.settled.emit(self._download_id)

    def cancel(self):
        """Cancel the download."""
        self._cancelled = True
        if self._service:
            self._service.cancel()

    def pause(self):
        """Pause by cancelling the current transfer while retaining resume parts."""
        self._pause_requested = True
        self.cancel()


class DownloadRunner(QRunnable):
    """Runs DownloadWorker in a thread pool."""

    def __init__(self, worker: DownloadWorker):
        super().__init__()
        self._worker = worker
        self.setAutoDelete(True)

    def run(self):
        self._worker.run()


def _progress_text(text: str, speed: float, eta: int | None) -> str:
    return f"{text.rstrip('.')} · {transfer_summary(speed, eta)}"
