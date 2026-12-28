"""Cấu hình bền vững & quản lý đường dẫn dữ liệu cho nZ VideoDownloader."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .models import CookieMode, DownloadFormat, QualityPreset


def app_root() -> Path:
    """Thư mục gốc chứa app.py (sources\\nZ_VideoDownloader hoặc apps\\video_downloader)."""
    return Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    """Thư mục lưu cấu hình, lịch sử, cookie nội bộ của app."""
    d = app_root() / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_output_dir() -> Path:
    """Thư mục lưu file tải về mặc định."""
    d = app_root() / "output"
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass
class AppConfig:
    output_dir: str = ""
    default_format: str = DownloadFormat.MP4.value
    default_quality: str = QualityPreset.BEST.value
    mp3_bitrate: str = "320k"
    max_concurrent: int = 2
    cookie_mode: str = CookieMode.AUTO.value
    preferred_browser: str = "edge"
    browser_fallback_order: list[str] = field(
        default_factory=lambda: ["edge", "chrome", "brave", "firefox"]
    )
    save_cover_in_mp3: bool = True
    filename_template: str = "{author}_{title}"
    ask_filename_before_download: bool = False
    auto_paste_clipboard: bool = False

    def resolved_output_dir(self) -> Path:
        if self.output_dir and self.output_dir.strip():
            p = Path(self.output_dir).expanduser()
            p.mkdir(parents=True, exist_ok=True)
            return p
        return default_output_dir()


def config_path() -> Path:
    return data_dir() / "settings.json"


def history_path() -> Path:
    return data_dir() / "history.json"


def manual_cookie_path() -> Path:
    return data_dir() / "douyin_cookie.txt"


def cached_netscape_cookie_path() -> Path:
    return data_dir() / "douyin_cookies_netscape.txt"


def load_config() -> AppConfig:
    p = config_path()
    if not p.exists():
        cfg = AppConfig(output_dir=str(default_output_dir()))
        save_config(cfg)
        return cfg
    try:
        raw: dict[str, Any] = json.loads(p.read_text(encoding="utf-8"))
        valid_fields = {f for f in AppConfig.__dataclass_fields__}
        filtered = {k: v for k, v in raw.items() if k in valid_fields}
        cfg = AppConfig(**filtered)
        if not cfg.output_dir:
            cfg.output_dir = str(default_output_dir())
        return cfg
    except Exception:
        return AppConfig(output_dir=str(default_output_dir()))


def save_config(cfg: AppConfig) -> None:
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(asdict(cfg), ensure_ascii=False, indent=2), encoding="utf-8")


def load_history(limit: int = 200) -> list[dict[str, Any]]:
    p = history_path()
    if not p.exists():
        return []
    try:
        items = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(items, list):
            return items[:limit]
    except Exception:
        pass
    return []


def append_history(entry: dict[str, Any], limit: int = 200) -> None:
    items = load_history(limit=limit)
    items.insert(0, entry)
    items = items[:limit]
    p = history_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def find_ffmpeg_executable() -> str:
    """Tìm ffmpeg từ imageio-ffmpeg (môi trường nZ_Media) hoặc PATH hệ thống."""
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.exists(exe):
            return exe
    except Exception:
        pass
    import shutil
    found = shutil.which("ffmpeg")
    if found:
        return found
    return ""
