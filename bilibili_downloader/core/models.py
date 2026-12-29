"""Pydantic data models for Bilibili API responses."""

import re
from datetime import datetime, timedelta, timezone
from enum import Enum, IntEnum
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from bilibili_downloader.core.builtin_backgrounds import builtin_background
from bilibili_downloader.core.live_models import LiveSettings

_VIDEO_QUALITY_LABELS = {
    6: "240P",
    16: "360P",
    32: "480P",
    64: "720P",
    80: "1080P",
    112: "1080P+",
    116: "1080P60",
    120: "4K",
    125: "HDR",
    126: "Dolby Vision",
    127: "8K",
}


class VideoQuality(IntEnum):
    """Bilibili video quality codes."""
    Q240P = 6
    Q360P = 16
    Q480P = 32
    Q720P = 64
    Q1080P = 80
    Q1080P_PLUS = 112
    Q1080P60 = 116
    Q4K = 120
    QHDR = 125
    Q_DOLBY = 126
    Q8K = 127

    @property
    def label(self) -> str:
        return _VIDEO_QUALITY_LABELS.get(self.value, f"Unknown({self.value})")


class TaskStatus(str, Enum):
    """Durable lifecycle states for a download task."""

    QUEUED = "queued"
    DOWNLOADING = "downloading"
    PAUSED = "paused"
    MERGING = "merging"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class OutputMode(str, Enum):
    """Media artifact produced by a download task."""

    VIDEO = "video"
    AUDIO = "audio"


class UpdateChannel(str, Enum):
    STABLE = "stable"
    LATEST = "latest"


class WindowCloseAction(str, Enum):
    ASK = "ask"
    TRAY = "tray"
    QUIT = "quit"


class ContentKind(str, Enum):
    """Origin-specific media identity used by resolvers and downloaders."""

    VIDEO = "video"
    BANGUMI_EPISODE = "bangumi_episode"


VIDEO_CODEC_MAP = {
    7: "AVC/H.264",
    12: "HEVC/H.265",
    13: "AV1",
}

AUDIO_CODEC_MAP = {
    0: "M4A",
    30280: "AAC 192kbps",
    30250: "Dolby Atmos",
    30251: "Hi-Res FLAC",
    30285: "Dolby Atmos",
    30216: "AAC 64kbps",
}


class StreamInfo(BaseModel):
    """A single video or audio stream from the playurl response."""
    id: int = 0
    base_url: str = ""
    backup_url: list[str] = Field(default_factory=list)
    codecid: int = 7
    bandwidth: int = 0
    mime_type: str = "video/mp4"
    size: int = 0

    @property
    def codec_label(self) -> str:
        return VIDEO_CODEC_MAP.get(self.codecid, f"Codec({self.codecid})")


class SubtitleInfo(BaseModel):
    """Subtitle track info from playurl response."""
    lan: str = ""
    lan_doc: str = ""
    url: str = ""
    track_id: str = ""


class VideoPage(BaseModel):
    """A single page (part) of a multi-part video."""
    cid: int = 0
    page: int = 1
    part: str = ""
    duration: int = 0
    first_frame: str = ""


class VideoInfo(BaseModel):
    """Parsed video metadata from /x/web-interface/view."""
    bvid: str = ""
    cid: int = 0
    aid: int = 0
    title: str = ""
    desc: str = ""
    duration: int = 0  # seconds
    author: str = ""
    owner_name: str = ""
    cover_url: str = ""
    pages: list[VideoPage] = Field(default_factory=list)
    subtitle_list: list[SubtitleInfo] = Field(default_factory=list)
    pubdate: int = 0
    source_url: str = ""
    source_type: str = "video"
    collection_title: str = ""
    content_kind: ContentKind = ContentKind.VIDEO
    episode_id: int = 0
    season_id: int = 0
    media_id: int = 0
    series_title: str = ""
    season_title: str = ""
    section_title: str = ""
    episode_title: str = ""
    episode_number: str = ""
    episode_index: int = 0
    is_main_section: bool = True

    # Stream info (populated after playurl call)
    video_streams: list[StreamInfo] = Field(default_factory=list)
    audio_streams: list[StreamInfo] = Field(default_factory=list)
    has_dolby: bool = False
    has_hdr: bool = False

    @property
    def duration_str(self) -> str:
        mins = self.duration // 60
        secs = self.duration % 60
        return f"{mins:02d}:{secs:02d}"

    @property
    def is_multi_part(self) -> bool:
        return len(self.pages) > 1

    @property
    def content_identity(self) -> str:
        """Return a stable source identity without changing legacy video keys."""
        if self.content_kind == ContentKind.BANGUMI_EPISODE and self.episode_id:
            return f"ep:{self.episode_id}:{self.cid}"
        return f"{self.bvid}:{self.cid}"

    @property
    def canonical_url(self) -> str:
        if self.content_kind == ContentKind.BANGUMI_EPISODE and self.episode_id:
            return f"https://www.bilibili.com/bangumi/play/ep{self.episode_id}"
        if self.bvid:
            return f"https://www.bilibili.com/video/{self.bvid}"
        return self.source_url

    def for_page(self, page: VideoPage) -> "VideoInfo":
        """Return an independent video snapshot targeting one page."""
        return self.model_copy(
            update={
                "cid": page.cid,
                "duration": page.duration or self.duration,
                "video_streams": [],
                "audio_streams": [],
                "subtitle_list": [],
            },
            deep=True,
        )


class ContentFailure(BaseModel):
    url: str = ""
    title: str = ""
    error: str


class ContentCollection(BaseModel):
    """A resolved user-facing source containing one or more videos."""

    title: str = ""
    source_type: str = "video"
    source_url: str = ""
    items: list[VideoInfo] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    failures: list[ContentFailure] = Field(default_factory=list)


def _publication_fields(timestamp: int) -> tuple[str, str]:
    """Keep archive paths stable across machines, using Bilibili's Beijing time."""
    if timestamp <= 0:
        return "", ""
    try:
        published = datetime.fromtimestamp(timestamp, timezone(timedelta(hours=8)))
    except (OSError, OverflowError, ValueError):
        return "", ""
    return published.date().isoformat(), published.strftime("%H-%M-%S")


class DownloadItem(BaseModel):
    """Tracks a single download task."""
    video_info: VideoInfo
    selected_quality: VideoQuality = VideoQuality.Q1080P
    selected_video_codec: int = 12  # HEVC default
    selected_audio_quality: int = 30280  # AAC 192kbps
    output_path: str = ""
    output_dir: Optional[str] = None
    output_mode: OutputMode = OutputMode.VIDEO
    path_template: str = "{title}{part_suffix}"
    download_danmaku: bool = False
    download_subtitle: bool = False
    download_all_subtitles: bool = False
    download_cover: bool = False
    download_metadata: bool = False
    selected_subtitle_lan: str = "zh-Hans"
    display_aspect_ratio: Literal["original", "4:3"] = "original"
    strict_match: bool = False
    force_new: bool = False
    reuse_media_path: Optional[str] = None
    retry_count: int = Field(default=0, ge=0)
    retry_at: Optional[str] = None
    error_category: str = ""
    status: TaskStatus = TaskStatus.QUEUED
    progress: float = 0.0
    status_text: str = ""
    error: Optional[str] = None
    file_size: int = 0

    @property
    def filename(self) -> str:
        return self.relative_output_path.name

    @property
    def relative_output_path(self) -> Path:
        """Render the configured safe relative path for this task."""
        from bilibili_downloader.utils.validators import render_path_template

        info = self.video_info
        page = next((page for page in info.pages if page.cid == info.cid), None)
        part = page.part if page else ""
        page_number = page.page if page else 1
        part = part or f"P{page_number}"
        pubdate, pubtime = _publication_fields(info.pubdate)
        suffix = (".flac" if self.selected_audio_quality == 30251 else ".m4a") if self.output_mode == OutputMode.AUDIO else ".mp4"
        stem = render_path_template(
            self.path_template,
            {
                "title": info.title,
                "author": info.author or info.owner_name,
                "bvid": info.bvid,
                "pubdate": pubdate,
                "pubtime": pubtime,
                "page": str(page_number),
                "page_padded": str(page_number).zfill(max(3, len(str(max((p.page for p in info.pages), default=1))))),
                "part": part,
                "part_suffix": f"_{part}" if info.is_multi_part and part else "",
                "collection": info.collection_title,
                "series": info.series_title or info.collection_title,
                "season": info.season_title or "本季",
                "section": info.section_title or "正片",
                "episode": info.episode_title or info.title,
                "episode_number": info.episode_number or f"{max(1, info.episode_index):02d}",
                "quality": self.selected_quality.label,
                "codec": VIDEO_CODEC_MAP.get(
                    self.selected_video_codec, str(self.selected_video_codec)
                ),
            },
        )
        aspect_suffix = ".4x3" if self.output_mode == OutputMode.VIDEO and self.display_aspect_ratio == "4:3" else ""
        return stem.with_name(f"{stem.name}{aspect_suffix}{suffix}")

    @property
    def fingerprint(self) -> str:
        """Return a stable identity used for duplicate detection."""
        identity = (
            [f"ep{self.video_info.episode_id}", str(self.video_info.cid)]
            if self.video_info.content_kind == ContentKind.BANGUMI_EPISODE
            else [self.video_info.bvid, str(self.video_info.cid)]
        )
        fingerprint = ":".join(
            [
                *identity,
                str(self.selected_quality.value),
                str(self.selected_video_codec),
                str(self.selected_audio_quality),
                self.output_mode.value,
                self.relative_output_path.as_posix(),
                str(int(self.download_danmaku)),
                str(int(self.download_subtitle)),
                str(int(self.download_all_subtitles)),
                str(int(self.download_cover)),
                str(int(self.download_metadata)),
                self.selected_subtitle_lan,
            ]
        )
        if self.strict_match:
            fingerprint += ":strict"
        if self.output_mode == OutputMode.VIDEO and self.display_aspect_ratio != "original":
            fingerprint += f":aspect={self.display_aspect_ratio}"
        if self.reuse_media_path:
            fingerprint += f":supplement={self.reuse_media_path}"
        return f"{fingerprint}:dir={Path(self.output_dir).expanduser().resolve()}" if self.output_dir else fingerprint

    @property
    def display_title(self) -> str:
        page = next((p for p in self.video_info.pages if p.cid == self.video_info.cid), None)
        if self.video_info.is_multi_part and page:
            return f"{page.page:03d} - {page.part or f'P{page.page}'} · {self.video_info.title}"
        return self.video_info.title


class SubtitleProvenance(BaseModel):
    content_identity: str
    cid: int
    track_id: str
    protocol_version: int = 1
    sha256: str


class DownloadOutcome(BaseModel):
    """User-visible result for the complete media download workflow."""

    video_path: str
    danmaku_path: Optional[str] = None
    subtitle_paths: list[str] = Field(default_factory=list)
    cover_path: Optional[str] = None
    metadata_path: Optional[str] = None
    warnings: list[str] = Field(default_factory=list)
    actual_quality: Optional[int] = None
    actual_video_codec: Optional[int] = None
    actual_audio_quality: Optional[int] = None
    spec_warnings: list[str] = Field(default_factory=list)
    missing_artifacts: list[str] = Field(default_factory=list)
    artifact_warnings: dict[str, list[str]] = Field(default_factory=dict)
    subtitle_languages: dict[str, str] = Field(default_factory=dict)
    subtitle_discovery_languages: Optional[list[str]] = None
    subtitle_discovery_complete: bool = False
    subtitle_provenance: dict[str, SubtitleProvenance] = Field(default_factory=dict)
    subtitle_discovery_identity: str = ""
    subtitle_discovery_version: int = 0
    applied_display_aspect_ratio: Literal["original", "4:3"] = "original"
    actual_display_aspect_ratio: Optional[str] = None
    reused_media: bool = False
    media_verification: dict = Field(default_factory=dict)
    media_signature: Optional[str] = None

    @property
    def result_label(self) -> str:
        if self.missing_artifacts:
            return "媒体已保存 · 附件待补全"
        if self.spec_warnings:
            return "媒体已保存 · 规格回退"
        return "部分完成" if self.warnings else "已复用已有媒体" if self.reused_media else "完成"

    @property
    def is_partial(self) -> bool:
        return bool(self.warnings)


WORKSPACE_NAMES = ("download", "live", "tasks", "settings")
BACKGROUND_REFERENCE = re.compile(r"[a-f0-9]{64}\.png")


class WorkspaceBackgrounds(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    download: str = ""
    live: str = ""
    tasks: str = ""
    settings: str = ""

    @field_validator("*", mode="before")
    @classmethod
    def valid_reference(cls, value):
        return value if isinstance(value, str) and (
            BACKGROUND_REFERENCE.fullmatch(value) or builtin_background(value)
        ) else ""


class BackgroundVisibility(BaseModel):
    """Image visibility in percent; None retains the theme's automatic mask."""

    model_config = ConfigDict(validate_assignment=True)

    light: Optional[int] = None
    dark: Optional[int] = None

    @field_validator("*", mode="before")
    @classmethod
    def valid_visibility(cls, value):
        return value if type(value) is int and 0 <= value <= 100 else None


class WorkspaceBackgroundVisibility(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    download: BackgroundVisibility = Field(default_factory=BackgroundVisibility)
    live: BackgroundVisibility = Field(default_factory=BackgroundVisibility)
    tasks: BackgroundVisibility = Field(default_factory=BackgroundVisibility)
    settings: BackgroundVisibility = Field(default_factory=BackgroundVisibility)

    @field_validator("*", mode="before")
    @classmethod
    def valid_visibility(cls, value):
        return value if isinstance(value, (dict, BackgroundVisibility)) else {}


DEFAULT_GLASS_BLUR = 18
MAX_GLASS_BLUR = 40


class AppearanceSettings(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    theme: str = "star_trail"
    mode: str = "system"
    glass_blur: int = DEFAULT_GLASS_BLUR
    high_readability_glass: bool = True
    backgrounds: WorkspaceBackgrounds = Field(default_factory=WorkspaceBackgrounds)
    background_visibility: WorkspaceBackgroundVisibility = Field(
        default_factory=WorkspaceBackgroundVisibility
    )

    @field_validator("theme", mode="before")
    @classmethod
    def valid_theme(cls, value):
        return value if value in ("star_trail", "bilibili_blue") else "star_trail"

    @field_validator("mode", mode="before")
    @classmethod
    def valid_mode(cls, value):
        return value if value in ("system", "light", "dark") else "system"

    @field_validator("glass_blur", mode="before")
    @classmethod
    def valid_glass_blur(cls, value):
        return value if type(value) is int and 0 <= value <= MAX_GLASS_BLUR else DEFAULT_GLASS_BLUR

    @field_validator("backgrounds", mode="before")
    @classmethod
    def valid_backgrounds(cls, value):
        return value if isinstance(value, (dict, WorkspaceBackgrounds)) else {}

    @field_validator("background_visibility", mode="before")
    @classmethod
    def valid_background_visibility(cls, value):
        return value if isinstance(value, (dict, WorkspaceBackgroundVisibility)) else {}


class AppSettings(BaseModel):
    """Application settings persisted to JSON."""
    model_config = ConfigDict(validate_assignment=True)

    live: LiveSettings = Field(default_factory=LiveSettings)
    appearance: AppearanceSettings = Field(default_factory=AppearanceSettings)

    @field_validator("appearance", mode="before")
    @classmethod
    def valid_appearance(cls, value):
        return value if isinstance(value, (dict, AppearanceSettings)) else {}

    output_dir: str = Field(default_factory=lambda: str(Path.home() / "Downloads" / "bilibili"))
    default_quality: VideoQuality = VideoQuality.Q1080P
    default_video_codec: int = 12  # HEVC
    default_audio_quality: int = 30280  # AAC 192kbps
    default_output_mode: OutputMode = OutputMode.VIDEO
    strict_match: bool = False
    auto_retry_downloads: bool = True
    path_template: str = "{title}{part_suffix}"
    multipart_path_template: str = "{title}/{page_padded} - {part}"
    bangumi_path_template: str = (
        "{series}/{season}/{section}/{episode_number} - {episode}"
    )
    download_danmaku: bool = False
    download_subtitle: bool = False
    download_all_subtitles: bool = False
    download_cover: bool = False
    download_metadata: bool = False
    sessdata: str = ""
    ffmpeg_path: str = ""
    max_concurrent_downloads: int = Field(default=3, ge=1, le=8)
    last_login_at: Optional[str] = None
    copyright_notice_version: int = Field(default=0, ge=0)
    auto_check_updates: bool = True
    clipboard_monitor_enabled: bool = True
    update_channel: UpdateChannel = UpdateChannel.STABLE
    skipped_update_versions: list[str] = Field(default_factory=list)
    windows_close_action: WindowCloseAction = WindowCloseAction.ASK
    library_view_mode: Literal["grid", "list"] = "grid"
    library_sort_mode: Literal["recent", "title", "size"] = "recent"

    @field_validator("library_view_mode", mode="before")
    @classmethod
    def valid_library_view_mode(cls, value):
        return value if value in ("grid", "list") else "grid"

    @field_validator("library_sort_mode", mode="before")
    @classmethod
    def valid_library_sort_mode(cls, value):
        return value if value in ("recent", "title", "size") else "recent"

    @field_validator("windows_close_action", mode="before")
    @classmethod
    def valid_window_close_action(cls, value):
        try:
            return WindowCloseAction(value)
        except (ValueError, TypeError):
            return WindowCloseAction.ASK

    @field_validator("output_dir")
    @classmethod
    def validate_output_dir(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("output_dir cannot be empty")
        return value

    @field_validator("default_video_codec")
    @classmethod
    def validate_video_codec(cls, value: int) -> int:
        if value not in VIDEO_CODEC_MAP:
            raise ValueError("unsupported default_video_codec")
        return value

    @field_validator("default_audio_quality")
    @classmethod
    def validate_audio_quality(cls, value: int) -> int:
        if value not in AUDIO_CODEC_MAP:
            raise ValueError("unsupported default_audio_quality")
        return value

    @model_validator(mode="before")
    @classmethod
    def migrate_multipart_template(cls, value):
        if isinstance(value, dict) and "multipart_path_template" not in value:
            legacy = value.get("path_template", "{title}{part_suffix}")
            if legacy != "{title}{part_suffix}":
                value = {**value, "multipart_path_template": legacy}
        return value

    def template_for(self, info: VideoInfo) -> str:
        if info.episode_id:
            return self.bangumi_path_template
        return self.multipart_path_template if info.is_multi_part else self.path_template

    @field_validator("path_template", "multipart_path_template", "bangumi_path_template")
    @classmethod
    def validate_path_template(cls, value: str) -> str:
        from bilibili_downloader.utils.validators import render_path_template

        value = value.strip()
        if not value:
            raise ValueError("path_template cannot be empty")
        render_path_template(
            value,
            {
                "title": "title",
                "author": "author",
                "bvid": "BV1xx",
                "pubdate": "2026-01-02",
                "pubtime": "00-05-06",
                "page": "1",
                "page_padded": "001",
                "part": "part",
                "part_suffix": "_part",
                "collection": "collection",
                "series": "series",
                "season": "season",
                "section": "section",
                "episode": "episode",
                "episode_number": "01",
                "quality": "1080P",
                "codec": "HEVC",
            },
        )
        return value
