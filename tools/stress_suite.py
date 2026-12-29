#!/usr/bin/env python3
"""Bộ kiểm thử tải & phục hồi sự cố R2 cho nZ Media (chạy bằng stdlib + công cụ nội bộ).

Sử dụng:
    python tools/stress_suite.py --scenario all --mode quick
    python tools/stress_suite.py --scenario crash_recovery --mode quick --out-json report.json --out-md report.md
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Đảm bảo stdout/stderr UTF-8 trên Windows
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

REPO_ROOT = Path(__file__).resolve().parents[1]
SHARED_CODE = REPO_ROOT / "shared_code"
if str(SHARED_CODE) not in sys.path:
    sys.path.insert(0, str(SHARED_CODE))

NZM_EXE = REPO_ROOT / "dist" / "nzm.exe"
TTS_DML = REPO_ROOT / "tools" / "tts_dml.py"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

SCENARIOS: tuple[str, ...] = (
    "video_1080p",
    "video_4k",
    "tts_batch",
    "render_loop",
    "concurrent_apps",
    "crash_recovery",
)


@dataclass
class ScenarioResult:
    name: str
    ok: bool
    elapsed_ms: int
    peak_rss_mb: float
    details: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


# ── Tiện ích hệ thống (100% stdlib) ───────────────────────────────────────────
def _win_memory_counters() -> tuple[float, float] | None:
    """Trả về (working_set_mb, peak_working_set_mb) trên Windows qua K32GetProcessMemoryInfo."""
    if os.name != "nt":
        return None
    from ctypes import wintypes

    class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    counters = _PROCESS_MEMORY_COUNTERS()
    counters.cb = ctypes.sizeof(counters)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    fn = getattr(kernel32, "K32GetProcessMemoryInfo", None)
    if fn is None:
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        fn = psapi.GetProcessMemoryInfo
    fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
    fn.restype = wintypes.BOOL
    handle = kernel32.GetCurrentProcess()
    if fn(handle, ctypes.byref(counters), counters.cb):
        return (
            round(counters.WorkingSetSize / (1024 * 1024), 2),
            round(counters.PeakWorkingSetSize / (1024 * 1024), 2),
        )
    return None


def get_process_rss_mb() -> float:
    """Lấy RSS hiện tại (MB) của tiến trình hiện tại."""
    win = _win_memory_counters()
    if win is not None:
        return win[0]
    try:
        import resource

        usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(usage / 1024.0, 2) if sys.platform != "darwin" else round(usage / (1024 * 1024), 2)
    except Exception:
        return 0.0


def get_peak_rss_mb() -> float:
    """Lấy đỉnh RSS (MB) của tiến trình hiện tại."""
    win = _win_memory_counters()
    if win is not None:
        return win[1]
    return get_process_rss_mb()


def _get_ram_info_mb() -> tuple[float, float]:
    if os.name == "nt":
        class _MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = _MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(stat)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return (
                round(stat.ullTotalPhys / (1024 * 1024), 1),
                round(stat.ullAvailPhys / (1024 * 1024), 1),
            )
    return 0.0, 0.0


def _get_git_commit() -> str:
    try:
        r = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=_NO_WINDOW,
        )
        if r.returncode == 0:
            return r.stdout.strip()
    except Exception:
        pass
    return "unknown"


def _get_gpu_info() -> dict[str, Any]:
    if not NZM_EXE.is_file():
        return {"name": "unavailable", "reason": f"missing {NZM_EXE.name}"}
    try:
        r = subprocess.run(
            [str(NZM_EXE), "gpu-info", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=_NO_WINDOW,
        )
        if r.returncode == 0 and r.stdout.strip():
            data = json.loads(r.stdout)
            gpu = data.get("gpu") or {}
            adapters = gpu.get("adapters") or []
            rec_idx = gpu.get("recommended_adapter", 0)
            chosen = next((a for a in adapters if a.get("index") == rec_idx), adapters[0] if adapters else {})
            return {
                "name": chosen.get("name", "unknown"),
                "dedicated_vram_mb": chosen.get("dedicated_vram_mb", 0),
                "hw_h264_encoders": chosen.get("hw_h264_encoders") or [],
            }
    except Exception as exc:
        return {"name": "error", "error": str(exc)}
    return {"name": "unknown"}


def collect_system_metadata() -> dict[str, Any]:
    total_mb, avail_mb = _get_ram_info_mb()
    return {
        "os": platform.platform(),
        "python": platform.python_version(),
        "cpu": platform.processor() or platform.machine(),
        "cpu_cores": os.cpu_count() or 1,
        "ram_total_mb": total_mb,
        "ram_avail_mb": avail_mb,
        "gpu": _get_gpu_info(),
    }


def _find_ffmpeg() -> str | None:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg  # type: ignore[import-not-found]

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _write_synthetic_png(path: Path, width: int = 320, height: int = 180, rgb: tuple[int, int, int] = (48, 128, 220)) -> Path:
    """Tạo PNG RGB hợp lệ bằng thuần stdlib (`zlib` + `struct`)."""
    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    row = b"\x00" + bytes(rgb) * width
    raw = row * height
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, level=1)) + _chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)
    return path


def _parse_duration_s(ffmpeg_stderr: str) -> float | None:
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", ffmpeg_stderr)
    if not m:
        return None
    h, mi, s = int(m.group(1)), int(m.group(2)), float(m.group(3))
    return h * 3600 + mi * 60 + s


def _is_valid_mp4(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size < 128:
        return False
    with open(path, "rb") as fh:
        head = fh.read(16)
    return b"ftyp" in head


# ── 6 Kịch bản stress ─────────────────────────────────────────────────────────
def run_video_1080p(work_dir: Path, mode: str) -> ScenarioResult:
    t0 = time.perf_counter()
    warnings: list[str] = []
    ffmpeg = _find_ffmpeg()
    if not ffmpeg:
        return ScenarioResult(
            name="video_1080p",
            ok=False,
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
            peak_rss_mb=get_peak_rss_mb(),
            details={"error": "Không tìm thấy ffmpeg hoặc imageio_ffmpeg"},
        )

    duration_s = 3 if mode == "quick" else 3600
    out_mp4 = work_dir / "synth_1080p30.mp4"
    enc_cmd = [
        ffmpeg, "-y", "-hide_banner",
        "-f", "lavfi", "-i", f"testsrc2=size=1920x1080:rate=30:duration={duration_s}",
        "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={duration_s}",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        "-shortest",
        str(out_mp4),
    ]
    r_enc = subprocess.run(
        enc_cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=max(60, duration_s * 4),
        creationflags=_NO_WINDOW,
    )
    if r_enc.returncode != 0 or not _is_valid_mp4(out_mp4):
        return ScenarioResult(
            name="video_1080p",
            ok=False,
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
            peak_rss_mb=get_peak_rss_mb(),
            details={"error": "Encode thất bại", "stderr_tail": (r_enc.stderr or "")[-600:]},
        )

    dec_cmd = [ffmpeg, "-hide_banner", "-i", str(out_mp4), "-f", "null", "-"]
    r_dec = subprocess.run(
        dec_cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=max(60, duration_s * 4),
        creationflags=_NO_WINDOW,
    )
    measured_dur = _parse_duration_s(r_dec.stderr or "")
    has_video = "Video:" in (r_dec.stderr or "")
    has_audio = "Audio:" in (r_dec.stderr or "")
    dur_delta = abs((measured_dur or 0.0) - duration_s) if measured_dur is not None else None
    if dur_delta is not None and dur_delta > 0.25:
        warnings.append(f"Lệch thời lượng A/V: {dur_delta:.3f}s")
    ok = r_dec.returncode == 0 and has_video and has_audio and (dur_delta is None or dur_delta <= 0.5)
    return ScenarioResult(
        name="video_1080p",
        ok=ok,
        elapsed_ms=int((time.perf_counter() - t0) * 1000),
        peak_rss_mb=get_peak_rss_mb(),
        details={
            "target_duration_s": duration_s,
            "measured_duration_s": measured_dur,
            "duration_delta_s": round(dur_delta, 3) if dur_delta is not None else None,
            "file_size_bytes": out_mp4.stat().st_size,
            "has_video": has_video,
            "has_audio": has_audio,
            "ffmpeg": ffmpeg,
        },
        warnings=warnings,
    )


def run_video_4k(work_dir: Path, mode: str) -> ScenarioResult:
    t0 = time.perf_counter()
    if not NZM_EXE.is_file():
        return ScenarioResult(
            name="video_4k",
            ok=False,
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
            peak_rss_mb=get_peak_rss_mb(),
            details={"error": f"Không tìm thấy {NZM_EXE}"},
        )
    frames = 30 if mode == "quick" else 54000
    cmd = [
        str(NZM_EXE),
        "bench", "video",
        "--scenario", "3840x2160@60-anh",
        "--frames", str(frames),
        "--backend", "auto",
        "--encode",
        "--json",
    ]
    r = subprocess.run(
        cmd,
        cwd=str(work_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120 if mode == "quick" else 3600,
        creationflags=_NO_WINDOW,
    )
    parsed: dict[str, Any] = {}
    if r.stdout.strip():
        try:
            parsed = json.loads(r.stdout)
        except json.JSONDecodeError:
            parsed = {"raw_stdout": r.stdout[-600:]}
    ok = r.returncode == 0 and bool(parsed.get("ok"))
    return ScenarioResult(
        name="video_4k",
        ok=ok,
        elapsed_ms=int((time.perf_counter() - t0) * 1000),
        peak_rss_mb=get_peak_rss_mb(),
        details={
            "scenario": "3840x2160@60-anh",
            "frames": frames,
            "returncode": r.returncode,
            "bench": parsed.get("results") or parsed,
        },
        warnings=[] if ok else [f"nzm bench thoát mã {r.returncode}: {(r.stderr or '')[-300:]}"],
    )


def run_tts_batch(work_dir: Path, mode: str) -> ScenarioResult:
    t0 = time.perf_counter()
    warnings: list[str] = []
    if not TTS_DML.is_file():
        return ScenarioResult(
            name="tts_batch",
            ok=False,
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
            peak_rss_mb=get_peak_rss_mb(),
            details={"error": f"Không tìm thấy {TTS_DML}"},
        )

    out_dir = work_dir / "tts_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    count = 3 if mode == "quick" else 1000
    base_sentences = [
        "Xin chào, đây là câu kiểm thử tổng hợp giọng đọc tiếng Việt.",
        "Hệ thống nZ Media chạy hoàn toàn cục bộ trên máy tính của bạn.",
        "Mọi tệp tạm đều phải được dọn sạch sau khi hoàn tất.",
    ]
    jobs = [
        {
            "id": f"tts_{i:04d}",
            "text": base_sentences[i % len(base_sentences)],
            "out": str(out_dir / f"line_{i:04d}.wav"),
        }
        for i in range(count)
    ]
    jobs_file = work_dir / "tts_jobs.json"
    jobs_file.write_text(json.dumps(jobs, ensure_ascii=False, indent=2), encoding="utf-8")

    rss_before = get_process_rss_mb()
    r = subprocess.run(
        [sys.executable, str(TTS_DML), "--jobs", str(jobs_file), "--voice", "mai_anh", "--mode", "auto", "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180 if mode == "quick" else 7200,
        creationflags=_NO_WINDOW,
    )
    rss_after = get_process_rss_mb()
    leaked_tmp = [p.name for p in out_dir.rglob("*") if p.is_file() and p.suffix in (".part", ".tmp")]

    parsed: dict[str, Any] = {}
    if r.stdout.strip():
        for line in reversed(r.stdout.strip().splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    parsed = json.loads(line)
                    break
                except json.JSONDecodeError:
                    continue
    ok = r.returncode == 0 and bool(parsed.get("ok")) and not leaked_tmp
    if leaked_tmp:
        warnings.append(f"Rò rỉ {len(leaked_tmp)} file .part/.tmp: {leaked_tmp[:5]}")
    if not ok and parsed.get("error"):
        warnings.append(str(parsed["error"]))
    return ScenarioResult(
        name="tts_batch",
        ok=ok,
        elapsed_ms=int((time.perf_counter() - t0) * 1000),
        peak_rss_mb=get_peak_rss_mb(),
        details={
            "count": count,
            "returncode": r.returncode,
            "rss_delta_mb": round(rss_after - rss_before, 2),
            "leaked_temp_files": leaked_tmp,
            "backend_used": parsed.get("backend_used"),
            "torch_loaded": parsed.get("torch_loaded"),
            "error": parsed.get("error"),
        },
        warnings=warnings,
    )


def run_render_loop(work_dir: Path, mode: str) -> ScenarioResult:
    t0 = time.perf_counter()
    warnings: list[str] = []
    if not NZM_EXE.is_file():
        return ScenarioResult(
            name="render_loop",
            ok=False,
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
            peak_rss_mb=get_peak_rss_mb(),
            details={"error": f"Không tìm thấy {NZM_EXE}"},
        )

    iters = 3 if mode == "quick" else 100
    img = _write_synthetic_png(work_dir / "frame.png", width=640, height=360, rgb=(30, 90, 180))
    iter_times_ms: list[int] = []
    failures: list[str] = []

    for i in range(iters):
        out_mp4 = work_dir / f"render_{i:03d}.mp4"
        tl_path = work_dir / f"timeline_{i:03d}.json"
        timeline = {
            "name": f"stress-render-{i:03d}",
            "output": out_mp4.name,
            "video": {"width": 640, "height": 360, "fps": 30, "video_bitrate_kbps": 1500, "background": "blur"},
            "scenes": [
                {"image": img.name, "duration": 1.0, "fit": "cover"},
            ],
        }
        tl_path.write_text(json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")
        it0 = time.perf_counter()
        r = subprocess.run(
            [str(NZM_EXE), "run", str(tl_path), "--json"],
            cwd=str(work_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            creationflags=_NO_WINDOW,
        )
        iter_times_ms.append(int((time.perf_counter() - it0) * 1000))
        if r.returncode != 0 or not _is_valid_mp4(out_mp4):
            failures.append(f"iter {i}: rc={r.returncode}, valid_mp4={_is_valid_mp4(out_mp4)}")

    ok = len(failures) == 0
    if failures:
        warnings.extend(failures[:5])
    return ScenarioResult(
        name="render_loop",
        ok=ok,
        elapsed_ms=int((time.perf_counter() - t0) * 1000),
        peak_rss_mb=get_peak_rss_mb(),
        details={
            "iterations": iters,
            "failures": failures,
            "avg_iter_ms": round(sum(iter_times_ms) / max(1, len(iter_times_ms)), 1),
            "max_iter_ms": max(iter_times_ms) if iter_times_ms else 0,
        },
        warnings=warnings,
    )


def run_concurrent_apps(work_dir: Path, mode: str) -> ScenarioResult:
    t0 = time.perf_counter()
    from nz_media_sdk.project import NzmProject

    proj_dir = work_dir / "Dự án đồng thời.nzmproject"
    proj = NzmProject.create(proj_dir, name="Stress Concurrent")
    proj.save()

    worker_code = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from nz_media_sdk.project import NzmProject

proj_dir = Path(sys.argv[2])
worker_id = sys.argv[3]
iters = int(sys.argv[4])

for i in range(iters):
    p_lock = NzmProject(proj_dir)
    with p_lock.lock(timeout_s=15.0):
        # Đọc lại bên trong khóa để tránh đọc trùng lúc tiến trình khác đang ghi project.json
        p = NzmProject.open(proj_dir)
        seg_id = f"{worker_id}_seg_{i}"
        p.segments.append({
            "id": seg_id, "start": float(i), "end": float(i + 1),
            "speaker": worker_id, "src_text": f"Xin chào từ {worker_id} #{i}",
            "dst_text": f"Nội dung {worker_id} #{i}",
            "voice_file": "", "viseme_file": "", "scene_id": "", "hashes": {},
        })
        p.save()
    (proj_dir / "cache" / f"{worker_id}_{i}.ok").write_text("ok", encoding="utf-8")
"""
    iters_per_worker = 3 if mode == "quick" else 20
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", worker_code, str(SHARED_CODE), str(proj_dir), f"app_{idx}", str(iters_per_worker)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_NO_WINDOW,
        )
        for idx in range(3)
    ]

    rcs: list[int] = []
    errors: list[str] = []
    for idx, p in enumerate(procs):
        try:
            _out, err = p.communicate(timeout=30 if mode == "quick" else 120)
            rcs.append(p.returncode)
            if p.returncode != 0:
                errors.append(f"app_{idx} rc={p.returncode}: {(err or '').strip()[-300:]}")
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            rcs.append(-1)
            errors.append(f"app_{idx} timeout (deadlock nghi vấn)")
        finally:
            for stream in (p.stdout, p.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass

    reloaded = NzmProject.open(proj_dir)
    expected_count = 3 * iters_per_worker
    actual_count = len(reloaded.segments)
    leaked_tmp = [p.name for p in proj_dir.rglob("*.tmp")]
    ok = all(rc == 0 for rc in rcs) and actual_count == expected_count and not leaked_tmp and not proj.lock_file.exists()
    warnings: list[str] = []
    if errors:
        warnings.extend(errors)
    if actual_count != expected_count:
        warnings.append(f"Số segment sau đồng thời: {actual_count}/{expected_count}")
    if leaked_tmp:
        warnings.append(f"Rò rỉ file tạm: {leaked_tmp}")
    return ScenarioResult(
        name="concurrent_apps",
        ok=ok,
        elapsed_ms=int((time.perf_counter() - t0) * 1000),
        peak_rss_mb=get_peak_rss_mb(),
        details={
            "workers": 3,
            "iters_per_worker": iters_per_worker,
            "return_codes": rcs,
            "expected_segments": expected_count,
            "actual_segments": actual_count,
            "leaked_tmp_files": leaked_tmp,
            "lock_leftover": proj.lock_file.exists(),
        },
        warnings=warnings,
    )


def run_crash_recovery(work_dir: Path, mode: str) -> ScenarioResult:  # noqa: ARG001
    t0 = time.perf_counter()
    from nz_media_sdk.project import NzmProject, _is_pid_alive

    proj_dir = work_dir / "Phục hồi sự cố.nzmproject"
    proj = NzmProject.create(proj_dir, name="Crash Test")
    proj.segments.append(
        {
            "id": "seg_0",
            "start": 0.0,
            "end": 2.0,
            "speaker": "mai_anh",
            "src_text": "Câu gốc an toàn",
            "dst_text": "Câu dịch an toàn",
            "voice_file": "",
            "viseme_file": "",
            "scene_id": "",
            "hashes": {},
        }
    )
    proj.save()

    holder_code = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from nz_media_sdk.project import NzmProject

proj_dir = Path(sys.argv[2])
p = NzmProject.open(proj_dir)
with p.lock(timeout_s=5.0):
    (proj_dir / "project.json.tmp").write_text('{"corrupt":', encoding="utf-8")
    print("READY", flush=True)
    time.sleep(60)
"""
    proc = subprocess.Popen(
        [sys.executable, "-c", holder_code, str(SHARED_CODE), str(proj_dir)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_NO_WINDOW,
    )
    ready_line = ""
    try:
        if proc.stdout is not None:
            ready_line = proc.stdout.readline().strip()
        killed_pid = proc.pid
        proc.kill()
        proc.wait(timeout=5)
    finally:
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.stderr is not None:
            proc.stderr.close()

    pid_dead = not _is_pid_alive(killed_pid)
    stale_lock_existed = proj.lock_file.exists()
    # Kiểm tra project.json còn nguyên vẹn dù có project.json.tmp bị cắt ngang
    intact = NzmProject.open(proj_dir)
    json_intact = len(intact.segments) == 1 and intact.segments[0]["dst_text"] == "Câu dịch an toàn"

    # Thử lấy lại khóa (phải tự dọn stale lock của PID đã chết) và lưu sạch
    recovered = False
    with intact.lock(timeout_s=2.0):
        intact.update_segment_text("seg_0", dst_text="Câu dịch sau phục hồi")
        intact.save()
        recovered = True

    final_proj = NzmProject.open(proj_dir)
    tmp_cleaned = not (proj_dir / "project.json.tmp").exists()
    lock_released = not proj.lock_file.exists()
    retry_ok = (
        recovered
        and tmp_cleaned
        and lock_released
        and final_proj.segments[0]["dst_text"] == "Câu dịch sau phục hồi"
    )
    ok = ready_line == "READY" and pid_dead and stale_lock_existed and json_intact and retry_ok
    warnings: list[str] = []
    if ready_line != "READY":
        warnings.append(f"Subprocess không gửi tín hiệu READY (nhận: {ready_line!r})")
    if not pid_dead:
        warnings.append(f"PID {killed_pid} vẫn báo còn sống sau khi kill")
    if not tmp_cleaned:
        warnings.append("File project.json.tmp chưa được dọn sau os.replace")
    return ScenarioResult(
        name="crash_recovery",
        ok=ok,
        elapsed_ms=int((time.perf_counter() - t0) * 1000),
        peak_rss_mb=get_peak_rss_mb(),
        details={
            "ready_signal": ready_line,
            "killed_pid": killed_pid,
            "pid_dead": pid_dead,
            "stale_lock_existed": stale_lock_existed,
            "json_intact": json_intact,
            "tmp_cleaned": tmp_cleaned,
            "lock_released": lock_released,
            "retry_ok": retry_ok,
        },
        warnings=warnings,
    )


_SCENARIO_RUNNERS = {
    "video_1080p": run_video_1080p,
    "video_4k": run_video_4k,
    "tts_batch": run_tts_batch,
    "render_loop": run_render_loop,
    "concurrent_apps": run_concurrent_apps,
    "crash_recovery": run_crash_recovery,
}


def render_markdown_report(report: dict[str, Any]) -> str:
    sys_info = report.get("system") or {}
    gpu = sys_info.get("gpu") or {}
    lines = [
        "# Báo cáo Stress Suite nZ Media (R2)",
        "",
        f"- **Chế độ (`mode`)**: `{report.get('mode')}`",
        f"- **Git commit**: `{report.get('git_commit')}`",
        f"- **Thời điểm**: `{report.get('timestamp')}`",
        f"- **Kết quả tổng**: `{'PASS' if report.get('ok') else 'FAIL'}`",
        f"- **Tổng thời gian**: `{report.get('total_elapsed_ms')} ms`",
        f"- **Đỉnh RSS**: `{report.get('peak_rss_mb')} MB`",
        "",
        "## Môi trường phần cứng",
        "",
        f"- **OS**: `{sys_info.get('os', '')}`",
        f"- **Python**: `{sys_info.get('python', '')}`",
        f"- **CPU**: `{sys_info.get('cpu', '')}` ({sys_info.get('cpu_cores', 0)} cores)",
        f"- **RAM**: `{sys_info.get('ram_total_mb', 0)} MB` total / `{sys_info.get('ram_avail_mb', 0)} MB` free",
        f"- **GPU**: `{gpu.get('name', 'unknown')}` ({gpu.get('dedicated_vram_mb', 0)} MB VRAM)",
        "",
        "## Kết quả từng kịch bản",
        "",
        "| Kịch bản | Trạng thái | Thời gian (ms) | Đỉnh RSS (MB) | Cảnh báo |",
        "|---|---|---:|---:|---|",
    ]
    for sc in report.get("scenarios") or []:
        status = "PASS" if sc.get("ok") else "FAIL"
        warns = "; ".join(str(w) for w in (sc.get("warnings") or [])) or "—"
        lines.append(
            f"| `{sc.get('name')}` | {status} | {sc.get('elapsed_ms')} | {sc.get('peak_rss_mb')} | {warns} |"
        )
    lines.append("")
    return "\n".join(lines)


def run_suite(
    scenario: str = "all",
    mode: str = "quick",
    *,
    out_json: str | Path | None = None,
    out_md: str | Path | None = None,
) -> dict[str, Any]:
    if scenario == "all":
        selected = list(SCENARIOS)
    elif scenario in _SCENARIO_RUNNERS:
        selected = [scenario]
    else:
        raise ValueError(f"Kịch bản không hợp lệ: {scenario}")

    if mode not in ("quick", "full"):
        raise ValueError(f"Chế độ không hợp lệ: {mode}")

    t0 = time.perf_counter()
    results: list[ScenarioResult] = []
    root_tmp = Path(tempfile.mkdtemp(prefix="nzm_stress_"))
    try:
        for name in selected:
            sc_dir = root_tmp / name
            sc_dir.mkdir(parents=True, exist_ok=True)
            try:
                res = _SCENARIO_RUNNERS[name](sc_dir, mode)
            except Exception as exc:
                res = ScenarioResult(
                    name=name,
                    ok=False,
                    elapsed_ms=0,
                    peak_rss_mb=get_peak_rss_mb(),
                    details={"exception": repr(exc)},
                    warnings=[str(exc)],
                )
            results.append(res)
    finally:
        shutil.rmtree(root_tmp, ignore_errors=True)

    report: dict[str, Any] = {
        "mode": mode,
        "scenario_filter": scenario,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "git_commit": _get_git_commit(),
        "system": collect_system_metadata(),
        "ok": all(r.ok for r in results),
        "total_elapsed_ms": int((time.perf_counter() - t0) * 1000),
        "peak_rss_mb": get_peak_rss_mb(),
        "scenarios": [asdict(r) for r in results],
    }

    if out_json:
        jp = Path(out_json)
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if out_md:
        mp = Path(out_md)
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(render_markdown_report(report), encoding="utf-8")
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="nZ Media R2 Stress Suite")
    parser.add_argument(
        "--scenario",
        default="all",
        choices=("all",) + SCENARIOS,
        help="Kịch bản cần chạy (mặc định: all)",
    )
    parser.add_argument(
        "--mode",
        default="quick",
        choices=("quick", "full"),
        help="Chế độ chạy (mặc định: quick)",
    )
    parser.add_argument("--out-json", default=None, help="Đường dẫn lưu báo cáo JSON")
    parser.add_argument("--out-md", default=None, help="Đường dẫn lưu báo cáo Markdown")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = run_suite(
        scenario=args.scenario,
        mode=args.mode,
        out_json=args.out_json,
        out_md=args.out_md,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
