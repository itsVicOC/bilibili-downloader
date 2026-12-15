"""Shared desktop materials, typography and restrained component state tokens."""

import re
from dataclasses import dataclass, replace
from functools import lru_cache

_FONT_SIZE_PATTERN = re.compile(r"(font-size:\s*)(\d+(?:\.\d+)?)(pt\s*;)")


def scale_font_sizes(stylesheet: str, factor: float) -> str:
    if factor <= 0:
        raise ValueError("font scale must be positive")

    def replace(match):
        value = f"{float(match.group(2)) * factor:.4f}".rstrip("0").rstrip(".")
        return f"{match.group(1)}{value}{match.group(3)}"

    return _FONT_SIZE_PATTERN.sub(replace, stylesheet)


@dataclass(frozen=True)
class UiMetrics:
    control_height: int = 40
    compact_button_height: int = 32
    primary_height: int = 44
    hero_control_height: int = 44
    radius: int = 10
    card_radius: int = 18
    surface_inset: int = 8
    page_title_size: int = 18
    small_radius: int = 4
    border_width: int = 1
    focus_width: int = 2
    indicator_size: int = 18
    icon_stroke: float = 1.8
    row_height: int = 56
    compact_row_height: int = 44
    page_margin: int = 24
    section_gap: int = 16
    card_padding: int = 16
    sidebar_width: int = 208
    sidebar_compact_width: int = 72
    sidebar_breakpoint: int = 1120
    queue_detail_width: int = 280
    queue_detail_gap: int = 16
    queue_detail_breakpoint: int = 1000
    option_card_height: int = 40
    settings_bar_height: int = 64
    output_split_width: int = 920
    download_field_column_width: int = 220
    toolbar_wrap_width: int = 720
    source_resolved_height: int = 68
    short_field_width: int = 320
    number_field_width: int = 184
    item_gap: int = 8
    field_gap: int = 12
    motion_fast: int = 120
    motion_expand: int = 160
    caption_width: int = 46
    caption_height: int = 32


def blend_color(base: str, overlay: str, amount: float) -> str:
    """Opaque state layers keep the same colors in QSS and native painting."""
    return "#" + "".join(
        f"{round(int(base[i:i + 2], 16) * (1 - amount) + int(overlay[i:i + 2], 16) * amount):02x}"
        for i in (1, 3, 5)
    )


@dataclass(frozen=True)
class ThemePalette:
    text: str
    muted: str
    surface: str
    surface_raised: str
    border: str
    border_hover: str
    accent: str
    active_text: str
    accent_hover: str
    accent_pressed: str
    accent_text: str
    danger: str
    danger_surface: str
    danger_border: str
    success: str
    warning: str
    focus: str
    background: str
    sidebar: str
    divider: str
    selection: str
    disabled: str
    primary: str = ""
    primary_hover: str = ""
    primary_pressed: str = ""
    primary_text: str = ""
    hero_start: str = ""
    hero_end: str = ""
    hero_secondary: str = ""
    text_selection: str = "#ad1c5b"
    text_selection_text: str = "#ffffff"

    @property
    def card_border(self):
        return blend_color(self.surface, self.border, .24)

    @property
    def popup_border(self):
        return blend_color(self.surface, self.divider, .7)

    @property
    def confirmation_border(self):
        return blend_color(self.surface, self.divider, .7)

    @property
    def table_header(self):
        return blend_color(self.surface, self.surface_raised, .12)

    @property
    def control_border(self):
        return self.border

    @property
    def control_fill(self):
        return blend_color(self.surface, self.surface_raised, .18)

    @property
    def control_hover(self):
        return blend_color(self.control_fill, self.text, .045)

    @property
    def control_pressed(self):
        return blend_color(self.control_fill, self.text, .08)

    @property
    def row_hover(self):
        return blend_color(self.surface, self.text, .04)

    @property
    def row_divider(self):
        return blend_color(self.surface, self.divider, .28)

    @property
    def subtle_selection(self):
        return blend_color(self.surface, self.selection, .28)

    @property
    def popup(self):
        return blend_color(self.surface, self.surface_raised, .08)

    caption_close_hover = "#c42b1c"
    caption_close_pressed = "#a1261b"

    def tone_surface(self, tone):
        foreground = {"active": self.active_text, "success": self.success,
                      "warning": self.warning, "danger": self.danger}.get(tone, self.muted)
        return blend_color(self.surface, foreground, .09)


UI_METRICS = UiMetrics()
DARK_PALETTE = ThemePalette(
    text="#f4f1f7",
    muted="#b7b0c3",
    surface="#201e2a",
    surface_raised="#292635",
    border="#81798c",
    border_hover="#a69ab5",
    accent="#ff79b3",
    active_text="#ff9ac5",
    accent_hover="#ff96c2",
    accent_pressed="#e75391",
    accent_text="#181319",
    danger="#ffc1cc",
    danger_surface="#422730",
    danger_border="#a15a6d",
    success="#82d9b6",
    warning="#e7ba62",
    focus="#ff9ac5",
    background="#14131b",
    sidebar="#101018",
    divider="#393445",
    selection="#35283f",
    disabled="#867e93",
    primary="#c24573", primary_hover="#bd3b6a", primary_pressed="#a73e65",
    primary_text="#ffffff", text_selection="#a73e65",
)
LIGHT_PALETTE = ThemePalette(
    text="#292430",
    muted="#6a6073",
    surface="#ffffff",
    surface_raised="#f0edf6",
    border="#8b8098",
    border_hover="#706079",
    accent="#ef5f9d",
    active_text="#a93668",
    accent_hover="#e94f91",
    accent_pressed="#d94382",
    accent_text="#251820",
    danger="#9f2945",
    danger_surface="#fff0f3",
    danger_border="#b66b7d",
    success="#247052",
    warning="#7b5a1c",
    focus="#b84777",
    background="#f7f5fb",
    sidebar="#ffffff",
    divider="#e3ddea",
    selection="#fceaf3",
    disabled="#837b8e",
    # Rose hues retain the brand while keeping small white labels readable.
    primary="#b92e68", primary_hover="#a9265c", primary_pressed="#932050",
    primary_text="#ffffff",
)


BLUE_LIGHT_PALETTE = replace(
    LIGHT_PALETTE,
    text="#18191c", muted="#61666d", surface_raised="#f1f2f3",
    border="#7b838d", border_hover="#61666d", accent="#00aeec",
    active_text="#00699d", accent_hover="#40c5f1", accent_pressed="#008ac5",
    accent_text="#18191c", focus="#008ac5", background="#f6f7f8",
    divider="#e3e5e7", selection="#dff6fd", disabled="#9499a0",
    primary="#007faf", primary_hover="#0076a5", primary_pressed="#00699d",
    primary_text="#ffffff",
    text_selection="#007faf",
    hero_start="#ffffff", hero_end="#dff6fd", hero_secondary="#f5c9de",
)
BLUE_DARK_PALETTE = replace(
    DARK_PALETTE,
    text="#e7e9eb", muted="#a2a7ae", surface="#17181a", surface_raised="#222426",
    border="#757a81", border_hover="#a2a7ae", accent="#0087bd",
    active_text="#58b1d4", accent_hover="#2c9cc8", accent_pressed="#006996",
    accent_text="#090b0d", focus="#2c9cc8", background="#101011",
    sidebar="#17181a", divider="#2f3134", selection="#0b202a", disabled="#757a81",
    primary="#007faf", primary_hover="#0076a5", primary_pressed="#00699d",
    primary_text="#ffffff",
    text_selection="#007faf",
    hero_start="#17181a", hero_end="#0c2d3b", hero_secondary="#714b67",
)


def theme_palette(is_dark: bool, theme_id: str = "star_trail") -> ThemePalette:
    if theme_id == "bilibili_blue":
        return BLUE_DARK_PALETTE if is_dark else BLUE_LIGHT_PALETTE
    return DARK_PALETTE if is_dark else LIGHT_PALETTE


def background_overlay_alpha(
    is_dark: bool, theme_id: str = "star_trail", visibility: int | None = None,
    *, builtin: bool = False,
) -> int:
    if visibility is not None:
        return round(255 * (100 - visibility) / 100)
    return round(255 * (20 if is_dark else 10) / 100)


def background_surface_alpha(is_dark: bool) -> int:
    return round(255 * (.20 if is_dark else .16))


def contrast_ratio(first: str, second: str) -> float:
    def luminance(value):
        channels = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        return sum(
            (c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4) * weight
            for c, weight in zip(channels, (.2126, .7152, .0722))
        )
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + .05) / (low + .05)


def glass_text_color(colors: ThemePalette) -> str:
    """Keep small secondary text readable on a more transparent material."""
    channels = [round(int(colors.text[i:i + 2], 16) * .85 + int(colors.muted[i:i + 2], 16) * .15) for i in (1, 3, 5)]
    return "#" + "".join(f"{channel:02x}" for channel in channels)


READING_FIELD_OPACITY = 44
WALLPAPER_CONTROL_OPACITY = 204
TABLE_HEADER_OPACITY = 42
TABLE_DIVIDER_OPACITY = 28


def wallpaper_tones(is_dark: bool, *, clear=False) -> tuple[int, int]:
    """Bound wallpaper detail underneath foreground text."""
    if clear:
        return (16, 100) if is_dark else (164, 249)
    return (22, 92) if is_dark else (187, 246)


@lru_cache(maxsize=16)
def wallpaper_palette(colors: ThemePalette, is_dark: bool, *, clear=True) -> ThemePalette:
    """Strengthen foregrounds against the least favorable material tone."""
    low, high = wallpaper_tones(is_dark, clear=clear)
    value = high + (4 if clear else 0) if is_dark else low
    limit = f"#{value:02x}{value:02x}{value:02x}"
    white_or_black = "#ffffff" if is_dark else "#000000"

    def readable(color, ratio):
        for step in range(41):
            candidate = blend_color(color, white_or_black, step / 40)
            if contrast_ratio(candidate, limit) >= ratio:
                return candidate
        return white_or_black

    return replace(colors, **{
        name: readable(getattr(colors, name), ratio)
        for ratio, names in (
            (4.5, ("muted", "active_text", "success", "warning", "danger")),
            (3, ("border", "border_hover", "focus", "danger_border")),
        )
        for name in names
    })


def translucent(color: str, opacity: int) -> str:
    channels = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return f"rgba({', '.join(map(str, channels))}, {opacity})"


@lru_cache(maxsize=128)
def background_reading_alpha(surface: str, *foregrounds: str) -> int:
    """Smallest safe reading surface over any picture, even at 100% visibility.

    The black/white extremes bound every image channel. Reading surfaces are
    local to text and data rows; empty card space uses the decorative alpha.
    """
    channels = [int(surface[i:i + 2], 16) for i in (1, 3, 5)]
    for alpha in range(256):
        backgrounds = [
            "#" + "".join(f"{round(c * alpha / 255 + extreme * (1 - alpha / 255)):02x}" for c in channels)
            for extreme in (0, 255)
        ]
        if all(contrast_ratio(fg, bg) >= 4.5 for fg in foregrounds for bg in backgrounds):
            return alpha
    return 255


def build_component_overrides(is_dark: bool, theme_id: str = "star_trail") -> str:
    p = theme_palette(is_dark, theme_id)
    w = wallpaper_palette(p, is_dark)
    m = UI_METRICS
    notice = p.tone_surface("warning")
    success_surface = p.tone_surface("success")
    primary = p.primary or p.accent
    primary_hover = p.primary_hover or p.accent_hover
    primary_pressed = p.primary_pressed or p.accent_pressed
    primary_text = p.primary_text or p.accent_text
    stylesheet = f"""
    * {{ font-size: 10.5pt; color: {p.text}; }}
    QSlider {{ min-height: {m.compact_button_height}px; }}
    QSlider::groove:horizontal {{ height: 6px; border-radius: 3px; background: {p.divider}; }}
    QSlider::sub-page:horizontal {{ border-radius: 3px; background: {p.accent}; }}
    QSlider::handle:horizontal {{ width: 16px; margin: -6px 0; border-radius: 9px; background: {primary}; border: 1px solid {p.surface}; }}
    QSlider::handle:horizontal:hover, QSlider::handle:horizontal:focus {{ border-color: {p.focus}; }}
    QSlider::handle:horizontal:disabled, QSlider::sub-page:horizontal:disabled {{ background: {p.muted}; }}
    QWidget {{ background: transparent; }}
    QMainWindow, QDialog {{ background: {p.background}; }}
    QDialog#SettingsEditor[embedded="true"] {{ background: transparent; }}
    #Sidebar {{ background: transparent; border: none; }}
    QFrame#SidebarDock {{ background: {p.control_fill}; border: 1px solid {p.card_border}; border-radius: {m.card_radius}px; }}
    QFrame#SidebarDock #MascotCard {{ background: transparent; border: none; }}
    QPushButton#ModeSegment {{ background: {p.surface}; border: 1px solid {p.card_border}; min-width: 20px; min-height: 26px; padding: 0; }}
    QPushButton#ModeSegment:checked {{ background: {p.selection}; color: {p.active_text}; }}
    QPushButton#ModeSegment:hover {{ border-color: {p.border_hover}; }}
    QPushButton#ModeSegment[keyboardFocus="true"]:focus {{ border-color: {p.focus}; }}
    QWidget#TaskMetric, QWidget#RecordingRate {{ background: {p.control_fill}; border-radius: {m.radius}px; }}
    QLabel#BrandTitle {{ font-size: 15pt; font-weight: 600; }}
    QLabel#PageTitle {{ font-size: {m.page_title_size}px; font-weight: 600; }}
    QLabel#DialogTitle {{ font-size: 18pt; font-weight: 600; }}
    QLabel#SectionTitle {{ font-size: 14px; font-weight: 600; }}
    QLabel#VideoTitle {{ font-size: 18px; font-weight: 600; }}
    #Panel[featured="true"] QLabel#VideoTitle {{ font-size: 20px; }}
    QLabel#FieldLabel {{ color: {p.muted}; font-size: 10.5pt; }}
    QLabel#Caption, QLabel#DialogCaption, QLabel#MetaLabel, QLabel#MutedLabel,
    QLabel#InfoChip {{ color: {p.muted}; font-size: 9pt; }}
    QLabel#HeroEyebrow {{ color: {p.muted}; font-size: 9pt; }}
    QLabel#HeroTitle {{ font-size: 12pt; font-weight: 600; }}
    QPushButton#ProjectWebsite {{ background: {p.control_fill}; border-color: {p.card_border}; }}
    QPushButton#ProjectWebsite:hover {{ background: {p.control_hover}; }}
    QToolBar#WorkspaceToolbar {{ background: transparent; border: none; padding: 0; spacing: 0; }}
    #WorkspaceHeaders {{ background: transparent; }}
    #PageHeader QPushButton {{ min-height: 30px; padding: 0 12px; background: transparent; border-color: transparent; }}
    #PageHeader QPushButton:hover {{ background: {p.control_hover}; }}
    #PageHeader QPushButton:pressed {{ background: {p.control_pressed}; }}
    #PageHeader QPushButton[keyboardFocus="true"]:focus {{ border-color: {p.focus}; }}
    QFrame#SidebarDivider {{ background: {p.divider}; border: none; }}
    QLabel#AccountName {{ font-size: 20px; font-weight: 600; }}
    QFrame#AccountIdentity {{ background: transparent; border: none; }}
    QFrame#AccountDetails {{ background: {p.surface_raised}; border: 1px solid {p.card_border}; border-radius: {m.card_radius}px; }}
    QFrame#AccountDivider {{ background: {p.divider}; border: none; }}
    QLabel#AccountValue {{ font-size: 14px; }}
    QPushButton#SidebarAction::menu-indicator {{ image: none; width: 0; }}
    QMenuBar {{ background: {p.sidebar}; color: {p.text}; border-bottom: 1px solid {p.divider}; padding: 2px 8px; }}
    QMenuBar::item {{ padding: 5px 10px; background: transparent; border-radius: 5px; }}
    QMenuBar::item:selected {{ background: {p.control_hover}; }}
    #Panel, #SectionCard, #ControlPanel, #MascotCard, #DownloadSource, #SettingsForm, #HeroPanel {{
        background: {p.surface_raised}; border: 1px solid {p.card_border}; border-radius: {m.card_radius}px;
    }}
    #Panel[readingSurface="true"], #SectionCard[readingSurface="true"], #HeroPanel[readingSurface="true"] {{
        background: transparent; border-color: transparent;
    }}
    QLabel#InfoChip {{ background: transparent; border: none; padding: 0; }}
    QLabel#EmptyCover {{ background: {p.surface_raised}; border: 1px solid {p.divider}; border-radius: 10px; }}
    QLabel#LoginInstructions {{ background: {p.surface_raised}; border: 1px solid {p.divider}; border-radius: 10px; padding: 12px; }}
    QGroupBox#SettingsSection {{
        background: {p.surface}; border: 1px solid {p.card_border}; border-radius: {m.card_radius}px;
        margin-top: 14px; padding: 20px 16px 16px; font-size: 12pt; font-weight: 600;
    }}
    QGroupBox#SettingsSection::title {{ subcontrol-origin: margin; left: 16px; padding: 0 4px; }}
    QLabel#StatusPill, QLabel#StatusBadge {{
        background: {p.control_fill}; color: {p.muted}; border: none;
        border-radius: 8px; padding: 2px 7px; font-size: 9pt;
    }}
    QLabel[tone="active"], QLabel#StatusBadge[tone="active"] {{ background: {p.tone_surface("active")}; color: {p.active_text}; }}
    QLabel[tone="success"], QLabel#StatusBadge[tone="success"], QLabel#StatusSuccess {{ color: {p.success}; }}
    QLabel[tone="warning"], QLabel#StatusBadge[tone="warning"], QLabel#StatusWarning {{ color: {p.warning}; }}
    QLabel[tone="danger"], QLabel#StatusBadge[tone="danger"], QLabel#StatusDanger {{ color: {p.danger}; }}
    #Notice {{ background: {p.control_fill}; border: 1px solid {p.popup_border}; border-radius: 10px; }}
    #Notice[tone="success"] {{ background: {success_surface}; }}
    #Notice[tone="warning"], QLabel#WarningBanner {{ background: {notice}; color: {p.warning}; }}
    #Notice[tone="danger"] {{ background: {p.tone_surface("danger")}; }}
    QLabel#WarningBanner {{ border: 1px solid {p.divider}; border-radius: 10px; padding: 12px; }}
    QPushButton {{
        min-height: {m.control_height - 2}px; padding: 0 14px;
        border: 1px solid {p.popup_border}; border-radius: {m.radius}px;
        background: {p.surface}; color: {p.text}; font-weight: 500;
    }}
    QPushButton:hover {{ background: {p.control_hover}; }}
    QPushButton:pressed {{ background: {p.control_pressed}; border-color: {p.card_border}; }}
    QPushButton[keyboardFocus="true"]:focus {{ border-color: {p.focus}; }}
    QPushButton:disabled {{ background: {p.surface_raised}; color: {p.disabled}; }}
    QWidget#DiscoveryCard {{
        background: {p.surface}; border: 1px solid {p.card_border}; border-radius: 9px;
    }}
    QPushButton#DiscoveryVideo {{
        padding: 0; border-radius: 8px; border-color: transparent; background: transparent;
    }}
    QPushButton#DiscoveryVideo:hover {{ background: {p.control_hover}; }}
    QPushButton#DiscoveryVideo:pressed {{ background: {p.control_pressed}; }}
    QPushButton#DiscoveryVideo[keyboardFocus="true"]:focus {{ border-color: {p.focus}; }}
    QLabel#DiscoveryTitle {{ color: {p.text}; font-weight: 600; }}
    QPushButton#DiscoveryAction {{
        min-height: 24px; padding: 0 8px; border-radius: 6px; border-color: {p.card_border};
        background: {p.subtle_selection}; color: {p.active_text}; font-weight: 600;
    }}
    QPushButton#DiscoveryAction:hover {{ background: {p.selection}; }}
    QPushButton#DiscoveryAction:pressed {{ background: {p.control_pressed}; }}
    QPushButton#DiscoveryAction:disabled {{ background: {p.control_fill}; color: {p.disabled}; }}
    QPushButton#DiscoveryAction[keyboardFocus="true"]:focus {{ border-color: {p.focus}; }}
    QPushButton#DiscoveryHeaderAction {{
        min-height: 26px; padding: 0 8px; border: 1px solid transparent;
        border-radius: 6px; background: transparent; color: {p.muted};
    }}
    QPushButton#DiscoveryHeaderAction:hover {{ background: {p.control_hover}; color: {p.text}; }}
    QPushButton#DiscoveryHeaderAction[keyboardFocus="true"]:focus {{ border-color: {p.focus}; }}
    QPushButton#SegmentButton {{
        min-height: 30px; padding: 0 8px; font-weight: 400; border: 1px solid transparent;
        background: {p.control_fill}; color: {p.muted};
    }}
    QPushButton#SegmentButton:hover {{ background: {p.control_hover}; color: {p.text}; }}
    QPushButton#SegmentButton:checked {{ background: {p.selection}; color: {p.active_text}; font-weight: 600; }}
    QPushButton#SegmentButton:disabled {{ color: {p.disabled}; }}
    QPushButton#PrimaryButton, QPushButton#DownloadButton, QPushButton#HeroButton {{
        min-height: {m.primary_height - 2}px; background: {primary}; color: {primary_text}; border: 1px solid transparent; font-weight: 600;
    }}
    QPushButton#PrimaryButton:hover, QPushButton#DownloadButton:hover, QPushButton#HeroButton:hover {{ background: {primary_hover}; }}
    QPushButton#PrimaryButton:pressed, QPushButton#DownloadButton:pressed, QPushButton#HeroButton:pressed {{ background: {primary_pressed}; }}
    QPushButton#PrimaryButton:disabled, QPushButton#DownloadButton:disabled, QPushButton#HeroButton:disabled {{ background: {p.surface_raised}; color: {p.disabled}; border-color: {p.divider}; }}
    QPushButton#SubtleButton, QPushButton#SecondaryButton, QPushButton#SidebarAction {{ background: {p.surface}; }}
    QPushButton#SubtleButton:hover, QPushButton#SecondaryButton:hover,
    QPushButton#SidebarAction:hover {{ background: {p.control_hover}; }}
    QPushButton#SubtleButton:pressed, QPushButton#SecondaryButton:pressed,
    QPushButton#SidebarAction:pressed {{ background: {p.control_pressed}; }}
    QPushButton#SubtleButton:disabled, QPushButton#SecondaryButton:disabled,
    QPushButton#SidebarAction:disabled {{ background: {p.control_fill}; color: {p.disabled}; border-color: {p.card_border}; }}
    QPushButton#SidebarAction[signedIn="true"] {{ text-align: center; padding: 0 10px; }}
    QPushButton#SidebarAction[compact="true"] {{ text-align: center; padding: 0; }}
    QPushButton#GhostButton, QPushButton#TextButton, QPushButton#ActivityButton {{ background: {p.control_fill}; border-color: {p.card_border}; color: {p.muted}; }}
    QPushButton#TextButton:hover, QPushButton#GhostButton:hover, QPushButton#ActivityButton:hover {{ background: {p.control_hover}; color: {p.text}; }}
    QPushButton#DangerButton, QPushButton#TableDangerButton {{ color: {p.danger}; background: {p.danger_surface}; }}
    QPushButton#DangerButton:hover, QPushButton#TableDangerButton:hover {{ border-color: {p.danger_border}; }}
    QPushButton#DangerButton:pressed, QPushButton#TableDangerButton:pressed {{ background: {p.tone_surface("danger")}; border-color: {p.danger}; }}
    QPushButton#DangerButton:disabled, QPushButton#TableDangerButton:disabled {{ color: {p.disabled}; background: {p.surface_raised}; }}
    QPushButton#TablePrimaryButton, QPushButton#TableSubtleButton, QPushButton#TableDangerButton, QPushButton#TableRemoveButton,
    QPushButton#ActivityButton {{ min-height: 30px; padding: 0 10px; font-size: 9pt; }}
    QPushButton#ActivityButton {{ border-radius: 15px; }}
    QPushButton#ActivityButton[activityTone="active"] {{ background: {p.selection}; color: {p.active_text}; }}
    QPushButton#ActivityButton[activityTone="recording"] {{ background: {p.danger_surface}; color: {p.danger}; }}
    QPushButton#ActivityButton[activityTone="active"]:hover {{ border-color: {p.border_hover}; }}
    QPushButton#ActivityButton[activityTone="recording"]:hover {{ border-color: {p.danger_border}; }}
    QPushButton#ActivityButton[keyboardFocus="true"]:focus {{ border-color: {p.focus}; }}
    QPushButton#TablePrimaryButton, QPushButton#TableSubtleButton {{ background: transparent; border-color: transparent; }}
    QPushButton#TablePrimaryButton:hover, QPushButton#TableSubtleButton:hover {{ background: {p.control_hover}; }}
    QPushButton#TableSubtleButton:pressed, QPushButton#TablePrimaryButton:pressed {{ background: {p.control_pressed}; }}
    QPushButton#TablePrimaryButton:disabled, QPushButton#TableSubtleButton:disabled {{ color: {p.disabled}; }}
    QPushButton#TablePrimaryButton[keyboardFocus="true"]:focus,
    QPushButton#TableSubtleButton[keyboardFocus="true"]:focus {{ border-color: {p.focus}; }}
    QPushButton#TableRemoveButton {{ background: transparent; border-color: transparent; color: {p.muted}; }}
    QPushButton#TableRemoveButton:hover, QPushButton#TableRemoveButton[keyboardFocus="true"]:focus {{ background: {p.danger_surface}; color: {p.danger}; border-color: {p.danger_border}; }}
    QPushButton#TableRemoveButton:pressed {{ background: {p.danger_surface}; color: {p.danger}; border-color: {p.danger}; }}
    QPushButton#TableRemoveButton:disabled {{ background: transparent; color: {p.disabled}; border-color: transparent; }}
    QPushButton#NavButton, QPushButton#NavButtonActive {{
        min-height: 42px; padding: 0 10px; text-align: left; background: transparent; border-color: transparent; color: {p.muted};
    }}
    QPushButton#NavButton:hover:!pressed {{ background: {p.surface_raised}; color: {p.text}; }}
    QPushButton#NavButtonActive {{ color: {p.text}; font-weight: 600; }}
    QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QComboBox {{
        background: {p.control_fill}; color: {p.text}; border: 1px solid {p.control_border}; border-radius: {m.radius}px;
        min-height: {m.control_height - 2}px; padding: 0 10px; selection-background-color: {p.text_selection}; selection-color: {p.text_selection_text};
    }}
    QPlainTextEdit, QTextEdit {{ padding: 10px; }}
    QTextBrowser#ReleaseNotes {{ background: {p.surface}; color: {p.text}; border: 1px solid {p.card_border}; border-radius: {m.radius}px; padding: 12px; selection-background-color: {p.text_selection}; selection-color: {p.text_selection_text}; }}
    QTextBrowser#ReleaseNotes:focus {{ border-color: {p.card_border}; min-height: 0; }}
    QTextBrowser#ReleaseNotes[keyboardFocus="true"]:focus {{ border-color: {p.focus}; }}
    QLineEdit:hover, QComboBox:hover, QSpinBox:hover {{ background: {p.control_hover}; border-color: {p.border_hover}; }}
    QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QTextEdit:focus, QPlainTextEdit:focus {{ border: 1px solid {p.focus}; min-height: {m.control_height - 2}px; }}
    QLineEdit[readOnly="true"], QPlainTextEdit[readOnly="true"] {{ background: {p.surface_raised}; border: 1px solid {p.card_border}; color: {p.muted}; min-height: {m.control_height - 2}px; }}
    QLineEdit[readOnly="true"]:focus, QPlainTextEdit[readOnly="true"]:focus {{ border-color: {p.focus}; }}
    QLabel#FieldError {{ color: {p.danger}; font-size: 9pt; }}
    QLineEdit[invalid="true"], QComboBox[invalid="true"], QSpinBox[invalid="true"], QTextEdit[invalid="true"], QPlainTextEdit[invalid="true"] {{ border-color: {p.danger_border}; }}
    QLineEdit[invalid="true"]:hover, QLineEdit[invalid="true"]:focus,
    QComboBox[invalid="true"]:hover, QComboBox[invalid="true"]:focus,
    QSpinBox[invalid="true"]:hover, QSpinBox[invalid="true"]:focus,
    QTextEdit[invalid="true"]:focus, QPlainTextEdit[invalid="true"]:focus {{ border-color: {p.danger_border}; }}
    QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{ color: {p.disabled}; background: {p.surface_raised}; border-color: {p.divider}; }}
    QComboBox {{ padding: 0 12px; combobox-popup: 0; }}
    QComboBox:hover {{ background: {p.control_hover}; }}
    QComboBox[popupOpen="true"] {{ background: {p.control_fill}; border-color: {p.focus}; }}
    QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: top right; width: 30px; border: none; }}
    QComboBox::down-arrow {{ image: url(__CHEVRON_ICON__); width: 12px; height: 12px; }}
    QComboBox[customArrow="true"]::down-arrow {{ image: none; }}
    ComboBox::down-arrow {{ image: none; width: 0; height: 0; }}
    QFrame#ComboPopup {{ background: transparent; border: none; }}
    QComboBox QAbstractItemView {{
        background: {p.popup}; color: {p.text}; selection-background-color: {p.selection};
        selection-color: {p.text}; border: 1px solid {p.card_border}; border-radius: {m.radius}px;
        outline: none; padding: 6px;
    }}
    QCheckBox {{ spacing: 8px; padding: 0 4px; min-height: {m.compact_button_height}px; }}
    QCheckBox#DownloadOptionCard {{ min-height: {m.option_card_height}px; padding: 0; border: none; }}
    QCheckBox::indicator {{ width: {m.indicator_size - 2}px; height: {m.indicator_size - 2}px; border: 1px solid {p.control_border}; border-radius: {m.small_radius}px; background: {p.surface}; }}
    QCheckBox::indicator:checked {{ background: {primary}; border-color: {primary}; image: url(__CHECKMARK_ICON__); }}
    QCheckBox::indicator:hover {{ border-color: {p.border_hover}; }}
    QCheckBox::indicator:focus {{ border-color: {p.focus}; }}
    QCheckBox::indicator:checked:focus {{ border-color: {primary}; }}
    QCheckBox:disabled {{ color: {p.disabled}; }}
    QCheckBox::indicator:disabled {{ background: {p.surface_raised}; border-color: {p.divider}; }}
    QCheckBox::indicator:checked:disabled {{ background: {p.border}; }}
    QTableView, QTreeWidget {{
        background: {p.surface}; alternate-background-color: {p.surface}; color: {p.text};
        border: none; border-radius: {m.radius}px; gridline-color: {p.row_divider};
        selection-background-color: {p.selection}; selection-color: {p.text}; outline: none;
    }}
    QTableView::item, QTreeWidget::item {{ padding: 8px; border-bottom: 1px solid {p.row_divider}; }}
    QTableView::item:hover, QTreeWidget::item:hover {{ background: {p.surface_raised}; }}
    QTableView::item:selected, QTreeWidget::item:selected {{ background: {p.selection}; color: {p.text}; }}
    QTableView[wholeRowHover="true"]::item:hover, QTreeWidget[wholeRowHover="true"]::item:hover {{ background: {p.row_hover}; }}
    QTableView[wholeRowHover="true"]::item:selected, QTreeWidget[wholeRowHover="true"]::item:selected {{ background: {p.selection}; color: {p.text}; }}
    QHeaderView::section {{ background: {p.table_header}; color: {p.muted}; border: none; border-bottom: 1px solid {p.card_border}; padding: 0 10px; min-height: 40px; font-size: 9pt; }}
    QTableCornerButton::section {{ background: {p.table_header}; border: none; }}
    QTableView[readingView="true"], QTreeWidget[readingView="true"] {{
        background: transparent; alternate-background-color: transparent;
        border: {m.surface_inset}px solid transparent; border-radius: {m.card_radius}px;
    }}
    QWidget[readingView="true"] QHeaderView {{ background: transparent; }}
    QWidget[readingView="true"] QHeaderView::section, QWidget[readingView="true"] QTableCornerButton::section {{
        background: transparent; border-color: transparent;
    }}
    QTableView#FileInventory QHeaderView::section:first {{ padding-left: 114px; }}
    QWidget[customBackground="true"] QWidget[readingView="true"] QHeaderView::section {{ color: {wallpaper_palette(p, is_dark, clear=False).muted}; }}
    QTableView[readingView="true"]::item, QTreeWidget[readingView="true"]::item {{
        border-bottom: 1px solid {translucent(p.text, TABLE_DIVIDER_OPACITY)};
    }}
    QTableView#DownloadQueue::item {{
        border-top: 2px solid transparent;
        border-bottom: 2px solid transparent;
        background-clip: padding;
    }}
    QTableView#DownloadQueue::item:!selected:!hover {{
        background-color: {p.control_fill};
    }}
    QProgressBar {{ min-height: 16px; max-height: 16px; border: none; border-radius: 5px; background: {p.surface_raised}; color: {p.text}; font-size: 9pt; text-align: center; }}
    QProgressBar::chunk {{ background: {p.accent}; border-radius: 5px; }}
    QProgressBar[captioned="true"] {{ min-height: 28px; max-height: 28px; background: transparent; }}
    QProgressBar#ImportProgress {{ min-height: 6px; max-height: 6px; border-radius: 3px; }}
    QProgressBar#PausedProgress::chunk, QProgressBar#CancelledProgress::chunk {{ background: {p.border}; }}
    QProgressBar#CompletedProgress::chunk {{ background: {p.success}; }}
    QProgressBar#ErrorProgress::chunk {{ background: {p.danger_border}; }}
    QProgressBar#WarningProgress::chunk {{ background: {p.warning}; }}
    QTabWidget::pane {{ border: none; background: transparent; padding-top: 16px; }}
    QTabWidget::tab-bar {{ alignment: left; }}
    QTabWidget#LoginMethods::tab-bar {{ alignment: center; }}
    QTabBar::tab {{
        background: transparent; color: {p.muted}; border: 2px solid transparent;
        border-radius: {m.radius}px; min-height: 36px; padding: 0 16px; margin-right: 4px;
    }}
    QTabBar::tab:selected {{ background: {p.subtle_selection}; color: {p.active_text}; border-bottom-color: {p.accent}; }}
    QTabBar::tab:hover:!selected {{ background: {p.control_hover}; color: {p.text}; }}
    QWidget[customBackground="true"] QTabBar::tab:!selected {{ background: {translucent(p.surface_raised, WALLPAPER_CONTROL_OPACITY)}; color: {w.muted}; }}
    QWidget[customBackground="true"] QTabBar::tab:hover:!selected {{ background: {p.control_hover}; color: {p.text}; }}
    QTabWidget#WorkspaceTabs::pane {{ padding-top: 12px; }}
    QTabBar#WorkspaceTabBar {{ border: none; background: transparent; outline: none; }}
    QTabBar#WorkspaceTabBar::tab {{
        min-height: 30px; margin: 4px 2px; padding: 0 13px; border: 1px solid transparent;
        border-radius: {m.radius}px; background: {p.control_fill}; color: {p.muted}; font-weight: 400;
    }}
    QTabBar#WorkspaceTabBar::tab:hover:!selected {{ background: {p.control_hover}; color: {p.text}; }}
    QTabBar#WorkspaceTabBar::tab:selected {{
        background: transparent; color: {p.active_text}; font-weight: 600; border-color: transparent;
    }}
    QWidget[customBackground="true"] QTabBar#WorkspaceTabBar::tab:!selected {{ background: transparent; color: {w.muted}; }}
    QWidget[customBackground="true"] QTabBar#WorkspaceTabBar::tab:hover:!selected {{ background: {p.control_hover}; color: {p.text}; }}
    QTabBar#WorkspaceTabBar::tab:disabled {{ color: {p.disabled}; }}
    QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
    QScrollArea[readingSurface="true"] {{ border: {m.surface_inset}px solid transparent; border-radius: {m.card_radius}px; }}
    QScrollBar:vertical {{ width: 10px; background: transparent; margin: 4px 1px; }}
    QScrollBar:horizontal {{ height: 10px; background: transparent; margin: 1px 4px; }}
    QScrollBar::handle:vertical {{ min-height: 32px; border-radius: 4px; background: {p.border}; margin: 0 2px; }}
    QScrollBar::handle:horizontal {{ min-width: 32px; border-radius: 4px; background: {p.border}; margin: 2px 0; }}
    QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background: {p.border_hover}; }}
    QScrollBar::handle:vertical:pressed, QScrollBar::handle:horizontal:pressed {{ background: {p.accent}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QStatusBar {{ background: {p.sidebar}; color: {p.muted}; border-top: 1px solid {p.divider}; }}
    QStatusBar[glassSurface="true"] {{ background: transparent; border: none; }}
    QStatusBar::item {{ border: none; }}
    #OutputActionBar QPushButton#TextButton {{ min-height: 30px; padding: 0 8px; }}
    QLineEdit#FooterPath {{ background: transparent; border: 1px solid transparent;
        border-radius: 4px; padding: 0 2px; min-height: 20px; font-size: 10.5pt; }}
    QLineEdit#FooterPath:focus {{ border-color: {p.focus}; }}
    QFrame#ClipboardPrompt {{ background: {p.popup}; border: 1px solid {p.popup_border}; border-radius: {m.card_radius}px; }}
    QFrame#ClipboardPrompt QPushButton {{ min-height: 30px; padding: 0 12px; }}
    QPushButton#ClipboardResolveButton {{ background: {primary}; color: {primary_text}; border: 1px solid transparent; }}
    QPushButton#ClipboardResolveButton:hover {{ background: {primary_hover}; }}
    QPushButton#ClipboardResolveButton:pressed {{ background: {primary_pressed}; }}
    QPushButton#ClipboardResolveButton:disabled {{ background: {p.control_fill}; color: {p.disabled}; }}
    QPushButton#ClipboardResolveButton[keyboardFocus="true"]:focus {{ border-color: {p.focus}; }}
    QMenu {{ background: {p.popup}; color: {p.text}; border: 1px solid {p.popup_border}; border-radius: {m.radius}px; padding: 6px; }}
    QMenu::item {{ padding: 9px 18px; border: 1px solid transparent; border-radius: {m.small_radius}px; }}
    QMenu::item:selected {{ background: {p.subtle_selection}; color: {p.active_text}; }}
    QMenu::item:disabled {{ color: {p.disabled}; }}
    QMenu::separator {{ height: 1px; background: {p.divider}; margin: 6px 12px; }}
    QPushButton[menuButton="true"], QPushButton#TableSubtleButton[menuButton="true"],
    QPushButton#TextButton[menuButton="true"] {{ padding-right: 30px; }}
    QPushButton[menuButton="true"]:open, QPushButton#TableSubtleButton[menuButton="true"]:open,
    QPushButton#TextButton[menuButton="true"]:open {{ background: {p.selection}; border-color: {p.focus}; }}
    QPushButton::menu-indicator {{
        image: url(__CHEVRON_ICON__); width: 12px; height: 12px;
        subcontrol-origin: padding; subcontrol-position: center right; right: 10px;
    }}
    QPushButton::menu-indicator:open {{ image: url(__CHEVRON_UP_ICON__); }}
    QPushButton[disclosure="true"] {{ padding-right: 28px; }}
    QMessageBox {{ background: {p.background}; }}
    QMessageBox QLabel#qt_msgbox_informativelabel {{ min-width: 320px; }}
    QToolTip {{ background: {p.popup}; color: {p.text}; border: 1px solid {p.popup_border}; border-radius: {m.radius}px; padding: 8px; }}
    QFileDialog QListView, QFileDialog QTreeView {{
        background: {p.surface}; color: {p.text}; border: 1px solid {p.card_border};
        border-radius: {m.radius}px; outline: none;
        selection-background-color: {p.subtle_selection}; selection-color: {p.text};
    }}
    QPushButton#StepperButton {{ min-width: 32px; max-width: 32px; padding: 0; }}
    #ActionBar, #OutputActionBar {{ background: {p.surface}; border: 1px solid {p.confirmation_border}; border-radius: {m.card_radius}px; }}
    #ToolSurface {{ background: transparent; border: none; }}
    #ActionBar[glassSurface="true"], #OutputActionBar[glassSurface="true"],
    #SectionCard[glassSurface="true"],
    #HeroPanel[glassSurface="true"] {{ background: transparent; border: none; }}
    QWidget[customBackground="true"] QWidget[readingSurface="true"] {{ background: transparent; }}
    QWidget[customBackground="true"] QLabel#FieldLabel,
    QWidget[customBackground="true"] QLabel#Caption, QWidget[customBackground="true"] QLabel#DialogCaption,
    QWidget[customBackground="true"] QLabel#MetaLabel, QWidget[customBackground="true"] QLabel#MutedLabel,
    QWidget[customBackground="true"] QLabel#InfoChip, QStatusBar[glassSurface="true"] {{ color: {w.muted}; }}
    QWidget[customBackground="true"] QLabel#FieldError {{ color: {w.danger}; }}
    QWidget[customBackground="true"] QPushButton#NavButton {{ color: {w.muted}; }}
    QWidget[customBackground="true"] #SelectionBar QPushButton:enabled {{
        background: {translucent(p.surface_raised, WALLPAPER_CONTROL_OPACITY)}; border-color: {w.control_border}; color: {w.muted};
    }}
    QWidget[customBackground="true"] #SelectionBar QPushButton:enabled:hover {{ background: {p.surface_raised}; }}
    QWidget[customBackground="true"] #SelectionBar QPushButton[keyboardFocus="true"]:enabled:focus {{ border-color: {w.focus}; }}
    #SectionCard[sectionStyle="plain"], #Panel[sectionStyle="plain"] {{
        background: transparent; border: none; border-top: 1px solid {p.card_border}; border-radius: 0;
    }}
    #DownloadSource[sectionStyle="plain"] {{ background: transparent; border: none; }}
    #DownloadSource QTabWidget::pane {{ padding-top: 8px; }}
    #DownloadSource QTabBar {{ margin: 8px 12px 0; }}
    #DownloadSource #DailyRankingHeader QTabBar, #DownloadSource #BatchSourceDiscovery QTabBar {{ margin: 0; }}
    #DailyRankingHeader QTabBar::tab, #BatchSourceDiscovery QTabBar::tab {{ min-height: 26px; margin: 2px; padding: 0 10px; }}
    #SettingsForm {{ background: transparent; border: none; }}
    #SettingsForm #SectionCard {{ background: transparent; border: none; border-radius: 0; }}
    #SettingsForm #SectionCard[settingsDivider="true"], #SettingsForm #SettingsField[settingsDivider="true"] {{
        border-top: 1px solid {translucent(p.text, TABLE_DIVIDER_OPACITY)};
    }}
    #WorkflowFooter {{ border-top: 1px solid {p.card_border}; }}
    QLabel#OutputSelection {{ font-weight: 600; color: {p.text}; }}
    QPushButton#OutputSecondaryButton {{
        min-height: 30px; padding: 0 12px; border: 1px solid {p.popup_border};
        background: {p.surface}; color: {p.text}; font-size: 9pt; font-weight: 500;
    }}
    QPushButton#OutputSecondaryButton:hover {{ background: {p.surface_raised}; color: {p.text}; }}
    QPushButton#OutputSecondaryButton:pressed {{ background: {p.control_pressed}; color: {p.text}; }}
    QPushButton#OutputSecondaryButton[keyboardFocus="true"]:focus {{ border-color: {p.focus}; }}
    QPushButton#OutputSecondaryButton:disabled {{ background: {p.control_fill}; color: {p.disabled}; border-color: {p.card_border}; }}
    QPushButton#StreamChoice, QPushButton#MonitorSwitch {{
        min-height: 28px; padding: 0 8px; border: 1px solid {p.control_border};
        border-radius: {m.radius}px; background: {p.surface}; color: {p.text};
    }}
    QPushButton#MonitorSwitch {{ margin: 0 7px; border-radius: 14px; }}
    QPushButton#StreamChoice:hover, QPushButton#MonitorSwitch:hover {{ background: {p.control_hover}; }}
    QPushButton#StreamChoice:checked, QPushButton#MonitorSwitch:checked {{
        background: {p.selection}; color: {p.active_text}; border-color: {p.accent}; font-weight: 600;
    }}
    QPushButton#StreamChoice:focus, QPushButton#MonitorSwitch:focus {{ border-color: {p.focus}; }}
    QPushButton#StreamChoice:disabled, QPushButton#MonitorSwitch:disabled {{ color: {p.disabled}; border-color: {p.card_border}; }}
    QPushButton#OutputPrimaryButton {{
        min-height: 42px; padding: 0 14px; border: 1px solid transparent;
        background: {primary}; color: {primary_text}; font-weight: 600;
    }}
    QPushButton#OutputPrimaryButton:hover {{ background: {primary_hover}; }}
    QPushButton#OutputPrimaryButton:pressed {{ background: {primary_pressed}; }}
    QPushButton#OutputPrimaryButton:disabled {{ background: {p.surface_raised}; color: {p.disabled}; border-color: {p.divider}; }}
    QDialog#BatchImport[embedded="true"] {{ background: transparent; }}
    QDialog#BatchDraftPopup {{ border: 1px solid {p.popup_border}; background: {p.surface}; }}
    #BatchImport QPushButton#TableSubtleButton {{ background: transparent; color: {p.muted}; }}
    #BatchImport QPushButton#TableSubtleButton:hover {{ background: {p.surface_raised}; color: {p.text}; }}
    #BatchImport QPushButton#TableSubtleButton[warningAction="true"] {{ color: {p.warning}; min-height: 22px; max-height: 22px; }}
    #BatchImport QPushButton#TableSubtleButton[warningAction="true"]:hover {{ color: {p.warning}; }}
    #BatchImport QHeaderView::section {{ min-height: 34px; }}
    #BatchImport QPlainTextEdit {{ border-color: {p.control_border}; }}
    #BatchImport QPlainTextEdit:focus {{ border-color: {p.focus}; }}
    """
    editors = ("QLineEdit", "QComboBox", "QSpinBox", "QTextEdit", "QPlainTextEdit")

    def wallpaper_editors(state=""):
        return ", ".join(f'QWidget[customBackground="true"] {kind}{state}' for kind in editors)

    stylesheet += f"""
    {wallpaper_editors(':enabled')} {{ background: {translucent(p.surface_raised, 224)}; border-color: {w.control_border}; }}
    {wallpaper_editors(':enabled:hover')} {{ background: {translucent(p.surface_raised, 242)}; border-color: {w.border_hover}; }}
    {wallpaper_editors(':enabled:focus')} {{ border-color: {w.focus}; }}
    {wallpaper_editors('[invalid="true"]:enabled')} {{ border-color: {w.danger_border}; }}
    {wallpaper_editors('[invalid="true"]:enabled:focus')}, {wallpaper_editors('[invalid="true"]:enabled:hover')} {{ border-color: {w.danger_border}; }}
    """
    surfaces = ('QWidget[customBackground="true"] QWidget[readingSurface="true"]',
                'QWidget[customBackground="true"] QWidget[glassSurface="true"]',
                'QDialog[customBackground="true"]')
    for state, opacity in ((":enabled", READING_FIELD_OPACITY), (":enabled:hover", 100)):
        selectors = ", ".join(f'{surface} {kind}{state}' for surface in surfaces for kind in editors)
        stylesheet += f"{selectors} {{ background: {translucent(p.surface_raised, opacity)}; }}"
    if theme_id == "bilibili_blue":
        # Keep neutral reading surfaces, with localized sky and rose accents.
        stylesheet += f"""
        QLineEdit[invalid="true"], QComboBox[invalid="true"] {{ border-color: {p.danger_border}; }}
        #MascotCard {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {p.hero_start}, stop:1 {p.hero_end});
        }}
        QLabel#HeroTitle {{ color: {p.active_text}; }}
        QPushButton#TableSubtleButton, QPushButton#GhostButton, QPushButton#TextButton {{ background: transparent; }}
        QPushButton#TableSubtleButton:hover, QPushButton#GhostButton:hover, QPushButton#TextButton:hover {{ background: {p.surface_raised}; }}
        QCheckBox::indicator:checked {{ background: {primary}; border-color: {primary}; }}
        QCheckBox::indicator:checked:disabled {{ background: {p.border}; border-color: {p.divider}; }}
        QTabBar::tab:selected {{
            background: {p.subtle_selection}; color: {p.active_text}; border-bottom-color: {p.accent};
            border-top-left-radius: 8px; border-top-right-radius: 8px;
        }}
        """
    return stylesheet


def readable_fill_text(color: str, dark_text: str) -> str:
    """Pick the higher-contrast foreground for progress text over semantic fills."""

    def luminance(value):
        channels = [int(value[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [
            c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
            for c in channels
        ]
        return sum(c * weight for c, weight in zip(linear, (0.2126, 0.7152, 0.0722)))

    background = luminance(color)

    def contrast(text):
        high, low = sorted((background, luminance(text)), reverse=True)
        return (high + 0.05) / (low + 0.05)

    return max(("#ffffff", "#101018", dark_text), key=contrast)


# Kept as public imports for older callers; the generated stylesheet is the sole layer.
DARK_STYLE = build_component_overrides(True)
LIGHT_OVERRIDES = build_component_overrides(False)
