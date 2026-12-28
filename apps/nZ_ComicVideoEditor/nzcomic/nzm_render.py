"""Luồng dựng video THỨ HAI của nZ ComicVideoEditor: nzm (nZ_Media, Rust) — chọn được, luồng FFmpeg hiện tại vẫn giữ.

classic — luồng hiện tại (render.py): Pillow dàn khung từng trang, rồi mỗi cảnh một lần gọi FFmpeg (Ken Burns), mỗi chuyển
          cảnh thêm một lần (xfade), nối segment + ghép tiếng. Hỗ trợ đủ codec/định dạng.
nzm     — cả dự án thành MỘT file timeline JSON, `nzm run` dựng một lượt: dàn khung + Ken Burns + chuyển cảnh trên GPU
          (D3D11), mã hóa H.264 phần cứng thẳng từ VRAM, ghép tiếng. Không còn hàng trăm lần khởi động ffmpeg.

nzm chỉ đảm nhiệm được một phần tính năng; ngoài phần đó `can_use()` trả lý do và render.py tự dùng luồng classic:
  mp4 + H.264 (auto/NVENC); fit blur_bg/contain_dark/contain_paper/cover (không có "kéo giãn"); âm thanh .wav/.mp3;
  xuất cả dự án (không xem thử N cảnh); không xuất bộ ảnh dàn khung.

Mốc cắt giữ nguyên từng khung với giọng đọc: nzm chồng hai cảnh đúng `duration` giây (start[k] = end[k-1] - duration)
nên độ dài mỗi cảnh được tính lại để vùng chuyển cảnh nằm quanh mốc cắt giống luồng classic.

nzm.exe được tìm theo thứ tự: env NZM_EXE -> <gốc nZ System>\\shared\\nz_media\\nzm.exe (thư viện dùng chung `nz-media`:
`nz runtime install nz-media`, hoặc kéo theo khi cài app này với thành phần "Dựng video bằng nzm") -> bin -> PATH.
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

from . import config, media
from .project import ClipSegment, ComicProject
from .transitions import resolve_xfade_name

ENGINES: list[tuple[str, str]] = [
    ("classic", "Hiện tại (FFmpeg — đủ codec/định dạng)"),
    ("nzm", "nzm mới (GPU, dựng một lượt — MP4 H.264)"),
]
ENV_ENGINE = "NZ_COMIC_ENGINE"
ENV_EXE = "NZM_EXE"

# xfade của FFmpeg -> kiểu chuyển cảnh của nzm (gần nhất; nzm chưa có fade qua đen/trắng, wipe, vòng tròn)
TRANSITION_MAP = {
    "fade": "fade", "dissolve": "fade", "fadeblack": "fade", "fadewhite": "fade",
    "smoothleft": "slide_left", "slideleft": "slide_left", "wipeleft": "slide_left",
    "smoothright": "slide_right", "slideright": "slide_right", "wiperight": "slide_right",
    "slideup": "slide_up", "slidedown": "slide_down",
    "circleopen": "zoom_in",
}
APPROXIMATE = {"fadeblack", "fadewhite", "wipeleft", "wiperight", "circleopen"}   # nzm không có đúng kiểu này
BACKGROUND = {"blur_bg": "blur", "contain_dark": "#0D1017", "contain_paper": "#F2EEE5"}
NATIVE_IMAGE_EXT = {".png", ".jpg", ".jpeg"}
NATIVE_AUDIO_EXT = {".wav", ".mp3"}
BITS_PER_PIXEL = 0.05        # kbps = w*h*fps*bpp/1000 ở CQ 20 (1080p30 ≈ 3.1 Mbps; trang truyện tĩnh nên đủ nét)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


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
    return config.data_root_dir() / "render_engine.json"


def load_engine_pref() -> str:
    """env NZ_COMIC_ENGINE > tệp cài đặt > classic. Chọn nzm mà chưa cài nzm thì trả classic."""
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


# ---------------------------------------------------------------- điều kiện dùng được
def can_use(project: ComicProject, clips: list[ClipSegment], max_clips: Optional[int] = None) -> tuple[bool, str]:
    """(True, "") nếu dựng được bằng nzm; ngược lại (False, lý do ngắn gọn bằng tiếng Việt)."""
    v = project.video
    if not available():
        return False, "chưa cài nzm (nz runtime install nz-media)"
    if project.outputs.export_framed_images:
        return False, "đang bật xuất bộ ảnh dàn khung"
    if max_clips is not None and max_clips < len(project.clips):
        return False, "đang xuất thử một phần số cảnh (nzm luôn lấy cả giọng đọc)"
    if (v.container or "mp4").lower().lstrip(".") != "mp4":
        return False, f"định dạng {v.container} (nzm chỉ ghi MP4)"
    if v.encoder not in ("auto", "h264_nvenc"):
        return False, f"bộ mã hóa {v.encoder} (nzm chỉ ghi H.264)"
    if v.fit_mode not in BACKGROUND and v.fit_mode != "cover":
        return False, f"chế độ dàn trang {v.fit_mode} (nzm chưa có kéo giãn)"
    if not clips:
        return False, "không có cảnh nào"
    if clips[0].start_sec > 0.001:
        return False, "cảnh đầu không bắt đầu từ 0 giây"
    audio = Path(project.audio_path or "")
    if audio.suffix.lower() not in NATIVE_AUDIO_EXT or not audio.is_file():
        return False, f"âm thanh {audio.suffix or '(không có)'} (nzm đọc .wav/.mp3)"
    if v.fps < 15 or v.fps > 60:
        return False, f"fps {v.fps}"
    return True, ""


# ---------------------------------------------------------------- dựng file timeline cho nzm
def _bitrate_kbps(w: int, h: int, fps: int, cq: int) -> int:
    kbps = w * h * fps * BITS_PER_PIXEL / 1000.0 * (2.0 ** ((20 - cq) / 6.0))
    return int(max(1500, min(60000, round(kbps))))


def _ken_burns(mode: str, idx: int, dur: float) -> Optional[dict]:
    eff = mode
    if mode == "alternate":
        eff = "gentle_zoom_in" if idx % 2 == 0 else "gentle_zoom_out"
    base = {"op": "ken_burns", "start": 0.0, "duration": round(dur, 4)}
    if eff == "gentle_zoom_in":
        return {**base, "start_scale": 1.0, "end_scale": 1.06}
    if eff == "gentle_zoom_out":
        return {**base, "start_scale": 1.06, "end_scale": 1.0}
    if eff == "pan_vertical":
        return {**base, "start_scale": 1.08, "end_scale": 1.08, "from_y": 0.0, "to_y": 1.0}
    return None


def build_timeline(project: ComicProject, clips: list[ClipSegment], out_video: str | Path,
                   image_paths: Optional[list[str]] = None) -> tuple[dict, list[str]]:
    """Dự án -> (timeline nzm dạng dict, ghi chú). `image_paths` thay đường dẫn ảnh (vd ảnh đã đổi sang PNG)."""
    w, h = project.video.normalized_size()
    fps = max(15, min(60, int(project.video.fps)))
    total_dur = max(0.5, clips[-1].end_sec - clips[0].start_sec)
    t0 = clips[0].start_sec
    n = len(clips)
    notes: list[str] = []

    # Ranh giới nguyên khung, y hệt render.py (không trôi mili-giây dù dài nhiều giờ)
    cum = [int(round((c.start_sec - t0) * fps)) for c in clips] + [int(round(total_dur * fps))]
    tc = project.transitions
    raw_tf = int(round(max(0.0, tc.duration_sec) * fps))

    tf: list[int] = [0] * max(0, n - 1)        # số khung chuyển cảnh giữa cảnh i và i+1
    kind: list[str] = [""] * max(0, n - 1)
    approx: set[str] = set()
    for i in range(n - 1):
        eff_id = clips[i].transition if clips[i].transition != "default" else tc.transition_type
        xf = resolve_xfade_name(eff_id, i, clips[i + 1].is_new_chapter)
        if xf == "none" or raw_tf < 2:
            continue
        len_a, len_b = cum[i + 1] - cum[i], cum[i + 2] - cum[i + 1]
        f = min(raw_tf, int(len_a * 0.4), int(len_b * 0.4))
        if f < 2:
            continue
        tf[i], kind[i] = f, TRANSITION_MAP.get(xf, "fade")
        if xf in APPROXIMATE:
            approx.add(xf)
    if approx:
        notes.append("nzm dùng kiểu chuyển cảnh gần nhất cho: " + ", ".join(sorted(approx)))

    fit = "cover" if project.video.fit_mode == "cover" else "contain"
    scenes: list[dict] = []
    for i, c in enumerate(clips):
        start_f = cum[i] - (tf[i - 1] // 2 if i > 0 else 0)
        end_f = cum[i + 1] + ((tf[i] - tf[i] // 2) if i < n - 1 else 0)
        dur = (end_f - start_f) / fps
        sc: dict = {"image": str(image_paths[i] if image_paths else c.image_path), "duration": round(dur, 6), "fit": fit}
        if i > 0 and tf[i - 1] > 0:
            sc["transition_in"] = {"type": kind[i - 1], "duration": round(tf[i - 1] / fps, 6)}
        fx: list[dict] = []
        if tc.ken_burns != "none" and (end_f - start_f) > 2:
            kb = _ken_burns(tc.ken_burns, i, dur)
            if kb:
                fx.append(kb)
        if i == 0 and tc.fade_in_start and dur > 0.5:
            fx.append({"op": "fade_in", "duration": 0.45})
        if i == n - 1 and tc.fade_out_end and dur > 0.7:
            fx.append({"op": "fade_out", "duration": 0.55})
        if fx:
            sc["effects"] = fx
        scenes.append(sc)

    timeline = {
        "name": project.output_basename or "comic_video",
        "output": str(out_video),
        "video": {
            "width": w, "height": h, "fps": fps,
            "video_bitrate_kbps": _bitrate_kbps(w, h, fps, project.video.quality_cq),
            "audio_bitrate_kbps": 192,
            "background": BACKGROUND.get(project.video.fit_mode, "blur"),
        },
        "audio": {"voice": str(Path(project.audio_path).resolve())},
        "scenes": scenes,
    }
    return timeline, notes


# ---------------------------------------------------------------- chạy nzm
_PROGRESS = re.compile(r"(\d+)%\s*\((\d+)/(\d+)\s*khung\)")
_BACKEND = re.compile(r"backend dựng khung:\s*(\w+)(?:\s*\(([^)]*)\))?(?:,\s*mã hóa:\s*(.+))?")


def _prepare_images(clips: list[ClipSegment], tmp: Path) -> list[str]:
    """nzm đọc png/jpg. Ảnh khác (webp, bmp...) được đổi sang PNG tạm; mỗi ảnh chỉ đổi một lần."""
    out: list[str] = []
    done: dict[str, str] = {}
    for c in clips:
        p = Path(c.image_path)
        if p.suffix.lower() in NATIVE_IMAGE_EXT:
            out.append(str(p.resolve()))
            continue
        key = str(p.resolve())
        if key not in done:
            from PIL import Image

            dst = tmp / f"img_{len(done):04d}.png"
            with Image.open(p) as im:
                im.convert("RGB").save(dst, format="PNG", compress_level=1)
            done[key] = str(dst)
        out.append(done[key])
    return out


def render(project: ComicProject, clips: list[ClipSegment], out_video: str | Path,
           status: Optional[Callable[[str, float], None]] = None,
           should_stop: Optional[Callable[[], bool]] = None) -> dict:
    """Dựng video bằng nzm. Trả {"encoder": mô tả, "notes": [...], "seconds": thời gian}. Lỗi -> RuntimeError; huỷ -> FFmpegCancelled."""
    exe = find_nzm()
    if exe is None:
        raise RuntimeError("không tìm thấy nzm.exe")
    out_video = Path(out_video)
    out_video.parent.mkdir(parents=True, exist_ok=True)

    def notify(msg: str, pct: float) -> None:
        if status:
            status(msg, pct)

    t_start = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="nzcomic_nzm_") as tmp_s:
        tmp = Path(tmp_s)
        notify("Chuẩn bị ảnh & timeline cho nzm...", 0.05)
        imgs = _prepare_images(clips, tmp)
        timeline, notes = build_timeline(project, clips, out_video, imgs)
        tl_path = tmp / "timeline.json"
        tl_path.write_text(json.dumps(timeline, ensure_ascii=False, indent=1), encoding="utf-8")

        proc = subprocess.Popen(
            [str(exe), "run", str(tl_path)], cwd=tmp_s, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", creationflags=_NO_WINDOW,
        )
        cancelled = threading.Event()
        finished = threading.Event()

        def watch() -> None:        # nzm chỉ in tiến độ mỗi 10%: theo dõi nút Huỷ riêng để dừng nhanh
            while not finished.wait(0.2):
                if should_stop and should_stop():
                    cancelled.set()
                    proc.terminate()
                    return
        threading.Thread(target=watch, daemon=True).start()

        lines: list[str] = []
        notify("Đang dựng video bằng nzm (GPU)...", 0.08)
        try:
            for raw in proc.stdout:     # type: ignore[union-attr]
                line = raw.rstrip()
                lines.append(line)
                m = _PROGRESS.search(line)
                if m:
                    p = int(m.group(1)) / 100.0
                    notify(f"Đang dựng video bằng nzm ({m.group(1)}% — {m.group(2)}/{m.group(3)} khung)...", 0.08 + 0.9 * p)
            rc = proc.wait()
        finally:
            finished.set()
            if proc.poll() is None:
                proc.kill()
            proc.stdout.close()     # type: ignore[union-attr]

    if cancelled.is_set():
        out_video.unlink(missing_ok=True)
        raise media.FFmpegCancelled("Đã huỷ quá trình kết xuất video.")
    if rc != 0:
        tail = [x for x in lines if x.strip()][-6:]
        raise RuntimeError(f"nzm lỗi (mã {rc}): " + " | ".join(tail))
    if not out_video.is_file() or out_video.stat().st_size == 0:
        raise RuntimeError("nzm chạy xong nhưng không thấy file video")

    desc = "nzm"
    for x in lines:
        m = _BACKEND.search(x)
        if m:
            desc = "nzm · " + " · ".join(p.strip() for p in (m.group(1), m.group(2), m.group(3)) if p)
            break
    return {"encoder": desc, "notes": notes, "seconds": round(time.perf_counter() - t_start, 1)}
