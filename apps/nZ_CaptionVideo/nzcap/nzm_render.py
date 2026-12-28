"""Luồng dựng video THỨ HAI của nZ_CaptionVideo: nzm (nZ_Media, Rust) — chọn được, luồng FFmpeg hiện tại vẫn giữ.

classic — luồng hiện tại (render.py): khắc phụ đề ASS qua FFmpeg/libass (đủ 5 cách hiện chữ, mọi hiệu ứng ASS,
          mọi codec HEVC/AV1/MKV và chế độ chép nguyên âm thanh gốc `-c:a copy`).
nzm     — dựng khung video + lớp phụ đề trên GPU (Direct3D 11) + mã hóa H.264 phần cứng thẳng từ VRAM thành MP4
          (H.264 + AAC 48kHz), không cần giải mã/lọc ASS trên CPU.

nzm chỉ đảm nhiệm được một phần phạm vi; ngoài phần đó `can_use()` trả lý do ngắn gọn và `render.burn()` tự dùng
luồng classic kèm cảnh báo:
  - đầu ra .mp4, bộ mã hóa auto/h264_nvenc, bật chuẩn YouTube (không dùng `--copy-audio`)
  - nguồn video .mp4/.m4v/.mov codec H.264, không xoay (rotation == 0), kích thước chẵn
  - cách hiện chữ: `line` (cả câu), `karaoke` (tô màu theo lời), `single` (từng từ một)
  - căn chữ ở giữa ngang, dùng font hệ thống (không truyền `--fonts-dir`)

nzm.exe được tìm theo thứ tự: env NZM_EXE -> <gốc nZ System>\\shared\\nz_media\\nzm.exe (thư viện dùng chung `nz-media`:
`nz runtime install nz-media`, hoặc kéo theo khi cài app này với thành phần "Khắc phụ đề bằng nzm") -> bin -> PATH.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from . import media, paths
from .segmenter import Caption, SegmentOptions
from .style import Style
from .subtitles import PORTRAIT_BOOST, PORTRAIT_SAFE_BOTTOM, REF, is_portrait, write_srt

ENGINES: list[tuple[str, str]] = [
    ("classic", "Hiện tại (FFmpeg + ASS — đủ hiệu ứng & codec)"),
    ("nzm", "nzm mới (GPU, khắc chữ trực tiếp — MP4 H.264)"),
]
ENV_ENGINE = "NZ_CAPTION_ENGINE"
ENV_EXE = "NZM_EXE"

SUPPORTED_MODES = {"line", "karaoke", "single"}
NATIVE_VIDEO_EXT = {".mp4", ".m4v", ".mov"}
BITS_PER_PIXEL = 0.08  # video quay thật cần bitrate cao hơn truyện tĩnh (1080p30 CQ19 ≈ 5.6 Mbps)
# Quy đổi cỡ chữ libass (PlayResY theo tổng ascent+descent) sang em-px của cosmic-text
ASS_SIZE_SCALE = 0.82
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_PROGRESS = re.compile(r"(\d+)%\s*\((\d+)/(\d+)\s*khung\)")
_BACKEND = re.compile(r"backend dựng khung:\s*(\w+)(?:\s*\(([^)]*)\))?(?:,\s*mã hóa:\s*(.+))?")


# ---------------------------------------------------------------- tìm nzm.exe
_exe: Optional[Path] = None
_exe_searched = False


def _candidates() -> list[Path]:
    out: list[Path] = []
    e = os.environ.get(ENV_EXE, "").strip()
    if e:
        out.append(Path(e))
    roots: list[Path] = []
    r = os.environ.get("NZ_MEDIA_ROOT", "").strip()
    if r:
        roots.append(Path(r))
    for p in Path(__file__).resolve().parents:
        if any((p / d).is_dir() for d in ("shared", "apps", "manager")) or (p / "Cargo.toml").is_file():
            roots.append(p)
    for root in roots:
        out.append(root / "dist" / "nzm.exe")
        out.append(root / "target" / "release" / "nzm.exe")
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
def _pref_file() -> Path:
    return paths.data_dir() / "render_engine.json"


def load_engine_pref() -> str:
    """env NZ_CAPTION_ENGINE > tệp cài đặt > classic. Chọn nzm mà chưa cài nzm thì trả classic."""
    want = os.environ.get(ENV_ENGINE, "").strip().lower()
    if not want:
        try:
            want = str(json.loads(_pref_file().read_text(encoding="utf-8")).get("engine", "")).strip().lower()
        except Exception:
            want = ""
    if want == "nzm" and available():
        return "nzm"
    return "classic"


def save_engine_pref(engine: str) -> None:
    try:
        p = _pref_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"engine": engine}), encoding="utf-8")
    except OSError:
        pass


# ---------------------------------------------------------------- chuẩn hóa thông số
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


def _normalize_hex(color: str, fallback: str = "#FFFFFF") -> str:
    h = (color or "").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) in (6, 8) and all(c in "0123456789abcdefABCDEF" for c in h):
        return "#" + h.upper()
    return fallback


def _bitrate_kbps(w: int, h: int, fps: float, quality: int) -> int:
    """Quy đổi CQ (17-23) sang bitrate trung bình theo độ phân giải và fps."""
    kbps = w * h * fps * BITS_PER_PIXEL / 1000.0 * (2.0 ** ((19 - quality) / 6.0))
    return int(max(1500, min(60000, round(kbps))))


# ---------------------------------------------------------------- điều kiện dùng được
def can_use(
    video: str | Path,
    info: media.MediaInfo,
    out: str | Path,
    enc,
    mode: str,
    style: Style,
    fonts_dir: Optional[str] = None,
) -> tuple[bool, str]:
    """Trả `(True, "")` nếu dựng được bằng nzm; ngược lại `(False, lý do ngắn gọn bằng tiếng Việt)`."""
    if not available():
        return False, "chưa cài nzm (nz runtime install nz-media)"
    out_ext = Path(out).suffix.lower() or ".mp4"
    if out_ext != ".mp4":
        return False, f"định dạng đầu ra {out_ext} (nzm chỉ ghi .mp4)"
    if enc.encoder not in ("auto", "h264_nvenc"):
        return False, f"bộ mã hóa {enc.encoder} (nzm chỉ ghi H.264)"
    if not enc.youtube_compat:
        return False, "đang tắt chuẩn YouTube / chép nguyên âm thanh gốc (-c:a copy)"
    if fonts_dir and os.path.isdir(fonts_dir):
        return False, "đang dùng thư mục font riêng --fonts-dir (nzm chỉ đọc font hệ thống)"
    if mode not in SUPPORTED_MODES:
        return False, f"cách hiện `{mode}` (nzm hỗ trợ cả câu, karaoke, từng từ một)"

    src_ext = Path(video).suffix.lower()
    if src_ext not in NATIVE_VIDEO_EXT:
        return False, f"video nguồn {src_ext or '(không đuôi)'} (nzm đọc .mp4/.m4v/.mov)"
    if (info.video_codec or "").lower() != "h264":
        return False, f"codec nguồn {info.video_codec or '(không rõ)'} (nzm đọc H.264)"
    if info.rotation % 360 != 0:
        return False, f"video có cờ xoay {info.rotation}° (nzm chưa tự xoay)"

    w, h = info.width, info.height
    if w < 16 or h < 16 or w > 8192 or h > 8192 or (w % 2 != 0) or (h % 2 != 0):
        return False, f"kích thước {w}x{h} không hợp lệ cho H.264 trên nzm"
    if info.duration <= 0.1:
        return False, "thời lượng video quá ngắn"
    if normalize_fps(info.fps or 30.0) is None:
        return False, f"tốc độ khung hình {info.fps:.2f} fps không chuẩn trên nzm"

    if style.pos_x is not None:
        if abs(style.pos_x - 50.0) > 8.0:
            return False, "vị trí tự do lệch tâm ngang (nzm chỉ căn giữa ngang)"
    elif style.align not in (2, 5, 8):
        return False, "căn lề trái/phải (nzm chỉ căn giữa ngang)"

    return True, ""


# ---------------------------------------------------------------- dựng SRT & timeline JSON
def _ts_srt(t: float) -> str:
    ms = max(0, round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_nzm_srt(
    captions: list[Caption],
    path: str | Path,
    style: Style,
    mode: str,
    linger: float = 0.4,
    mark_lyrics: bool = True,
) -> None:
    """Ghi file `.srt` tối ưu cho `nzm`: giữ nguyên mốc từng từ cho `single` và câu/dòng cho `line`/`karaoke`."""
    if mode != "single":
        write_srt(captions, path, style, mark_lyrics=mark_lyrics)
        return

    words = [w for c in captions for w in c.words]
    out: list[str] = []
    for i, w in enumerate(words):
        nxt = words[i + 1].start if i + 1 < len(words) else w.end + 10.0
        end = max(w.end + linger, w.start + 0.25)
        if nxt > w.start:
            end = min(end, nxt)
        txt = w.text.upper() if style.uppercase else w.text
        if mark_lyrics and w.kind == "lyrics":
            txt = f"♪ {txt} ♪"
        out.append(f"{i + 1}\n{_ts_srt(w.start)} --> {_ts_srt(end)}\n{txt}\n")
    Path(path).write_text("\n".join(out), encoding="utf-8")


def _caption_y_and_width(style: Style, w: int, h: int) -> tuple[float, float, float]:
    """Tính `(y, max_width, k)` khớp gần nhất với quy ước `AssBuilder`."""
    portrait = is_portrait(w, h)
    k = min(w, h) / REF * (PORTRAIT_BOOST if portrait else 1.0)
    size_px = max(8.0, min(400.0, style.size * k))

    if style.pos_y is not None:
        # `pos_y` của app là tâm/neo theo % chiều dọc; nzm neo theo đáy khối chữ -> dịch nhẹ theo align.
        y = style.pos_y / 100.0
        if style.align in (4, 5, 6):
            y += (size_px * 0.6) / max(1, h)
        elif style.align in (7, 8, 9):
            y += (size_px * 1.2) / max(1, h)
    elif style.align == 8:
        mv = style.margin_v * k
        y = (mv + size_px * 1.4) / max(1, h)
    elif style.align == 5:
        y = 0.5 + (size_px * 0.6) / max(1, h)
    else:
        mv = style.margin_v * k
        if portrait and style.portrait_safe:
            mv = max(mv, h * PORTRAIT_SAFE_BOTTOM)
        y = 1.0 - (mv / max(1, h))

    # Khi bật hộp nền (backdrop), `nz_text` mở rộng đáy hộp xuống thêm `size_px * 0.3 + stroke_px` dưới neo chữ.
    # Nâng `y` lên tương ứng ở các kiểu neo đáy (align 1/2/3) để đáy hộp nền không tụt xuống đè watermark / chữ phía dưới.
    if style.box and style.align in (1, 2, 3):
        size_nzm = max(8.0, min(400.0, style.size * k * ASS_SIZE_SCALE))
        stroke_px = 0.0 if style.outline <= 0 else max(0.0, min(40.0, style.outline * k))
        backdrop_bottom_pad = size_nzm * 0.3 + stroke_px
        y -= backdrop_bottom_pad / max(1, h)

    y = max(0.05, min(0.98, y))
    max_w = max(0.25, min(0.98, (w - 2.0 * style.margin_h * k) / max(1, w)))
    return round(y, 4), round(max_w, 4), k


def _font_spec(style: Style) -> str:
    """Gắn hậu tố Bold / Italic để `nz_text` chọn đúng mặt chữ đậm/nghiêng."""
    f = (style.font or "Arial").strip() or "Arial"
    low = f.lower()
    if low.endswith((".ttf", ".otf", ".ttc")) or "\\" in f or "/" in f:
        return f
    if style.bold and style.italic:
        return f if low.endswith((" bold italic", " italic bold")) else f"{f} Bold Italic"
    if style.bold:
        return f if low.endswith(" bold") else f"{f} Bold"
    if style.italic:
        return f if low.endswith(" italic") else f"{f} Italic"
    return f


def build_timeline(
    video: str | Path,
    info: media.MediaInfo,
    srt_path: str | Path,
    out_video: str | Path,
    style: Style,
    mode: str,
    enc,
    audio_wav: Optional[str | Path] = None,
) -> tuple[dict, list[str]]:
    """Tạo dict timeline JSON chuẩn cho `nzm run` cùng danh sách ghi chú các điểm gần đúng (nếu có)."""
    w, h = info.width, info.height
    fps = normalize_fps(info.fps or 30.0) or 30.0
    fps_val: int | float = int(fps) if float(fps).is_integer() else fps
    y, max_w, k = _caption_y_and_width(style, w, h)
    size_px = round(max(8.0, min(400.0, style.size * k * ASS_SIZE_SCALE)), 2)
    stroke_px = 0.0 if (style.box and style.outline <= 0) else round(max(0.0, min(40.0, style.outline * k)), 2)

    notes: list[str] = []
    if style.anim != "none":
        notes.append(f"nzm chưa hỗ trợ hiệu ứng vào `{style.anim}` (chữ hiện trực tiếp)")
    if not style.box and _normalize_hex(style.outline_color, "#000000") != "#000000" and style.outline > 0:
        notes.append(f"nzm vẽ viền màu đen thay vì {style.outline_color}")
    if abs(style.spacing) > 0.1:
        notes.append("nzm bỏ qua giãn chữ tùy chỉnh")

    timeline: dict = {
        "name": Path(out_video).stem or "caption_video",
        "output": str(Path(out_video).resolve()),
        "video": {
            "width": w,
            "height": h,
            "fps": fps_val,
            "video_bitrate_kbps": _bitrate_kbps(w, h, fps, enc.quality),
            "audio_bitrate_kbps": 192,
            "background": "#000000",
        },
        "scenes": [
            {
                "video": str(Path(video).resolve()),
                "duration": round(float(info.duration), 6),
                "fit": "cover",
            }
        ],
        "captions": {
            "srt": str(Path(srt_path).resolve()),
            "font": _font_spec(style),
            "size_px": size_px,
            "color": _normalize_hex(style.color, "#FFFFFF"),
            "highlight": _normalize_hex(style.highlight, "#FFD400"),
            "karaoke": mode == "karaoke",
            "stroke_px": stroke_px,
            "y": y,
            "max_width": max_w,
            "backdrop": bool(style.box),
        },
    }
    if audio_wav is not None:
        timeline["audio"] = {"voice": str(Path(audio_wav).resolve())}

    return timeline, notes


# ---------------------------------------------------------------- chạy nzm
def _extract_stereo_wav(
    video: str | Path,
    out_wav: Path,
    duration: float,
    channels: int = 2,
    progress: media.ProgressCb = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> None:
    """Tách luồng âm thanh ra WAV 48kHz (giữ nguyên 1/2 kênh để tránh `-ac 2` hạ -3 dB pan-law trên nguồn mono)."""
    args = [
        "-i", str(Path(video).resolve()),
        "-map", "0:a:0",
        "-vn",
        "-ar", "48000",
        "-c:a", "pcm_s16le",
    ]
    if channels > 2:
        args += ["-ac", "2"]
    args.append(str(out_wav))
    media.run_ffmpeg(args, duration=duration, progress=progress, should_stop=should_stop)


def render(
    video: str | Path,
    captions: list[Caption],
    out_video: str | Path,
    style: Style,
    mode: str = "line",
    enc=None,
    seg: Optional[SegmentOptions] = None,
    mark_lyrics: bool = True,
    progress: media.ProgressCb = None,
    should_stop: Optional[Callable[[], bool]] = None,
    info: Optional[media.MediaInfo] = None,
) -> dict:
    """Khắc phụ đề vào video bằng `nzm`.

    Trả `{"encoder": mô tả, "notes": [...], "seconds": thời gian}`.
    Lỗi -> `RuntimeError`; hủy -> `media.FFmpegCancelled`.
    """
    exe = find_nzm()
    if exe is None:
        raise RuntimeError("không tìm thấy nzm.exe")
    if info is None:
        info = media.probe(video)

    out_path = Path(out_video).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    linger = (seg or SegmentOptions()).linger

    def _emit(pct: float) -> None:
        if progress:
            progress(min(1.0, max(0.0, pct)))

    t_start = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="nzcap_nzm_") as tmp_s:
        tmp = Path(tmp_s)
        srt_path = tmp / "sub.srt"
        write_nzm_srt(captions, srt_path, style, mode=mode, linger=linger, mark_lyrics=mark_lyrics)

        audio_wav: Optional[Path] = None
        if info.audio:
            if should_stop and should_stop():
                raise media.FFmpegCancelled("Đã huỷ quá trình xuất video.")
            audio_wav = tmp / "audio.wav"
            _extract_stereo_wav(
                video,
                audio_wav,
                duration=info.duration,
                channels=info.audio[0].channels if info.audio else 2,
                progress=(lambda p: _emit(0.08 * p)) if progress else None,
                should_stop=should_stop,
            )

        timeline, notes = build_timeline(video, info, srt_path, out_path, style, mode, enc, audio_wav=audio_wav)
        tl_path = tmp / "timeline.json"
        tl_path.write_text(json.dumps(timeline, ensure_ascii=False, indent=1), encoding="utf-8")

        proc = subprocess.Popen(
            [str(exe), "run", str(tl_path)],
            cwd=tmp_s,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_NO_WINDOW,
        )
        cancelled = threading.Event()
        finished = threading.Event()

        def watch() -> None:
            while not finished.wait(0.2):
                if should_stop and should_stop():
                    cancelled.set()
                    proc.terminate()
                    return

        threading.Thread(target=watch, daemon=True).start()

        lines: list[str] = []
        _emit(0.08)
        try:
            for raw in proc.stdout:  # type: ignore[union-attr]
                line = raw.rstrip()
                lines.append(line)
                m = _PROGRESS.search(line)
                if m:
                    p = int(m.group(1)) / 100.0
                    _emit(0.08 + 0.92 * p)
            rc = proc.wait()
        finally:
            finished.set()
            if proc.poll() is None:
                proc.kill()
            proc.stdout.close()  # type: ignore[union-attr]

    if cancelled.is_set():
        out_path.unlink(missing_ok=True)
        raise media.FFmpegCancelled("Đã huỷ quá trình xuất video.")
    if rc != 0:
        out_path.unlink(missing_ok=True)
        tail = [x for x in lines if x.strip()][-6:]
        raise RuntimeError(f"nzm lỗi (mã {rc}): " + " | ".join(tail))
    if not out_path.is_file() or out_path.stat().st_size == 0:
        raise RuntimeError("nzm chạy xong nhưng không thấy file video")

    _emit(1.0)
    desc = "nzm"
    for x in lines:
        m = _BACKEND.search(x)
        if m:
            desc = "nzm · " + " · ".join(p.strip() for p in (m.group(1), m.group(2), m.group(3)) if p)
            break
    return {"encoder": desc, "notes": notes, "seconds": round(time.perf_counter() - t_start, 1)}
