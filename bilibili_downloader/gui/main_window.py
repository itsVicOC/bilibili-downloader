"""Main application window for the Bilibili Downloader."""

import json
import logging
import shutil
import sqlite3
import sys
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event

from PySide6.QtCore import QSize, Qt, QThreadPool, QTimer, QUrl
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QDesktopServices,
    QIcon,
    QKeySequence,
    QPainter,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTextEdit,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from bilibili_downloader.api.client import BilibiliAPIClient
from bilibili_downloader.api.live import BilibiliLiveClient
from bilibili_downloader.core.appearance import BackgroundStore
from bilibili_downloader.core.batch import is_collection_source
from bilibili_downloader.core.builtin_backgrounds import builtin_background
from bilibili_downloader.core.cache import clear_download_cache, inspect_download_cache
from bilibili_downloader.core.copyright import (
    BILIBILI_TERMS_URL,
    COPYRIGHT_DOCUMENT_URL,
    COPYRIGHT_NOTICE_SUMMARY,
    COPYRIGHT_NOTICE_TITLE,
    COPYRIGHT_NOTICE_VERSION,
)
from bilibili_downloader.core.ffmpeg import FFmpegManager
from bilibili_downloader.core.models import (
    AUDIO_CODEC_MAP,
    WORKSPACE_NAMES,
    DownloadItem,
    OutputMode,
    TaskStatus,
    VideoInfo,
    VideoQuality,
)
from bilibili_downloader.core.progress import transfer_summary
from bilibili_downloader.core.recorder import find_recorder
from bilibili_downloader.core.task_repository import TaskRepository
from bilibili_downloader.core.update_protocol import UpdateError, atomic_json
from bilibili_downloader.core.updater import RELEASES_PAGE
from bilibili_downloader.gui.clipboard_controller import (
    ClipboardController,
    clipboard_access_allowed,
)
from bilibili_downloader.gui.dialogs.batch_dialog import BatchDialog
from bilibili_downloader.gui.dialogs.login_dialog import LoginDialog
from bilibili_downloader.gui.dialogs.page_selection import (
    InlinePageSelection,
    PageSelectionDialog,
)
from bilibili_downloader.gui.dialogs.settings_dialog import SettingsDialog
from bilibili_downloader.gui.dialogs.update_dialog import UpdateDialog
from bilibili_downloader.gui.live_controller import LiveUiController
from bilibili_downloader.gui.resources.paths import asset_path, background_path
from bilibili_downloader.gui.resources.styles import UI_METRICS
from bilibili_downloader.gui.resources.theme import ThemeManager
from bilibili_downloader.gui.settings_sections import APPEARANCE_MODES, SettingsSection
from bilibili_downloader.gui.threads.download_worker import (
    DownloadRunner,
    DownloadWorker,
)
from bilibili_downloader.gui.threads.ffmpeg_worker import (
    FFmpegCheckRunner,
    FFmpegCheckWorker,
)
from bilibili_downloader.gui.threads.login_status_worker import (
    LoginStatusRunner,
    LoginStatusWorker,
)
from bilibili_downloader.gui.threads.resolve_worker import ResolveRunner, ResolveWorker
from bilibili_downloader.gui.update_controller import UpdateController
from bilibili_downloader.gui.widgets.batch_sources import BatchSourcesWidget
from bilibili_downloader.gui.widgets.check_box import CheckBox
from bilibili_downloader.gui.widgets.chinese_input import ChineseLineEdit
from bilibili_downloader.gui.widgets.combo_box import ComboBox
from bilibili_downloader.gui.widgets.components import (
    AccountButton,
    ActionBarStack,
    ElidedLabel,
    FieldRow,
    IconButton,
    InlineNotice,
    MascotIllustration,
    MessageBox,
    Notice,
    OutputActionBar,
    PageHeader,
    PopupMenu,
    ResponsiveFields,
    SectionCard,
    WindowDragSurface,
    help_text,
    repolish,
    scroll_area,
    tabular_font,
)
from bilibili_downloader.gui.widgets.daily_rankings import (
    TAB_TITLES,
    DailyRankingsWidget,
)
from bilibili_downloader.gui.widgets.discovery_cards import (
    DiscoveryJob,
    ThumbnailLoader,
)
from bilibili_downloader.gui.widgets.download_configuration import (
    DownloadConfiguration,
    DownloadWorkspace,
    SourceTabs,
)
from bilibili_downloader.gui.widgets.download_list import DownloadListWidget
from bilibili_downloader.gui.widgets.download_options import (
    DownloadOptionCard,
    DownloadOptions,
    StreamChoices,
)
from bilibili_downloader.gui.widgets.hero_panel import HeroPanel
from bilibili_downloader.gui.widgets.library_page import LibraryPage
from bilibili_downloader.gui.widgets.live_page import LivePage
from bilibili_downloader.gui.widgets.pixel_mascot import MascotCard
from bilibili_downloader.gui.widgets.recent_sources import RecentSources
from bilibili_downloader.gui.widgets.task_page import TaskPage
from bilibili_downloader.gui.widgets.video_info import VideoInfoWidget
from bilibili_downloader.gui.widgets.workspace_background import (
    WindowBackdrop,
    WorkspaceStack,
)
from bilibili_downloader.gui.widgets.workspace_preloader import WorkspacePreloader
from bilibili_downloader.gui.window_chrome import WindowChrome
from bilibili_downloader.utils.clipboard_sources import (
    ClipboardCandidate,
    extract_clipboard_sources,
)
from bilibili_downloader.utils.config import ConfigManager
from bilibili_downloader.utils.validators import is_bilibili_url

logger = logging.getLogger(__name__)

WEBSITE_URL = "https://1008.si/"
DISCOVER_WORKSPACE = 4


def _probe_workstation(directory, ffmpeg_path, recorder_path):
    free = None
    try:
        requested = Path(directory).expanduser()
        existing = next(path for path in (requested, *requested.parents) if path.is_dir())
        free = shutil.disk_usage(existing).free
    except (OSError, ValueError, StopIteration):
        pass
    try:
        ffmpeg_ready = FFmpegManager.find_executable(ffmpeg_path) is not None
    except (OSError, ValueError):
        ffmpeg_ready = False
    try:
        recorder_ready = bool(find_recorder(recorder_path))
    except (OSError, ValueError):
        recorder_ready = False
    return free, ffmpeg_ready, recorder_ready


def _activity_pill_content(label, active_label, count, rate, *, active, unit, rate_caption):
    speed = transfer_summary(rate, None)
    if not active:
        return f"{label} {count}", f"{label}，{count} {unit}"
    text = f"● {active_label} {count}"
    accessible = f"{active_label}，{count} {unit}"
    if speed:
        text += f" · {speed}"
        accessible += f"，{rate_caption} {speed}"
    return text, accessible


def _apply_activity_button(button, text, accessible, tone):
    if button.property("activityTone") != tone:
        button.setProperty("activityTone", tone)
        repolish(button)
    if button.text() != text:
        button.setText(text)
    if button.accessibleName() != accessible:
        button.setAccessibleName(accessible)


class MainWindow(QMainWindow):
    """Main application window."""

    def __init__(self, config_manager=None, task_repository=None, live_controller=None, *, update_service=None, startup_paused=False, theme_manager=None, desktop_platform=None, remember_window=False, monitor_clipboard=False):
        super().__init__()
        self.setWindowTitle("BiliFlow · 星轨收藏站")
        self.setMinimumSize(900, 640)
        self.resize(1320, 860)
        self._desktop_platform = desktop_platform or sys.platform
        self._chrome = WindowChrome(self, self._desktop_platform)
        self._lifecycle = None
        self._quit_requested = False
        self._quit_prompt_open = False
        self._shutdown_started = False
        self._shutdown_complete = False
        self._deferred_update = None
        # Components
        self._config = config_manager or ConfigManager()
        self._settings = self._config.load()
        self._background_store = BackgroundStore(self._config.data_dir)
        self._theme_manager = theme_manager
        if self._theme_manager is None and (self._settings.appearance.theme != (
            QApplication.instance().property("colorTheme") or "star_trail"
        ) or self._settings.appearance.mode != (QApplication.instance().property("appearanceMode") or "system")):
            self._theme_manager = ThemeManager(QApplication.instance(), self._settings.appearance.theme, self._settings.appearance.mode)
            self._theme_manager.setParent(self)
        if self._theme_manager is not None:
            self._theme_manager.set_color_theme(self._settings.appearance.theme)
            if self._theme_manager.mode != self._settings.appearance.mode:
                self._theme_manager.set_mode(self._settings.appearance.mode)
        self._task_repository = task_repository or TaskRepository(
            self._config.task_database_path
        )
        self._api_client = self._create_api_client()
        self._retired_api_clients = []
        self._download_pool = QThreadPool()
        self._service_pool = QThreadPool()
        self._service_pool.setMaxThreadCount(4)
        self._thumbnails = ThumbnailLoader(self)
        self._apply_thread_pool_settings()

        # State
        self._current_video: VideoInfo | None = None
        self._resolved_stream_cid: int | None = None
        self._resolving_video = False
        self._login_status_request_id = 0
        self._user_profile = {}
        self._login_verified = None
        self._account_state = "unknown"
        self._account_dialog = None
        self._ranking_panel = None
        self._removed_task_records = []
        self._download_attempts = {}
        self._retry_pending = {}
        self._retry_timer = QTimer(self)
        self._retry_timer.setInterval(1000)
        self._retry_timer.timeout.connect(self._tick_download_retries)
        self._retry_timer.start()
        self._selected_pages = []
        self._page_stream_request = 0
        self._page_stream_workers = set()
        self._pending_removal = None
        self._bulk_pause_ids = set()
        self._bulk_pause_targets = set()
        self._bulk_starting = False
        self._library = None
        self._close_confirmed = False
        self._startup_paused = startup_paused
        self._startup_downloads = []
        self._update_in_progress = False
        self._update_ready_to_close = False
        self._update_mutex = None
        self._update_transaction = None
        self._update_helper = None
        self._provided_live_controller = live_controller
        self.backdrop = WindowBackdrop(self, workspace=True)
        self._preloader = WorkspacePreloader(self)
        self._prepared_theme = None
        self._initial_frame = None
        if sys.platform == "win32" and remember_window and not startup_paused:
            from .first_frame import FirstFrame
            self._initial_frame = FirstFrame()
            self._initial_frame.request(self)
        self._setup_ui()
        self._setup_menu()
        self._setup_status_bar()
        self._live_controller.history_feedback.connect(self._history_feedback)
        self._live_controller.message_changed.disconnect(self._live_page._notice.set_message)
        self._live_controller.message_changed.disconnect(self._task_page.notice.set_message)
        self._live_controller.message_changed.connect(self._present_live_message)
        self._present_live_message(self._live_controller.message, self._live_controller.message_tone)
        self._setup_updates(update_service)
        from bilibili_downloader.gui.dialogs.placement import DialogPlacement
        self._dialog_placement = DialogPlacement(self)
        # Desktop startup enables persistence; embedded hosts and captures
        # remain independent of the user's placement record.
        self._window_state = None
        if remember_window:
            from bilibili_downloader.gui.window_state import WindowStateStore
            self._window_state = WindowStateStore(self, self._config.data_dir / "ui-state.json")
        else:
            from bilibili_downloader.gui.window_bounds import ScreenBounds
            self._screen_bounds = ScreenBounds(self, QSize(900, 640))
        self._set_shell_enabled(not startup_paused)
        if not startup_paused:
            self._initialize_library()
        self._restore_tasks()
        self._clipboard = ClipboardController(self) if monitor_clipboard else None
        if not startup_paused:
            # Native styles choose different first focusable controls. Start
            # both desktops at the source field so paste works immediately.
            self._url_input.setFocus(Qt.OtherFocusReason)

        # Check login status on startup
        self._user_face = ""
        if not startup_paused and (getattr(self._config, "auth_cookies", None) or self._settings.sessdata):
            if not getattr(self._config, "credentials_persistent", True):
                self._status_bar.showMessage(
                    "系统凭据库不可用：登录仅在本次运行有效，重启后需重新登录"
                )
            self._update_login_status()

    def _create_api_client(self):
        """Create API client with current settings."""
        auth_cookies = getattr(self._config, "auth_cookies", {})
        return BilibiliAPIClient(
            sessdata=self._settings.sessdata or None,
            auth_cookies=auth_cookies,
            prepare_async=sys.platform == "win32" and not hasattr(self, "_api_client"),
        )

    def _apply_thread_pool_settings(self):
        """Apply user-configured concurrency limits."""
        max_downloads = max(1, min(8, self._settings.max_concurrent_downloads))
        self._download_pool.setMaxThreadCount(max_downloads)

    def _replace_api_client(self):
        """Swap credentials without invalidating in-flight worker requests."""
        previous = self._api_client
        self._api_client = self._create_api_client()
        self._retired_api_clients.append(previous)
        self._batch_page._api_client = self._api_client
        self._thumbnails.clear()
        self._set_discovery_account(self._api_client if self._api_client.sessdata else None)
        if self._live_page.service:
            self._live_page.service.command("auth", cookies=self._config.auth_cookies)

    def _setup_ui(self):
        """Persistent workspaces sharing navigation, theme and service ownership."""
        central = QWidget()
        central.setObjectName("AppSurface")
        self.setCentralWidget(central)
        shell = QHBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        self._sidebar = WindowDragSurface()
        self._sidebar.setObjectName("Sidebar")
        self._sidebar.setProperty("glassEdge", Qt.RightEdge)
        self._sidebar.setFixedWidth(UI_METRICS.sidebar_width)
        self._side_layout = QVBoxLayout(self._sidebar)
        self._side_layout.setContentsMargins(16, 24, 16, 16)
        self._side_layout.setSpacing(12)
        brand = QHBoxLayout()
        brand.setSpacing(12)
        brand_icon = QLabel()
        brand_icon.setPixmap(QIcon(asset_path("app_icon.png")).pixmap(40, 40))
        brand_icon.setFixedSize(40, 40)
        brand.addWidget(brand_icon)
        self._brand_copy = QLabel("BiliFlow")
        self._brand_copy.setObjectName("BrandTitle")
        brand.addWidget(self._brand_copy, 1)
        self._side_layout.addLayout(brand)
        self._side_layout.addSpacing(12)
        self._discover_nav = IconButton("发现榜单", "star", "NavButton")
        self._discover_nav.clicked.connect(lambda: self._show_workspace(DISCOVER_WORKSPACE))
        self._side_layout.addWidget(self._discover_nav)
        self._nav_buttons = []
        for index, (text, icon) in enumerate(
            (("视频下载", "download"), ("直播录制", "live"), ("任务中心", "tasks"))
        ):
            button = IconButton(text, icon, "NavButton")
            button.clicked.connect(
                lambda _checked=False, page=index: self._show_workspace(page)
            )
            self._nav_buttons.append(button)
            self._side_layout.addWidget(button)
        self._home_nav, self._live_nav, self._tasks_nav = self._nav_buttons
        divider = QFrame()
        divider.setObjectName("SidebarDivider")
        divider.setFixedHeight(1)
        self._side_layout.addWidget(divider)
        self._settings_nav = IconButton("设置", "settings", "NavButton")
        self._settings_nav.clicked.connect(self._on_settings_triggered)
        self._side_layout.addWidget(self._settings_nav)
        self._side_layout.addStretch()
        self._sidebar_dock = SectionCard()
        self._sidebar_dock.setObjectName("SidebarDock")
        self._sidebar_dock.body.setContentsMargins(4, 4, 4, 4)
        self._sidebar_dock.body.setSpacing(4)
        self._mascot_card = MascotCard(self._sidebar_dock, compact=True)
        self._sidebar_dock.body.addWidget(self._mascot_card)
        self._side_layout.addWidget(self._sidebar_dock)
        self._mode_button = IconButton("跟随系统", "appearance", "SidebarAction")
        self._mode_menu = PopupMenu(self._mode_button)
        self._mode_group = QActionGroup(self)
        self._mode_actions = {}
        for label, mode in APPEARANCE_MODES:
            item = self._mode_menu.addAction(label)
            item.setCheckable(True)
            self._mode_group.addAction(item)
            item.triggered.connect(lambda _checked=False, value=mode: self._set_appearance_mode(value))
            self._mode_actions[mode] = item
        self._mode_button.setMenu(self._mode_menu)
        self._sidebar_dock.body.addWidget(self._mode_button)
        self._mode_row = QWidget()
        mode_layout = QHBoxLayout(self._mode_row)
        mode_layout.setContentsMargins(0, 0, 0, 0)
        mode_layout.setSpacing(3)
        self._mode_switch = QButtonGroup(self._mode_row)
        self._mode_buttons = {}
        for label, mode, symbol in (("浅色", "light", "☀"), ("跟随系统", "system", "◐"), ("深色", "dark", "☾")):
            button = QPushButton(symbol)
            button.setObjectName("ModeSegment")
            button.setCheckable(True)
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.clicked.connect(lambda _checked=False, value=mode: self._set_appearance_mode(value))
            self._mode_switch.addButton(button)
            mode_layout.addWidget(button, 1)
            self._mode_buttons[mode] = button
        self._sidebar_dock.body.addWidget(self._mode_row)
        self._account_text = "未登录"
        self._header_login = AccountButton()
        self._header_login.clicked.connect(self._on_login_triggered)
        self._sidebar_dock.body.addWidget(self._header_login)
        shell.addWidget(self._sidebar)
        workspace = QWidget()
        self._workspace_shell_layout = QVBoxLayout(workspace)
        self._workspace_shell_layout.setContentsMargins(0, 0, 0, 0)
        self._workspace_shell_layout.setSpacing(0)
        shell.addWidget(workspace, 1)
        self._workspace_pages = WorkspaceStack(backdrop=self.backdrop)
        self._workspace_shell_layout.addWidget(self._workspace_pages, 1)
        self._build_download_page()
        self._live_controller = self._provided_live_controller or LiveUiController(
            self._config, self, autostart=not self._startup_paused
        )
        self._live_page = LivePage(
            self._config,
            self._confirm_copyright_acknowledgement,
            self,
            self._live_controller,
            discovery_pool=self._service_pool,
            thumbnails=self._thumbnails,
        )
        if self._live_page.following is not None:
            self._live_page.following.login_requested.connect(self._on_login_triggered)
            self._live_page.following.set_account(self._api_client if self._api_client.sessdata else None)
        self._live_page.settings_requested.connect(self._show_settings_tab)
        self._workspace_pages.addWidget(self._live_page)
        self._download_list = DownloadListWidget(self._thumbnails)
        self._download_list.retry_requested.connect(self._on_retry_download)
        self._download_list.pause_requested.connect(self._on_pause_requested)
        self._download_list.delete_requested.connect(self._on_delete_download)
        self._download_list.open_requested.connect(self._on_open_download)
        self._download_list.supplement_requested.connect(self._supplement_download)
        self._download_list.copy_requested.connect(lambda task_id: self._supplement_download(task_id, force_new=True))
        self._task_page = TaskPage(self._download_list, self._live_controller)
        self._live_page.add_history(self._task_page.history_page)
        self._task_page.download_requested.connect(lambda: self._show_workspace(0))
        self._task_page.room_requested.connect(self._show_room)
        self._task_page.recovery_requested.connect(self._recover_download)
        self._task_page.pause_all_requested.connect(self._on_pause_all)
        self._task_page.resume_all_requested.connect(self._on_resume_all)
        self._task_page.pause_entire_requested.connect(lambda: self._on_pause_all(scope="all"))
        self._task_page.resume_entire_requested.connect(lambda: self._on_resume_all(scope="all"))
        self._task_page.clear_completed_requested.connect(lambda: self._request_remove_tasks(self._task_page.bulk_ids("clear")))
        self._task_page.clear_cache_requested.connect(self._on_clear_cache)
        self._task_page.undo_remove_requested.connect(self._undo_removed_tasks)
        self._task_page.remove_selected_requested.connect(lambda: self._request_remove_tasks(self._download_list.selected_ids()))
        self._task_page.remove_all_requested.connect(lambda: self._request_remove_tasks(list(self._download_list._states), all_tasks=True))
        self._library_page = LibraryPage(
            pool=self._service_pool,
            view_mode=self._settings.library_view_mode, sort_mode=self._settings.library_sort_mode,
        )
        self._library_page.record_provider = self._task_repository.list_tasks
        self._task_page.tabs.addTab(self._library_page, "下载文件")
        self._library_page.download_requested.connect(lambda: self._show_workspace(0))
        self._library_page.reuse_requested.connect(self._enqueue_library_item)
        self._library_page.preferences_changed.connect(self._save_library_preferences)
        self._workspace_pages.addWidget(self._task_page)
        settings_page = QWidget()
        settings_page.setProperty("settingsWorkspace", True)
        settings_page.setProperty("navWallpaper", bool(self._settings.appearance.backgrounds.settings))
        settings_layout = QVBoxLayout(settings_page)
        settings_layout.setContentsMargins(24, 24, 24, 24)
        settings_layout.setSpacing(16)
        settings_header = PageHeader("设置", "下载偏好、直播与工具")
        settings_layout.addWidget(settings_header)
        self._settings_page = SettingsDialog(
            self._settings, embedded=True, background_store=self._background_store,
            desktop_platform=self._desktop_platform,
        )
        self._settings_page.save_requested.connect(self._save_settings)
        self._settings_page.appearance_mode_requested.connect(self._set_appearance_mode)
        self._settings_page.website_requested.connect(self._open_website)
        self._sync_appearance_mode()
        self._settings_page.cache_requested.connect(self._on_clear_cache)
        self._live_controller.snapshot_changed.connect(self._settings_page.set_live_rooms)
        self._settings_page.set_live_rooms(self._live_controller.rows)
        self._live_controller.settings_applied.connect(
            self._settings_applied
        )
        settings_layout.addWidget(self._settings_page, 1)
        self._workspace_pages.addWidget(settings_page)
        discover_header = self._build_discover_page()
        self._setup_workspace_toolbar((
            self._download_header, self._live_page.header,
            self._task_page.header, settings_header, discover_header,
        ))
        self._live_controller.snapshot_changed.connect(self._refresh_activity)
        self._activity_timer = QTimer(self)
        self._activity_timer.timeout.connect(self._refresh_activity)
        self._activity_timer.start(1000)
        self._show_workspace(0)
        self._update_responsive_layout(self.width())

    def _build_download_page(self):
        page = QWidget()
        layout = self._download_page_layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)
        self._download_header = PageHeader("视频下载", "收藏喜欢的作品")
        configure = QPushButton("下载配置")
        configure.setObjectName("OutputSecondaryButton")
        configure.clicked.connect(
            lambda: self._show_batch_output_options() if self._download_tabs.currentIndex() == 1
            else self._show_output_options()
        )
        self._download_header.actions.addWidget(configure)
        layout.addWidget(self._download_header)
        self._download_tabs = SourceTabs()
        body = QWidget()
        self._workspace_layout = QVBoxLayout(body)
        self._workspace_layout.setContentsMargins(0, 0, 4, 0)
        self._workspace_layout.setSpacing(16)
        self._hero = HeroPanel()
        self._hero.set_compact(True, minimum_height=UI_METRICS.source_resolved_height)
        self._hero_layout = QVBoxLayout(self._hero)
        self._hero_layout.setContentsMargins(16, 16, 16, 16)
        self._hero_layout.setSpacing(10)
        self._editing_download_source = False
        self._source_editor = QWidget()
        row = QHBoxLayout(self._source_editor)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        self._url_input = ChineseLineEdit()
        self._url_input.setPlaceholderText("粘贴 B 站链接、BV / AV / ep 号或 b23.tv 短链")
        self._url_input.setAccessibleName("视频链接或作品编号")
        self._url_input.returnPressed.connect(self._on_resolve_clicked)
        self._url_input.textChanged.connect(self._source_changed)
        self._empty_download = MascotIllustration("download_source")
        self._empty_download.setFixedSize(112, 63)
        row.addWidget(self._empty_download)
        row.addWidget(self._url_input, 1)
        self._resolve_btn = QPushButton("解析")
        self._resolve_btn.setObjectName("PrimaryButton")
        self._resolve_btn.clicked.connect(self._on_resolve_clicked)
        row.addWidget(self._resolve_btn)
        self._collapse_source = QPushButton("收起")
        self._collapse_source.setObjectName("TextButton")
        self._collapse_source.setAccessibleName("收起来源编辑")
        self._collapse_source.clicked.connect(lambda: self._set_download_source_editing(False))
        row.addWidget(self._collapse_source)
        self._hero_layout.addWidget(self._source_editor)
        self._workspace_layout.addWidget(self._hero)
        self._resolved_source_row = QWidget()
        summary = QHBoxLayout(self._resolved_source_row)
        summary.setContentsMargins(8, 0, 8, 0)
        self._resolved_source = ElidedLabel()
        self._resolved_source.setObjectName("MetaLabel")
        self._resolved_source.setAccessibleName("已解析的来源")
        summary.addWidget(self._resolved_source, 1)
        self._edit_source = QPushButton("编辑来源")
        self._edit_source.setObjectName("TextButton")
        self._edit_source.clicked.connect(lambda: self._set_download_source_editing(True))
        summary.addWidget(self._edit_source)
        self._return_to_rankings = QPushButton("返回榜单")
        self._return_to_rankings.setObjectName("TextButton")
        self._return_to_rankings.clicked.connect(lambda: self._show_workspace(DISCOVER_WORKSPACE))
        summary.addWidget(self._return_to_rankings)
        self._workspace_layout.addWidget(self._resolved_source_row)
        self._resolve_notice = Notice(callback=self._route_current_source)
        self._workspace_layout.addWidget(self._resolve_notice)
        self._content_section = QWidget()
        self._content_layout = QVBoxLayout(self._content_section)
        self._content_layout.setContentsMargins(0, 0, 0, 0)
        self._content_layout.setSpacing(16)
        self._video_info = VideoInfoWidget()
        self._content_layout.addWidget(self._video_info)
        self._inline_pages = InlinePageSelection()
        self._inline_pages.changed.connect(self._apply_page_selection)
        self._content_layout.addWidget(self._inline_pages)
        self._build_output_card()
        self._workspace_layout.addWidget(self._content_section)
        self._content_section.hide()
        self._recent_sources = RecentSources(self._config.data_dir / "recent-sources.json")
        self._recent_sources.parse_requested.connect(self._parse_ranked_video)
        self._recent_sources.discover_requested.connect(lambda: self._show_workspace(DISCOVER_WORKSPACE))
        self._workspace_layout.addWidget(self._recent_sources)
        self._workspace_layout.addStretch()
        self._output_sections = DownloadWorkspace(body, self._configuration)
        self._workspace_scroll = scroll_area(self._output_sections, scroll_edge=True)
        self._download_tabs.addTab(self._workspace_scroll, "单个解析")
        self._batch_sources = BatchSourcesWidget(self._service_pool, self._thumbnails)
        self._batch_sources.set_account(self._api_client if self._api_client.sessdata else None)
        self._batch_sources.login_requested.connect(self._on_login_triggered)
        self._batch_sources.account_check_requested.connect(self._update_login_status)
        self._batch_page = BatchDialog(
            api_client=self._api_client,
            existing_content_identities=self._task_repository.known_content_identities(),
            embedded=True,
            source_discovery=self._batch_sources,
        )
        self._batch_page.enqueue_requested.connect(self._enqueue_batch_from_page)
        self._batch_page._action_bar.review_requested.connect(lambda: self._show_download_configuration(batch=True))
        self._batch_page._action_bar.edit_requested.connect(self._show_batch_output_options)
        self._batch_page._action_bar.directory_requested.connect(lambda: self._show_settings_tab(SettingsSection.DOWNLOAD))
        self._download_tabs.addTab(self._batch_page, "批量导入")
        self._source_surface = SectionCard()
        self._source_surface.setObjectName("DownloadSource")
        self._source_surface.set_plain()
        self._source_surface.body.setContentsMargins(0, 0, 0, 0)
        self._source_surface.body.addWidget(self._download_tabs)
        self._configuration.preview_requested.connect(
            lambda: self._show_download_configuration(batch=self._download_tabs.currentIndex() == 1)
        )
        layout.addWidget(self._source_surface, 1)
        self._download_footers = ActionBarStack()
        self._download_footers.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._batch_page.layout().removeWidget(self._batch_page._action_bar)
        self._download_actions.set_compact_output()
        for bar in (self._download_actions, self._batch_page._action_bar):
            self._download_footers.addWidget(bar)
        layout.addWidget(self._download_footers)
        for card in (self._batch_page._input_card, self._batch_page._preview_card):
            card.set_plain()
        self._batch_page.selection.changed.connect(self._sync_download_presentation)
        self._batch_page.presentation_changed.connect(self._sync_download_presentation)
        self._sync_output_mode_controls()
        self._download_tabs.currentChanged.connect(self._sync_download_presentation)
        for combo in (self._page_combo, self._quality_combo, self._codec_combo, self._audio_combo, self._output_mode_combo, self._aspect_combo):
            combo.currentIndexChanged.connect(self._refresh_download_summary)
        for combo in (self._quality_combo, self._codec_combo, self._audio_combo, self._output_mode_combo, self._aspect_combo, self._match_policy):
            combo.currentIndexChanged.connect(self._configuration.clear_error)
        for check in (self._danmaku_check, self._subtitle_check, self._cover_check, self._metadata_check, self._strict_match_check):
            check.toggled.connect(self._refresh_download_summary)
        self._refresh_download_summary()
        self._workspace_pages.addWidget(page)

    def _build_discover_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 16, 24, 16)
        header = PageHeader("发现榜单", "全站热门与关注动态")
        layout.addWidget(header)
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        self._ranking_panel = DailyRankingsWidget(
            TAB_TITLES, self._service_pool,
            self._config.data_dir / "video-ranking.json", self._thumbnails,
        )
        self._ranking_panel.set_account(self._api_client if self._api_client.sessdata else None)
        self._ranking_panel.login_requested.connect(self._on_login_triggered)
        self._ranking_panel.parse_requested.connect(self._parse_ranked_video)
        self._ranking_panel.open_video_requested.connect(self._open_ranked_video)
        body.addWidget(self._ranking_panel)
        body.addStretch()
        self._discover_scroll = scroll_area(content, scroll_edge=True)
        self._discover_position = 0
        self._ranking_panel.set_scroll_area(self._discover_scroll)
        layout.addWidget(self._discover_scroll, 1)
        self._workspace_pages.addWidget(page)
        return header

    def _build_output_card(self):
        controls = DownloadConfiguration()
        self._configuration = controls
        controls.opened.connect(self._sync_download_presentation)
        controls.closed.connect(self._sync_download_presentation)
        self._output_card = controls
        controls.body.setSpacing(8)
        fields = controls.fields
        self._download_fields = fields
        advanced = ResponsiveFields(column_width=280)
        self._advanced_fields = advanced
        controls.advanced.body.addWidget(advanced)
        self._page_combo = ComboBox()
        self._page_combo.addItem("当前视频", "current")
        self._page_combo.hide()
        self._choose_pages_btn = QPushButton("选择分 P…")
        self._choose_pages_btn.setObjectName("SubtleButton")
        self._choose_pages_btn.clicked.connect(self._choose_pages)
        self._choose_pages_btn.setText("解析后选择分 P")
        self._choose_pages_btn.setEnabled(False)
        self._parts_row = FieldRow("分 P", self._choose_pages_btn, stacked=False)
        fields.add_field(self._parts_row)
        self._batch_parts = help_text("各作品全部分 P")
        self._batch_parts.hide()
        controls.fields_layout.addWidget(self._batch_parts)
        self._page_combo.currentIndexChanged.connect(self._on_page_changed)
        self._output_mode_combo = ComboBox()
        self._output_mode_combo.addItem("视频 / MP4", OutputMode.VIDEO)
        self._output_mode_combo.addItem("仅音频 / M4A 或 FLAC", OutputMode.AUDIO)
        self._output_mode_combo.setCurrentIndex(
            max(0, self._output_mode_combo.findData(self._settings.default_output_mode))
        )
        self._output_mode_combo.currentIndexChanged.connect(
            self._sync_output_mode_controls
        )
        self._output_mode_row = FieldRow("输出类型", self._output_mode_combo, stacked=False)
        fields.add_field(self._output_mode_row)
        self._quality_combo = ComboBox()
        self._populate_quality_combo()
        self._quality_combo.currentIndexChanged.connect(self._refresh_codec_options)
        self._quick_quality = StreamChoices(self._quality_combo, "常用画质")
        self._quick_quality_row = FieldRow("画质", self._quick_quality, stacked=False)
        self._quick_quality_row.setMinimumHeight(UI_METRICS.control_height)
        fields.add_field(self._quick_quality_row)
        self._quality_row = FieldRow("全部画质", self._quality_combo, stacked=False)
        fields.add_field(self._quality_row)
        self._codec_combo = ComboBox()
        self._populate_codec_combo()
        self._quick_codec = StreamChoices(self._codec_combo, "可用编码", {7: "AVC", 12: "HEVC", 13: "AV1"})
        self._quick_codec_row = FieldRow("视频编码", self._quick_codec, stacked=False)
        self._quick_codec_row.setMinimumHeight(UI_METRICS.control_height)
        fields.add_field(self._quick_codec_row)
        self._audio_combo = ComboBox()
        self._populate_audio_combo()
        self._codec_row = FieldRow("视频编码", self._codec_combo, stacked=False)
        self._codec_label = self._codec_row.label
        advanced.add_field(self._codec_row)
        self._audio_common_host = QWidget()
        self._audio_common_layout = QVBoxLayout(self._audio_common_host)
        self._audio_common_layout.setContentsMargins(0, 0, 0, 0)
        self._audio_row = FieldRow("音质", self._audio_common_host, stacked=False)
        controls.fields_layout.addWidget(self._audio_row)
        self._audio_advanced_host = QWidget()
        self._audio_advanced_layout = QVBoxLayout(self._audio_advanced_host)
        self._audio_advanced_layout.setContentsMargins(0, 0, 0, 0)
        self._audio_advanced_layout.addWidget(self._audio_combo)
        self._advanced_audio_row = FieldRow("音质", self._audio_advanced_host, stacked=False)
        advanced.add_field(self._advanced_audio_row)
        self._aspect_combo = ComboBox()
        self._aspect_combo.addItem("保持原始", "original")
        self._aspect_combo.addItem("4:3 · 完整画面", "4:3")
        self._aspect_combo.setToolTip("仅改显示比例，保留像素尺寸，不裁剪或转码。适合恢复横向拉宽的老录像。")
        self._aspect_row = FieldRow("显示比例", self._aspect_combo, stacked=False)
        advanced.add_field(self._aspect_row)
        self._strict_match_check = CheckBox("严格匹配规格")
        self._strict_match_check.setChecked(self._settings.strict_match)
        self._strict_match_check.setToolTip("画质、编码或音质不满足目标时停止该项，不自动回退")
        self._strict_match_check.hide()
        self._match_policy = ComboBox()
        self._match_policy.addItem("允许回退并提示", False)
        self._match_policy.addItem("停止该项", True)
        self._match_policy.setCurrentIndex(int(self._settings.strict_match))
        self._match_policy.currentIndexChanged.connect(self._sync_match_policy)
        self._strict_match_check.toggled.connect(lambda checked: self._match_policy.setCurrentIndex(int(checked)))
        self._match_policy_row = FieldRow("规格不符时", self._match_policy, stacked=False)
        advanced.add_field(self._match_policy_row)
        self._match_policy.setToolTip("画质、编码或音质不可用时，回退或停止该项。")
        self._match_policy.setAccessibleDescription(self._match_policy.toolTip())
        self._danmaku_check = DownloadOptionCard("下载弹幕", "ASS", "star")
        self._danmaku_check.setChecked(self._settings.download_danmaku)
        self._subtitle_check = DownloadOptionCard("下载字幕", "中英文 · 含 AI · 独立 SRT", "info")
        self._subtitle_check.setChecked(self._settings.download_subtitle)
        self._all_subtitles_check = self._create_checkbox(
            "全部字幕", self._settings.download_all_subtitles
        )
        self._cover_check = DownloadOptionCard("保存封面", "图片", "folder")
        self._cover_check.setChecked(self._settings.download_cover)
        self._metadata_check = DownloadOptionCard("保存元数据", "JSON", "tasks")
        self._metadata_check.setChecked(self._settings.download_metadata)
        self._subtitle_check.setEnabled(False)
        self._all_subtitles_check.setEnabled(False)
        self._subtitle_check.toggled.connect(
            lambda checked: self._all_subtitles_check.setEnabled(
                checked and self._subtitle_check.isEnabled()
            )
        )
        self._extras_card = SectionCard("一起保存")
        self._extras_card.set_plain()
        self._extras_card.body.addWidget(DownloadOptions(
            self._danmaku_check, self._subtitle_check, self._all_subtitles_check,
            self._cover_check, self._metadata_check,
        ))
        self._download_actions = OutputActionBar()
        self._output_summary = self._download_actions.directory
        self._download_actions.directory_requested.connect(lambda: self._show_settings_tab(SettingsSection.DOWNLOAD))
        self._download_hint = self._download_actions.specs
        self._download_path_hint = self._download_actions.directory
        self._edit_output_btn = self._download_actions.edit_button
        self._download_btn = self._download_actions.primary_button
        self._download_actions.edit_requested.connect(self._show_output_options)
        self._download_actions.submit_requested.connect(self._on_download_clicked)
        self._download_actions.review_requested.connect(self._show_download_configuration)
        self._download_inventory_job = None
        self._download_inventory_target = None
        self._download_inventory_results = []
        self._download_inventory_items = []
        self._download_inventory_timer = QTimer(self)
        self._download_inventory_timer.setSingleShot(True)
        self._download_inventory_timer.timeout.connect(self._check_download_inventory)
        self._inventory_notice = InlineNotice(action="打开", callback=self._open_preview_media)
        self._inventory_notice.action.hide()
        self._video_info._author_row.addWidget(self._inventory_notice, 2)
        controls.fields_layout.addWidget(self._extras_card)
        controls.fields_layout.addWidget(controls.advanced)
        review = QPushButton("查看完整配置…")
        self._configuration_review = review
        review.setObjectName("TextButton")
        review.clicked.connect(lambda: self._show_download_configuration(batch=self._download_tabs.currentIndex() == 1))
        controls.advanced.body.addWidget(review)
        self._sync_output_mode_controls()

    def _show_output_options(self):
        self._configuration.open()
        QTimer.singleShot(0, self, lambda: self._workspace_scroll.ensureWidgetVisible(self._output_card, 0, 12))
        (self._audio_combo if self._output_mode_combo.currentData() == OutputMode.AUDIO else self._quality_combo).setFocus()

    def _show_batch_output_options(self, field=None, message="", control=None):
        from bilibili_downloader.gui.dialogs.workflow import WorkflowDialog

        dialog = WorkflowDialog("下载设置", parent=self, confirm="完成")
        dialog.cancel_button.hide()
        dialog.resize(640, min(540, self.height() - 48))
        configuration = self._configuration
        previously_open = configuration._preconfigured
        self._batch_settings_dialog = dialog
        self._output_sections.set_configuration_host(dialog.body)
        self._sync_download_presentation()

        def focus_field():
            if field is not None:
                configuration.reveal_error(field, message, control)
            elif self._output_mode_combo.currentData() == OutputMode.AUDIO:
                self._audio_combo.setFocus()
            else:
                self._quality_combo.setFocus()

        QTimer.singleShot(0, dialog, focus_field)
        try:
            dialog.exec()
        finally:
            self._batch_settings_dialog = None
            configuration._preconfigured = previously_open
            self._output_sections.set_configuration_host()
            self._sync_download_presentation()

    def _sync_download_presentation(self, *_args):
        if not hasattr(self, "_download_footers"):
            return
        batch = self._download_tabs.currentIndex() == 1
        self._download_footers.setCurrentIndex(int(batch))
        self._download_footers.currentWidget()._reflow()
        eligible = (
            self._batch_page.preview_ready and bool(self._batch_page.get_video_infos())
            if batch else bool(self._selected_video_infos())
        )
        self._download_footers.setVisible(eligible)
        self._download_fields.set_field_visible(self._parts_row, not batch)
        self._batch_parts.setVisible(batch)
        ready = self._batch_page.preview_ready if batch else self._current_video is not None
        self._configuration.set_summary_host(None if batch else self._hero_layout)
        batch_settings_open = batch and getattr(self, "_batch_settings_dialog", None) is not None
        self._configuration.set_context(batch_settings_open if batch else ready)
        current_streams = bool(not batch and self._current_video and self._current_video.video_streams
                               and self._resolved_stream_cid is not None)
        quick_options = current_streams and self._output_mode_combo.currentData() == OutputMode.VIDEO
        self._download_fields.set_field_visible(self._quick_quality_row, quick_options)
        self._download_fields.set_field_visible(self._quick_codec_row, quick_options)
        if batch:
            self._configuration.setVisible(batch_settings_open)
            if batch_settings_open:
                self._configuration._title.hide()
        editable = ready or self._configuration._preconfigured
        self._subtitle_check.setEnabled(editable)
        self._all_subtitles_check.setEnabled(editable and self._subtitle_check.isChecked())
        self._content_section.setVisible(self._current_video is not None)
        self._recent_sources.setVisible(
            not batch and not ready and not self._resolving_video
            and not self._configuration._preconfigured
        )
        self._sync_download_source()

    def _sync_download_source(self):
        resolved = self._current_video is not None
        editing = not resolved or self._editing_download_source
        self._hero.setVisible(editing)
        self._collapse_source.setVisible(resolved)
        self._resolved_source_row.setVisible(not editing)
        if resolved:
            self._resolved_source.set_full_text(self._url_input.text() or self._current_video.bvid)
        if self._resolve_btn.isEnabled():
            self._resolve_btn.setText("重新解析" if resolved else "解析")
        name = "OutputSecondaryButton" if resolved else "PrimaryButton"
        if self._resolve_btn.objectName() != name:
            self._resolve_btn.setObjectName(name)
            repolish(self._resolve_btn)
        self._sync_download_art()

    def _sync_download_art(self):
        if not hasattr(self, "_empty_download"):
            return
        density = getattr(self, "_density", None)
        page_margin = density.page_margin if density else 24
        padding = density.card_padding if density else 16
        section_gap = density.section_gap if density else 16
        self._download_page_layout.setContentsMargins(page_margin, page_margin, page_margin, page_margin)
        self._download_page_layout.setSpacing(section_gap)
        self._workspace_layout.setSpacing(section_gap)
        self._hero_layout.setContentsMargins(padding, padding, padding, padding)
        self._hero_layout.setSpacing(10)
        self._empty_download.setVisible(
            self._current_video is None and self.backdrop.image.isNull()
        )

    def _set_download_source_editing(self, editing, reason=Qt.OtherFocusReason):
        self._editing_download_source = editing
        self._sync_download_source()
        if editing:
            self._url_input.setFocus(reason)
            self._url_input.selectAll()
        else:
            self._edit_source.setFocus(reason)

    def _refresh_download_summary(self, *_args):
        if not hasattr(self, "_download_hint"):
            return
        self._quick_quality.sync()
        self._quick_codec.sync()
        audio = self._output_mode_combo.currentData() == OutputMode.AUDIO
        quality = self._quality_combo.currentText() or self._settings.default_quality.label
        codec = {7: "AVC", 12: "HEVC", 13: "AV1"}.get(self._codec_combo.currentData(), "自动编码")
        selection = self._page_combo.currentData()
        count = len(self._current_video.pages) if self._current_video and selection == "all" else 1
        pages = (
            "解析后选择分 P" if self._current_video is None else
            f"全部 {count}P" if selection == "all" else self._page_combo.currentText()
        )
        if selection == "selected":
            count = len(self._selected_pages)
            pages = f"自选 {count}P"
        specs = f"{self._audio_combo.currentText()} · 仅音频 · {pages}" if audio else f"视频 · {quality} · {codec} · {self._audio_combo.currentText()} · MP4 · {pages}"
        if not audio and self._aspect_combo.currentData() == "4:3":
            specs += " · 显示 4:3"
        extras = [name for name, check in (("弹幕", self._danmaku_check), ("字幕", self._subtitle_check),
                                           ("封面", self._cover_check), ("元数据", self._metadata_check)) if check.isChecked()]
        if extras:
            specs += f" · 附加 {len(extras)} 项"
        estimate = self._download_size_estimate(audio) if count == 1 else None
        state = f"已选 {count} 个任务" if self._current_video else getattr(self, "_download_result_state", "待解析")
        if estimate is not None:
            state += f" · 约 {estimate / 1024**2:,.1f} MB"
        self._download_actions.status.setText(state)
        if not self._current_video and state != "待解析":
            specs = f"{state}，请重新解析后加入队列"
        self._choose_pages_btn.setText(pages + " · 选择…" if self._current_video and self._current_video.is_multi_part else pages if self._current_video else "解析后选择分 P")
        self._choose_pages_btn.setEnabled(bool(self._current_video and self._current_video.is_multi_part))
        self._download_btn.setText(f"加入队列（{count} 项）" if self._current_video else "加入队列")
        self._download_btn.setToolTip("加入下载队列" if self._current_video else "请先成功解析当前来源")
        self._download_hint.set_full_text(specs)
        advanced_summary = self._audio_combo.currentText() if audio else f"{codec} · {self._audio_combo.currentText()}"
        if not audio and self._aspect_combo.currentData() == "4:3":
            advanced_summary += " · 显示 4:3"
        if self._strict_match_check.isChecked():
            advanced_summary += " · 严格匹配"
        brief = f"{'视频 · ' + quality if not audio else '音频 · ' + self._audio_combo.currentText()}"
        if extras:
            brief += " · " + "、".join(extras)
        if not audio and self._aspect_combo.currentData() == "4:3":
            brief += " · 显示 4:3"
        if self._strict_match_check.isChecked():
            brief += " · 严格匹配"
        self._configuration.set_summary(brief, advanced_summary)
        self._sync_download_presentation()
        self._download_path_hint.set_full_text(f"保存至 {self._settings.output_dir}", copy_value=self._settings.output_dir)
        if self._current_video:
            self._schedule_download_inventory([self._make_download_item(info) for info in self._selected_video_infos()])
        else:
            if self._download_inventory_job is not None:
                self._download_inventory_job.cancel()
            self._download_inventory_target = None
            self._download_inventory_results = []
            self._inventory_notice.set_message("")
        if hasattr(self, "_batch_page"):
            self._batch_page.output_item_factory = self._make_download_item
            batch_specs = f"{self._audio_combo.currentText()} · 仅音频" if audio else f"视频 · {quality} · {codec}"
            self._batch_page.set_output_summary(f"{batch_specs} · 各作品全部分 P · 逐项确认实际规格", f"保存至 {self._settings.output_dir}")

    def _download_size_estimate(self, audio_only):
        info = self._current_video
        selected = self._selected_video_infos()
        if not info or len(selected) != 1 or selected[0].cid != self._resolved_stream_cid:
            return None
        audio_id = self._audio_combo.currentData()
        audio = next((track for track in info.audio_streams if track.id == audio_id), None)
        if not audio:
            return None
        tracks = [audio]
        if not audio_only:
            quality = self._quality_combo.currentData()
            codec = self._codec_combo.currentData()
            video = next((track for track in info.video_streams
                          if quality is not None and track.id == quality.value and track.codecid == codec), None)
            if not video:
                return None
            tracks.append(video)
        return sum(track.size for track in tracks) if all(track.size > 0 for track in tracks) else None

    def _selected_video_infos(self):
        if self._current_video is None:
            return []
        selection = self._page_combo.currentData()
        if selection == "all":
            return [self._current_video.for_page(page) for page in self._current_video.pages] or [self._current_video]
        if selection == "selected":
            return [self._current_video.for_page(page) for page in self._selected_pages]
        return [self._current_video.for_page(selection)] if hasattr(selection, "cid") else [self._current_video]

    def _schedule_download_inventory(self, items):
        if getattr(self, "_shutdown_started", False):
            return
        key = tuple(item.fingerprint for item in items)
        if key == self._download_inventory_target:
            return
        if self._download_inventory_job is not None:
            self._download_inventory_job.cancel()
        self._download_inventory_target = key
        self._download_inventory_items = items
        self._download_inventory_results = []
        self._inventory_notice.action.hide()
        self._inventory_notice.set_message(f"本地：{len(items)} 项待核对")
        self._download_inventory_timer.start(150)

    def _check_download_inventory(self):
        if not self._download_inventory_target or getattr(self, "_shutdown_started", False):
            return
        if self._download_inventory_job is not None:
            self._download_inventory_timer.start(150)
            return
        from bilibili_downloader.gui.threads.inventory_worker import (
            InventoryMatchRunner,
            inventory_summary,
        )
        key = self._download_inventory_target
        job = InventoryMatchRunner(self._library, [self._download_inventory_items])
        self._download_inventory_job = job
        def finished(result):
            self._download_inventory_job = None
            from shiboken6 import isValid
            if not isValid(self) or getattr(self, "_shutdown_started", False):
                return
            if key != self._download_inventory_target:
                return
            if isinstance(result, Exception):
                self._inventory_notice.set_message("已有文件待确认，下载时将再次核对。", "warning")
                return
            self._download_inventory_results = result
            self._inventory_notice.set_message("本地：" + inventory_summary(result))
            self._inventory_notice.action.setVisible(len(result[0].matches) == 1 and result[0].matches[0].outcome is not None)
        job.signals.finished.connect(finished)
        self._service_pool.start(job)

    def _open_preview_media(self):
        if self._download_inventory_results:
            outcome = self._download_inventory_results[0].matches[0].outcome
            if outcome:
                QDesktopServices.openUrl(QUrl.fromLocalFile(outcome.video_path))

    def _show_download_configuration(self, _checked=False, *, batch=False):
        from bilibili_downloader.gui.dialogs.workflow import WorkflowDialog
        from bilibili_downloader.gui.widgets.components import ReadOnlyPath
        infos = self._selected_video_infos() if not batch else []
        if batch and self._batch_page.preview_ready:
            infos = self._batch_page.get_video_infos()
        dialog = WorkflowDialog("输出预览", parent=self, confirm="关闭")
        dialog.cancel_button.hide()
        dialog.confirm_button.setObjectName("OutputSecondaryButton")
        dialog.body.addWidget(help_text(self._batch_page._selected_label.text() if batch else self._download_actions.status.text()))
        if infos:
            item = self._make_download_item(infos[0])
            path = ReadOnlyPath()
            path.setAccessibleName("预计首项保存位置")
            path.set_full_text(str(Path(item.output_dir) / item.relative_output_path))
            dialog.body.addWidget(help_text("预计首项保存位置"))
            dialog.body.addWidget(path)
        group = SectionCard("输出规格")
        group.body.addWidget(help_text(self._batch_page._action_bar.specs._full_text if batch else self._download_hint._full_text))
        group.body.addWidget(help_text("规格不满足时：" + self._match_policy.currentText()))
        dialog.body.addWidget(group)
        extras = [name for name, check in (("弹幕 ASS", self._danmaku_check), ("字幕 SRT", self._subtitle_check), ("封面图片", self._cover_check), ("元数据 JSON", self._metadata_check)) if check.isChecked()]
        dialog.body.addWidget(help_text("附加内容：" + ("、".join(extras) or "无")))
        if self._all_subtitles_check.isChecked():
            dialog.body.addWidget(help_text("字幕语言：全部可用语言"))
        elif self._subtitle_check.isChecked():
            dialog.body.addWidget(help_text("字幕语言：中文和英文（含 AI），各自保存为独立 SRT"))
        dialog.body.addWidget(help_text(self._inventory_notice.message if not batch else self._batch_page._result_label.text()))
        dialog.body.addStretch()
        dialog.resize(660, 480)
        dialog.exec()

    def _show_workspace(self, index):
        if not getattr(self, "_shell_enabled", True):
            return False
        if (
            self._workspace_pages.currentIndex() == 3
            and index != 3
            and not self._can_leave_settings()
        ):
            self._sync_workspace_actions()
            return False
        if index == 3 and not self._settings_page.dirty:
            self._settings_page.refresh_settings(self._settings)
        previous = self._workspace_pages.currentIndex()
        if previous == DISCOVER_WORKSPACE and index != previous:
            self._discover_position = self._discover_scroll.verticalScrollBar().value()
        self._workspace_pages.setCurrentIndex(index)
        if index == DISCOVER_WORKSPACE and index != previous:
            self._ranking_panel.restore_scroll(self._discover_position)
        if index == 2 and index != previous:
            self._task_page._download_selection()
        self._refresh_workspace_background()
        if hasattr(self, "_header_stack"):
            self._header_stack.setCurrentIndex(index)
        self._sync_workspace_actions()
        for i, button in enumerate([*self._nav_buttons, self._settings_nav, self._discover_nav]):
            name = "NavButtonActive" if i == index else "NavButton"
            if button.objectName() != name:
                button.setObjectName(name)
                repolish(button)
            button._sync_icon()
        clipboard = getattr(self, "_clipboard", None)
        if clipboard is not None:
            clipboard.refresh_prompt()
        return True

    def _refresh_workspace_background(self):
        index = self._workspace_pages.currentIndex()
        workspace = WORKSPACE_NAMES[0 if index == DISCOVER_WORKSPACE else index]
        reference = getattr(self._settings.appearance.backgrounds, workspace)
        entry = builtin_background(reference)
        self.backdrop.style_roots = (
            self._workspace_pages.currentWidget(), self._sidebar,
            self._workspace_toolbar, getattr(self, "_status_bar", None),
        )
        self._workspace_pages.set_background(
            background_path(reference, self._background_store),
            builtin=entry is not None,
            pixel_art=entry is not None and entry.style == "pixel",
        )
        self._workspace_pages.set_visibility(
            getattr(self._settings.appearance.background_visibility, workspace)
        )
        self._workspace_pages.set_glass_blur(self._settings.appearance.glass_blur)
        self.backdrop.set_protection(self._settings.appearance.high_readability_glass)
        self._sync_download_art()

    def paintEvent(self, event):
        super().paintEvent(event)
        if hasattr(self, "backdrop"):
            painter = QPainter(self)
            self.backdrop.paint(painter)
            painter.end()
            app = QApplication.instance()
            theme = (app.property("colorTheme"), app.property("darkTheme"))
            if getattr(self, "_shell_enabled", False) and theme != self._prepared_theme:
                self._preloader.schedule(1500 if self._prepared_theme is None else 450)
                self._prepared_theme = theme

    def _sync_workspace_actions(self):
        for index, action in enumerate(getattr(self, "_workspace_actions", ())):
            action.setChecked(index == self._workspace_pages.currentIndex())

    def _setup_workspace_toolbar(self, headers):
        """Keep the page toolbar inside the workspace beside the full sidebar."""
        self._workspace_toolbar = QToolBar("工作区", self)
        self._workspace_toolbar.setObjectName("WorkspaceToolbar")
        self._workspace_toolbar.setMovable(False)
        self._workspace_toolbar.setFloatable(False)
        self._workspace_toolbar.setAllowedAreas(Qt.TopToolBarArea)
        self._workspace_toolbar.layout().setContentsMargins(0, 0, 0, 0)
        self._header_stack = QStackedWidget()
        self._header_stack.setObjectName("WorkspaceHeaders")
        self._header_stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        for header in headers:
            header.parentWidget().layout().removeWidget(header)
            header.set_shell_geometry(self._sidebar.width(), self._chrome.header_margins)
            self._header_stack.addWidget(header)
        self._workspace_toolbar.addWidget(self._header_stack)
        self._workspace_shell_layout.insertWidget(0, self._workspace_toolbar)

    def nativeEvent(self, event_type, message):
        result = self._chrome.native_event(message)
        if result is not None:
            return True, result
        return super().nativeEvent(event_type, message)

    def showMaximized(self):
        if not self._chrome.show_native(3):
            super().showMaximized()

    def show_initial(self):
        if self._window_state:
            self._window_state.show_initial()
        else:
            self.show()

    def flush_window_state(self):
        if self._window_state:
            self._window_state.flush()

    def showNormal(self):
        if not self._chrome.show_native(1):
            super().showNormal()

    def showMinimized(self):
        if not self._chrome.show_native(6):
            super().showMinimized()

    def setWindowState(self, state):
        if self.isVisible() and not state & Qt.WindowFullScreen:
            command = 6 if state & Qt.WindowMinimized else 3 if state & Qt.WindowMaximized else 1
            if self._chrome.show_native(command):
                return
        super().setWindowState(state)

    def _focus_download_input(self):
        if self._show_workspace(0):
            self._download_tabs.setCurrentIndex(0)
            self._set_download_source_editing(True, Qt.ShortcutFocusReason)

    def _set_shell_enabled(self, enabled):
        """Include the native toolbar, menus and shortcuts in update isolation."""
        self._shell_enabled = enabled
        if self._ranking_panel is not None:
            self._ranking_panel.set_loading_enabled(enabled)
        self._batch_sources.set_loading_enabled(enabled)
        if self._live_page.following is not None:
            self._live_page.following.set_loading_enabled(enabled)
        if not enabled:
            self._thumbnails.clear()
        for widget in (self.centralWidget(), self._workspace_toolbar, self.menuBar(), self._status_bar):
            widget.setEnabled(enabled)
        for item in self._actions.values():
            item.setEnabled(enabled)
        if enabled:
            self._actions["updates"].setEnabled(not self._updates.busy)
        self._sync_edit_actions()

    def _show_tasks(self, tab=0):
        if tab == 2:
            if self._show_workspace(1):
                self._live_page.show_history()
            return
        if self._show_workspace(2):
            if tab == 3:
                self._task_page.tabs.setCurrentWidget(self._library_page)
            else:
                self._task_page.tabs.setCurrentIndex(tab)

    def _show_room(self, room_id):
        if self._show_workspace(1):
            self._live_page.select_room(room_id)

    def _show_live_rooms(self):
        if self._show_workspace(1):
            self._live_page.show_rooms()

    def _show_settings_tab(self, tab):
        if self._show_workspace(3):
            self._settings_page.show_section(tab)

    def _can_leave_settings(self):
        if not self._settings_page.dirty:
            return True
        box = MessageBox(
            "保存设置修改",
            "设置中有未保存的修改。",
            self,
            buttons=QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
            default=QMessageBox.Cancel,
        )
        box.button(QMessageBox.Save).setText("保存修改")
        box.button(QMessageBox.Save).setObjectName("PrimaryButton")
        box.button(QMessageBox.Discard).setText("放弃修改")
        box.button(QMessageBox.Cancel).setText("继续编辑")
        box.setDefaultButton(QMessageBox.Cancel)
        answer = box.exec()
        if answer == QMessageBox.Save:
            return self._save_settings()
        if answer == QMessageBox.Discard:
            self._settings_page.load_settings(self._settings)
            return True
        return False

    def _live_settings_changed(self, settings):
        self._settings = settings

    def _create_checkbox(self, text: str, checked: bool):
        cb = CheckBox(text)
        cb.setAttribute(Qt.WA_MacShowFocusRect, False)
        cb.setChecked(checked)
        return cb

    def focusNextPrevChild(self, forward):
        # Cocoa can skip buttons and selectors when system full keyboard access
        # is off. Follow the visible form, including its disclosure and footer.
        if hasattr(self, "_download_footers"):
            video = self._output_mode_combo.currentData() == OutputMode.VIDEO
            chain = [self._choose_pages_btn, self._output_mode_combo]
            chain.extend([self._quality_combo, *self._quick_quality.buttons, *self._quick_codec.buttons]
                         if video else [self._audio_combo])
            chain.extend([self._danmaku_check, self._subtitle_check, self._all_subtitles_check,
                     self._cover_check, self._metadata_check, self._configuration.advanced.toggle]
            )
            if self._configuration.advanced.toggle.isChecked():
                if video:
                    chain.extend([self._codec_combo, self._audio_combo, self._aspect_combo])
                chain.extend([self._match_policy, self._configuration_review])
            bar = self._download_footers.currentWidget()
            chain.extend([bar.directory, bar.directory_button, bar.primary_button])
            chain = [control for control in chain if control.isVisible() and control.isEnabled()]
            focused = QApplication.focusWidget()
            if focused in chain:
                index = chain.index(focused) + (1 if forward else -1)
                if 0 <= index < len(chain):
                    chain[index].setFocus(Qt.TabFocusReason if forward else Qt.BacktabFocusReason)
                    return True
        return super().focusNextPrevChild(forward)

    def _sync_output_mode_controls(self):
        video_mode = self._output_mode_combo.currentData() == OutputMode.VIDEO
        self._quality_combo.setEnabled(video_mode)
        self._aspect_combo.setEnabled(video_mode)
        self._advanced_fields.set_field_visible(self._aspect_row, video_mode)
        self._download_fields.set_field_visible(self._quality_row, video_mode)
        self._advanced_fields.set_field_visible(self._codec_row, video_mode)
        self._advanced_fields.set_field_visible(self._advanced_audio_row, video_mode)
        self._audio_row.setVisible(not video_mode)
        target = self._audio_advanced_layout if video_mode else self._audio_common_layout
        if target.indexOf(self._audio_combo) < 0:
            target.addWidget(self._audio_combo)
            self._audio_combo.show()
        QWidget.setTabOrder(self._output_mode_combo, self._quality_combo if video_mode else self._audio_combo)
        QWidget.setTabOrder(self._metadata_check, self._configuration.advanced.toggle)

    def _sync_match_policy(self, *_args):
        policy = self._match_policy.currentData()
        if policy is not None:
            self._strict_match_check.setChecked(policy)

    def _populate_quality_combo(self):
        """Fill quality combo box with all available qualities."""
        qualities = [
            (VideoQuality.Q8K, "8K"),
            (VideoQuality.Q4K, "4K"),
            (VideoQuality.QHDR, "HDR"),
            (VideoQuality.Q_DOLBY, "杜比视界"),
            (VideoQuality.Q1080P60, "1080P60"),
            (VideoQuality.Q1080P_PLUS, "1080P+ 高码率"),
            (VideoQuality.Q1080P, "1080P"),
            (VideoQuality.Q720P, "720P"),
            (VideoQuality.Q480P, "480P"),
            (VideoQuality.Q360P, "360P"),
            (VideoQuality.Q240P, "240P"),
        ]
        # Select default based on settings
        default_idx = 6  # 1080P
        for i, (quality, label) in enumerate(qualities):
            self._quality_combo.addItem(label, quality)
            if quality == self._settings.default_quality:
                default_idx = i
        self._quality_combo.setCurrentIndex(default_idx)

    def _populate_codec_combo(self, available: set[int] | None = None):
        """Populate codecs while preserving the configured or current choice."""
        labels = {
            12: "H.265 / HEVC",
            7: "H.264 / AVC",
            13: "AV1",
        }
        previous = (
            self._codec_combo.currentData() if self._codec_combo.count() else None
        )
        preferred = previous or self._settings.default_video_codec
        self._codec_combo.blockSignals(True)
        self._codec_combo.clear()
        for codec in (12, 7, 13):
            if available is None or codec in available:
                self._codec_combo.addItem(labels[codec], codec)
        index = self._codec_combo.findData(preferred)
        self._codec_combo.setCurrentIndex(index if index >= 0 else 0)
        self._codec_combo.blockSignals(False)

    def _populate_audio_combo(self, available: set[int] | None = None):
        previous = (
            self._audio_combo.currentData() if self._audio_combo.count() else None
        )
        preferred = (
            previous if previous is not None else self._settings.default_audio_quality
        )
        self._audio_combo.blockSignals(True)
        self._audio_combo.clear()
        for audio_id in (30251, 30250, 30285, 30280, 30216, 0):
            if available is None or audio_id in available:
                self._audio_combo.addItem(
                    AUDIO_CODEC_MAP.get(audio_id, f"音频 {audio_id}"), audio_id
                )
        index = self._audio_combo.findData(preferred)
        self._audio_combo.setCurrentIndex(index if index >= 0 else 0)
        self._audio_combo.blockSignals(False)

    def _refresh_codec_options(self):
        if not hasattr(self, "_codec_combo"):
            return
        if self._current_video is None or not self._current_video.video_streams:
            self._populate_codec_combo()
            return
        quality = self._quality_combo.currentData()
        available = {
            stream.codecid
            for stream in self._current_video.video_streams
            if quality is not None and stream.id == quality.value
        }
        self._populate_codec_combo(available or None)

    def _populate_page_combo(self, info: VideoInfo):
        self._page_combo.blockSignals(True)
        self._page_combo.clear()
        self._selected_pages = []
        self._choose_pages_btn.setEnabled(info.is_multi_part)
        if info.is_multi_part:
            self._page_combo.addItem(f"全部 {len(info.pages)} P", "all")
            for page in info.pages:
                label = f"P{page.page} · {page.part or '未命名'}"
                self._page_combo.addItem(label, page)
        else:
            self._page_combo.addItem("单 P 视频", "current")
        self._page_combo.blockSignals(False)
        self._inline_pages.set_pages(info.pages if info.is_multi_part else [])
        self._inline_pages.select(info.pages if info.is_multi_part else [])
        self._inline_pages.setVisible(info.is_multi_part)

    def _choose_pages(self):
        if self._current_video is None:
            return
        selection = self._page_combo.currentData()
        selected = self._current_video.pages if selection == "all" else [selection] if hasattr(selection, "cid") else self._selected_pages
        dialog = PageSelectionDialog(self._current_video.pages, {p.cid for p in selected}, self, title=self._current_video.title)
        if dialog.exec():
            self._apply_page_selection(dialog.selected_pages())

    def _apply_page_selection(self, pages):
        if self._current_video is None:
            return
        self._selected_pages = pages
        if len(pages) == 1:
            index = self._page_combo.findData(pages[0])
        elif len(pages) == len(self._current_video.pages):
            index = self._page_combo.findData("all")
        else:
            index = self._page_combo.findData("selected")
            if index < 0:
                self._page_combo.addItem("自选分 P", "selected")
                index = self._page_combo.count() - 1
            self._page_combo.setItemText(index, f"自选 {len(pages)} P")
        self._page_combo.setCurrentIndex(index)
        self._refresh_download_summary()

    def _on_page_changed(self, *_):
        self._page_stream_request += 1
        selection = self._page_combo.currentData()
        if self._current_video and self._current_video.is_multi_part:
            pages = self._current_video.pages if selection == "all" else [selection] if hasattr(selection, "cid") else self._selected_pages
            self._inline_pages.select(pages)
        if self._current_video is None or not hasattr(selection, "cid"):
            if self._current_video is not None:
                self._download_btn.setEnabled(True)
                self._resolve_notice.set_message("")
            return
        token, source_info = self._page_stream_request, self._current_video
        self._resolved_stream_cid = None
        worker = ResolveWorker(self._api_client, "", video_info=source_info.for_page(selection))
        self._page_stream_workers.add(worker)
        self._download_btn.setEnabled(False)
        self._resolve_notice.set_message("正在读取所选分 P 的可用规格…")

        def finished(info, videos, audios, ok):
            self._page_stream_workers.discard(worker)
            if token != self._page_stream_request or self._current_video is not source_info:
                return
            self._current_video.video_streams, self._current_video.audio_streams = videos, audios
            self._resolved_stream_cid = info.cid if ok else None
            self._apply_stream_options(videos, audios, ok, self._quality_combo.currentData())
            self._download_btn.setEnabled(True)
            self._resolve_notice.set_message("" if ok else "该分 P 规格待确认，下载时将重新核对。", "info" if ok else "warning")

        def failed(message):
            self._page_stream_workers.discard(worker)
            if token == self._page_stream_request and self._current_video is source_info:
                self._download_btn.setEnabled(False)
                self._resolve_notice.set_message(message, "warning")

        worker.finished.connect(finished)
        worker.error.connect(failed)
        self._service_pool.start(ResolveRunner(worker))

    def _update_responsive_layout(self, width):
        if not hasattr(self, "_sidebar"):
            return
        compact = width < UI_METRICS.sidebar_breakpoint
        if hasattr(self, "_ranking_panel"):
            self._ranking_panel.set_compact(compact)
        if hasattr(self, "_batch_page"):
            self._batch_page._preview.setMinimumHeight(140 if width < 1000 else 264)
        self._sidebar.setFixedWidth(UI_METRICS.sidebar_compact_width if compact else UI_METRICS.sidebar_width)
        art_size = QSize(112, 63) if compact else QSize(144, 81)
        self._empty_download.setFixedSize(art_size)
        if hasattr(self, "_header_stack"):
            for index in range(self._header_stack.count()):
                self._header_stack.widget(index).set_shell_geometry(
                    self._sidebar.width(), self._chrome.header_margins
                )
        self._side_layout.setContentsMargins(
            12 if compact else 16,
            48 if self._chrome.expanded and self._desktop_platform == "darwin" else 24,
            12 if compact else 16, 16,
        )
        for widget in (self._brand_copy, self._mascot_card.caption):
            widget.setVisible(not compact)
        self._sidebar_dock.body.setContentsMargins(2 if compact else 4, 4, 2 if compact else 4, 4)
        self._mascot_card.body.setContentsMargins(0 if compact else 6, 6, 0 if compact else 6, 6)
        self._mode_row.setVisible(not compact)
        self._mode_button.setVisible(compact)
        prominent = [*self._nav_buttons, self._settings_nav, self._discover_nav, self._mode_button, self._header_login]
        for button in prominent:
            button.set_compact(compact)
        if not compact:
            self._header_login.setText(
                self._header_login.fontMetrics().elidedText(
                    self._account_text, Qt.ElideRight, 108
                )
            )

    def resizeEvent(self, event):
        self._update_responsive_layout(event.size().width())
        self._update_density(event.size().height())
        self._sync_download_art()
        super().resizeEvent(event)

    def _update_density(self, height):
        if not hasattr(self, "_settings_page"):
            return
        from bilibili_downloader.gui.layout_policy import density_for_height
        density = density_for_height(height, getattr(self, "_density", None))
        if density == getattr(self, "_density", None):
            return
        self._density = density
        padding, gap = density.card_padding, density.section_gap
        for index in range(self._workspace_pages.count()):
            layout = self._workspace_pages.widget(index).layout()
            layout.setContentsMargins(*([density.page_margin] * 4))
            layout.setSpacing(gap)
        for card in self._workspace_pages.findChildren(SectionCard):
            if card.objectName() == "DownloadSource":
                card.layout().setContentsMargins(0, 0, 0, 0)
            elif card.property("sectionStyle") == "plain":
                card.layout().setContentsMargins(0, 8, 0, 8)
            else:
                card.layout().setContentsMargins(padding, padding, padding, padding)
        for layout in (self._workspace_layout, self._content_layout, self._output_sections.row,
                       self._live_page._content_layout):
            layout.setSpacing(gap)
        for index in range(self._settings_page.tabs.count()):
            self._settings_page.tabs.widget(index).widget().layout().setSpacing(gap)
        for field in [*self._download_fields._rows, *self._advanced_fields._rows, self._audio_row]:
            field.set_stacked(False)
        self._video_info.set_density(density)

    def _setup_menu(self):
        """Share actions between system menus, navigation and keyboard access."""
        menubar = self.menuBar()
        menubar.setNativeMenuBar(self._desktop_platform == "darwin")
        menubar.setVisible(self._desktop_platform != "win32" and not (
            self._desktop_platform == "darwin" and QApplication.platformName().startswith("offscreen")
        ))
        self._actions = {}

        def action(key, text, callback, shortcut=None, role=QAction.NoRole):
            item = QAction(text, self)
            item.setMenuRole(role)
            if shortcut is not None:
                item.setShortcut(shortcut)
            item.triggered.connect(callback)
            self.addAction(item)
            self._actions[key] = item
            return item

        # File menu
        file_menu = menubar.addMenu("文件(&F)")
        file_menu.addAction(action("focus_source", "输入下载链接", self._focus_download_input, QKeySequence("Ctrl+L")))
        file_menu.addAction(action("batch", "批量导入…", self._on_batch_clicked))
        file_menu.addSeparator()
        preferences = QKeySequence.StandardKey.Preferences if sys.platform == "darwin" else QKeySequence("Ctrl+,")
        file_menu.addAction(action("settings", "设置…", self._on_settings_triggered, preferences, QAction.PreferencesRole))
        if self._desktop_platform == "darwin":
            file_menu.addAction(action("close_window", "关闭窗口", self.close, QKeySequence.StandardKey.Close))
        file_menu.addAction(action("quit", "退出 BiliFlow", self.request_quit, QKeySequence.StandardKey.Quit, QAction.QuitRole))

        edit_menu = menubar.addMenu("编辑(&E)")
        for key, label, standard in (
            ("undo", "撤销", QKeySequence.Undo), ("redo", "重做", QKeySequence.Redo),
            ("cut", "剪切", QKeySequence.Cut), ("copy", "复制", QKeySequence.Copy),
            ("paste", "粘贴", QKeySequence.Paste), ("selectAll", "全选", QKeySequence.SelectAll),
        ):
            def edit(_checked=False, method=key):
                editor = QApplication.focusWidget()
                handler = getattr(editor, method, None)
                if callable(handler):
                    handler()
            edit_menu.addAction(action(key, label, edit, standard))

        view_menu = menubar.addMenu("显示(&V)")
        workspace_group = QActionGroup(self)
        self._workspace_actions = []
        for index, text in enumerate(("视频下载", "直播录制", "任务中心", "设置", "发现榜单")):
            item = action(f"workspace_{index}", text, lambda _checked=False, page=index: self._show_workspace(page), QKeySequence(f"Ctrl+{index + 1}"))
            item.setCheckable(True)
            workspace_group.addAction(item)
            item.setChecked(self._workspace_pages.currentIndex() == index)
            self._workspace_actions.append(item)
            view_menu.addAction(item)
        tools_menu = menubar.addMenu("工具(&T)")
        tools_menu.addAction(action("login", "账号与登录…", self._on_login_triggered))
        tools_menu.addAction(action("ffmpeg", "检查 FFmpeg", self._on_check_ffmpeg))
        tools_menu.addAction(action("updates", "检查更新…", self._check_updates_from_menu))
        help_menu = menubar.addMenu("帮助(&H)")
        website = action("website", "BiliFlow 官网", self._open_website)
        help_menu.addAction(website)
        help_menu.addAction(action("about", "关于 BiliFlow", self._on_about_triggered, role=QAction.AboutRole))
        # Buttons consume the same QAction; signals already connected above are
        # disconnected to avoid executing an operation twice.
        for button, key in ((self._settings_nav, "settings"), (self._header_login, "login")):
            button.clicked.disconnect()
            button.clicked.connect(self._actions[key].trigger)
            self._actions[key].changed.connect(lambda b=button, a=self._actions[key]: b.setEnabled(a.isEnabled()))
        edit_menu.aboutToShow.connect(self._sync_edit_actions)
        QApplication.instance().focusChanged.connect(self._sync_edit_actions)
        QApplication.clipboard().dataChanged.connect(self._sync_edit_actions)
        for editor in self.findChildren(QLineEdit) + self.findChildren(QPlainTextEdit) + self.findChildren(QTextEdit):
            editor.selectionChanged.connect(self._sync_edit_actions)
            editor.textChanged.connect(self._sync_edit_actions)
        self._sync_edit_actions()

    def _open_website(self):
        if not QDesktopServices.openUrl(QUrl(WEBSITE_URL)):
            self._status_bar.showMessage("无法打开浏览器，请访问 1008.si。")

    def _set_discovery_account(self, client, *, mid=None, expired=False):
        if self._ranking_panel is not None:
            self._ranking_panel.set_account(client, expired=expired)
        self._batch_sources.set_account(client, mid=mid, expired=expired)
        if self._live_page.following is not None:
            self._live_page.following.set_account(client, expired=expired)

    def _parse_ranked_video(self, url):
        if self._resolve_btn.isEnabled() and self._show_workspace(0):
            self._download_tabs.setCurrentIndex(0)
            self._url_input.setText(url)
            self._url_input.setFocus()
            self._on_resolve_clicked()

    def _open_ranked_video(self, url):
        if not QDesktopServices.openUrl(QUrl(url)):
            self._status_bar.showMessage("无法在浏览器打开视频，请重试。")

    def _reset_download_source(self):
        self._current_video = None
        self._resolved_url = ""
        self._resolve_request_url = ""
        self._selected_pages = []
        self._download_result_state = "待解析"
        self._configuration.clear_error()
        self._configuration.close_preconfiguration()
        self._url_input.clear()
        self._download_btn.setEnabled(False)
        self._resolve_notice.set_message("")
        self._refresh_download_summary()
        self._workspace_scroll.verticalScrollBar().setValue(0)
        self._url_input.setFocus()

    def _sync_edit_actions(self, *_args):
        editor = QApplication.focusWidget()
        editable = isinstance(editor, (QLineEdit, QPlainTextEdit, QTextEdit))
        writable = editable and not editor.isReadOnly()
        line = isinstance(editor, QLineEdit)
        selected = editable and (editor.hasSelectedText() if line else editor.textCursor().hasSelection())
        history = editor if line else editor.document() if editable else None
        states = {
            "undo": writable and history.isUndoAvailable(),
            "redo": writable and history.isRedoAvailable(),
            "cut": writable and selected,
            "copy": selected,
            "paste": writable and clipboard_access_allowed(self) and bool(QApplication.clipboard().text()),
            "selectAll": editable and bool(editor.text() if line else editor.toPlainText()),
        }
        for name, enabled in states.items():
            self._actions[name].setEnabled(bool(enabled) and getattr(self, "_shell_enabled", True))

    def _setup_updates(self, service):
        self._updates = UpdateController(self._config, self, service=service)
        panel = self._settings_page
        panel.update_check_requested.connect(self._updates.check)
        panel.update_install_requested.connect(self._updates.prepare_install)
        panel.update_cancel_requested.connect(self._updates.cancel)
        panel.update_archive_requested.connect(self._open_update_archive)
        panel.update_page_requested.connect(self._open_release_page)
        panel.update_channel_changed.connect(self._updates.invalidate_check)
        self._updates.status_changed.connect(panel._update_notice.set_message)
        self._updates.busy_changed.connect(panel.set_update_busy)
        self._updates.busy_changed.connect(lambda busy, _kind: self._actions["updates"].setEnabled(not busy and self._shell_enabled))
        self._updates.progress_changed.connect(panel._update_progress.setValue)
        self._updates.pending_changed.connect(panel.set_pending_update)
        self._updates.available.connect(self._on_update_available)
        self._updates.prepared.connect(self._on_update_prepared)
        self._updates.failed.connect(self._on_update_failed)
        panel.set_pending_update(self._updates.pending)
        if self._updates.pending:
            panel._update_notice.set_message(
                self._updates.pending.reason or f"v{self._updates.pending.release.version} 已下载，可安装并重启。",
                "warning" if self._updates.pending.reason else "success",
            )

    def start_startup_update_check(self):
        # Called by the real entry point after show(); standalone widgets/tests stay offline.
        if self._settings.auto_check_updates and not self._startup_paused and not self._updates.busy and not self._updates.has_checked:
            self._updates.check(self._settings.update_channel, manual=False)

    def resume_startup(self):
        self._initialize_library()
        self._startup_paused = False
        self._set_shell_enabled(True)
        if self._clipboard:
            self._clipboard.schedule()
        self._live_controller.start_background()
        for item, task_id in self._startup_downloads:
            self._start_download(item, task_id)
        self._startup_downloads.clear()
        if self._settings.sessdata:
            self._update_login_status()

    def _on_update_available(self, release):
        if self._update_in_progress or self._quit_requested:
            return
        if self._quit_prompt_open or (self._lifecycle and self.isHidden()):
            self._deferred_update = release
            return
        choice = UpdateDialog(release, self).exec()
        if choice == UpdateDialog.SKIP:
            latest = self._config.load().model_copy(deep=True)
            if release.version not in latest.skipped_update_versions:
                latest.skipped_update_versions.append(release.version)
            try:
                self._config.save(latest)
                self._settings = latest
                self._settings_page._update_notice.set_message(f"已跳过 v{release.version}；手动检查仍可更新。")
            except OSError as exc:
                self._show_error(f"无法保存跳过版本记录：{exc}")
        elif choice == UpdateDialog.UPDATE:
            self._show_settings_tab(SettingsSection.ABOUT)
            self._updates.download(release)

    def show_deferred_update(self):
        release, self._deferred_update = self._deferred_update, None
        if release is not None:
            QTimer.singleShot(0, lambda: self._on_update_available(release))

    def _open_release_page(self):
        release = self._updates.release
        QDesktopServices.openUrl(QUrl(release.page_url if release else RELEASES_PAGE))

    def _open_update_archive(self):
        if self._updates.pending and self._updates.pending.archive.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._updates.pending.archive)))

    def _on_update_failed(self, message, manual):
        if manual:
            box = MessageBox("更新未完成", message, self, tone="warning", buttons=QMessageBox.Ok | QMessageBox.Open, default=QMessageBox.Ok)
            box.button(QMessageBox.Open).setText("版本下载页")
            if box.exec() == QMessageBox.Open:
                self._open_release_page()

    def _on_update_prepared(self, prepared):
        if self._quit_requested:
            return
        if self._lifecycle and self.isHidden():
            self._lifecycle.restore_window()
        if prepared.reason:
            self._on_update_failed(prepared.reason, True)
            return
        active = self._download_list.has_active_workers or self._live_controller.exporting or (
            self._live_controller.service and self._live_controller.service.active
        )
        if active:
            box = MessageBox(
                "更新已准备好", "安装更新需要重启：下载将暂停并保留断点，直播录制将停止并保留文件，正在导出的任务将取消。",
                self, tone="warning", buttons=QMessageBox.Yes | QMessageBox.No, default=QMessageBox.No,
            )
            box.button(QMessageBox.Yes).setText("停止任务并重启")
            box.button(QMessageBox.No).setText("稍后重启")
            if box.exec() != QMessageBox.Yes:
                return
        if not self._can_leave_settings():
            return
        self._update_mutex = self._updates.service.install_mutex()
        try:
            if not self._update_mutex.acquire():
                raise UpdateError("另一个实例正在安装更新，请稍后重试")
        except (OSError, UpdateError) as exc:
            self._on_update_failed(str(exc), True)
            return
        self._update_in_progress = True
        self.flush_window_state()
        self._set_shell_enabled(False)
        self._update_deadline = time.monotonic() + 120
        self._download_list.pause_all_workers()
        self._live_controller.shutdown()
        self._settings_page._update_notice.set_message("正在停止后台任务并完成录制收尾…")
        self._update_shutdown_timer = QTimer(self)
        self._update_shutdown_timer.setInterval(100)
        self._update_shutdown_timer.timeout.connect(self._wait_update_shutdown)
        self._update_shutdown_timer.start()

    def _wait_update_shutdown(self):
        if time.monotonic() > self._update_deadline:
            self._abort_update_install("后台任务未能及时停止，更新已中止；已下载更新包仍保留。")
            return
        if not (self._download_pool.waitForDone(0) and self._service_pool.waitForDone(0)
                and self._thumbnails.pool.waitForDone(0) and self._live_controller.background_stopped):
            return
        if self._update_helper is None:
            try:
                self._update_helper, self._update_transaction = self._updates.service.launch_helper(
                    self._updates.pending,
                    protected_paths=(self._live_controller.export_path, self._live_controller.export_destination),
                )
                self._helper_deadline = time.monotonic() + 20
                self._settings_page._update_notice.set_message("正在启动独立更新程序…")
            except (OSError, UpdateError) as exc:
                self._abort_update_install(str(exc))
            return
        directory = self._update_transaction.parent
        try:
            expected = json.loads(self._update_transaction.read_text("utf-8"))["token"]
            ready = json.loads((directory / "helper-ready.json").read_text("utf-8"))
            initialized = ready.get("token") == expected
        except (OSError, ValueError, KeyError):
            initialized = False
        if initialized:
            self._update_shutdown_timer.stop()
            self._close_confirmed = True
            self._update_ready_to_close = True
            self.request_quit(confirmed=True, reason="update")
        elif self._update_helper.poll() is not None or time.monotonic() > self._helper_deadline:
            try:
                message = json.loads((directory / "status.json").read_text("utf-8"))["message"]
            except (OSError, ValueError, KeyError):
                message = "独立更新程序未能启动，当前程序已保留。"
            self._abort_update_install(message)

    def _abort_update_install(self, message):
        self._update_shutdown_timer.stop()
        if self._update_transaction:
            atomic_json(self._update_transaction.parent / "cancel.json", {})
        if self._update_mutex:
            self._update_mutex.release()
        self._update_in_progress = False
        self._update_helper = None
        self._update_transaction = None
        self._set_shell_enabled(True)
        if not self._live_controller.restart_after_update_abort():
            self._status_bar.showMessage("后台任务仍在收尾，请稍后重新打开软件。")
        self._settings_page._update_notice.set_message(message, "danger")
        self._on_update_failed(message, True)

    def _setup_status_bar(self):
        from bilibili_downloader.gui.widgets.feedback import FeedbackBar
        self._status_bar = FeedbackBar()
        self.setStatusBar(self._status_bar)
        self._workstation_key = ()
        self._workstation_pending = None
        self._workstation_checked_at = 0.0
        self._workstation_status = QLabel("正在检查工具与存储…")
        self._workstation_status.setObjectName("MetaLabel")
        self._workstation_status.setTextFormat(Qt.PlainText)
        self._status_bar.addWidget(self._workstation_status)
        self._login_status_label = QLabel("未登录")
        self._login_status_label.setObjectName("MutedLabel")
        # Account status is presented once, in the sidebar.
        self._download_activity = QPushButton("下载 0")
        self._download_activity.setObjectName("ActivityButton")
        self._download_activity.clicked.connect(lambda: self._show_tasks(0))
        self._record_activity = QPushButton("录制 0")
        self._record_activity.setObjectName("ActivityButton")
        for button in (self._download_activity, self._record_activity):
            button.setFont(tabular_font(button.font()))
        self._record_activity.clicked.connect(self._show_live_rooms)
        self._status_bar.addPermanentWidget(self._download_activity)
        self._status_bar.addPermanentWidget(self._record_activity)
        self._status_bar.showMessage("就绪")
        self._refresh_activity()

    def _present_live_message(self, message, tone="info"):
        inline = tone in ("warning", "danger")
        self._live_page._notice.set_message(message if inline else "", tone)
        self._task_page.notice.set_message(message if inline else "", tone)
        if message and not inline:
            self._status_bar.showMessage(message)

    def _history_feedback(self, message, undo):
        self._task_page.notice.set_message("")
        if undo:
            self._status_bar.show_feedback(message, "撤销", self._live_controller.undo_remove_history)
        else:
            self._status_bar.showMessage(message)

    def _refresh_activity(self, *_args):
        if not hasattr(self, "_status_bar"):
            return
        count = sum(
            state in {TaskStatus.QUEUED, TaskStatus.DOWNLOADING, TaskStatus.MERGING}
            for state in self._download_list._states.values()
        )
        recording = sum(row["active"] for row in self._live_controller.rows)
        download_rate = sum(
            metrics.speed_bytes_per_second for key, metrics in self._download_list.transfer_metrics.items()
            if self._download_list._states.get(key) == TaskStatus.DOWNLOADING
        )
        recording_rate = sum(row["speed"] for row in self._live_controller.rows if row["active"])
        for button, label, active_label, total, rate, active, unit, rate_caption, tone in (
            (
                self._download_activity, "下载", "下载中", count, download_rate,
                download_rate > 0, "项", "总速率", "active" if download_rate > 0 else "idle",
            ),
            (
                self._record_activity, "录制", "录制中", recording, recording_rate,
                recording > 0, "场", "写入速率", "recording" if recording > 0 else "idle",
            ),
        ):
            text, accessible = _activity_pill_content(
                label, active_label, total, rate, active=active, unit=unit, rate_caption=rate_caption,
            )
            _apply_activity_button(button, text, accessible, tone)
        self._refresh_workstation_status()
        self._tasks_nav.setToolTip(f"任务中心 · {count} 项下载 / {recording} 场录制")
        self._live_nav.setToolTip(f"直播录制 · {recording} 场正在录制")
        self._task_page.refresh_downloads()
        if self._lifecycle:
            self._lifecycle.refresh_activity()

    def _refresh_workstation_status(self):
        if self._startup_paused or self._shutdown_started or self._workstation_pending:
            return
        key = self._settings.output_dir, self._settings.ffmpeg_path, self._settings.live.recorder_path
        if key == self._workstation_key and time.monotonic() - self._workstation_checked_at < 60:
            return
        self._workstation_key = key
        self._workstation_pending = Event()
        job = DiscoveryJob("workstation", self._workstation_pending, lambda: _probe_workstation(*key))
        job.signals.finished.connect(self._present_workstation_status, Qt.QueuedConnection)
        self._service_pool.start(job)

    def _present_workstation_status(self, _kind, request, result):
        if request is not self._workstation_pending:
            return
        self._workstation_pending = None
        self._workstation_checked_at = time.monotonic()
        expected = self._settings.output_dir, self._settings.ffmpeg_path, self._settings.live.recorder_path
        if expected != self._workstation_key:
            self._refresh_workstation_status()
            return
        free, ffmpeg_ready, recorder_ready = result
        space = f"可用 {free / 1024**3:.1f} GB" if free is not None else "空间待确认"
        ffmpeg = "FFmpeg 就绪" if ffmpeg_ready else "FFmpeg 待配置"
        recorder = "录制引擎就绪" if recorder_ready else "录制引擎待配置"
        self._workstation_status.setText(f"{space} · {ffmpeg} · {recorder}")
        self._workstation_status.setToolTip(f"默认下载目录：{expected[0]}")

    def _set_login_status_label(self, text, style_name, tooltip="", *, account_name=None):
        self._login_status_label.setText(text)
        self._login_status_label.setObjectName(style_name)
        self._account_text = account_name or text
        self._header_login.full_text = self._account_text
        self._header_login.setProperty("signedIn", account_name is not None)
        repolish(self._header_login)
        self._login_verified = True if account_name is not None else False if text == "未登录" else None
        if account_name is None:
            self._header_login.set_avatar()
            self._user_face = ""
            self._user_profile = {}
        compact = self._sidebar.width() == 72
        self._header_login.set_compact(compact)
        if not compact:
            self._header_login.setText(
                self._header_login.fontMetrics().elidedText(self._account_text, Qt.ElideRight, 108)
            )
        self._header_login.setToolTip(
            " · ".join(part for part in (text, tooltip) if part)
        )
        self._header_login.setAccessibleName(text)

    def _source_changed(self, text):
        self._resolve_notice.action.hide()
        if hasattr(self, "_download_btn") and text.strip() != getattr(
            self, "_resolved_url", ""
        ):
            self._current_video = None
            self._download_result_state = "来源已修改" if getattr(self, "_resolved_url", "") else "待解析"
            self._download_btn.setEnabled(False)
            self._video_info._state_label.setText("等待解析")
            self._video_info._state_label.set_tone("muted")
            self._refresh_download_summary()
            if getattr(self, "_resolved_url", ""):
                self._resolve_notice.set_message("来源已改，请重新解析。")

    # -- Event Handlers --

    def _restore_tasks(self):
        self._task_repository.bind_output_directories(self._settings.output_dir)
        recovered = self._task_repository.recover_interrupted()
        queued = []
        self._download_list.setUpdatesEnabled(False)
        self._download_list.blockSignals(True)
        for record in self._task_repository.list_tasks():
            item = record.item.model_copy(update={"status": record.status, "progress": record.progress}, deep=True)
            self._download_list.add_item(
                item,
                download_id=record.id,
                status=record.status,
                progress=record.progress,
                status_text=record.status_text,
                output_path=record.output_path,
                warnings=record.warnings,
                error=record.error,
            )
            if record.status == TaskStatus.COMPLETED and record.outcome is not None:
                self._download_list.mark_done(record.id, record.outcome)
            if record.status == TaskStatus.QUEUED:
                if item.retry_at:
                    self._retry_pending[record.id] = item.retry_at
                else:
                    queued.append((item, record.id))
        self._download_list.blockSignals(False)
        self._download_list.setUpdatesEnabled(True)
        self._task_page.refresh_downloads()
        for item, task_id in queued:
            if self._startup_paused:
                self._startup_downloads.append((item, task_id))
            else:
                self._start_download(item, task_id)
        recovered_database = getattr(
            self._task_repository, "recovered_database_path", None
        )
        if recovered_database:
            self._status_bar.showMessage(
                f"任务数据库损坏，原文件已隔离并建立新任务库：{recovered_database.name}"
            )
        elif recovered:
            self._status_bar.showMessage(f"已恢复 {recovered} 个中断任务，可继续下载")

    def _clipboard_resolution_busy(self):
        return not self._resolve_btn.isEnabled() or self._batch_page._busy

    def _initialize_library(self):
        """Do not create/migrate inventory during an old installer's probation."""
        from bilibili_downloader.core.library import LibraryRepository
        try:
            self._library = LibraryRepository(self._config.library_database_path)
            failures = self._library.replay_pending()
            self._library.import_tasks(self._task_repository.list_tasks())
            self._library_page.set_repository(self._library)
            if failures:
                self._library_page._feedback(f"有 {len(failures)} 项文件记录尚未恢复。", "warning", action="恢复记录", callback=self._library_page.replay)
        except (OSError, ValueError, sqlite3.Error) as exc:
            self._library = LibraryRepository(self._config.library_database_path, initialize=False)
            self._library_page.set_repository(self._library)
            self._library_page._feedback("文件列表暂不可用，本地文件仍保留。", "danger", details=str(exc))
        self._batch_page.library_repository = self._library
        self._library_page.ffmpeg_path = self._settings.ffmpeg_path or None

    def _clipboard_target_occupied(self, target):
        single = bool(self._url_input.text().strip() or self._current_video)
        batch = bool(self._batch_page._url_text.toPlainText().strip() or self._batch_page._resolved_items)
        if target == "batch":
            return batch
        if target == "auto":
            return single or batch
        return single

    def _clipboard_source_is_current(self, candidate):
        single = extract_clipboard_sources(self._url_input.text())
        if (candidate.target != "batch" and single and single.fingerprint == candidate.fingerprint
                and (not self._resolve_btn.isEnabled() or self._current_video is not None)):
            return True
        batch = self._batch_page
        existing = extract_clipboard_sources(batch._url_text.toPlainText())
        return bool(candidate.target == "batch" and existing and existing.fingerprint == candidate.fingerprint
                    and (batch._busy or (batch._resolved_source == batch._url_text.toPlainText() and batch._resolved_items)))

    def _accept_clipboard_source(self, candidate):
        if self._clipboard_resolution_busy() or not self._show_workspace(0):
            return False
        if candidate.target == "batch":
            self._download_tabs.setCurrentIndex(1)
            self._batch_page.show_link_editor()
            self._batch_page._url_text.setPlainText("\n".join(candidate.sources))
            self._batch_page._start_resolve()
        else:
            self._download_tabs.setCurrentIndex(0)
            self._url_input.setText(candidate.sources[0])
            self._on_resolve_clicked(from_clipboard=True)
        return True

    def _on_resolve_clicked(self, _checked=False, *, from_clipboard=False):
        """Resolve URL and show video info."""
        if not self._resolve_btn.isEnabled():
            return
        url = self._url_input.text().strip()
        if not url:
            self._resolve_notice.set_message(
                "请输入 B 站链接或 BV / AV / ep 号。", "warning"
            )
            return

        if is_collection_source(url):
            self._suggest_source_route("batch", "收藏夹、合集或番剧季度，请用批量导入。")
            return
        if url.startswith(("https://live.bilibili.com/", "http://live.bilibili.com/")):
            try:
                BilibiliLiveClient.parse_room_id(url)
            except ValueError:
                pass
            else:
                self._suggest_source_route("live", "直播间请用直播录制。")
                return
        self._resolve_notice.action.hide()
        if not is_bilibili_url(url):
            self._resolve_notice.set_message(
                "无法识别来源。番剧季度、合集和收藏夹请用批量导入。", "warning"
            )
            return

        self._resolve_request_url = url
        self._resolving_video = True
        self._clipboard_resolve_source = url if from_clipboard else None
        self._current_video = None
        self._download_btn.setEnabled(False)
        self._refresh_download_summary()
        self._resolve_notice.set_message("正在读取作品与规格…")
        self._video_info._state_label.setText("解析中")
        self._video_info._state_label.set_tone("active")
        self._video_info._state_label.setText("解析中")
        self._resolve_btn.setEnabled(False)
        self._resolve_btn.setText("解析中…")
        self._status_bar.showMessage("正在解析视频...")

        # Use QThreadPool for async resolve
        self._resolve_worker = ResolveWorker(self._api_client, url)
        self._resolve_runner = ResolveRunner(self._resolve_worker)
        self._resolve_worker.finished.connect(self._on_resolve_success)
        self._resolve_worker.error.connect(self._on_resolve_error)
        self._resolve_worker.routed.connect(self._on_resolve_route)
        self._service_pool.start(self._resolve_runner)

    def _on_resolve_route(self, target, source):
        clipboard_route = getattr(self, "_clipboard_resolve_source", None) == self._resolve_request_url
        self._clipboard_resolve_source = None
        self._resolving_video = False
        self._sync_download_presentation()
        self._resolve_btn.setEnabled(True)
        self._resolve_btn.setText("解析")
        self._video_info._state_label.setText("等待解析")
        if self._resolve_request_url != self._url_input.text().strip():
            self._resolve_notice.set_message("来源已改，请重新解析。", "warning")
            return
        if clipboard_route:
            if target == "batch":
                self._accept_clipboard_source(ClipboardCandidate((source,), "batch"))
            else:
                self._resolve_notice.set_message("此短链指向直播间，请使用直播录制页面。", "warning")
            return
        self._status_bar.showMessage("已识别来源，请选择对应工作区。")
        self._suggest_source_route(target, "短链已识别为批量来源。" if target == "batch" else "短链已识别为直播间。", source)

    def _suggest_source_route(self, target, message, source=None):
        self._resolve_notice.set_message(message, "info")
        self._source_route_target = target
        self._source_route_url = source
        self._resolve_notice.action.setText("转到批量导入" if target == "batch" else "转到直播录制")
        self._resolve_notice.action.show()

    def _route_current_source(self):
        source = self._source_route_url or self._url_input.text().strip()
        if self._source_route_target == "batch":
            self._on_batch_clicked()
            if not self._batch_page.show_link_editor():
                return
            self._batch_page.add_source_link(source)
        elif self._show_workspace(1):
            self._live_page.source.setText(source)
            self._live_page.source.setFocus()

    def _on_resolve_success(self, info, video_streams, audio_streams, playurl_ok):
        identity = getattr(info, "content_identity", "")
        if getattr(self, "_aspect_source_identity", identity) != identity:
            self._aspect_combo.setCurrentIndex(0)
        self._aspect_source_identity = identity
        """Handle successful URL resolution."""
        self._resolve_btn.setEnabled(True)
        self._resolving_video = False
        self._clipboard_resolve_source = None
        self._resolve_btn.setText("解析")
        if (
            getattr(self, "_resolve_request_url", self._url_input.text().strip())
            != self._url_input.text().strip()
        ):
            self._resolve_notice.set_message(
                "解析期间来源已改，请重新解析。", "warning"
            )
            self._sync_download_presentation()
            return
        self._resolved_url = self._url_input.text().strip()
        self._configuration.clear_error()
        preferred_quality = self._quality_combo.currentData()
        self._resolve_notice.set_message("")
        self._download_btn.setEnabled(True)
        self._status_bar.showMessage(f"已解析：{info.title}")

        focus_source = self._url_input.hasFocus() or self._resolve_btn.hasFocus()
        self._current_video = info
        self._resolved_stream_cid = info.cid if playurl_ok else None
        self._recent_sources.remember(info)
        self._editing_download_source = False
        self._resolve_btn.setText("重新解析")
        self._download_result_state = "已解析"
        self._content_section.show()
        self._empty_download.hide()
        self._video_info.show()
        self._current_video.video_streams = video_streams
        self._current_video.audio_streams = audio_streams
        self._video_info.set_video_info(info)
        self._populate_page_combo(info)

        self._apply_stream_options(video_streams, audio_streams, playurl_ok, preferred_quality)
        if focus_source and self._workspace_pages.currentIndex() == 0 and self._download_tabs.currentIndex() == 0:
            self._edit_source.setFocus(Qt.OtherFocusReason)

    def _apply_stream_options(self, video_streams, audio_streams, playurl_ok, preferred_quality):

        QUALITY_ID_TO_ENUM = {q.value: q for q in VideoQuality}

        self._quality_combo.blockSignals(True)
        if playurl_ok and video_streams:
            # Extract available quality IDs from video streams
            available_qids = set()
            for stream in video_streams:
                available_qids.add(stream.id)

            # Filter to only available qualities, ordered by priority
            QUALITY_PRIORITY = [127, 126, 125, 120, 116, 112, 80, 64, 32, 16, 6]
            available = [qid for qid in QUALITY_PRIORITY if qid in available_qids]

            # Populate quality combo with available options
            self._quality_combo.clear()
            for qid in available:
                enum_val = QUALITY_ID_TO_ENUM.get(qid)
                label = enum_val.label if enum_val else str(qid)
                self._quality_combo.addItem(label, enum_val)
            if available:
                default_index = self._quality_combo.findData(preferred_quality)
                self._quality_combo.setCurrentIndex(
                    default_index if default_index >= 0 else 0
                )
            else:
                self._populate_quality_combo()
        else:
            # playurl failed or no streams — fallback to full list
            self._quality_combo.clear()
            self._populate_quality_combo()
            preferred_index = self._quality_combo.findData(preferred_quality)
            if preferred_index >= 0:
                self._quality_combo.setCurrentIndex(preferred_index)
        self._quality_combo.blockSignals(False)

        self._refresh_codec_options()
        available_audio = {stream.id for stream in audio_streams}
        self._populate_audio_combo(available_audio or None)
        self._subtitle_check.setEnabled(True)
        self._subtitle_check.setToolTip("下载可用的中文和英文字幕，包含 AI 字幕，各语言保存为独立 SRT；勾选全部字幕可下载其他语言。")
        self._all_subtitles_check.setEnabled(self._subtitle_check.isChecked())
        self._refresh_download_summary()

    def _on_resolve_error(self, error: str):
        """Handle resolution error."""
        self._resolve_btn.setEnabled(True)
        self._resolving_video = False
        self._clipboard_resolve_source = None
        self._configuration.close_preconfiguration()
        self._resolve_btn.setText("解析")
        self._status_bar.showMessage("解析失败")
        self._download_btn.setEnabled(False)
        self._current_video = None
        self._download_result_state = "解析失败"
        self._refresh_download_summary()
        self._video_info._state_label.setText("结果已失效")
        self._video_info._state_label.set_tone("danger")
        self._resolve_notice.set_message(f"解析失败：{error}", "danger")

    def _on_retry_download(self, download_id: int, *, automatic=False):
        """Retry a failed download."""
        if download_id in self._download_attempts or download_id in self._download_list.removing_ids:
            return
        item = self._download_list.get_item(download_id)
        if item:
            record = self._task_repository.get(download_id)
            if record and record.outcome:
                item.reuse_media_path = record.outcome.video_path
                item.force_new = False
            self._retry_pending.pop(download_id, None)
            item.retry_at = None
            if not automatic:
                item.retry_count = 0
            self._task_repository.update_item(download_id, item)
            self._download_list.mark_failed_retry_reset(download_id)
            self._task_repository.update(
                download_id,
                status=TaskStatus.QUEUED,
                status_text="等待继续",
                error=None,
                speed_bytes_per_second=0,
                eta_seconds=None,
            )
            self._start_download(item, download_id)
            if not self._bulk_starting:
                self._status_bar.showMessage(f"已加入队列：{item.display_title}")

    def _on_download_clicked(self):
        """Start downloading the resolved video."""
        if self._current_video is None:
            self._show_error("请先解析一个视频链接")
            return
        video_infos = self._selected_video_infos()
        if not video_infos:
            return

        if not self._validate_download_configuration():
            return
        if not self._confirm_copyright_acknowledgement():
            return

        added = sum(
            self._enqueue_download(self._make_download_item(video_info))
            for video_info in video_infos
        )
        skipped = len(video_infos) - added
        message = f"已加入 {added} 个下载任务" + (
            f"，跳过 {skipped} 个重复项" if skipped else ""
        )
        self._status_bar.show_feedback(message, "查看任务中心", lambda: self._show_tasks(0))
        self._refresh_activity()

    def _validate_download_configuration(self, *, batch=False):
        """Validate the active output fields before either source can enqueue."""
        self._configuration.clear_error()
        video = self._output_mode_combo.currentData() == OutputMode.VIDEO
        fields = [(self._output_mode_row, self._output_mode_combo, "请选择输出类型。")]
        if video:
            fields.extend([
                (self._quality_row, self._quality_combo, "请选择画质；没有可用画质时请重新解析或登录后重试。"),
                (self._codec_row, self._codec_combo, "请选择视频编码；列表为空时请重新解析。"),
                (self._aspect_row, self._aspect_combo, "请选择显示比例。"),
            ])
        fields.extend([
            (self._advanced_audio_row if video else self._audio_row, self._audio_combo,
             "请选择音质；列表为空时请重新解析或切换输出类型。"),
            (self._match_policy_row, self._match_policy, "请选择规格不符时的处理方式。"),
        ])
        for field, control, message in fields:
            if control.currentData() is None:
                if batch:
                    self._show_batch_output_options(field, message, control)
                else:
                    self._configuration.reveal_error(field, message, control)
                return False
        return True

    def _make_download_item(self, video_info: VideoInfo) -> DownloadItem:
        all_subtitles = (
            self._subtitle_check.isChecked() and self._all_subtitles_check.isChecked()
        )
        return DownloadItem(
            video_info=video_info,
            output_dir=str(Path(self._settings.output_dir).expanduser().resolve()),
            selected_quality=(
                self._quality_combo.currentData() or self._settings.default_quality
            ),
            selected_video_codec=(
                self._codec_combo.currentData() or self._settings.default_video_codec
            ),
            selected_audio_quality=(
                self._audio_combo.currentData()
                if self._audio_combo.currentData() is not None
                else self._settings.default_audio_quality
            ),
            # Path/inventory previews can run while selectors are being reset.
            # Enqueue validates their actual selections before creating tasks.
            output_mode=self._output_mode_combo.currentData() or self._settings.default_output_mode,
            path_template=self._settings.template_for(video_info),
            download_danmaku=self._danmaku_check.isChecked(),
            download_subtitle=self._subtitle_check.isChecked(),
            download_all_subtitles=all_subtitles,
            selected_subtitle_lan="zh-en",
            display_aspect_ratio=((self._aspect_combo.currentData() or "original") if self._output_mode_combo.currentData() == OutputMode.VIDEO else "original"),
            download_cover=self._cover_check.isChecked(),
            download_metadata=self._metadata_check.isChecked(),
            strict_match=self._strict_match_check.isChecked(),
        )

    def _enqueue_download(self, item: DownloadItem) -> bool:
        item = item.model_copy(update={"output_dir": str(Path(item.output_dir or self._settings.output_dir).expanduser().resolve())}, deep=True)
        duplicate = None if item.force_new else self._task_repository.find_duplicate(item, include_completed=False)
        if duplicate is not None:
            self._status_bar.showMessage(f"已跳过重复任务：{item.video_info.title}")
            return False
        download_id = self._task_repository.add(item)
        self._download_list.add_item(item, download_id=download_id)
        self._start_download(item, download_id)
        return True

    def _enqueue_library_item(self, item):
        if self._confirm_copyright_acknowledgement() and self._enqueue_download(item):
            self._show_tasks(0)

    def _supplement_download(self, task_id, *, force_new=False):
        from bilibili_downloader.gui.dialogs.attachments import choose_attachments
        record = self._task_repository.get(task_id)
        if record is None or record.outcome is None:
            return
        item = record.item.model_copy(deep=True)
        if not force_new:
            item = choose_attachments(item, self, outcome=record.outcome)
        if item is not None and force_new:
            from bilibili_downloader.gui.dialogs.attachments import confirm_media_copy
            if not confirm_media_copy(item, self):
                return
        if item is not None:
            item.force_new = force_new
            item.reuse_media_path = None if force_new else record.outcome.video_path
            item.retry_at, item.retry_count = None, 0
            if not force_new:
                item.strict_match = False
            self._enqueue_library_item(item)

    def _start_download(self, item, download_id: int):
        """Start a download in a background thread via thread pool."""
        if download_id in self._download_attempts or download_id in self._download_list.removing_ids:
            return
        worker = DownloadWorker(
            api_client=self._api_client,
            item=item,
            output_dir=item.output_dir or self._settings.output_dir,
            download_id=download_id,
            ffmpeg_path=self._settings.ffmpeg_path or None,
            library_repository=self._library,
        )
        runner = DownloadRunner(worker)

        # Connect signals
        self._download_attempts[download_id] = worker
        for signal, handler in (
            (worker.progress, self._on_download_progress),
            (worker.finished, self._on_download_finished),
            (worker.error, self._on_download_error),
            (worker.cancelled, self._on_download_cancelled),
            (worker.paused, self._on_download_paused),
            (worker.metrics, self._on_download_metrics),
            (worker.outcome_saved, self._on_outcome_saved),
        ):
            def receive(*args, callback=handler):
                if self._download_attempts.get(download_id) is worker:
                    callback(*args)
            signal.connect(receive)
        worker.phase.connect(lambda task_id, phase: self._download_list.update_phase(task_id, phase) if self._download_attempts.get(task_id) is worker else None)
        worker.settled.connect(lambda task_id: self._on_worker_settled(task_id, worker))

        self._download_list.register_worker(download_id, worker)
        self._download_list.mark_downloading(download_id)
        self._task_repository.update(
            download_id,
            status=TaskStatus.DOWNLOADING,
            status_text="正在启动下载",
            error=None,
        )
        self._download_pool.start(runner)

    def _download_feedback(self, download_id, text):
        if self._pending_removal is None and download_id not in self._bulk_pause_ids and not self._shutdown_started:
            self._status_bar.showMessage(text)

    def _on_download_finished(self, download_id: int, outcome):
        """Handle download completion."""
        if self._download_list.get_item(download_id) is None:
            return
        self._download_list.mark_done(download_id, outcome)
        self._task_repository.update(
            download_id,
            status=TaskStatus.COMPLETED,
            progress=1.0,
            status_text=outcome.result_label,
            error=None,
            output_path=outcome.video_path,
            speed_bytes_per_second=0,
            eta_seconds=None,
            completed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            warnings=outcome.warnings,
            outcome=outcome,
        )
        if outcome.media_verification.get("valid") is False:
            self._download_feedback(download_id, "文件已保存，媒体核验异常，请查看详情。")
        elif outcome.missing_artifacts:
            self._download_feedback(download_id,
                f"媒体已保存，{len(outcome.missing_artifacts)} 项附件待补全。"
            )
        elif outcome.warnings or outcome.spec_warnings:
            self._download_feedback(download_id,
                f"文件已保存，有 {len(outcome.warnings) + len(outcome.spec_warnings)} 条提示。"
            )
        else:
            self._download_feedback(download_id, f"已存好，留着慢慢看。\n{outcome.video_path}")
        if outcome.reused_media:
            self._status_bar.show_feedback("已复用已有媒体" + ("，附件待补全" if outcome.missing_artifacts else ""),
                                          "打开已有文件", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(outcome.video_path)))
        self._library_page.schedule_refresh()

    def _recover_download(self, task_id, category):
        if category in {"authentication", "permission"}:
            if self._on_login_triggered():
                self._on_retry_download(task_id)
        elif category == "storage":
            record = self._task_repository.get(task_id)
            if record is None:
                return
            from bilibili_downloader.gui.dialogs.file_picker import file_picker
            def selected(directory):
                item = self._download_list.get_item(task_id)
                if item is None or task_id in self._download_attempts:
                    return
                item.output_dir = directory
                self._task_repository.update_item(task_id, item)
                self._status_bar.showMessage("已更新该任务的保存目录，正在重试；原目录中的断点保留。")
                self._on_retry_download(task_id)
            file_picker(self).directory("更换该任务的保存目录", record.item.output_dir or self._settings.output_dir, selected)
        elif category == "rate_limit":
            self._task_page.notice.set_message("请求受到风控或限流。请降低并发并等待冷却，确认恢复后手动重试；不会自动重试此类错误。", "warning")

    def _on_download_error(self, download_id: int, error: str):
        """Handle download error."""
        if self._download_list.get_item(download_id) is None:
            return
        self._download_list.mark_failed(download_id, error)
        summary = error.split("\n", 1)[0]
        self._task_repository.update(
            download_id,
            status=TaskStatus.FAILED,
            status_text=f"失败：{summary[:120]}",
            error=error,
            speed_bytes_per_second=0,
            eta_seconds=None,
        )
        self._download_feedback(download_id, f"下载失败：{summary}")
        worker = self._download_attempts.get(download_id)
        item = self._download_list.get_item(download_id)
        item.error_category = getattr(worker, "error_category", "")
        self._task_repository.update_item(download_id, item)
        if (getattr(worker, "retryable", False) and item.retry_count < 3
                and self._settings.auto_retry_downloads and not self._shutdown_started
                and download_id not in self._download_list.removing_ids):
            delay = (30, 60, 120)[item.retry_count]
            item.retry_count += 1
            item.retry_at = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
            self._task_repository.update_item(download_id, item)
            self._task_repository.update(download_id, status=TaskStatus.QUEUED, status_text=f"{delay} 秒后自动重试")
            self._retry_pending[download_id] = item.retry_at
            self._download_list.update_progress(download_id, item.progress, f"{delay} 秒后自动重试", TaskStatus.QUEUED)
            self._download_list._set_actions(download_id, TaskStatus.QUEUED)
        self._task_page._download_selection()

    def _tick_download_retries(self):
        if self._shutdown_started or self._startup_paused or self._update_in_progress:
            return
        now = datetime.now(timezone.utc)
        for task_id, due in list(self._retry_pending.items()):
            item = self._download_list.get_item(task_id)
            if item is None or self._download_list._states.get(task_id) != TaskStatus.QUEUED:
                self._retry_pending.pop(task_id, None)
                continue
            if not self._settings.auto_retry_downloads:
                self._on_pause_requested(task_id)
                continue
            try:
                seconds = max(0, int((datetime.fromisoformat(due) - now).total_seconds()) + 1)
            except (ValueError, TypeError):
                seconds = 0
            if seconds == 0 and task_id not in self._download_attempts:
                self._on_retry_download(task_id, automatic=True)
            else:
                self._download_list.update_progress(task_id, item.progress, f"{seconds} 秒后重试（{item.retry_count}/3）", TaskStatus.QUEUED)

    def _on_download_cancelled(self, download_id: int):
        """Handle a task cancelled by the user."""
        if self._download_list.get_item(download_id) is None:
            return
        self._download_list.mark_cancelled(download_id)
        self._task_repository.update(
            download_id,
            status=TaskStatus.CANCELLED,
            status_text="已取消",
            speed_bytes_per_second=0,
            eta_seconds=None,
        )
        self._download_feedback(download_id, "下载已取消")

    def _on_download_progress(self, download_id: int, progress: float, text: str):
        if self._download_list.get_item(download_id) is None or download_id in self._download_list.removing_ids:
            return
        state = (
            TaskStatus.MERGING
            if "合并" in text or "封装" in text
            else TaskStatus.DOWNLOADING
        )
        self._download_list.update_progress(download_id, progress, text, state)
        item = self._download_list.get_item(download_id)
        if item:
            item.progress = progress
        self._task_repository.update(
            download_id,
            status=state,
            progress=max(0.0, min(1.0, progress)),
            status_text=text,
        )

    def _on_download_metrics(self, download_id: int, metrics):
        if self._download_list.get_item(download_id) is None or download_id in self._download_list.removing_ids:
            return
        self._download_list.update_transfer_metrics(download_id, metrics)
        self._task_repository.update(
            download_id,
            speed_bytes_per_second=max(0.0, metrics.speed_bytes_per_second),
            eta_seconds=metrics.eta_seconds,
        )

    def _on_pause_requested(self, download_id: int):
        self._retry_pending.pop(download_id, None)
        item = self._download_list.get_item(download_id)
        if item:
            item.retry_at = None
            self._task_repository.update_item(download_id, item)
        self._task_repository.update(
            download_id,
            status=TaskStatus.PAUSED,
            status_text="暂停中",
            speed_bytes_per_second=0,
            eta_seconds=None,
        )
        if download_id not in self._download_attempts:
            self._on_download_paused(download_id)

    def _on_download_paused(self, download_id: int):
        if self._download_list.get_item(download_id) is None:
            return
        self._download_list.mark_paused(download_id)
        self._task_repository.update(
            download_id,
            status=TaskStatus.PAUSED,
            status_text="已暂停，可继续",
            speed_bytes_per_second=0,
            eta_seconds=None,
        )
        self._download_feedback(download_id, "任务已暂停，断点数据已保留")

    def _on_delete_download(self, download_id: int):
        self._remove_task_records([download_id])

    def _remove_task_records(self, task_ids):
        if self._pending_removal is not None:
            self._status_bar.showMessage("正在等待上一批任务停止，请稍后重试。")
            return
        task_ids = list(dict.fromkeys(i for i in task_ids if self._download_list.get_item(i) is not None))
        if not task_ids:
            return
        waiting = {i for i in task_ids if i in self._download_attempts}
        self._pending_removal = (task_ids, waiting)
        self._removal_wait_total = len(waiting)
        self._task_page.removing_busy = True
        self._download_list.removing_ids.update(task_ids)
        for task_id in task_ids:
            self._download_list._set_actions(task_id, self._download_list._states[task_id])
        self._task_page.refresh_downloads()
        for task_id in waiting:
            self._download_attempts[task_id].pause()
        if waiting:
            self._status_bar.showMessage(f"正在停止下载（0/{len(waiting)}）…")
        else:
            self._complete_task_removal()

    def _request_remove_tasks(self, task_ids, *, all_tasks=False):
        if self._pending_removal is not None:
            return
        task_ids = list(dict.fromkeys(task_ids))
        if not task_ids:
            return
        running = sum(i in self._download_attempts or self._download_list._states.get(i) in {
            TaskStatus.QUEUED, TaskStatus.DOWNLOADING, TaskStatus.MERGING} for i in task_ids)
        if not running:
            self._remove_task_records(task_ids)
            return
        box = MessageBox(f"移除{'全部 ' if all_tasks else ''}{len(task_ids)} 项任务？",
                         f"先停止 {running} 项下载，已下载文件保留。",
                         self, buttons=QMessageBox.Yes | QMessageBox.Cancel, default=QMessageBox.Cancel)
        box.button(QMessageBox.Yes).setText("停止并移除")
        if box.exec() == QMessageBox.Yes:
            self._remove_task_records(task_ids)

    def _on_outcome_saved(self, download_id, outcome):
        if self._download_list.get_item(download_id) is not None:
            try:
                self._task_repository.update(download_id, output_path=outcome.video_path, outcome=outcome)
            except (OSError, sqlite3.Error) as exc:
                logger.warning("Cannot save task outcome: %s", exc)
                self._status_bar.showMessage("文件已保存，记录暂未更新，可稍后重试。")
            self._library_page.schedule_refresh()

    def _on_worker_settled(self, task_id, worker):
        if self._download_attempts.get(task_id) is not worker:
            return
        was_removing = task_id in self._download_list.removing_ids
        self._download_attempts.pop(task_id, None)
        self._download_list.unregister_worker(task_id)
        if isinstance(worker, DownloadWorker):
            worker.deleteLater()
        if self._pending_removal is not None:
            self._pending_removal[1].discard(task_id)
            if not self._pending_removal[1]:
                self._complete_task_removal()
            else:
                stopped = self._removal_wait_total - len(self._pending_removal[1])
                self._status_bar.showMessage(f"正在停止下载（{stopped}/{self._removal_wait_total}）…")
        if task_id in self._bulk_pause_ids:
            self._bulk_pause_ids.discard(task_id)
            if not self._bulk_pause_ids and not was_removing and not self._shutdown_started:
                count = sum(self._download_list._states.get(i) == TaskStatus.PAUSED for i in self._bulk_pause_targets)
                self._status_bar.showMessage(f"已暂停 {count} 项。")
        self._task_page._selection_actions()

    def _complete_task_removal(self):
        task_ids, _ = self._pending_removal
        try:
            records = [record for task_id in task_ids if (record := self._task_repository.get(task_id)) is not None]
            self._task_repository.delete_many(task_ids)
        except (OSError, sqlite3.Error) as exc:
            self._pending_removal = None
            self._task_page.removing_busy = False
            self._task_page.undo_action.setEnabled(bool(self._removed_task_records))
            self._download_list.removing_ids.difference_update(task_ids)
            for task_id in task_ids:
                self._download_list._set_actions(task_id, self._download_list._states[task_id])
            self._task_page.refresh_downloads()
            self._show_error(f"移除记录失败：{exc}")
            return
        self._pending_removal = None
        self._task_page.removing_busy = False
        records = [replace(r, status=TaskStatus.PAUSED, status_text="已暂停，可继续")
                   if r.status in {TaskStatus.QUEUED, TaskStatus.DOWNLOADING, TaskStatus.MERGING} else r for r in records]
        self._startup_downloads = [(item, i) for item, i in self._startup_downloads if i not in task_ids]
        for task_id in task_ids:
            self._download_list.remove_item(task_id)
        self._removed_task_records = records
        if task_ids:
            self._task_page.undo_notice.set_message("")
            self._task_page.undo_action.setEnabled(bool(records))
            self._status_bar.show_feedback(f"已移除 {len(task_ids)} 项，文件保留。", "撤销", self._undo_removed_tasks)
        self._task_page.refresh_downloads()

    def _undo_removed_tasks(self):
        restored = 0
        try:
            records = self._task_repository.restore_records(self._removed_task_records)
        except (OSError, sqlite3.Error) as exc:
            self._task_page.undo_notice.set_message(f"恢复记录失败，可重试：{exc}", "danger")
            return
        for record in records:
            self._download_list.add_item(
                record.item, download_id=record.id, status=record.status,
                progress=record.progress, status_text=record.status_text,
                output_path=record.output_path, warnings=record.warnings, error=record.error,
            )
            restored += 1
        skipped = len(self._removed_task_records) - restored
        self._removed_task_records = []
        self._task_page.undo_action.setEnabled(False)
        self._task_page.undo_notice.set_message("")
        self._status_bar.showMessage(f"已恢复 {restored} 条记录" + (f"，{skipped} 条已有相同任务" if skipped else ""), 5000)
        self._task_page.refresh_downloads()

    def _on_open_download(self, download_id: int):
        record = self._task_repository.get(download_id)
        if record is None or not record.output_path:
            self._show_error("找不到该任务的输出文件")
            return
        path = Path(record.output_path)
        if not path.exists():
            self._show_error(f"文件已经移动或删除：\n{path}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def _on_pause_all(self, *, scope="auto"):
        task_ids = self._task_page.bulk_ids("pause", scope=scope)
        if not task_ids or self._pending_removal is not None:
            return
        if not self._bulk_pause_ids:
            self._bulk_pause_targets.clear()
        self._bulk_pause_ids.update(task_ids)
        self._bulk_pause_targets.update(task_ids)
        for task_id in task_ids:
            self._download_list._on_pause_clicked(task_id)
            if task_id not in self._download_attempts:
                self._bulk_pause_ids.discard(task_id)
        self._status_bar.showMessage(f"正在暂停 {len(task_ids)} 项…")

    def _on_resume_all(self, *, scope="auto"):
        task_ids = self._task_page.bulk_ids("resume", scope=scope)
        if not task_ids or self._pending_removal is not None:
            return
        self._bulk_starting = True
        try:
            for task_id in task_ids:
                self._on_retry_download(task_id)
        finally:
            self._bulk_starting = False
        self._status_bar.showMessage(f"已继续 {len(task_ids)} 项。")

    def _on_clear_completed(self):
        self._remove_task_records(self._task_page.bulk_ids("clear"))

    def _on_clear_cache(self):
        if self._download_attempts or self._download_list.has_active_workers:
            self._show_error("请先暂停全部任务，再清理断点缓存")
            return
        roots = {self._settings.output_dir, *(r.item.output_dir for r in self._task_repository.list_tasks() if r.item.output_dir)}
        roots.update(r.item.output_dir for r in self._removed_task_records if r.item.output_dir)
        summaries = [inspect_download_cache(root) for root in roots]
        file_count = sum(s.file_count for s in summaries)
        if file_count == 0:
            self._show_info("当前没有断点缓存")
            return
        size = _format_bytes(sum(s.size_bytes for s in summaries))
        box = MessageBox(
            "清理断点缓存",
            f"将删除 {file_count} 个断点文件（{size}）。\n"
            "删除后未完成任务需要重新下载，确认继续吗？",
            self,
            tone="warning",
            buttons=QMessageBox.Yes | QMessageBox.No,
            default=QMessageBox.No,
        )
        box.button(QMessageBox.Yes).setText("清理缓存")
        box.button(QMessageBox.Yes).setObjectName("DangerButton")
        if box.exec() != QMessageBox.Yes:
            return
        cleared = sum(clear_download_cache(root).file_count for root in roots)
        self._status_bar.showMessage(f"已清理 {cleared} 个断点文件")

    def _on_settings_triggered(self):
        self._show_workspace(3)

    def _save_library_preferences(self, view_mode, sort_mode):
        settings = self._config.load().model_copy(update={
            "library_view_mode": view_mode, "library_sort_mode": sort_mode,
        })
        try:
            self._config.save(settings)
        except OSError:
            logger.warning("Could not save download file view preferences", exc_info=True)
            self._status_bar.showMessage("暂时无法保存下载文件的视图偏好。", 8000)
        else:
            self._settings = settings

    def _settings_applied(self, ok, message):
        if ok:
            self._settings_page._notice.set_message("")
            self._status_bar.showMessage(message)
        else:
            self._settings_page._notice.set_message(message, "danger")

    def _save_settings(self):
        if not self._settings_page.validate():
            return False
        new_settings = self._settings_page.merge_into(self._config.load())
        try:
            self._settings_page.install_backgrounds(self._background_store)
            self._config.save(new_settings)
        except (OSError, ValueError) as exc:
            self._settings_page._notice.set_message(f"设置保存失败：{exc}", "danger")
            return False
        theme_changed = new_settings.appearance.theme != self._settings.appearance.theme
        if new_settings.appearance != self._settings.appearance:
            self._preloader.schedule()
        self._settings = new_settings
        if self._theme_manager is None and theme_changed:
            self._theme_manager = ThemeManager(QApplication.instance(), new_settings.appearance.theme, new_settings.appearance.mode)
            self._theme_manager.setParent(self)
        elif self._theme_manager is not None and theme_changed:
            self._theme_manager.set_color_theme(new_settings.appearance.theme)
        self._refresh_workspace_background()
        try:
            self._background_store.cleanup(new_settings.appearance.backgrounds.model_dump().values())
        except OSError:
            logger.warning("Unused background images could not be removed")
        self._apply_thread_pool_settings()
        self._apply_settings_to_controls()
        modes = self._settings_page.directory_modes()
        self._live_controller.apply_live_settings(new_settings.live, modes)
        self._live_page.check_engine()
        self._settings_page.load_settings(new_settings, keep_directory_choices=bool(modes))
        if self._clipboard:
            self._clipboard.settings_changed()
        self._settings_page._notice.set_message("")
        self._status_bar.showMessage("设置已保存，正在应用房间目录规则…" if modes else "设置已保存")
        return True

    def _apply_settings_to_controls(self):
        quality_index = self._quality_combo.findData(self._settings.default_quality)
        if quality_index >= 0:
            self._quality_combo.setCurrentIndex(quality_index)
        codec_index = self._codec_combo.findData(self._settings.default_video_codec)
        if codec_index >= 0:
            self._codec_combo.setCurrentIndex(codec_index)
        audio_index = self._audio_combo.findData(self._settings.default_audio_quality)
        if audio_index >= 0:
            self._audio_combo.setCurrentIndex(audio_index)
        output_index = self._output_mode_combo.findData(
            self._settings.default_output_mode
        )
        if output_index >= 0:
            self._output_mode_combo.setCurrentIndex(output_index)
        self._danmaku_check.setChecked(self._settings.download_danmaku)
        self._subtitle_check.setChecked(self._settings.download_subtitle)
        self._all_subtitles_check.setChecked(self._settings.download_all_subtitles)
        self._cover_check.setChecked(self._settings.download_cover)
        self._metadata_check.setChecked(self._settings.download_metadata)
        self._strict_match_check.setChecked(self._settings.strict_match)
        self._library_page.ffmpeg_path = self._settings.ffmpeg_path or None
        self._sync_output_mode_controls()
        self._output_summary.setText(self._settings.output_dir)
        self._output_summary.setToolTip(self._settings.output_dir)
        self._output_summary.setCursorPosition(0)
        self._refresh_download_summary()

    def _on_login_triggered(self):
        """Open login dialog."""
        current_cookies = getattr(self._config, "auth_cookies", {})
        dialog = LoginDialog(current_cookies or self._settings.sessdata, self, account=self._user_profile, avatar_icon=self._header_login.account_icon(), account_valid=self._login_verified, account_state=self._account_state)
        self._account_dialog = dialog
        try:
            accepted = dialog.exec()
        finally:
            self._account_dialog = None
            dialog.deleteLater()
        if accepted:
            if dialog.logout_requested:
                new_settings = self._settings.model_copy(
                    update={"sessdata": "", "last_login_at": None},
                    deep=True,
                )
                try:
                    if hasattr(self._config, "clear_auth_cookies"):
                        self._config.clear_auth_cookies()
                    self._config.save(new_settings)
                except OSError as e:
                    self._show_error(f"退出登录失败：{e}")
                    return
                self._settings = new_settings
                self._replace_api_client()
                self._login_status_request_id += 1
                self._set_login_status_label("未登录", "MutedLabel")
                self._status_bar.showMessage("已退出登录并清除本机凭据")
                return

            cookies = dialog.get_auth_cookies()
            if not cookies.get("SESSDATA"):
                self._show_error("登录未返回有效凭据，请重新验证")
                return
            new_settings = self._settings.model_copy(
                update={"sessdata": cookies["SESSDATA"]}, deep=True
            )
            try:
                persistent = True
                if hasattr(self._config, "save_auth_cookies"):
                    persistent = self._config.save_auth_cookies(cookies)
                self._config.save(new_settings)
            except OSError as e:
                self._show_error(f"登录信息保存失败：{e}")
                return
            self._settings = new_settings
            self._replace_api_client()
            self._user_profile = {}
            self._user_face = ""
            self._header_login.set_avatar()
            if not persistent:
                MessageBox(
                    "登录仅在本次运行有效",
                    "系统凭据库不可用，Cookie 仅保存在当前进程内存中；"
                    "重启 BiliFlow 后需要重新登录。", self, tone="warning",
                ).exec()
            # Fetch and display user info
            self._update_login_status()
            return True
        return False

    def _update_login_status(self):
        """Fetch user info without blocking the GUI event loop."""
        self._login_status_request_id += 1
        request_id = self._login_status_request_id
        self._account_state = "checking"
        self._set_login_status_label("正在检查账号...", "MutedLabel", account_name=self._user_profile.get("uname"))
        self._login_verified = None
        self._sync_account_dialog()
        self._login_status_worker = LoginStatusWorker(self._api_client, request_id)
        self._login_status_worker.finished.connect(self._on_login_status_result)
        self._login_status_worker.error.connect(self._on_login_status_error)
        self._login_status_worker.avatar_ready.connect(self._on_login_status_avatar)
        self._login_status_runner = LoginStatusRunner(self._login_status_worker)
        self._service_pool.start(self._login_status_runner)

    def _on_login_status_result(self, request_id: int, nav_info: dict):
        if request_id != self._login_status_request_id:
            return
        if nav_info.get("isLogin"):
            self._account_state = "valid"
            previous_uid = self._user_profile.get("mid")
            if previous_uid and previous_uid != nav_info.get("mid"):
                self._thumbnails.clear()
                self._set_discovery_account(None)
            self._set_discovery_account(self._api_client, mid=nav_info.get("mid"))
            if self._user_profile.get("mid") != nav_info.get("mid") or self._user_face != nav_info.get("face", ""):
                self._header_login.set_avatar()
            self._user_profile = {key: nav_info.get(key) for key in ("uname", "mid", "vipStatus", "vip")}
            uname = str(nav_info.get("uname") or "未知用户")
            mid = nav_info.get("mid", "")
            self._user_face = nav_info.get("face", "")
            vip = nav_info.get("vip") or {}
            is_vip = bool(nav_info.get("vipStatus") or vip.get("status"))
            member = "大会员" if is_vip else "普通会员" if nav_info.get("vipStatus") is not None or vip.get("status") is not None else "会员状态待确认"
            self._set_login_status_label(
                f"已登录：{uname} · {member}",
                "StatusPill",
                f"UID: {mid}",
                account_name=uname,
            )
        else:
            self._account_state = "expired"
            self._thumbnails.clear()
            self._set_discovery_account(None, expired=bool(self._api_client.sessdata))
            self._set_login_status_label("未登录", "MutedLabel")
        self._sync_account_dialog()

    def _on_login_status_avatar(self, request_id: int, data: bytes):
        if request_id == self._login_status_request_id and self._user_face:
            self._header_login.set_avatar(data)
            self._sync_account_dialog()

    def _on_login_status_error(self, request_id: int, error: str):
        if request_id != self._login_status_request_id:
            return
        logger.warning("Login status check failed: %s", error)
        self._account_state = "unknown"
        self._set_login_status_label("登录状态未知", "MutedLabel", account_name=self._user_profile.get("uname"))
        self._login_verified = None
        self._sync_account_dialog()

    def _sync_account_dialog(self):
        dialog = self._account_dialog
        if dialog is not None:
            dialog.set_account(self._user_profile, self._header_login.account_icon(), self._login_verified, self._account_state)

    def _on_batch_clicked(self):
        if self._show_workspace(0):
            self._download_tabs.setCurrentIndex(1)
            self._batch_page._api_client = self._api_client
            self._batch_page._existing_content_identities = (
                self._task_repository.known_content_identities()
            )

    def _enqueue_batch_from_page(self, infos):
        if infos and self._validate_download_configuration(batch=True) and self._confirm_copyright_acknowledgement():
            self._enqueue_batch_infos(infos)

    def _confirm_copyright_acknowledgement(self) -> bool:
        if self._settings.copyright_notice_version >= COPYRIGHT_NOTICE_VERSION:
            return True
        text = (
            COPYRIGHT_NOTICE_SUMMARY.replace("\n", "<br>")
            + "<br><br>"
            + (
                f'<a href="{COPYRIGHT_DOCUMENT_URL}">项目版权说明</a> · '
                f'<a href="{BILIBILI_TERMS_URL}">Bilibili 服务协议</a>'
            )
        )
        box = MessageBox(
            COPYRIGHT_NOTICE_TITLE,
            text,
            self,
            tone="warning",
            buttons=QMessageBox.Yes | QMessageBox.Cancel,
            default=QMessageBox.Cancel,
            rich_text=True,
        )
        box.button(QMessageBox.Yes).setText("我已了解并继续")
        box.button(QMessageBox.Yes).setObjectName("PrimaryButton")
        box.button(QMessageBox.Cancel).setText("取消")
        box.setDefaultButton(QMessageBox.Cancel)
        if box.exec() != QMessageBox.Yes:
            return False
        updated = self._settings.model_copy(
            update={"copyright_notice_version": COPYRIGHT_NOTICE_VERSION},
            deep=True,
        )
        try:
            self._config.save(updated)
        except OSError as exc:
            self._show_error(f"无法保存版权确认：{exc}")
            return False
        self._settings = updated
        return True

    def _enqueue_batch_infos(self, infos: list[VideoInfo]):
        added = 0
        skipped = 0
        for info in infos:
            page_infos = (
                [info.for_page(page) for page in info.pages]
                if info.is_multi_part
                else [info]
            )
            for page_info in page_infos:
                item = self._make_download_item(page_info)
                if self._enqueue_download(item):
                    added += 1
                else:
                    skipped += 1
        message = f"已加入 {added} 个任务" + (
            f"，跳过 {skipped} 个重复项" if skipped else ""
        )
        self._status_bar.show_feedback(message, "查看任务", lambda: self._show_tasks(0))
        self._batch_page._existing_content_identities = (
            self._task_repository.known_content_identities()
        )
        self._refresh_activity()

    def _on_check_ffmpeg(self):
        """Check FFmpeg availability."""
        if not self._actions["ffmpeg"].isEnabled():
            return
        self._actions["ffmpeg"].setEnabled(False)
        self._status_bar.showMessage("正在检查 FFmpeg...")
        self._ffmpeg_check_worker = FFmpegCheckWorker()
        self._ffmpeg_check_worker.finished.connect(self._on_ffmpeg_checked)
        self._ffmpeg_check_runner = FFmpegCheckRunner(
            self._ffmpeg_check_worker,
            self._settings.ffmpeg_path or None,
        )
        self._service_pool.start(self._ffmpeg_check_runner)

    def _on_ffmpeg_checked(self, available: bool, msg: str):
        self._status_bar.showMessage("FFmpeg 检查完成")
        self._actions["ffmpeg"].setEnabled(self._shell_enabled)
        self._show_settings_tab(SettingsSection.TOOLS)
        self._settings_page._probe_notice.set_message(
            f"FFmpeg {'可用' if available else '不可用，请选择有效路径后重试'}：{msg}",
            "success" if available else "danger",
        )

    def _on_about_triggered(self):
        self._show_settings_tab(SettingsSection.ABOUT)

    def _check_updates_from_menu(self):
        self._show_settings_tab(SettingsSection.ABOUT)
        self._updates.check(self._settings_page._update_channel.currentData())

    def _sync_appearance_mode(self):
        mode = self._settings.appearance.mode
        self._mode_actions[mode].setChecked(True)
        self._mode_buttons[mode].setChecked(True)
        label = dict((value, text) for text, value in APPEARANCE_MODES)[mode]
        self._mode_button.full_text = label
        self._mode_button.setText("" if self.width() < 1120 else label)
        self._mode_button.setToolTip(f"外观模式：{label}")
        self._mode_button.setAccessibleName(f"外观模式：{label}")
        self._settings_page.sync_appearance_mode(mode)

    def _set_appearance_mode(self, mode):
        latest = self._config.load().model_copy(deep=True)
        latest.appearance.mode = mode
        try:
            self._config.save(latest)
        except (OSError, ValueError) as exc:
            self._sync_appearance_mode()
            self._status_bar.showMessage(f"外观模式保存失败：{exc}")
            self._settings_page._notice.set_message(f"外观模式保存失败：{exc}", "danger")
            return False
        self._settings.appearance.mode = latest.appearance.mode
        if self._theme_manager is None:
            self._theme_manager = ThemeManager(QApplication.instance(), self._settings.appearance.theme, mode)
            self._theme_manager.setParent(self)
        else:
            self._theme_manager.set_mode(mode)
        self._sync_appearance_mode()
        self._refresh_workspace_background()
        return True

    def _show_error(self, message: str):
        MessageBox("任务出现问题", message, self, tone="danger").exec()

    def _show_info(self, message: str):
        MessageBox("运行信息", message, self).exec()

    def has_background_tasks(self):
        controller = self._live_controller
        rows = controller.service.snapshot() if controller.service else controller.rows
        return (
            self._download_list.has_active_workers
            or bool(self._download_attempts)
            or bool(self._library_page._jobs)
            or controller.exporting
            or (not controller._closed and (
                (controller.service is not None and controller.service.active)
                or any(row.get("enabled") for row in rows)
            ))
        )

    def remember_close_action(self, action):
        latest = self._config.load().model_copy(deep=True)
        latest.windows_close_action = action
        try:
            self._config.save(latest)
        except (OSError, ValueError) as exc:
            self._settings_page._notice.set_message(f"无法记住关闭选择，本次操作仍会执行：{exc}", "warning")
            self._status_bar.showMessage("无法记住关闭选择，下次仍会询问；本次操作继续执行。")
            return
        self._settings.windows_close_action = action
        self._settings_page.sync_close_action(action)

    def request_quit(self, _checked=False, *, confirmed=False, reason="user"):
        """Approve a real exit, then drain owned workers without blocking Qt."""
        if self._quit_requested:
            return True
        if self._quit_prompt_open:
            return False
        if self._update_in_progress and not self._update_ready_to_close:
            return False
        self._quit_prompt_open = True
        try:
            needs_confirmation = self.has_background_tasks() and not (confirmed or self._close_confirmed)
            if reason != "update":
                if self.isHidden() and (self._settings_page.dirty or needs_confirmation):
                    if self._lifecycle:
                        self._lifecycle.restore_window()
                    else:
                        self.show()
                if not self._can_leave_settings():
                    return False
                if needs_confirmation:
                    box = MessageBox(
                        "退出 BiliFlow",
                        "仍有下载、直播监控、录制或导出任务。退出会暂停下载并保留断点，"
                        "停止监控和录制并保留文件，中止导出。直播离线期间无法补录。",
                        self, tone="warning", buttons=QMessageBox.Yes | QMessageBox.No,
                        default=QMessageBox.No,
                    )
                    box.button(QMessageBox.Yes).setText("停止任务并退出")
                    box.button(QMessageBox.Yes).setObjectName("DangerButton")
                    if box.exec() != QMessageBox.Yes:
                        return False
            self._close_confirmed = True
            self._quit_requested = True
        finally:
            self._quit_prompt_open = False
        self._begin_shutdown()
        return True

    def _begin_shutdown(self):
        if self._shutdown_started:
            return
        self.flush_window_state()
        self._shutdown_started = True
        if self._clipboard is not None:
            self._clipboard.dispose()
        self._preloader.timer.stop()
        self._set_shell_enabled(False)
        self._status_bar.showMessage("正在停止后台任务并完成录制收尾…")
        self._batch_page.cancel_resolution()
        self._library_page.cancel_work()
        self._download_inventory_timer.stop()
        self._batch_page._inventory_timer.stop()
        for job in (self._download_inventory_job, self._batch_page._inventory_job):
            if job is not None:
                job.cancel()
        self._updates.shutdown()
        if not self._live_controller._closed:
            self._live_page.shutdown()
        self._download_list.pause_all_workers()
        self._shutdown_timer = QTimer(self)
        self._shutdown_timer.setInterval(100)
        self._shutdown_timer.timeout.connect(self._poll_shutdown)
        self._shutdown_timer.start()
        QTimer.singleShot(0, self._poll_shutdown)

    def _poll_shutdown(self):
        if self._shutdown_complete:
            return
        if self._initial_frame and not self._initial_frame.shutdown_ready():
            return
        if not (self._live_controller.background_stopped
                and self._download_pool.waitForDone(0)
                and self._service_pool.waitForDone(0)
                and self._thumbnails.pool.waitForDone(0)
                and self._updates.pool.waitForDone(0)
                and not self._batch_page._busy):
            return
        self._shutdown_timer.stop()
        for client in [self._api_client, *self._retired_api_clients]:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                logger.debug("Failed to close API client", exc_info=True)
        self._shutdown_complete = True
        self.close()
        if self._lifecycle:
            self._lifecycle.finish_quit()

    def closeEvent(self, event: QCloseEvent):
        if self._shutdown_complete:
            super().closeEvent(event)
            return
        event.ignore()
        if self._update_in_progress and not self._update_ready_to_close:
            return
        if self._quit_requested:
            return
        if self._lifecycle and self._lifecycle.platform in ("darwin", "win32"):
            self._lifecycle.close_window()
        else:
            self.request_quit()


def _format_bytes(size: int) -> str:
    value = float(max(0, size))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"
