"""Đóng gói nZ_CaptionVideo thành bản chạy độc lập (PyInstaller) & file cài đặt Windows (Inno Setup 6).

Chạy:
  packaging\\build.bat
  python packaging\\build.py              # đóng gói exe + tạo file Setup.exe
  python packaging\\build.py --exe-only   # chỉ tạo dist\\nZ_CaptionVideo\\
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def read_version() -> str:
    cfg = (ROOT / "nzcap" / "config.py").read_text(encoding="utf-8")
    m = re.search(r'APP_VERSION\s*=\s*["\']([^"\']+)["\']', cfg)
    return m.group(1) if m else "1.0.0"


def find_python() -> str:
    """Ưu tiên dùng .venv của app hoặc shared/py312 của nZ System (có sẵn PySide6 & gói AI)."""
    candidates = [
        ROOT / ".venv" / "Scripts" / "python.exe",
        ROOT.parent.parent / "shared" / "py312" / "Scripts" / "python.exe",
        Path(sys.executable),
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    return sys.executable


def find_iscc() -> str | None:
    cands = [
        shutil.which("ISCC"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Inno Setup 6", "ISCC.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Inno Setup 6", "ISCC.exe"),
        os.path.join(os.environ.get("ProgramFiles", ""), "Inno Setup 6", "ISCC.exe"),
    ]
    for c in cands:
        if c and os.path.exists(c):
            return c
    return None


def run(cmd: list[str], cwd: Path = ROOT) -> None:
    print(">", " ".join(f'"{c}"' if " " in str(c) else str(c) for c in cmd), flush=True)
    subprocess.run(cmd, cwd=str(cwd), check=True)


def ensure_pyinstaller(py: str) -> None:
    r = subprocess.run([py, "-c", "import PyInstaller"], capture_output=True)
    if r.returncode == 0:
        return
    uv = shutil.which("uv")
    if uv:
        run([uv, "pip", "install", "--python", py, "pyinstaller"])
    else:
        run([py, "-m", "pip", "install", "--disable-pip-version-check", "pyinstaller"])


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Đóng gói nZ_CaptionVideo")
    ap.add_argument("--exe-only", action="store_true", help="Chỉ đóng gói PyInstaller, không chạy Inno Setup")
    args = ap.parse_args(argv)

    ver = read_version()
    py = find_python()
    print(f"=== Đóng gói nZ_CaptionVideo v{ver} (Python: {py}) ===", flush=True)
    ensure_pyinstaller(py)

    dist_dir = ROOT / "dist"
    work_dir = ROOT / "build" / "pyi"
    shutil.rmtree(dist_dir / "nZ_CaptionVideo", ignore_errors=True)

    run(
        [
            py,
            "-m",
            "PyInstaller",
            str(HERE / "nZ_CaptionVideo.spec"),
            "--noconfirm",
            "--clean",
            "--distpath",
            str(dist_dir),
            "--workpath",
            str(work_dir),
        ]
    )

    exe_path = dist_dir / "nZ_CaptionVideo" / "nZ_CaptionVideo.exe"
    if not exe_path.exists():
        raise RuntimeError(f"Không thấy file sau đóng gói: {exe_path}")
    print(f"✓ Đã đóng gói bản chạy độc lập: {exe_path}", flush=True)

    if args.exe_only:
        return 0

    iscc = find_iscc()
    if not iscc:
        raise RuntimeError("Chưa cài Inno Setup 6 (winget install JRSoftware.InnoSetup)")
    (ROOT / "release").mkdir(parents=True, exist_ok=True)
    run([iscc, "/Q", f"/DAppVersion={ver}", str(HERE / "installer.iss")])
    out = ROOT / "release" / f"nZ_CaptionVideo-{ver}-Setup.exe"
    if out.exists():
        print(f"✓ Xong bộ cài: {out} ({out.stat().st_size / 1e6:.1f} MB)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
