"""Tích hợp 3 tầng tăng tốc quét chữ & dựng mặt nạ trên GPU của `nzm` vào nZ_TranslateVideo.

- Tầng 1: `nzm scan --mode zones` (dò vùng chọn cố định trên GPU, ~1-2s/phút) và `--mode strips` (lọc khung đổi chữ trên VRAM).
- Tầng 2: `nzm mask` (dựng mặt nạ nét chữ + nền sạch + đo ranh giới chuyển câu 1 lượt, không tạo thư mục `frames/`).
- Tầng 3: WinRT OCR tích hợp sẵn trong `nzm` (0 MB model thêm, không qua Python/RapidOCR).

Mọi hàm đều trả `None` / `False` khi `nzm` chưa hỗ trợ hoặc video ngoài phạm vi để tự lùi về luồng FFmpeg/RapidOCR cũ.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Callable, Optional

from . import media, nzm_render, proc
from .project import Project, expand_rect

Log = Optional[Callable[[str], None]]
ENV_DISABLE = "NZTV_NO_NZM_SCAN"
ENV_OCR_ENGINE = "NZTV_OCR_ENGINE"
OCR_ENGINES: list[tuple[str, str]] = [
    ("auto", "Tự động (nzm GPU + WinRT/RapidOCR)"),
    ("winrt", "WinRT OCR siêu tốc (Windows)"),
    ("rapidocr", "RapidOCR (ONNX)"),
]

_CAPS_CACHE: dict[str, dict] = {}


def disabled() -> bool:
    return os.environ.get(ENV_DISABLE, "").strip().lower() in ("1", "true", "yes")


def ocr_engine_pref(settings: dict | None = None) -> str:
    v = os.environ.get(ENV_OCR_ENGINE, "").strip().lower()
    if not v and settings:
        v = str(settings.get("ocr_engine", "")).strip().lower()
    return v if v in ("auto", "winrt", "rapidocr") else "auto"


def ocr_info(refresh: bool = False) -> dict:
    """Trả `{"supported": bool, "available": bool, "zh_available": bool, "languages": [...]}`."""
    if disabled():
        return {"supported": False, "available": False, "zh_available": False, "languages": []}
    exe = nzm_render.find_nzm(refresh=refresh)
    if exe is None:
        return {"supported": False, "available": False, "zh_available": False, "languages": []}
    key = str(exe)
    if not refresh and key in _CAPS_CACHE:
        return _CAPS_CACHE[key]
    info = {"supported": False, "available": False, "zh_available": False, "languages": []}
    try:
        rc, out = proc.run_bytes([str(exe), "ocr-info", "--json"], timeout=10.0)
        if rc == 0 and out:
            d = json.loads(out.decode("utf-8", errors="replace"))
            if d.get("ok"):
                info = {
                    "supported": True,
                    "available": bool(d.get("available")),
                    "zh_available": bool(d.get("zh_available")),
                    "languages": list(d.get("languages") or []),
                }
    except Exception:
        pass
    _CAPS_CACHE[key] = info
    return info


def supports_scan() -> bool:
    return bool(ocr_info().get("supported"))


def winrt_zh_available() -> bool:
    info = ocr_info()
    return bool(info.get("supported") and info.get("zh_available"))


def can_use_video(video: str | Path, *, allow_hevc: bool = True, probe_info: dict | None = None) -> bool:
    if disabled() or not supports_scan():
        return False
    ext = Path(video).suffix.lower()
    if ext not in nzm_render.NATIVE_VIDEO_EXT:
        return False
    info = probe_info
    if info is None:
        try:
            info = media.probe(video)
        except Exception:
            return False
    codec = (info.get("video_codec") or "").lower()
    allowed = ("h264", "hevc", "h265") if allow_hevc else ("h264",)
    if codec and codec not in allowed:
        return False
    if int(info.get("rotation") or 0) % 360 != 0:
        return False
    w, h = int(info.get("width") or 0), int(info.get("height") or 0)
    return w >= 16 and h >= 16 and (w % 2 == 0) and (h % 2 == 0)


def scan_zones(
    project: Project,
    zones: list[dict],
    interval: float = 0.2,
    expand_px: int = 8,
    log: Log = None,
) -> Optional[dict]:
    """Tầng 1: Quét vùng chọn cố định bằng `nzm scan --mode zones`. Trả `{zone_id: {spans, color}}` hoặc None nếu fallback."""
    if not can_use_video(project.video):
        return None
    exe = nzm_render.find_nzm()
    if exe is None:
        return None

    W, H = int(project.width), int(project.height)
    payload = []
    for idx, z in enumerate(zones, 1):
        if z.get("always"):
            continue
        ex, ey, ew, eh = expand_rect(int(z["x"]), int(z["y"]), int(z["w"]), int(z["h"]), expand_px, W, H)
        item = {
            "id": int(z.get("id", idx)),
            "x": ex,
            "y": ey,
            "w": ew,
            "h": eh,
            "start": max(0.0, float(z.get("start", 0.0))),
            "end": float(z.get("end", 1e9)),
            "color": str(z.get("color", "")),
        }
        if z.get("ref_t") is not None:
            item["ref_t"] = float(z["ref_t"])
        payload.append(item)

    if not payload:
        return {}

    with tempfile.TemporaryDirectory(prefix="nztv_nzscan_") as tmp_s:
        tmp = Path(tmp_s)
        zf = tmp / "zones.json"
        of = tmp / "scan.json"
        zf.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        cmd = [
            str(exe), "scan", str(Path(project.video).resolve()),
            "--mode", "zones", "--interval", f"{interval:g}",
            "--zones", str(zf), "--out", str(of), "--json",
        ]
        rc, tail = proc.stream(cmd, cwd=tmp_s, log=None, keep=12)
        if rc != 0 or not of.is_file():
            if log:
                log("! nzm scan zones không khả dụng (" + " ".join(tail[-2:]) + ") — chuyển sang luồng quét chuẩn.")
            return None
        data = json.loads(of.read_text(encoding="utf-8"))
        if not data.get("ok"):
            return None
        if log:
            log(f"nzm scan zones ({data.get('backend', 'gpu')}): {len(payload)} vùng, "
                f"{data.get('frames_scanned', 0)} khung trong {data.get('seconds', 0):.2f}s.")
        return {
            int(z["id"]): {"spans": [tuple(sp) for sp in z.get("spans", [])], "color": z.get("color", "#000000")}
            for z in data.get("zones", [])
        }


def scan_strips(
    project: Project,
    interval: float = 0.2,
    top: float = 0.0,
    trange: tuple[float, float] | None = None,
    ocr_mode: str = "auto",
    crops_dir: Path | None = None,
    log: Log = None,
) -> Optional[dict]:
    """Tầng 1 + Tầng 3: Lọc khung đổi chữ trên GPU (`--mode strips`), dùng WinRT OCR hoặc xuất dải cắt cho RapidOCR."""
    if not can_use_video(project.video):
        return None
    exe = nzm_render.find_nzm()
    if exe is None:
        return None

    with tempfile.TemporaryDirectory(prefix="nztv_nzstrips_") as tmp_s:
        tmp = Path(tmp_s)
        of = tmp / "strips.json"
        cmd = [
            str(exe), "scan", str(Path(project.video).resolve()),
            "--mode", "strips", "--interval", f"{interval:g}",
            "--top", f"{top:g}", "--ocr", ocr_mode,
            "--out", str(of), "--json",
        ]
        if trange is not None:
            cmd += ["--t-start", f"{max(0.0, float(trange[0])):g}", "--t-end", f"{float(trange[1]):g}"]
        if crops_dir is not None:
            crops_dir.mkdir(parents=True, exist_ok=True)
            cmd += ["--crops-dir", str(crops_dir)]
        rc, tail = proc.stream(cmd, cwd=tmp_s, log=None, keep=12)
        if rc != 0 or not of.is_file():
            if log:
                log("! nzm scan strips lỗi (" + " ".join(tail[-2:]) + ") — chuyển sang luồng FFmpeg.")
            return None
        data = json.loads(of.read_text(encoding="utf-8"))
        if not data.get("ok"):
            return None
        if log:
            log(f"nzm scan ({data.get('backend', 'gpu')}, ocr={data.get('ocr_used', 'none')}): "
                f"đọc {data.get('frames_read', 0)}/{data.get('frames_total', 0)} khung "
                f"(dùng lại {data.get('frames_reused', 0)}, {data.get('strips_count', 0)} dải) "
                f"trong {data.get('seconds', 0):.2f}s.")
        return data


def build_erase_masks(
    project: Project,
    sig: str,
    dets: list[dict] | None = None,
    interval: float = 0.2,
    refine: bool = False,
    log: Log = None,
) -> bool:
    """Tầng 2: Dựng toàn bộ mặt nạ nét chữ + clean_plate 1 lượt bằng `nzm mask` (không cần thư mục `frames/`)."""
    if not can_use_video(project.video):
        return False
    exe = nzm_render.find_nzm()
    if exe is None:
        return False

    from . import erase as _erase

    pad_b, pad_a = project.cover_pad()
    box_pad = max(6, project.cover_expand())
    W, H = int(project.width), int(project.height)
    iv = float(interval or 0.2)
    end_cap = round(max(float(project.duration) + 1.0, 1.0), 3)
    dets_list = dets or []
    covers_spec = []
    for c in project.covers:
        fixed = bool(c.fixed_box)
        mode = str(c.mode)
        if not fixed and c.mode != "logo" and c.note != "thủ công" and dets_list:
            spans = _erase._sentence_spans_for_cover(
                c, dets_list, iv, W, H, pad=(pad_b, pad_a), end_cap=end_cap, box_pad=box_pad,
            )
            if spans and _erase._cover_exceeds_ocr(c, spans, box_pad=box_pad):
                fixed = True
                if c.note.startswith("tự phát hiện") and mode == "solid":
                    mode = "erase"
        covers_spec.append({
            "id": int(c.id), "x": int(c.x), "y": int(c.y), "w": int(c.w), "h": int(c.h),
            "start": float(c.start), "end": float(c.end), "mode": mode,
            "color": str(c.color), "note": str(c.note),
            "always": bool(c.always), "nopad": bool(c.nopad), "fixed_box": fixed,
        })
    spec = {
        "sig": sig,
        "width": W,
        "height": H,
        "duration": float(project.duration),
        "fps": float(project.fps or 30.0),
        "interval": iv,
        "pad_before": float(pad_b),
        "pad_after": float(pad_a),
        "box_pad": box_pad,
        "refine": bool(refine),
        "allow_hevc": True,
        "covers": covers_spec,
        "dets": dets_list,
    }
    edir = project.dir / "erase"
    edir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="nztv_nzmask_") as tmp_s:
        sf = Path(tmp_s) / "mask_spec.json"
        sf.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        cmd = [
            str(exe), "mask", str(Path(project.video).resolve()),
            "--spec", str(sf), "--out-dir", str(edir.resolve()), "--json",
        ]
        rc, tail = proc.stream(cmd, cwd=tmp_s, log=None, keep=12)
        if rc != 0:
            if log:
                log("! nzm mask lỗi (" + " ".join(tail[-2:]) + ") — chuyển sang dựng mặt nạ Python.")
            return False
        try:
            res = json.loads("\n".join(tail))
        except Exception:
            res = {}
        if log and res.get("ok"):
            log(f"nzm mask ({res.get('backend', 'gpu')}): {res.get('regions_count', 0)} mặt nạ "
                f"({res.get('clean_count', 0)} nền sạch) trong {res.get('seconds', 0):.2f}s.")
        return (edir / "manifest.json").is_file()
