"""Prefetch the initial workspace glass material while the window is showing."""

from __future__ import annotations

import logging
import sys
import threading
import time

from PySide6.QtCore import QBuffer, QIODevice, QRunnable, QSize, QThreadPool
from PySide6.QtGui import QColor, QImageReader, QPixmap
from PySide6.QtWidgets import QApplication

from bilibili_downloader.core.builtin_backgrounds import builtin_background
from bilibili_downloader.core.models import WORKSPACE_NAMES
from bilibili_downloader.gui.resources.paths import background_path
from bilibili_downloader.gui.widgets.glass_surface import glass_key
from bilibili_downloader.gui.widgets.workspace_background import background_file_key
from bilibili_downloader.gui.widgets.workspace_preloader import Scene

from . import startup

logger = logging.getLogger(__name__)
def _content_key(scene):
    return (
        scene.file,
        scene.theme,
        scene.dark,
        scene.visibility,
        scene.builtin,
        scene.pixel,
        scene.dpr,
        scene.size.width(),
        scene.size.height(),
        scene.blur,
        scene.protected,
    )


def _scene_for(window, name):
    appearance = window._settings.appearance
    reference = getattr(appearance.backgrounds, name, "")
    try:
        file_key = background_file_key(background_path(reference, window._background_store))
    except (OSError, ValueError):
        return None
    if not file_key:
        return None
    size = window.size()
    state = startup._initial_geometry
    if state.get("maximized"):
        return None
    rect = state.get("normal_rect")
    if (isinstance(rect, list) and len(rect) == 4
            and all(type(v) is int and 0 < v <= 32768 for v in rect[2:])):
        size = QSize(rect[2], rect[3])
    dpr = window.devicePixelRatioF()
    if size.isEmpty() or size.width() * size.height() * dpr * dpr > 10_000_000:
        return None
    app = QApplication.instance()
    if app is None:
        return None
    dark = bool(app.property("darkTheme"))
    visibility = getattr(appearance.background_visibility, name)
    entry = builtin_background(reference)
    return Scene(
        file_key,
        app.property("colorTheme"),
        dark,
        visibility.dark if dark else visibility.light,
        entry is not None,
        bool(entry is not None and entry.style == "pixel"),
        dpr,
        size,
        appearance.glass_blur,
        appearance.high_readability_glass,
    )


class _RenderTask(QRunnable):
    def __init__(self, owner, key, scene):
        super().__init__()
        self.owner = owner
        self.key = key
        self.scene = scene

    def run(self):
        self.owner._work(self.key, self.scene)


def _read_bytes(path, limit, done, payload):
    # This thread owns no Qt objects. A blocked filesystem cannot delay Qt teardown.
    try:
        with open(path, "rb", buffering=0) as stream:
            payload.append(stream.read(limit + 1))
    except OSError as exc:
        payload.append(type(exc).__name__)
    finally:
        done.set()


def _decode(file_key, cancelled=None):
    path, _, length, _ = file_key
    if not 0 < length <= 64 * 1024**2:
        return None
    payload = []
    done = threading.Event()
    reader = threading.Thread(
        target=_read_bytes, args=(str(path), length, done, payload),
        name="BiliFlowInitialRead", daemon=True,
    )
    reader.start()
    deadline = time.monotonic() + 1.0
    while not done.wait(0.025):
        if (cancelled is not None and cancelled.is_set()) or time.monotonic() >= deadline:
            return None
    if (cancelled is not None and cancelled.is_set()) or not payload:
        return None
    data = payload[0]
    if not isinstance(data, bytes) or len(data) != length:
        return None
    buffer = QBuffer()
    buffer.setData(data)
    if not buffer.open(QIODevice.ReadOnly):
        return None
    decoder = QImageReader(buffer)
    size = decoder.size()
    if not size.isValid() or max(size.width(), size.height()) > 3840:
        return None
    return decoder.read()


def _backdrop_key(backdrop):
    background = getattr(backdrop, "_background_key", None)
    if not background:
        return None
    file_key, builtin, pixel = background
    app = QApplication.instance()
    if app is None:
        return None
    dark = bool(app.property("darkTheme"))
    visibility = backdrop.visibility
    host = backdrop.host
    size = host.size()
    dpr = host.devicePixelRatioF()
    return (
        file_key,
        app.property("colorTheme"),
        dark,
        visibility.dark if dark else visibility.light,
        builtin,
        pixel,
        dpr,
        size.width(),
        size.height(),
        backdrop.blur,
        backdrop.protected,
    )


class FirstFrame:
    def __init__(self):
        self._lock = threading.Lock()
        self._cancelled = threading.Event()
        self._pending = set()
        self._results = {}
        self._deadline = None

    def _work(self, key, scene):
        try:
            from bilibili_downloader.gui.widgets.workspace_preloader import render

            if self._cancelled.is_set():
                return
            image = _decode(scene.file, self._cancelled)
            if image is None or image.isNull() or self._cancelled.is_set():
                return
            result = render(scene, image)
            if result is None:
                return
            with self._lock:
                if not self._cancelled.is_set():
                    self._results[key] = result
        except Exception as exc:
            logger.warning("Initial glass render failed (%s)", type(exc).__name__)
        finally:
            with self._lock:
                self._pending.discard(key)


    def release(self):
        with self._lock:
            self._cancelled.set()
            self._results.clear()


    def shutdown_ready(self):
        self.release()
        with self._lock:
            if not self._pending:
                return True
        now = time.monotonic()
        if self._deadline is None:
            self._deadline = now + 2.0
        if now < self._deadline:
            return False
        if self._deadline:
            self._deadline = 0.0
            logger.warning("Initial glass render still running after 2 s at shutdown")
        return True


    def request(self, window):
        """Start one background render for the workspace that will paint first."""
        if self._cancelled.is_set() or sys.platform != "win32":
            return False
        if getattr(window, "_startup_paused", False):
            return False
        try:
            pages = getattr(window, "_workspace_pages", None)
            current = pages.currentIndex() if pages is not None else 0
            name = WORKSPACE_NAMES[current] if 0 <= current < len(WORKSPACE_NAMES) else WORKSPACE_NAMES[0]
            scene = _scene_for(window, name)
            if scene is None:
                return False
            key = _content_key(scene)
            with self._lock:
                if self._cancelled.is_set() or key in self._results or key in self._pending:
                    return False
                self._pending.add(key)
            started = False
            try:
                started = QThreadPool.globalInstance().tryStart(_RenderTask(self, key, scene))
                return started
            finally:
                if not started:
                    with self._lock:
                        self._pending.discard(key)
        except Exception as exc:
            logger.warning("Initial glass scheduling failed (%s)", type(exc).__name__)
            return False


    def apply(self, backdrop):
        """Install prefetched materials for the exact key the GUI is about to paint."""
        if not self._results:
            return False
        try:
            key = _backdrop_key(backdrop)
            if key is None:
                return False
            with self._lock:
                data = self._results.pop(key, None)
            if data is None:
                return False
            scene_key, dark, colors = backdrop._scene()
            ambient = backdrop.image.isNull()
            full_key = glass_key(
                scene_key,
                backdrop.host.size(),
                dark,
                colors,
                backdrop.blur,
                ambient,
                backdrop.protected,
            )
            if backdrop.glass.contains(full_key):
                return False
            _, materials, scale = data
            pixmaps = tuple(QPixmap.fromImage(item) for item in materials)
            outline = QColor(colors.text if ambient else colors.card_border)
            outline.setAlpha(15 if ambient else 108)
            backdrop.glass.remember(full_key, pixmaps, scale, outline)
            return True
        except Exception as exc:
            logger.warning("Initial glass application failed (%s)", type(exc).__name__)
            return False
