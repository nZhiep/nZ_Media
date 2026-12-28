"""Bộ trích xuất & tải đa nền tảng dùng yt-dlp (TikTok, YouTube, Bilibili, fallback Douyin)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

from .config import find_ffmpeg_executable
from .cookie_manager import CookieManager
from .models import (
    CookieMode,
    CookieRequiredError,
    DownloadFormat,
    MediaInfo,
    MediaType,
    Platform,
    QualityPreset,
)
from .url_parser import detect_platform


def _build_format_selector(fmt: DownloadFormat, quality: QualityPreset) -> str:
    if fmt == DownloadFormat.MP3:
        return "bestaudio/best"
    if quality == QualityPreset.P720:
        return "bestvideo[height<=720]+bestaudio/best[height<=720]/best"
    if quality == QualityPreset.P1080:
        return "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best"
    return "bestvideo+bestaudio/best"


class YtDlpExtractor:
    """Wrapper gọn gàng quanh yt-dlp tích hợp CookieManager."""

    def __init__(self, cookie_manager: CookieManager):
        self.cookie_manager = cookie_manager

    def _base_opts(self, use_cookie: bool = True) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "socket_timeout": 20,
            "retries": 3,
        }
        ffmpeg_exe = find_ffmpeg_executable()
        if ffmpeg_exe:
            opts["ffmpeg_location"] = str(Path(ffmpeg_exe).parent)
        if use_cookie:
            opts.update(self.cookie_manager.get_ytdlp_cookie_options())
        return opts

    def extract(
        self,
        url: str,
        quality: QualityPreset = QualityPreset.BEST,
        platform_hint: Optional[Platform] = None,
    ) -> MediaInfo:
        import yt_dlp

        platform = platform_hint or detect_platform(url)
        opts = self._base_opts(use_cookie=True)
        opts["skip_download"] = True

        with yt_dlp.YoutubeDL(opts) as ydl:
            data = ydl.extract_info(url, download=False)

        if not isinstance(data, dict):
            raise RuntimeError("yt-dlp không trả về thông tin hợp lệ.")

        if "entries" in data and data["entries"]:
            data = data["entries"][0]

        video_url = str(data.get("url") or "")
        video_urls: list[str] = []
        formats = data.get("formats") or []
        if isinstance(formats, list) and formats:
            # Ưu tiên luồng MP4 không watermark (tránh playwm nếu là Douyin)
            candidates = []
            for f in formats:
                u = str(f.get("url") or "")
                if not u:
                    continue
                if platform == Platform.DOUYIN and "playwm" in u:
                    continue
                ext = str(f.get("ext") or "")
                h = int(f.get("height") or 0)
                tbr = float(f.get("tbr") or 0)
                has_av = (f.get("vcodec") not in (None, "none")) and (f.get("acodec") not in (None, "none"))
                candidates.append((1 if has_av else 0, 1 if ext == "mp4" else 0, h, tbr, u))
            candidates.sort(reverse=True)
            video_urls = [c[4] for c in candidates[:4]]
            if not video_url and video_urls:
                video_url = video_urls[0]

        if video_url and video_url not in video_urls:
            video_urls.insert(0, video_url)

        return MediaInfo(
            platform=platform,
            item_id=str(data.get("id") or ""),
            title=str(data.get("title") or data.get("description") or "video"),
            author=str(data.get("uploader") or data.get("channel") or data.get("creator") or ""),
            media_type=MediaType.VIDEO,
            duration_sec=float(data.get("duration") or 0.0),
            cover_url=str(data.get("thumbnail") or ""),
            video_url=video_urls[0] if video_urls else "",
            video_urls=video_urls,
            source_url=str(data.get("webpage_url") or url),
            width=int(data.get("width") or 0),
            height=int(data.get("height") or 0),
            extractor="yt_dlp",
            used_cookie=self.cookie_manager.state.source if self.cookie_manager.state.valid else "",
            headers=dict(data.get("http_headers") or {}),
        )

    def download_direct(
        self,
        url: str,
        output_template: str,
        fmt: DownloadFormat,
        quality: QualityPreset,
        mp3_bitrate: str = "320k",
        progress_cb: Optional[Callable[[float, str], None]] = None,
    ) -> list[str]:
        """Tải trực tiếp bằng yt-dlp (dùng cho YouTube/TikTok/Bilibili hoặc khi cần mux video+audio)."""
        import yt_dlp

        downloaded_files: list[str] = []

        def _hook(d: dict[str, Any]) -> None:
            status = d.get("status")
            if status == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                done = d.get("downloaded_bytes") or 0
                pct = (done / total * 100.0) if total > 0 else 0.0
                if progress_cb:
                    progress_cb(min(pct, 99.0), f"Đang tải... {pct:.0f}%")
            elif status == "finished":
                fn = d.get("filename")
                if fn:
                    downloaded_files.append(str(fn))
                if progress_cb:
                    progress_cb(99.0, "Đang xử lý hoàn tất...")

        opts = self._base_opts(use_cookie=True)
        opts.update(
            {
                "outtmpl": output_template,
                "format": _build_format_selector(fmt, quality),
                "progress_hooks": [_hook],
                "merge_output_format": "mp4",
            }
        )

        if fmt == DownloadFormat.MP3:
            bitrate_num = mp3_bitrate.lower().replace("k", "").strip() or "320"
            opts["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": bitrate_num,
                }
            ]

        mode = CookieMode(self.cookie_manager.config.cookie_mode)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
                if isinstance(info, dict):
                    req = info.get("requested_downloads") or []
                    for item in req:
                        fp = item.get("filepath")
                        if fp and str(fp) not in downloaded_files:
                            downloaded_files.append(str(fp))
                    if not downloaded_files:
                        guessed = ydl.prepare_filename(info)
                        if fmt == DownloadFormat.MP3:
                            guessed = str(Path(guessed).with_suffix(".mp3"))
                        if Path(guessed).exists():
                            downloaded_files.append(guessed)
        except Exception as exc:
            err = str(exc).lower()
            if mode == CookieMode.AUTO and any(k in err for k in ("cookie", "login", "sign in", "403")):
                st = self.cookie_manager.ensure_auto_cookie(force_refresh=True)
                if st.valid:
                    return self.download_direct(url, output_template, fmt, quality, mp3_bitrate, progress_cb)
                raise CookieRequiredError(
                    f"Nền tảng yêu cầu Cookie/đăng nhập: {exc}", needs_manual_verify=True
                ) from exc
            raise

        # Lọc các file thực sự tồn tại trên đĩa
        existing = [p for p in downloaded_files if Path(p).exists()]
        return existing or downloaded_files
