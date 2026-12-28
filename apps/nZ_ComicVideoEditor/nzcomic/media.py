"""Xử lý đa phương tiện: FFmpeg, PyAV, dò khoảng lặng giọng đọc (VAD) và quét thư mục kéo thả."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from .config import app_root_dir

ProgressCb = Optional[Callable[[float], None]]
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg", ".opus", ".wma"}
TEXT_EXTS = {".txt", ".md"}

_ffmpeg_cached: str | None = None
_encoder_cache: dict[str, bool] = {}


def ffmpeg_exe() -> str:
    """Ưu tiên ffmpeg đóng gói cục bộ -> PATH -> imageio-ffmpeg dùng chung."""
    global _ffmpeg_cached
    if _ffmpeg_cached:
        return _ffmpeg_cached
    local = app_root_dir() / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if local.is_file():
        _ffmpeg_cached = str(local)
    elif shutil.which("ffmpeg"):
        _ffmpeg_cached = shutil.which("ffmpeg") or "ffmpeg"
    else:
        import imageio_ffmpeg

        _ffmpeg_cached = imageio_ffmpeg.get_ffmpeg_exe()
    return _ffmpeg_cached


def natural_key(path_or_name: str | Path) -> list[int | str]:
    """Sắp xếp tự nhiên kiểu con người: 1.png, 2.png, ..., 9.png, 10.png, 25.png."""
    name = path_or_name.name if isinstance(path_or_name, Path) else os.path.basename(path_or_name)
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", name)]


def list_images_natural(folder_or_files: str | Path | list[str | Path]) -> list[Path]:
    if isinstance(folder_or_files, (str, Path)):
        p = Path(folder_or_files)
        if p.is_dir():
            imgs = [f for f in p.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_EXTS]
            return sorted(imgs, key=natural_key)
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
            return [p]
        return []
    files = [Path(x) for x in folder_or_files if Path(x).is_file() and Path(x).suffix.lower() in IMAGE_EXTS]
    return sorted(files, key=natural_key)


@dataclass
class DiscoveredInputs:
    images: list[Path]
    image_dir: Optional[Path]
    audio_path: Optional[Path]
    script_path: Optional[Path]


def discover_project_inputs(dropped_paths: list[str | Path]) -> DiscoveredInputs:
    """Nhận diện thông minh khi người dùng kéo thả 1 thư mục tổng (VD: NuHoangMeo) hoặc nhiều tệp lẻ."""
    images: list[Path] = []
    image_dir: Optional[Path] = None
    audios: list[Path] = []
    scripts: list[Path] = []

    for raw in dropped_paths:
        p = Path(raw)
        if not p.exists():
            continue
        if p.is_file():
            ext = p.suffix.lower()
            if ext in IMAGE_EXTS:
                images.append(p)
            elif ext in AUDIO_EXTS:
                audios.append(p)
            elif ext in TEXT_EXTS:
                scripts.append(p)
        elif p.is_dir():
            # Kiểm tra xem bản thân thư mục là thư mục ảnh hay thư mục dự án tổng
            direct_imgs = [f for f in p.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_EXTS]
            direct_auds = [f for f in p.iterdir() if f.is_file() and f.suffix.lower() in AUDIO_EXTS]
            direct_txts = [
                f for f in p.iterdir()
                if f.is_file() and f.suffix.lower() in TEXT_EXTS and f.name.lower() != "readme.md"
            ]
            audios.extend(sorted(direct_auds, key=lambda x: x.stat().st_size, reverse=True))
            scripts.extend(sorted(direct_txts, key=lambda x: x.stat().st_size, reverse=True))

            # Tìm thư mục con chứa ảnh (Image, Images, Anh, Comic, Frames...)
            sub_img_dirs = []
            for sub in sorted(p.iterdir(), key=natural_key):
                if sub.is_dir() and not sub.name.startswith("."):
                    sub_imgs = [f for f in sub.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_EXTS]
                    if sub_imgs:
                        sub_img_dirs.append((len(sub_imgs), sub, sub_imgs))
            if sub_img_dirs and len(direct_imgs) < sub_img_dirs[0][0]:
                sub_img_dirs.sort(key=lambda t: t[0], reverse=True)
                image_dir = sub_img_dirs[0][1]
                images.extend(sub_img_dirs[0][2])
            elif direct_imgs:
                image_dir = p
                images.extend(direct_imgs)

    # Khử trùng lặp và sắp xếp tự nhiên cho ảnh
    seen = set()
    uniq_imgs = []
    for im in sorted(images, key=natural_key):
        rp = str(im.resolve()).lower()
        if rp not in seen:
            seen.add(rp)
            uniq_imgs.append(im)

    if uniq_imgs and image_dir is None:
        image_dir = uniq_imgs[0].parent

    return DiscoveredInputs(
        images=uniq_imgs,
        image_dir=image_dir,
        audio_path=audios[0] if audios else None,
        script_path=scripts[0] if scripts else None,
    )


@dataclass
class AudioInfo:
    path: str
    duration: float
    codec: str = ""
    sample_rate: int = 0
    channels: int = 0


def probe_audio(path: str | Path) -> AudioInfo:
    import av

    p = str(path)
    with av.open(p) as container:
        dur = float(container.duration / 1_000_000) if container.duration else 0.0
        astream = next(iter(container.streams.audio), None)
        if astream is None:
            raise ValueError(f"Tệp không có luồng âm thanh hợp lệ: {p}")
        cc = astream.codec_context
        if not dur and astream.duration and astream.time_base:
            dur = float(astream.duration * astream.time_base)
        return AudioInfo(
            path=p,
            duration=dur,
            codec=cc.name or "",
            sample_rate=cc.sample_rate or 0,
            channels=cc.channels or 0,
        )


class FFmpegError(RuntimeError):
    pass


class FFmpegCancelled(Exception):
    pass


def run_ffmpeg(
    args: list[str],
    duration: float = 0.0,
    progress: ProgressCb = None,
    cwd: str | None = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> None:
    cmd = [ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats", *args]
    with tempfile.TemporaryFile() as err_file:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=err_file,
            cwd=cwd,
            creationflags=CREATE_NO_WINDOW,
        )
        assert proc.stdout is not None
        for raw in proc.stdout:
            if should_stop and should_stop():
                proc.kill()
                proc.wait()
                raise FFmpegCancelled("Đã huỷ tiến trình xuất video.")
            line = raw.decode("utf-8", "replace").strip()
            if progress and duration > 0 and line.startswith("out_time_us="):
                try:
                    us = int(line.split("=", 1)[1])
                    if us >= 0:
                        progress(min(1.0, max(0.0, us / 1e6 / duration)))
                except ValueError:
                    pass
        rc = proc.wait()
        if rc != 0:
            err_file.seek(0)
            tail = err_file.read().decode("utf-8", "replace").strip().splitlines()[-18:]
            raise FFmpegError(f"FFmpeg báo lỗi (mã {rc}):\n" + "\n".join(tail))
    if progress:
        progress(1.0)


def extract_wav_16k(
    audio_path: str | Path,
    out_wav: str | Path,
    duration: float = 0.0,
    progress: ProgressCb = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> Path:
    out = Path(out_wav)
    run_ffmpeg(
        ["-i", str(audio_path), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out)],
        duration=duration,
        progress=progress,
        should_stop=should_stop,
    )
    return out


def read_wav_mono_16k(wav_path: str | Path) -> np.ndarray:
    with wave.open(str(wav_path), "rb") as w:
        raw = w.readframes(w.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


@dataclass
class SilenceSpan:
    start: float
    end: float
    mid: float
    duration: float
    rms: float


def detect_silences(
    samples: np.ndarray,
    sr: int = 16000,
    min_silence_sec: float = 0.22,
    hop_sec: float = 0.02,
) -> tuple[list[SilenceSpan], np.ndarray, float]:
    """Dò toàn bộ khoảng nghỉ giữa các câu đọc để đặt điểm chuyển cảnh êm tự nhiên."""
    hop = max(1, int(sr * hop_sec))
    n_frames = len(samples) // hop
    if n_frames <= 4:
        return [], np.zeros(1, dtype=np.float32), hop_sec

    trimmed = samples[: n_frames * hop].reshape(n_frames, hop)
    rms = np.sqrt(np.mean(trimmed * trimmed, axis=1) + 1e-12)

    # Ngưỡng thích ứng theo phân vị năng lượng giọng đọc
    active_p = float(np.percentile(rms, 75))
    floor_p = float(np.percentile(rms, 15))
    thresh = max(0.004, min(0.028, floor_p * 1.8 + active_p * 0.08))

    is_silent = rms <= thresh
    min_frames = max(2, int(round(min_silence_sec / hop_sec)))

    spans: list[SilenceSpan] = []
    i = 0
    while i < n_frames:
        if not is_silent[i]:
            i += 1
            continue
        j = i + 1
        while j < n_frames and is_silent[j]:
            j += 1
        if (j - i) >= min_frames:
            st = round(i * hop_sec, 3)
            en = round(j * hop_sec, 3)
            mid = round((st + en) * 0.5, 3)
            mean_rms = float(np.mean(rms[i:j]))
            spans.append(SilenceSpan(start=st, end=en, mid=mid, duration=round(en - st, 3), rms=mean_rms))
        i = j

    return spans, rms, hop_sec


def snap_to_silence(
    target_sec: float,
    silences: list[SilenceSpan],
    rms: np.ndarray,
    hop_sec: float,
    min_bound: float,
    max_bound: float,
    window_sec: float = 0.85,
) -> float:
    """Dịch nhẹ điểm chuyển ảnh vào đúng khoảng nghỉ lấy hơi gần nhất trong phạm vi ±window_sec."""
    lo = max(min_bound, target_sec - window_sec)
    hi = min(max_bound, target_sec + window_sec)
    if hi <= lo:
        return round(target_sec, 3)

    best_t = target_sec
    best_score = -1e9
    for sp in silences:
        if sp.end < lo or sp.start > hi:
            continue
        cand = min(hi, max(lo, sp.mid))
        dist_pen = abs(cand - target_sec) / max(0.1, window_sec)
        dur_bonus = min(0.8, sp.duration) * 1.4
        score = dur_bonus - 0.75 * dist_pen
        if score > best_score:
            best_score = score
            best_t = cand

    if best_score > -1e8:
        return round(best_t, 3)

    # Nếu không có khoảng lặng dài, chọn điểm năng lượng RMS thấp nhất xung quanh
    if len(rms) > 4 and hop_sec > 0:
        idx_lo = max(0, int(lo / hop_sec))
        idx_hi = min(len(rms) - 1, int(hi / hop_sec))
        if idx_hi > idx_lo:
            sub = rms[idx_lo : idx_hi + 1]
            rel_min = int(np.argmin(sub))
            return round((idx_lo + rel_min) * hop_sec, 3)

    return round(target_sec, 3)


def has_encoder(name: str) -> bool:
    if name in _encoder_cache:
        return _encoder_cache[name]
    try:
        r = subprocess.run(
            [
                ffmpeg_exe(),
                "-hide_banner",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                "color=black:s=256x256:d=0.1",
                "-frames:v",
                "1",
                "-c:v",
                name,
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            timeout=20,
            creationflags=CREATE_NO_WINDOW,
        )
        ok = r.returncode == 0
    except Exception:
        ok = False
    _encoder_cache[name] = ok
    return ok


def pick_best_encoder(preferred: str = "auto") -> str:
    if preferred and preferred != "auto":
        if has_encoder(preferred):
            return preferred
    if has_encoder("h264_nvenc"):
        return "h264_nvenc"
    return "libx264"
