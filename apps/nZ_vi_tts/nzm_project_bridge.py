"""Cầu nối `nZ_vi_tts` (Đọc Việt) ↔ gói dự án thống nhất `*.nzmproject/`."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

_APP_DIR = Path(__file__).resolve().parent


def _ensure_sdk_on_path() -> None:
    here = Path(__file__).resolve()
    candidates: list[Path] = []
    for parent in here.parents:
        sc = parent / "shared_code"
        if (sc / "nz_media_sdk").is_dir():
            candidates.append(sc)
            break
    for env_key in ("NZ_MEDIA_ROOT", "NZ_SYSTEM_ROOT"):
        val = os.environ.get(env_key, "").strip()
        if val:
            sc = Path(val) / "shared_code"
            if (sc / "nz_media_sdk").is_dir():
                candidates.append(sc)
    for sc in candidates:
        s = str(sc)
        if s not in sys.path:
            sys.path.insert(0, s)


_ensure_sdk_on_path()

from nz_media_sdk.project import NzmProject  # noqa: E402

_INVALID_NAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _safe_filename(raw: str) -> str:
    cleaned = _INVALID_NAME_RE.sub("_", str(raw).strip()).strip(" .")
    return cleaned or "seg"


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, target)


def _default_synth(seg: dict[str, Any], out_wav: Path) -> None:
    """Tổng hợp giọng mặc định qua `nzm_tts` / `tts_engine` cục bộ."""
    app_str = str(_APP_DIR)
    if app_str not in sys.path:
        sys.path.insert(0, app_str)

    text = str(seg.get("dst_text") or seg.get("src_text") or "").strip()
    if not text:
        raise ValueError(f"Segment {seg.get('id')} không có văn bản để đọc.")
    voice_id = str(seg.get("speaker") or "mai_anh").strip() or "mai_anh"

    mp3_bytes: bytes | None = None
    try:
        import nzm_tts

        if nzm_tts.active():
            mp3_bytes = nzm_tts.synthesize_mp3(text, voice_id)
    except Exception:
        mp3_bytes = None

    if mp3_bytes is None:
        import tts_engine

        mp3_bytes = tts_engine.synthesize_mp3(text, voice_id)

    if not mp3_bytes:
        raise RuntimeError(f"Không nhận được dữ liệu âm thanh cho segment {seg.get('id')}.")

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        out_wav.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="nzm_vitts_") as td:
            tmp_mp3 = Path(td) / "in.mp3"
            tmp_wav = out_wav.with_name(out_wav.name + ".tmp.wav")
            tmp_mp3.write_bytes(mp3_bytes)
            proc = subprocess.run(
                [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(tmp_mp3), str(tmp_wav)],
                capture_output=True,
                text=True,
                creationflags=_NO_WINDOW,
            )
            if proc.returncode != 0 or not tmp_wav.is_file():
                raise RuntimeError(f"Chuyển MP3→WAV thất bại: {proc.stderr.strip()}")
            os.replace(tmp_wav, out_wav)
    else:
        _atomic_write_bytes(out_wav, mp3_bytes)


def pending_tts_segments(project_dir: str | Path) -> list[dict[str, Any]]:
    """Trả về danh sách các segment có bước `voice` đang bẩn trong `*.nzmproject/`."""
    proj = NzmProject.open(project_dir)
    dirty_segments = proj.dirty_report().get("dirty_segments") or {}
    return [
        dict(seg)
        for seg in proj.segments
        if "voice" in (dirty_segments.get(seg["id"]) or [])
    ]


def synthesize_dirty_segments(
    project_dir: str | Path,
    *,
    synth_fn: Callable[[dict[str, Any], Path], Any] | None = None,
) -> dict[str, Any]:
    """CHỈ tổng hợp các segment đang bẩn `voice` và bỏ qua mọi segment đã sạch."""
    proj = NzmProject.open(project_dir)
    synthesized: list[str] = []
    skipped: list[str] = []
    files: list[str] = []
    fn = synth_fn if synth_fn is not None else _default_synth

    with proj.lock():
        proj.ensure_layout()
        dirty_segments = proj.dirty_report().get("dirty_segments") or {}
        for seg in proj.segments:
            sid = str(seg["id"])
            reasons = dirty_segments.get(sid) or []
            if "voice" not in reasons:
                skipped.append(sid)
                continue

            safe_id = _safe_filename(sid)
            rel_voice = f"voices/seg_{safe_id}.wav"
            out_wav = proj.project_dir / "voices" / f"seg_{safe_id}.wav"
            out_wav.parent.mkdir(parents=True, exist_ok=True)

            result = fn(dict(seg), out_wav)
            if not out_wav.is_file() and isinstance(result, (bytes, bytearray)):
                _atomic_write_bytes(out_wav, bytes(result))
            if not out_wav.is_file():
                raise FileNotFoundError(f"Hàm tổng hợp không tạo ra file giọng: {out_wav}")

            seg["voice_file"] = rel_voice
            proj.mark_step_clean("voice", segment_id=sid)
            synthesized.append(sid)
            files.append(rel_voice)

        if synthesized:
            proj.save()

    return {
        "project_file": str(proj.project_file),
        "synthesized": synthesized,
        "skipped": skipped,
        "files": files,
        "count": len(synthesized),
    }
