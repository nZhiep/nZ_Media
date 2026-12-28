"""ffmpeg + đọc thông tin video + tách âm."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

ProgressCb = Optional[Callable[[float], None]]   # nhận tỉ lệ 0..1

from .paths import FROZEN, resource_dir

PROJECT_ROOT = Path(__file__).resolve().parent.parent
_ffmpeg: str | None = None

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def ffmpeg_exe() -> str:
    """Ưu tiên bin/ffmpeg.exe trong dự án → ffmpeg trên PATH → bản đi kèm imageio-ffmpeg."""
    global _ffmpeg
    if _ffmpeg:
        return _ffmpeg
    local = (resource_dir() if FROZEN else PROJECT_ROOT) / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if local.exists():
        _ffmpeg = str(local)
    elif shutil.which("ffmpeg"):
        _ffmpeg = shutil.which("ffmpeg")
    else:
        import imageio_ffmpeg

        _ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    return _ffmpeg


@dataclass
class AudioStream:
    index: int          # thứ tự trong các luồng audio (0:a:N)
    codec: str
    channels: int
    sample_rate: int
    language: str = ""


@dataclass
class MediaInfo:
    path: str
    duration: float
    width: int = 0
    height: int = 0
    fps: float = 0.0
    video_codec: str = ""
    pix_fmt: str = ""
    rotation: int = 0
    audio: list[AudioStream] = field(default_factory=list)

    @property
    def display_size(self) -> tuple[int, int]:
        """Kích thước hiển thị (đã tính xoay của video quay điện thoại)."""
        if self.rotation % 180 != 0:
            return self.height, self.width
        return self.width, self.height


def probe(path: str | os.PathLike) -> MediaInfo:
    import av

    path = str(path)
    with av.open(path) as c:
        dur = float(c.duration / 1_000_000) if c.duration else 0.0
        info = MediaInfo(path=path, duration=dur)
        vs = next(iter(c.streams.video), None)
        if vs is not None:
            cc = vs.codec_context
            info.width, info.height = cc.width, cc.height
            info.video_codec = cc.name
            info.pix_fmt = cc.pix_fmt or ""
            rate = vs.average_rate or vs.guessed_rate
            info.fps = float(rate) if rate else 0.0
            if not dur and vs.duration and vs.time_base:
                info.duration = float(vs.duration * vs.time_base)
            try:   # góc xoay (video điện thoại)
                for frame in c.decode(vs):
                    info.rotation = int(getattr(frame, "rotation", 0) or 0)
                    break
            except Exception:
                pass
        for i, a in enumerate(c.streams.audio):
            ac = a.codec_context
            info.audio.append(AudioStream(
                index=i, codec=ac.name, channels=ac.channels or 0,
                sample_rate=ac.sample_rate or 0,
                language=(a.metadata or {}).get("language", "")))
    return info


class FFmpegError(RuntimeError):
    pass


class FFmpegCancelled(Exception):
    pass


def run_ffmpeg(args: list[str], duration: float = 0.0, progress: ProgressCb = None,
               cwd: str | None = None, should_stop: Optional[Callable[[], bool]] = None) -> None:
    """Chạy ffmpeg, báo tiến độ qua -progress. Lỗi → FFmpegError kèm cuối log."""
    cmd = [ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats", *args]
    with tempfile.TemporaryFile() as err:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, cwd=cwd,
                              creationflags=CREATE_NO_WINDOW) as p:
            assert p.stdout is not None
            try:
                for raw in p.stdout:
                    if should_stop and should_stop():
                        p.kill()
                        p.wait()
                        raise FFmpegCancelled()
                    line = raw.decode("utf-8", "replace").strip()
                    if progress and duration > 0 and line.startswith("out_time_us="):
                        try:
                            us = int(line.split("=", 1)[1])
                        except ValueError:
                            us = None
                        if us is not None:
                            progress(min(1.0, max(0.0, us / 1e6 / duration)))
                code = p.wait()
            except BaseException:
                if p.poll() is None:
                    p.kill()
                    p.wait()
                raise
            if code != 0:
                err.seek(0)
                tail = err.read().decode("utf-8", "replace").strip().splitlines()[-15:]
                raise FFmpegError("ffmpeg lỗi (mã %d):\n%s" % (code, "\n".join(tail)))
    if progress:
        progress(1.0)


def extract_audio(video: str, out_wav: str, audio_index: int = 0, duration: float = 0.0,
                  progress: ProgressCb = None) -> str:
    """Tách âm ra WAV 16kHz mono để phân tích (file gốc không bị thay đổi)."""
    run_ffmpeg(["-i", video, "-map", f"0:a:{audio_index}", "-vn", "-ac", "1", "-ar", "16000",
                "-c:a", "pcm_s16le", out_wav], duration=duration, progress=progress)
    return out_wav


def has_encoder(name: str) -> bool:
    """Thử mã hóa 1 khung hình nhỏ để biết encoder có chạy thật được không (vd NVENC cần GPU)."""
    try:
        r = subprocess.run(
            [ffmpeg_exe(), "-hide_banner", "-nostdin", "-f", "lavfi", "-i",
             "color=black:s=256x256:d=0.1", "-frames:v", "1", "-c:v", name, "-f", "null", "-"],
            capture_output=True, timeout=30, creationflags=CREATE_NO_WINDOW)
        return r.returncode == 0
    except Exception:
        return False
