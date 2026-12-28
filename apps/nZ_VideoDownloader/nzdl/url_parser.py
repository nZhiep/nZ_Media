"""Tách link từ văn bản chia sẻ Douyin/đa nền tảng và chuẩn hóa tên file Windows."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

from .models import ParsedLink, Platform

_URL_RE = re.compile(r"https?://[^\s<>\"'\]\)\}，。！？、]+", re.IGNORECASE)
_DOUYIN_ID_PATTERNS = [
    re.compile(r"/(?:video|note|slides)/(\d{10,25})"),
    re.compile(r"/share/(?:video|note|slides)/(\d{10,25})"),
]
_INVALID_WIN_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_WIN_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def detect_platform(url: str) -> Platform:
    host = (urlparse(url).hostname or "").lower()
    if any(d in host for d in ("douyin.com", "iesdouyin.com")):
        return Platform.DOUYIN
    if "tiktok.com" in host:
        return Platform.TIKTOK
    if any(d in host for d in ("youtube.com", "youtu.be")):
        return Platform.YOUTUBE
    if any(d in host for d in ("bilibili.com", "b23.tv")):
        return Platform.BILIBILI
    return Platform.OTHER


def extract_douyin_id(url: str) -> str | None:
    parsed = urlparse(url)
    for pat in _DOUYIN_ID_PATTERNS:
        m = pat.search(parsed.path)
        if m:
            return m.group(1)
    qs = parse_qs(parsed.query)
    for key in ("modal_id", "aweme_id", "item_ids"):
        vals = qs.get(key)
        if vals and vals[0].isdigit():
            return vals[0]
    return None


def parse_single_url(url: str) -> ParsedLink:
    clean = url.strip().rstrip(".,;:!?)】」》")
    platform = detect_platform(clean)
    host = (urlparse(clean).hostname or "").lower()
    item_id = extract_douyin_id(clean) if platform == Platform.DOUYIN else None
    is_short = host in {"v.douyin.com", "vt.tiktok.com", "vm.tiktok.com", "b23.tv", "youtu.be"}
    return ParsedLink(raw_url=clean, platform=platform, item_id=item_id, is_short=is_short)


def extract_links_from_text(text: str) -> list[ParsedLink]:
    """Trích xuất tất cả URL hợp lệ từ đoạn text dán vào (hỗ trợ text share Douyin & nhiều dòng)."""
    if not text:
        return []
    seen: set[str] = set()
    results: list[ParsedLink] = []
    for match in _URL_RE.finditer(text):
        raw = match.group(0).strip().rstrip(".,;:!?)】」》")
        if not raw or raw in seen:
            continue
        seen.add(raw)
        results.append(parse_single_url(raw))
    return results


def sanitize_filename(name: str, max_len: int = 90, fallback: str = "video") -> str:
    """Làm sạch tên file an toàn trên Windows."""
    if not name:
        return fallback
    cleaned = _INVALID_WIN_CHARS.sub(" ", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned:
        return fallback
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(" .")
    if cleaned.upper() in _RESERVED_WIN_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned or fallback
