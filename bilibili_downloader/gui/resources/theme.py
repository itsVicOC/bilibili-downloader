"""System-aware application theme and typography management."""

import sys

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QAbstractButton, QAbstractItemView, QComboBox, QTabBar
from shiboken6 import isValid

from bilibili_downloader.gui.resources import load_stylesheet
from bilibili_downloader.gui.resources.styles import theme_palette
from bilibili_downloader.gui.widgets.motion import ThemeFade

DEFAULT_FONT_POINT_SIZE = 10.5
REFERENCE_LOGICAL_DPI = 96.0


class _ButtonFocusFilter(QObject):
    """Distinguish keyboard focus from a mouse click without changing geometry."""

    def eventFilter(self, target, event):
        if isinstance(target, (QAbstractButton, QTabBar, QAbstractItemView, QComboBox)):
            kind = event.type()
            if kind == QEvent.FocusIn:
                visible = event.reason() in (
                    Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason,
                )
            elif kind in (QEvent.FocusOut, QEvent.MouseButtonPress):
                visible = False
            elif kind == QEvent.KeyPress:
                visible = True
            else:
                return False
            if target.property("keyboardFocus") != visible:
                target.setProperty("keyboardFocus", visible)
                target.style().unpolish(target)
                target.style().polish(target)
                target.update()
                if isinstance(target, QAbstractItemView):
                    target.viewport().update()
        return False


def platform_font_scale(platform: str, logical_dpi: float) -> float:
    """Keep macOS point sizes at the same logical size as the 96-DPI preview.

    Cocoa reports 72 logical DPI, while Qt's offscreen renderer reports 96.
    Device pixel ratio is deliberately excluded: Qt already scales for Retina.
    Windows/Linux keep their native point-size and text-scaling behavior.
    """
    if logical_dpi <= 0:
        raise ValueError("logical DPI must be positive")
    if platform == "darwin":
        return REFERENCE_LOGICAL_DPI / logical_dpi
    return 1.0


class ThemeManager(QObject):
    """Apply and live-update the theme based on the operating system setting."""

    changed = Signal()

    def __init__(self, app, theme_id="star_trail", mode="system"):
        super().__init__(app)
        self._app = app
        from bilibili_downloader.gui.widgets.control_polish import (
            install_control_polish,
        )
        install_control_polish(app)
        self._setting_mode = False
        self._fade = None
        self._is_dark = False
        self._theme_id = theme_id
        self._mode = "system"
        self._native_dark = app.palette().color(QPalette.Window).lightness() < 128
        if not hasattr(app, "_button_focus_filter"):
            app._button_focus_filter = _ButtonFocusFilter(app)
            app.installEventFilter(app._button_focus_filter)
        screen = app.primaryScreen()
        dpi = screen.logicalDotsPerInchY() if screen else REFERENCE_LOGICAL_DPI
        self._font_scale = platform_font_scale(sys.platform, dpi)
        self._apply_platform_font()
        style_hints = app.styleHints()
        if hasattr(style_hints, "colorSchemeChanged"):
            style_hints.colorSchemeChanged.connect(self._on_color_scheme_changed)
        self.set_mode(mode)

    def _apply_platform_font(self) -> None:
        """Use a native CJK UI font while preserving platform DPI scaling."""
        if sys.platform == "darwin":
            candidates = ("PingFang SC", "Hiragino Sans GB")
        elif sys.platform == "win32":
            candidates = ("Microsoft YaHei UI", "Microsoft YaHei")
        else:
            candidates = ("Noto Sans CJK SC", "Noto Sans SC", "WenQuanYi Micro Hei")

        available = set(QFontDatabase.families())
        family = next((name for name in candidates if name in available), "")
        font = QFont(self._app.font())
        if family:
            font.setFamily(family)
        font.setPointSizeF(DEFAULT_FONT_POINT_SIZE * self._font_scale)
        font.setStyleStrategy(QFont.PreferAntialias)
        font.setHintingPreference(
            QFont.PreferFullHinting if sys.platform == "win32" else QFont.PreferDefaultHinting
        )
        self._font_family = font.family()
        self._app.setFont(font)

    @property
    def is_dark(self) -> bool:
        return self._is_dark

    @property
    def theme_id(self) -> str:
        return self._theme_id

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        previous = self._mode
        self._mode = mode if mode in ("system", "light", "dark") else "system"
        self._setting_mode = True
        try:
            self._set_scheme()
            self.apply_theme(self._system_prefers_dark() if self._mode == "system" else self._mode == "dark")
        except Exception:
            self._mode = previous
            self._set_scheme()
            raise
        finally:
            self._setting_mode = False

    def _set_scheme(self):
        hints = self._app.styleHints()
        if hasattr(hints, "setColorScheme"):
            hints.setColorScheme({
                "system": Qt.ColorScheme.Unknown,
                "light": Qt.ColorScheme.Light,
                "dark": Qt.ColorScheme.Dark,
            }[self._mode])

    def set_color_theme(self, theme_id: str) -> None:
        previous = self._theme_id
        self._theme_id = theme_id if theme_id in ("star_trail", "bilibili_blue") else "star_trail"
        try:
            self.apply_theme(self._is_dark)
        except Exception:
            self._theme_id = previous
            raise

    def _system_prefers_dark(self) -> bool:
        scheme = self._app.styleHints().colorScheme()
        if scheme == Qt.ColorScheme.Dark:
            return True
        if scheme == Qt.ColorScheme.Light:
            return False
        return self._native_dark

    def _on_color_scheme_changed(self, scheme):
        # setColorScheme can synchronously emit colorSchemeChanged.
        if self._setting_mode or self._mode != "system":
            return
        if scheme == Qt.ColorScheme.Unknown:
            self.apply_theme(self._system_prefers_dark())
        else:
            self.apply_theme(scheme == Qt.ColorScheme.Dark)

    def apply_theme(self, is_dark: bool) -> None:
        """Apply a theme immediately; also useful for visual verification."""
        sheet = load_stylesheet(
            is_dark, font_scale=self._font_scale, font_family=self._font_family, theme_id=self._theme_id,
        )
        colors = theme_palette(is_dark, self._theme_id)
        palette = QPalette(self._app.palette())
        for role, color in (
            (QPalette.Window, colors.background),
            (QPalette.WindowText, colors.text),
            (QPalette.Base, colors.surface),
            (QPalette.Text, colors.text),
            (QPalette.Button, colors.surface_raised),
            (QPalette.ButtonText, colors.text),
            (QPalette.PlaceholderText, colors.muted),
            (QPalette.Link, colors.active_text),
            (QPalette.Highlight, colors.text_selection),
            (QPalette.HighlightedText, colors.text_selection_text),
        ):
            palette.setColor(role, QColor(color))
        window = next((w for w in self._app.topLevelWidgets() if getattr(w, "_theme_manager", None) is self), None)
        if self._fade is not None and isValid(self._fade):
            self._fade.dismiss()
        self._fade = None
        frame = None
        if (window is not None and window.isVisible() and not window.isMinimized()
                and is_dark != self._is_dark and self._app.property("uiAnimationsEnabled") is not False):
            frame = window.grab()
        self._replace_styles(window, palette, sheet, is_dark)
        self._is_dark = is_dark
        for widget in self._app.topLevelWidgets():
            widget.setProperty("darkTheme", is_dark)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            widget.update()
        if (frame is not None and not frame.isNull() and isValid(window) and window.isVisible()
                and window.size() == frame.deviceIndependentSize().toSize()):
            self._fade = ThemeFade(window, frame)
        self.changed.emit()

    def _replace_styles(self, window, palette, sheet, is_dark):
        app = self._app
        old_sheet, old_palette = app.styleSheet(), app.palette()
        properties = {"darkTheme": is_dark, "colorTheme": self._theme_id, "appearanceMode": self._mode}
        previous = {name: app.property(name) for name in properties}
        filters = [app._control_polish, app._button_focus_filter]
        if window is not None:
            filters.extend(window.theme_event_filters())
        filters = [f for f in filters if f is not None and isValid(f) and not getattr(f, "_disposed", False)]
        # Avoid Python callbacks for each control during Qt's global style change.
        for obj in filters:
            app.removeEventFilter(obj)
        try:
            for name, value in properties.items():
                app.setProperty(name, value)
            if old_sheet:
                app.setStyleSheet("")
            app.setPalette(palette)
            app.setStyleSheet(sheet)
        except Exception:
            for name, value in previous.items():
                app.setProperty(name, value)
            app.setPalette(old_palette)
            app.setStyleSheet(old_sheet)
            raise
        finally:
            for obj in filters:
                if isValid(obj) and not getattr(obj, "_disposed", False):
                    app.installEventFilter(obj)
            # Keep quit handling active during the refresh and restore its priority.
            lifecycle = getattr(window, "_lifecycle", None)
            if lifecycle is not None and isValid(lifecycle) and not lifecycle._disposed:
                app.installEventFilter(lifecycle)
        for widget in app.allWidgets():
            app._control_polish.schedule_fit(widget)
