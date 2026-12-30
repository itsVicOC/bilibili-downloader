"""Prepare missing workspace materials without accessing widgets in the worker."""

import logging
from dataclasses import dataclass

from PySide6.QtCore import (
    QObject,
    QPoint,
    QRectF,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from bilibili_downloader.core.builtin_backgrounds import builtin_background
from bilibili_downloader.core.models import WORKSPACE_NAMES
from bilibili_downloader.gui.resources.paths import background_path
from bilibili_downloader.gui.resources.styles import theme_palette
from bilibili_downloader.gui.widgets.glass_surface import (
    glass_key,
    glass_sample,
    wallpaper_materials,
)
from bilibili_downloader.gui.widgets.workspace_background import (
    WORKSPACE_IMAGE_LIMIT,
    background_file_key,
    cache_image,
    paint_workspace_background,
    read_background,
)


@dataclass(frozen=True)
class Scene:
    file: tuple
    theme: str
    dark: bool
    visibility: int | None
    builtin: bool
    pixel: bool
    dpr: float
    size: QSize
    blur: int
    protected: bool

    def key(self, image):
        scene = (image.cacheKey(), self.theme, self.dark, self.visibility, self.builtin, self.pixel, self.dpr)
        return glass_key(scene, self.size, self.dark, theme_palette(self.dark, self.theme),
                         self.blur, False, self.protected)


def render(scene, image):
    if image is None:
        image = read_background(scene.file)
    if image.isNull() or image.width() * image.height() * 4 > WORKSPACE_IMAGE_LIMIT:
        return None
    size = scene.size
    rect = QRectF(QPoint(), size)
    view = QImage(round(size.width() * scene.dpr), round(size.height() * scene.dpr), QImage.Format_RGB32)
    view.setDevicePixelRatio(scene.dpr)
    with QPainter(view) as painter:
        paint_workspace_background(painter, rect, image, scene.dark, scene.theme, scene.visibility,
                                   builtin=scene.builtin, pixel_art=scene.pixel)
    sample, scale = glass_sample(size)
    base = QImage(sample, QImage.Format_RGBA8888)
    base.fill(Qt.transparent)
    with QPainter(base) as painter:
        painter.scale(*scale)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, not scene.pixel)
        painter.drawImage(rect, view, QRectF(view.rect()))
    return image, wallpaper_materials(base, scene.blur * scale[0], scene.dark, scene.protected), scale


class _Result(QObject):
    done = Signal(object)


class WorkspacePreloader(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.advance)
        self.pending = []
        self.running = None

    def schedule(self, delay=450):
        self.pending = list(WORKSPACE_NAMES)
        self.timer.start(delay)

    def scene(self, name):
        window = self.parent()
        if not window.isVisible() or window.isMinimized() or window._shutdown_started or not window._shell_enabled:
            return None
        appearance = window._settings.appearance
        reference = getattr(appearance.backgrounds, name)
        try:
            file = background_file_key(background_path(reference, window._background_store))
        except OSError:
            return None
        size = window.size()
        dpr = window.devicePixelRatioF()
        if not file or size.isEmpty() or size.width() * size.height() * dpr**2 > 10_000_000:
            return None
        entry = builtin_background(reference)
        app = QApplication.instance()
        dark = bool(app.property("darkTheme"))
        visible = getattr(appearance.background_visibility, name)
        return Scene(file, app.property("colorTheme"), dark, visible.dark if dark else visible.light,
                     entry is not None, bool(entry and entry.style == "pixel"), dpr, size,
                     appearance.glass_blur, appearance.high_readability_glass)

    def advance(self):
        if self.running:
            return
        backdrop = self.parent().backdrop
        while self.pending:
            name = self.pending.pop(0)
            scene = self.scene(name)
            if not scene:
                continue
            cached = backdrop.images.get(scene.file)
            if cached is not None and backdrop.glass.contains(scene.key(cached)):
                continue
            image = cached.toImage() if cached is not None else None
            result = _Result()
            result.done.connect(self.finish, Qt.QueuedConnection)
            self.running = name, scene, result

            def work():
                try:
                    data = render(scene, image)
                except Exception:
                    logging.exception("Could not prepare workspace background")
                    data = None
                result.done.emit(data)

            QThreadPool.globalInstance().start(work, -1)
            return

    @Slot(object)
    def finish(self, data):
        name, scene, _ = self.running
        self.running = None
        if self.pending and not self.timer.isActive():
            self.timer.start(100)
        if not data or self.scene(name) != scene:
            return
        image, materials, scale = data
        backdrop = self.parent().backdrop
        pixmap = backdrop.images.get(scene.file)
        if pixmap is None:
            pixmap = QPixmap.fromImage(image)
            cache_image(backdrop.images, scene.file, pixmap, prefetch=True)
            if scene.file not in backdrop.images:
                return
        key = scene.key(pixmap)
        if not backdrop.glass.contains(key):
            outline = QColor(theme_palette(scene.dark, scene.theme).card_border)
            outline.setAlpha(108)
            backdrop.glass.remember(key, tuple(map(QPixmap.fromImage, materials)), scale, outline)
