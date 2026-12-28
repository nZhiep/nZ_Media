"""Bộ trích xuất Douyin không logo (Video, Bộ ảnh Slide, Nhạc gốc) với cơ chế tự động Cookie 3 tầng."""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Optional
from urllib.parse import urlparse

import httpx

from .cookie_manager import CookieManager
from .models import (
    CookieMode,
    CookieRequiredError,
    MediaInfo,
    MediaType,
    Platform,
    QualityPreset,
)
from .url_parser import extract_douyin_id

MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1"
)
DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

_ROUTER_DATA_RE = re.compile(
    r"window\._ROUTER_DATA\s*=\s*(\{.*?\})\s*</script>",
    re.DOTALL,
)
_RENDER_DATA_RE = re.compile(
    r'<script[^>]+id="RENDER_DATA"[^>]*>(.*?)</script>',
    re.DOTALL,
)


def _strip_watermark(url: str) -> str:
    """Chuyển endpoint phát có logo (playwm) sang luồng gốc không logo (play)."""
    if not url:
        return ""
    return url.replace("/playwm/", "/play/").replace("playwm", "play")


def _find_aweme_item(obj: Any) -> Optional[dict[str, Any]]:
    """Duyệt đệ quy tìm đối tượng aweme item (có aweme_id + video hoặc images)."""
    if isinstance(obj, dict):
        if "item_list" in obj and isinstance(obj["item_list"], list) and obj["item_list"]:
            first = obj["item_list"][0]
            if isinstance(first, dict):
                return first
        if "aweme_detail" in obj and isinstance(obj["aweme_detail"], dict):
            return obj["aweme_detail"]
        if "aweme_id" in obj and ("video" in obj or "images" in obj):
            return obj
        for v in obj.values():
            found = _find_aweme_item(v)
            if found:
                return found
    elif isinstance(obj, list):
        for elem in obj:
            found = _find_aweme_item(elem)
            if found:
                return found
    return None


def _pick_video_urls(video_obj: dict[str, Any], quality: QualityPreset) -> tuple[list[str], int, int]:
    """Chọn danh sách URL video không logo theo chất lượng ưu tiên."""
    candidates: list[tuple[int, int, int, list[str]]] = []

    bit_rates = video_obj.get("bit_rate") or []
    if isinstance(bit_rates, list):
        for br in bit_rates:
            if not isinstance(br, dict):
                continue
            play_addr = br.get("play_addr") or {}
            urls = [_strip_watermark(u) for u in (play_addr.get("url_list") or []) if u]
            if not urls:
                continue
            w = int(play_addr.get("width") or 0)
            h = int(play_addr.get("height") or 0)
            bitrate = int(br.get("bit_rate") or 0)
            candidates.append((max(w, h), bitrate, w, urls))

    # Luồng mặc định play_addr
    play_addr = video_obj.get("play_addr") or {}
    default_urls = [_strip_watermark(u) for u in (play_addr.get("url_list") or []) if u]
    dw = int(play_addr.get("width") or video_obj.get("width") or 0)
    dh = int(play_addr.get("height") or video_obj.get("height") or 0)
    if default_urls:
        candidates.append((max(dw, dh), 0, dw, default_urls))

    if not candidates:
        return [], dw, dh

    if quality == QualityPreset.P720:
        under = [c for c in candidates if 0 < c[0] <= 1280]
        chosen = sorted(under or candidates, key=lambda c: (c[0], c[1]), reverse=True)[0]
    elif quality == QualityPreset.P1080:
        under = [c for c in candidates if 0 < c[0] <= 1920]
        chosen = sorted(under or candidates, key=lambda c: (c[0], c[1]), reverse=True)[0]
    else:
        chosen = sorted(candidates, key=lambda c: (c[0], c[1]), reverse=True)[0]

    # Gộp tất cả URL dự phòng không trùng
    ordered_urls: list[str] = []
    for u in chosen[3] + default_urls:
        if u and u not in ordered_urls:
            ordered_urls.append(u)
    return ordered_urls, dw or chosen[2], dh


def _item_to_media_info(
    item: dict[str, Any],
    source_url: str,
    quality: QualityPreset,
    used_cookie: str = "",
) -> MediaInfo:
    aweme_id = str(item.get("aweme_id") or "")
    desc = str(item.get("desc") or "").strip()
    author_obj = item.get("author") or {}
    author = str(author_obj.get("nickname") or "").strip()

    # Ảnh bìa
    cover_url = ""
    video_obj = item.get("video") or {}
    for cover_key in ("origin_cover", "cover", "dynamic_cover"):
        c_list = (video_obj.get(cover_key) or {}).get("url_list") or []
        if c_list:
            cover_url = str(c_list[0])
            break

    # Nhạc gốc
    audio_url = ""
    music_obj = item.get("music") or {}
    m_list = (music_obj.get("play_url") or {}).get("url_list") or []
    if m_list:
        audio_url = str(m_list[0])

    # Kiểm tra bài đăng bộ ảnh (Slides/Note)
    images = item.get("images") or []
    image_urls: list[str] = []
    if isinstance(images, list) and images:
        for img in images:
            if not isinstance(img, dict):
                continue
            u_list = img.get("url_list") or []
            if u_list:
                # Ưu tiên ảnh jpg/jpeg nếu có, ngược lại lấy phần tử đầu
                jpgs = [u for u in u_list if ".jpeg" in u.lower() or ".jpg" in u.lower()]
                image_urls.append(str(jpgs[0] if jpgs else u_list[0]))
        if not cover_url and image_urls:
            cover_url = image_urls[0]

    video_urls, w, h = _pick_video_urls(video_obj, quality)
    duration_ms = float(video_obj.get("duration") or item.get("duration") or 0)
    duration_sec = duration_ms / 1000.0 if duration_ms > 1000 else duration_ms

    media_type = MediaType.SLIDES if (image_urls and not video_urls) else MediaType.VIDEO

    return MediaInfo(
        platform=Platform.DOUYIN,
        item_id=aweme_id,
        title=desc or f"douyin_{aweme_id}",
        author=author,
        media_type=media_type,
        duration_sec=duration_sec,
        cover_url=cover_url,
        video_url=video_urls[0] if video_urls else "",
        video_urls=video_urls,
        audio_url=audio_url,
        image_urls=image_urls,
        source_url=source_url,
        width=w,
        height=h,
        extractor="douyin_native",
        used_cookie=used_cookie,
        headers={
            "User-Agent": MOBILE_UA,
            "Referer": "https://www.douyin.com/",
        },
    )


def _parse_html_for_item(html: str) -> Optional[dict[str, Any]]:
    m = _ROUTER_DATA_RE.search(html)
    if m:
        try:
            data = json.loads(m.group(1))
            item = _find_aweme_item(data)
            if item:
                return item
        except Exception:
            pass

    m2 = _RENDER_DATA_RE.search(html)
    if m2:
        try:
            from urllib.parse import unquote
            raw = unquote(m2.group(1).strip())
            data = json.loads(raw)
            item = _find_aweme_item(data)
            if item:
                return item
        except Exception:
            pass
    return None


class DouyinExtractor:
    """Trích xuất thông tin Douyin không logo với fallback Cookie tự động."""

    def __init__(self, cookie_manager: CookieManager, timeout: float = 20.0):
        self.cookie_manager = cookie_manager
        self.timeout = timeout

    def _resolve_aweme_id(self, url: str, cookie_header: str = "") -> tuple[str, str, bool]:
        """Theo dõi redirect để lấy (aweme_id, final_url, is_note)."""
        direct_id = extract_douyin_id(url)
        if direct_id:
            return direct_id, url, ("/note/" in url or "/slides/" in url)

        headers = {"User-Agent": MOBILE_UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
        if cookie_header:
            headers["Cookie"] = cookie_header

        with httpx.Client(follow_redirects=True, timeout=self.timeout, headers=headers) as client:
            resp = client.get(url)
            final_url = str(resp.url)
            item_id = extract_douyin_id(final_url)
            if item_id:
                return item_id, final_url, ("/note/" in final_url or "/slides/" in final_url)
            # Đôi khi aweme_id nằm ngay trong HTML trả về
            item = _parse_html_for_item(resp.text)
            if item and item.get("aweme_id"):
                return str(item["aweme_id"]), final_url, bool(item.get("images"))
        raise RuntimeError(f"Không tìm thấy ID video Douyin từ liên kết: {url}")

    def _fetch_share_page(
        self,
        aweme_id: str,
        is_note: bool = False,
        cookie_header: str = "",
    ) -> Optional[dict[str, Any]]:
        kind = "note" if is_note else "video"
        urls = [
            f"https://www.iesdouyin.com/share/{kind}/{aweme_id}/",
            f"https://m.douyin.com/share/{kind}/{aweme_id}",
        ]
        headers = {
            "User-Agent": MOBILE_UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": "https://www.douyin.com/",
        }
        if cookie_header:
            headers["Cookie"] = cookie_header

        with httpx.Client(follow_redirects=True, timeout=self.timeout, headers=headers) as client:
            for share_url in urls:
                try:
                    resp = client.get(share_url)
                    if resp.status_code != 200:
                        continue
                    item = _parse_html_for_item(resp.text)
                    if item:
                        return item
                except Exception:
                    continue
        return None

    def extract(
        self,
        url: str,
        quality: QualityPreset = QualityPreset.BEST,
        status_cb: Optional[Callable[[str], None]] = None,
    ) -> MediaInfo:
        def _notify(msg: str) -> None:
            if status_cb:
                status_cb(msg)

        mode = CookieMode(self.cookie_manager.config.cookie_mode)

        # Tầng 1: Nếu chế độ là AUTO hoặc OFF -> thử không cần cookie trước
        if mode in (CookieMode.AUTO, CookieMode.OFF):
            _notify("Đang phân tích link Douyin (không cần Cookie)...")
            try:
                aweme_id, final_url, is_note = self._resolve_aweme_id(url)
                item = self._fetch_share_page(aweme_id, is_note=is_note)
                if item:
                    info = _item_to_media_info(item, final_url, quality, used_cookie="")
                    if info.video_urls or info.image_urls:
                        return info
            except Exception:
                pass

        if mode == CookieMode.OFF:
            raise CookieRequiredError(
                "Douyin yêu cầu Cookie để tải video này (hiện chế độ Cookie đang tắt).",
                needs_manual_verify=True,
            )

        # Tầng 2: Tự động lấy Cookie từ trình duyệt (hoặc dùng cookie thủ công)
        _notify("Douyin yêu cầu phiên truy cập — đang tự động lấy Cookie...")
        cookie_state = self.cookie_manager.ensure_auto_cookie(force_refresh=False)
        if not cookie_state.valid:
            # Thử quét mới trình duyệt một lần nữa
            cookie_state = self.cookie_manager.ensure_auto_cookie(force_refresh=True)

        if cookie_state.valid and cookie_state.cookie_header:
            _notify(f"Đang phân tích lại bằng Cookie ({cookie_state.message})...")
            try:
                aweme_id, final_url, is_note = self._resolve_aweme_id(url, cookie_header=cookie_state.cookie_header)
                item = self._fetch_share_page(aweme_id, is_note=is_note, cookie_header=cookie_state.cookie_header)
                if item:
                    info = _item_to_media_info(
                        item,
                        final_url,
                        quality,
                        used_cookie=cookie_state.source or "cookie",
                    )
                    if info.video_urls or info.image_urls:
                        return info
            except Exception:
                pass

        # Tầng 2b: Fallback sang yt-dlp kèm Cookie tự động
        _notify("Đang thử phương án dự phòng (yt-dlp + Cookie)...")
        from .ytdlp_extractor import YtDlpExtractor

        yt = YtDlpExtractor(self.cookie_manager)
        try:
            info = yt.extract(url, quality=quality, platform_hint=Platform.DOUYIN)
            if info.video_urls or info.image_urls:
                return info
        except CookieRequiredError:
            raise
        except Exception as exc:
            err_lower = str(exc).lower()
            if any(k in err_lower for k in ("cookie", "login", "captcha", "verify", "fresh", "403")):
                raise CookieRequiredError(
                    f"Douyin yêu cầu đăng nhập hoặc xác minh trên trình duyệt. ({cookie_state.message})",
                    needs_manual_verify=True,
                ) from exc
            raise CookieRequiredError(
                f"Không thể trích xuất video Douyin — hãy mở Douyin trên trình duyệt để cập nhật Cookie rồi thử lại. Chi tiết: {exc}",
                needs_manual_verify=True,
            ) from exc

        # Tầng 3: Yêu cầu người dùng đăng nhập / xác minh thủ công
        raise CookieRequiredError(
            "Không thể lấy luồng video không logo. Vui lòng mở Douyin trên trình duyệt (Edge/Chrome), đăng nhập hoặc hoàn tất xác minh rồi bấm Đồng bộ Cookie.",
            needs_manual_verify=True,
        )
