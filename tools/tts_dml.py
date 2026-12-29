#!/usr/bin/env python3
"""Tổng hợp giọng đọc tiếng Việt VieNeu-TTS ONNX trên DirectML / CPU (0% PyTorch, 0% CUDA).

Giao diện CLI theo thiết kế AI_ENGINE_DESIGN.md mục 3.5:
    tts_dml.py list-voices [--data-dir <dir>] [--json]
    tts_dml.py "<text>" --voice mai_anh --tone goc --speed 1.0
        --mode auto|dml|cpu-int8|cpu-nano|nano-dml
        --out out.wav [--polish] [--ref-audio ref.wav] [--no-trim]
        [--data-dir <dir>] [--models-dir <dir>] [--json]
    tts_dml.py --jobs jobs.json --voice ngoc_huyen --tone goc --speed 1.0
        --mode auto [--polish] [--no-trim] [--data-dir <dir>] [--models-dir <dir>] [--json]
    tts_dml.py --serve-stdio --mode auto --idle-unload-s 90
        [--data-dir <dir>] [--models-dir <dir>]

Kết quả định tuyến subgraph từ spike thực nghiệm trên RTX 5060 (ORT DirectML 1.24.4):
  - auto     : v3 Turbo onnx_int8 (48 kHz) — backbone/acoustic CPU + MOSS codec DML (nếu có) -> RTF ~0.13-0.16
  - dml      : v3 Turbo onnx_update fp32 (48 kHz) — prefill/decode/MOSS DML + acoustic CPU -> RTF ~0.23
               (lưu ý: acoustic_cached gọi 16 kernel nhỏ/frame nên trên DML chậm ~18x do launch overhead)
               nếu không có DmlExecutionProvider -> thoát mã 1 + JSON {"ok": false}
  - cpu-int8 : v3 Turbo onnx_int8 (48 kHz) — 100% CPU
  - cpu-nano : v3 Nano (24 kHz) — 100% CPU, hỗ trợ speed gốc trong duration predictor
  - nano-dml : v3 Nano (24 kHz) — text_encoder/duration_predictor CPU + vector_estimator/codec_decoder DML -> RTF ~0.09

Phụ thuộc tối thiểu (0% torch):
  - numpy, scipy, soundfile, soxr, librosa (chỉ khi đổi pitch), lameenc (chỉ khi xuất .mp3)
  - onnxruntime (từ <nZ_Media>/shared/ort_dml hoặc hệ thống)
  - sea_g2p (Rust .pyd, ~65 MB), tokenizers (Rust .pyd, ~7.8 MB), vieneu_utils (pure Python, ~0.1 MB)
  - kaldi_native_fbank (~1 MB, chỉ khi clone giọng qua --ref-audio)
"""
from __future__ import annotations

import argparse
from collections import OrderedDict, deque
import concurrent.futures
import gc
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Optional
import unicodedata
import wave

import numpy as np

# Đảm bảo UTF-8 trên Windows stdout/stderr để không lỗi ký tự tiếng Việt trong JSON
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# ── Đường dẫn mặc định ────────────────────────────────────────────────────────
_SCRIPT_DIR = Path(__file__).resolve().parent
_MEDIA_ROOT = _SCRIPT_DIR.parent
DEFAULT_ORT_DML_DIR = Path(os.environ.get("NZM_ORT_DML_DIR") or (_MEDIA_ROOT / "shared" / "ort_dml"))
DEFAULT_MODELS_DIR = Path(os.environ.get("NZM_MODELS_DIR") or (_MEDIA_ROOT / "models")) / "tts"
DEFAULT_NZM_EXE = Path(os.environ.get("NZM_EXE") or (_MEDIA_ROOT / "dist" / "nzm.exe"))
DEFAULT_VI_TTS_DATA = _MEDIA_ROOT / "apps" / "nZ_vi_tts" / "data"
DEFAULT_DEPS_CANDIDATES = [
    os.environ.get("NZM_TTS_DEPS_DIR", ""),
    str(_MEDIA_ROOT / "shared" / "tts_deps"),
    str(_MEDIA_ROOT / "apps" / "nZ_vi_tts" / ".venv" / "Lib" / "site-packages"),
]

_V3_TURBO_SLUG = "models--pnnbao-ump--VieNeu-TTS-v3-Turbo"
_V3_NANO_SLUG = "models--pnnbao-ump--VieNeu-TTS-v3-Nano"
_MOSS_ONNX_SLUG = "models--OpenMOSS-Team--MOSS-Audio-Tokenizer-Nano-ONNX"

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_DECODE_WINDOW = 25          # frames/lần gọi streaming codec (tránh phình RAM của decode_full)
_MAX_REF_SECONDS_TURBO = 8.0
_MAX_CHUNK_SECONDS_NANO = 15.0
_MIN_NANO_FRAMES = 2
_DEFAULT_REP_WINDOW = 64

# ── Bảng giọng & sắc thái (khớp 100% apps/nZ_vi_tts/tts_engine.py) ────────────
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

BUILTIN_VOICES: dict[str, dict[str, Any]] = {
    # --- Nhóm nổi bật / custom đã test ---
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
    # --- Giọng Nữ miền Bắc ---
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
    # --- Giọng Nam miền Bắc ---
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

# (nhãn, pitch_semitones, speed_mul, reverb_amount)
TONES: dict[str, tuple[str, float, float, float]] = {
    "goc":    ("Gốc", 0.0, 1.0, 0.0),
    "tram":   ("Trầm", -1.5, 1.0, 0.0),
    "ratram": ("Rất trầm", -3.0, 0.98, 0.0),
    "cao":    ("Cao", 1.5, 1.0, 0.0),
    "ratcao": ("Rất cao", 3.0, 1.0, 0.0),
    "am":     ("Ấm áp (trầm, chậm hơn)", -1.0, 0.92, 0.0),
    "mami":   ("Ma mị (trầm, vang tối)", -2.0, 1.02, 0.75),
}

VALID_MODES = ("auto", "dml", "cpu-int8", "cpu-nano", "nano-dml")


# ── Tiện ích JSON / tiến trình ────────────────────────────────────────────────
def emit_progress(stage: str, progress: float, detail: str = "") -> None:
    payload: dict[str, Any] = {
        "stage": stage,
        "progress": round(max(0.0, min(1.0, float(progress))), 4),
    }
    if detail:
        payload["detail"] = detail
    sys.stderr.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stderr.flush()


def emit_json(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


# ── Nạp dependency nhẹ TUYỆT ĐỐI KHÔNG kéo torch ──────────────────────────────
_ORT_MOD = None
_DEPS_LOADED = False


def load_onnxruntime():
    """Nạp `onnxruntime` ưu tiên từ `<nZ_Media>/shared/ort_dml` để có DmlExecutionProvider."""
    global _ORT_MOD
    if _ORT_MOD is not None:
        return _ORT_MOD
    ort_dir = DEFAULT_ORT_DML_DIR
    if ort_dir.is_dir():
        s = str(ort_dir.resolve())
        if s not in sys.path:
            sys.path.insert(0, s)
    import onnxruntime as ort  # noqa: PLC0415
    _ORT_MOD = ort
    return ort


def _deps_dirs() -> list[Path]:
    out: list[Path] = []
    for raw in DEFAULT_DEPS_CANDIDATES:
        if raw:
            p = Path(raw)
            if p.is_dir():
                out.append(p)
    return out


def _import_isolated_pkg(pkg_name: str, optional: bool = False):
    """Nạp duy nhất thư mục package `pkg_name` (KHÔNG thêm cả site-packages có torch vào sys.path)."""
    if pkg_name in sys.modules:
        return sys.modules[pkg_name]
    try:
        return __import__(pkg_name)
    except ImportError:
        pass
    for root in _deps_dirs():
        pkg_dir = root / pkg_name
        init_py = pkg_dir / "__init__.py"
        if init_py.is_file():
            spec = importlib.util.spec_from_file_location(
                pkg_name,
                str(init_py),
                submodule_search_locations=[str(pkg_dir)],
            )
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                sys.modules[pkg_name] = mod
                spec.loader.exec_module(mod)
                return mod
    if optional:
        return None
    raise RuntimeError(
        f"Thiếu gói phụ thuộc nhẹ '{pkg_name}' (0% torch). "
        f"Đã tìm trong: {[str(d) for d in _deps_dirs()]}. "
        f"Có thể đặt NZM_TTS_DEPS_DIR trỏ tới thư mục chứa {pkg_name}."
    )


def ensure_tts_deps() -> None:
    global _DEPS_LOADED
    if _DEPS_LOADED:
        return
    _import_isolated_pkg("sea_g2p")
    _import_isolated_pkg("tokenizers")
    _import_isolated_pkg("vieneu_utils")
    _DEPS_LOADED = True


def _assert_no_torch() -> bool:
    return "torch" not in sys.modules


def _apply_pronunciations(text: str, pronunciations: Optional[dict[str, str]]) -> str:
    """Áp dụng từ điển phát âm trước khi gọi `phonemize_text_with_emotions`.

    Ưu tiên dùng `nz_media_sdk.vietnamese_ai.apply_pronunciation_dict`, fallback
    sang regex thuần nếu SDK không có trên `sys.path`.
    """
    if not text or not pronunciations or not isinstance(pronunciations, dict):
        return text
    try:
        from nz_media_sdk.vietnamese_ai import apply_pronunciation_dict  # noqa: PLC0415
        return apply_pronunciation_dict(text, pronunciations)
    except Exception:
        sdk_root = _MEDIA_ROOT / "shared_code"
        if sdk_root.is_dir() and str(sdk_root) not in sys.path:
            sys.path.insert(0, str(sdk_root))
            try:
                from nz_media_sdk.vietnamese_ai import apply_pronunciation_dict  # noqa: PLC0415
                return apply_pronunciation_dict(text, pronunciations)
            except Exception:
                pass
    norm_text = unicodedata.normalize("NFC", str(text))
    pairs: list[tuple[str, str]] = []
    lookup: dict[str, str] = {}
    for k, v in pronunciations.items():
        if not isinstance(k, str) or not isinstance(v, str):
            continue
        kn = unicodedata.normalize("NFC", k).strip()
        vn = unicodedata.normalize("NFC", v).strip()
        if not kn:
            continue
        pairs.append((kn, vn))
        lookup[kn.casefold()] = vn
    if not pairs:
        return norm_text
    pairs.sort(key=lambda kv: -len(kv[0]))
    pat = re.compile(
        r"(?<!\w)(?:" + "|".join(re.escape(k) for k, _ in pairs) + r")(?!\w)",
        flags=re.IGNORECASE | re.UNICODE,
    )
    return pat.sub(lambda m: lookup.get(m.group(0).casefold(), m.group(0)), norm_text)


def _load_pronunciation_json(path_str: str) -> dict[str, str]:
    p = Path(path_str)
    if not p.is_file():
        raise FileNotFoundError(f"Không tìm thấy tệp từ điển phát âm: {p}")
    raw = json.loads(p.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError(f"Từ điển phát âm phải là JSON object: {p}")
    return {str(k): str(v) for k, v in raw.items() if isinstance(k, str) and isinstance(v, str)}


def _find_voice_asset(filename: str, models_dir: Optional[Path] = None) -> Path:
    candidates: list[Path] = []
    if models_dir:
        candidates.append(models_dir / filename)
        candidates.append(models_dir / "assets" / filename)
    candidates.append(DEFAULT_MODELS_DIR / filename)
    for root in _deps_dirs():
        candidates.append(root / "vieneu" / "assets" / filename)
    for c in candidates:
        if c.is_file():
            return c
    raise FileNotFoundError(
        f"Không tìm thấy tệp preset giọng '{filename}'. Đã tìm: {[str(c) for c in candidates]}"
    )


# ── Định vị model snapshot (<nZ_Media>/models/tts hoặc HF cache) ──────────────
def _hub_dir() -> Path:
    return Path(os.environ.get("HF_HUB_CACHE") or (Path.home() / ".cache" / "huggingface" / "hub"))


def _find_hf_snapshot(repo_slug: str, required_rel: str) -> Optional[Path]:
    snaps = _hub_dir() / repo_slug / "snapshots"
    if not snaps.is_dir():
        return None
    for d in sorted(snaps.iterdir(), reverse=True):
        if d.is_dir() and (d / required_rel).exists():
            return d
    return None


def _resolve_turbo_dir(subfolder: str, models_dir: Optional[Path] = None) -> tuple[Path, Path]:
    """Trả về (thư_mục_onnx_subfolder, thư_mục_repo_root_cho_clone)."""
    roots: list[Path] = []
    if models_dir:
        roots.append(models_dir / "v3-turbo")
        roots.append(models_dir)
    roots.append(DEFAULT_MODELS_DIR / "v3-turbo")
    for r in roots:
        sub = r / subfolder
        if (sub / "vieneu_prefill.onnx").is_file() and (sub / "vieneu_v3_heads.npz").is_file():
            return sub, r
    snap = _find_hf_snapshot(_V3_TURBO_SLUG, f"{subfolder}/vieneu_prefill.onnx")
    if snap is not None:
        return snap / subfolder, snap
    raise FileNotFoundError(
        f"Không tìm thấy model VieNeu-TTS-v3-Turbo/{subfolder}. "
        f"Đã tìm trong {models_dir or DEFAULT_MODELS_DIR} và HF cache ({_hub_dir()})."
    )


def _resolve_moss_dir(models_dir: Optional[Path] = None) -> Path:
    roots: list[Path] = []
    if models_dir:
        roots.append(models_dir / "moss-onnx")
        roots.append(models_dir)
    roots.append(DEFAULT_MODELS_DIR / "moss-onnx")
    for r in roots:
        if (r / "moss_audio_tokenizer_decode_full.onnx").is_file():
            return r
    snap = _find_hf_snapshot(_MOSS_ONNX_SLUG, "moss_audio_tokenizer_decode_full.onnx")
    if snap is not None:
        return snap
    raise FileNotFoundError(
        f"Không tìm thấy model MOSS-Audio-Tokenizer-Nano-ONNX. "
        f"Đã tìm trong {models_dir or DEFAULT_MODELS_DIR} và HF cache ({_hub_dir()})."
    )


def _resolve_nano_dir(models_dir: Optional[Path] = None) -> Path:
    roots: list[Path] = []
    if models_dir:
        roots.append(models_dir / "v3-nano")
        roots.append(models_dir)
    roots.append(DEFAULT_MODELS_DIR / "v3-nano")
    for r in roots:
        if (r / "text_encoder.onnx").is_file() and (r / "vector_estimator.onnx").is_file():
            return r
    snap = _find_hf_snapshot(_V3_NANO_SLUG, "text_encoder.onnx")
    if snap is not None:
        return snap
    raise FileNotFoundError(
        f"Không tìm thấy model VieNeu-TTS-v3-Nano. "
        f"Đã tìm trong {models_dir or DEFAULT_MODELS_DIR} và HF cache ({_hub_dir()})."
    )


# ── Quản lý danh sách giọng (builtin + custom từ data_dirs) ───────────────────
def _collect_data_dirs(explicit: Optional[list[str]] = None) -> list[Path]:
    raw: list[str] = []
    if explicit:
        raw.extend(explicit)
    env_multi = os.environ.get("NZTV_TTS_DATA_DIRS", "")
    if env_multi:
        raw.extend(d for d in env_multi.split(os.pathsep) if d.strip())
    env_one = os.environ.get("NZTV_TTS_DATA", "")
    if env_one:
        raw.append(env_one)
    if DEFAULT_VI_TTS_DATA.is_dir():
        raw.append(str(DEFAULT_VI_TTS_DATA))
    seen: set[str] = set()
    out: list[Path] = []
    for item in raw:
        try:
            p = Path(item).resolve()
        except OSError:
            continue
        k = str(p).lower()
        if k not in seen and p.is_dir():
            seen.add(k)
            out.append(p)
    return out


def load_all_voices(data_dirs: Optional[list[Path]] = None) -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for k, v in BUILTIN_VOICES.items():
        merged[k] = {**v, "id": k, "builtin": True}
    for d in (data_dirs or []):
        cf = d / "custom_voices.json"
        if not cf.is_file():
            continue
        try:
            raw = json.loads(cf.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(raw, dict):
            for k, v in raw.items():
                if k not in BUILTIN_VOICES and isinstance(v, dict):
                    merged[k] = {**v, "id": k, "builtin": False, "_data_dir": str(d)}
    return merged


def resolve_voice_id(voice: str, all_voices: dict[str, dict[str, Any]]) -> Optional[str]:
    if not isinstance(voice, str):
        return None
    v = voice.strip()
    if v in all_voices:
        return v
    if v in LEGACY_VOICE_MAP:
        return LEGACY_VOICE_MAP[v]
    vl = v.lower()
    if vl in LEGACY_VOICE_MAP:
        return LEGACY_VOICE_MAP[vl]
    for vid, prof in all_voices.items():
        if vid.lower() == vl or str(prof.get("base", "")).lower() == vl:
            return vid
    return None


# ── Tiền xử lý clone giọng (100% numpy + soxr + kaldi-native-fbank + ORT) ─────
_DEN_N_FFT = 1680
_DEN_HOP = 420
_DEN_SR = 44100
_DEN_WIN = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(_DEN_N_FFT) / _DEN_N_FFT)


def _load_mono_wav(path: str | Path) -> tuple[np.ndarray, int]:
    import soundfile as sf  # noqa: PLC0415
    wav, sr = sf.read(str(path), dtype="float32", always_2d=True)
    return np.asarray(wav.mean(axis=1), dtype=np.float32).reshape(-1), int(sr)


def _resample_soxr(wav: np.ndarray, sr: int, target_sr: int) -> np.ndarray:
    if sr == target_sr:
        return np.asarray(wav, dtype=np.float32)
    import soxr  # noqa: PLC0415
    return soxr.resample(np.asarray(wav, dtype=np.float32), sr, target_sr).astype(np.float32)


def _trim_ref_audio(wav: np.ndarray, sr: int, top_db: int = 30) -> np.ndarray:
    nonzero = np.flatnonzero(np.abs(wav) > 1e-5)
    if nonzero.size == 0:
        return wav
    try:
        import librosa  # noqa: PLC0415
        trimmed, _ = librosa.effects.trim(wav, top_db=top_db)
        if len(trimmed) > 0:
            return np.asarray(trimmed, dtype=np.float32)
    except Exception:
        pass
    s = max(int(nonzero[0]) - int(0.01 * sr), 0)
    e = min(int(nonzero[-1]) + int(0.01 * sr), len(wav))
    return wav[s:e].astype(np.float32)


def _denoise_onnx(sess, wav: np.ndarray, sr: int) -> np.ndarray:
    w = _resample_soxr(wav, sr, _DEN_SR)
    length = len(w)
    abs_max = max(float(np.abs(w).max()), 1e-7)
    wp = np.pad(w / abs_max, (0, 441))
    wp = wp / (np.abs(wp).max() + 1e-7)
    pad = _DEN_N_FFT // 2
    xp = np.pad(wp, (pad, pad), mode="reflect")
    n = 1 + (len(xp) - _DEN_N_FFT) // _DEN_HOP
    idx = np.arange(_DEN_N_FFT)[None, :] + _DEN_HOP * np.arange(n)[:, None]
    frames = xp[idx] * _DEN_WIN[None, :]
    spec = np.fft.rfft(frames, n=_DEN_N_FFT, axis=1).T[:, :-1]
    mag = np.abs(spec)
    phi = np.angle(spec)
    o = sess.run(None, {
        "mag": mag[None].astype(np.float32),
        "cos": np.cos(phi)[None].astype(np.float32),
        "sin": np.sin(phi)[None].astype(np.float32),
    })
    sep_spec = o[0][0] * (o[1][0] + 1j * o[2][0])
    sep_spec = np.concatenate([sep_spec, sep_spec[:, -1:]], axis=1)
    ifrms = np.fft.irfft(sep_spec, n=_DEN_N_FFT, axis=0) * _DEN_WIN[:, None]
    t_len = sep_spec.shape[1]
    siglen = _DEN_N_FFT + _DEN_HOP * (t_len - 1)
    out = np.zeros(siglen, dtype=np.float64)
    wsum = np.zeros(siglen, dtype=np.float64)
    w2 = _DEN_WIN ** 2
    for i in range(t_len):
        s = i * _DEN_HOP
        out[s:s + _DEN_N_FFT] += ifrms[:, i]
        wsum[s:s + _DEN_N_FFT] += w2
    out = out / np.maximum(wsum, 1e-11)
    out = out[pad:siglen - pad]
    if len(out) < len(wp):
        out = np.pad(out, (0, len(wp) - len(out)))
    return (out[:length] * abs_max).astype(np.float32)


def _extract_speaker_emb_onnx(sess, wav: np.ndarray, sr: int) -> np.ndarray:
    knf = _import_isolated_pkg("kaldi_native_fbank")
    w16 = _resample_soxr(wav, sr, 16000)
    opts = knf.FbankOptions()
    opts.frame_opts.samp_freq = 16000
    opts.frame_opts.frame_shift_ms = 10.0
    opts.frame_opts.frame_length_ms = 25.0
    opts.frame_opts.dither = 0.0
    opts.frame_opts.snip_edges = True
    opts.frame_opts.window_type = "povey"
    opts.frame_opts.remove_dc_offset = True
    opts.frame_opts.preemph_coeff = 0.97
    opts.mel_opts.num_bins = 80
    fb = knf.OnlineFbank(opts)
    fb.accept_waveform(16000, w16)
    fb.input_finished()
    n = fb.num_frames_ready
    if n == 0:
        raise ValueError("File giọng mẫu quá ngắn để trích đặc trưng fbank.")
    feat = np.stack([fb.get_frame(i) for i in range(n)]).astype(np.float32)
    feat = feat - feat.mean(axis=0, keepdims=True)
    inp_name = sess.get_inputs()[0].name
    out_name = sess.get_outputs()[0].name
    out = sess.run([out_name], {inp_name: feat[None].astype(np.float32)})[0]
    return out[0].astype(np.float32)


# ── Lịch sử lặp & sampling (khớp onnx_runtime_lite.py) ────────────────────────
class _RepetitionHistory:
    def __init__(self, n_vq: int, window: int = _DEFAULT_REP_WINDOW):
        self.window = max(1, int(window))
        self.queues = [deque() for _ in range(n_vq)]
        self.counts = [{} for _ in range(n_vq)]

    def add(self, ch: int, code: int) -> None:
        q = self.queues[ch]
        c = self.counts[ch]
        q.append(code)
        c[code] = c.get(code, 0) + 1
        if len(q) > self.window:
            old = q.popleft()
            nv = c[old] - 1
            if nv <= 0:
                del c[old]
            else:
                c[old] = nv

    def __getitem__(self, ch: int) -> dict[int, int]:
        return self.counts[ch]


def _softmax(x: np.ndarray) -> np.ndarray:
    x = x - np.max(x)
    e = np.exp(x)
    return e / np.sum(e)


def _sample_logits(
    logits: np.ndarray,
    temperature: float,
    top_k: int,
    top_p: float,
    rep_pen: float,
    prev: Optional[dict[int, int]],
) -> int:
    lg = logits.astype(np.float32)
    if not math.isclose(rep_pen, 1.0) and prev:
        idx = np.fromiter(prev, dtype=np.int64, count=len(prev))
        sel = lg[idx]
        lg = lg.copy()
        lg[idx] = np.where(sel < 0, sel * rep_pen, sel / rep_pen)
    if not (temperature and temperature > 0):
        return int(lg.argmax())
    lg = lg / float(temperature)
    v = lg.shape[-1]
    if top_k and 0 < int(top_k) < v:
        k = int(top_k)
        cand = np.argpartition(lg, -k)[-k:]
    else:
        cand = np.arange(v)
    cs = lg[cand]
    order = np.argsort(cs)[::-1]
    cand = cand[order]
    p = _softmax(cs[order])
    if top_p and top_p < 1.0:
        keep = (np.cumsum(p) - p) < top_p
        p = p * keep
        s = float(p.sum())
        if s > 0:
            p = p / s
    return int(cand[np.random.choice(cand.shape[-1], p=p)])


# ── Engine helper ─────────────────────────────────────────────────────────────
def _make_session_options(ort, is_dml: bool, threads: int = 0, allow_spinning: bool = False):
    so = ort.SessionOptions()
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    so.log_severity_level = 3
    if is_dml:
        so.enable_mem_pattern = False
        so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    else:
        so.inter_op_num_threads = 1
        intra = int(threads) if threads and threads > 0 else min(max((os.cpu_count() or 8) // 2, 1), 8)
        so.intra_op_num_threads = intra
        so.add_session_config_entry("session.intra_op.allow_spinning", "1" if allow_spinning else "0")
    return so


def _dml_device_name() -> str:
    """Tên GPU trên Windows qua WMI nhẹ (fallback chuỗi ngắn nếu lỗi)."""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name) -join '; '"],
            capture_output=True, text=True, timeout=4, creationflags=_NO_WINDOW,
        )
        txt = (r.stdout or "").strip()
        if txt:
            return txt
    except Exception:
        pass
    return "DirectML DX12 GPU"


# ── Engine v3 Turbo ONNX (48 kHz, hybrid DirectML / CPU) ──────────────────────
class TurboOnnxEngine:
    SAMPLE_RATE = 48_000

    def __init__(
        self,
        *,
        precision: str,           # "int8" | "fp32"
        use_dml_prefill: bool,
        use_dml_decode: bool,
        use_dml_codec: bool,
        models_dir: Optional[Path] = None,
        threads: int = 0,
    ):
        ensure_tts_deps()
        from tokenizers import Tokenizer  # noqa: PLC0415
        from vieneu_utils.core_utils import strip_encoder_pad_frame  # noqa: PLC0415

        self.ort = load_onnxruntime()
        self.precision = precision
        self.subfolder = "onnx_int8" if precision == "int8" else "onnx_update"
        self.vd, self.repo_root = _resolve_turbo_dir(self.subfolder, models_dir)
        self.cd = _resolve_moss_dir(models_dir)
        self._lock = threading.RLock()
        cpu_thr = int(threads) if threads and threads > 0 else min(max((os.cpu_count() or 8) // 2, 1), 4)
        self._so_cpu = _make_session_options(self.ort, False, cpu_thr, allow_spinning=True)
        self._so_dml = _make_session_options(self.ort, True, cpu_thr)

        dml_prov = ["DmlExecutionProvider", "CPUExecutionProvider"]
        cpu_prov = ["CPUExecutionProvider"]

        def _open(path: Path, want_dml: bool):
            return self.ort.InferenceSession(
                str(path),
                self._so_dml if want_dml else self._so_cpu,
                providers=dml_prov if want_dml else cpu_prov,
            )

        self.sess_pre = _open(self.vd / "vieneu_prefill.onnx", use_dml_prefill)
        self.sess_dec = _open(self.vd / "vieneu_decode_step.onnx", use_dml_decode)
        # acoustic_cached gọi 16 kernel 1-token liên tiếp/frame -> luôn nhanh hơn ~18x trên CPU
        self.sess_ac = _open(self.vd / "vieneu_acoustic_cached.onnx", False)

        self.sess_codec_step = None
        self.sess_codec_dec = None
        self._codec_stream_spec = None
        self._codec_step_out_names: list[str] = []
        meta_path = self.cd / "codec_browser_onnx_meta.json"
        step_path = self.cd / "moss_audio_tokenizer_decode_step.onnx"
        if meta_path.is_file() and step_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                self._codec_stream_spec = meta.get("streaming_decode")
                self.sess_codec_step = _open(step_path, use_dml_codec)
                self._codec_step_out_names = [o.name for o in self.sess_codec_step.get_outputs()]
            except Exception:
                self.sess_codec_step = None
        if self.sess_codec_step is None:
            self.sess_codec_dec = _open(self.cd / "moss_audio_tokenizer_decode_full.onnx", use_dml_codec)

        self.providers_map = {
            "prefill": self.sess_pre.get_providers()[0],
            "decode_step": self.sess_dec.get_providers()[0],
            "acoustic": self.sess_ac.get_providers()[0],
            "moss_codec": (self.sess_codec_step or self.sess_codec_dec).get_providers()[0],
        }
        uses_any_dml = any(p == "DmlExecutionProvider" for p in self.providers_map.values())
        self.backend_used = "directml" if uses_any_dml else "cpu"

        # Config + embeddings
        c = json.loads((self.vd / "config.json").read_text(encoding="utf-8"))
        self.n_vq = int(c["n_vq"])
        self.hidden = int(c["hidden_size"])
        self.L = int(c["num_hidden_layers"])
        self.L_loc = int(c.get("local_num_hidden_layers", 1))
        self.nH_loc = int(c.get("local_num_attention_heads", 8))
        self.hd_loc = self.hidden // self.nH_loc
        self._empty_ac_kv = np.zeros((1, self.nH_loc, 0, self.hd_loc), dtype=np.float32)
        self._ac_pos01 = np.array([[0, 1]], np.int64)
        self._ac_pos_ch = [np.array([[ch + 1]], np.int64) for ch in range(1, self.n_vq)]
        self.audio_pad = int(c["audio_pad_token_id"])
        self.tps = int(c["text_prompt_start_token_id"])
        self.tpe = int(c["text_prompt_end_token_id"])
        self.sgs = int(c["speech_generation_start_token_id"])
        self.eos_speech = int(c["speech_generation_end_token_id"])
        self.ref_slot = int(c["audio_ref_slot_token_id"])
        self.default_style_id = int(c.get("default_style_token_id", 16))
        self.use_speaker_embedding = bool(c.get("use_speaker_embedding", False))

        z = np.load(self.vd / "vieneu_v3_heads.npz")
        self.text_emb = z["text_emb"].astype(np.float32)
        self.audio_emb = z["audio_emb"].astype(np.float32)
        if self.use_speaker_embedding and "xvec_w" in z:
            self.xvec_w = z["xvec_w"].astype(np.float32)
            self.xvec_b = z["xvec_b"].astype(np.float32)
            self.xvec_ln_w = z["xvec_ln_w"].astype(np.float32)
            self.xvec_ln_b = z["xvec_ln_b"].astype(np.float32)
            self.xvec_ln_eps = float(z["xvec_ln_eps"])
        else:
            self.xvec_w = None

        self.tokenizer = Tokenizer.from_file(str(self.vd / "tokenizer.json"))

        # Preset voices
        voices_path = _find_voice_asset("voices_v3_turbo.json", models_dir)
        data = json.loads(voices_path.read_text(encoding="utf-8"))
        self.presets: dict[str, dict[str, Any]] = {}
        self.aliases: dict[str, str] = {}
        for name, v in data.get("presets", {}).items():
            emb = v.get("speaker_emb")
            codes = v.get("codes")
            self.presets[name] = {
                "speaker_emb": np.asarray(emb, dtype=np.float32) if emb is not None else None,
                "codes": strip_encoder_pad_frame(np.asarray(codes, dtype=np.int64)) if codes is not None else None,
            }
            for a in v.get("aliases") or []:
                if a and a != name:
                    self.aliases[str(a)] = name

        # Clone sessions (lazy)
        self._sess_den = None
        self._sess_spk = None
        self._sess_codec_enc = None
        self._ref_cache: OrderedDict[tuple[str, bool], tuple[np.ndarray, np.ndarray]] = OrderedDict()

    def _resolve_preset(self, name: str) -> tuple[np.ndarray, Optional[np.ndarray]]:
        if name not in self.presets:
            name = self.aliases.get(name, name)
        if name not in self.presets:
            raise ValueError(f"Không tìm thấy preset Turbo '{name}'.")
        p = self.presets[name]
        return p["speaker_emb"], p["codes"]

    def _ensure_clone_sessions(self) -> None:
        if self._sess_spk is None:
            spk_path = self.repo_root / "speaker_encoder.onnx"
            if not spk_path.is_file():
                raise FileNotFoundError(f"Thiếu {spk_path} để clone giọng.")
            self._sess_spk = self.ort.InferenceSession(str(spk_path), self._so_cpu, providers=["CPUExecutionProvider"])
        if self._sess_codec_enc is None:
            enc_path = self.cd / "moss_audio_tokenizer_encode.onnx"
            if not enc_path.is_file():
                raise FileNotFoundError(f"Thiếu {enc_path} để mã hóa giọng mẫu.")
            self._sess_codec_enc = self.ort.InferenceSession(str(enc_path), self._so_cpu, providers=["CPUExecutionProvider"])
        if self._sess_den is None:
            den_path = self.repo_root / "denoiser.onnx"
            if den_path.is_file():
                self._sess_den = self.ort.InferenceSession(str(den_path), self._so_cpu, providers=["CPUExecutionProvider"])

    def _enroll_ref(self, ref_audio: str | Path, denoise: bool = True) -> tuple[np.ndarray, np.ndarray]:
        from vieneu_utils.core_utils import CODEC_SAMPLES_PER_FRAME, pad_to_codec_frame  # noqa: PLC0415
        p = Path(ref_audio)
        if not p.is_file():
            raise FileNotFoundError(f"Không tìm thấy file giọng mẫu: {p}")
        digest = hashlib.blake2b(p.read_bytes(), digest_size=16).hexdigest()
        key = (digest, bool(denoise))
        if key in self._ref_cache:
            self._ref_cache.move_to_end(key)
            return self._ref_cache[key]

        self._ensure_clone_sessions()
        wav, sr = _load_mono_wav(p)
        wav = _trim_ref_audio(wav, sr)
        if len(wav) > int(_MAX_REF_SECONDS_TURBO * sr):
            wav = wav[: int(_MAX_REF_SECONDS_TURBO * sr)]
        if denoise and self._sess_den is not None:
            wav = _denoise_onnx(self._sess_den, wav, sr)
            sr = _DEN_SR
        spk_emb = _extract_speaker_emb_onnx(self._sess_spk, wav, sr)
        w48 = _resample_soxr(wav, sr, self.SAMPLE_RATE)
        w48 = pad_to_codec_frame(w48, self.SAMPLE_RATE)
        n_frames = len(w48) // CODEC_SAMPLES_PER_FRAME
        stereo = np.stack([w48, w48])[None].astype(np.float32)
        lens = np.array([stereo.shape[-1]], dtype=np.int32)
        out = self._sess_codec_enc.run(None, {"waveform": stereo, "input_lengths": lens})
        ref_codes = np.asarray(out[0][0], dtype=np.int64)[:n_frames]
        res = (spk_emb, ref_codes)
        self._ref_cache[key] = res
        while len(self._ref_cache) > 16:
            self._ref_cache.popitem(last=False)
        return res

    def _speaker_anchor(self, spk_emb: Optional[np.ndarray]) -> Optional[np.ndarray]:
        if not self.use_speaker_embedding:
            return None
        if spk_emb is None or self.xvec_w is None:
            raise ValueError("Thiếu speaker_emb hoặc xvec_proj weights.")
        v = np.asarray(spk_emb, dtype=np.float32).reshape(-1)
        v = v @ self.xvec_w.T + self.xvec_b
        v = (v - v.mean()) / np.sqrt(v.var() + self.xvec_ln_eps)
        return (v * self.xvec_ln_w + self.xvec_ln_b).astype(np.float32)

    def _embed_rows(self, rows: np.ndarray, anchor: Optional[np.ndarray]) -> np.ndarray:
        emb = self.text_emb[rows[:, 0]]
        for ch in range(self.n_vq):
            ids = rows[:, ch + 1]
            valid = ids != self.audio_pad
            safe = np.where(valid, ids, 0)
            emb = emb + self.audio_emb[ch][safe] * valid[:, None]
        if anchor is not None:
            emb = emb + anchor[None]
        return emb[None].astype(np.float32)

    def _embed_single_slot(self, codes: list[int], anchor: Optional[np.ndarray]) -> np.ndarray:
        emb = self.text_emb[self.sgs].copy()
        for ch, code in enumerate(codes):
            if code != self.audio_pad:
                emb += self.audio_emb[ch][code]
        if anchor is not None:
            emb += anchor
        return emb.reshape(1, 1, self.hidden)

    def _build_rows(self, phonemes: str, ref_codes: Optional[np.ndarray]) -> np.ndarray:
        phone_ids = self.tokenizer.encode(phonemes, add_special_tokens=False).ids
        text_ids = [self.default_style_id, self.tps] + list(phone_ids) + [self.tpe]
        rows = np.full((len(text_ids), self.n_vq + 1), self.audio_pad, dtype=np.int64)
        rows[:, 0] = text_ids
        if ref_codes is None:
            return rows
        rc = np.asarray(ref_codes, dtype=np.int64)
        ref = np.full((rc.shape[0], self.n_vq + 1), self.audio_pad, dtype=np.int64)
        ref[:, 0] = self.ref_slot
        ref[:, 1:] = rc
        return np.concatenate([rows, ref], axis=0)

    def _acoustic_frame(
        self,
        h: np.ndarray,
        temperature: float,
        top_k: int,
        top_p: float,
        rep_pen: float,
        hist: Optional[_RepetitionHistory],
    ) -> tuple[list[int], bool]:
        H = self.hidden
        empty = self._empty_ac_kv
        tok = np.stack([h[0].astype(np.float32), self.text_emb[self.sgs]])[None].astype(np.float32)
        feed: dict[str, Any] = {"token_emb": tok, "position_ids": self._ac_pos01}
        for i in range(self.L_loc):
            feed[f"past_k_{i}"] = empty
            feed[f"past_v_{i}"] = empty
        out = self.sess_ac.run(None, feed)
        hidden = out[0]
        pk = out[1:1 + self.L_loc]
        pv = out[1 + self.L_loc:1 + 2 * self.L_loc]
        slot0 = hidden[0, 0]

        def _samp(ch: int, vec: np.ndarray) -> int:
            logits = vec.astype(np.float32) @ self.audio_emb[ch].T
            prev = hist[ch] if hist is not None else None
            code = _sample_logits(logits, temperature, top_k, top_p, rep_pen, prev)
            if hist is not None:
                hist.add(ch, code)
            return code

        codes = [_samp(0, hidden[0, 1])]
        for ch in range(1, self.n_vq):
            emb = self.audio_emb[ch - 1][codes[-1]].astype(np.float32)
            feed = {"token_emb": emb.reshape(1, 1, H), "position_ids": self._ac_pos_ch[ch - 1]}
            for i in range(self.L_loc):
                feed[f"past_k_{i}"] = pk[i]
                feed[f"past_v_{i}"] = pv[i]
            out = self.sess_ac.run(None, feed)
            hidden = out[0]
            pk = out[1:1 + self.L_loc]
            pv = out[1 + self.L_loc:1 + 2 * self.L_loc]
            codes.append(_samp(ch, hidden[0, 0]))
        eos = int((slot0.astype(np.float32) @ self.text_emb.T).argmax()) == self.eos_speech
        return codes, eos

    def _stream_new_state(self) -> dict[str, np.ndarray]:
        sd = self._codec_stream_spec
        st: dict[str, np.ndarray] = {}
        for t in sd["transformer_offsets"]:
            st[t["input_name"]] = np.zeros(tuple(t["shape"]), np.int32)
        for a in sd["attention_caches"]:
            st[a["offset_input_name"]] = np.zeros(tuple(a["offset_shape"]), np.int32)
            st[a["cached_keys_input_name"]] = np.zeros(tuple(a["cache_shape"]), np.float32)
            st[a["cached_values_input_name"]] = np.zeros(tuple(a["cache_shape"]), np.float32)
            st[a["cached_positions_input_name"]] = np.full(tuple(a["positions_shape"]), -1, np.int32)
        return st

    def _decode_codes(self, codes: np.ndarray) -> np.ndarray:
        if self.sess_codec_step is not None and self._codec_stream_spec is not None and len(codes):
            sd = self._codec_stream_spec
            st = self._stream_new_state()
            parts: list[np.ndarray] = []
            for start in range(0, len(codes), _DECODE_WINDOW):
                c = np.asarray(codes[start:start + _DECODE_WINDOW], dtype=np.int32)[None]
                feed: dict[str, Any] = {"audio_codes": c, "audio_code_lengths": np.array([c.shape[1]], np.int32)}
                feed.update(st)
                outs = self.sess_codec_step.run(None, feed)
                d = dict(zip(self._codec_step_out_names, outs))
                for t in sd["transformer_offsets"]:
                    st[t["input_name"]] = d[t["output_name"]]
                for a in sd["attention_caches"]:
                    st[a["offset_input_name"]] = d[a["offset_output_name"]]
                    st[a["cached_keys_input_name"]] = d[a["cached_keys_output_name"]]
                    st[a["cached_values_input_name"]] = d[a["cached_values_output_name"]]
                    st[a["cached_positions_input_name"]] = d[a["cached_positions_output_name"]]
                parts.append(d["audio"][0].mean(0)[: int(d["audio_lengths"][0])].astype(np.float32))
            return np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)
        c = np.asarray(codes, dtype=np.int32)[None]
        lens = np.array([c.shape[1]], dtype=np.int32)
        out = self.sess_codec_dec.run(None, {"audio_codes": c, "audio_code_lengths": lens})
        return out[0][0].mean(0).astype(np.float32)

    def _infer_chunk(
        self,
        phonemes: str,
        spk_emb: np.ndarray,
        ref_codes: Optional[np.ndarray],
        *,
        temperature: float = 0.8,
        top_k: int = 25,
        top_p: float = 0.95,
        max_new_frames: int = 300,
        repetition_penalty: float = 1.2,
    ) -> np.ndarray:
        from vieneu_utils.core_utils import (  # noqa: PLC0415
            BABBLE_MAX_RETRIES,
            babble_prefer,
            babble_suspect,
            max_expected_frames,
        )
        cap = min(max_new_frames, max_expected_frames(phonemes))
        anchor = self._speaker_anchor(spk_emb)
        rows = self._build_rows(phonemes, ref_codes)
        prompt_embeds = self._embed_rows(rows, anchor)

        def _gen_once() -> list[np.ndarray]:
            with self._lock:
                pre = self.sess_pre.run(None, {"inputs_embeds": prompt_embeds})
                past_k = [pre[1 + i] for i in range(self.L)]
                past_v = [pre[1 + self.L + i] for i in range(self.L)]
                h = pre[0][:, -1]
                t_prompt = prompt_embeds.shape[1]
                hist = _RepetitionHistory(self.n_vq) if not math.isclose(repetition_penalty, 1.0) else None
                frames: list[np.ndarray] = []
                for t in range(cap):
                    codes, eos = self._acoustic_frame(h, temperature, top_k, top_p, repetition_penalty, hist)
                    frames.append(np.asarray(codes, dtype=np.int64))
                    if eos:
                        break
                    se = self._embed_single_slot(codes, anchor)
                    feed: dict[str, Any] = {"inputs_embeds": se, "position_ids": np.array([[t_prompt + t]], np.int64)}
                    for i in range(self.L):
                        feed[f"past_k_{i}"] = past_k[i]
                        feed[f"past_v_{i}"] = past_v[i]
                    out = self.sess_dec.run(None, feed)
                    h = out[0][:, 0]
                    past_k = [out[1 + i] for i in range(self.L)]
                    past_v = [out[1 + self.L + i] for i in range(self.L)]
            return frames

        frames = _gen_once()
        if not frames:
            return np.zeros(0, dtype=np.float32)
        wav = self._decode_codes(np.stack(frames))
        best = babble_suspect(wav, self.SAMPLE_RATE, phonemes, cap, len(frames))
        tries = 0
        while best[0] and tries < BABBLE_MAX_RETRIES:
            f2 = _gen_once()
            tries += 1
            if not f2:
                continue
            w2 = self._decode_codes(np.stack(f2))
            cand = babble_suspect(w2, self.SAMPLE_RATE, phonemes, cap, len(f2))
            if babble_prefer(cand, best):
                frames, wav, best = f2, w2, cand
        return wav

    def synthesize(
        self,
        text: str,
        *,
        base_voice: Optional[str] = None,
        ref_audio: Optional[str] = None,
        temperature: float = 0.8,
        speed: float = 1.0,
        pronunciations: Optional[dict[str, str]] = None,
    ) -> tuple[np.ndarray, int, bool]:
        from vieneu_utils.core_utils import gaps_to_silence, join_audio_chunks  # noqa: PLC0415
        from vieneu_utils.phonemize_text import (  # noqa: PLC0415
            normalize_to_chunks_v3_with_gaps,
            phonemize_text_with_emotions,
        )
        if ref_audio:
            spk_emb, ref_codes = self._enroll_ref(ref_audio, denoise=True)
        else:
            spk_emb, ref_codes = self._resolve_preset(base_voice or "Mai Anh")
        prep_text = _apply_pronunciations(text, pronunciations)
        chunks, gaps = normalize_to_chunks_v3_with_gaps(prep_text, max_chars=256)
        if not chunks:
            return np.zeros(0, dtype=np.float32), self.SAMPLE_RATE, False
        wavs = [
            self._infer_chunk(phonemize_text_with_emotions(ch), spk_emb, ref_codes, temperature=temperature)
            for ch in chunks
        ]
        wav = join_audio_chunks(wavs, self.SAMPLE_RATE, silence_ps=gaps_to_silence(gaps))
        return np.asarray(wav, dtype=np.float32), self.SAMPLE_RATE, False

    def close(self) -> None:
        self.sess_pre = self.sess_dec = self.sess_ac = None
        self.sess_codec_dec = self.sess_codec_step = None
        self._sess_den = self._sess_spk = self._sess_codec_enc = None
        self._ref_cache.clear()
        gc.collect()


# ── Engine v3 Nano ONNX (24 kHz, siêu nhẹ / hybrid DML) ───────────────────────
class NanoOnnxEngine:
    SAMPLE_RATE = 24_000

    def __init__(
        self,
        *,
        use_dml_heavy: bool = False,
        models_dir: Optional[Path] = None,
        threads: int = 0,
        steps: int = 12,
        cfg: float = 3.0,
    ):
        ensure_tts_deps()
        self.ort = load_onnxruntime()
        self.d = _resolve_nano_dir(models_dir)
        self.steps = int(steps)
        self.cfg_scale = float(cfg)
        self._lock = threading.RLock()
        self._dec_lock = threading.Lock() if use_dml_heavy else None
        cpu_count = os.cpu_count() or 8
        nano_thr = int(threads) if threads and threads > 0 else (5 if cpu_count >= 8 else min(max(cpu_count // 2, 1), 4))
        so_cpu = _make_session_options(self.ort, False, nano_thr, allow_spinning=False)
        so_dml = _make_session_options(self.ort, True, nano_thr)
        dml_prov = ["DmlExecutionProvider", "CPUExecutionProvider"]
        cpu_prov = ["CPUExecutionProvider"]

        # text_encoder, duration_predictor & vector_estimator (nhiều bước nhỏ tuần tự)
        # chạy nhanh hơn >2x trên CPU (và >3x khi song song hóa chunk), còn codec_decoder
        # chạy nhanh hơn ~3.5-4x trên DirectML.
        self.s_text = self.ort.InferenceSession(str(self.d / "text_encoder.onnx"), so_cpu, providers=cpu_prov)
        self.s_dur = self.ort.InferenceSession(str(self.d / "duration_predictor.onnx"), so_cpu, providers=cpu_prov)
        self.s_ve = self.ort.InferenceSession(str(self.d / "vector_estimator.onnx"), so_cpu, providers=cpu_prov)
        self.s_dec = self.ort.InferenceSession(
            str(self.d / "codec_decoder.onnx"),
            so_dml if use_dml_heavy else so_cpu,
            providers=dml_prov if use_dml_heavy else cpu_prov,
        )
        self.providers_map = {
            "text_encoder": self.s_text.get_providers()[0],
            "duration_predictor": self.s_dur.get_providers()[0],
            "vector_estimator": self.s_ve.get_providers()[0],
            "codec_decoder": self.s_dec.get_providers()[0],
        }
        uses_any_dml = any(p == "DmlExecutionProvider" for p in self.providers_map.values())
        self.backend_used = "directml" if uses_any_dml else "cpu"

        self.cfg = json.loads((self.d / "config.json").read_text(encoding="utf-8"))
        c = np.load(self.d / "constants.npz")
        self.null_spk = c["null_spk"].astype(np.float32)[None]
        self.null_style = c["null_style"].astype(np.float32)[None]
        self.vocab: dict[str, int] = self.cfg["vocab"]
        self.bos = int(self.cfg["bos_id"])
        self.eos = int(self.cfg["eos_id"])
        self.pad = int(self.cfg["pad_id"])
        self.fps = float(self.cfg.get("flow_fps", 24000 / 256 / 6))
        self.emotion_map: dict[str, str] = dict(self.cfg.get("emotion_tags", {}))

        null_ids = np.array([[self.bos, self.eos]], dtype=np.int64)
        self._null_ctx = self.s_text.run(None, {"ids": null_ids, "style": self.null_style})[0]
        self._null_mask = null_ids != self.pad

        voices_path = _find_voice_asset("voices_v3_nano.json", models_dir)
        data = json.loads(voices_path.read_text(encoding="utf-8"))
        self.presets: dict[str, dict[str, Any]] = {}
        for name, v in data.get("presets", {}).items():
            self.presets[name] = {
                "speaker_emb": np.asarray(v["speaker_emb"], dtype=np.float32),
                "style": np.asarray(v["style"], dtype=np.float32),
            }

    def _encode_phones(self, phones: str) -> np.ndarray:
        s = phones
        for tag, ch in self.emotion_map.items():
            s = s.replace(tag, ch)
        ids = [self.bos]
        for ch in s:
            i = self.vocab.get(ch)
            if i is not None:
                ids.append(i)
        ids.append(self.eos)
        return np.array([ids], dtype=np.int64)

    def _infer_chunk(self, phonemes: str, spk: np.ndarray, style: np.ndarray, speed: float = 1.0) -> np.ndarray:
        from vieneu_utils.core_utils import trim_and_fade  # noqa: PLC0415
        spk_in = np.asarray(spk, dtype=np.float32).reshape(1, -1)
        st_in = np.asarray(style, dtype=np.float32).reshape(1, *style.shape[-2:])
        ids = self._encode_phones(phonemes)
        mask = ids != self.pad
        ctx = self.s_text.run(None, {"ids": ids, "style": st_in})[0]
        log_s = float(self.s_dur.run(None, {"ctx": ctx, "ctx_mask": mask, "spk": spk_in})[0][0])
        secs = min(math.exp(log_s) / max(float(speed), 1e-3), _MAX_CHUNK_SECONDS_NANO)
        T = max(_MIN_NANO_FRAMES, int(round(secs * self.fps)))
        rng = np.random.default_rng()
        x = rng.standard_normal((1, 144, T)).astype(np.float32)
        n = max(1, self.steps)
        tg = np.linspace(0.0, 1.0, n + 1, dtype=np.float64)
        for i in range(n):
            t = np.array([tg[i]], dtype=np.float32)
            v = self.s_ve.run(None, {
                "x": x, "t": t, "ctx": ctx, "ctx_mask": mask, "spk": spk_in, "style": st_in
            })[0]
            if self.cfg_scale > 0:
                vu = self.s_ve.run(None, {
                    "x": x, "t": t, "ctx": self._null_ctx, "ctx_mask": self._null_mask,
                    "spk": self.null_spk, "style": self.null_style
                })[0]
                v = vu + np.float32(self.cfg_scale) * (v - vu)
            x = x + np.float32(tg[i + 1] - tg[i]) * v
        if self._dec_lock is not None:
            with self._dec_lock:
                wav = self.s_dec.run(None, {"x": x})[0][0, 0]
        else:
            wav = self.s_dec.run(None, {"x": x})[0][0, 0]
        return trim_and_fade(np.clip(wav, -1.0, 1.0).astype(np.float32), self.SAMPLE_RATE)

    def synthesize(
        self,
        text: str,
        *,
        base_voice: Optional[str] = None,
        ref_audio: Optional[str] = None,
        temperature: float = 0.8,
        speed: float = 1.0,
        pronunciations: Optional[dict[str, str]] = None,
    ) -> tuple[np.ndarray, int, bool]:
        from vieneu_utils.core_utils import gaps_to_silence, join_audio_chunks  # noqa: PLC0415
        from vieneu_utils.phonemize_text import (  # noqa: PLC0415
            normalize_to_chunks_v3_with_gaps,
            phonemize_text_with_emotions,
        )
        if ref_audio:
            raise ValueError("Chế độ v3 Nano chưa kèm codec_encoder/reference_encoder để clone giọng; dùng --mode auto hoặc dml.")
        name = base_voice or "Mai Anh"
        if name not in self.presets:
            name = NANO_VOICE_FALLBACK.get(name, "Mai Anh")
        if name not in self.presets:
            name = next(iter(self.presets))
        p = self.presets[name]
        prep_text = _apply_pronunciations(text, pronunciations)
        chunks, gaps = normalize_to_chunks_v3_with_gaps(prep_text, max_chars=140)
        if not chunks:
            return np.zeros(0, dtype=np.float32), self.SAMPLE_RATE, True
        phonemes_list = [phonemize_text_with_emotions(ch) for ch in chunks]
        cpu_count = os.cpu_count() or 1
        max_workers = min(4, len(phonemes_list), max(2, cpu_count // 4)) if len(phonemes_list) >= 2 and cpu_count >= 4 else 1
        if max_workers > 1:
            with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
                wavs = list(ex.map(
                    lambda ph: self._infer_chunk(ph, p["speaker_emb"], p["style"], speed=speed),
                    phonemes_list,
                ))
        else:
            wavs = [
                self._infer_chunk(ph, p["speaker_emb"], p["style"], speed=speed)
                for ph in phonemes_list
            ]
        wav = join_audio_chunks(wavs, self.SAMPLE_RATE, silence_ps=gaps_to_silence(gaps))
        return np.asarray(wav, dtype=np.float32), self.SAMPLE_RATE, True

    def close(self) -> None:
        self.s_text = self.s_dur = self.s_ve = self.s_dec = None
        gc.collect()


# ── Hậu xử lý DSP thuần NumPy / SciPy / soxr / librosa + tùy chọn nzm.exe ─────
def _fade_edges(y: np.ndarray, sr: int, fade_in_ms: float = 6.0, fade_out_ms: float = 8.0) -> np.ndarray:
    n = len(y)
    if n < 64:
        return y
    out = y.copy()
    fi = min(int(sr * fade_in_ms / 1000.0), n // 4)
    fo = min(int(sr * fade_out_ms / 1000.0), n // 4)
    if fi > 1:
        out[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)
    if fo > 1:
        out[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)
    return out


def _wsola_stretch(x: np.ndarray, sr: int, rate: float) -> np.ndarray:
    """Đổi tốc độ giọng nói giữ nguyên cao độ bằng WSOLA thuần NumPy (không phụ thuộc PySide6)."""
    x = np.asarray(x, dtype=np.float32)
    if abs(rate - 1.0) < 0.01 or len(x) < sr // 15:
        return x
    rate = max(0.45, min(2.6, float(rate)))
    win_len = int(sr * 0.030)
    if win_len % 2:
        win_len += 1
    hs = win_len // 2
    ha = max(1, int(round(hs * rate)))
    delta = int(sr * 0.008)
    win = np.hanning(win_len).astype(np.float32)
    n_in = len(x)
    if n_in <= win_len + delta + 4:
        return x
    n_frames = max(1, (n_in - win_len - delta) // ha)
    out = np.zeros(n_frames * hs + win_len, dtype=np.float32)
    norm = np.zeros_like(out)
    out[:win_len] += x[:win_len] * win
    norm[:win_len] += win
    prev_in = 0
    step = 4 if sr >= 32000 else 2
    for k in range(1, n_frames):
        nat = prev_in + hs
        if nat + hs > n_in:
            nat = max(0, n_in - hs)
        ref = x[nat:nat + hs]
        center = k * ha
        lo = max(0, center - delta)
        hi = min(n_in - win_len, center + delta)
        if hi <= lo:
            best = lo
        else:
            offsets = np.arange(lo, hi + 1, step)
            ref_s = ref[::step]
            cand = np.lib.stride_tricks.sliding_window_view(x[lo:hi + hs], hs)[::step, ::step]
            m = min(len(offsets), cand.shape[0])
            if m > 0 and cand.shape[1] > 0:
                scores = cand[:m] @ ref_s[:cand.shape[1]]
                best = int(offsets[int(np.argmax(scores))])
            else:
                best = lo
        prev_in = best
        pos_out = k * hs
        out[pos_out:pos_out + win_len] += x[best:best + win_len] * win
        norm[pos_out:pos_out + win_len] += win
    mask = norm > 1e-5
    out[mask] /= norm[mask]
    return _fade_edges(out[:n_frames * hs + hs], sr, fade_in_ms=6.0, fade_out_ms=8.0)


def _apply_dark_reverb(y: np.ndarray, sr: int, amount: float) -> np.ndarray:
    from scipy.signal import butter, lfilter  # noqa: PLC0415
    reverb = np.zeros_like(y, dtype=np.float32)
    for delay_s, gain in ((0.045, 0.22), (0.095, 0.16), (0.165, 0.11), (0.245, 0.07)):
        d = int(delay_s * sr)
        if 0 < d < len(y):
            reverb[d:] += y[:-d] * gain
    nyq = sr / 2.0
    b, a = butter(2, min(1800.0 / nyq, 0.95), btype="low")
    return y + lfilter(b, a, reverb).astype(np.float32) * float(amount)


def _fast_pitch_and_speed(y: np.ndarray, sr: int, pitch_semitones: float, speed_rate: float) -> np.ndarray:
    need_pitch = abs(pitch_semitones) >= 0.05
    need_speed = abs(speed_rate - 1.0) >= 0.01
    if not need_pitch and not need_speed:
        return y
    if not need_pitch and need_speed:
        return _wsola_stretch(y, sr, speed_rate)
    pitch_factor = (2.0 ** (pitch_semitones / 12.0)) if need_pitch else 1.0
    combined_stretch = speed_rate * pitch_factor
    if abs(combined_stretch - 1.0) >= 0.01:
        import librosa  # noqa: PLC0415
        n_fft = 1024 if sr >= 32000 else 512
        y = librosa.effects.time_stretch(y, rate=combined_stretch, n_fft=n_fft)
    if need_pitch:
        import soxr  # noqa: PLC0415
        target_sr = max(4000, int(round(sr / pitch_factor)))
        y = soxr.resample(y, sr, target_sr, quality="HQ").astype(np.float32)
    return y


def _trim_silence_pcm(y: np.ndarray, sr: int) -> np.ndarray:
    if len(y) == 0:
        return y
    thresh = 0.008
    blk = max(1, sr // 100)
    nb = (len(y) + blk - 1) // blk
    act = [bool(np.max(np.abs(y[k * blk:(k + 1) * blk])) > thresh) for k in range(nb)]
    if not any(act):
        return y
    first = act.index(True)
    last = nb - 1 - act[::-1].index(True)
    lead, tail, mid = 5, 12, 38
    k0 = max(0, first - lead)
    k1 = min(nb - 1, last + tail)
    parts: list[np.ndarray] = []
    k = k0
    fade = min(int(0.015 * sr), blk * 3)
    while k <= k1:
        if act[k]:
            parts.append(y[k * blk:(k + 1) * blk])
            k += 1
            continue
        j = k
        while j <= k1 and not act[j]:
            j += 1
        if first < k and j <= last and (j - k) > mid:
            h1 = mid // 2
            h2 = mid - h1
            a_ = y[k * blk:(k + h1) * blk].copy()
            b_ = y[(j - h2) * blk:j * blk].copy()
            fa, fb = min(fade, len(a_) // 2), min(fade, len(b_) // 2)
            if fa > 1:
                a_[-fa:] *= np.linspace(1.0, 0.0, fa, dtype=np.float32)
            if fb > 1:
                b_[:fb] *= np.linspace(0.0, 1.0, fb, dtype=np.float32)
            parts.extend((a_, b_))
        else:
            parts.append(y[k * blk:j * blk])
        k = j
    res = np.concatenate(parts) if parts else y
    return _fade_edges(res, sr, fade_in_ms=8.0, fade_out_ms=10.0)


def _find_nzm_exe() -> Optional[Path]:
    if DEFAULT_NZM_EXE.is_file():
        return DEFAULT_NZM_EXE.resolve()
    w = shutil.which("nzm")
    return Path(w).resolve() if w else None


def _polish_with_nzm(y: np.ndarray, sr: int, trim: bool) -> Optional[tuple[np.ndarray, int]]:
    exe = _find_nzm_exe()
    if exe is None or len(y) < int(sr * 0.15):
        return None
    target_lufs = -16.0
    try:
        v = float(os.environ.get("NZ_TTS_LUFS", ""))
        if -30.0 <= v <= -6.0:
            target_lufs = v
    except ValueError:
        pass
    pipeline: list[dict[str, Any]] = []
    if trim:
        pipeline.append({"op": "audio_trim_silence", "threshold_db": -50.0, "pad_ms": 80, "max_gap_ms": 350})
    pipeline.append({"op": "audio_voice_polish", "trim_silence": False, "target_lufs": target_lufs, "ceiling_db": -1.5})
    recipe = {"input": "in.wav", "pipeline": pipeline, "output": "out.wav"}
    try:
        with tempfile.TemporaryDirectory(prefix="nzm_tts_") as tmp:
            d = Path(tmp)
            _write_wav(d / "in.wav", y, sr)
            (d / "r.json").write_text(json.dumps(recipe), encoding="utf-8")
            r = subprocess.run(
                [str(exe), "run", "r.json", "--no-measure"],
                cwd=tmp, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=60, creationflags=_NO_WINDOW,
            )
            if r.returncode != 0:
                return None
            with wave.open(str(d / "out.wav"), "rb") as w:
                ch, sw, osr, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
                raw = w.readframes(n)
        if sw != 2 or n == 0:
            return None
        out = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        if ch > 1:
            out = out.reshape(-1, ch).mean(axis=1)
        return np.ascontiguousarray(out, dtype=np.float32), int(osr)
    except Exception:
        return None


def _write_wav(path: Path, y: np.ndarray, sr: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = np.nan_to_num(y, nan=0.0, posinf=1.0, neginf=-1.0)
    pcm16 = (np.clip(clean, -1.0, 1.0) * 32767.0).round().astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sr))
        w.writeframes(pcm16.tobytes())


def _encode_mp3_bytes(y: np.ndarray, sr: int) -> bytes:
    if len(y) == 0:
        return b""
    import lameenc  # noqa: PLC0415
    bitrate = 96 if sr <= 24000 else 128
    clean = np.nan_to_num(y, nan=0.0, posinf=1.0, neginf=-1.0)
    pcm16 = (np.clip(clean, -1.0, 1.0) * 32767.0).round().astype(np.int16)
    enc = lameenc.Encoder()
    enc.set_bit_rate(bitrate)
    enc.set_in_sample_rate(int(sr))
    enc.set_out_sample_rate(int(sr))
    enc.set_channels(1)
    enc.set_quality(2)
    return bytes(enc.encode(pcm16.tobytes()) + enc.flush())


def _save_audio(path: Path, y: np.ndarray, sr: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    is_mp3 = path.suffix.lower() == ".mp3"
    tmp = path.with_suffix(".mp3.tmp") if is_mp3 else path.with_suffix(path.suffix + ".tmp")
    try:
        if is_mp3:
            tmp.write_bytes(_encode_mp3_bytes(y, sr))
        else:
            _write_wav(tmp, y, sr)
        tmp.replace(path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def postprocess_audio(
    audio: np.ndarray,
    sr: int,
    *,
    total_pitch: float,
    total_speed: float,
    total_reverb: float,
    trim: bool,
    polish: bool,
    speed_already_applied: bool,
    warnings: list[str],
) -> tuple[np.ndarray, int]:
    y = np.asarray(audio, dtype=np.float32)
    if y.ndim > 1:
        y = y.mean(axis=1)
    if len(y) == 0:
        return y, sr
    eff_speed = 1.0 if speed_already_applied else total_speed
    y = _fast_pitch_and_speed(y, sr, total_pitch, eff_speed)
    if total_reverb > 0.01:
        y = _apply_dark_reverb(y, sr, total_reverb)
    if polish:
        res = _polish_with_nzm(y, sr, trim=trim)
        if res is not None:
            return res
        warnings.append("Không chạy được hậu kỳ --polish (nzm.exe thiếu/lỗi hoặc đoạn quá ngắn); dùng DSP nội bộ.")
    peak = float(np.max(np.abs(y)))
    if peak > 1e-6:
        y = y * (0.92 / peak)
    if trim:
        y = _trim_silence_pcm(y, sr)
    return np.asarray(y, dtype=np.float32), int(sr)


# ── Bộ điều phối vòng đời engine (dùng cho CLI batch & --serve-stdio) ─────────
class TtsManager:
    def __init__(
        self,
        mode: str = "auto",
        models_dir: Optional[Path] = None,
        data_dirs: Optional[list[Path]] = None,
        steps: Optional[int] = None,
    ):
        self.mode = mode
        self.models_dir = models_dir
        self.data_dirs = data_dirs or _collect_data_dirs()
        self.steps = int(steps) if steps is not None else 12
        self.engine = None
        self.loaded_mode: Optional[str] = None
        self.device_name = "CPU"
        self.warnings: list[str] = []
        self._lock = threading.Lock()
        self._last_used = time.monotonic()

    def _dml_available(self) -> bool:
        ort = load_onnxruntime()
        return "DmlExecutionProvider" in ort.get_available_providers()

    def ensure_loaded(self, mode: Optional[str] = None, steps: Optional[int] = None):
        target = (mode or self.mode or "auto").strip().lower()
        if target not in VALID_MODES:
            raise ValueError(f"Chế độ không hợp lệ: {target!r}. Chọn: {', '.join(VALID_MODES)}")
        eff_steps = int(steps) if steps is not None else self.steps
        with self._lock:
            self._last_used = time.monotonic()
            if self.engine is not None and self.loaded_mode == target:
                if hasattr(self.engine, "steps"):
                    self.engine.steps = max(1, eff_steps)
                return self.engine
            self.unload_locked()
            self.warnings = []
            has_dml = self._dml_available()

            if target == "dml":
                if not has_dml:
                    raise RuntimeError("Chế độ --mode dml yêu cầu DmlExecutionProvider nhưng thiết bị không khả dụng.")
                eng = TurboOnnxEngine(
                    precision="fp32",
                    use_dml_prefill=True,
                    use_dml_decode=True,
                    use_dml_codec=True,
                    models_dir=self.models_dir,
                )
                if eng.backend_used != "directml":
                    eng.close()
                    raise RuntimeError("DmlExecutionProvider không kích hoạt ở chế độ --mode dml.")
                self.device_name = _dml_device_name()
            elif target == "auto":
                if not has_dml:
                    self.warnings.append("DmlExecutionProvider không khả dụng; tự chuyển sang CPU.")
                try:
                    eng = TurboOnnxEngine(
                        precision="int8",
                        use_dml_prefill=False,
                        use_dml_decode=False,
                        use_dml_codec=has_dml,
                        models_dir=self.models_dir,
                    )
                except Exception as exc:
                    if not has_dml:
                        raise
                    self.warnings.append(f"DirectML khởi tạo thất bại ({exc}); tự chuyển sang CPU.")
                    eng = TurboOnnxEngine(
                        precision="int8",
                        use_dml_prefill=False,
                        use_dml_decode=False,
                        use_dml_codec=False,
                        models_dir=self.models_dir,
                    )
                self.device_name = _dml_device_name() if eng.backend_used == "directml" else "CPU"
            elif target == "cpu-int8":
                eng = TurboOnnxEngine(
                    precision="int8",
                    use_dml_prefill=False,
                    use_dml_decode=False,
                    use_dml_codec=False,
                    models_dir=self.models_dir,
                )
                self.device_name = "CPU"
            elif target == "cpu-nano":
                eng = NanoOnnxEngine(use_dml_heavy=False, models_dir=self.models_dir, steps=eff_steps)
                self.device_name = "CPU"
            else:  # nano-dml
                if not has_dml:
                    self.warnings.append("DmlExecutionProvider không khả dụng; nano-dml tự chuyển sang CPU.")
                try:
                    eng = NanoOnnxEngine(use_dml_heavy=has_dml, models_dir=self.models_dir, steps=eff_steps)
                except Exception as exc:
                    if not has_dml:
                        raise
                    self.warnings.append(f"DirectML khởi tạo thất bại ({exc}); nano-dml tự chuyển sang CPU.")
                    eng = NanoOnnxEngine(use_dml_heavy=False, models_dir=self.models_dir, steps=eff_steps)
                self.device_name = _dml_device_name() if eng.backend_used == "directml" else "CPU"

            self.engine = eng
            self.loaded_mode = target
            self.mode = target
            return eng

    def unload_locked(self) -> None:
        if self.engine is not None:
            try:
                self.engine.close()
            except Exception:
                pass
            self.engine = None
            self.loaded_mode = None
            gc.collect()

    def unload(self) -> None:
        with self._lock:
            self.unload_locked()

    def unload_if_idle(self, idle_unload_s: float) -> bool:
        if idle_unload_s <= 0:
            return False
        with self._lock:
            if self.engine is not None and (time.monotonic() - self._last_used) >= idle_unload_s:
                self.unload_locked()
                return True
            return False

    def status_snapshot(self) -> dict[str, Any]:
        with self._lock:
            eng = self.engine
            return {
                "ready": eng is not None,
                "mode": self.loaded_mode or self.mode,
                "backend_used": eng.backend_used if eng is not None else "none",
                "device": self.device_name,
                "sample_rate": eng.SAMPLE_RATE if eng is not None else None,
                "warnings": list(self.warnings),
            }

    def idle_seconds(self) -> float:
        with self._lock:
            return time.monotonic() - self._last_used

    def synth_to_file(
        self,
        *,
        text: str,
        voice: str,
        tone: str,
        speed: float,
        out_path: Path,
        trim: bool = True,
        polish: bool = False,
        ref_audio: Optional[str] = None,
        mode: Optional[str] = None,
        pronunciations: Optional[dict[str, str]] = None,
        steps: Optional[int] = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        if not text or not text.strip():
            raise ValueError("Văn bản rỗng.")
        speed_f = float(speed)
        if not math.isfinite(speed_f):
            raise ValueError(f"Tốc độ đọc không hợp lệ (NaN/Inf): {speed!r}")
        eng = self.ensure_loaded(mode, steps=steps)
        with self._lock:
            self._last_used = time.monotonic()
            warnings = list(self.warnings)

        all_voices = load_all_voices(self.data_dirs)
        if ref_audio:
            prof = {"pitch": 0.0, "speed": 1.0, "reverb": 0.0, "temperature": 0.8, "base": ""}
            vid = "clone"
            ref_resolved = ref_audio
        else:
            vid = resolve_voice_id(voice, all_voices)
            if not vid:
                raise ValueError(f"Giọng không hợp lệ: {voice!r}")
            prof = all_voices[vid]
            ref_rel = prof.get("ref_audio")
            if ref_rel:
                base_dir = Path(prof.get("_data_dir") or DEFAULT_VI_TTS_DATA).resolve()
                ref_path = (base_dir / ref_rel).resolve()
                if not ref_path.is_relative_to(base_dir):
                    raise ValueError(f"Đường dẫn ref_audio không hợp lệ (vượt khỏi thư mục dữ liệu): {ref_rel!r}")
                ref_resolved = str(ref_path)
                if not ref_path.is_file():
                    raise FileNotFoundError(f"Không tìm thấy file giọng mẫu: {ref_resolved}")
            else:
                ref_resolved = None

        if tone not in TONES:
            warnings.append(f"Sắc thái {tone!r} không tồn tại; dùng mặc định 'goc'.")
        _, tone_pitch, tone_speed, tone_reverb = TONES.get(tone, TONES["goc"])
        total_pitch = float(prof.get("pitch", 0.0)) + float(tone_pitch)
        total_speed = max(0.5, min(2.2, float(prof.get("speed", 1.0)) * float(tone_speed) * speed_f))
        total_reverb = max(float(prof.get("reverb", 0.0)), float(tone_reverb))
        temp = float(prof.get("temperature", 0.8))

        synth_text = _apply_pronunciations(text.strip(), pronunciations)
        raw_wav, sr, speed_native = eng.synthesize(
            synth_text,
            base_voice=prof.get("base") or "Mai Anh",
            ref_audio=ref_resolved,
            temperature=temp,
            speed=total_speed,
            pronunciations=None,
        )
        final_wav, out_sr = postprocess_audio(
            raw_wav,
            sr,
            total_pitch=total_pitch,
            total_speed=total_speed,
            total_reverb=total_reverb,
            trim=trim,
            polish=polish,
            speed_already_applied=speed_native,
            warnings=warnings,
        )
        _save_audio(out_path, final_wav, out_sr)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        dur_s = len(final_wav) / max(1, out_sr)
        rtf = round((elapsed_ms / 1000.0) / dur_s, 3) if dur_s > 0.05 else None
        with self._lock:
            self._last_used = time.monotonic()
            loaded_mode = self.loaded_mode
            device_name = self.device_name

        return {
            "ok": True,
            "out": str(out_path),
            "voice": vid,
            "tone": tone if tone in TONES else "goc",
            "mode": loaded_mode,
            "backend_used": eng.backend_used,
            "device": device_name,
            "providers": getattr(eng, "providers_map", {}),
            "sample_rate": out_sr,
            "duration_s": round(dur_s, 3),
            "elapsed_ms": elapsed_ms,
            "rtf": rtf,
            "torch_loaded": not _assert_no_torch(),
            "warnings": warnings,
        }


# ── Chế độ giữ phiên tương tác JSONL (--serve-stdio) ──────────────────────────
def run_serve_stdio(
    mgr: TtsManager,
    idle_unload_s: float,
    default_pronunciations: Optional[dict[str, str]] = None,
) -> int:
    stop_evt = threading.Event()

    def _watchdog():
        while not stop_evt.wait(1.0):
            mgr.unload_if_idle(idle_unload_s)

    wd = threading.Thread(target=_watchdog, daemon=True, name="tts-idle-unload")
    wd.start()

    try:
        for line in sys.stdin:
            raw = line.strip()
            if not raw:
                continue
            try:
                req = json.loads(raw)
            except Exception as e:
                emit_json({"ok": False, "error": f"JSON không hợp lệ: {e}", "torch_loaded": not _assert_no_torch()})
                continue

            op = str(req.get("op", "synth")).strip().lower()
            try:
                if op == "quit":
                    emit_json({"ok": True, "op": "quit"})
                    break
                elif op == "ping":
                    snap = mgr.status_snapshot()
                    emit_json({
                        "ok": True,
                        "ready": snap["ready"],
                        "mode": snap["mode"],
                        "backend_used": snap["backend_used"],
                        "device": snap["device"],
                        "sample_rate": snap["sample_rate"],
                        "torch_loaded": not _assert_no_torch(),
                    })
                elif op == "unload":
                    mgr.unload()
                    emit_json({"ok": True, "unloaded": True, "torch_loaded": not _assert_no_torch()})
                elif op == "list_voices":
                    voices = load_all_voices(mgr.data_dirs)
                    emit_json({
                        "ok": True,
                        "voices": [{k: v for k, v in prof.items() if not k.startswith("_")} for prof in voices.values()],
                        "tones": {k: {"label": t[0], "pitch": t[1], "speed": t[2], "reverb": t[3]} for k, t in TONES.items()},
                        "torch_loaded": not _assert_no_torch(),
                    })
                elif op == "set_mode":
                    new_mode = str(req.get("mode", mgr.mode)).strip().lower()
                    if new_mode not in VALID_MODES:
                        raise ValueError(f"Chế độ không hợp lệ: {new_mode!r}")
                    with mgr._lock:
                        if new_mode != mgr.loaded_mode:
                            mgr.unload_locked()
                        mgr.mode = new_mode
                    if req.get("warmup", False):
                        mgr.ensure_loaded(new_mode)
                    snap = mgr.status_snapshot()
                    emit_json({
                        "ok": True,
                        "mode": snap["mode"],
                        "ready": snap["ready"],
                        "torch_loaded": not _assert_no_torch(),
                    })
                elif op == "synth":
                    out_s = req.get("out")
                    if not out_s:
                        raise ValueError("Thiếu trường 'out'.")
                    req_prons = req.get("pronunciations")
                    if req_prons is not None and not isinstance(req_prons, dict):
                        raise ValueError("Trường 'pronunciations' phải là object JSON.")
                    merged_prons: Optional[dict[str, str]] = None
                    if default_pronunciations or req_prons:
                        merged_prons = {**(default_pronunciations or {}), **(req_prons or {})}
                    res = mgr.synth_to_file(
                        text=str(req.get("text", "")),
                        voice=str(req.get("voice", DEFAULT_FEMALE_VOICE)),
                        tone=str(req.get("tone", "goc")),
                        speed=float(req.get("speed", 1.0)),
                        out_path=Path(out_s),
                        trim=bool(req.get("trim", True)),
                        polish=bool(req.get("polish", False)),
                        ref_audio=req.get("ref_audio") or None,
                        mode=req.get("mode") or None,
                        pronunciations=merged_prons,
                        steps=int(req["steps"]) if req.get("steps") is not None else None,
                    )
                    emit_json(res)
                else:
                    emit_json({"ok": False, "error": f"Lệnh không hỗ trợ: {op!r}", "torch_loaded": not _assert_no_torch()})
            except Exception as e:
                snap = mgr.status_snapshot()
                emit_json({
                    "ok": False,
                    "error": str(e),
                    "backend_used": snap["backend_used"],
                    "torch_loaded": not _assert_no_torch(),
                    "warnings": snap["warnings"],
                })
    finally:
        stop_evt.set()
        mgr.unload()
    return 0


# ── CLI parser ────────────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="VieNeu-TTS ONNX DirectML/CPU CLI (0% PyTorch)")
    p.add_argument("text", nargs="?", help="Văn bản cần đọc, hoặc 'list-voices'")
    p.add_argument("--voice", default=DEFAULT_FEMALE_VOICE, help="Mã giọng (mặc định mai_anh)")
    p.add_argument("--tone", default="goc", choices=list(TONES.keys()), help="Sắc thái giọng DSP")
    p.add_argument("--speed", type=float, default=1.0, help="Tốc độ đọc (mặc định 1.0)")
    p.add_argument("--mode", default="auto", choices=list(VALID_MODES), help="Chế độ engine")
    p.add_argument("--steps", type=int, default=None, help="Số bước flow matching cho Nano (mặc định 12; khuyến nghị 8-16)")
    p.add_argument("--out", default="", help="Đường dẫn file đầu ra (.wav hoặc .mp3)")
    p.add_argument("--jobs", default="", help="Đường dẫn jobs.json để đọc theo lô")
    p.add_argument("--ref-audio", default="", help="File âm thanh mẫu để clone giọng")
    p.add_argument("--polish", action="store_true", help="Hậu kỳ qua nzm.exe (cắt lặng + EQ + nén + -16 LUFS)")
    p.add_argument("--no-trim", action="store_true", help="Không cắt khoảng lặng đầu/cuối")
    p.add_argument("--serve-stdio", action="store_true", help="Giữ phiên JSONL qua stdin/stdout")
    p.add_argument("--idle-unload-s", type=float, default=90.0, help="Tự giải phóng model sau N giây rảnh (serve-stdio)")
    p.add_argument("--models-dir", default="", help="Thư mục models/tts ghi đè")
    p.add_argument("--data-dir", action="append", default=[], help="Thư mục data chứa custom_voices.json")
    p.add_argument("--pronunciation-json", default="", help="Đường dẫn JSON từ điển phát âm {thuật ngữ: cách đọc}")
    p.add_argument("--json", action="store_true", help="Xuất kết quả JSON chuẩn lên stdout")
    return p


def _parse_jobs_file(jobs_path: Path) -> list[dict[str, Any]]:
    raw = json.loads(jobs_path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("jobs.json phải là một mảng JSON.")
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict) or not item.get("text") or not item.get("out"):
            raise ValueError(f"Phần tử jobs[{idx}] thiếu trường 'text' hoặc 'out'.")
        out.append(item)
    return out


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    models_dir = Path(args.models_dir) if args.models_dir else None
    data_dirs = _collect_data_dirs(args.data_dir)
    cli_pronunciations: Optional[dict[str, str]] = None
    if args.pronunciation_json:
        cli_pronunciations = _load_pronunciation_json(args.pronunciation_json)
    mgr = TtsManager(mode=args.mode, models_dir=models_dir, data_dirs=data_dirs, steps=args.steps)

    # 1. list-voices
    if args.text == "list-voices":
        voices = load_all_voices(data_dirs)
        clean_voices = [{k: v for k, v in prof.items() if not k.startswith("_")} for prof in voices.values()]
        tones_map = {k: {"label": t[0], "pitch": t[1], "speed": t[2], "reverb": t[3]} for k, t in TONES.items()}
        if args.json:
            emit_json({
                "ok": True,
                "count": len(clean_voices),
                "voices": clean_voices,
                "tones": tones_map,
                "base_north_voices": [{"id": a, "label": b} for a, b in BASE_NORTH_VOICES],
                "torch_loaded": not _assert_no_torch(),
            })
        else:
            for prof in clean_voices:
                print(f"{prof['id']:20s} | {prof.get('label', '')}")
        return 0

    # 2. serve-stdio
    if args.serve_stdio:
        return run_serve_stdio(
            mgr,
            idle_unload_s=float(args.idle_unload_s),
            default_pronunciations=cli_pronunciations,
        )

    # 3. jobs.json batch
    if args.jobs:
        t0 = time.perf_counter()
        try:
            jobs = _parse_jobs_file(Path(args.jobs))
            if not jobs:
                payload = {
                    "ok": True, "count": 0, "results": [], "backend_used": "none",
                    "mode": args.mode, "elapsed_ms": 0, "torch_loaded": not _assert_no_torch(), "warnings": [],
                }
                if args.json:
                    emit_json(payload)
                else:
                    print("Không có công việc nào trong jobs.json.")
                return 0
            mgr.ensure_loaded(args.mode)
            results: list[dict[str, Any]] = []
            for idx, job in enumerate(jobs, 1):
                emit_progress("Tổng hợp TTS", (idx - 1) / len(jobs), f"{idx}/{len(jobs)} câu")
                merged_prons: Optional[dict[str, str]] = None
                job_prons = job.get("pronunciations") if isinstance(job.get("pronunciations"), dict) else None
                if cli_pronunciations or job_prons:
                    merged_prons = {**(cli_pronunciations or {}), **(job_prons or {})}
                r = mgr.synth_to_file(
                    text=str(job["text"]),
                    voice=str(job.get("voice") or args.voice),
                    tone=str(job.get("tone") or args.tone),
                    speed=float(job.get("speed") if job.get("speed") is not None else args.speed),
                    out_path=Path(job["out"]),
                    trim=not args.no_trim,
                    polish=bool(args.polish or job.get("polish", False)),
                    ref_audio=(job.get("ref_audio") or args.ref_audio or None),
                    mode=args.mode,
                    pronunciations=merged_prons,
                    steps=int(job["steps"]) if job.get("steps") is not None else args.steps,
                )
                if "id" in job:
                    r["id"] = job["id"]
                results.append(r)
            emit_progress("Tổng hợp TTS", 1.0, f"{len(jobs)}/{len(jobs)} câu")
            total_ms = int((time.perf_counter() - t0) * 1000)
            payload = {
                "ok": True,
                "backend_used": mgr.engine.backend_used if mgr.engine else "none",
                "mode": mgr.loaded_mode,
                "device": mgr.device_name,
                "sample_rate": mgr.engine.SAMPLE_RATE if mgr.engine else None,
                "count": len(results),
                "results": results,
                "elapsed_ms": total_ms,
                "torch_loaded": not _assert_no_torch(),
                "warnings": list(mgr.warnings),
            }
            if args.json:
                emit_json(payload)
            else:
                print(f"Đã tạo {len(results)} file ({mgr.engine.backend_used}, {total_ms} ms).")
            return 0
        except Exception as e:
            payload = {
                "ok": False,
                "backend_used": "none",
                "mode": args.mode,
                "error": str(e),
                "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                "torch_loaded": not _assert_no_torch(),
                "warnings": list(mgr.warnings),
            }
            if args.json:
                emit_json(payload)
            else:
                print(f"LỖI: {e}", file=sys.stderr)
            return 1
        finally:
            mgr.unload()

    # 4. Single sentence
    if not args.text:
        build_parser().print_usage(sys.stderr)
        return 2
    if not args.out:
        msg = "Thiếu cờ --out <file.wav|file.mp3>."
        if args.json:
            emit_json({"ok": False, "backend_used": "none", "error": msg, "torch_loaded": not _assert_no_torch(), "warnings": []})
        else:
            print(f"LỖI: {msg}", file=sys.stderr)
        return 2

    t0 = time.perf_counter()
    try:
        res = mgr.synth_to_file(
            text=args.text,
            voice=args.voice,
            tone=args.tone,
            speed=args.speed,
            out_path=Path(args.out),
            trim=not args.no_trim,
            polish=bool(args.polish),
            ref_audio=(args.ref_audio or None),
            mode=args.mode,
            pronunciations=cli_pronunciations,
        )
        if args.json:
            emit_json(res)
        else:
            print(f"OK: {res['out']} ({res['duration_s']}s, {res['sample_rate']}Hz, {res['backend_used']}, RTF={res['rtf']})")
        return 0
    except Exception as e:
        payload = {
            "ok": False,
            "backend_used": "none",
            "mode": args.mode,
            "error": str(e),
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
            "torch_loaded": not _assert_no_torch(),
            "warnings": list(mgr.warnings),
        }
        if args.json:
            emit_json(payload)
        else:
            print(f"LỖI: {e}", file=sys.stderr)
        return 1
    finally:
        mgr.unload()


if __name__ == "__main__":
    sys.exit(main())
