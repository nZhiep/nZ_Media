"""Lưu trữ cấu hình hệ thống & sinh biến môi trường Zero-CUDA cho từng app."""
from __future__ import annotations

import copy
import json
import os
import threading
from typing import Any

from . import paths

_LOCK = threading.RLock()

VALID_BACKENDS = ("auto", "nzm", "legacy")
VALID_TTS_MODES = ("auto", "dml", "cpu-int8", "cpu-nano", "nano-dml")

DEFAULT_SETTINGS: dict[str, Any] = {
    "ai_defaults": {
        "asr": "auto",
        "separate": "auto",
        "classify": "auto",
        "tts": "auto",
        "tts_mode": "auto",
        "tts_polish": False,
    },
    "app_overrides": {},
}


def _normalize_backend(val: Any, fallback: str = "auto") -> str:
    s = str(val or "").strip().lower()
    return s if s in VALID_BACKENDS else fallback


def _normalize_tts_mode(val: Any, fallback: str = "auto") -> str:
    s = str(val or "").strip().lower()
    return s if s in VALID_TTS_MODES else fallback


def load_settings() -> dict[str, Any]:
    with _LOCK:
        base = copy.deepcopy(DEFAULT_SETTINGS)
        sf = paths.SETTINGS_FILE
        if not sf.is_file():
            return base
        try:
            raw = json.loads(sf.read_text(encoding="utf-8"))
        except Exception:
            return base
        if not isinstance(raw, dict):
            return base
        ad = raw.get("ai_defaults")
        if isinstance(ad, dict):
            base["ai_defaults"]["asr"] = _normalize_backend(ad.get("asr"), "auto")
            base["ai_defaults"]["separate"] = _normalize_backend(ad.get("separate"), "auto")
            base["ai_defaults"]["classify"] = _normalize_backend(ad.get("classify"), "auto")
            base["ai_defaults"]["tts"] = _normalize_backend(ad.get("tts"), "auto")
            base["ai_defaults"]["tts_mode"] = _normalize_tts_mode(ad.get("tts_mode"), "auto")
            base["ai_defaults"]["tts_polish"] = bool(ad.get("tts_polish", False))
        ov = raw.get("app_overrides")
        if isinstance(ov, dict):
            cleaned: dict[str, dict[str, str]] = {}
            for app_id, kv in ov.items():
                if not isinstance(app_id, str) or not isinstance(kv, dict):
                    continue
                row: dict[str, str] = {}
                for k, v in kv.items():
                    if not isinstance(k, str):
                        continue
                    sv = str(v or "").strip().lower()
                    if sv in ("", "default"):
                        continue
                    if k in ("NZ_TTS_MODE", "NZTV_TTS_MODE"):
                        row[k] = _normalize_tts_mode(sv)
                    elif k in ("NZ_TTS_POLISH", "NZTV_TTS_POLISH"):
                        row[k] = "1" if sv in ("1", "true", "yes", "on") else "0"
                    else:
                        row[k] = _normalize_backend(sv)
                if row:
                    cleaned[app_id] = row
            base["app_overrides"] = cleaned
        return base


def save_settings(patch: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        cur = load_settings()
        if isinstance(patch.get("ai_defaults"), dict):
            ad = patch["ai_defaults"]
            for k in ("asr", "separate", "classify", "tts"):
                if k in ad:
                    cur["ai_defaults"][k] = _normalize_backend(ad[k], cur["ai_defaults"][k])
            if "tts_mode" in ad:
                cur["ai_defaults"]["tts_mode"] = _normalize_tts_mode(ad["tts_mode"], cur["ai_defaults"]["tts_mode"])
            if "tts_polish" in ad:
                cur["ai_defaults"]["tts_polish"] = bool(ad["tts_polish"])
        if isinstance(patch.get("app_overrides"), dict):
            for app_id, kv in patch["app_overrides"].items():
                if not isinstance(app_id, str):
                    continue
                if kv is None:
                    cur["app_overrides"].pop(app_id, None)
                    continue
                if not isinstance(kv, dict):
                    continue
                row = cur["app_overrides"].get(app_id, {})
                for k, v in kv.items():
                    if not isinstance(k, str):
                        continue
                    sv = str(v if v is not None else "").strip().lower()
                    if sv in ("", "default"):
                        row.pop(k, None)
                    elif k in ("NZ_TTS_MODE", "NZTV_TTS_MODE"):
                        row[k] = _normalize_tts_mode(sv)
                    elif k in ("NZ_TTS_POLISH", "NZTV_TTS_POLISH"):
                        row[k] = "1" if sv in ("1", "true", "yes", "on") else "0"
                    else:
                        row[k] = _normalize_backend(sv)
                if row:
                    cur["app_overrides"][app_id] = row
                else:
                    cur["app_overrides"].pop(app_id, None)

        paths.ensure_base_dirs()
        tmp = paths.SETTINGS_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, paths.SETTINGS_FILE)
        return cur


def build_ai_env(app_id: str | None = None, base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Tạo bộ biến môi trường đầy đủ để mọi app & CLI dùng thống nhất lõi nzm không-CUDA."""
    s = load_settings()
    ad = s["ai_defaults"]
    env = dict(os.environ if base_env is None else base_env)

    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    nzm_exe = paths.find_nzm_exe()
    if nzm_exe is not None:
        env["NZM_EXE"] = str(nzm_exe)
    env["NZM_MODELS_DIR"] = str(paths.MODELS_DIR)
    env["NZM_AI_DIR"] = str(paths.AI_DIR)
    if paths.ORT_DML_DIR.is_dir():
        env["NZM_ORT_DML_DIR"] = str(paths.ORT_DML_DIR)
    if paths.TTS_DEPS_DIR.is_dir():
        env["NZM_TTS_DEPS_DIR"] = str(paths.TTS_DEPS_DIR)

    zero_py = paths.find_zero_torch_python()
    if zero_py is not None:
        py_s = str(zero_py)
        env["NZM_PYTHON"] = py_s
        env["NZM_SEPARATE_PYTHON"] = py_s
        env["NZM_CLASSIFY_PYTHON"] = py_s
        env["NZM_TTS_PYTHON"] = py_s

    env["NZ_CAPTION_ASR"] = ad["asr"]
    env["NZ_COMIC_ASR"] = ad["asr"]
    env["NZ_CAPTION_SEPARATE"] = ad["separate"]
    env["NZTV_SEPARATE"] = ad["separate"]
    env["NZ_CAPTION_CLASSIFY"] = ad["classify"]
    env["NZ_TTS_BACKEND"] = ad["tts"]
    env["NZTV_TTS_BACKEND"] = ad["tts"]
    env["NZ_TTS_MODE"] = ad["tts_mode"]
    env["NZTV_TTS_MODE"] = ad["tts_mode"]
    env["NZ_TTS_POLISH"] = "1" if ad["tts_polish"] else "0"
    env["NZTV_TTS_POLISH"] = "1" if ad["tts_polish"] else "0"

    if app_id:
        for k, v in s["app_overrides"].get(app_id, {}).items():
            env[k] = v

    return env
