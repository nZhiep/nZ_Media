"""Tự động dùng .venv nội bộ (Python 3.12) và kiểm tra thư viện TTS local.

Dùng: `import deps; deps.reexec_venv(); deps.ensure()` ở đầu chương trình.
Mọi thông báo ghi ra stderr vì stdout của MCP server là kênh giao thức.
"""
import importlib, importlib.util, os, subprocess, sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):          # console Windows mặc định không in được tiếng Việt
    try: _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception: pass

HERE = Path(__file__).parent
MEDIA_ROOT = HERE.resolve().parents[1]
VENV_DIR = HERE / ".venv"

# tên module khi import -> tên gói trên PyPI (100% local, không dùng edge-tts)
CORE_ZERO_CUDA = {
    "lameenc": "lameenc",
    "librosa": "librosa",
    "scipy": "scipy",
    "soundfile": "soundfile",
}
CORE = {
    "vieneu": "vieneu",
    **CORE_ZERO_CUDA,
}
MCP = {"mcp": "mcp"}


def _zero_cuda_active() -> bool:
    try:
        import nzm_tts  # noqa: PLC0415
        return bool(nzm_tts.active())
    except Exception:
        return False


def venv_python(windowed: bool = False) -> Path | None:
    exe = "pythonw.exe" if windowed else "python.exe"
    cands: list[Path] = []
    if _zero_cuda_active():
        cands.extend([
            MEDIA_ROOT / ".venv" / "Scripts" / exe,
            MEDIA_ROOT / ".venv" / "Scripts" / "python.exe",
            MEDIA_ROOT / "shared" / "py312" / "Scripts" / exe,
            MEDIA_ROOT / "shared" / "py312" / "Scripts" / "python.exe",
        ])
    cands.extend([
        VENV_DIR / "Scripts" / exe,
        VENV_DIR / "Scripts" / "python.exe",
    ])
    for p in cands:
        if p.exists():
            return p
    return None


def reexec_venv(windowed: bool = False):
    """Nếu đang chạy bằng Python hệ thống mà có .venv cục bộ → tự chuyển sang .venv."""
    if getattr(sys, "frozen", False):
        return
    if os.environ.get("DOCVIET_IN_VENV") == "1":
        return
    vp = venv_python(windowed=windowed)
    if vp is None:
        return
    try:
        if Path(sys.executable).resolve() == vp.resolve():
            return
        if Path(sys.prefix).resolve() == VENV_DIR.resolve():
            return
    except Exception:
        pass
    env = os.environ.copy()
    env["DOCVIET_IN_VENV"] = "1"
    # Với pythonw (không console) không chờ stdout; với CLI bình thường giữ stdin/stdout/stderr nguyên vẹn
    if windowed:
        subprocess.Popen([str(vp), *sys.argv], env=env, cwd=os.getcwd())
        sys.exit(0)
    r = subprocess.run([str(vp), *sys.argv], env=env)
    sys.exit(r.returncode)


def missing(mods):
    return [pkg for mod, pkg in mods.items() if importlib.util.find_spec(mod) is None]


def ensure(mods=None, quiet=False):
    if getattr(sys, "frozen", False):
        return
    mods = mods or (CORE_ZERO_CUDA if _zero_cuda_active() else CORE)
    need = missing(mods)
    if not need:
        return
    print(f"[Đọc Việt] Thiếu thư viện: {', '.join(need)} — đang tự cài...", file=sys.stderr, flush=True)
    cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", *(["-q"] if quiet else []), *need]
    try:
        subprocess.run(cmd, stdout=sys.stderr, stderr=sys.stderr, check=False)
    except OSError as e:
        print(f"[Đọc Việt] Không chạy được pip: {e}", file=sys.stderr)
    importlib.invalidate_caches()
    still = missing(mods)
    if still:
        raise SystemExit(
            f"[Đọc Việt] Chưa cài được: {', '.join(still)}.\n"
            f"Hãy chạy install.bat hoặc dùng .venv Python 3.12 tại {VENV_DIR}")
    print("[Đọc Việt] Đã cài xong thư viện còn thiếu.", file=sys.stderr, flush=True)


if __name__ == "__main__":
    reexec_venv()
    ensure({**CORE, **(MCP if "mcp" in sys.argv[1:] else {})})
    print("Đủ thư viện (100% local).")
