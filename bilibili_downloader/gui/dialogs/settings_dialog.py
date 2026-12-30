"""Reusable settings editor with an isolated draft and field-level merging."""

import sys
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from bilibili_downloader import __version__
from bilibili_downloader.core.builtin_backgrounds import (
    WORKSPACE_TITLES,
    builtin_background,
)
from bilibili_downloader.core.errors import redact_sensitive_text
from bilibili_downloader.core.ffmpeg import FFmpegManager
from bilibili_downloader.core.models import (
    AUDIO_CODEC_MAP,
    WORKSPACE_NAMES,
    AppSettings,
    DownloadItem,
    OutputMode,
    UpdateChannel,
    VideoInfo,
    VideoPage,
    VideoQuality,
    WindowCloseAction,
)
from bilibili_downloader.core.recorder import check_recorder, find_recorder
from bilibili_downloader.gui.dialogs.file_picker import file_picker
from bilibili_downloader.gui.dialogs.workflow import WorkflowDialog
from bilibili_downloader.gui.resources.paths import background_path
from bilibili_downloader.gui.resources.styles import UI_METRICS
from bilibili_downloader.gui.settings_sections import APPEARANCE_MODES, SettingsSection
from bilibili_downloader.gui.widgets.appearance_preview import (
    ThemePreviewButton,
    WorkspacePreview,
)
from bilibili_downloader.gui.widgets.background_effects import GlassBlurControl
from bilibili_downloader.gui.widgets.background_picker import BackgroundPicker
from bilibili_downloader.gui.widgets.check_box import CheckBox
from bilibili_downloader.gui.widgets.combo_box import ComboBox
from bilibili_downloader.gui.widgets.components import (
    ActionBar,
    ActionButton,
    CollapsibleSection,
    ElidedLabel,
    FieldRow,
    Notice,
    ResponsiveActions,
    ResponsiveFields,
    SectionCard,
    WorkspaceTabs,
    help_text,
    reveal_field,
    scroll_area,
    stepper,
)
from bilibili_downloader.gui.widgets.dialog_shell import AppDialog
from bilibili_downloader.gui.widgets.download_options import (
    DownloadOptionCard,
    DownloadOptions,
)
from bilibili_downloader.gui.widgets.glass_surface import ScrollAreaSurface
from bilibili_downloader.gui.widgets.workspace_background import background_file_key
from bilibili_downloader.utils.validators import render_path_template

NAMING_FIELDS = {
    "title": ("作品标题", "视频作品的完整标题，例如「星轨旅记」。"),
    "author": ("UP 主名称", "视频作者的名称，例如「示例 UP 主」，用于按作者建立目录。"),
    "bvid": ("视频编号（BV 号）", "作品的 B 站视频编号，例如 BV1GJ411x7h7，用于区分同名作品。"),
    "page": ("分 P 序号", "当前分 P 的序号，例如 1、2、3。"),
    "page_padded": ("分 P 序号（补零）", "至少补齐三位的分 P 序号，例如 001、002，便于按顺序排列。"),
    "part": ("分 P 标题", "当前分 P 的小标题；没有标题时使用 P 加序号，例如 P1。"),
    "part_suffix": ("分 P 后缀", "多分 P 时添加下划线和分 P 标题，例如「_夜航篇」；单 P 时为空。"),
    "collection": ("合集名称", "视频所属合集，例如「城市漫游」；缺失时对应目录显示为 untitled（未命名）。"),
    "quality": ("画质", "请求的画质名称，例如 1080P；发生规格回退时，以任务的实际下载结果为准。"),
    "codec": ("视频编码", "请求的视频编码名称，例如 HEVC/H.265；发生规格回退时，以任务的实际下载结果为准。"),
    "series": ("番剧系列名称", "番剧所属系列，例如「示例番剧」；缺失时使用合集名称。"),
    "season": ("番剧季度名称", "番剧当前季度的名称，例如「第二季」；缺失时使用「本季」。"),
    "section": ("章节名称", "番剧所属章节，例如「正片」「特别篇」；缺失时使用「正片」。"),
    "episode": ("单集标题", "番剧当前一集的标题，例如「启程」；缺失时使用作品标题。"),
    "episode_number": ("集号", "当前一集的集号；缺失时使用至少两位的顺序编号，例如 01、02。"),
}


def _setting_value(settings, key):
    for field in key.split("."):
        settings = getattr(settings, field)
    return settings


def _set_setting_value(settings, key, value):
    fields = key.split(".")
    for field in fields[:-1]:
        settings = getattr(settings, field)
    setattr(settings, fields[-1], value)


class _LeadingPathLineEdit(QLineEdit):
    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.setCursorPosition(0)

    def showEvent(self, event):
        super().showEvent(event)
        self.setCursorPosition(0)


class _ProbeSignals(QObject):
    finished = Signal(bool, str)


class _ProbeRunner(QRunnable):
    def __init__(self, signals, kind, path):
        super().__init__()
        self.signals, self.kind, self.path = signals, kind, path

    def run(self):
        try:
            if self.kind == "ffmpeg":
                ok, message = FFmpegManager.check_available(self.path or None)
            else:
                path = find_recorder(self.path)
                check_recorder(path)
                ok, message = True, f"配套录制引擎可用：{path}"
        except Exception as exc:
            ok, message = False, redact_sensitive_text(str(exc))
        try:
            self.signals.finished.emit(ok, message)
        except RuntimeError:
            # A standalone editor may be destroyed while the tool probe runs.
            pass


class SettingsDialog(AppDialog):
    """One editor shared by the settings page and standalone callers."""

    save_requested = Signal()
    cache_requested = Signal()
    update_check_requested = Signal(object)
    update_install_requested = Signal()
    update_cancel_requested = Signal()
    update_archive_requested = Signal()
    update_page_requested = Signal()
    update_channel_changed = Signal()
    dirty_changed = Signal(bool)
    appearance_mode_requested = Signal(str)
    website_requested = Signal()

    def __init__(self, settings: AppSettings, parent=None, embedded=False, background_store=None, *, desktop_platform=None):
        super().__init__(parent)
        self._embedded = embedded
        self._desktop_platform = desktop_platform or sys.platform
        self.setObjectName("SettingsEditor")
        self.setProperty("embedded", embedded)
        self._settings = settings.model_copy(deep=True)
        self._controls = {}
        self._field_rows = {}
        self._probes = {}
        self._background_store = background_store
        self._background_pickers = {}
        if embedded:
            self.setWindowFlags(Qt.Widget)
        else:
            self.setMinimumSize(620, 520)
            self.resize(740, 760)
        self.setWindowTitle("BiliFlow 设置")
        self._setup_ui()
        self.load_settings(settings)
        if not embedded:
            from PySide6.QtCore import QSize

            from bilibili_downloader.gui.window_bounds import ScreenBounds
            self._screen_bounds = ScreenBounds(self, QSize(620, 0))
        for control in self._controls.values():
            if isinstance(control, QLineEdit):
                control.textChanged.connect(self._draft_changed)
                control.textChanged.connect(
                    lambda text, entry=control: entry.setToolTip(text)
                )
            elif isinstance(control, QComboBox):
                control.currentIndexChanged.connect(self._draft_changed)
            elif isinstance(control, QCheckBox):
                control.toggled.connect(self._draft_changed)
            else:
                control.valueChanged.connect(self._draft_changed)

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            0, 0, 0, 0
        ) if self._embedded else layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)
        self.tabs = WorkspaceTabs()
        layout.addWidget(self.tabs, 1)
        self._sections = {}
        download, live, appearance, tools, updates = [
            self._tab(name, section) for name, section in (
                ("下载", SettingsSection.DOWNLOAD),
                ("直播", SettingsSection.LIVE), ("外观", SettingsSection.APPEARANCE),
                ("工具与存储", SettingsSection.TOOLS), ("关于与更新", SettingsSection.ABOUT),
            )
        ]
        paths = SectionCard()
        self._output_dir = _LeadingPathLineEdit()
        self._controls["output_dir"] = self._output_dir
        self._field(
            "output_dir", paths, "保存目录", self._path_row(self._output_dir, True)
        )
        download.addWidget(paths)
        recognition = SectionCard()
        self._clipboard_check = CheckBox("前台识别 B 站剪贴板内容")
        self._controls["clipboard_monitor_enabled"] = self._clipboard_check
        recognition.body.addWidget(self._clipboard_check)
        self._clipboard_check.setToolTip("启动或切回前台时检查剪贴板，确认后联网解析。")
        self._clipboard_check.setAccessibleDescription(self._clipboard_check.toolTip())
        download.addWidget(recognition)
        formats = SectionCard("默认规格")
        self._output_mode_combo = self._combo(
            "default_output_mode",
            formats,
            "输出类型",
            [
                ("视频 / MP4", OutputMode.VIDEO),
                ("仅音频 / M4A 或 FLAC", OutputMode.AUDIO),
            ],
        )
        self._quality_combo = self._combo(
            "default_quality", formats, "画质", [(q.label, q) for q in VideoQuality]
        )
        self._codec_combo = self._combo(
            "default_video_codec",
            formats,
            "视频编码",
            [("H.265 / HEVC", 12), ("H.264 / AVC", 7), ("AV1", 13)],
        )
        self._audio_combo = self._combo(
            "default_audio_quality",
            formats,
            "音质",
            [
                (AUDIO_CODEC_MAP.get(i, str(i)), i)
                for i in (30251, 30250, 30285, 30280, 30216, 0)
            ],
        )
        self._max_concurrent, self._concurrency_down, self._concurrency_up = (
            self._number("max_concurrent_downloads", formats, "最大并发", 1, 8)
        )
        self._concurrency_down.setToolTip("减少并发数")
        self._concurrency_up.setToolTip("增加并发数")
        format_fields = ResponsiveFields(column_width=430)
        # A two-column grid must be able to shrink before it can stack again.
        format_fields.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        format_fields.layout().setSizeConstraint(QLayout.SetNoConstraint)
        for key in ("default_output_mode", "default_quality", "default_video_codec",
                    "default_audio_quality", "max_concurrent_downloads"):
            row = self._field_rows[key]
            row.setMinimumWidth(row.maximumWidth())
            formats.body.removeWidget(row)
            format_fields.add_field(row)
        formats.body.addWidget(format_fields)
        for key, label in (("strict_match", "严格匹配画质、编码与音质"),
                           ("auto_retry_downloads", "网络失败自动重试（30、60、120 秒，最多三轮）")):
            control = CheckBox(label)
            self._controls[key] = control
            formats.body.addWidget(control)
        download.addWidget(formats)
        options = SectionCard("附加内容")
        for key, label, description, icon, attr in (
            ("download_danmaku", "下载弹幕", "ASS", "star", "_danmaku_check"),
            ("download_subtitle", "下载字幕", "中英文 · 含 AI · 独立 SRT", "info", "_subtitle_check"),
            ("download_cover", "保存封面", "图片", "folder", "_cover_check"),
            ("download_metadata", "保存元数据", "JSON", "tasks", "_metadata_check"),
        ):
            control = DownloadOptionCard(label, description, icon)
            self._controls[key] = control
            setattr(self, attr, control)
        self._all_subtitles_check = CheckBox("全部字幕")
        self._controls["download_all_subtitles"] = self._all_subtitles_check
        self._subtitle_check.toggled.connect(self._all_subtitles_check.setEnabled)
        self._subtitle_check.toggled.connect(
            lambda checked: self._all_subtitles_check.setChecked(False) if not checked else None
        )
        self._all_subtitles_check.toggled.connect(
            lambda checked: self._subtitle_check.setChecked(True) if checked else None
        )
        options.body.addWidget(DownloadOptions(
            self._danmaku_check, self._subtitle_check, self._all_subtitles_check,
            self._cover_check, self._metadata_check, max_columns=2,
        ))
        download.addWidget(options)
        self._templates_section = CollapsibleSection("命名与目录")
        self._template_previews = {}
        self._template_paths = {}
        self._template_copy_buttons = {}
        self._template_editors = {}
        self._template_undo = {}
        self._template_undo_buttons = {}
        presets = {
            "path_template": ("按作者归档", "{author}/{title}{part_suffix}"),
            "multipart_path_template": ("默认分 P", "{title}/{page_padded} - {part}"),
            "bangumi_path_template": ("番剧目录", "{series}/{season}/{section}/{episode_number} - {episode}"),
        }
        for key, label, attr in (
            ("path_template", "普通视频", "_path_template"),
            ("multipart_path_template", "多分 P 视频", "_multipart_path_template"),
            ("bangumi_path_template", "番剧", "_bangumi_path_template"),
        ):
            group = SectionCard(label)
            preset = QPushButton(presets[key][0])
            preset.setObjectName("TableSubtleButton")
            preset.clicked.connect(lambda _checked=False, field=key: self._apply_template_preset(field, presets[field][1]))
            group.header.addWidget(preset)
            undo = QPushButton("撤销替换")
            undo.setObjectName("TextButton")
            undo.setEnabled(False)
            undo.clicked.connect(lambda _checked=False, field=key: self._undo_template_preset(field))
            self._template_undo_buttons[key] = undo
            group.header.addWidget(undo)
            preview = ElidedLabel(elide_mode=Qt.ElideMiddle)
            preview.setObjectName("DetailValue")
            self._template_previews[key] = preview
            group.body.addWidget(preview)
            copy_path = QPushButton("复制完整预计路径")
            copy_path.setObjectName("TextButton")
            copy_path.clicked.connect(lambda _checked=False, field=key: QApplication.clipboard().setText(self._template_paths.get(field, "")))
            self._template_copy_buttons[key] = copy_path
            group.body.addWidget(copy_path, alignment=Qt.AlignLeft)
            editor = CollapsibleSection("高级编辑")
            self._template_editors[key] = editor
            entry = self._entry(key, editor, "命名模板")
            setattr(self, attr, entry)
            entry.textChanged.connect(self._update_template_previews)
            variables = ("title", "author", "bvid", "page", "page_padded", "part", "part_suffix", "collection", "quality", "codec")
            if key == "bangumi_path_template":
                variables += ("series", "season", "section", "episode", "episode_number")
            insert = QPushButton("插入字段…")
            insert.setObjectName("TextButton")
            insert.setToolTip("搜索中文名称，查看用途与示例后插入。")
            insert.clicked.connect(lambda _checked=False, field=entry, names=variables: self._insert_naming_field(field, names))
            editor.body.addWidget(insert, alignment=Qt.AlignLeft)
            group.body.addWidget(editor)
            self._templates_section.body.addWidget(group)
        self._path_template.setPlaceholderText("{author}/{title}{part_suffix}")
        self._output_dir.textChanged.connect(self._update_template_previews)
        for combo in (self._output_mode_combo, self._audio_combo, self._quality_combo, self._codec_combo):
            combo.currentIndexChanged.connect(self._update_template_previews)
        self._templates_section.body.addWidget(help_text("仅用于新任务，已有任务保留原位置。"))
        self._template_fields = CollapsibleSection("全部命名字段")
        browse_fields = QPushButton("搜索全部命名字段…")
        browse_fields.setObjectName("TextButton")
        browse_fields.clicked.connect(self._browse_naming_fields)
        self._template_fields.body.addWidget(browse_fields)
        self._templates_section.body.addWidget(self._template_fields)
        download.addWidget(self._templates_section)
        defaults = SectionCard("默认目录与分段")
        self._review_directories_button = QPushButton("核对旧房间目录")
        self._review_directories_button.setObjectName("TextButton")
        self._review_directories_button.clicked.connect(
            lambda: self.tabs.widget(self._sections[SettingsSection.LIVE]).ensureWidgetVisible(self._directory_review)
        )
        self._review_directories_button.hide()
        defaults.header.addWidget(self._review_directories_button)
        self._live_directory = _LeadingPathLineEdit()
        self._controls["live.output_dir"] = self._live_directory
        self._field(
            "live.output_dir",
            defaults,
            "保存目录",
            self._path_row(self._live_directory, True),
        )
        self._number("live.segment_seconds", defaults, "分段时长", 1, 1440, " 分钟")
        defaults.body.addWidget(
            help_text("跟随全局的房间下场使用此目录，本场保留原位置。分段时长仅用于新增房间。")
        )
        self._auto_merge_live = CheckBox("录制结束自动合并 MP4")
        self._controls["live.auto_merge_mp4"] = self._auto_merge_live
        defaults.body.addWidget(self._auto_merge_live)
        defaults.body.addWidget(help_text("正常下播或手动停止后合并至场次目录，保留原始分段。"))
        quality_hint = QLabel(
            "默认用当前可用最高画质。单房间画质在直播页设置，下次拉流生效。"
        )
        quality_hint.setObjectName("MetaLabel")
        quality_hint.setWordWrap(True)
        defaults.body.addWidget(quality_hint)
        live.addWidget(defaults)
        self._directory_review = SectionCard("核对已有房间目录")
        self._directory_review.body.addWidget(Notice(
            "旧版未记录目录来源。请逐个选择跟随全局或保留独立目录，保存前沿用原位置。", "warning"
        ))
        self._directory_choices = {}
        self._live_directory.textChanged.connect(self._update_directory_previews)
        self._directory_review.hide()
        live.addWidget(self._directory_review)
        limits = SectionCard("录制并发与空间")
        self._number("live.max_concurrent", limits, "同时录制", 1, 4)
        self._number("live.minimum_free_bytes", limits, "保留空间", 1, 1024, " GiB")
        limits.body.addWidget(
            Notice(
                "退出或睡眠时无法录制；断线后重新拉流，缺失内容无法补录。",
                "warning",
            )
        )
        live.addWidget(limits)
        self._ffmpeg_path = QLineEdit()
        self._controls["ffmpeg_path"] = self._ffmpeg_path
        self._ffmpeg_path.setPlaceholderText("留空自动检测内置版本或系统 FFmpeg")
        self._recorder_path = QLineEdit()
        self._controls["live.recorder_path"] = self._recorder_path
        self._recorder_path.setPlaceholderText("full 包自动检测；lite 包选择配套引擎")
        self._probe_notices = {}
        engines = SectionCard("工具路径")
        tools.addWidget(engines)
        for kind, text in (("ffmpeg", "检查 FFmpeg"), ("recorder", "检查录制引擎")):
            key = "ffmpeg_path" if kind == "ffmpeg" else "live.recorder_path"
            entry = self._controls[key]
            path_row = self._path_row(entry, False)
            self._field(key, engines, "FFmpeg" if kind == "ffmpeg" else "录制引擎", path_row)
            button = QPushButton("检测")
            button.setAccessibleName(text)
            button.setObjectName("TextButton")
            button.clicked.connect(
                lambda _checked=False, k=kind, b=button: self._probe(k, b)
            )
            path_row.layout().addWidget(button)
            notice = Notice()
            self._probe_notices[kind] = notice
            entry.textChanged.connect(lambda _text, n=notice: n.set_message(""))
            engines.body.addWidget(notice)
        engines.setToolTip("检测当前草稿路径，不自动保存设置。")
        self._probe_notice = self._probe_notices["ffmpeg"]
        storage = SectionCard("断点缓存")
        storage.body.addWidget(
            Notice(
                "先暂停全部下载。仅清理未完成的断点缓存，保留已保存媒体。",
                "warning",
            )
        )
        clear = QPushButton("清理下载缓存")
        clear.setObjectName("DangerButton")
        clear.clicked.connect(self.cache_requested.emit)
        storage.body.addWidget(clear, alignment=Qt.AlignLeft)
        tools.addWidget(storage)
        identity = SectionCard("BiliFlow")
        update_card = SectionCard("软件更新")
        version = QLabel(f"当前版本：v{__version__}")
        version.setObjectName("MetaLabel")
        update_card.body.addWidget(version)
        self._auto_update_check = CheckBox("启动时自动检查更新")
        self._controls["auto_check_updates"] = self._auto_update_check
        update_card.body.addWidget(self._auto_update_check)
        self._update_channel = self._combo(
            "update_channel", update_card, "更新通道",
            [("仅正式版", UpdateChannel.STABLE), ("最新版（含 beta、rc）", UpdateChannel.LATEST)],
        )
        self._update_channel.currentIndexChanged.connect(lambda *_args: self.update_channel_changed.emit())
        self._update_channel.setToolTip("启动检查用已保存通道；手动检查用当前选择，含已跳过版本。")
        self._update_channel.setAccessibleDescription(self._update_channel.toolTip())
        self._update_notice = Notice()
        update_card.body.addWidget(self._update_notice)
        self._update_progress = QProgressBar()
        self._update_progress.setRange(0, 100)
        self._update_progress.hide()
        update_card.body.addWidget(self._update_progress)
        update_actions = QHBoxLayout()
        self._check_update_btn = QPushButton("检查更新")
        self._check_update_btn.setObjectName("PrimaryButton")
        self._check_update_btn.clicked.connect(lambda: self.update_check_requested.emit(self._update_channel.currentData()))
        update_card.header.addWidget(self._check_update_btn)
        self._install_update_btn = QPushButton("安装并重启")
        self._install_update_btn.setObjectName("PrimaryButton")
        self._install_update_btn.clicked.connect(self.update_install_requested.emit)
        self._install_update_btn.hide()
        self._cancel_update_btn = QPushButton("取消下载")
        self._cancel_update_btn.clicked.connect(self.update_cancel_requested.emit)
        self._cancel_update_btn.hide()
        for button in (self._install_update_btn, self._cancel_update_btn):
            update_actions.addWidget(button)
        update_actions.addStretch()
        update_card.body.addLayout(update_actions)
        self._open_update_archive = QPushButton("打开更新包")
        self._open_update_archive.clicked.connect(self.update_archive_requested.emit)
        self._open_update_archive.hide()
        update_card.body.addWidget(self._open_update_archive, alignment=Qt.AlignLeft)
        release_page = QPushButton("版本下载页")
        release_page.setObjectName("TextButton")
        release_page.clicked.connect(self.update_page_requested.emit)
        update_card.body.addWidget(release_page, alignment=Qt.AlignLeft)
        updates.addWidget(update_card)
        website = QPushButton("访问 BiliFlow 官网")
        website.setObjectName("ProjectWebsite")
        website.clicked.connect(self.website_requested.emit)
        identity.body.addWidget(website, alignment=Qt.AlignLeft)
        updates.addWidget(identity)
        appearance.setSpacing(12)
        mode_card = SectionCard()
        mode_card.body.setSpacing(8)
        self._mode_buttons = QButtonGroup(self)
        modes = QHBoxLayout()
        for index, (label, mode) in enumerate(APPEARANCE_MODES):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setObjectName("SegmentButton")
            button.setAccessibleName(f"外观模式：{label}")
            button.setMinimumWidth(100)
            button.setMaximumWidth(144)
            self._mode_buttons.addButton(button, index)
            modes.addWidget(button)
        self._mode_buttons.idClicked.connect(
            lambda index: self.appearance_mode_requested.emit(APPEARANCE_MODES[index][1])
        )
        if self._desktop_platform == "win32":
            window_card = SectionCard("窗口")
            self._combo(
                "windows_close_action", window_card, "关闭窗口时",
                [("每次询问", WindowCloseAction.ASK),
                 ("最小化到系统托盘", WindowCloseAction.TRAY),
                 ("彻底退出", WindowCloseAction.QUIT)],
            )
            appearance.addWidget(window_card)
        self._theme_combo = self._combo(
            "appearance.theme", mode_card, "主题",
            [("星河", "star_trail"), ("晴海", "bilibili_blue")],
        )
        self._theme_combo.setItemData(0, "粉紫星空，支持日间与夜间", Qt.ToolTipRole)
        self._theme_combo.setItemData(1, "晴空青蓝与柔粉微光，支持日间与夜间", Qt.ToolTipRole)
        self._field_rows["appearance.theme"].hide()
        previews = QHBoxLayout()
        self._theme_buttons = QButtonGroup(self)
        for index, (name, description, theme_id) in enumerate((
            ("星河", "粉紫星空 · 温暖柔和", "star_trail"),
            ("晴海", "晴空青蓝 · 柔粉微光", "bilibili_blue"),
        )):
            button = ThemePreviewButton(name, description, theme_id)
            self._theme_buttons.addButton(button, index)
            previews.addWidget(button, 1)
        self._theme_buttons.idClicked.connect(self._theme_combo.setCurrentIndex)
        self._theme_combo.currentIndexChanged.connect(self._sync_appearance_preview)
        modes.addStretch()
        modes.addLayout(previews)
        mode_card.body.addLayout(modes)
        self._glass_blur = GlassBlurControl()
        self._controls["appearance.glass_blur"] = self._glass_blur
        self._glass_blur.setToolTip("所有工作区共用，保存后应用")
        self._glass_blur.valueChanged.connect(self._sync_glass_blur)
        protect = CheckBox("高可读玻璃")
        protect.setToolTip("加深壁纸上文字区域的底色，保存后应用到所有工作区。")
        self._controls["appearance.high_readability_glass"] = protect
        protect.toggled.connect(self._sync_workspace_preview)
        glass_controls = QHBoxLayout()
        glass_controls.setSpacing(16)
        glass_controls.addWidget(self._glass_blur, 1)
        glass_controls.addWidget(protect)
        mode_card.body.addLayout(glass_controls)
        appearance.insertWidget(0, mode_card)
        glass = SectionCard()
        self._glass_card = glass
        self._preview_workspace = ComboBox()
        self._preview_workspace.setAccessibleName("外观预览工作区")
        self._preview_pickers = QStackedWidget()
        for workspace in WORKSPACE_NAMES:
            title = WORKSPACE_TITLES[workspace]
            self._preview_workspace.addItem(title, workspace)
            picker = BackgroundPicker(title, self._background_store, workspace=workspace, compact=True)
            self._preview_pickers.addWidget(picker)
            self._background_pickers[workspace] = picker
            picker.changed.connect(self._draft_changed)
            picker.changed.connect(self._sync_workspace_preview)
        preview_controls = QHBoxLayout()
        preview_controls.addWidget(self._preview_workspace, alignment=Qt.AlignTop)
        preview_controls.addWidget(self._preview_pickers, 1)
        self._enlarge_preview = ActionButton("放大预览")
        self._enlarge_preview.setObjectName("TextButton")
        self._enlarge_preview.clicked.connect(self._show_enlarged_preview)
        preview_controls.addWidget(self._enlarge_preview, alignment=Qt.AlignTop)
        glass.body.addLayout(preview_controls)
        self._glass_preview = WorkspacePreview("视频下载", QPixmap(), "star_trail")
        self._glass_preview.setAccessibleName("整窗液态玻璃效果预览")
        self._glass_preview.setFixedHeight(176)
        glass.body.addWidget(self._glass_preview)
        self._preview_workspace.currentIndexChanged.connect(self._sync_workspace_preview)
        appearance.insertWidget(1, glass)
        for column in (download, live, tools, updates, appearance):
            for card in column.parentWidget().findChildren(SectionCard):
                card.set_plain()
                card.body.setContentsMargins(0, 12, 0, 12)
            for index in range(1, column.count()):
                group = column.itemAt(index).widget()
                if isinstance(group, SectionCard):
                    group.setProperty("settingsDivider", True)
            column.addStretch()
        self._notice = Notice()
        layout.addWidget(self._notice)
        self._action_bar = ActionBar(compact=True)
        self._action_bar.setAccessibleName("设置保存操作")
        footer = self._action_bar.row
        self._draft_label = ElidedLabel("已保存")
        self._draft_label.setObjectName("MetaLabel")
        footer.addWidget(self._draft_label, 1)
        self._settings_actions = ResponsiveActions()
        footer.addWidget(self._settings_actions)
        self._reset_btn = ActionButton("撤销修改")
        self._reset_btn.setObjectName("OutputSecondaryButton")
        self._reset_btn.clicked.connect(lambda: self.load_settings(self._settings))
        self._settings_actions.row.addWidget(self._reset_btn)
        self._save_btn = ActionButton("保存设置")
        self._save_btn.setProperty("alwaysVisible", True)
        self._save_btn.setAutoDefault(not self._embedded)
        self._save_btn.setDefault(not self._embedded)
        self._save_btn.setObjectName("PrimaryButton")
        self._save_btn.setMinimumWidth(128)
        self._save_btn.setFixedHeight(44)
        self._save_btn.clicked.connect(self._accept_if_valid)
        if not self._embedded:
            cancel = ActionButton("取消")
            cancel.setProperty("alwaysVisible", True)
            cancel.setObjectName("OutputSecondaryButton")
            cancel.clicked.connect(self.reject)
            self._settings_actions.row.addWidget(cancel)
        self._settings_actions.row.addWidget(self._save_btn)
        layout.addWidget(self._action_bar)

    def _sync_appearance_preview(self, *_args):
        index = self._theme_combo.currentIndex()
        button = self._theme_buttons.button(index)
        if button:
            button.setChecked(True)
        for picker in self._background_pickers.values():
            picker.set_theme(self._theme_combo.currentData())
        self._glass_preview.theme_id = self._theme_combo.currentData()
        self._sync_workspace_preview()

    def _sync_workspace_preview(self, *_args):
        workspace = self._preview_workspace.currentData()
        picker = self._background_pickers[workspace]
        self._preview_pickers.setCurrentWidget(picker)
        preview = self._glass_preview
        preview.title = WORKSPACE_TITLES[workspace]
        preview.workspace = workspace
        preview.pixmap = picker.preview.pixmap()
        preview.visibility = picker.visibility
        preview.builtin = builtin_background(picker.reference) is not None
        preview.pixel_art = picker.preview.pixel_art
        preview.high_readability = self._controls["appearance.high_readability_glass"].isChecked()
        preview.viewport_size = self.window().size()
        preview.update()

    def _sync_glass_blur(self, *_args):
        value = self._glass_blur.value()
        self._glass_preview.glass_blur = value
        self._glass_preview.update()
        for picker in self._background_pickers.values():
            picker.set_glass_blur(value)

    def _show_enlarged_preview(self):
        source = self._glass_preview
        dialog = WorkflowDialog(f"{source.title}预览", parent=self, confirm="关闭")
        dialog.cancel_button.hide()
        dialog.confirm_button.setObjectName("OutputSecondaryButton")
        preview = WorkspacePreview(
            source.title, source.pixmap, source.theme_id, visibility=source.visibility,
            builtin=source.builtin, pixel_art=source.pixel_art, workspace=source.workspace,
        )
        preview.setAccessibleName(source.accessibleName())
        preview.viewport_size = QSize(source.viewport_size)
        preview.glass_blur = source.glass_blur
        preview.high_readability = source.high_readability
        preview.is_dark = source.is_dark
        dialog.body.addWidget(preview, 1)
        screen = self.screen().availableGeometry()
        size = source.viewport_size.scaled(screen.size() - QSize(110, 160), Qt.KeepAspectRatio)
        dialog.resize(size + QSize(48, 105))
        dialog.exec()
        dialog.deleteLater()

    def _insert_naming_field(self, entry, variables):
        from bilibili_downloader.gui.dialogs.naming_fields import insert_naming_field
        insert_naming_field(entry, {key: NAMING_FIELDS[key] for key in variables}, self)

    def _browse_naming_fields(self):
        from bilibili_downloader.gui.dialogs.naming_fields import NamingFieldDialog
        NamingFieldDialog(NAMING_FIELDS, self, read_only=True).exec()

    def _apply_template_preset(self, key, value):
        self._template_undo[key] = self._controls[key].text()
        self._template_undo_buttons[key].setEnabled(True)
        self._controls[key].setText(value)

    def _undo_template_preset(self, key):
        if key in self._template_undo:
            self._controls[key].setText(self._template_undo.pop(key))
            self._template_undo_buttons[key].setEnabled(False)

    def _update_template_previews(self, *_args):
        info = VideoInfo(title="星轨旅记", author="示例UP主", bvid="BV1DEMO", cid=1,
                         collection_title="城市漫游", series_title="示例番剧", season_title="第一季",
                         section_title="正片", episode_title="出发", episode_number="01")
        for key, preview in self._template_previews.items():
            try:
                sample = info.model_copy(update={"pages": [VideoPage(cid=1, page=1, part="出发"), VideoPage(cid=2, page=2, part="抵达")]} if key == "multipart_path_template" else {})
                item = DownloadItem(video_info=sample, path_template=self._controls[key].text(),
                                    output_mode=self._output_mode_combo.currentData() or OutputMode.VIDEO,
                                    selected_audio_quality=self._audio_combo.currentData() or 30280,
                                    selected_quality=self._quality_combo.currentData() or VideoQuality.Q1080P,
                                    selected_video_codec=self._codec_combo.currentData() or 12)
                path = Path(self._output_dir.text() or ".").expanduser().absolute() / item.relative_output_path
                preview.set_full_text(f"示例：{item.relative_output_path}")
                preview.setToolTip(str(path))
                self._template_paths[key] = str(path)
                self._template_copy_buttons[key].setEnabled(True)
                preview.setAccessibleDescription(f"完整预计路径：{path}")
            except ValueError as exc:
                preview.set_full_text(f"请检查命名规则：{exc}")
                self._template_paths.pop(key, None)
                self._template_copy_buttons[key].setEnabled(False)

    def resizeEvent(self, event):
        if hasattr(self, "_glass_preview"):
            self._sync_workspace_preview()
        super().resizeEvent(event)

    def set_update_busy(self, busy, kind):
        self._check_update_btn.setEnabled(not busy)
        self._install_update_btn.setEnabled(not busy)
        self._update_progress.setRange(0, 0 if busy and kind == "stage" else 100)
        self._update_progress.setVisible(busy and kind in ("download", "stage"))
        self._cancel_update_btn.setVisible(busy and kind in ("download", "stage"))
        self._cancel_update_btn.setText("取消下载" if kind == "download" else "取消准备")

    def set_pending_update(self, prepared):
        self._install_update_btn.setVisible(prepared is not None and not prepared.reason)
        self._open_update_archive.setVisible(prepared is not None)

    def _tab(self, name, section):
        body = QWidget()
        wrapper = QVBoxLayout(body)
        wrapper.setContentsMargins(0, 0, 4, 0)
        form = SectionCard()
        form.setObjectName("SettingsForm")
        form.setProperty("readingSurface", False)
        wrapper.addWidget(form)
        column = form.body
        column.setSpacing(16)
        scroll = scroll_area(body, scroll_edge=True)
        scroll._reading_surface = ScrollAreaSurface(scroll)
        self._sections[section] = self.tabs.addTab(scroll, name)
        return column

    def show_section(self, section):
        self.tabs.setCurrentIndex(self._sections[SettingsSection(section)])

    @property
    def current_section(self):
        return next(section for section, index in self._sections.items() if index == self.tabs.currentIndex())

    def sync_appearance_mode(self, mode):
        """Rebase the immediate preference without replacing any other draft."""
        self._settings.appearance.mode = mode
        index = next(i for i, (_, value) in enumerate(APPEARANCE_MODES) if value == mode)
        self._mode_buttons.button(index).setChecked(True)
        self._draft_changed()

    def _field(self, key, card, label, control):
        row = FieldRow(label, control, label_width=132)
        row.setObjectName("SettingsField")
        row.setAttribute(Qt.WA_StyledBackground, True)
        row.setProperty("settingsDivider", any(
            isinstance(card.body.itemAt(index).widget(), FieldRow) for index in range(card.body.count())
        ))
        row.layout().setContentsMargins(0, 4, 0, 0)
        self._field_rows[key] = row
        card.body.addWidget(row)
        return row

    def _entry(self, key, card, label):
        entry = QLineEdit()
        self._controls[key] = entry
        self._field(key, card, label, entry)
        return entry

    def _combo(self, key, card, label, values):
        combo = ComboBox()
        for text, value in values:
            combo.addItem(text, value)
        self._controls[key] = combo
        self._field(key, card, label, combo)
        combo.setMaximumWidth(UI_METRICS.short_field_width)
        self._field_rows[key].setMaximumWidth(104 + UI_METRICS.short_field_width)
        return combo

    def _number(self, key, card, label, low, high, suffix=""):
        spin = QSpinBox()
        spin.setRange(low, high)
        spin.setSuffix(suffix)
        self._controls[key] = spin
        row, down, up = stepper(spin)
        self._field(key, card, label, row)
        row.setMaximumWidth(UI_METRICS.number_field_width)
        self._field_rows[key].setMaximumWidth(104 + UI_METRICS.number_field_width)
        return spin, down, up

    def _path_row(self, entry, folder):
        # Directories share one picker interaction; executable paths remain editable.
        entry.setReadOnly(folder)
        row = QWidget()
        row.setFocusProxy(entry)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(entry, 1)
        browse = QPushButton("选择…")
        browse.clicked.connect(lambda: self._browse(entry, folder))
        layout.addWidget(browse)
        return row

    def _browse(self, entry, folder):
        def selected(value):
            entry.setText(value)
            entry.setToolTip(value)
            entry.setCursorPosition(0)
        picker = file_picker(self)
        if folder:
            picker.directory("选择保存目录", entry.text(), selected)
        else:
            picker.open_file("选择可执行文件", entry.text(), "", selected)

    def _background_files(self, settings):
        try:
            return tuple(
                background_file_key(background_path(getattr(settings.appearance.backgrounds, name), self._background_store))
                for name in WORKSPACE_NAMES
            )
        except OSError:
            return None

    def refresh_settings(self, settings):
        files = self._background_files(settings)
        if files is None or files != self._loaded_files or settings != self._settings or any(
            isinstance(control, QLineEdit) and control.text() != _setting_value(settings, key)
            for key, control in self._controls.items()
        ):
            self.load_settings(settings)
            return
        for control in self._controls.values():
            if isinstance(control, QLineEdit):
                control.setCursorPosition(0)
        for row in self._field_rows.values():
            if row.error.text() or row.control.property("invalid"):
                row.set_error("")
        self._refresh_previews()

    def load_settings(self, settings, *, keep_directory_choices=False):
        self._loaded_files = self._background_files(settings)
        previous_channel = self._update_channel.currentData()
        self._settings = settings.model_copy(deep=True)
        for _, choice in (() if keep_directory_choices else getattr(self, "_directory_choices", {}).values()):
            choice.blockSignals(True)
            choice.setCurrentIndex(0)
            choice.blockSignals(False)
        for key, control in self._controls.items():
            value = _setting_value(settings, key)
            if key == "live.segment_seconds":
                value //= 60
            elif key == "live.minimum_free_bytes":
                value //= 1024**3
            control.blockSignals(True)
            if isinstance(control, QLineEdit):
                control.setText(value)
                control.setToolTip(value)
                control.setCursorPosition(0)
            elif isinstance(control, QComboBox):
                control.setCurrentIndex(max(0, control.findData(value)))
            elif isinstance(control, QCheckBox):
                control.setChecked(value)
            else:
                control.setValue(value)
            control.blockSignals(False)
            # Stepper endpoints must also update after loading a blocked spinbox.
            if isinstance(control, QSpinBox):
                control.valueChanged.emit(control.value())
        for row in self._field_rows.values():
            row.set_error("")
        for workspace, picker in self._background_pickers.items():
            picker.set_reference(getattr(settings.appearance.backgrounds, workspace))
            picker.set_visibility(getattr(settings.appearance.background_visibility, workspace))
        self._refresh_previews()
        if previous_channel != self._update_channel.currentData():
            self.update_channel_changed.emit()

    def _refresh_previews(self):
        self._notice.set_message("")
        for notice in self._probe_notices.values():
            notice.set_message("")
        self._update_directory_previews()
        self._draft_changed()
        self._sync_appearance_preview()
        self._sync_glass_blur()
        self.sync_appearance_mode(self._settings.appearance.mode)
        self._all_subtitles_check.setEnabled(self._subtitle_check.isChecked())
        self._update_template_previews()

    def sync_close_action(self, action):
        """Rebase just this preference without overwriting other edited fields."""
        self._settings.windows_close_action = action
        control = self._controls.get("windows_close_action")
        if control is not None:
            control.blockSignals(True)
            control.setCurrentIndex(control.findData(action))
            control.blockSignals(False)
        self._draft_changed()

    def _draft_values(self):
        values = {}
        for key, control in self._controls.items():
            if isinstance(control, QLineEdit):
                value = control.text().strip()
            elif isinstance(control, QComboBox):
                value = control.currentData()
            elif isinstance(control, QCheckBox):
                value = control.isChecked()
            else:
                value = control.value()
            if key == "live.segment_seconds":
                value = (
                    self._settings.live.segment_seconds
                    if value == self._settings.live.segment_seconds // 60
                    else value * 60
                )
            elif key == "live.minimum_free_bytes":
                value = (
                    self._settings.live.minimum_free_bytes
                    if value == self._settings.live.minimum_free_bytes // 1024**3
                    else value * 1024**3
                )
            values[key] = value
        for workspace, picker in self._background_pickers.items():
            values[f"appearance.backgrounds.{workspace}"] = picker.reference
            for mode in ("light", "dark"):
                values[f"appearance.background_visibility.{workspace}.{mode}"] = getattr(
                    picker.visibility, mode
                )
        values["download_subtitle"] |= values["download_all_subtitles"]
        return values

    def get_settings(self):
        draft = self._settings.model_copy(deep=True)
        for key, value in self._draft_values().items():
            _set_setting_value(draft, key, value)
        return draft

    def merge_into(self, latest):
        draft = self.get_settings()
        merged = latest.model_copy(deep=True)
        for key in self._draft_values():
            value = _setting_value(draft, key)
            if value != _setting_value(self._settings, key):
                _set_setting_value(merged, key, value)
        return merged

    @property
    def dirty(self):
        # Invalid text is still an editable draft; validate only on save.
        return bool(self.directory_modes()) or any(
            picker.busy or picker.prepared is not None
            for picker in self._background_pickers.values()
        ) or any(
            value
            != _setting_value(self._settings, key)
            for key, value in self._draft_values().items()
        )

    def set_live_rooms(self, rows):
        """Keep a migration draft stable while live snapshots refresh."""
        legacy = {row["room_id"]: row for row in rows if row.get("output_dir_mode", "known") is None}
        changed = set(self._directory_choices) != legacy.keys()
        for room_id in set(self._directory_choices) - legacy.keys():
            field, _ = self._directory_choices.pop(room_id)
            self._directory_review.body.removeWidget(field)
            field.deleteLater()
        for room_id, row in legacy.items():
            if room_id in self._directory_choices:
                continue
            choice = ComboBox()
            choice.addItem("待确认 · 暂用原目录", None)
            choice.addItem("跟随全局保存目录", "default")
            choice.addItem("保留独立目录", "custom")
            choice.setMinimumWidth(180)
            field = QWidget()
            heading = QHBoxLayout(field)
            heading.setContentsMargins(0, 0, 0, 0)
            room_name = ElidedLabel(f"{row['author'] or '未命名直播间'} · 房间 {room_id}")
            heading.addWidget(room_name, 1)
            heading.addWidget(choice)
            field.setToolTip(row["output_dir"])
            # Show the original path without forcing the settings page wider.
            wrapper = QWidget()
            column = QVBoxLayout(wrapper)
            column.setContentsMargins(0, 0, 0, 0)
            column.addWidget(field)
            path = ElidedLabel(f"原目录：{row['output_dir']}")
            path.setObjectName("MetaLabel")
            column.addWidget(path)
            wrapper.original_directory = row["output_dir"]
            wrapper.preview = ElidedLabel("下一场：等待核对")
            wrapper.preview.setObjectName("MetaLabel")
            column.addWidget(wrapper.preview)
            self._directory_review.body.addWidget(wrapper)
            self._directory_choices[room_id] = (wrapper, choice)
            choice.currentIndexChanged.connect(self._draft_changed)
            choice.currentIndexChanged.connect(self._update_directory_previews)
        self._directory_review.setVisible(bool(legacy))
        self._review_directories_button.setText(f"核对 {len(legacy)} 个旧房间")
        self._review_directories_button.setVisible(bool(legacy))
        if changed:
            self._draft_changed()

    def _update_directory_previews(self, *_args):
        for wrapper, choice in self._directory_choices.values():
            mode = choice.currentData()
            path = self._live_directory.text().strip() if mode == "default" else wrapper.original_directory
            wrapper.preview.set_full_text(f"下一场：{path}" if mode else "下一场：待确认，继续使用原目录")

    def directory_modes(self):
        return {room_id: choice.currentData() for room_id, (_, choice) in self._directory_choices.items()
                if choice.currentData() is not None}

    def _draft_changed(self, *_args):
        dirty = self.dirty
        self._draft_label.set_full_text("未保存" if dirty else "已保存")
        self._reset_btn.setEnabled(dirty)
        self._save_btn.setEnabled(
            (dirty or not self._embedded)
            and not any(picker.busy for picker in self._background_pickers.values())
        )
        self.dirty_changed.emit(dirty)

    def validate(self):
        if any(picker.busy for picker in self._background_pickers.values()):
            self._notice.set_message("图片读取中，请稍后保存。", "warning")
            return False
        for row in self._field_rows.values():
            row.set_error("")
        checks = [
            (
                self._output_dir,
                bool(self._output_dir.text().strip()),
                "请选择有效的下载保存目录",
            ),
            (
                self._live_directory,
                bool(self._live_directory.text().strip()) and not Path(self._live_directory.text().strip()).expanduser().is_file(),
                "请选择有效的录制保存目录",
            ),
        ]
        for entry in (self._ffmpeg_path, self._recorder_path):
            checks.append(
                (
                    entry,
                    not entry.text().strip()
                    or Path(entry.text().strip()).expanduser().is_file(),
                    "工具路径不是有效文件",
                )
            )
        for entry, valid, message in checks:
            if not valid:
                self._show_validation(entry, message)
                return False
        values = {
            key: key
            for key in (
                "title",
                "author",
                "bvid",
                "page",
                "page_padded",
                "part",
                "part_suffix",
                "collection",
                "series",
                "season",
                "section",
                "episode",
                "episode_number",
                "quality",
                "codec",
            )
        }
        for entry in (self._path_template, self._multipart_path_template, self._bangumi_path_template):
            try:
                render_path_template(entry.text(), values)
            except ValueError as exc:
                self._show_validation(entry, str(exc))
                return False
        self._notice.set_message("")
        return True

    def install_backgrounds(self, store):
        for picker in self._background_pickers.values():
            if picker.prepared is not None:
                store.install(picker.prepared)

    def _show_validation(self, entry, message):
        section = (
            SettingsSection.LIVE if entry is self._live_directory else
            SettingsSection.TOOLS if entry in (self._ffmpeg_path, self._recorder_path) else
            SettingsSection.DOWNLOAD
        )
        self.show_section(section)
        if entry in (self._path_template, self._multipart_path_template, self._bangumi_path_template):
            self._templates_section.set_expanded(True)
            for key, editor in self._template_editors.items():
                if self._controls[key] is entry:
                    editor.set_expanded(True)
        self._notice.set_message(message, "danger")
        for key, control in self._controls.items():
            if control is entry and key in self._field_rows:
                row = self._field_rows[key]
                row.set_error(message)
                scroll = self.tabs.currentWidget()
                # Expansion and error text change the layout on the next pass.
                reveal_field(scroll, row)
                break
        entry.setFocus()

    def _accept_if_valid(self):
        if self.validate():
            self.save_requested.emit() if self._embedded else self.accept()

    def _probe(self, kind, button):
        if kind in self._probes:
            return
        button.setEnabled(False)
        button.setText("检测中…")
        notice = self._probe_notices[kind]
        self._probe_notice = notice
        signals = _ProbeSignals(self)
        entry = self._ffmpeg_path if kind == "ffmpeg" else self._recorder_path
        requested_path = entry.text().strip()
        runner = _ProbeRunner(signals, kind, requested_path)
        self._probes[kind] = (signals, runner)

        def finished(ok, message):
            button.setEnabled(True)
            button.setText("检测")
            if entry.text().strip() != requested_path:
                notice.set_message(
                    "检查期间路径已修改，请再次检查当前路径。", "warning"
                )
            else:
                notice.set_message(message, "success" if ok else "danger")
            self._probes.pop(kind, None)

        signals.finished.connect(finished)
        notice.set_message("正在检查当前路径…")
        QThreadPool.globalInstance().start(runner)
