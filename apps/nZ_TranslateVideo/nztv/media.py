"""ffmpeg: tìm file chạy, đọc thông tin video (không cần ffprobe), chạy lệnh có tiến độ."""
from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import proc
from typing import Callable, Optional

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find_ffmpeg() -> str:
    """Thứ tự: NZTV_FFMPEG → ffmpeg trong PATH → imageio-ffmpeg → bản trong shared/ của nZ System."""
    env = os.environ.get("NZTV_FFMPEG", "").strip()
    if env and Path(env).is_file():
        return env
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    from . import env as nzenv

    for root in nzenv.system_roots():
        hits = sorted(glob.glob(str(root / "shared" / "py312" / "Lib" / "site-packages" / "imageio_ffmpeg" / "binaries" / "ffmpeg*")))
        if hits:
            return hits[-1]
    raise RuntimeError("Không tìm thấy ffmpeg. Cài ffmpeg hoặc đặt biến NZTV_FFMPEG.")


def parse_probe(stderr: str) -> dict:
    """Phân tích đầu ra `ffmpeg -i file` thành thông tin cơ bản. Hàm thuần, dễ kiểm thử."""
    info = {
        "duration": 0.0, "width": 0, "height": 0, "fps": 0.0,
        "has_audio": False, "has_video": False, "video_codec": "", "rotation": 0,
        "video_bitrate_kbps": 0,
    }
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
    if m:
        info["duration"] = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    bm_total = re.search(r"Duration:[^\n]*bitrate:\s*(\d+)\s*kb/s", stderr)
    total_kbps = int(bm_total.group(1)) if bm_total else 0
    rot_m = re.search(r"displaymatrix:\s*rotation of\s*(-?\d+(?:\.\d+)?)\s*degrees", stderr)
    if not rot_m:
        rot_m = re.search(r"^\s*rotate\s*:\s*(-?\d+)", stderr, re.MULTILINE)
    if rot_m:
        info["rotation"] = int(round(float(rot_m.group(1)))) % 360
    for line in stderr.splitlines():
        if "Stream #" not in line:
            continue
        if " Video:" in line and not info["has_video"] and "attached pic" not in line:
            info["has_video"] = True
            cm = re.search(r"Video:\s*([a-zA-Z0-9_]+)", line)
            if cm:
                info["video_codec"] = cm.group(1).lower()
            d = re.search(r"(?<![\dx])(\d{2,5})x(\d{2,5})(?![\dx])", line)
            if d:
                info["width"], info["height"] = int(d.group(1)), int(d.group(2))
            f = re.search(r"([\d.]+)\s*fps", line)
            if f:
                info["fps"] = float(f.group(1))
            vb = re.search(r",\s*(\d+)\s*kb/s", line)
            if vb:
                info["video_bitrate_kbps"] = int(vb.group(1))
        elif " Audio:" in line:
            info["has_audio"] = True
    if info["video_bitrate_kbps"] == 0 and total_kbps > 0:
        info["video_bitrate_kbps"] = max(300, total_kbps - (128 if info["has_audio"] else 0))
    return info


def probe(path: str | Path) -> dict:
    r = subprocess.run([find_ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
    info = parse_probe(r.stderr)
    if not info["has_video"] and not info["has_audio"]:
        raise RuntimeError(f"Không đọc được file media: {path}")
    return info


def audio_duration(path: str | Path) -> float:
    return probe(path)["duration"]


def has_encoder(name: str) -> bool:
    """Encoder có trong ffmpeg VÀ thật sự chạy được (NVENC cần driver/GPU phù hợp)."""
    try:
        r = subprocess.run([find_ffmpeg(), "-hide_banner", "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.1",
                            "-frames:v", "1", "-c:v", name, "-f", "null", "-"],
                           capture_output=True, timeout=20, creationflags=_NO_WINDOW)
        return r.returncode == 0
    except Exception:
        return False


def pick_encoder(prefer: str = "auto") -> str:
    if prefer != "auto":
        return prefer
    return "h264_nvenc" if has_encoder("h264_nvenc") else "libx264"


def run(cmd: list[str], cwd: Optional[str] = None, log: Optional[Callable[[str], None]] = None) -> int:
    """Chạy ffmpeg (có thể Dừng), đẩy dòng tiến độ/lỗi ra log; trả mã thoát."""
    rc, tail = proc.stream(cmd, cwd=cwd, log=log, keep=15, line_filter=lambda l: "time=" in l or "rror" in l)
    if rc != 0 and log:
        log("ffmpeg lỗi:\n" + "\n".join(tail))
    return rc
