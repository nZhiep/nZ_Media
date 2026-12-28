"""Nhận diện chữ trên ảnh truyện tranh (OCR) 100% local với bộ nhớ đệm thông minh."""
from __future__ import annotations

import os
import asyncio
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PIL import Image

from .config import app_root_dir, cache_root_dir

OcrProgressCb = Optional[Callable[[int, int, str], None]]

# Loại bỏ các từ tượng thanh hiệu ứng (SFX) phổ biến trên tranh để không làm nhiễu khớp thoại
_SFX_PATTERNS = re.compile(
    r"^(ào\s*ào|rào\s*rào|rão\s*rão|rio\s*rio|cộc\s*cộc|ầm\s*ầm|đùng|bốp|chát|xoẹt|vút|keng|grừ+|meo+|hộc\s*hộc|tít\s*tít)[\s\.\!\?…]*$",
    re.IGNORECASE,
)

_rapid_engine = None


@dataclass
class ImageOcrResult:
    path: str
    display_text: str      # Văn bản hiển thị đẹp cho bảng Timeline
    match_text: str        # Văn bản gộp tối ưu cho đối sánh kịch bản
    has_text: bool
    line_count: int


def _clean_ocr_lines(raw_text: str) -> list[str]:
    lines: list[str] = []
    for ln in raw_text.splitlines():
        s = re.sub(r"\s+", " ", ln).strip()
        if len(s) < 2:
            continue
        if _SFX_PATTERNS.match(s):
            continue
        # Bỏ các chuỗi rác chỉ toàn ký tự lặp như "iiiij!liii"
        alnum = [c for c in s if c.isalnum()]
        if len(alnum) < 2:
            continue
        if len(set(c.lower() for c in alnum)) <= 2 and len(alnum) >= 5:
            continue
        lines.append(s)
    return lines


def _resize_for_ocr(img: Image.Image, max_side: int = 1350) -> Image.Image:
    w, h = img.size
    if max(w, h) <= max_side:
        return img.convert("RGB")
    scale = max_side / float(max(w, h))
    nw, nh = max(32, int(w * scale)), max(32, int(h * scale))
    return img.convert("RGB").resize((nw, nh), Image.Resampling.BILINEAR)


def _run_winocr_single(img: Image.Image) -> str:
    import winocr

    # Ưu tiên tiếng Việt nếu Windows có cài gói ngôn ngữ vi, không thì en-US (giữ chuẩn mặt chữ Latin)
    async def _do():
        try:
            res = await winocr.recognize_pil(img, "vi")
            if res and getattr(res, "text", "").strip():
                return res.text
        except Exception:
            pass
        res = await winocr.recognize_pil(img, "en-US")
        return res.text if res else ""

    return asyncio.run(_do())


def _get_rapid_engine():
    global _rapid_engine
    if _rapid_engine is None:
        from rapidocr import RapidOCR

        _rapid_engine = RapidOCR(params={"Rec.lang_type": "vi"})
    return _rapid_engine


def _run_rapidocr_single(img: Image.Image) -> str:
    import numpy as np

    eng = _get_rapid_engine()
    arr = np.array(img)
    out = eng(arr)
    if not out or not getattr(out, "txts", None):
        return ""
    lines = []
    for txt, sc in zip(out.txts, out.scores):
        if sc >= 0.55 and txt.strip():
            lines.append(txt.strip())
    return "\n".join(lines)


def _cache_file() -> Path:
    return cache_root_dir() / "ocr_cache_v1.json"


def _load_cache() -> dict[str, dict]:
    cf = _cache_file()
    if cf.is_file():
        try:
            data = json.loads(cf.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _save_cache(cache: dict[str, dict]) -> None:
    try:
        _cache_file().write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _fallback_roots() -> list[Path]:
    """Các gốc dự phòng từ biến môi trường NZ_FALLBACK_ROOTS (không hardcode ổ đĩa)."""
    return [Path(p) for p in os.environ.get("NZ_FALLBACK_ROOTS", "").split(os.pathsep) if p.strip()]


def _import_nzvision():
    """Tự tìm gói dùng chung nZ VisionAI (Qwen3-VL-4B) trong nZ_Media."""
    media_root = app_root_dir().parents[1]
    cands = [
        media_root / "shared_code" / "nZ_VisionAI",
        app_root_dir().parent / "vision_ai",
        *[r / "shared_code" / "nZ_VisionAI" for r in _fallback_roots()],
        *[r / "apps" / "vision_ai" for r in _fallback_roots()],
    ]
    for c in cands:
        if (c / "nzvision").is_dir():
            if str(c) not in sys.path:
                sys.path.insert(0, str(c))
            break
    from nzvision import client, server  # type: ignore[import-not-found]
    return client, server


def qwen3vl_available() -> bool:
    try:
        client, _ = _import_nzvision()
        return bool(client.is_available())
    except Exception:
        return False


def _run_qwen3vl_single(img_path: Path, status_cb=None) -> tuple[str, str, bool]:
    client, _ = _import_nzvision()
    res = client.describe_comic_page(img_path, status_cb=status_cb)
    chapter = res.get("chapter", "").strip()
    dialogue = res.get("dialogue", "").strip()
    scene = res.get("scene", "").strip()
    disp_parts = []
    if chapter:
        disp_parts.append(f"[{chapter}]")
    if dialogue:
        disp_parts.append(dialogue)
    if scene:
        disp_parts.append(f"(Cảnh: {scene})")
    disp = "\n".join(disp_parts)
    match_txt = " ".join(x for x in (chapter, dialogue, scene) if x)
    has_any = len(re.findall(r"[a-zA-ZÀ-ỹ0-9]{2,}", match_txt)) >= 3
    return disp, match_txt, has_any


def extract_ocr_batch(
    image_paths: list[Path],
    mode: str = "winocr",   # "qwen3vl" | "winocr" | "rapidocr" | "hybrid"
    use_cache: bool = True,
    progress: OcrProgressCb = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> list[ImageOcrResult]:
    """Quét chữ & hiểu cảnh toàn bộ danh sách ảnh truyện theo thứ tự, có lưu cache theo mtime & kích thước."""
    cache = _load_cache() if use_cache else {}
    cache_dirty = False
    results: list[ImageOcrResult] = []
    total = len(image_paths)
    used_qwen = False

    try:
        for idx, p in enumerate(image_paths):
            if should_stop and should_stop():
                raise InterruptedError("Đã huỷ quá trình đọc ảnh truyện.")

            st = p.stat()
            cache_key = f"{mode}|{p.resolve()}|{st.st_size}|{int(st.st_mtime)}"
            if progress:
                verb = "Qwen3-VL-4B đang nhìn & đọc" if mode == "qwen3vl" else "Đọc chữ ảnh"
                progress(idx, total, f"{verb} {idx + 1}/{total}: {p.name}")

            if use_cache and cache_key in cache:
                rec = cache[cache_key]
                results.append(
                    ImageOcrResult(
                        path=str(p),
                        display_text=rec.get("display_text", ""),
                        match_text=rec.get("match_text", ""),
                        has_text=bool(rec.get("has_text", False)),
                        line_count=int(rec.get("line_count", 0)),
                    )
                )
                continue

            if mode == "qwen3vl":
                used_qwen = True
                disp_txt, match_txt, has_txt = _run_qwen3vl_single(
                    p,
                    status_cb=(lambda m, i=idx: progress(i, total, m)) if progress else None,
                )
                item = ImageOcrResult(
                    path=str(p),
                    display_text=disp_txt,
                    match_text=match_txt,
                    has_text=has_txt,
                    line_count=len([ln for ln in disp_txt.splitlines() if ln.strip()]),
                )
            else:
                with Image.open(p) as raw_im:
                    im = _resize_for_ocr(raw_im)

                win_lines: list[str] = []
                rapid_lines: list[str] = []

                if mode in ("winocr", "hybrid"):
                    try:
                        win_lines = _clean_ocr_lines(_run_winocr_single(im))
                    except Exception:
                        if mode == "winocr":
                            rapid_lines = _clean_ocr_lines(_run_rapidocr_single(im))

                if mode in ("rapidocr", "hybrid"):
                    try:
                        rapid_lines = _clean_ocr_lines(_run_rapidocr_single(im))
                    except Exception:
                        pass

                if mode == "hybrid":
                    display_lines = rapid_lines if rapid_lines else win_lines
                    match_lines = win_lines + rapid_lines
                elif mode == "rapidocr":
                    display_lines = rapid_lines
                    match_lines = rapid_lines
                else:
                    display_lines = win_lines if win_lines else rapid_lines
                    match_lines = display_lines

                disp_txt = " | ".join(display_lines)
                match_txt = " ".join(match_lines)
                word_cnt = len(re.findall(r"[a-zA-ZÀ-ỹ0-9]{2,}", match_txt))
                has_txt = word_cnt >= 3

                item = ImageOcrResult(
                    path=str(p),
                    display_text=disp_txt,
                    match_text=match_txt,
                    has_text=has_txt,
                    line_count=len(display_lines),
                )

            results.append(item)

            if use_cache:
                cache[cache_key] = {
                    "display_text": item.display_text,
                    "match_text": item.match_text,
                    "has_text": item.has_text,
                    "line_count": item.line_count,
                }
                cache_dirty = True
    finally:
        # Giải phóng 100% VRAM sau khi Qwen3-VL xử lý xong batch ảnh để nhường GPU cho Whisper / NVENC
        if used_qwen:
            try:
                _, srv = _import_nzvision()
                srv.stop_server()
            except Exception:
                pass

    if cache_dirty:
        _save_cache(cache)
    if progress:
        progress(total, total, f"Đã phân tích xong {total} ảnh truyện")
    return results
