"""Tách nhạc nền (bỏ giọng gốc) bằng Demucs — chạy trong Python dùng chung của nZ System."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Callable, Optional

from . import proc, env, media, nzm_separate
from .project import Project

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
Log = Optional[Callable[[str], None]]


def _signature(video: str) -> str:
    st = os.stat(video)
    return f"{st.st_size}:{st.st_mtime_ns}"


def extract_music(project: Project, device: str = "auto", force: bool = False, log: Log = None) -> Path:
    """Trả về file wav nhạc không giọng; dùng lại bản đã tách nếu video không đổi."""
    out = project.path("music.wav")
    sig_file = project.path("music.sig")
    sig = _signature(project.video)
    if not force and out.is_file() and sig_file.is_file() and sig_file.read_text(encoding="utf-8") == sig:
        if log:
            log("Dùng lại nhạc nền đã tách.")
        return out
    if nzm_separate.resolve_engine() == "nzm":
        nzm_separate.extract_music_nzm(project.video, out, device=device, log=log)
        sig_file.write_text(sig, encoding="utf-8")
        return out
    py = env.require_python("demucs", "torch", "julius", "numpy")
    worker = Path(__file__).with_name("stems_worker.py")
    def only(line: str) -> bool:  # tiến độ tách nhạc: chỉ log mỗi 20%
        return not line.startswith("Tách nhạc") or int(line.split()[-1].rstrip("%")) % 20 == 0

    tmp = out.with_suffix(".part.wav")
    try:
        rc, tail = proc.stream([str(py), str(worker), project.video, str(tmp), device],
                               env=proc.clean_env(NZTV_FFMPEG_EXE=media.find_ffmpeg()), log=log, line_filter=only)
    except proc.Cancelled:
        tmp.unlink(missing_ok=True)
        raise
    if rc != 0 or not tmp.is_file():
        tmp.unlink(missing_ok=True)
        raise RuntimeError("Tách nhạc nền thất bại (cần demucs + model htdemucs; lần đầu phải có mạng để tải model):\n"
                           + "\n".join(tail))
    os.replace(tmp, out)
    sig_file.write_text(sig, encoding="utf-8")
    return out
