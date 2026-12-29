"""Quản lý engine AI không-CUDA (`nzm.exe`, DirectML ONNX models, `nZ VisionAI`, Quick Studio)."""
from __future__ import annotations

import hashlib
import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from . import paths, state
from .jobs import JobContext, run_streaming_cmd

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_CACHE_LOCK = threading.RLock()
_HW_CACHE: tuple[float, dict[str, Any]] | None = None
_VOICES_CACHE: tuple[float, dict[str, Any]] | None = None
_SHA256_CACHE: dict[tuple[str, int, int], str] = {}

ONNX_MODELS_SPEC = [
    {
        "id": "mdx-vocals-v1",
        "task": "separate",
        "name": "Kim_Vocal_2 (MDX-Net ONNX)",
        "description": "Tách giọng / nhạc nền trên DirectML (NVIDIA / AMD / Intel) hoặc CPU",
        "rel_path": "separate/Kim_Vocal_2.onnx",
        "size_mb": 63.7,
        "sha256": "ce74ef3b6a6024ce44211a07be9cf8bc6d87728cc852a68ab34eb8e58cde9c8b",
        "aux_files": [],
        "download_kind": "separate_dml",
    },
    {
        "id": "yamnet-onnx-v1",
        "task": "classify",
        "name": "YAMNet AudioSet ONNX",
        "description": "Phân loại lời nói / lời hát / nhạc nền (Apache-2.0, ~0,36 ms/patch DML)",
        "rel_path": "classify/yamnet_wave15600.onnx",
        "size_mb": 15.3,
        "sha256": "eeb6971b50009526c918a324b8816c83b266856830c375cb3181efbce0f727a3",
        "aux_files": [
            {
                "rel_path": "classify/yamnet_class_map.csv",
                "sha256": "cdf24d193e196d9e95912a2667051ae203e92a2ba09449218ccb40ef787c6df2",
            }
        ],
        "download_kind": "classify_dml",
    },
]

TTS_HF_SLUGS = [
    ("VieNeu-TTS v3 Turbo (48 kHz)", "models--pnnbao-ump--VieNeu-TTS-v3-Turbo", "v3-turbo", "auto / dml / cpu-int8 + clone giọng"),
    ("VieNeu-TTS v3 Nano (24 kHz)", "models--pnnbao-ump--VieNeu-TTS-v3-Nano", "v3-nano", "cpu-nano / nano-dml siêu nhanh"),
    ("MOSS Audio Tokenizer Nano ONNX", "models--OpenMOSS-Team--MOSS-Audio-Tokenizer-Nano-ONNX", "moss-onnx", "codec decoder DirectML cho Turbo"),
]


def invalidate_caches() -> None:
    global _HW_CACHE, _VOICES_CACHE
    with _CACHE_LOCK:
        _HW_CACHE = None
        _VOICES_CACHE = None
        _SHA256_CACHE.clear()


def _sha256_cached(path: Path) -> str:
    st = path.stat()
    key = (str(path.resolve()), int(st.st_size), int(st.st_mtime_ns))
    with _CACHE_LOCK:
        cached = _SHA256_CACHE.get(key)
        if cached is not None:
            return cached
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    digest = h.hexdigest()
    with _CACHE_LOCK:
        if len(_SHA256_CACHE) >= 128:
            _SHA256_CACHE.clear()
        _SHA256_CACHE[key] = digest
    return digest


def _run_json_cmd(cmd: list[str], timeout_s: float = 15.0, env: dict[str, str] | None = None) -> dict[str, Any]:
    r = subprocess.run(
        [str(x) for x in cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        env=env,
        creationflags=_NO_WINDOW,
    )
    raw = (r.stdout or "").strip()
    if not raw:
        raise RuntimeError((r.stderr or "").strip() or f"Lệnh thoát mã {r.returncode}")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise RuntimeError("JSON phản hồi không phải object.")
    return data


def _dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for f in path.rglob("*"):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return total


def inspect_hardware(force: bool = False) -> dict[str, Any]:
    global _HW_CACHE
    now = time.monotonic()
    with _CACHE_LOCK:
        if not force and _HW_CACHE and (now - _HW_CACHE[0]) < 60.0:
            return dict(_HW_CACHE[1])

    nzm = paths.find_nzm_exe()
    info: dict[str, Any] = {
        "nzm_found": nzm is not None,
        "nzm_path": str(nzm) if nzm else "",
        "nzm_version": "",
        "nzm_size_mb": round(nzm.stat().st_size / (1024 * 1024), 2) if nzm else 0.0,
        "gpu_name": "CPU",
        "vendor": "",
        "vram_mb": 0,
        "d3d11": False,
        "nvenc": False,
        "hw_encoders": [],
        "adapters": [],
        "ocr_available": False,
        "ocr_zh": False,
        "ocr_languages": [],
        "directml_ready": (paths.ORT_DML_DIR / "onnxruntime").is_dir(),
        "tts_deps_ready": (paths.TTS_DEPS_DIR / "sea_g2p").is_dir(),
        "whisper_runtime_ready": (paths.AI_DIR / "whisper" / "whisper-cli.exe").is_file(),
    }

    if nzm is not None:
        try:
            ver = subprocess.run(
                [str(nzm), "version"], capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=5, creationflags=_NO_WINDOW,
            )
            info["nzm_version"] = (ver.stdout or "").strip()
        except Exception:
            pass
        try:
            g = _run_json_cmd([str(nzm), "gpu-info", "--json"], timeout_s=10)
            gpu = g.get("gpu") or {}
            adapters = gpu.get("adapters") or []
            rec_idx = gpu.get("recommended_adapter", 0)
            info["adapters"] = [
                {
                    "index": a.get("index", 0),
                    "name": a.get("name", ""),
                    "vendor": a.get("vendor_name", ""),
                    "vram_mb": a.get("dedicated_vram_mb", 0),
                    "d3d11_ok": bool(a.get("d3d11_ok")),
                    "is_software": bool(a.get("is_software")),
                    "hw_h264_encoders": a.get("hw_h264_encoders") or [],
                }
                for a in adapters
            ]
            hw_encs = [e.get("friendly_name", "") for e in (gpu.get("hw_h264_encoders") or []) if e.get("friendly_name")]
            info["hw_encoders"] = hw_encs
            info["nvenc"] = any("NVIDIA" in e or "NVENC" in e for e in hw_encs)
            chosen = next((a for a in adapters if a.get("index") == rec_idx), adapters[0] if adapters else None)
            if chosen:
                info["gpu_name"] = chosen.get("name") or "CPU"
                info["vendor"] = chosen.get("vendor_name") or ""
                info["vram_mb"] = int(chosen.get("dedicated_vram_mb") or 0)
                info["d3d11"] = bool(chosen.get("d3d11_ok"))
        except Exception:
            pass
        try:
            o = _run_json_cmd([str(nzm), "ocr-info", "--json"], timeout_s=10)
            info["ocr_available"] = bool(o.get("available"))
            info["ocr_zh"] = bool(o.get("zh_available"))
            info["ocr_languages"] = o.get("languages") or []
        except Exception:
            pass

    with _CACHE_LOCK:
        _HW_CACHE = (now, dict(info))
    return info


def list_nzm_models() -> dict[str, Any]:
    nzm = paths.find_nzm_exe()
    env = state.build_ai_env()
    nzm_items: list[dict[str, Any]] = []
    if nzm is not None:
        try:
            listed = _run_json_cmd([str(nzm), "models", "list", "--json"], timeout_s=15, env=env)
            verified = _run_json_cmd([str(nzm), "models", "verify", "--json"], timeout_s=30, env=env)
            vmap = {r["id"]: r for r in (verified.get("results") or []) if isinstance(r, dict) and r.get("id")}
            for m in listed.get("models") or []:
                vr = vmap.get(m.get("id"), {})
                row = dict(m)
                row["verify_ok"] = bool(vr.get("ok", False))
                row["verify_status"] = str(vr.get("status") or ("ok" if m.get("installed") else "missing"))
                row["expected_sha256"] = vr.get("expected_sha256")
                row["actual_sha256"] = vr.get("actual_sha256")
                nzm_items.append(row)
        except Exception as exc:
            nzm_items = [{"id": "error", "description": str(exc), "installed": False, "verify_status": "error"}]

    onnx_items: list[dict[str, Any]] = []
    for spec in ONNX_MODELS_SPEC:
        fp = paths.MODELS_DIR / spec["rel_path"]
        expected_sha = str(spec.get("sha256") or "")
        exists = fp.is_file()
        size = fp.stat().st_size if exists else 0
        actual_sha: str | None = None
        if not exists:
            verify_status = "missing"
        elif size == 0:
            verify_status = "empty"
        else:
            try:
                actual_sha = _sha256_cached(fp)
            except OSError:
                verify_status = "error"
            else:
                if expected_sha and actual_sha.lower() != expected_sha.lower():
                    verify_status = "sha256_mismatch"
                else:
                    verify_status = "verified"
                    for aux in spec.get("aux_files") or []:
                        aux_p = paths.MODELS_DIR / aux["rel_path"]
                        if not aux_p.is_file():
                            verify_status = "aux_missing"
                            break
                        aux_sha = _sha256_cached(aux_p)
                        if aux_sha.lower() != str(aux["sha256"]).lower():
                            verify_status = "aux_sha256_mismatch"
                            break
        onnx_items.append({
            **spec,
            "installed": exists and size > 0,
            "verified": verify_status == "verified",
            "verify_status": verify_status,
            "expected_sha256": expected_sha or None,
            "actual_sha256": actual_sha,
            "path": str(fp),
            "bytes": size,
        })

    hf_root = Path.home() / ".cache" / "huggingface" / "hub"
    local_tts_dir = paths.MODELS_DIR / "tts"
    tts_items: list[dict[str, Any]] = []
    for label, slug, local_subdir, note in TTS_HF_SLUGS:
        local_sub = local_tts_dir / local_subdir
        local_p = local_tts_dir / slug
        hf_p = hf_root / slug
        if local_sub.is_dir():
            found_p = local_sub
        elif local_p.is_dir():
            found_p = local_p
        elif hf_p.is_dir():
            found_p = hf_p
        else:
            found_p = None
        sz = _dir_size_bytes(found_p) if found_p else 0
        has_valid_files = False
        if found_p is not None and sz > 0:
            try:
                has_valid_files = any(
                    f.is_file() and f.suffix.lower() in (".onnx", ".json")
                    for f in found_p.rglob("*")
                )
            except OSError:
                has_valid_files = False
        if found_p is None:
            vstatus = "missing"
        elif sz > 0 and has_valid_files:
            vstatus = "installed_unverified"
        else:
            vstatus = "incomplete"
        src = "models/tts" if (found_p in (local_sub, local_p) and found_p is not None) else ("hf_cache" if found_p else "missing")
        tts_items.append({
            "id": slug,
            "name": label,
            "note": note,
            "installed": vstatus == "installed_unverified",
            "verified": False,
            "verify_status": vstatus,
            "source": src,
            "path": str(found_p) if found_p else str(local_sub),
            "size_mb": round(sz / (1024 * 1024), 1),
        })

    return {
        "models_dir": str(paths.MODELS_DIR),
        "ai_dir": str(paths.AI_DIR),
        "nzm_models": nzm_items,
        "onnx_models": onnx_items,
        "tts_models": tts_items,
    }


def vision_ai_status() -> dict[str, Any]:
    cli = paths.SHARED_CODE_DIR / "nZ_VisionAI" / "cli.py"
    py = paths.find_zero_torch_python()
    if not cli.is_file() or py is None:
        return {"available": False, "running": False, "error": "Chưa có nZ_VisionAI/cli.py hoặc Python."}
    try:
        r = subprocess.run(
            [str(py), str(cli), "status"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=10, env=state.build_ai_env("vision_ai"), creationflags=_NO_WINDOW,
        )
        raw = (r.stdout or "").strip()
        data = json.loads(raw) if raw.startswith("{") else {"raw": raw}
        if not isinstance(data, dict):
            data = {}
        data["available"] = True
        data["running"] = bool(data.get("server_port"))
        return data
    except Exception as exc:
        return {"available": True, "running": False, "error": str(exc)}


def job_vision_ai(action: str, ctx: JobContext) -> dict[str, Any]:
    if action not in ("start", "stop", "install"):
        raise ValueError(f"Hành động VisionAI không hợp lệ: {action}")
    cli = paths.SHARED_CODE_DIR / "nZ_VisionAI" / "cli.py"
    py = paths.find_zero_torch_python()
    if not cli.is_file() or py is None:
        raise RuntimeError("Thiếu shared_code/nZ_VisionAI/cli.py hoặc Python dùng chung.")
    rc, out = run_streaming_cmd(
        [str(py), str(cli), action],
        ctx,
        cwd=cli.parent,
        env=state.build_ai_env("vision_ai"),
        capture_stdout=True,
    )
    if rc != 0:
        raise RuntimeError(f"nz-vision {action} lỗi (mã {rc}).")
    return {"ok": True, "action": action, "output": out.strip()[-500:]}


def job_model_download(model_id: str, ctx: JobContext) -> dict[str, Any]:
    env = state.build_ai_env()
    if model_id == "mdx-vocals-v1":
        py = paths.find_zero_torch_python()
        script = paths.TOOLS_DIR / "separate_dml.py"
        if py is None or not script.is_file():
            raise RuntimeError("Thiếu Python hoặc tools/separate_dml.py.")
        rc, out = run_streaming_cmd(
            [str(py), str(script), "--download-model", "--model", model_id, "--json"],
            ctx, cwd=paths.TOOLS_DIR, env=env, capture_stdout=True,
        )
        if rc != 0:
            raise RuntimeError(f"Tải {model_id} thất bại (mã {rc}).")
        invalidate_caches()
        return json.loads(out) if out.strip().startswith("{") else {"ok": True, "id": model_id}

    if model_id == "yamnet-onnx-v1":
        py = paths.find_zero_torch_python()
        script = paths.TOOLS_DIR / "classify_dml.py"
        if py is None or not script.is_file():
            raise RuntimeError("Thiếu Python hoặc tools/classify_dml.py.")
        rc, out = run_streaming_cmd(
            [str(py), str(script), "--download-model", "--model", model_id, "--json"],
            ctx, cwd=paths.TOOLS_DIR, env=env, capture_stdout=True,
        )
        if rc != 0:
            raise RuntimeError(f"Tải {model_id} thất bại (mã {rc}).")
        invalidate_caches()
        return json.loads(out) if out.strip().startswith("{") else {"ok": True, "id": model_id}

    nzm = paths.find_nzm_exe()
    if nzm is None:
        raise RuntimeError("Không tìm thấy nzm.exe.")
    rc, out = run_streaming_cmd(
        [str(nzm), "models", "download", model_id, "--json"],
        ctx, cwd=paths.ROOT_DIR, env=env, capture_stdout=True,
    )
    if rc != 0:
        raise RuntimeError(f"Tải `{model_id}` thất bại (mã {rc}): {out[-300:]}")
    invalidate_caches()
    return json.loads(out) if out.strip().startswith("{") else {"ok": True, "id": model_id}


def job_model_verify(model_id: str | None, ctx: JobContext) -> dict[str, Any]:
    nzm = paths.find_nzm_exe()
    if nzm is None:
        raise RuntimeError("Không tìm thấy nzm.exe.")
    cmd = [str(nzm), "models", "verify"]
    if model_id:
        cmd.append(model_id)
    cmd.append("--json")
    rc, out = run_streaming_cmd(cmd, ctx, cwd=paths.ROOT_DIR, env=state.build_ai_env(), capture_stdout=True)
    data = json.loads(out) if out.strip().startswith("{") else {"ok": rc == 0}
    if rc != 0:
        raise RuntimeError(f"Kiểm chứng thất bại: {json.dumps(data, ensure_ascii=False)[:400]}")
    return data


def job_model_remove(model_id: str, ctx: JobContext) -> dict[str, Any]:
    nzm = paths.find_nzm_exe()
    if nzm is None:
        raise RuntimeError("Không tìm thấy nzm.exe.")
    rc, out = run_streaming_cmd(
        [str(nzm), "models", "remove", model_id, "--json"],
        ctx, cwd=paths.ROOT_DIR, env=state.build_ai_env(), capture_stdout=True,
    )
    if rc != 0:
        raise RuntimeError(f"Xóa `{model_id}` thất bại (mã {rc}): {out[-300:]}")
    invalidate_caches()
    return json.loads(out) if out.strip().startswith("{") else {"ok": True, "id": model_id}


def list_tts_voices(force: bool = False) -> dict[str, Any]:
    global _VOICES_CACHE
    now = time.monotonic()
    with _CACHE_LOCK:
        if not force and _VOICES_CACHE and (now - _VOICES_CACHE[0]) < 60.0:
            return dict(_VOICES_CACHE[1])
    nzm = paths.find_nzm_exe()
    if nzm is None:
        return {"ok": False, "voices": [], "tones": {}, "error": "Không tìm thấy nzm.exe"}
    data = _run_json_cmd([str(nzm), "tts", "list-voices", "--json"], timeout_s=20, env=state.build_ai_env())
    with _CACHE_LOCK:
        _VOICES_CACHE = (now, dict(data))
    return data


def job_quick_nzm(op: str, params: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    nzm = paths.find_nzm_exe()
    if nzm is None:
        raise RuntimeError("Không tìm thấy nzm.exe.")
    env = state.build_ai_env()
    op = str(op or "").strip().lower()

    if op == "transcribe":
        inp = str(params.get("input") or "").strip()
        if not inp:
            raise ValueError("Cần nhập đường dẫn file audio/video.")
        cmd = [str(nzm), "transcribe", inp, "--lang", str(params.get("lang") or "vi"),
               "--model", str(params.get("model") or "large-v3-turbo-q5"),
               "--backend", str(params.get("backend") or "auto"), "--json"]
        if params.get("vad", True):
            cmd.append("--vad")
        else:
            cmd.append("--no-vad")
        hot = str(params.get("hotwords") or "").strip()
        if hot:
            cmd.extend(["--hotwords", hot])
    elif op == "separate":
        inp = str(params.get("input") or "").strip()
        out_dir = str(params.get("out_dir") or "").strip()
        if not inp or not out_dir:
            raise ValueError("Cần nhập file đầu vào và thư mục đầu ra.")
        cmd = [str(nzm), "separate", inp, "--out-dir", out_dir,
               "--stem", str(params.get("stem") or "both"),
               "--sr", str(params.get("sr") or 44100),
               "--backend", str(params.get("backend") or "auto"), "--json"]
        if params.get("mono"):
            cmd.append("--mono")
    elif op == "classify":
        inp = str(params.get("input") or "").strip()
        if not inp:
            raise ValueError("Cần nhập file audio/video.")
        cmd = [str(nzm), "classify", inp, "--spans", str(params.get("spans") or "prescan"),
               "--backend", str(params.get("backend") or "auto"), "--json"]
    elif op == "tts":
        text = str(params.get("text") or "").strip()
        out_p = str(params.get("out") or "").strip()
        if not text:
            raise ValueError("Cần nhập văn bản tiếng Việt.")
        if not out_p:
            out_dir = paths.DATA_DIR / "_system" / "studio_out"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_p = str(out_dir / f"tts_{int(time.time())}.mp3")
        cmd = [str(nzm), "tts", text,
               "--voice", str(params.get("voice") or "mai_anh"),
               "--tone", str(params.get("tone") or "goc"),
               "--speed", str(params.get("speed") or 1.0),
               "--mode", str(params.get("mode") or "auto"),
               "--out", out_p, "--json"]
        if params.get("polish"):
            cmd.append("--polish")
    elif op == "info":
        inp = str(params.get("input") or "").strip()
        if not inp:
            raise ValueError("Cần nhập đường dẫn file âm thanh.")
        cmd = [str(nzm), "info", inp, "--json"]
    else:
        raise ValueError(f"Tác vụ không hợp lệ: {op}")

    rc, out = run_streaming_cmd(cmd, ctx, cwd=paths.ROOT_DIR, env=env, capture_stdout=True)
    raw = out.strip()
    data = json.loads(raw) if raw.startswith("{") else {"ok": rc == 0, "raw": raw}
    if rc != 0 or not data.get("ok", False):
        raise RuntimeError(str(data.get("error") or f"nzm {op} lỗi (mã {rc})"))
    return data
