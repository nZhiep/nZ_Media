"""Cầu nối bàn giao dữ liệu liền mạch giữa các ứng dụng trong hệ sinh thái nZ Media (nZ Handoff).

Chuỗi chuẩn:
  nZ SQL 2 (Kịch bản/Chương)
    → nZ VN Speker (vi_tts: tạo giọng đọc .mp3 + lưu kịch bản .txt)
    → nZ ComicVideoEditor (comic_video_editor: tự nạp audio + kịch bản, thả ảnh → xuất .mp4)
    → nZ CaptionVideo (caption_video: tự nạp .mp4 → tạo & lồng phụ đề)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

APP_META: dict[str, dict[str, Any]] = {
    "vi_tts": {
        "name": "nZ VN Speker",
        "source_dir": "nZ_vi_tts",
        "entry": "app.py",
        "env": {"DOCVIET_IN_VENV": "1"},
    },
    "comic_video_editor": {
        "name": "nZ ComicVideoEditor",
        "source_dir": "nZ_ComicVideoEditor",
        "entry": "app.py",
        "env": {"NZCOMIC_IN_NZSYSTEM": "1"},
    },
    "caption_video": {
        "name": "nZ CaptionVideo",
        "source_dir": "nZ_CaptionVideo",
        "entry": "app.py",
        "env": {},
    },
    "sql2ai": {
        "name": "nZ SQL 2",
        "source_dir": "nZ_SQL2AI",
        "module": "nzsql2.gui",
        "env": {},
    },
    "translate_video": {
        "name": "nZ TranslateVideo",
        "source_dir": "nZ_TranslateVideo",
        "entry": "app.py",
        "env": {},
    },
    "video_downloader": {
        "name": "nZ VideoDownloader",
        "source_dir": "nZ_VideoDownloader",
        "entry": "app.py",
        "env": {},
    },
}


def _fallback_roots() -> list[Path]:
    """Các gốc dự phòng từ biến môi trường NZ_FALLBACK_ROOTS (không hardcode ổ đĩa)."""
    return [Path(p) for p in os.environ.get("NZ_FALLBACK_ROOTS", "").split(os.pathsep) if p.strip()]


def detect_system_root() -> Path:
    for var in ("NZ_MEDIA_ROOT", "NZ_SYSTEM_ROOT"):
        env_r = os.environ.get(var, "").strip()
        if env_r and Path(env_r).is_dir():
            return Path(env_r).resolve()
    here = Path(__file__).resolve()
    for p in here.parents:
        if (p / "apps").is_dir() and any((p / d).is_dir() for d in ("shared", "manifests", "manager")):
            return p
    for fb in _fallback_roots():
        if fb.is_dir():
            return fb
    return here.parent


def handoff_dir() -> Path:
    root = detect_system_root()
    cand = root / "data" / "_system" / "handoff"
    try:
        cand.mkdir(parents=True, exist_ok=True)
        return cand
    except OSError:
        fb = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "nZ_Media" / "handoff"
        fb.mkdir(parents=True, exist_ok=True)
        return fb


def _cleanup_old_handoffs(folder: Path, max_age_sec: float = 86400.0) -> None:
    now = time.time()
    try:
        for f in folder.glob("handoff_*.json"):
            if now - f.stat().st_mtime > max_age_sec:
                f.unlink(missing_ok=True)
    except OSError:
        pass


def write_handoff(target_app_id: str, payload: dict[str, Any]) -> Path:
    folder = handoff_dir()
    _cleanup_old_handoffs(folder)
    ts = int(time.time() * 1000)
    out = folder / f"handoff_{target_app_id}_{ts}.json"
    data = {"target": target_app_id, "created_at": time.strftime("%Y-%m-%d %H:%M:%S"), **payload}
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, out)
    return out


def read_handoff(path: str | Path) -> dict[str, Any]:
    try:
        p = Path(path)
        if p.is_file():
            raw = json.loads(p.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                return raw
    except Exception:
        pass
    return {}


def parse_handoff_from_argv(argv: list[str] | None = None) -> dict[str, Any]:
    """Đọc dữ liệu bàn giao từ `--handoff <file.json>` và/hoặc các cờ CLI (`--audio`, `--script`, `--video`, `--text-file`)."""
    args = list(argv if argv is not None else sys.argv[1:])
    result: dict[str, Any] = {}
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--handoff" and i + 1 < len(args):
            result.update(read_handoff(args[i + 1]))
            i += 2
        elif tok == "--audio" and i + 1 < len(args):
            result["audio_path"] = args[i + 1]
            i += 2
        elif tok == "--script" and i + 1 < len(args):
            result["script_path"] = args[i + 1]
            i += 2
        elif tok == "--video" and i + 1 < len(args):
            result["video_path"] = args[i + 1]
            i += 2
        elif tok == "--text-file" and i + 1 < len(args):
            result["text_file"] = args[i + 1]
            i += 2
        elif tok == "--images" and i + 1 < len(args):
            result["image_dir"] = args[i + 1]
            i += 2
        elif tok == "--project" and i + 1 < len(args):
            result["project_path"] = args[i + 1]
            i += 2
        else:
            i += 1
    return result


def locate_app(target_app_id: str) -> tuple[Optional[Path], Optional[Path]]:
    """Trả về (thư_mục_app, thư_mục_gốc_nZ_Media) của ứng dụng đích."""
    meta = APP_META.get(target_app_id)
    if not meta:
        return None, None
    src_name = meta["source_dir"]
    cur_root = detect_system_root()
    search_roots = [cur_root]
    for fb in _fallback_roots():
        if fb.is_dir() and fb.resolve() not in [r.resolve() for r in search_roots]:
            search_roots.append(fb)

    for root in search_roots:
        for cand in (root / "apps" / src_name, root / "apps" / target_app_id, root / "sources" / src_name):
            if cand.is_dir():
                return cand, root
    return None, None


def _pick_pythonw(app_dir: Path, sys_root: Path) -> str:
    candidates = [
        sys_root / ".venv" / "Scripts" / "pythonw.exe",
        sys_root / ".venv" / "Scripts" / "python.exe",
        sys_root / "shared" / "py312" / "Scripts" / "pythonw.exe",
        sys_root / "shared" / "py312" / "Scripts" / "python.exe",
        app_dir / ".venv" / "Scripts" / "pythonw.exe",
        app_dir / ".venv" / "Scripts" / "python.exe",
    ]
    cur = Path(sys.executable)
    pyw = cur.with_name("pythonw.exe")
    if pyw.is_file():
        candidates.append(pyw)
    candidates.append(cur)
    for c in candidates:
        if c.is_file():
            return str(c)
    return sys.executable


def is_app_available(target_app_id: str) -> bool:
    app_dir, _ = locate_app(target_app_id)
    return app_dir is not None


def launch_handoff(target_app_id: str, payload: dict[str, Any]) -> tuple[bool, str]:
    """Ghi gói bàn giao JSON và khởi chạy ứng dụng đích ở chế độ cửa sổ sạch (không hiện màn hình đen)."""
    meta = APP_META.get(target_app_id)
    if not meta:
        return False, f"Không nhận diện được ứng dụng đích: {target_app_id}"

    app_dir, sys_root = locate_app(target_app_id)
    if app_dir is None or sys_root is None:
        return False, f"Chưa tìm thấy {meta['name']}. Hãy cài đặt {meta['name']} trong nZ Media System trước."

    handoff_file = write_handoff(target_app_id, payload)
    py_exe = _pick_pythonw(app_dir, sys_root)

    env = os.environ.copy()
    env["NZ_MEDIA_ROOT"] = str(sys_root)
    env["NZ_SYSTEM_ROOT"] = str(sys_root)
    env.setdefault("PYTHONUTF8", "1")
    for k, v in (meta.get("env") or {}).items():
        env[k] = v

    if meta.get("module"):
        env["PYTHONPATH"] = str(app_dir) + os.pathsep + env.get("PYTHONPATH", "")
        cmd = [py_exe, "-m", str(meta["module"]), "--handoff", str(handoff_file)]
    else:
        entry = app_dir / str(meta["entry"])
        if not entry.is_file():
            return False, f"Thiếu tệp khởi chạy {entry}"
        cmd = [py_exe, str(entry), "--handoff", str(handoff_file)]

    try:
        subprocess.Popen(
            cmd,
            cwd=str(app_dir),
            env=env,
            creationflags=(_NO_WINDOW | _DETACHED) if os.name == "nt" else 0,
            close_fds=True,
        )
    except Exception as exc:
        return False, f"Không mở được {meta['name']}: {exc}"

    return True, f"Đã chuyển dữ liệu sang {meta['name']}!"
