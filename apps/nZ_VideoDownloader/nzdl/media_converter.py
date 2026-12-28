"""Tải luồng HTTP có tiến trình, chuyển đổi MP3 qua FFmpeg và nhúng metadata ID3."""

from __future__ import annotations

import re
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import httpx

from .config import find_ffmpeg_executable
from .models import MediaInfo
from .url_parser import sanitize_filename

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1"
    ),
    "Referer": "https://www.douyin.com/",
}


def unique_path(path: Path) -> Path:
    """Tránh ghi đè file đã tồn tại bằng cách thêm hậu tố (1), (2)..."""
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    parent = path.parent
    idx = 1
    while True:
        cand = parent / f"{stem} ({idx}){suffix}"
        if not cand.exists():
            return cand
        idx += 1


_VAR_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")
_MEDIA_EXT_RE = re.compile(r"\.(mp4|mp3|mov|mkv|webm|m4a|wav)$", re.IGNORECASE)


def build_base_name(
    info: MediaInfo,
    template: str = "{author}_{title}",
    custom_name: str = "",
    seq_index: int = 1,
    now: Optional[datetime] = None,
) -> str:
    """Tạo tên tệp (không gồm phần mở rộng) từ tên tùy chỉnh hoặc mẫu đặt tên."""
    dt = now or datetime.now()
    author = sanitize_filename(info.author, max_len=30, fallback="")
    title = sanitize_filename(info.title, max_len=65, fallback=info.item_id or "video")
    item_id = sanitize_filename(info.item_id, max_len=30, fallback="")
    platform = sanitize_filename(info.platform.value, max_len=20, fallback="video")

    values = {
        "author": author,
        "title": title,
        "id": item_id,
        "platform": platform,
        "date": dt.strftime("%Y%m%d"),
        "time": dt.strftime("%H%M%S"),
        "n": f"{max(1, seq_index):02d}",
        "index": str(max(1, seq_index)),
    }

    pattern = (custom_name or "").strip() or (template or "").strip() or "{author}_{title}"
    pattern = _MEDIA_EXT_RE.sub("", pattern)

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1).lower()
        return values.get(key, match.group(0))

    raw = _VAR_RE.sub(_replace, pattern)
    # Dọn dấu nối thừa khi 1 biến rỗng (vd: "{author}_{title}" khi author trống -> "_Tiêu đề")
    raw = re.sub(r"[\s_-]{2,}", "_", raw).strip(" _-")
    return sanitize_filename(raw, max_len=95, fallback=info.item_id or "video")


def download_stream_with_fallback(
    urls: list[str],
    dest_path: Path,
    headers: Optional[dict[str, str]] = None,
    cookie_header: str = "",
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    timeout: float = 30.0,
) -> Path:
    """Tải file từ danh sách URL (có dự phòng) và báo tiến trình 0..100."""
    req_headers = dict(DEFAULT_HEADERS)
    if headers:
        req_headers.update(headers)
    if cookie_header:
        req_headers["Cookie"] = cookie_header

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_suffix(dest_path.suffix + ".part")
    last_error: Optional[Exception] = None

    for url in urls:
        if not url:
            continue
        try:
            with httpx.Client(follow_redirects=True, timeout=timeout, headers=req_headers) as client:
                with client.stream("GET", url) as resp:
                    resp.raise_for_status()
                    total = int(resp.headers.get("content-length") or 0)
                    downloaded = 0
                    with open(tmp_path, "wb") as f:
                        for chunk in resp.iter_bytes(chunk_size=65536):
                            if cancel_check and cancel_check():
                                raise InterruptedError("Người dùng đã hủy tác vụ.")
                            if not chunk:
                                continue
                            f.write(chunk)
                            downloaded += len(chunk)
                            if progress_cb:
                                if total > 0:
                                    pct = min(99.0, downloaded * 100.0 / total)
                                    mb_done = downloaded / (1024 * 1024)
                                    mb_tot = total / (1024 * 1024)
                                    progress_cb(pct, f"Đang tải {mb_done:.1f}/{mb_tot:.1f} MB ({pct:.0f}%)")
                                else:
                                    mb_done = downloaded / (1024 * 1024)
                                    progress_cb(50.0, f"Đang tải {mb_done:.1f} MB...")
            if tmp_path.exists() and tmp_path.stat().st_size > 1024:
                tmp_path.replace(dest_path)
                return dest_path
        except InterruptedError:
            tmp_path.unlink(missing_ok=True)
            raise
        except Exception as exc:
            tmp_path.unlink(missing_ok=True)
            last_error = exc
            continue

    raise RuntimeError(f"Tải luồng thất bại sau khi thử {len(urls)} đường dẫn: {last_error}")


def convert_to_mp3(
    input_path: Path,
    output_mp3: Path,
    bitrate: str = "320k",
) -> Path:
    """Chuyển video/audio sang MP3 chất lượng cao bằng FFmpeg từ media-kit."""
    ffmpeg = find_ffmpeg_executable()
    if not ffmpeg:
        raise RuntimeError(
            "Không tìm thấy FFmpeg. Hãy đảm bảo gói `media-kit` của nZ System đã được cài đặt."
        )

    output_mp3.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(input_path),
        "-vn",
        "-acodec",
        "libmp3lame",
        "-b:a",
        bitrate,
        "-ar",
        "44100",
        str(output_mp3),
    ]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=creationflags,
    )
    if proc.returncode != 0 or not output_mp3.exists():
        err_tail = proc.stderr.decode("utf-8", errors="ignore")[-300:]
        raise RuntimeError(f"FFmpeg chuyển MP3 thất bại: {err_tail}")
    return output_mp3


def embed_mp3_metadata(
    mp3_path: Path,
    title: str,
    author: str = "",
    cover_url: str = "",
    save_cover: bool = True,
) -> None:
    """Gắn thẻ ID3 (tiêu đề, tác giả, ảnh bìa) vào file MP3 bằng mutagen."""
    try:
        from mutagen.id3 import APIC, ID3, TIT2, TPE1, error as ID3Error
    except Exception:
        return

    try:
        try:
            tags = ID3(str(mp3_path))
        except ID3Error:
            tags = ID3()

        if title:
            tags.delall("TIT2")
            tags.add(TIT2(encoding=3, text=title))
        if author:
            tags.delall("TPE1")
            tags.add(TPE1(encoding=3, text=author))

        if save_cover and cover_url:
            try:
                with httpx.Client(follow_redirects=True, timeout=10.0, headers=DEFAULT_HEADERS) as client:
                    r = client.get(cover_url)
                    if r.status_code == 200 and len(r.content) > 512:
                        mime = r.headers.get("content-type", "image/jpeg").split(";")[0].strip()
                        if mime not in ("image/jpeg", "image/png", "image/webp"):
                            mime = "image/jpeg"
                        tags.delall("APIC")
                        tags.add(
                            APIC(
                                encoding=3,
                                mime=mime,
                                type=3,
                                desc="Cover",
                                data=r.content,
                            )
                        )
            except Exception:
                pass

        tags.save(str(mp3_path))
    except Exception:
        pass
