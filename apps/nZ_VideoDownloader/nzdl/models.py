"""Các kiểu dữ liệu cốt lõi cho nZ VideoDownloader."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional


class Platform(str, Enum):
    DOUYIN = "douyin"
    TIKTOK = "tiktok"
    YOUTUBE = "youtube"
    BILIBILI = "bilibili"
    OTHER = "other"


class MediaType(str, Enum):
    VIDEO = "video"
    SLIDES = "slides"
    AUDIO = "audio"


class DownloadFormat(str, Enum):
    MP4 = "mp4"
    MP3 = "mp3"
    BOTH = "both"
    SLIDES = "slides"


class QualityPreset(str, Enum):
    BEST = "best"
    P1080 = "1080p"
    P720 = "720p"


class CookieMode(str, Enum):
    AUTO = "auto"          # Thử không cookie -> tự lấy từ trình duyệt khi cần
    BROWSER = "browser"    # Luôn dùng trình duyệt chỉ định
    MANUAL = "manual"      # Dùng cookie dán tay / file Netscape
    OFF = "off"            # Không dùng cookie


class TaskStatus(str, Enum):
    QUEUED = "queued"
    RESOLVING = "resolving"
    DOWNLOADING = "downloading"
    CONVERTING = "converting"
    DONE = "done"
    NEED_COOKIE = "need_cookie"
    ERROR = "error"
    CANCELLED = "cancelled"


@dataclass
class ParsedLink:
    raw_url: str
    platform: Platform
    item_id: Optional[str] = None
    is_short: bool = False


@dataclass
class MediaInfo:
    platform: Platform
    item_id: str
    title: str
    author: str = ""
    media_type: MediaType = MediaType.VIDEO
    duration_sec: float = 0.0
    cover_url: str = ""
    video_url: str = ""
    video_urls: list[str] = field(default_factory=list)
    audio_url: str = ""
    image_urls: list[str] = field(default_factory=list)
    source_url: str = ""
    width: int = 0
    height: int = 0
    extractor: str = ""
    used_cookie: str = ""
    headers: dict[str, str] = field(default_factory=dict)


@dataclass
class DownloadTask:
    task_id: str
    url: str
    platform: Platform = Platform.OTHER
    fmt: DownloadFormat = DownloadFormat.MP4
    quality: QualityPreset = QualityPreset.BEST
    mp3_bitrate: str = "320k"
    output_dir: str = ""
    custom_name: str = ""
    seq_index: int = 1
    status: TaskStatus = TaskStatus.QUEUED
    progress: float = 0.0
    status_text: str = "Đang chờ..."
    title: str = ""
    author: str = ""
    cover_url: str = ""
    media_type: MediaType = MediaType.VIDEO
    output_paths: list[str] = field(default_factory=list)
    error_message: str = ""
    used_cookie: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    info: Optional[MediaInfo] = None


@dataclass
class CookieState:
    source: str = ""            # "", "auto:edge", "manual", "file"
    browser: str = ""           # "edge", "chrome", "brave", "firefox"
    cookie_header: str = ""     # "k=v; k2=v2"
    cookie_file: str = ""       # Đường dẫn file cookies.txt (Netscape)
    cookie_count: int = 0
    valid: bool = False
    message: str = "Chưa sử dụng cookie"


class CookieRequiredError(RuntimeError):
    """Douyin hoặc nền tảng yêu cầu cookie/xác minh để tiếp tục."""

    def __init__(self, message: str, needs_manual_verify: bool = False):
        super().__init__(message)
        self.needs_manual_verify = needs_manual_verify
