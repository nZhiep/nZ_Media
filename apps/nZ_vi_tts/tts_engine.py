"""Loi tong hop giong doc tieng Viet 100% offline (VieNeu-TTS v3 Turbo & Nano).

Ho tro 4 che do tang toc:
  - gpu_turbo : GPU NVIDIA CUDA (v3 Turbo 48 kHz + CUDA Graph + Static Batching)
  - cpu_int8  : CPU ONNX int8 (v3 Turbo 48 kHz, nhanh ~3x fp32)
  - cpu_nano  : CPU ONNX v3 Nano (24 kHz, 48M tham so, sieu nhe)
  - cpu_fp32  : CPU ONNX fp32 (v3 Turbo 48 kHz, chuan goc)

Khong ket noi API ngoai. Chi su dung giong mien Bac + ho tro giong tuy chinh (custom DSP & voice cloning).
"""
import gc
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
import numpy as np

import nzm_post
import nzm_tts

_DATA_DIR = Path(__file__).parent / "data"
_CUSTOM_FILE = _DATA_DIR / "custom_voices.json"
_REFS_DIR = _DATA_DIR / "voice_refs"
_PREVIEWS_DIR = _DATA_DIR / "previews"

PREVIEW_TEXT_DEFAULT = "Xin chào bạn, đây là giọng đọc miền Bắc chạy hoàn toàn ngoại tuyến ngay trên máy tính của bạn."
PREVIEW_TEXT_MAMI = "Đêm nay gió thổi lạnh buốt ngoài hiên, dường như có ai đó đang khẽ gọi tên bạn trong bóng tối."

ENGINE_MODES = {
    "gpu_turbo": "🚀 GPU CUDA (v3 Turbo 48kHz · Siêu nhanh)",
    "cpu_int8":  "⚡ CPU Nhanh (v3 Turbo int8 · Nhanh ~3x)",
    "cpu_nano":  "🪶 CPU Siêu nhẹ (v3 Nano 24kHz · Rất nhẹ)",
    "cpu_fp32":  "🎯 CPU Chuẩn (v3 Turbo fp32 · Gốc)",
}

# Danh sach giong goc mien Bac co san trong VieNeu-TTS v3 Turbo (chi giu giong Bac)
BASE_NORTH_VOICES = [
    ("Mai Anh", "Mai Anh — Nữ · Bắc · Tin tức"),
    ("Trúc Ly", "Trúc Ly — Nữ · Bắc · Tự nhiên"),
    ("Ngọc Huyền", "Ngọc Huyền — Nữ · Bắc · Đọc tự nhiên"),
    ("Ngọc Linh", "Ngọc Linh — Nữ · Bắc · Kể chuyện"),
    ("Đoan Trang", "Đoan Trang — Nữ · Bắc · Thanh lịch"),
    ("Quỳnh Anh", "Quỳnh Anh — Nữ · Bắc · Đọc truyện"),
    ("Thiện Minh", "Thiện Minh — Nam · Bắc · Kể chuyện"),
    ("Hải Đăng", "Hải Đăng — Nam · Bắc · Tự nhiên"),
    ("Thiền Tâm Đức", "Thiền Tâm Đức — Nam · Bắc · Trầm sâu"),
    ("Minh Đức", "Minh Đức — Nam · Bắc · Tin tức"),
    ("Phạm Tuyên", "Phạm Tuyên — Nam · Bắc · Tự nhiên"),
    ("Thanh Bình", "Thanh Bình — Nam · Bắc · Kể chuyện"),
    ("Quốc Tuấn", "Quốc Tuấn — Nam · Bắc · Đĩnh đạc"),
    ("Xuân Vĩnh", "Xuân Vĩnh — Nam · Bắc · Tự nhiên"),
    ("Adam bựa", "Adam bựa — Nam · Bắc · Hài hước"),
]

# Anh xa giong Bac v3 Turbo -> giong Bac tuong ung trong v3 Nano (khi nguoi dung chon che do cpu_nano)
NANO_VOICE_FALLBACK = {
    "Mai Anh": "Mai Anh",
    "Trúc Ly": "Trúc Ly",
    "Ngọc Huyền": "Trúc Ly",
    "Ngọc Linh": "Mỹ Duyên",
    "Đoan Trang": "Xuân Tiên",
    "Quỳnh Anh": "Mỹ Duyên",
    "Thiện Minh": "Anh Khôi",
    "Hải Đăng": "Minh Quân",
    "Thiền Tâm Đức": "Đức Trí",
    "Minh Đức": "Hữu Quân",
    "Phạm Tuyên": "Mạnh Dũng",
    "Thanh Bình": "Anh Khôi",
    "Quốc Tuấn": "Hữu Quân",
    "Xuân Vĩnh": "Minh Quân",
    "Adam bựa": "Mạnh Dũng",
}

# 19 giong mien Bac mac dinh: 4 giong custom vua test + 15 giong Bac nam/nu da dang phong cach
BUILTIN_VOICES = {
    # --- Nhom noi bat / custom da test ---
    "mai_anh": {
        "label": "★ Mai Anh (nữ · Bắc · tin tức)",
        "base": "Mai Anh", "gender": "nu",
        "speed": 1.0, "pitch": 0.0, "reverb": 0.0, "silence_p": 0.15, "temperature": 0.8,
    },
    "truc_ly": {
        "label": "★ Trúc Ly (nữ · Bắc · tự nhiên)",
        "base": "Trúc Ly", "gender": "nu",
        "speed": 1.0, "pitch": 0.0, "reverb": 0.0, "silence_p": 0.15, "temperature": 0.8,
    },
    "thien_minh_nhanh": {
        "label": "★ Thiện Minh nhanh (nam · Bắc · kể chuyện 1.15x)",
        "base": "Thiện Minh", "gender": "nam",
        "speed": 1.15, "pitch": 0.0, "reverb": 0.0, "silence_p": 0.14, "temperature": 0.8,
    },
    "nam_tram_ma_mi": {
        "label": "★ Nam trầm ma mị (nam · Bắc · kể chuyện ma)",
        "base": "Thiền Tâm Đức", "gender": "nam",
        "speed": 1.06, "pitch": -2.0, "reverb": 0.75, "silence_p": 0.18, "temperature": 0.75,
    },
    # --- Giong Nu mien Bac ---
    "ngoc_huyen": {
        "label": "Ngọc Huyền (nữ · Bắc · đọc tự nhiên)",
        "base": "Ngọc Huyền", "gender": "nu",
        "speed": 1.0, "pitch": 0.0, "reverb": 0.0, "silence_p": 0.15, "temperature": 0.8,
    },
    "ngoc_linh": {
        "label": "Ngọc Linh (nữ · Bắc · kể chuyện)",
        "base": "Ngọc Linh", "gender": "nu",
        "speed": 1.0, "pitch": 0.0, "reverb": 0.0, "silence_p": 0.15, "temperature": 0.8,
    },
    "doan_trang": {
        "label": "Đoan Trang (nữ · Bắc · thanh lịch)",
        "base": "Đoan Trang", "gender": "nu",
        "speed": 1.0, "pitch": 0.0, "reverb": 0.0, "silence_p": 0.15, "temperature": 0.8,
    },
    "quynh_anh": {
        "label": "Quỳnh Anh (nữ · Bắc · đọc truyện)",
        "base": "Quỳnh Anh", "gender": "nu",
        "speed": 1.0, "pitch": 0.0, "reverb": 0.0, "silence_p": 0.15, "temperature": 0.8,
    },
    "nu_tre_trung": {
        "label": "Mai Anh trẻ trung (nữ · Bắc · nhanh nhẹ)",
        "base": "Mai Anh", "gender": "nu",
        "speed": 1.10, "pitch": 1.2, "reverb": 0.0, "silence_p": 0.13, "temperature": 0.8,
    },
    # --- Giong Nam mien Bac ---
    "thien_minh": {
        "label": "Thiện Minh (nam · Bắc · kể chuyện)",
        "base": "Thiện Minh", "gender": "nam",
        "speed": 1.0, "pitch": 0.0, "reverb": 0.0, "silence_p": 0.15, "temperature": 0.8,
    },
    "hai_dang": {
        "label": "Hải Đăng (nam · Bắc · tự nhiên)",
        "base": "Hải Đăng", "gender": "nam",
        "speed": 1.0, "pitch": 0.0, "reverb": 0.0, "silence_p": 0.15, "temperature": 0.8,
    },
    "thien_tam_duc": {
        "label": "Thiền Tâm Đức (nam · Bắc · trầm sâu)",
        "base": "Thiền Tâm Đức", "gender": "nam",
        "speed": 1.0, "pitch": 0.0, "reverb": 0.0, "silence_p": 0.16, "temperature": 0.8,
    },
    "minh_duc": {
        "label": "Minh Đức (nam · Bắc · tin tức)",
        "base": "Minh Đức", "gender": "nam",
        "speed": 1.0, "pitch": 0.0, "reverb": 0.0, "silence_p": 0.15, "temperature": 0.8,
    },
    "pham_tuyen": {
        "label": "Phạm Tuyên (nam · Bắc · tự nhiên)",
        "base": "Phạm Tuyên", "gender": "nam",
        "speed": 1.0, "pitch": 0.0, "reverb": 0.0, "silence_p": 0.15, "temperature": 0.8,
    },
    "thanh_binh": {
        "label": "Thanh Bình (nam · Bắc · kể chuyện)",
        "base": "Thanh Bình", "gender": "nam",
        "speed": 1.0, "pitch": 0.0, "reverb": 0.0, "silence_p": 0.15, "temperature": 0.8,
    },
    "quoc_tuan": {
        "label": "Quốc Tuấn (nam · Bắc · đĩnh đạc)",
        "base": "Quốc Tuấn", "gender": "nam",
        "speed": 1.0, "pitch": 0.0, "reverb": 0.0, "silence_p": 0.15, "temperature": 0.8,
    },
    "xuan_vinh": {
        "label": "Xuân Vĩnh (nam · Bắc · tự nhiên)",
        "base": "Xuân Vĩnh", "gender": "nam",
        "speed": 1.0, "pitch": 0.0, "reverb": 0.0, "silence_p": 0.15, "temperature": 0.8,
    },
    "adam_bua": {
        "label": "Adam bựa (nam · Bắc · hài hước)",
        "base": "Adam bựa", "gender": "nam",
        "speed": 1.0, "pitch": 0.0, "reverb": 0.0, "silence_p": 0.15, "temperature": 0.85,
    },
}

DEFAULT_FEMALE_VOICE = "mai_anh"
DEFAULT_MALE_VOICE = "thien_minh"

LEGACY_VOICE_MAP = {
    "vi-VN-HoaiMyNeural": DEFAULT_FEMALE_VOICE,
    "vi-VN-NamMinhNeural": DEFAULT_MALE_VOICE,
    "nu": DEFAULT_FEMALE_VOICE,
    "nữ": DEFAULT_FEMALE_VOICE,
    "hoaimy": DEFAULT_FEMALE_VOICE,
    "nam": DEFAULT_MALE_VOICE,
    "namminh": DEFAULT_MALE_VOICE,
    "mami": "nam_tram_ma_mi",
    "ma_mi": "nam_tram_ma_mi",
    "truc_ly_nhanh": "truc_ly",
}

# Sac thai giong (ap dung DSP cuc bo): (nhan, pitch_semitones, speed_mul, reverb_amount)
TONES = {
    "goc":    ("Gốc", 0.0, 1.0, 0.0),
    "tram":   ("Trầm", -1.5, 1.0, 0.0),
    "ratram": ("Rất trầm", -3.0, 0.98, 0.0),
    "cao":    ("Cao", 1.5, 1.0, 0.0),
    "ratcao": ("Rất cao", 3.0, 1.0, 0.0),
    "am":     ("Ấm áp (trầm, chậm hơn)", -1.0, 0.92, 0.0),
    "mami":   ("Ma mị (trầm, vang tối)", -2.0, 1.02, 0.75),
}

_CUSTOM_LOCK = threading.Lock()
_CUSTOM_VOICES: dict = {}
_CUSTOM_MTIME: float = -1.0


def set_data_dir(data_dir: Path):
    global _DATA_DIR, _CUSTOM_FILE, _REFS_DIR, _PREVIEWS_DIR, _CUSTOM_MTIME
    _DATA_DIR = Path(data_dir)
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    _CUSTOM_FILE = _DATA_DIR / "custom_voices.json"
    _REFS_DIR = _DATA_DIR / "voice_refs"
    _REFS_DIR.mkdir(parents=True, exist_ok=True)
    _PREVIEWS_DIR = _DATA_DIR / "previews"
    _PREVIEWS_DIR.mkdir(parents=True, exist_ok=True)
    _CUSTOM_MTIME = -1.0
    _reload_custom_voices()


def short_name(prof: dict) -> str:
    """Ten gon khong kem dau sao hay mo ta dai dong."""
    if prof.get("name"):
        return str(prof["name"]).strip()
    lbl = str(prof.get("label", prof.get("id", "")))
    lbl = re.sub(r"^[★✦⭐\s]+", "", lbl)
    if "(" in lbl:
        lbl = lbl.split("(", 1)[0].strip()
    return lbl


def pitch_tag(prof: dict) -> str:
    """Chuoi cao do gon de hien thi canh ten giong (vd: 'Gốc', '-2.0', '+1.2')."""
    p = float(prof.get("pitch", 0.0))
    if abs(p) < 0.05:
        return "Gốc"
    return f"{p:+.1f}"


def compact_label(prof: dict, starred: bool = False) -> str:
    """Nhan gon cho dropdown: [★] [♂/♀] Tên · Cao độ."""
    g_icon = "♂" if prof.get("gender") == "nam" else "♀"
    star = "★ " if starred else ""
    return f"{star}{g_icon} {short_name(prof)} · {pitch_tag(prof)}"


def preview_path(vid: str) -> Path:
    _PREVIEWS_DIR.mkdir(parents=True, exist_ok=True)
    return _PREVIEWS_DIR / f"{vid}.mp3"


def ensure_preview(vid: str, force: bool = False) -> Path:
    """Dam bao file MP3 nghe thu ton tai tai data/previews/<vid>.mp3; neu chua co thi tong hop va luu san."""
    rv = resolve_voice_id(vid)
    if not rv:
        raise ValueError(f"Giọng không hợp lệ: {vid}")
    p = preview_path(rv)
    if p.exists() and p.stat().st_size > 1000 and not force:
        return p
    prof = list_all_voices()[rv]
    txt = PREVIEW_TEXT_MAMI if (rv == "nam_tram_ma_mi" or float(prof.get("reverb", 0.0)) >= 0.4) else PREVIEW_TEXT_DEFAULT
    mp3 = synthesize_mp3(txt, rv, tone="goc", speed=1.0, trim=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(mp3)
    tmp.replace(p)
    return p


def ensure_all_previews(force: bool = False, progress_cb=None) -> int:
    """Tao san file MP3 nghe thu cho toan bo giong chua co file preview."""
    vids = list(list_all_voices().keys())
    created = 0
    for idx, vid in enumerate(vids, 1):
        p = preview_path(vid)
        if force or not (p.exists() and p.stat().st_size > 1000):
            ensure_preview(vid, force=True)
            created += 1
        if progress_cb:
            progress_cb(idx, len(vids), vid)
    return created


def _reload_custom_voices():
    global _CUSTOM_VOICES, _CUSTOM_MTIME
    with _CUSTOM_LOCK:
        if not _CUSTOM_FILE.exists():
            _CUSTOM_VOICES = {}
            _CUSTOM_MTIME = 0.0
            return
        mt = _CUSTOM_FILE.stat().st_mtime
        if mt == _CUSTOM_MTIME:
            return
        try:
            raw = json.loads(_CUSTOM_FILE.read_text(encoding="utf-8"))
            _CUSTOM_VOICES = raw if isinstance(raw, dict) else {}
        except Exception:
            _CUSTOM_VOICES = {}
        _CUSTOM_MTIME = mt


def _save_custom_voices():
    global _CUSTOM_MTIME
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _CUSTOM_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(_CUSTOM_VOICES, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(_CUSTOM_FILE)
    _CUSTOM_MTIME = _CUSTOM_FILE.stat().st_mtime


def list_all_voices() -> dict[str, dict]:
    _reload_custom_voices()
    merged = {}
    for k, v in BUILTIN_VOICES.items():
        merged[k] = {**v, "id": k, "builtin": True}
    with _CUSTOM_LOCK:
        for k, v in _CUSTOM_VOICES.items():
            if k not in BUILTIN_VOICES and isinstance(v, dict):
                merged[k] = {**v, "id": k, "builtin": False}
    return merged


def voices_label_map() -> dict[str, str]:
    return {k: v["label"] for k, v in list_all_voices().items()}


def resolve_voice_id(voice: str) -> str | None:
    if not isinstance(voice, str):
        return None
    v = voice.strip()
    all_v = list_all_voices()
    if v in all_v:
        return v
    if v in LEGACY_VOICE_MAP:
        return LEGACY_VOICE_MAP[v]
    vl = v.lower()
    if vl in LEGACY_VOICE_MAP:
        return LEGACY_VOICE_MAP[vl]
    for vid, prof in all_v.items():
        if vid.lower() == vl or prof.get("base", "").lower() == vl:
            return vid
    return None


def _slugify(name: str) -> str:
    s = name.strip().lower()
    trans = str.maketrans(
        "áàảãạăắằẳẵặâấầẩẫậđéèẻẽẹêếềểễệíìỉĩịóòỏõọôốồổỗộơớờởỡợúùủũụưứừửữựýỳỷỹỵ",
        "aaaaaaaaaaaaaaaaadeeeeeeeeeeeiiiiiooooooooooooooooouuuuuuuuuuuyyyyy",
    )
    s = s.translate(trans)
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return f"custom_{s[:28]}" if s else f"custom_{int(time.time())}"


def add_custom_voice(
    name: str,
    gender: str = "nu",
    base: str = "Mai Anh",
    pitch: float = 0.0,
    speed: float = 1.0,
    reverb: float = 0.0,
    ref_audio_bytes: bytes | None = None,
    ref_filename: str = "",
    generate_preview: bool = True,
) -> dict:
    name = name.strip()
    if not name or len(name) > 40:
        raise ValueError("Tên giọng phải từ 1 đến 40 ký tự.")
    gender = "nam" if gender == "nam" else "nu"
    pitch = float(max(-6.0, min(6.0, pitch)))
    speed = float(max(0.65, min(1.6, speed)))
    reverb = float(max(0.0, min(1.0, reverb)))

    vid = _slugify(name)
    _reload_custom_voices()
    with _CUSTOM_LOCK:
        orig = vid
        n = 2
        while vid in BUILTIN_VOICES or vid in _CUSTOM_VOICES:
            vid = f"{orig}_{n}"
            n += 1

        ref_rel = ""
        if ref_audio_bytes:
            _REFS_DIR.mkdir(parents=True, exist_ok=True)
            ext = Path(ref_filename).suffix.lower() if ref_filename else ".wav"
            if ext not in (".wav", ".mp3", ".flac", ".ogg", ".m4a"):
                ext = ".wav"
            ref_path = _REFS_DIR / f"{vid}{ext}"
            ref_path.write_bytes(ref_audio_bytes)
            ref_rel = str(ref_path.relative_to(_DATA_DIR))
            mode_tag = "clone"
        else:
            valid_bases = {b[0] for b in BASE_NORTH_VOICES}
            if base not in valid_bases:
                base = "Mai Anh" if gender == "nu" else "Thiện Minh"
            mode_tag = "tùy chỉnh"

        g_txt = "nam" if gender == "nam" else "nữ"
        profile = {
            "label": f"✦ {name} ({g_txt} · Bắc · {mode_tag})",
            "name": name,
            "base": "" if ref_rel else base,
            "ref_audio": ref_rel,
            "gender": gender,
            "speed": round(speed, 2),
            "pitch": round(pitch, 2),
            "reverb": round(reverb, 2),
            "silence_p": 0.15,
            "temperature": 0.8,
        }
        _CUSTOM_VOICES[vid] = profile
        _save_custom_voices()
    if generate_preview:
        try:
            ensure_preview(vid, force=True)
        except Exception:
            pass
    return {**profile, "id": vid, "builtin": False}


def delete_custom_voice(vid: str) -> bool:
    _reload_custom_voices()
    with _CUSTOM_LOCK:
        prof = _CUSTOM_VOICES.pop(vid, None)
        if prof is None:
            return False
        ref_rel = prof.get("ref_audio")
        if ref_rel:
            try:
                (_DATA_DIR / ref_rel).unlink(missing_ok=True)
            except Exception:
                pass
        try:
            preview_path(vid).unlink(missing_ok=True)
        except Exception:
            pass
        _save_custom_voices()
        return True


def voice_signature(vid: str) -> str:
    """Chu ky duy nhat cua cau hinh giong (kem sr cua che do hien tai de khong noi lan 24k/48k)."""
    sr_tag = "24k" if _ACTIVE_MODE == "cpu_nano" else "48k"
    all_v = list_all_voices()
    prof = all_v.get(vid)
    if not prof:
        return f"v2:{sr_tag}:{vid}"
    if prof.get("builtin"):
        return f"v2:{sr_tag}:{vid}"
    raw = f"{prof.get('base','')}|{prof.get('ref_audio','')}|{prof.get('pitch',0)}|{prof.get('speed',1)}|{prof.get('reverb',0)}"
    return f"v2:{sr_tag}:{vid}:{hashlib.sha1(raw.encode()).hexdigest()[:8]}"


# ---- Kiem tra GPU CUDA & quan ly 4 che do Engine ----
_CUDA_INFO = None


def detect_cuda() -> dict:
    global _CUDA_INFO
    if _CUDA_INFO is not None:
        return _CUDA_INFO
    try:
        import torch
        if torch.cuda.is_available():
            name = torch.cuda.get_device_name(0)
            vram = round(torch.cuda.get_device_properties(0).total_memory / (1024 ** 3), 1)
            _CUDA_INFO = {"available": True, "name": name, "vram_gb": vram}
            return _CUDA_INFO
    except Exception:
        pass
    _CUDA_INFO = {"available": False, "name": "", "vram_gb": 0.0}
    return _CUDA_INFO


def default_engine_mode() -> str:
    return "gpu_turbo" if detect_cuda()["available"] else "cpu_int8"


_ACTIVE_MODE: str = default_engine_mode()
_LOADED_MODE: str | None = None
_TTS = None
_TTS_ERR = None
_TTS_LOADING = False
_INIT_LOCK = threading.Lock()
_SYNTH_LOCK = threading.Lock()
_LAST_RTF: float | None = None
_LAST_MS: int | None = None


def _hub_dir() -> Path:
    return Path(os.environ.get("HF_HUB_CACHE") or (Path.home() / ".cache" / "huggingface" / "hub"))


def _snapshot_has(repo_slug: str, rel_check: str) -> bool:
    snaps = _hub_dir() / f"models--{repo_slug}" / "snapshots"
    if not snaps.exists():
        return False
    for d in snaps.iterdir():
        if d.is_dir() and (d / rel_check).exists():
            return True
    return False


def _has_local_model_cache(mode: str) -> bool:
    if mode == "cpu_nano":
        return _snapshot_has("pnnbao-ump--VieNeu-TTS-v3-Nano", "text_encoder.onnx")
    if mode == "cpu_int8":
        return (
            _snapshot_has("pnnbao-ump--VieNeu-TTS-v3-Turbo", "onnx_int8")
            and _snapshot_has("OpenMOSS-Team--MOSS-Audio-Tokenizer-Nano-ONNX", "moss_audio_tokenizer_decode_full.onnx")
        )
    if mode == "gpu_turbo":
        return (
            _snapshot_has("pnnbao-ump--VieNeu-TTS-v3-Turbo", "update")
            and _snapshot_has("OpenMOSS-Team--MOSS-Audio-Tokenizer-Nano", "config.json")
        )
    # cpu_fp32
    return (
        _snapshot_has("pnnbao-ump--VieNeu-TTS-v3-Turbo", "onnx_update")
        and _snapshot_has("OpenMOSS-Team--MOSS-Audio-Tokenizer-Nano-ONNX", "moss_audio_tokenizer_decode_full.onnx")
    )


def get_mode() -> str:
    return _ACTIVE_MODE


def set_mode(mode: str, warmup: bool = True) -> str:
    """Chuyen nong che do engine (gpu_turbo / cpu_int8 / cpu_nano / cpu_fp32)."""
    global _ACTIVE_MODE, _LOADED_MODE, _TTS, _TTS_ERR
    if mode not in ENGINE_MODES:
        raise ValueError(f"Chế độ không hợp lệ: {mode}")
    if mode == "gpu_turbo" and not detect_cuda()["available"]:
        raise ValueError("Máy chưa cài PyTorch CUDA hoặc không có GPU NVIDIA.")
    if mode == _ACTIVE_MODE and _TTS is not None and _LOADED_MODE == mode:
        return _ACTIVE_MODE

    with _INIT_LOCK:
        _ACTIVE_MODE = mode
        _TTS_ERR = None
        if _TTS is not None and _LOADED_MODE != mode:
            with _SYNTH_LOCK:
                try:
                    _TTS.close()
                except Exception:
                    pass
                _TTS = None
                _LOADED_MODE = None
                gc.collect()
                try:
                    import torch
                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()
                except Exception:
                    pass
    if warmup:
        start_warmup()
    return _ACTIVE_MODE


def _configure_offline_env(mode: str):
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    if _has_local_model_cache(mode):
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
    else:
        os.environ.pop("HF_HUB_OFFLINE", None)
        os.environ.pop("TRANSFORMERS_OFFLINE", None)


def get_engine():
    global _TTS, _TTS_ERR, _TTS_LOADING, _LOADED_MODE, _ACTIVE_MODE
    if _TTS is not None and _LOADED_MODE == _ACTIVE_MODE:
        return _TTS
    with _INIT_LOCK:
        if _TTS is not None and _LOADED_MODE == _ACTIVE_MODE:
            return _TTS
        mode = _ACTIVE_MODE
        if mode == "gpu_turbo" and not detect_cuda()["available"]:
            mode = "cpu_int8"
            _ACTIVE_MODE = mode
        _TTS_LOADING = True
        _TTS_ERR = None
        try:
            _configure_offline_env(mode)
            from vieneu import Vieneu
            if mode == "gpu_turbo":
                tts = Vieneu(mode="v3turbo", device="cuda", backend="pytorch", max_batch_size=16)
            elif mode == "cpu_int8":
                tts = Vieneu(mode="v3turbo", device="cpu", backend="onnx", precision="int8")
            elif mode == "cpu_nano":
                tts = Vieneu(mode="v3nano")
            else:
                tts = Vieneu(mode="v3turbo", device="cpu", backend="onnx", precision="fp32")
            _TTS = tts
            _LOADED_MODE = mode
            return _TTS
        except Exception as e:
            _TTS_ERR = str(e)
            raise
        finally:
            _TTS_LOADING = False


def start_warmup():
    if (_TTS is not None and _LOADED_MODE == _ACTIVE_MODE) or _TTS_LOADING:
        return
    def _run():
        try:
            tts = get_engine()
            # Pre-capture CUDA Graph ngam de lan bam Doc dau tien chi mat ~0.6s
            if _LOADED_MODE == "gpu_turbo":
                with _SYNTH_LOCK:
                    tts.infer(text="Xin chào.", voice="Mai Anh", apply_watermark=False)
        except Exception:
            pass
    threading.Thread(target=_run, daemon=True, name="vieneu-warmup").start()


def is_gpu_active() -> bool:
    return _ACTIVE_MODE == "gpu_turbo" and detect_cuda()["available"]


def engine_status() -> dict:
    cuda = detect_cuda()
    return {
        "ready": _TTS is not None and _LOADED_MODE == _ACTIVE_MODE,
        "loading": _TTS_LOADING,
        "mode": _ACTIVE_MODE,
        "mode_label": ENGINE_MODES.get(_ACTIVE_MODE, _ACTIVE_MODE),
        "modes": ENGINE_MODES,
        "cuda": cuda,
        "offline_cached": _has_local_model_cache(_ACTIVE_MODE),
        "error": _TTS_ERR,
        "sample_rate": getattr(_TTS, "sample_rate", 24000 if _ACTIVE_MODE == "cpu_nano" else 48000) if _TTS else (24000 if _ACTIVE_MODE == "cpu_nano" else 48000),
        "last_ms": _LAST_MS,
        "last_rtf": _LAST_RTF,
    }


# ---- Hau xu ly DSP toi uu (chi 1 lan phase vocoder + soxr SIMD) & ma hoa MP3 ----
def _apply_dark_reverb(y: np.ndarray, sr: int, amount: float) -> np.ndarray:
    from scipy.signal import butter, lfilter
    reverb = np.zeros_like(y, dtype=np.float32)
    taps = [(0.045, 0.22), (0.095, 0.16), (0.165, 0.11), (0.245, 0.07)]
    for delay_s, gain in taps:
        d = int(delay_s * sr)
        if 0 < d < len(y):
            reverb[d:] += y[:-d] * gain
    nyq = sr / 2.0
    b, a = butter(2, min(1800.0 / nyq, 0.95), btype="low")
    reverb_dark = lfilter(b, a, reverb).astype(np.float32)
    return y + reverb_dark * float(amount)


def _fast_pitch_and_speed(y: np.ndarray, sr: int, pitch_semitones: float, speed_rate: float) -> np.ndarray:
    """Toi uu: neu chi doi toc do dung WSOLA (~5ms, trong vat); neu co pitch thi gop 1 lan stretch + soxr."""
    need_pitch = abs(pitch_semitones) >= 0.05
    need_speed = abs(speed_rate - 1.0) >= 0.01
    if not need_pitch and not need_speed:
        return y

    if not need_pitch and need_speed:
        from audio_stream import wsola_stretch
        return wsola_stretch(y, sr, speed_rate)

    pitch_factor = (2.0 ** (pitch_semitones / 12.0)) if need_pitch else 1.0
    combined_stretch = speed_rate * pitch_factor

    if abs(combined_stretch - 1.0) >= 0.01:
        import librosa
        n_fft = 1024 if sr >= 32000 else 512
        y = librosa.effects.time_stretch(y, rate=combined_stretch, n_fft=n_fft)

    if need_pitch:
        import soxr
        target_sr = max(4000, int(round(sr / pitch_factor)))
        y = soxr.resample(y, sr, target_sr, quality="HQ").astype(np.float32)

    return y


def _trim_silence_pcm(y: np.ndarray, sr: int) -> np.ndarray:
    """Cat lang dau/cuoi va rut gon quang nghi qua dai giua cau voi fade mem (khong khung o dau cham)."""
    if len(y) == 0:
        return y
    thresh = 0.008                  # nguong mem hon de khong cat nham duoi am nhe
    blk = max(1, sr // 100)         # khoi 10 ms
    nb = (len(y) + blk - 1) // blk
    act = [bool(np.max(np.abs(y[k * blk : (k + 1) * blk])) > thresh) for k in range(nb)]
    if not any(act):
        return y
    first = act.index(True)
    last = nb - 1 - act[::-1].index(True)
    lead, tail, mid = 5, 12, 38     # 50ms dau / 120ms cuoi / toi da 380ms nghi giua cau (tu nhien o dau cham)
    k0 = max(0, first - lead)
    k1 = min(nb - 1, last + tail)
    parts = []
    k = k0
    fade = min(int(0.015 * sr), blk * 3)  # fade 15ms cuc mem o diem cat giua cau
    while k <= k1:
        if act[k]:
            parts.append(y[k * blk : (k + 1) * blk])
            k += 1
            continue
        j = k
        while j <= k1 and not act[j]:
            j += 1
        run = j - k
        if first < k and j <= last and run > mid:
            h1 = mid // 2
            h2 = mid - h1
            a_ = y[k * blk : (k + h1) * blk].copy()
            b_ = y[(j - h2) * blk : j * blk].copy()
            f_a = min(fade, len(a_) // 2)
            f_b = min(fade, len(b_) // 2)
            if f_a > 1:
                a_[-f_a:] *= np.linspace(1.0, 0.0, f_a, dtype=np.float32)
            if f_b > 1:
                b_[:f_b] *= np.linspace(0.0, 1.0, f_b, dtype=np.float32)
            parts.append(a_)
            parts.append(b_)
        else:
            parts.append(y[k * blk : j * blk])
        k = j
    res = np.concatenate(parts) if parts else y
    # Lam mem 2 mep dau/cuoi doan (8ms / 10ms) de noi doan khong bao gio co tieng tach
    n = len(res)
    fi = min(int(sr * 0.008), n // 4)
    fo = min(int(sr * 0.010), n // 4)
    if fi > 1:
        res[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)
    if fo > 1:
        res[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)
    return res


def _encode_mp3(y: np.ndarray, sr: int, bitrate: int = 128) -> bytes:
    import lameenc
    if len(y) == 0:
        return b""
    pcm16 = (np.clip(y, -1.0, 1.0) * 32767.0).astype(np.int16)
    enc = lameenc.Encoder()
    enc.set_bit_rate(bitrate)
    enc.set_in_sample_rate(sr)
    enc.set_out_sample_rate(sr)
    enc.set_channels(1)
    enc.set_quality(2)
    return bytes(enc.encode(pcm16.tobytes()) + enc.flush())


def _postprocess_to_mp3(
    audio: np.ndarray,
    sr: int,
    total_pitch: float,
    total_speed: float,
    total_reverb: float,
    trim: bool,
    speed_already_applied: bool = False,
) -> bytes:
    y = np.asarray(audio, dtype=np.float32)
    if y.ndim > 1:
        y = y.mean(axis=1)
    if len(y) == 0:
        return b""

    eff_speed = 1.0 if speed_already_applied else total_speed
    y = _fast_pitch_and_speed(y, sr, total_pitch, eff_speed)

    if total_reverb > 0.01:
        y = _apply_dark_reverb(y, sr, total_reverb)

    # Luồng hậu kỳ nzm (tùy chọn): cắt lặng + EQ + nén + -16 LUFS + limiter thay cho chuẩn hóa đỉnh + cắt lặng bên dưới.
    # Trả None (nzm lỗi/thiếu/đoạn quá ngắn) thì rơi xuống luồng hiện tại, nên không bao giờ làm hỏng việc xuất.
    if nzm_post.active():
        z = nzm_post.process(y, sr, trim=trim)
        if z is not None:
            y_n, sr_n = z
            return _encode_mp3(y_n, sr_n, bitrate=96 if sr_n <= 24000 else 128)

    peak = float(np.max(np.abs(y)))
    if peak > 1e-6:
        y = y * (0.92 / peak)

    if trim:
        y = _trim_silence_pcm(y, sr)

    bitrate = 96 if sr <= 24000 else 128
    return _encode_mp3(y, sr, bitrate=bitrate)


def _prepare_infer_params(voice_id: str, tone: str, speed: float, mode: str):
    vid = resolve_voice_id(voice_id)
    if not vid:
        raise ValueError(f"Giọng không hợp lệ: {voice_id}")
    prof = list_all_voices()[vid]
    _, tone_pitch, tone_speed, tone_reverb = TONES.get(tone, TONES["goc"])

    total_pitch = float(prof.get("pitch", 0.0)) + float(tone_pitch)
    total_speed = max(0.5, min(2.2, float(prof.get("speed", 1.0)) * float(tone_speed) * float(speed)))
    total_reverb = max(float(prof.get("reverb", 0.0)), float(tone_reverb))

    infer_kw = {"apply_watermark": False}
    ref_rel = prof.get("ref_audio")
    if ref_rel:
        ref_full = _DATA_DIR / ref_rel
        if not ref_full.exists():
            raise FileNotFoundError(f"Không tìm thấy file giọng mẫu: {ref_full}")
        infer_kw["ref_audio"] = str(ref_full)
    else:
        base_voice = prof["base"]
        if mode == "cpu_nano":
            base_voice = NANO_VOICE_FALLBACK.get(base_voice, "Mai Anh" if prof.get("gender") == "nu" else "Minh Quân")
        infer_kw["voice"] = base_voice

    speed_native = False
    if mode == "cpu_nano":
        # v3 Nano ho tro speed goc ngay trong duration predictor -> khong can time_stretch DSP!
        infer_kw["speed"] = total_speed
        speed_native = True
    else:
        infer_kw["silence_p"] = float(prof.get("silence_p", 0.15))
        infer_kw["temperature"] = float(prof.get("temperature", 0.8))

    return infer_kw, total_pitch, total_speed, total_reverb, speed_native


def synthesize_mp3(
    text: str,
    voice_id: str,
    tone: str = "goc",
    speed: float = 1.0,
    trim: bool = True,
) -> bytes:
    """Tong hop mot doan van ban thanh MP3 bytes hoan toan cuc bo."""
    global _LAST_MS, _LAST_RTF
    if nzm_tts.active():
        mp3_nzm = nzm_tts.synthesize_mp3(text, voice_id, tone=tone, speed=speed, trim=trim, data_dir=_DATA_DIR)
        if mp3_nzm is not None:
            _LAST_MS = nzm_tts.last_meta.get("elapsed_ms")
            _LAST_RTF = nzm_tts.last_meta.get("rtf")
            return mp3_nzm
    t0 = time.perf_counter()
    tts = get_engine()
    mode = _LOADED_MODE or _ACTIVE_MODE
    sr = int(getattr(tts, "sample_rate", 48000))
    infer_kw, total_pitch, total_speed, total_reverb, speed_native = _prepare_infer_params(voice_id, tone, speed, mode)

    with _SYNTH_LOCK:
        audio = tts.infer(text=text, **infer_kw)

    mp3 = _postprocess_to_mp3(audio, sr, total_pitch, total_speed, total_reverb, trim=trim, speed_already_applied=speed_native)
    dt = time.perf_counter() - t0
    dur = len(audio) / max(1, sr)
    _LAST_MS = int(dt * 1000)
    _LAST_RTF = round(dt / dur, 2) if dur > 0.05 else None
    return mp3


def synthesize_batch_mp3(
    texts: list[str],
    voice_id: str,
    tone: str = "goc",
    speed: float = 1.0,
    trim: bool = True,
    batch_size: int = 16,
) -> list[bytes]:
    """Tong hop HANG LOAT nhieu doan cung giong trong mot luot GPU batch (sieu nhanh tren RTX 5060)."""
    global _LAST_MS, _LAST_RTF
    if not texts:
        return []
    if nzm_tts.active():
        batch_nzm = nzm_tts.synthesize_batch_mp3(texts, voice_id, tone=tone, speed=speed, trim=trim, data_dir=_DATA_DIR)
        if batch_nzm is not None:
            _LAST_MS = nzm_tts.last_meta.get("elapsed_ms")
            _LAST_RTF = nzm_tts.last_meta.get("rtf")
            return batch_nzm
    tts = get_engine()
    mode = _LOADED_MODE or _ACTIVE_MODE
    sr = int(getattr(tts, "sample_rate", 48000))
    infer_kw, total_pitch, total_speed, total_reverb, speed_native = _prepare_infer_params(voice_id, tone, speed, mode)

    if mode == "gpu_turbo" and len(texts) > 1 and hasattr(tts, "infer_batch"):
        batch_kw = {k: v for k, v in infer_kw.items() if k != "silence_p"}
        with _SYNTH_LOCK:
            wavs = tts.infer_batch(texts, batch_size=batch_size, **batch_kw)
        return [
            _postprocess_to_mp3(w, sr, total_pitch, total_speed, total_reverb, trim=trim, speed_already_applied=speed_native)
            for w in wavs
        ]

    # CPU/single fallback
    return [synthesize_mp3(t, voice_id, tone=tone, speed=speed, trim=trim) for t in texts]
