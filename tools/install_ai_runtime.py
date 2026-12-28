#!/usr/bin/env python3
"""Cài đặt và kiểm chứng runtime AI không-CUDA dùng chung (`shared/ort_dml`, `shared/tts_deps`)
và tùy chọn tải snapshot VieNeu-TTS ONNX từ Hugging Face.

Hoàn toàn dùng thư viện chuẩn Python (0 phụ thuộc ngoài). Mọi wheel PyPI đều được
ghim phiên bản + kiểm chứng SHA-256 trước khi giải nén an toàn (chống Zip Slip).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PACKS_FILE = ROOT_DIR / "runtime_packs.json"
MANIFEST_NAME = ".runtime_manifest.json"
USER_AGENT = "nZ_Media-runtime-installer/1.0"

TTS_HF_REPOS: dict[str, list[tuple[str, str, str]]] = {
    "turbo": [
        ("v3-turbo", "pnnbao-ump/VieNeu-TTS-v3-Turbo", ""),
        ("moss-onnx", "OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX", ""),
    ],
    "nano": [
        ("v3-nano", "pnnbao-ump/VieNeu-TTS-v3-Nano", ""),
    ],
}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest().lower()


def load_runtime_spec(packs_file: Path = DEFAULT_PACKS_FILE) -> dict[str, Any]:
    data = json.loads(packs_file.read_text(encoding="utf-8"))
    spec = data.get("shared_ai_runtime")
    if not isinstance(spec, dict):
        raise ValueError(f"Thiếu mục 'shared_ai_runtime' trong {packs_file}")
    return spec


def _download_file(url: str, dst: Path, *, expected_sha256: str = "", label: str = "") -> str:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(dst.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    h = hashlib.sha256()
    try:
        with urllib.request.urlopen(req, timeout=180) as resp, tmp.open("wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            while chunk := resp.read(1024 * 1024):
                out.write(chunk)
                h.update(chunk)
                done += len(chunk)
            if total and done < total:
                raise RuntimeError(f"Tải thiếu dữ liệu {label or dst.name}: {done}/{total} bytes")
        digest = h.hexdigest().lower()
        if expected_sha256 and digest != expected_sha256.lower():
            raise ValueError(
                f"SHA-256 không khớp cho {label or dst.name}: "
                f"mong đợi {expected_sha256.lower()}, thực tế {digest}"
            )
        os.replace(tmp, dst)
        return digest
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _validate_zip_member(member_name: str, dest_root: Path) -> Path:
    norm = member_name.replace("\\", "/")
    if norm.startswith("/") or (len(norm) >= 2 and norm[1] == ":"):
        raise ValueError(f"Đường dẫn nguy hiểm trong wheel (tuyệt đối): {member_name!r}")
    parts = PurePosixPath(norm).parts
    if any(part == ".." for part in parts):
        raise ValueError(f"Phát hiện Zip Slip trong wheel: {member_name!r}")
    target = (dest_root / Path(*parts)).resolve()
    try:
        target.relative_to(dest_root.resolve())
    except ValueError as exc:
        raise ValueError(f"Đường dẫn vượt ngoài thư mục đích: {member_name!r}") from exc
    return target


def extract_wheel_prefixes(
    wheel_path: Path,
    dest_dir: Path,
    extract_prefixes: list[str],
    *,
    expected_sha256: str = "",
) -> dict[str, Any]:
    """Xác minh SHA-256 wheel rồi giải nén an toàn các prefix được phép."""
    if not wheel_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy wheel: {wheel_path}")
    actual_sha = _sha256_file(wheel_path)
    if expected_sha256 and actual_sha != expected_sha256.lower():
        raise ValueError(
            f"SHA-256 không khớp cho {wheel_path.name}: "
            f"mong đợi {expected_sha256.lower()}, thực tế {actual_sha}"
        )
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_root = dest_dir.resolve()
    extracted_files = 0
    prefixes = [p.replace("\\", "/") for p in extract_prefixes]

    with zipfile.ZipFile(wheel_path, "r") as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if info.is_dir() or "__pycache__/" in name:
                continue
            if not any(name.startswith(pref) for pref in prefixes):
                continue
            target = _validate_zip_member(name, dest_root)
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target.open("wb") as out:
                shutil.copyfileobj(src, out, length=1024 * 1024)
            extracted_files += 1

    return {"wheel": wheel_path.name, "sha256": actual_sha, "files": extracted_files}


def component_ready(comp_spec: dict[str, Any], dest_dir: Path) -> tuple[bool, list[str]]:
    missing: list[str] = []
    for w in comp_spec.get("wheels") or []:
        for rel in w.get("verify_markers") or []:
            if not (dest_dir / rel).is_file():
                missing.append(rel)
    return (len(missing) == 0), missing


def install_component(
    comp_id: str,
    comp_spec: dict[str, Any],
    dest_dir: Path,
    *,
    force: bool = False,
    log: bool = True,
) -> dict[str, Any]:
    ready, missing = component_ready(comp_spec, dest_dir)
    if ready and not force:
        if log:
            print(f"[ok] {comp_id} đã sẵn sàng tại {dest_dir}")
        return {"id": comp_id, "ok": True, "skipped": True, "dest_dir": str(dest_dir), "missing": []}

    dest_dir.mkdir(parents=True, exist_ok=True)
    installed_wheels: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix=f"nzm_{comp_id}_") as td:
        for w in comp_spec.get("wheels") or []:
            w_markers = list(w.get("verify_markers") or [])
            if not force and w_markers and all((dest_dir / m).is_file() for m in w_markers):
                if log:
                    print(f"[ok] {w['name']}=={w['version']} đã có đủ marker")
                installed_wheels.append({
                    "name": w["name"],
                    "version": w["version"],
                    "filename": w["filename"],
                    "sha256": w["sha256"],
                    "skipped": True,
                })
                continue
            whl_path = Path(td) / w["filename"]
            if log:
                print(f"[download] {w['name']}=={w['version']} ({w['filename']})...")
            _download_file(w["url"], whl_path, expected_sha256=w["sha256"], label=w["filename"])
            res = extract_wheel_prefixes(
                whl_path,
                dest_dir,
                list(w.get("extract_prefixes") or []),
                expected_sha256=w["sha256"],
            )
            if log:
                print(f"[extract] {w['filename']} -> {res['files']} file (SHA-256 OK)")
            installed_wheels.append({
                "name": w["name"],
                "version": w["version"],
                "filename": w["filename"],
                "sha256": res["sha256"],
                "files": res["files"],
                "skipped": False,
            })

    ready_after, missing_after = component_ready(comp_spec, dest_dir)
    if not ready_after:
        raise RuntimeError(f"Thiếu marker sau khi cài {comp_id}: {missing_after}")

    manifest_path = dest_dir / MANIFEST_NAME
    manifest_payload = {
        "component": comp_id,
        "python": f"{sys.version_info.major}.{sys.version_info.minor}",
        "platform": platform.platform(),
        "wheels": installed_wheels,
    }
    manifest_path.write_text(json.dumps(manifest_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "id": comp_id,
        "ok": True,
        "skipped": False,
        "dest_dir": str(dest_dir),
        "wheels": installed_wheels,
        "missing": [],
    }


def _hf_list_files(repo_id: str) -> list[dict[str, Any]]:
    api_url = f"https://huggingface.co/api/models/{repo_id}/tree/main?recursive=true"
    req = urllib.request.Request(api_url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not isinstance(data, list):
        raise RuntimeError(f"Phản hồi HF không hợp lệ cho {repo_id}")
    return [item for item in data if isinstance(item, dict) and item.get("type") == "file"]


def download_tts_models(
    models_dir: Path,
    *,
    variant: str = "all",
    force: bool = False,
    log: bool = True,
) -> dict[str, Any]:
    """Tải snapshot VieNeu-TTS ONNX từ Hugging Face về `<models_dir>/tts/{v3-nano,v3-turbo,moss-onnx}`."""
    keys = ["nano", "turbo"] if variant == "all" else [variant]
    tts_root = models_dir / "tts"
    tts_root.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    allowed_ext = (".onnx", ".onnx_data", ".npz", ".json", ".txt")

    for k in keys:
        for subdir, repo_id, _prefix in TTS_HF_REPOS[k]:
            out_dir = tts_root / subdir
            out_dir.mkdir(parents=True, exist_ok=True)
            entries = _hf_list_files(repo_id)
            files_done = 0
            for ent in entries:
                rel = str(ent.get("path") or "").replace("\\", "/")
                if not rel or not rel.lower().endswith(allowed_ext):
                    continue
                target = _validate_zip_member(rel, out_dir.resolve())
                if target.is_file() and target.stat().st_size > 0 and not force:
                    continue
                enc_rel = urllib.parse.quote(rel, safe="/")
                url = f"https://huggingface.co/{repo_id}/resolve/main/{enc_rel}"
                if log:
                    print(f"[hf] {repo_id}/{rel}...")
                _download_file(url, target, label=f"{repo_id}/{rel}")
                files_done += 1
            results.append({"repo": repo_id, "dir": str(out_dir), "downloaded_files": files_done})
    return {"ok": True, "variant": variant, "repos": results}


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="Cài đặt runtime AI không-CUDA dùng chung cho nZ_Media")
    ap.add_argument("--component", choices=("all", "ort_dml", "tts_deps"), default="all")
    ap.add_argument("--packs-file", type=Path, default=DEFAULT_PACKS_FILE)
    ap.add_argument("--ort-dml-dir", type=Path, default=ROOT_DIR / "shared" / "ort_dml")
    ap.add_argument("--tts-deps-dir", type=Path, default=ROOT_DIR / "shared" / "tts_deps")
    ap.add_argument("--models-dir", type=Path, default=ROOT_DIR / "models")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--download-tts-models", action="store_true")
    ap.add_argument("--tts-variant", choices=("all", "nano", "turbo"), default="all")
    ap.add_argument("--allow-other-python", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if not args.check and not args.allow_other_python:
        if os.name != "nt" or sys.version_info[:2] != (3, 12):
            msg = (
                f"Các wheel ghim sẵn dành cho Windows x64 + Python 3.12 "
                f"(hiện tại: {os.name}, Python {sys.version_info.major}.{sys.version_info.minor}). "
                "Dùng --allow-other-python để bỏ qua kiểm tra."
            )
            if args.json:
                print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
            else:
                print(f"[error] {msg}", file=sys.stderr)
            return 2

    spec = load_runtime_spec(args.packs_file)
    targets = {
        "ort_dml": args.ort_dml_dir,
        "tts_deps": args.tts_deps_dir,
    }
    comp_ids = ["ort_dml", "tts_deps"] if args.component == "all" else [args.component]

    if args.check:
        checks = []
        all_ok = True
        for cid in comp_ids:
            ok, missing = component_ready(spec[cid], targets[cid])
            if not ok:
                all_ok = False
            checks.append({"id": cid, "ok": ok, "dest_dir": str(targets[cid]), "missing": missing})
        if args.json:
            print(json.dumps({"ok": all_ok, "components": checks}, ensure_ascii=False, indent=2))
        else:
            for c in checks:
                mark = "✓" if c["ok"] else "✗"
                tail = "" if c["ok"] else f" (thiếu: {', '.join(c['missing'])})"
                print(f"  {mark} {c['id']:<10} {c['dest_dir']}{tail}")
        return 0 if all_ok else 1

    log = not args.json
    comp_results = []
    for cid in comp_ids:
        comp_results.append(install_component(cid, spec[cid], targets[cid], force=args.force, log=log))

    tts_result = None
    if args.download_tts_models:
        tts_result = download_tts_models(args.models_dir, variant=args.tts_variant, force=args.force, log=log)

    payload: dict[str, Any] = {"ok": True, "components": comp_results}
    if tts_result is not None:
        payload["tts_models"] = tts_result

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print("\nHoàn tất kiểm tra/cài đặt runtime AI dùng chung (0% PyTorch, 0% CUDA).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
