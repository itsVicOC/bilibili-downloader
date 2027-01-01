"""A viewport-fixed backdrop shared by all persistent workspaces."""

from PySide6.QtCore import QObject, QPoint, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QImage,
    QImageReader,
    QPainter,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTabBar,
    QTextEdit,
    QWidget,
)

from bilibili_downloader.core.models import DEFAULT_GLASS_BLUR, BackgroundVisibility
from bilibili_downloader.gui.resources.styles import (
    background_overlay_alpha,
    blend_color,
    theme_palette,
)
from bilibili_downloader.gui.widgets.background_readability import BackgroundReadability
from bilibili_downloader.gui.widgets.glass_surface import (
    HEADER_BLEND_HEIGHT,
    GlassBackdrop,
)


def background_file_key(path):
    if path is None:
        return None
    stat = path.stat()
    return str(path), stat.st_mtime_ns, stat.st_size, stat.st_ino


def background_pixmap(path, size=None, *, pixel_art=False):
    key = background_file_key(path)
    if not key:
        return QPixmap()
    app = QApplication.instance()
    cache = vars(app).setdefault("_background_thumbnails", {})
    token = (key, None if size is None else size.toTuple(), pixel_art)
    if token not in cache:
        pixmap = QPixmap.fromImage(read_background(key, size, pixel_art))
        cache_image(cache, token, pixmap, 12 * 1024**2)
        return pixmap
    return QPixmap(cache[token])


WORKSPACE_IMAGE_LIMIT = 48 * 1024**2


def cache_image(cache, key, image, limit=WORKSPACE_IMAGE_LIMIT, *, prefetch=False):
    cost = image.width() * image.height() * 4
    if image.isNull() or cost > limit:
        return
    total = sum(p.width() * p.height() * 4 for p in cache.values()) + cost
    while len(cache) >= 12 or total > limit:
        if prefetch:
            return
        oldest = cache.pop(next(iter(cache)))
        total -= oldest.width() * oldest.height() * 4
    cache[key] = image


def read_background(key, size=None, pixel_art=False):
    path, _, length, _ = key
    if length > 64 * 1024**2:
        return QImage()
    reader = QImageReader(str(path))
    dimensions = reader.size()
    if not dimensions.isValid() or max(dimensions.width(), dimensions.height()) > 3840:
        return QImage()
    if size is not None and not pixel_art:
        dimensions.scale(size, Qt.KeepAspectRatio)
        reader.setScaledSize(dimensions)
    return reader.read()


def paint_workspace_background(painter, rect, pixmap, is_dark, theme_id, visibility=None, *, builtin=False, pixel_art=False):
    """Use the same crop and readability mask in workspaces and draft previews."""
    if rect.isEmpty():
        return
    colors = theme_palette(is_dark, theme_id)
    if pixmap.isNull():
        painter.fillRect(rect, QColor(blend_color(colors.background, colors.surface_raised, .22)))
        glow = QColor("#72c2f2" if theme_id == "bilibili_blue" else "#a593df")
        for x, y, radius, color, opacity in (
            (.77, .03, .83, glow, 40 if is_dark else 32),
            (.10, .90, .65, QColor(colors.accent), 20 if is_dark else 13),
        ):
            light = QRadialGradient(rect.x() + x * rect.width(), rect.y() + y * rect.height(),
                                    radius * max(rect.width(), rect.height()))
            color.setAlpha(opacity)
            light.setColorAt(0, color)
            color.setAlpha(0)
            light.setColorAt(1, color)
            painter.fillRect(rect, light)
        return
    painter.fillRect(rect, QColor(colors.background))
    painter.setRenderHint(QPainter.SmoothPixmapTransform, not pixel_art)
    source = QRectF(pixmap.rect())
    ratio = max(rect.width() / source.width(), rect.height() / source.height())
    crop = QRectF(0, 0, rect.width() / ratio, rect.height() / ratio)
    crop.moveCenter(source.center())
    draw = painter.drawImage if isinstance(pixmap, QImage) else painter.drawPixmap
    draw(QRectF(rect), pixmap, crop)
    overlay = QColor(colors.background)
    overlay.setAlpha(background_overlay_alpha(is_dark, theme_id, visibility, builtin=builtin))
    painter.fillRect(rect, overlay)


class WindowBackdrop(QObject):
    """Use one crop and one glass cache in the host's coordinate space."""

    def __init__(self, host, *, workspace=False):
        super().__init__(host)
        self.image = QPixmap()
        self._background_key = None
        self._builtin = False
        self._pixel_art = False
        self.visibility = BackgroundVisibility()
        self.style_roots = ()
        self.images = {}
        self.glass = GlassBackdrop(history_limit=3 if workspace else 0)
        self.blur = DEFAULT_GLASS_BLUR
        self.protected = True
        self._viewport_key = None
        self._viewport = QPixmap()
        host.setProperty("customBackground", False)
        host.setProperty("mascotBackground", False)
        self._readability = BackgroundReadability(host)

    @property
    def host(self):
        return self.parent()

    def inherit(self, source):
        """Take a snapshot so an open dialog keeps its opening wallpaper."""
        if source is None:
            self.set_background(None)
            self.set_visibility(BackgroundVisibility())
            self.set_glass_blur(DEFAULT_GLASS_BLUR)
            self.set_protection(True)
            return
        self.image = QPixmap(source.image)
        self._background_key = source._background_key
        self.set_visibility(source.visibility)
        self.set_glass_blur(source.blur)
        self.set_protection(source.protected)
        self._apply_source(source._builtin, source._pixel_art)

    def set_background(self, path, *, builtin=False, pixel_art=False):
        try:
            file_key = background_file_key(path)
            key = (file_key, builtin, pixel_art) if file_key else None
            if key != self._background_key:
                if file_key in self.images:
                    self.image = self.images[file_key]
                elif file_key:
                    self.image = QPixmap.fromImage(read_background(file_key))
                    cache_image(self.images, file_key, self.image)
                else:
                    self.image = QPixmap()
                self._background_key = key if not self.image.isNull() else None
        except OSError:
            self.image = QPixmap()
            self._background_key = None
        self._apply_source(builtin, pixel_art)

    def _apply_source(self, builtin, pixel_art):
        host = self.host
        active = not self.image.isNull()
        self._builtin = builtin and active
        self._pixel_art = pixel_art and active
        changed = host.property("customBackground") != active
        host.setProperty("customBackground", active)
        host.setProperty("mascotBackground", self._builtin)
        editors = (QHeaderView, QTabBar, QLineEdit, QComboBox, QSpinBox, QTextEdit, QPlainTextEdit)
        for root in self.style_roots or (host,):
            if root is None:
                continue
            same = bool(root.property("navWallpaper")) == active
            if same and not (changed and root.property("settingsWorkspace")):
                continue
            root.setProperty("navWallpaper", active)
            for widget in [root, *root.findChildren(QWidget)]:
                if same and not isinstance(widget, editors):
                    continue
                if not (widget is root or isinstance(widget, editors)
                        or widget.property("readingSurface")
                        or isinstance(widget, QLabel) and widget.objectName() in {
                            "FieldLabel", "Caption", "DialogCaption", "MetaLabel", "MutedLabel", "InfoChip", "FieldError"
                        }
                        or isinstance(widget, QPushButton)):
                    continue
                if widget.window() == host.window():
                    widget.style().unpolish(widget)
                    widget.style().polish(widget)
        host.update()

    def set_visibility(self, visibility):
        if self.visibility != visibility:
            self.visibility = visibility.model_copy(deep=True)
            self.host.update()

    def _scene(self):
        app = QApplication.instance()
        dark = bool(app.property("darkTheme"))
        theme_id = app.property("colorTheme")
        visible = self.visibility.dark if dark else self.visibility.light
        host = self.host
        dpr = host.devicePixelRatioF()
        key = (self.image.cacheKey(), theme_id, dark, visible, self._builtin, self._pixel_art, dpr)
        viewport_key = (key, host.size())
        colors = theme_palette(dark, theme_id)
        if viewport_key != self._viewport_key:
            self._viewport = QPixmap()
            if not host.size().isEmpty():
                # The untextured scene only needs a small cached color field.
                size = host.size()
                wallpaper = not self.image.isNull()
                if wallpaper:
                    size = QSize(round(size.width() * dpr), round(size.height() * dpr))
                elif size.width() > 240 or size.height() > 180:
                    size = size.scaled(QSize(240, 180), Qt.KeepAspectRatio).expandedTo(QSize(1, 1))
                self._viewport = QPixmap(size)
                self._viewport.setDevicePixelRatio(dpr if wallpaper else 1)
                painter = QPainter(self._viewport)
                rect = QRectF(host.rect() if wallpaper else self._viewport.rect())
                paint_workspace_background(
                    painter, rect, self.image, dark, theme_id, visible,
                    builtin=self._builtin, pixel_art=self._pixel_art,
                )
                painter.end()
            self._viewport_key = viewport_key
        return key, dark, colors

    def _paint_viewport(self, painter, rect, color):
        if self._viewport.isNull():
            painter.fillRect(rect, color)
        else:
            painter.setRenderHint(QPainter.SmoothPixmapTransform, not self._pixel_art)
            painter.drawPixmap(QRectF(rect), self._viewport, QRectF(self._viewport.rect()))

    def _prepare_glass(self):
        initial = getattr(self.host, "_initial_frame", None)
        if initial is not None:
            initial.apply(self)
        key, dark, colors = self._scene()
        self.glass.prepare(
            key, self.host.size(),
            lambda p, rect: self._paint_viewport(p, rect, QColor(colors.background)),
            dark, colors, self.blur, ambient=self.image.isNull(),
            protected=self.protected,
        )

    def paint_glass(self, painter, widget, radius=18, *, reading=False, clear=False, edge=None, clear_below=None):
        self._prepare_glass()
        host = self.host
        offset = QPoint() if widget is host else widget.mapTo(host, QPoint())
        source = QRectF(offset, widget.size())
        if reading:
            self.glass.paint_reading(
                painter, widget.rect(), source, clear_below=clear_below,
                outline=widget.property("readingOutline") is not False,
            )
        else:
            self.glass.paint(painter, widget.rect(), source, radius=radius, clear=clear, edge=edge)

    def set_glass_blur(self, value):
        if self.blur != value:
            self.blur = value
            self.host.update()

    def set_protection(self, enabled):
        if self.protected != enabled:
            self.protected = enabled
            self.host.update()

    def paint(self, painter):
        _, _, colors = self._scene()
        self._paint_viewport(painter, self.host.rect(), QColor(colors.background))


class WorkspaceStack(QStackedWidget):
    def __init__(self, parent=None, *, backdrop=None):
        super().__init__(parent)
        self.backdrop = backdrop if backdrop is not None else WindowBackdrop(self)

    def set_background(self, path, *, builtin=False, pixel_art=False):
        self.backdrop.set_background(path, builtin=builtin, pixel_art=pixel_art)

    def set_visibility(self, visibility):
        self.backdrop.set_visibility(visibility)

    def set_glass_blur(self, blur):
        self.backdrop.set_glass_blur(blur)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        if self.backdrop.host is self:
            self.backdrop.paint(painter)
        else:
            band = QRectF(0, 0, self.width(), min(self.height(), HEADER_BLEND_HEIGHT))
            source = band.translated(self.mapTo(self.backdrop.host, QPoint()))
            self.backdrop._prepare_glass()
            self.backdrop.glass.paint_header_handoff(painter, band, source)
        painter.end()
