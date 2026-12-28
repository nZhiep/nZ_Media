"""Quản lý runtime gói Python Zero-CUDA, build nzm.exe, CLI shims, Doctor & lưu trữ."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

from . import ai_hub, catalog, paths, resources, state
from .jobs import JobContext, run_streaming_cmd


def _dir_size(path: Path) -> int:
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


def expected_cli_shims() -> list[str]:
    names = {"nzm.bat", "nzm-sys.bat", "nzm-mcp.bat"}
    for man in catalog.load_manifests().values():
        shim = man.get("cli_shim")
        if isinstance(shim, dict) and shim.get("name"):
            names.add(f"{shim['name']}.bat")
    return sorted(names)


def inspect_runtime() -> dict[str, Any]:
    packs_data: dict[str, Any] = {}
    if paths.RUNTIME_PACKS_FILE.is_file():
        try:
            packs_data = json.loads(paths.RUNTIME_PACKS_FILE.read_text(encoding="utf-8"))
        except Exception:
            packs_data = {}

    raw_packs = packs_data.get("packs") or {}
    zero_py = paths.find_zero_torch_python()
    all_mods: list[str] = []
    for p in raw_packs.values():
        all_mods.extend(p.get("probe_modules") or [])
    checked = catalog.probe_python_modules(zero_py, all_mods) if zero_py else {}

    packs_list: list[dict[str, Any]] = []
    for pid, p in raw_packs.items():
        mods = list(p.get("probe_modules") or [])
        mod_status = {m: bool(checked.get(m, False)) for m in mods}
        installed = bool(mods) and all(mod_status.values())
        packs_list.append({
            "id": pid,
            "name": p.get("name", pid),
            "description": p.get("description", ""),
            "size_hint_mb": p.get("size_hint_mb", 0),
            "legacy_optional": bool(p.get("legacy_optional", False)),
            "modules": mod_status,
            "installed": installed,
        })

    nzm = paths.find_nzm_exe()
    shims_dir = paths.BIN_DIR
    shims = sorted(f.name for f in shims_dir.glob("*.bat")) if shims_dir.is_dir() else []
    expected = expected_cli_shims()
    missing_shims = [s for s in expected if s not in shims]

    return {
        "python": str(zero_py) if zero_py else "",
        "venv_exists": (paths.ROOT_DIR / ".venv" / "Scripts" / "python.exe").is_file(),
        "nzm_exe": str(nzm) if nzm else "",
        "nzm_size_mb": round(nzm.stat().st_size / (1024 * 1024), 2) if nzm else 0.0,
        "ort_dml": (paths.ORT_DML_DIR / "onnxruntime").is_dir(),
        "tts_deps": (paths.TTS_DEPS_DIR / "sea_g2p").is_dir(),
        "whisper_runtime": (paths.AI_DIR / "whisper" / "whisper-cli.exe").is_file(),
        "packs": packs_list,
        "local_extras": packs_data.get("local_extras") or {},
        "shims": shims,
        "expected_shims": expected,
        "missing_shims": missing_shims,
    }


def job_setup_env(mode: str, ctx: JobContext) -> dict[str, Any]:
    if mode not in ("nzm", "legacy-cuda", "legacy-cpu"):
        raise ValueError(f"Chế độ cài môi trường không hợp lệ: {mode}")
    if not paths.SETUP_SCRIPT.is_file():
        raise FileNotFoundError(f"Không thấy {paths.SETUP_SCRIPT}")
    ctx.progress(10, f"Chạy setup_env.ps1 -Mode {mode}...")
    rc, _ = run_streaming_cmd(
        [
            "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(paths.SETUP_SCRIPT), "-Mode", mode,
        ],
        ctx, cwd=paths.ROOT_DIR, parse_jsonl_progress=False, timeout_s=2400.0,
    )
    if rc != 0:
        raise RuntimeError(f"setup_env.ps1 -Mode {mode} thất bại (mã {rc}).")
    catalog.invalidate_probe_cache()
    ai_hub.invalidate_caches()
    return {"ok": True, "mode": mode}


def job_build_nzm(ctx: JobContext) -> dict[str, Any]:
    ctx.progress(10, "Đang biên dịch release nzm.exe (cargo build --release -p nz_cli)...")
    rc, _ = run_streaming_cmd(
        ["cargo", "build", "--release", "-p", "nz_cli"],
        ctx, cwd=paths.ROOT_DIR, parse_jsonl_progress=False, timeout_s=1800.0,
    )
    if rc != 0:
        raise RuntimeError(f"cargo build thất bại (mã {rc}).")
    built = paths.ROOT_DIR / "target" / "release" / "nzm.exe"
    if not built.is_file():
        raise FileNotFoundError(f"Không thấy file build {built}")
    paths.DIST_DIR.mkdir(parents=True, exist_ok=True)
    dst = paths.DIST_DIR / "nzm.exe"
    shutil.copy2(built, dst)
    sz_mb = round(dst.stat().st_size / (1024 * 1024), 2)
    ctx.log(f"Đã chép nzm.exe → {dst} ({sz_mb} MB)")
    ai_hub.invalidate_caches()
    return {"ok": True, "path": str(dst), "size_mb": sz_mb}


def generate_cli_shims(bin_dir: Path | None = None) -> dict[str, Any]:
    """Sinh các lệnh .bat hoàn toàn tương đối (%~dp0.. / %NZM_ROOT%), không hardcode ổ đĩa hay đường dẫn máy."""
    target = bin_dir or paths.BIN_DIR
    target.mkdir(parents=True, exist_ok=True)
    created: list[str] = []

    py_detect = [
        'set "NZM_PY=python"',
        'if exist "%NZM_ROOT%\\.venv\\Scripts\\python.exe" set "NZM_PY=%NZM_ROOT%\\.venv\\Scripts\\python.exe"',
        'if not exist "%NZM_ROOT%\\.venv\\Scripts\\python.exe" if exist "%NZM_ROOT%\\shared\\py312\\Scripts\\python.exe" set "NZM_PY=%NZM_ROOT%\\shared\\py312\\Scripts\\python.exe"',
    ]

    # 1. nzm.bat
    nzm_bat = target / "nzm.bat"
    nzm_bat.write_text(
        "\n".join([
            "@echo off",
            "chcp 65001 >nul",
            "setlocal",
            'for %%I in ("%~dp0..") do set "NZM_ROOT=%%~fI"',
            'if exist "%NZM_ROOT%\\dist\\nzm.exe" (',
            '  "%NZM_ROOT%\\dist\\nzm.exe" %*',
            ") else (",
            '  "%NZM_ROOT%\\target\\release\\nzm.exe" %*',
            ")",
        ]) + "\n",
        encoding="utf-8",
        newline="\r\n",
    )
    created.append(nzm_bat.name)

    # 2. nzm-sys.bat (CLI trung tâm nZ Media)
    sys_bat = target / "nzm-sys.bat"
    sys_bat.write_text(
        "\n".join([
            "@echo off",
            "chcp 65001 >nul",
            "setlocal",
            'for %%I in ("%~dp0..") do set "NZM_ROOT=%%~fI"',
            'set "PYTHONPATH=%NZM_ROOT%\\manager"',
            'set "PYTHONUTF8=1"',
            *py_detect,
            '"%NZM_PY%" -m media_manager %*',
        ]) + "\n",
        encoding="utf-8",
        newline="\r\n",
    )
    created.append(sys_bat.name)

    # 2b. nzm-mcp.bat (MCP Server hợp nhất 12 công cụ cho nZ Media)
    mcp_bat = target / "nzm-mcp.bat"
    mcp_bat.write_text(
        "\n".join([
            "@echo off",
            "chcp 65001 >nul",
            "setlocal",
            'for %%I in ("%~dp0..") do set "NZM_ROOT=%%~fI"',
            'set "PYTHONPATH=%NZM_ROOT%\\manager;%NZM_ROOT%\\shared_code"',
            'set "PYTHONUTF8=1"',
            'set "PYTHONIOENCODING=utf-8"',
            'if not defined NZ_MEDIA_ROOT set "NZ_MEDIA_ROOT=%NZM_ROOT%"',
            *py_detect,
            '"%NZM_PY%" -m media_manager.mcp_server %*',
        ]) + "\n",
        encoding="utf-8",
        newline="\r\n",
    )
    created.append(mcp_bat.name)

    # 3. Shim tương đối cho từng app theo manifest
    manifests = catalog.load_manifests()
    for app_id, man in manifests.items():
        shim = man.get("cli_shim")
        if not isinstance(shim, dict) or not shim.get("name") or not shim.get("entry"):
            continue
        ad = paths.app_dir_for(man)
        entry = (ad / shim["entry"]).resolve()
        try:
            rel_entry = str(entry.relative_to(paths.ROOT_DIR.resolve()))
        except ValueError:
            rel_entry = str(entry)
        lines = [
            "@echo off",
            "chcp 65001 >nul",
            "setlocal",
            'for %%I in ("%~dp0..") do set "NZM_ROOT=%%~fI"',
            'set "PYTHONUTF8=1"',
            'set "PYTHONIOENCODING=utf-8"',
            *py_detect,
            'if not defined NZ_MEDIA_ROOT set "NZ_MEDIA_ROOT=%NZM_ROOT%"',
            'if not defined NZM_EXE if exist "%NZM_ROOT%\\dist\\nzm.exe" set "NZM_EXE=%NZM_ROOT%\\dist\\nzm.exe"',
            'if not defined NZM_MODELS_DIR set "NZM_MODELS_DIR=%NZM_ROOT%\\models"',
            'if not defined NZM_AI_DIR set "NZM_AI_DIR=%NZM_ROOT%\\NZM-AI"',
            'if not defined NZM_ORT_DML_DIR set "NZM_ORT_DML_DIR=%NZM_ROOT%\\shared\\ort_dml"',
            'if not defined NZM_TTS_DEPS_DIR set "NZM_TTS_DEPS_DIR=%NZM_ROOT%\\shared\\tts_deps"',
            'if not defined NZM_PYTHON set "NZM_PYTHON=%NZM_PY%"',
            'if not defined NZM_SEPARATE_PYTHON set "NZM_SEPARATE_PYTHON=%NZM_PY%"',
            'if not defined NZM_CLASSIFY_PYTHON set "NZM_CLASSIFY_PYTHON=%NZM_PY%"',
            'if not defined NZM_TTS_PYTHON set "NZM_TTS_PYTHON=%NZM_PY%"',
        ]
        for k, v in (shim.get("env") or {}).items():
            lines.append(f'set "{k}={v}"')
        lines.append(f'"%NZM_PY%" "%NZM_ROOT%\\{rel_entry}" %*')
        out_p = target / f"{shim['name']}.bat"
        out_p.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\r\n")
        created.append(out_p.name)

    return {"ok": True, "bin_dir": str(target), "created": created}


def run_doctor() -> dict[str, Any]:
    hw = ai_hub.inspect_hardware()
    rt = inspect_runtime()
    models = ai_hub.list_nzm_models()
    checks: list[dict[str, str]] = []

    def add(cid: str, label: str, status: str, detail: str) -> None:
        checks.append({"id": cid, "label": label, "status": status, "detail": detail})

    add(
        "nzm_exe", "Lõi CLI nzm.exe",
        "ok" if hw["nzm_found"] else "error",
        f"{hw['nzm_version']} ({hw['nzm_size_mb']} MB)" if hw["nzm_found"] else "Thiếu dist\\nzm.exe",
    )
    add(
        "gpu", "GPU D3D11 / NVENC",
        "ok" if hw["d3d11"] else "warn",
        f"{hw['gpu_name']} ({hw['vram_mb']} MB VRAM)" + (" · NVENC" if hw["nvenc"] else ""),
    )
    add(
        "ocr", "Windows WinRT OCR",
        "ok" if hw["ocr_available"] else "warn",
        f"Ngôn ngữ: {', '.join(hw['ocr_languages'])}" if hw["ocr_available"] else "Không khả dụng",
    )
    add(
        "ort_dml", "DirectML ONNX Runtime",
        "ok" if hw["directml_ready"] else "error",
        str(paths.ORT_DML_DIR) if hw["directml_ready"] else "Thiếu shared\\ort_dml",
    )
    add(
        "tts_deps", "Phụ thuộc TTS không-PyTorch",
        "ok" if hw["tts_deps_ready"] else "warn",
        str(paths.TTS_DEPS_DIR) if hw["tts_deps_ready"] else "Thiếu shared\\tts_deps",
    )
    add(
        "whisper_rt", "whisper.cpp sidecar",
        "ok" if hw["whisper_runtime_ready"] else "warn",
        str(paths.AI_DIR / "whisper" / "whisper-cli.exe") if hw["whisper_runtime_ready"] else "Chưa tải whisper-runtime",
    )

    corrupted = (
        [m["id"] for m in models["nzm_models"] if m.get("verify_status") in ("sha256_mismatch", "empty", "error")]
        + [m["id"] for m in models["onnx_models"] if m.get("verify_status") in ("sha256_mismatch", "empty", "aux_missing", "aux_sha256_mismatch", "error")]
    )
    verified_nzm = [m["id"] for m in models["nzm_models"] if m.get("verify_status") == "ok"]
    verified_onnx = [m["id"] for m in models["onnx_models"] if m.get("verify_status") == "verified"]
    verified_all = verified_nzm + verified_onnx
    missing_opt = (
        [m["id"] for m in models["nzm_models"] if not m.get("installed") and m.get("verify_status") != "other_variant"]
        + [m["id"] for m in models["onnx_models"] if not m.get("installed")]
    )
    if corrupted:
        add("models_sha", "Toàn vẹn SHA-256 models", "error", f"Hỏng/thiếu toàn vẹn SHA-256: {', '.join(corrupted)}")
    elif verified_all:
        opt_note = f" · chưa tải {len(missing_opt)} tùy chọn" if missing_opt else ""
        add("models_sha", "Toàn vẹn SHA-256 models", "ok", f"Đã xác minh SHA-256 {len(verified_all)} mục ({', '.join(verified_all)}){opt_note}")
    else:
        add("models_sha", "Toàn vẹn SHA-256 models", "warn", "Chưa tải model ASR/VAD/ONNX nào")

    installed_tts = [t["name"] for t in models["tts_models"] if t.get("installed")]
    incomplete_tts = [t["name"] for t in models["tts_models"] if t.get("verify_status") == "incomplete"]
    if incomplete_tts:
        add("tts_models", "Snapshot VieNeu-TTS ONNX", "warn", f"Snapshot TTS chưa đầy đủ: {', '.join(incomplete_tts)}")
    elif installed_tts:
        add("tts_models", "Snapshot VieNeu-TTS ONNX", "ok", f"{len(installed_tts)}/{len(models['tts_models'])} snapshot sẵn sàng (chưa có hash ghim)")
    else:
        add("tts_models", "Snapshot VieNeu-TTS ONNX", "warn", "Chưa có snapshot VieNeu-TTS ONNX")

    add(
        "py_zero", "Python dùng chung (Zero-CUDA)",
        "ok" if rt["python"] else "error",
        rt["python"] or "Chưa tìm thấy Python 3.12",
    )
    expected_shims = rt["expected_shims"]
    missing_shims = rt["missing_shims"]
    if missing_shims:
        add(
            "shims", "Lệnh CLI trong bin/",
            "warn",
            f"Thiếu {len(missing_shims)}/{len(expected_shims)} shim: {', '.join(missing_shims)}",
        )
    else:
        add(
            "shims", "Lệnh CLI trong bin/",
            "ok",
            f"Đủ {len(expected_shims)}/{len(expected_shims)} shim: {', '.join(expected_shims)}",
        )

    for app_id, man in catalog.load_manifests().items():
        ad = paths.app_dir_for(man)
        sel = catalog.select_python_for_app(man, ad)
        if not ad.is_dir():
            add(f"app_{app_id}", man["name"], "error", f"Thiếu thư mục {ad}")
        elif sel["ready"]:
            tag = "0% torch" if sel["is_zero_torch"] else "venv app"
            add(f"app_{app_id}", man["name"], "ok", f"Sẵn sàng ({sel['source']}, {tag})")
        else:
            add(f"app_{app_id}", man["name"], "warn", f"Thiếu gói: {', '.join(sel['missing'])}")

    res_snap = resources.GOVERNOR.snapshot()
    rm = res_snap["metrics"]
    rh = res_snap["health"]
    res_status = "ok" if rh["level"] == "ok" else ("warn" if rh["level"] == "warn" else "error")
    vram_txt = (
        f"{rm['vram_used_mb']:.0f}/{rm['vram_total_mb']:.0f} MB ({rm['vram_used_pct']:.0f}%)"
        if rm.get("vram_used_mb") is not None and rm.get("vram_total_mb")
        else (f"{rm['vram_total_mb']:.0f} MB" if rm.get("vram_total_mb") else "CPU")
    )
    res_detail = f"RAM {rm['ram_used_pct']:.0f}% · VRAM {vram_txt} · Đĩa trống {rm['disk_free_gb']:.1f} GB"
    if rh["criticals"] or rh["warnings"]:
        res_detail += " (" + "; ".join(rh["criticals"] + rh["warnings"]) + ")"
    add("resources", "Tài nguyên hệ thống", res_status, res_detail)

    errs = sum(1 for c in checks if c["status"] == "error")
    warns = sum(1 for c in checks if c["status"] == "warn")
    return {
        "ok": errs == 0,
        "summary": {"ok": sum(1 for c in checks if c["status"] == "ok"), "warn": warns, "error": errs},
        "checks": checks,
    }


def inspect_storage() -> dict[str, Any]:
    buckets = [
        ("models", "Models AI", paths.MODELS_DIR, "#a855f7"),
        ("shared", "Runtime dùng chung", paths.SHARED_DIR, "#06b6d4"),
        ("ai_dir", "Sidecar NZM-AI", paths.AI_DIR, "#3b82f6"),
        ("apps", "5 Ứng dụng", paths.APPS_DIR, "#10b981"),
        ("data", "Dữ liệu & log", paths.DATA_DIR, "#f59e0b"),
        ("examples", "Mẫu thử", paths.EXAMPLES_DIR, "#64748b"),
    ]
    segments: list[dict[str, Any]] = []
    total_bytes = 0
    for bid, label, p, color in buckets:
        b = _dir_size(p)
        total_bytes += b
        segments.append({
            "id": bid,
            "label": label,
            "path": str(p),
            "bytes": b,
            "mb": round(b / (1024 * 1024), 1),
            "color": color,
        })
    cache_bytes = _dir_size(paths.ROOT_DIR / ".nzm-cache")
    for base in (paths.MANAGER_DIR, paths.TOOLS_DIR):
        if base.is_dir():
            for pc in base.rglob("__pycache__"):
                cache_bytes += _dir_size(pc)
    return {
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024 * 1024), 1),
        "cache_mb": round(cache_bytes / (1024 * 1024), 1),
        "segments": segments,
    }


def job_cleanup_cache(ctx: JobContext) -> dict[str, Any]:
    freed = 0
    removed = 0
    nzm_cache = paths.ROOT_DIR / ".nzm-cache"
    if nzm_cache.is_dir():
        freed += _dir_size(nzm_cache)
        shutil.rmtree(nzm_cache, ignore_errors=True)
        removed += 1
        ctx.log(f"Đã xóa {nzm_cache}")
    ctx.progress(40, "Dọn __pycache__ tạm...")
    for base in (paths.MANAGER_DIR, paths.TOOLS_DIR):
        if base.is_dir():
            for pc in list(base.rglob("__pycache__")):
                freed += _dir_size(pc)
                shutil.rmtree(pc, ignore_errors=True)
                removed += 1
    ctx.progress(75, "Dọn file log cũ hơn 7 ngày...")
    cutoff = time.time() - 7 * 86400
    if paths.LOGS_DIR.is_dir():
        for lf in paths.LOGS_DIR.glob("*.log"):
            try:
                if lf.stat().st_mtime < cutoff:
                    freed += lf.stat().st_size
                    lf.unlink()
                    removed += 1
            except OSError:
                pass
    return {"ok": True, "removed": removed, "freed_mb": round(freed / (1024 * 1024), 2)}
