"""Luồng dựng video THỨ HAI của nZ TranslateVideo: nzm (nZ_Media, Rust) — chọn được, luồng FFmpeg hiện tại vẫn giữ.

classic — luồng hiện tại (render.py): FFmpeg che chữ Trung (vector ASS + boxblur gộp/delogo) + khắc ASS + trộn âm thanh + xem thử.
nzm     — dựng video + xóa chữ Trung 2 tầng trên GPU (`erase_regions`: mượn nền sạch + tháp Push-Pull HLSL) + phụ đề Việt +
          trộn giọng Việt & nhạc/tiếng gốc (Rust `audio_bgm_ducking`) một lượt thẳng trong VRAM (Direct3D 11) và mã hóa H.264 phần cứng.

Phạm vi hỗ trợ của `nzm` (ngoài phạm vi này `can_use()` trả lý do ngắn gọn và `render.py` tự dùng luồng classic):
  - hỗ trợ đầy đủ cả dự án có vùng che/xóa chữ Trung (`project.covers`) lẫn dự án không có vùng che
  - xuất trọn video (không dùng xem thử 10 giây `preview_start`)
  - đầu ra `.mp4`, bộ mã hóa `auto` hoặc `h264_nvenc`
  - video nguồn `.mp4`/`.m4v`/`.mov` codec H.264, không cờ xoay (`rotation == 0`), kích thước chẵn

nzm.exe được tìm theo thứ tự: env NZM_EXE -> <gốc nZ System>\\shared\\nz_media\\nzm.exe (thư viện dùng chung `nz-media`:
`nz runtime install nz-media`, hoặc kéo theo khi cài app này với thành phần "Dựng video bằng nzm") -> bin -> PATH.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
import wave
from pathlib import Path
from typing import Callable, Optional

from . import env, erase, logo, media, proc, sublayout, subs
from .project import Project

Log = Optional[Callable[[str], None]]

ENGINES: list[tuple[str, str]] = [
    ("classic", "Hiện tại (FFmpeg + ASS — đủ xem thử & mọi codec)"),
    ("nzm", "nzm mới (GPU, xóa chữ 2 tầng + phụ đề + giọng một lượt — MP4 H.264)"),
]
ENV_ENGINE = "NZ_TV_ENGINE"
ENV_EXE = "NZM_EXE"

NATIVE_VIDEO_EXT = {".mp4", ".m4v", ".mov"}
BITS_PER_PIXEL = 0.13  # 1080p30 CQ20 ≈ 8.1 Mbps (giữ nét tốt hơn hẳn 0.08 cũ ~4.9 Mbps)
# Quy đổi cỡ chữ libass (PlayResY theo tổng ascent+descent) sang cỡ em-px của cosmic-text:
# giúp chữ nzm khớp chiều cao hiển thị và số dòng xuống dòng với luồng ASS classic (size_pct 4.6).
ASS_SIZE_SCALE = 0.85
_BACKEND = re.compile(r"backend dựng khung:\s*(\w+)(?:\s*\(([^)]*)\))?(?:,\s*mã hóa:\s*(.+))?")


# ---------------------------------------------------------------- tìm nzm.exe
_exe: Optional[Path] = None
_exe_searched = False


def _candidates() -> list[Path]:
    out: list[Path] = []
    e = os.environ.get(ENV_EXE, "").strip()
    if e:
        out.append(Path(e))
    for root in env.system_roots():
        out.append(root / "dist" / "nzm.exe")
        out.append(root / "target" / "release" / "nzm.exe")
        out.append(root / "shared" / "nz_media" / "nzm.exe")
        out.append(root / "bin" / "nzm.exe")
    return out


def find_nzm(refresh: bool = False) -> Optional[Path]:
    global _exe, _exe_searched
    if _exe_searched and not refresh:
        return _exe
    _exe, _exe_searched = None, True
    for c in _candidates():
        try:
            if c.is_file():
                _exe = c.resolve()
                break
        except OSError:
            continue
    if _exe is None:
        w = shutil.which("nzm")
        if w:
            _exe = Path(w).resolve()
    return _exe


def available() -> bool:
    return find_nzm() is not None


# ---------------------------------------------------------------- lựa chọn luồng (lưu giữa các lần mở app)
def _data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "nZ_TranslateVideo"


def _pref_file() -> Path:
    return _data_dir() / "render_engine.json"


def load_engine_pref() -> str:
    """env NZ_TV_ENGINE > tệp cài đặt > nzm (nếu có nzm.exe). Chỉ trả `classic` khi thiếu nzm hoặc người dùng ép chọn classic."""
    if not available():
        return "classic"
    want = os.environ.get(ENV_ENGINE, "").strip().lower()
    if not want:
        try:
            want = str(json.loads(_pref_file().read_text(encoding="utf-8")).get("engine", "")).strip().lower()
        except Exception:
            want = ""
    if want == "classic":
        return "classic"
    return "nzm"


def save_engine_pref(engine: str) -> None:
    try:
        p = _pref_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"engine": engine}), encoding="utf-8")
    except OSError:
        pass


# ---------------------------------------------------------------- chuẩn hóa & kiểm tra phạm vi
def normalize_fps(fps: float) -> Optional[float]:
    """Chuẩn hóa fps về giá trị mà nzm timeline chấp nhận (số nguyên 1..120 hoặc 23.976 / 29.97 / 59.94)."""
    if not (1.0 <= fps <= 120.0):
        return None
    for std in (23.976, 29.97, 59.94):
        if abs(fps - std) < 0.02:
            return std
    rounded = round(fps)
    if 1 <= rounded <= 120 and abs(fps - rounded) <= 0.15:
        return float(rounded)
    return None


def _bitrate_kbps(w: int, h: int, fps: float, quality: int, source_kbps: int = 0) -> int:
    """Tính bitrate H.264 cho nzm: giữ tối thiểu ngang (×1.15) bitrate video gốc khi xuất chính thức (`quality <= 22`)
    để không bị bệt/giảm nét; khi dựng nháp (`quality >= 26`) vẫn giữ bitrate thấp để xuất nhanh."""
    kbps = w * h * fps * BITS_PER_PIXEL / 1000.0 * (2.0 ** ((20 - quality) / 6.0))
    if source_kbps > 0 and quality <= 22:
        floor_kbps = source_kbps * 1.15 * (2.0 ** (max(0, 20 - quality) / 12.0))
        kbps = max(kbps, floor_kbps)
    return int(max(1500, min(80000, round(kbps))))


def can_use(
    project: Project,
    out: str | Path,
    *,
    encoder: str = "auto",
    preview_start: Optional[float] = None,
    probe_info: Optional[dict] = None,
) -> tuple[bool, str]:
    """Trả `(True, "")` nếu dựng được bằng nzm; ngược lại `(False, lý do ngắn gọn bằng tiếng Việt)`."""
    if not available():
        return False, "chưa cài nzm (nz runtime install nz-media)"

    out_ext = Path(out).suffix.lower() or ".mp4"
    if out_ext != ".mp4":
        return False, f"định dạng đầu ra {out_ext} (nzm chỉ ghi .mp4)"
    if encoder not in ("auto", "h264_nvenc"):
        return False, f"bộ mã hóa {encoder} (nzm chỉ ghi H.264)"

    src_ext = Path(project.video).suffix.lower()
    if src_ext not in NATIVE_VIDEO_EXT:
        return False, f"video nguồn {src_ext or '(không đuôi)'} (nzm đọc .mp4/.m4v/.mov)"

    if probe_info is not None:
        codec = (probe_info.get("video_codec") or "").lower()
        if codec and codec not in ("h264", "hevc", "h265"):
            return False, f"codec nguồn {codec} (nzm đọc H.264/HEVC)"
        rot = int(probe_info.get("rotation") or 0)
        if rot % 360 != 0:
            return False, f"video có cờ xoay {rot}° (nzm chưa tự xoay)"

    w, h = int(project.width), int(project.height)
    if w < 16 or h < 16 or w > 8192 or h > 8192 or (w % 2 != 0) or (h % 2 != 0):
        return False, f"kích thước {w}x{h} không hợp lệ cho H.264 trên nzm"
    if project.duration <= 0.1:
        return False, "thời lượng video quá ngắn"
    if normalize_fps(project.fps or 30.0) is None:
        return False, f"tốc độ khung hình {project.fps:.2f} fps không chuẩn trên nzm"

    return True, ""


def _bold_font_spec(font: str) -> str:
    """ASS của nZ_TranslateVideo luôn bật Bold (-1): gắn hậu tố Bold để nz_text chọn mặt chữ đậm."""
    f = (font or "Arial").strip() or "Arial"
    low = f.lower()
    if low.endswith((".ttf", ".otf", ".ttc")) or "\\" in f or "/" in f:
        return f
    if low.endswith(" bold") or low.endswith(" bold italic") or low.endswith(" italic bold"):
        return f
    return f"{f} Bold"


# ---------------------------------------------------------------- dựng timeline JSON
def build_timeline(
    project: Project,
    srt_path: Optional[str | Path],
    out_video: str | Path,
    *,
    font: str = "Arial",
    size_pct: float = 4.6,
    sub_box: bool = False,
    sub_position: str = "bottom",
    quality: int = 20,
    voice_wav: Optional[str | Path] = None,
    bgm_wav: Optional[str | Path] = None,
    keep_original: str = "duck",
    erase_regions: Optional[list[erase.EraseRegion]] = None,
    project_dir: Optional[Path] = None,
    placement: Optional[sublayout.SubPlacement] = None,
    legacy_captions: bool = False,
    with_covers: bool = True,
    source_kbps: int = 0,
    preview_start: Optional[float] = None,
    preview_len: float = 10.0,
) -> tuple[dict, list[str]]:
    """Tạo dict timeline JSON chuẩn cho `nzm run` (bao gồm xóa chữ GPU + trộn giọng & ducking bằng Rust)."""
    w, h = int(project.width), int(project.height)
    fps = normalize_fps(project.fps or 30.0) or 30.0
    fps_val: int | float = int(fps) if float(fps).is_integer() else fps
    size_px = round(max(8.0, min(400.0, h * size_pct / 100.0 * ASS_SIZE_SCALE)), 2)
    stroke_px = round(max(2.0, min(40.0, size_px / 12.5)), 2)
    notes: list[str] = []

    p0 = max(0.0, float(preview_start)) if preview_start is not None else 0.0
    dur = (
        min(float(preview_len), max(0.5, float(project.duration) - p0))
        if preview_start is not None
        else float(project.duration)
    )
    scene_obj: dict = {
        "video": str(Path(project.video).resolve()),
        "duration": round(dur, 6),
        "fit": "cover",
    }
    if preview_start is not None and p0 > 0.0:
        scene_obj["from"] = round(p0, 6)

    timeline: dict = {
        "name": Path(out_video).stem or "translate_video",
        "output": str(Path(out_video).resolve()),
        "video": {
            "width": w,
            "height": h,
            "fps": fps_val,
            "video_bitrate_kbps": _bitrate_kbps(w, h, fps, quality, source_kbps=source_kbps),
            "audio_bitrate_kbps": 192,
            "background": "#000000",
        },
        "scenes": [scene_obj],
    }

    if with_covers and erase_regions:
        base_dir = Path(project_dir) if project_dir is not None else project.dir
        er_items: list[dict] = []
        for r in erase_regions:
            rs = max(0.0, float(r.start) - p0)
            re_ = min(dur, float(r.end) - p0) if preview_start is not None else float(r.end)
            if re_ <= rs:
                continue
            item: dict = {
                "start": round(rs, 4),
                "end": round(re_, 4),
                "x": int(r.x),
                "y": int(r.y),
                "w": int(r.w),
                "h": int(r.h),
                "mask": str((base_dir / r.mask).resolve()),
                "thr_lo": round(float(r.thr_lo), 4),
                "thr_hi": round(float(r.thr_hi), 4),
            }
            if r.clean:
                item["clean_plate"] = str((base_dir / r.clean).resolve())
            er_items.append(item)
        if er_items:
            timeline["erase_regions"] = er_items

    logos = logo.overlays_for(project, end_cap=float(project.duration) + 1.0) if with_covers else []
    if logos and preview_start is not None:
        shifted_logos: list[dict] = []
        for ov in logos:
            ov2 = dict(ov)
            if "start" in ov2 or "end" in ov2:
                os_ = max(0.0, float(ov2.get("start", 0.0)) - p0)
                oe_ = min(dur, float(ov2.get("end", dur + p0)) - p0)
                if oe_ <= os_:
                    continue
                ov2["start"] = round(os_, 4)
                ov2["end"] = round(oe_, 4)
            if "path" in ov2 and isinstance(ov2["path"], list):
                ov2["path"] = [[round(float(pt[0]) - p0, 4), *pt[1:]] for pt in ov2["path"]]
            shifted_logos.append(ov2)
        logos = shifted_logos
    if logos:
        timeline["overlays"] = logos

    if srt_path is not None:
        pl = placement or sublayout.resolve(project, sub_position)
        y_pos = pl.cy
        if pl.anchor == "bottom" and sub_box:
            # Nâng y tương ứng đệm đáy của backdrop để không tụt sát mép dưới khung hình
            y_pos -= (size_px * 0.3 + stroke_px) / max(1, h)
        caps: dict = {
            "srt": str(Path(srt_path).resolve()),
            "font": _bold_font_spec(font),
            "size_px": size_px,
            "color": "#FFFFFF",
            "highlight": "#FFD700",
            "karaoke": False,
            "stroke_px": stroke_px,
            "y": round(max(0.02, min(0.98, y_pos)), 4),
            "max_width": round(max(0.1, min(1.0, pl.w)), 4),
            "backdrop": bool(sub_box),
        }
        if not legacy_captions:
            caps["x"] = round(max(0.0, min(1.0, pl.cx)), 4)
            caps["anchor"] = pl.anchor
        else:
            # nzm.exe đời cũ chưa có `x`/`anchor` (luôn giữa khung, neo đáy): quy về neo đáy gần đúng.
            if pl.anchor == "center":
                caps["y"] = round(max(0.02, min(0.98, pl.cy + size_px * 0.6 / max(1, h))), 4)  # 1 dòng: tâm -> đáy
        timeline["captions"] = caps

    # Đường âm thanh: tận dụng `audio_bgm_ducking` của nzm cho cả duck / low / music
    if voice_wav is not None and bgm_wav is not None and keep_original in ("duck", "low", "music"):
        bgm_str = str(Path(bgm_wav).resolve())
        if keep_original == "low":
            duck_step = {
                "op": "audio_bgm_ducking",
                "file": bgm_str,
                "duck_db": 0.0,
                "bgm_gain_db": -16.5,
                "loop": False,
            }
        elif keep_original == "music":
            duck_step = {
                "op": "audio_bgm_ducking",
                "file": bgm_str,
                "duck_db": -10.0,
                "threshold_db": -38.0,
                "attack_ms": 20.0,
                "release_ms": 400.0,
                "hold_ms": 120.0,
                "lookahead_ms": 50.0,
                "bgm_gain_db": 0.0,
                "loop": False,
            }
        else:  # duck tiếng gốc khi có giọng Việt (khớp mức âm lượng với FFmpeg sidechaincompress threshold=0.015)
            duck_step = {
                "op": "audio_bgm_ducking",
                "file": bgm_str,
                "duck_db": -16.0,
                "threshold_db": -38.0,
                "attack_ms": 15.0,
                "release_ms": 350.0,
                "hold_ms": 60.0,
                "lookahead_ms": 40.0,
                "bgm_gain_db": 0.0,
                "loop": False,
            }
        timeline["audio"] = {"voice": str(Path(voice_wav).resolve()), "pipeline": [duck_step]}
    elif voice_wav is not None:
        timeline["audio"] = {"voice": str(Path(voice_wav).resolve())}
    elif bgm_wav is not None:
        timeline["audio"] = {"voice": str(Path(bgm_wav).resolve())}

    return timeline, notes


# ---------------------------------------------------------------- trợ giúp âm thanh & chạy nzm
def _trim_wav(src: Path, dst: Path, max_seconds: float, start_seconds: float = 0.0) -> Path:
    """Cắt đoạn `[start_seconds, start_seconds + max_seconds]` của WAV (vd preview hoặc cắt phần dư +1s)."""
    with wave.open(str(src), "rb") as r:
        params = r.getparams()
        start_frames = max(0, int(round(start_seconds * params.framerate)))
        max_frames = max(1, int(round(max_seconds * params.framerate)))
        if start_frames == 0 and params.nframes <= max_frames:
            return src
        if start_frames > 0:
            r.setpos(min(start_frames, params.nframes))
        raw = r.readframes(max_frames)
    with wave.open(str(dst), "wb") as w:
        w.setparams(params)
        w.writeframes(raw)
    return dst


def _extract_orig_wav(video: str | Path, dst: Path, log: Log = None) -> Path:
    """Tách luồng âm thanh gốc sang WAV 48kHz giữ nguyên 1/2 kênh (tránh `-ac 2` làm mono bị hạ -3 dB pan-law)."""
    cmd = [
        media.find_ffmpeg(), "-y", "-hide_banner", "-i", str(Path(video).resolve()),
        "-map", "0:a:0", "-vn", "-ar", "48000", "-c:a", "pcm_s16le", str(dst),
    ]
    rc = media.run(cmd, log=log)
    if rc != 0 or not dst.is_file():
        raise RuntimeError("không tách được âm thanh gốc từ video cho nzm")
    # Nếu nguồn là đa kênh (>2ch, vd 5.1) thì mới trộn xuống stereo vì nzm đọc mono/stereo
    with wave.open(str(dst), "rb") as w:
        ch = w.getnchannels()
    if ch > 2:
        stereo = dst.with_name(dst.stem + "_st.wav")
        cmd_st = [
            media.find_ffmpeg(), "-y", "-hide_banner", "-i", str(dst),
            "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", str(stereo),
        ]
        rc2 = media.run(cmd_st, log=log)
        if rc2 != 0 or not stereo.is_file():
            raise RuntimeError("không đổi được âm thanh đa kênh sang stereo cho nzm")
        return stereo
    return dst


def _extract_orig_wav_cached(project: Project, log: Log = None) -> Path:
    """Tách âm thanh gốc và lưu cache `orig_audio.wav` trong thư mục dự án để các lần dựng lại không phải tách lại."""
    v = Path(project.video)
    dst = project.path("orig_audio.wav")
    sig_p = project.path("orig_audio.sig")
    try:
        st = v.stat()
        sig = f"{v.resolve()}|{st.st_size}|{st.st_mtime_ns}"
    except OSError:
        sig = str(v)
    if dst.is_file() and dst.stat().st_size > 44 and sig_p.is_file():
        try:
            if sig_p.read_text(encoding="utf-8").strip() == sig:
                return dst
        except OSError:
            pass
    tmp = project.path("orig_audio.tmp.wav")
    out = _extract_orig_wav(project.video, tmp, log=log)
    try:
        os.replace(out, dst)
        if out != tmp:
            tmp.unlink(missing_ok=True)
    except OSError:
        shutil.copy2(out, dst)
        out.unlink(missing_ok=True)
        tmp.unlink(missing_ok=True)
    try:
        sig_p.write_text(sig, encoding="utf-8")
    except OSError:
        pass
    return dst


def render(
    project: Project,
    out: str | Path,
    *,
    srt_path: Optional[str | Path] = None,
    voice: Optional[Path] = None,
    music: Optional[Path] = None,
    keep_original: str = "duck",
    font: str = "Arial",
    size_pct: float = 4.6,
    sub_box: bool = False,
    sub_position: str = "bottom",
    quality: int = 20,
    log: Log = None,
    placement: Optional[sublayout.SubPlacement] = None,
    with_covers: bool = True,
    source_kbps: int = 0,
    preview_start: Optional[float] = None,
    preview_len: float = 10.0,
) -> dict:
    """Dựng video hoàn chỉnh bằng `nzm` (gồm xóa chữ Trung 2 tầng trên GPU nếu có `project.covers`).

    Trả `{"encoder": mô tả, "notes": [...], "seconds": thời gian}`.
    Bị dừng -> `proc.Cancelled`; lỗi -> `RuntimeError`.
    """
    exe = find_nzm()
    if exe is None:
        raise RuntimeError("không tìm thấy nzm.exe")
    out_path = Path(out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    t_start = time.perf_counter()
    if placement is None:
        placement = sublayout.resolve(project, sub_position, sublayout.manual_from_settings(project.settings))
    erase_regions: list[erase.EraseRegion] = []
    if with_covers and project.covers:
        # Nếu đã quét mịn <= 0.25s hoặc dùng vùng cố định thì không cần gọi hàng chục FFmpeg dò ranh giới đổi câu.
        iv_hint = float(project.settings.get("cover_interval", 0.2) or 0.2)
        erase_regions = erase.prepare_erase_regions(project, log=log, refine=iv_hint > 0.25)

    p0 = max(0.0, float(preview_start)) if preview_start is not None else 0.0
    pdur = (
        min(float(preview_len), max(0.5, float(project.duration) - p0))
        if preview_start is not None
        else float(project.duration)
    )

    with tempfile.TemporaryDirectory(prefix="nztv_nzm_") as tmp_s:
        tmp = Path(tmp_s)

        voice_wav: Optional[Path] = None
        if voice is not None and Path(voice).is_file():
            voice_wav = _trim_wav(Path(voice), tmp / "voice_trimmed.wav", pdur, start_seconds=p0)

        bgm_wav: Optional[Path] = None
        if keep_original == "music" and music is not None and Path(music).is_file():
            bgm_wav = _trim_wav(Path(music), tmp / "music_trimmed.wav", pdur, start_seconds=p0)
        elif project.has_audio and (
            (voice_wav is not None and keep_original in ("duck", "low"))
            or (voice_wav is None and keep_original != "none")
        ):
            bgm_full = _extract_orig_wav_cached(project, log=log)
            bgm_wav = _trim_wav(bgm_full, tmp / "bgm_trimmed.wav", pdur, start_seconds=p0) if p0 > 0.0 else bgm_full

        use_srt: Optional[Path] = None
        if srt_path is not None:
            # Dùng cùng ngưỡng xuống dòng `max_chars` như `subs.build_ass` (thay vì mặc định 42 của build_srt)
            # để câu dài giữ cùng số dòng với luồng classic ASS.
            ass_size = max(1, int(max(project.height, 16) * size_pct / 100.0))
            max_chars = max(12, int(placement.w * max(project.width, 16) / (ass_size * 0.52)))
            if preview_start is not None:
                import dataclasses

                segs = [
                    dataclasses.replace(s, start=max(0.0, s.start - p0), end=min(pdur, s.end - p0))
                    for s in project.segments
                    if s.end > p0 and s.start < p0 + pdur
                ]
            else:
                segs = project.segments
            srt_text = subs.build_srt(segs, max_chars=max_chars)
            if srt_text.strip():
                use_srt = tmp / "nzm_subs.srt"
                use_srt.write_text(srt_text, encoding="utf-8")

        timeline, notes = build_timeline(
            project,
            use_srt,
            out_path,
            font=font,
            size_pct=size_pct,
            sub_box=sub_box,
            sub_position=sub_position,
            quality=quality,
            voice_wav=voice_wav,
            bgm_wav=bgm_wav,
            keep_original=keep_original,
            erase_regions=erase_regions,
            project_dir=project.dir,
            placement=placement,
            with_covers=with_covers,
            source_kbps=source_kbps,
            preview_start=preview_start,
            preview_len=preview_len,
        )
        tl_path = tmp / "timeline.json"
        tl_path.write_text(json.dumps(timeline, ensure_ascii=False, indent=1), encoding="utf-8")

        if log:
            br = timeline["video"]["video_bitrate_kbps"]
            log(f"Dựng video bằng nzm (GPU) — {br} kbps...")
        try:
            rc, tail = proc.stream([str(exe), "run", str(tl_path)], cwd=tmp_s, log=log, keep=20)
            if rc != 0 and "captions" in " ".join(tail) and ("anchor" in " ".join(tail) or "captions.x" in " ".join(tail)):
                # nzm.exe đời cũ chưa hiểu `captions.x`/`captions.anchor`: dựng lại với vị trí quy về neo đáy giữa khung.
                if log:
                    log("nzm cũ chưa hỗ trợ vị trí phụ đề x/neo — dùng vị trí gần đúng (cập nhật nz-media để chính xác).")
                timeline, notes = build_timeline(
                    project, use_srt, out_path, font=font, size_pct=size_pct, sub_box=sub_box, sub_position=sub_position,
                    quality=quality, voice_wav=voice_wav, bgm_wav=bgm_wav, keep_original=keep_original,
                    erase_regions=erase_regions, project_dir=project.dir, placement=placement, legacy_captions=True,
                    with_covers=with_covers, source_kbps=source_kbps,
                    preview_start=preview_start, preview_len=preview_len,
                )
                tl_path.write_text(json.dumps(timeline, ensure_ascii=False, indent=1), encoding="utf-8")
                rc, tail = proc.stream([str(exe), "run", str(tl_path)], cwd=tmp_s, log=log, keep=20)
        except proc.Cancelled:
            out_path.unlink(missing_ok=True)
            raise

    if rc != 0:
        out_path.unlink(missing_ok=True)
        raise RuntimeError(f"nzm lỗi (mã {rc}): " + " | ".join(tail[-6:]))
    if not out_path.is_file() or out_path.stat().st_size == 0:
        raise RuntimeError("nzm chạy xong nhưng không thấy file video")

    desc = "nzm"
    for x in tail:
        m = _BACKEND.search(x)
        if m:
            desc = "nzm · " + " · ".join(p.strip() for p in (m.group(1), m.group(2), m.group(3)) if p)
            break
    return {"encoder": desc, "notes": notes, "seconds": round(time.perf_counter() - t_start, 1)}
