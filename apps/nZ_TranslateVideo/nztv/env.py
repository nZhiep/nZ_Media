"""Tìm gốc nZ Media, Python dùng chung (.venv) và các app đối tác (CaptionVideo, VN Speker, VisionAI)."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional

# app_id -> tên thư mục mã nguồn
PARTNERS = {"caption_video": "nZ_CaptionVideo", "vi_tts": "nZ_vi_tts", "vision_ai": "nZ_VisionAI"}


def _fallback_roots() -> list[Path]:
    return [Path(p) for p in os.environ.get("NZ_FALLBACK_ROOTS", "").split(os.pathsep) if p.strip()]


def system_roots() -> list[Path]:
    """Các gốc nZ Media khả dĩ (không trùng): NZ_MEDIA_ROOT -> thư mục cha chứa apps/shared/manager -> NZ_FALLBACK_ROOTS."""
    cands: list[Path] = []
    for var in ("NZ_MEDIA_ROOT", "NZ_SYSTEM_ROOT"):
        e = os.environ.get(var, "").strip()
        if e:
            cands.append(Path(e))
    here = Path(__file__).resolve()
    for p in here.parents:
        if any((p / d).is_dir() for d in ("apps", "shared", "manager", "manifests")):
            cands.append(p)
    cands += _fallback_roots()
    seen: set[str] = set()
    out: list[Path] = []
    for c in cands:
        try:
            k = str(c.resolve()).lower()
        except OSError:
            continue
        if k not in seen and c.is_dir():
            seen.add(k)
            out.append(c.resolve())
    return out


def ort_dml_install_dir() -> Optional[Path]:
    """Nơi đặt gói onnxruntime-directml: `NZM_ORT_DML_DIR` hoặc `<nZ_Media>/shared/ort_dml`."""
    env_d = os.environ.get("NZM_ORT_DML_DIR", "").strip()
    if env_d:
        return Path(env_d)
    for r in system_roots():
        cand = r / "shared" / "ort_dml"
        if cand.is_dir():
            return cand
    roots = system_roots()
    return (roots[0] / "shared" / "ort_dml") if roots else None


def ort_dml_dir() -> Optional[Path]:
    """Thư mục gói onnxruntime-directml nếu đã cài (có `onnxruntime/`), ngược lại None."""
    d = ort_dml_install_dir()
    return d if d is not None and (d / "onnxruntime").is_dir() else None


def shared_python() -> Optional[Path]:
    """python.exe của môi trường nZ Media (`.venv` ưu tiên, sau đó `shared/py312`)."""
    for r in system_roots():
        for rel in (Path(".venv") / "Scripts" / "python.exe", Path("shared") / "py312" / "Scripts" / "python.exe"):
            p = r / rel
            if p.is_file():
                return p
    return Path(sys.executable) if sys.executable else None


_PY_CACHE: dict[tuple, Optional[Path]] = {}


def python_with(*modules: str) -> Optional[Path]:
    """Python đầu tiên trong nZ Media import được đủ các module yêu cầu."""
    import subprocess

    key = tuple(modules)
    if key in _PY_CACHE:
        return _PY_CACHE[key]
    found: Optional[Path] = None
    cands: list[Path] = []
    for r in system_roots():
        for rel in (Path(".venv") / "Scripts" / "python.exe", Path("shared") / "py312" / "Scripts" / "python.exe"):
            p = r / rel
            if p.is_file():
                cands.append(p)
    if sys.executable:
        cands.append(Path(sys.executable))
    for py in cands:
        if not modules:
            found = py
            break
        code = "import importlib,sys\nfor m in sys.argv[1:]: importlib.import_module(m)"
        try:
            ok = subprocess.run([str(py), "-c", code, *modules], capture_output=True, timeout=60,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0
        except Exception:
            ok = False
        if ok:
            found = py
            break
    _PY_CACHE[key] = found
    return found


_KEYS = {"caption_video": ("captionvideo", "caption_video"), "vi_tts": ("vi_tts", "vitts", "vnspeker"),
         "vision_ai": ("visionai", "vision_ai")}


def _norm(name: str) -> str:
    return name.lower().replace("-", "").replace(" ", "")


_PROBE = {"caption_video": "nzcap", "vi_tts": "tts_engine.py", "vision_ai": "nzvision/__init__.py"}
SOURCE_SUBDIRS = ("apps", "shared_code", "sources", "mcp_skills")


def _is_app_dir(d: Path, app_id: str) -> bool:
    return d.is_dir() and (d / _PROBE[app_id]).exists()


def _find_in(base: Path, app_id: str) -> Optional[Path]:
    """Tìm thư mục app trong `base`: đúng tên trước, rồi so khớp lỏng; chỉ nhận thư mục có mã thật bên trong."""
    exact = base / PARTNERS[app_id]
    if _is_app_dir(exact, app_id):
        return exact
    try:
        kids = [k for k in base.iterdir() if k.is_dir()]
    except OSError:
        return None
    keys = {_norm(k) for k in _KEYS[app_id]}
    for k in kids:
        n = _norm(k.name).lstrip("n").lstrip("z").lstrip("_")
        if (_norm(k.name) in keys or n in keys) and _is_app_dir(k, app_id):
            return k
    return None


def partner_dir(app_id: str) -> Optional[Path]:
    """Thư mục app đối tác: bản đã cài (apps/<id>), mã nguồn (sources/...), hoặc thư mục anh em của chính app này."""
    here = Path(__file__).resolve().parents[1]          # thư mục nZ_TranslateVideo
    for r in system_roots():
        cand = r / "apps" / app_id
        if _is_app_dir(cand, app_id):
            return cand
        for sub in SOURCE_SUBDIRS:
            found = _find_in(r / sub, app_id)
            if found:
                return found
    return _find_in(here.parent, app_id)                # cùng thư mục cha (vd sources/ hoặc apps/)


def prepare_vision() -> Path:
    """Tìm thư mục app VisionAI và (nếu cần) chỉ cho nó thư mục chứa model Qwen3-VL đã tải. Trả về thư mục app."""
    d = require_partner("vision_ai")
    if not os.environ.get("NZ_AI_MODELS_DIR"):
        for r in system_roots():
            for cand in (r / "models" / "vision_ai", r / "shared" / "ai_models"):
                if (cand / "qwen3-vl-4b").is_dir() and any((cand / "qwen3-vl-4b").glob("*.gguf")):
                    os.environ["NZ_AI_MODELS_DIR"] = str(cand)
                    break
            if os.environ.get("NZ_AI_MODELS_DIR"):
                break
    return d


def _dir_state(p: Path) -> str:
    """'dir' = có và đọc được; 'missing' = chưa có; 'blocked' = Windows không cho đi qua (junction WinError 448...)."""
    try:
        return "dir" if p.is_dir() else "missing"
    except OSError:
        return "blocked"


def _has_voices(p: Path) -> bool:
    try:
        return (p / "custom_voices.json").is_file()
    except OSError:
        return False


def _junction_target(p: Path) -> Optional[Path]:
    """Đích thật của junction/symlink (đọc chính liên kết, không đi xuyên qua nó). None nếu không đọc được."""
    try:
        t = os.readlink(str(p))
    except (OSError, ValueError):
        return None
    t = t[4:] if t.startswith("\\\\?\\") else t
    return Path(t)


def tts_data_dirs(vi_dir: Path) -> list[Path]:
    """Các thư mục dữ liệu ĐỌC ĐƯỢC có thể chứa giọng tùy chỉnh/clone của VN Speker, theo thứ tự ưu tiên.

    Bản cài lưu giọng ở apps/vi_tts/data (thường là junction sang data/vi_tts/data), %APPDATA%\\nZ VN Speker hoặc cạnh mã nguồn.
    Đường nào Windows không cho đi qua (junction 'untrusted mount point', WinError 448) thì bỏ qua và dùng đích thật của nó."""
    cands: list[Path] = []
    explicit = os.environ.get("NZTV_TTS_DATA", "").strip()
    if explicit:
        cands.append(Path(explicit))
    cands.append(Path(vi_dir) / "data")
    for r in system_roots():
        cands += [r / "apps" / "vi_tts" / "data", r / "data" / "vi_tts" / "data", r / "data" / "vi_tts"]
    appdata = os.environ.get("APPDATA")
    if appdata:
        cands += [Path(appdata) / "nZ VN Speker" / "data", Path(appdata) / "nZ VN Speker"]
    out: list[Path] = []
    seen: set[str] = set()

    def add(c: Path, always: bool = False) -> None:
        key = str(c).lower().rstrip("\\/")
        if key in seen:
            return
        seen.add(key)
        st = _dir_state(c)
        if st == "dir":
            if always or _has_voices(c):
                out.append(c)
        elif st == "missing":
            if always:                          # thư mục mặc định chưa có: engine tự tạo khi cần
                out.append(c)
        else:
            tgt = _junction_target(c)           # bị chặn: bỏ đường này, thử đích thật của liên kết
            if tgt is not None and str(tgt).lower().rstrip("\\/") not in seen:
                add(tgt, always)

    for i, c in enumerate(cands):
        add(c, always=(i == 0 or c == Path(vi_dir) / "data"))
    return out


FRIENDLY = {"caption_video": "nZ CaptionVideo (nhận dạng giọng nói)", "vi_tts": "nZ VN Speker (giọng đọc)",
            "vision_ai": "nZ VisionAI (Qwen3-VL — dịch & mô tả cảnh)"}


def require_partner(app_id: str) -> Path:
    d = partner_dir(app_id)
    if not d:
        roots = system_roots()
        where = "\n".join(f"  • {r}" for r in roots) if roots else "  (không tìm thấy thư mục nZ Media nào)"
        raise RuntimeError(
            f"Không tìm thấy {FRIENDLY.get(app_id, app_id)} ('{app_id}') trên máy này.\n\n"
            f"Đã tìm trong:\n{where}\n\n"
            "Cách xử lý:\n"
            "  1. Đặt biến môi trường NZ_MEDIA_ROOT trỏ tới thư mục gốc nZ_Media.\n"
            "  2. Chạy `nztv info` để xem thành phần nào đang thiếu.")
    return d


def require_python(*modules: str) -> Path:
    p = python_with(*modules)
    if not p:
        need = f" có các thư viện: {', '.join(modules)}" if modules else ""
        raise RuntimeError(f"Không tìm thấy Python của nZ Media{need}. "
                           "Hãy chạy `setup_env.ps1 -Mode nzm` ở thư mục gốc nZ_Media.")
    return p
