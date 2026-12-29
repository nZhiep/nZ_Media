"""Cầu nối `nZ_vi_tts` (Đọc Việt) ↔ gói dự án thống nhất `*.nzmproject/`."""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import wave
from pathlib import Path
from typing import Any, Callable

_APP_DIR = Path(__file__).resolve().parent
_MEDIA_ROOT = _APP_DIR.parents[1]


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


def _norm_key(val: str) -> str:
    return unicodedata.normalize("NFC", str(val or "")).strip().casefold()


def find_ffmpeg() -> str | None:
    """Tìm FFmpeg trên PATH hoặc trong gói `imageio_ffmpeg` đi kèm NZM."""
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg  # noqa: PLC0415

        bundled = imageio_ffmpeg.get_ffmpeg_exe()
        if bundled and Path(bundled).is_file():
            return str(bundled)
    except Exception:
        pass
    return None


def validate_pcm_wav_bytes(data: bytes) -> None:
    """Xác minh byte buffer là WAV PCM16 hợp lệ (bắt đầu RIFF/WAVE, có frame)."""
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("Dữ liệu âm thanh không phải chuẩn RIFF/WAVE hợp lệ.")
    with wave.open(io.BytesIO(data), "rb") as wf:
        if wf.getsampwidth() != 2 or wf.getnchannels() < 1 or wf.getframerate() <= 0 or wf.getnframes() <= 0:
            raise ValueError("File WAV không đúng định dạng PCM16 có dữ liệu.")


def is_valid_pcm_wav_file(path: Path) -> bool:
    """Kiểm tra file `.wav` trên đĩa có đúng chuẩn RIFF/WAVE PCM16 hay không."""
    if not path.is_file():
        return False
    try:
        with open(path, "rb") as fh:
            hdr = fh.read(12)
        if len(hdr) < 12 or hdr[:4] != b"RIFF" or hdr[8:12] != b"WAVE":
            return False
        with wave.open(str(path), "rb") as wf:
            return (
                wf.getsampwidth() == 2
                and wf.getnchannels() >= 1
                and wf.getframerate() > 0
                and wf.getnframes() > 0
            )
    except Exception:
        return False


def _load_voice_catalog() -> tuple[dict[str, Any], Callable[[str, dict[str, Any]], str | None]]:
    tools_dir = _MEDIA_ROOT / "tools"
    if str(tools_dir) not in sys.path:
        sys.path.insert(0, str(tools_dir))
    try:
        import tts_dml  # noqa: PLC0415

        voices = tts_dml.load_all_voices(tts_dml._collect_data_dirs())
        return voices, tts_dml.resolve_voice_id
    except Exception:
        if str(_APP_DIR) not in sys.path:
            sys.path.insert(0, str(_APP_DIR))
        import tts_engine  # noqa: PLC0415

        voices = tts_engine.load_all_voices()

        def _fallback_resolve(v: str, av: dict[str, Any]) -> str | None:
            vl = _norm_key(v)
            for vid, prof in av.items():
                if _norm_key(vid) == vl or _norm_key(str(prof.get("base", ""))) == vl:
                    return vid
            return None

        return voices, _fallback_resolve


def resolve_segment_voice(
    proj: NzmProject | None,
    seg: dict[str, Any],
    *,
    default_voice: str = "mai_anh",
    voices_catalog: tuple[dict[str, Any], Callable[[str, dict[str, Any]], str | None]] | None = None,
) -> dict[str, Any]:
    """Ánh xạ `speaker` / bảng nhân vật sang `voice_id` hợp lệ và kiểm tra xung đột."""
    all_voices, resolve_fn = voices_catalog or _load_voice_catalog()
    sid = str(seg.get("id") or "?")
    explicit_vid = str(seg.get("voice_id") or "").strip()
    speaker = str(seg.get("speaker") or "").strip()

    def _must_valid_voice(raw_vid: str, context: str) -> str:
        vid = resolve_fn(raw_vid, all_voices)
        if not vid:
            raise ValueError(f"Segment {sid} ({context}): mã giọng không hợp lệ {raw_vid!r}.")
        return vid

    if explicit_vid:
        return {
            "voice_id": _must_valid_voice(explicit_vid, "voice_id"),
            "tone": str(seg.get("tone") or "goc").strip() or "goc",
            "speed": float(seg.get("speed") or 1.0),
            "ref_audio": str(seg.get("ref_audio") or "").strip() or None,
        }

    if not speaker:
        return {
            "voice_id": _must_valid_voice(default_voice, "mặc định"),
            "tone": str(seg.get("tone") or "goc").strip() or "goc",
            "speed": float(seg.get("speed") or 1.0),
            "ref_audio": None,
        }

    chars = proj.characters if (proj is not None and isinstance(proj.characters, dict)) else {}
    spk_norm = _norm_key(speaker)
    matched: list[tuple[str, dict[str, Any]]] = []
    for key, c in chars.items():
        if not isinstance(c, dict):
            continue
        c_id = str(c.get("id") or key).strip()
        c_name = str(c.get("name") or c.get("ten") or "").strip()
        if _norm_key(key) == spk_norm or _norm_key(c_id) == spk_norm or (c_name and _norm_key(c_name) == spk_norm):
            matched.append((str(key), c))

    if len(matched) > 1:
        keys = ", ".join(k for k, _ in matched)
        raise ValueError(f"Segment {sid}: tên nhân vật {speaker!r} bị trùng trong bảng nhân vật ({keys}).")

    if len(matched) == 1:
        char_key, c = matched[0]
        raw_voice = str(c.get("voice_id") or c.get("giong") or "").strip()
        if not raw_voice:
            raise ValueError(f"Segment {sid}: nhân vật {speaker!r} ({char_key}) chưa cấu hình voice_id.")
        vid = _must_valid_voice(raw_voice, f"nhân vật {speaker!r}")
        return {
            "voice_id": vid,
            "tone": str(c.get("tone") or c.get("sac_thai") or "goc").strip() or "goc",
            "speed": float(c.get("speed") or 1.0),
            "ref_audio": str(c.get("ref_audio") or "").strip() or None,
        }

    # Không có bản ghi nhân vật khớp -> chỉ chấp nhận nếu speaker chính là voice_id hợp lệ.
    vid = resolve_fn(speaker, all_voices)
    if not vid:
        raise ValueError(
            f"Segment {sid}: không tìm thấy nhân vật {speaker!r} trong bảng nhân vật và cũng không phải mã giọng hợp lệ."
        )
    return {"voice_id": vid, "tone": "goc", "speed": 1.0, "ref_audio": None}


def validate_project_voices(
    project_dir_or_proj: str | Path | NzmProject,
    *,
    default_voice: str = "mai_anh",
) -> dict[str, dict[str, Any]]:
    """Kiểm tra toàn bộ giọng nhân vật của các segment có lời trước khi tổng hợp."""
    proj = project_dir_or_proj if isinstance(project_dir_or_proj, NzmProject) else NzmProject.open(project_dir_or_proj)
    catalog = _load_voice_catalog()
    resolved: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    for seg in proj.segments:
        txt = str(seg.get("dst_text") or seg.get("src_text") or "").strip()
        if not txt:
            continue
        sid = str(seg.get("id") or "")
        try:
            resolved[sid] = resolve_segment_voice(proj, seg, default_voice=default_voice, voices_catalog=catalog)
        except Exception as exc:
            errors.append(str(exc))
    if errors:
        raise ValueError("Lỗi cấu hình giọng đọc: " + " | ".join(errors))
    return resolved


def convert_mp3_bytes_to_wav(mp3_bytes: bytes, out_wav: Path) -> None:
    """Chuyển MP3 bytes sang PCM16 WAV hợp lệ; lỗi rõ nếu thiếu FFmpeg."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError(
            "Không tìm thấy FFmpeg (trên PATH hoặc imageio_ffmpeg) để chuyển MP3→WAV; từ chối ghi file WAV sai định dạng."
        )
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="nzm_vitts_") as td:
        tmp_mp3 = Path(td) / "in.mp3"
        tmp_wav = out_wav.with_name(f"{out_wav.name}.{os.getpid()}.tmp.wav")
        tmp_mp3.write_bytes(mp3_bytes)
        proc = subprocess.run(
            [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(tmp_mp3), "-acodec", "pcm_s16le", str(tmp_wav)],
            capture_output=True,
            text=True,
            creationflags=_NO_WINDOW,
        )
        if proc.returncode != 0 or not is_valid_pcm_wav_file(tmp_wav):
            try:
                tmp_wav.unlink(missing_ok=True)
            except OSError:
                pass
            raise RuntimeError(f"Chuyển MP3→WAV thất bại: {proc.stderr.strip() or 'file WAV đầu ra không hợp lệ'}")
        os.replace(tmp_wav, out_wav)


def _default_synth(
    seg: dict[str, Any],
    out_wav: Path,
    *,
    proj: NzmProject | None = None,
    voice_spec: dict[str, Any] | None = None,
) -> None:
    """Tổng hợp giọng mặc định qua `nzm_tts` (WAV trực tiếp) / `tts_engine` cục bộ."""
    app_str = str(_APP_DIR)
    if app_str not in sys.path:
        sys.path.insert(0, app_str)

    text = str(seg.get("dst_text") or seg.get("src_text") or "").strip()
    if not text:
        raise ValueError(f"Segment {seg.get('id')} không có văn bản để đọc.")

    spec = voice_spec if voice_spec is not None else resolve_segment_voice(proj, seg)
    voice_id = str(spec["voice_id"])
    tone = str(spec.get("tone") or "goc")
    speed = float(spec.get("speed") or 1.0)
    ref_audio = spec.get("ref_audio")
    prons = None
    if proj is not None:
        meta_prons = proj.metadata.get("pronunciations") if isinstance(proj.metadata, dict) else None
        if isinstance(meta_prons, dict) and meta_prons:
            prons = {str(k): str(v) for k, v in meta_prons.items() if str(k).strip() and str(v).strip()}
        elif isinstance(proj.glossary, dict) and proj.glossary:
            prons = {str(k): str(v) for k, v in proj.glossary.items() if str(k).strip() and str(v).strip()}

    wav_bytes: bytes | None = None
    mp3_bytes: bytes | None = None
    try:
        import nzm_tts  # noqa: PLC0415

        if nzm_tts.active():
            wav_bytes = nzm_tts.synthesize_wav(
                text,
                voice_id,
                tone=tone,
                speed=speed,
                ref_audio=ref_audio,
                pronunciations=prons,
            )
    except ValueError:
        raise
    except Exception:
        wav_bytes = None

    if wav_bytes is not None:
        validate_pcm_wav_bytes(wav_bytes)
        _atomic_write_bytes(out_wav, wav_bytes)
        return

    import tts_engine  # noqa: PLC0415

    mp3_bytes = tts_engine.synthesize_mp3(text, voice_id, tone=tone, speed=speed)
    if not mp3_bytes:
        raise RuntimeError(f"Không nhận được dữ liệu âm thanh cho segment {seg.get('id')}.")
    convert_mp3_bytes_to_wav(mp3_bytes, out_wav)


def pending_tts_segments(project_dir: str | Path) -> list[dict[str, Any]]:
    """Trả về danh sách các segment có bước `voice` đang bẩn trong `*.nzmproject/`."""
    proj = NzmProject.open(project_dir)
    dirty_segments = proj.dirty_report().get("dirty_segments") or {}
    pending: list[dict[str, Any]] = []
    for seg in proj.segments:
        sid = str(seg["id"])
        reasons = dirty_segments.get(sid) or []
        vf = str(seg.get("voice_file") or "").strip()
        need_repair = bool(vf) and not is_valid_pcm_wav_file(proj.project_dir / vf)
        if "voice" in reasons or need_repair:
            pending.append(dict(seg))
    return pending


def synthesize_dirty_segments(
    project_dir: str | Path,
    *,
    synth_fn: Callable[[dict[str, Any], Path], Any] | None = None,
) -> dict[str, Any]:
    """CHỈ tổng hợp các segment đang bẩn (hoặc file WAV hỏng) và bỏ qua segment đã sạch hợp lệ."""
    proj = NzmProject.open(project_dir)
    resolved_voices = validate_project_voices(proj) if synth_fn is None else {}
    synthesized: list[str] = []
    skipped: list[str] = []
    files: list[str] = []

    with proj.lock():
        proj.ensure_layout()
        dirty_segments = proj.dirty_report().get("dirty_segments") or {}
        for seg in proj.segments:
            sid = str(seg["id"])
            reasons = dirty_segments.get(sid) or []
            safe_id = _safe_filename(sid)
            rel_voice = f"voices/seg_{safe_id}.wav"
            out_wav = proj.project_dir / "voices" / f"seg_{safe_id}.wav"
            existing_rel = str(seg.get("voice_file") or "").strip()
            existing_ok = bool(existing_rel) and is_valid_pcm_wav_file(proj.project_dir / existing_rel)
            if "voice" not in reasons and existing_ok:
                skipped.append(sid)
                continue

            out_wav.parent.mkdir(parents=True, exist_ok=True)
            if synth_fn is not None:
                result = synth_fn(dict(seg), out_wav)
                if not out_wav.is_file() and isinstance(result, (bytes, bytearray)):
                    _atomic_write_bytes(out_wav, bytes(result))
                if not out_wav.is_file():
                    raise FileNotFoundError(f"Hàm tổng hợp không tạo ra file giọng: {out_wav}")
            else:
                _default_synth(dict(seg), out_wav, proj=proj, voice_spec=resolved_voices.get(sid))
                if not is_valid_pcm_wav_file(out_wav):
                    raise RuntimeError(f"File giọng {out_wav} không phải WAV PCM16 hợp lệ.")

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
