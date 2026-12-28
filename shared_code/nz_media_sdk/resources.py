"""Theo dõi tài nguyên hệ thống (RAM/CPU/Disk/VRAM) & chính sách ngân sách không-CUDA cho nZ Media."""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_STATE_LOCK = threading.Lock()
_PREV_CPU_TIMES: tuple[int, int, int] | None = None
_VRAM_CACHE: tuple[float, float | None] | None = None


@dataclass(frozen=True)
class ResourceBudget:
    """Ngân sách mặc định tối ưu cho RTX 5060 (~7.9 GB VRAM), tự co giãn cho máy 4–16 GB."""

    vram_warn_pct: float = 75.0
    vram_critical_pct: float = 88.0
    ram_warn_pct: float = 80.0
    ram_critical_pct: float = 90.0
    disk_warn_gb: float = 10.0
    disk_critical_gb: float = 3.0
    gpu_heavy_slots: int = 1
    gpu_light_slots: int = 2
    cpu_worker_slots: int = max(1, (os.cpu_count() or 4) // 2)
    vision_idle_unload_s: float = 90.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


DEFAULT_BUDGET = ResourceBudget()


def _win_memory_status() -> dict[str, Any]:
    if os.name != "nt":
        return {"ram_total_mb": 0.0, "ram_used_mb": 0.0, "ram_avail_mb": 0.0, "ram_used_pct": 0.0}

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
    stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
        return {"ram_total_mb": 0.0, "ram_used_mb": 0.0, "ram_avail_mb": 0.0, "ram_used_pct": 0.0}
    total_mb = stat.ullTotalPhys / (1024 * 1024)
    avail_mb = stat.ullAvailPhys / (1024 * 1024)
    used_mb = max(0.0, total_mb - avail_mb)
    pct = (used_mb / total_mb * 100.0) if total_mb > 0 else 0.0
    return {
        "ram_total_mb": round(total_mb, 1),
        "ram_used_mb": round(used_mb, 1),
        "ram_avail_mb": round(avail_mb, 1),
        "ram_used_pct": round(pct, 1),
    }


def _read_cpu_times_win() -> tuple[int, int, int] | None:
    if os.name != "nt":
        return None

    class _FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", ctypes.c_ulong), ("dwHighDateTime", ctypes.c_ulong)]

    idle, kernel, user = _FILETIME(), _FILETIME(), _FILETIME()
    if not ctypes.windll.kernel32.GetSystemTimes(
        ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
    ):
        return None
    to_int = lambda ft: (ft.dwHighDateTime << 32) | ft.dwLowDateTime  # noqa: E731
    return (to_int(idle), to_int(kernel), to_int(user))


def cpu_percent() -> float | None:
    """Phần trăm CPU toàn hệ (delta không chặn giữa các lần gọi; lần đầu lấy mẫu ngắn 40ms)."""
    global _PREV_CPU_TIMES
    if os.name != "nt":
        return None
    with _STATE_LOCK:
        cur = _read_cpu_times_win()
        if cur is None:
            return None
        prev = _PREV_CPU_TIMES
        if prev is None:
            _PREV_CPU_TIMES = cur
            time.sleep(0.04)
            cur = _read_cpu_times_win()
            if cur is None:
                return None
            prev = _PREV_CPU_TIMES
        _PREV_CPU_TIMES = cur
    d_idle = cur[0] - prev[0]
    d_total = (cur[1] - prev[1]) + (cur[2] - prev[2])
    if d_total <= 0:
        return 0.0
    busy = max(0.0, min(100.0, (1.0 - d_idle / d_total) * 100.0))
    return round(busy, 1)


def disk_stats(path: Path | str) -> dict[str, Any]:
    p = Path(path)
    target = p if p.exists() else p.anchor or str(Path.cwd())
    try:
        du = shutil.disk_usage(target)
        total_gb = du.total / (1024 ** 3)
        free_gb = du.free / (1024 ** 3)
        used_pct = ((du.total - du.free) / du.total * 100.0) if du.total > 0 else 0.0
        return {
            "disk_path": str(target),
            "disk_total_gb": round(total_gb, 2),
            "disk_free_gb": round(free_gb, 2),
            "disk_used_pct": round(used_pct, 1),
        }
    except OSError:
        return {
            "disk_path": str(target),
            "disk_total_gb": 0.0,
            "disk_free_gb": 0.0,
            "disk_used_pct": 0.0,
        }


def gpu_vram_usage_mb(*, force: bool = False, cache_ttl_s: float = 5.0) -> float | None:
    """Đo VRAM đang dùng (MB) không phụ thuộc CUDA qua Windows Perf Counter (best-effort)."""
    global _VRAM_CACHE
    if os.name != "nt":
        return None
    now = time.monotonic()
    with _STATE_LOCK:
        if not force and _VRAM_CACHE is not None and (now - _VRAM_CACHE[0]) < cache_ttl_s:
            return _VRAM_CACHE[1]
    used_mb: float | None = None
    try:
        cmd = [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "$c = Get-Counter '\\GPU Adapter Memory(*)\\Dedicated Usage' -ErrorAction SilentlyContinue; "
            "if ($c) { $m = ($c.CounterSamples | Measure-Object CookedValue -Maximum).Maximum; "
            "if ($null -ne $m) { [math]::Round($m / 1MB, 1) } }",
        ]
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2.0,
            creationflags=_NO_WINDOW,
        )
        raw = (r.stdout or "").strip()
        if r.returncode == 0 and raw:
            used_mb = float(raw.splitlines()[-1].replace(",", "."))
    except Exception:
        used_mb = None
    with _STATE_LOCK:
        _VRAM_CACHE = (now, used_mb)
    return used_mb


def evaluate_health(metrics: dict[str, Any], budget: ResourceBudget = DEFAULT_BUDGET) -> dict[str, Any]:
    """Đánh giá mức sức khỏe tài nguyên (ok | warn | critical) — hàm thuần dễ kiểm thử."""
    warnings: list[str] = []
    criticals: list[str] = []

    ram_pct = float(metrics.get("ram_used_pct") or 0.0)
    if ram_pct >= budget.ram_critical_pct:
        criticals.append(f"RAM cao ({ram_pct:.1f}% >= {budget.ram_critical_pct:.0f}%)")
    elif ram_pct >= budget.ram_warn_pct:
        warnings.append(f"RAM sắp đầy ({ram_pct:.1f}% >= {budget.ram_warn_pct:.0f}%)")

    vram_pct = metrics.get("vram_used_pct")
    if vram_pct is not None:
        vp = float(vram_pct)
        if vp >= budget.vram_critical_pct:
            criticals.append(f"VRAM cao ({vp:.1f}% >= {budget.vram_critical_pct:.0f}%)")
        elif vp >= budget.vram_warn_pct:
            warnings.append(f"VRAM sắp đầy ({vp:.1f}% >= {budget.vram_warn_pct:.0f}%)")

    disk_free = float(metrics.get("disk_free_gb") or 0.0)
    disk_total = float(metrics.get("disk_total_gb") or 0.0)
    if disk_total > 0:
        if disk_free < budget.disk_critical_gb:
            criticals.append(f"Ổ đĩa rất thấp ({disk_free:.1f} GB < {budget.disk_critical_gb:.0f} GB)")
        elif disk_free < budget.disk_warn_gb:
            warnings.append(f"Ổ đĩa thấp ({disk_free:.1f} GB < {budget.disk_warn_gb:.0f} GB)")

    if criticals:
        level = "critical"
    elif warnings:
        level = "warn"
    else:
        level = "ok"
    return {"level": level, "warnings": warnings, "criticals": criticals}


def should_fallback_cpu(
    requested_backend: str,
    *,
    supports_cpu: bool,
    health: dict[str, Any],
    vram_used_pct: float | None = None,
    budget: ResourceBudget = DEFAULT_BUDGET,
) -> tuple[bool, str]:
    """Quyết định tự lùi CPU khi VRAM cạn:
    - Ép `--backend gpu`: KHÔNG BAO GIỜ âm thầm lùi về CPU.
    - `backend=auto` + hỗ trợ CPU + VRAM vượt ngưỡng đỏ: tự lùi CPU kèm lý do rõ.
    """
    req = (requested_backend or "auto").strip().lower()
    if req == "gpu":
        return False, ""
    if req != "auto" or not supports_cpu:
        return False, ""
    vram_crit = (
        (vram_used_pct is not None and float(vram_used_pct) >= budget.vram_critical_pct)
        or any("VRAM" in str(msg) for msg in (health.get("criticals") or []))
    )
    if vram_crit:
        return True, "VRAM vượt ngưỡng đỏ — tự chuyển sang CPU cho backend=auto."
    return False, ""


def snapshot_system_resources(
    work_dir: Path | str,
    *,
    gpu_total_vram_mb: float = 0.0,
    gpu_name: str = "CPU",
    budget: ResourceBudget = DEFAULT_BUDGET,
    force_gpu: bool = False,
) -> dict[str, Any]:
    """Thu thập snapshot tài nguyên toàn hệ (RAM/CPU/Disk/VRAM) + đánh giá ngưỡng."""
    mem = _win_memory_status()
    dsk = disk_stats(work_dir)
    cpu_pct = cpu_percent()
    vram_used_mb = gpu_vram_usage_mb(force=force_gpu) if gpu_total_vram_mb > 0 else None
    vram_pct = (
        round(min(100.0, max(0.0, vram_used_mb / gpu_total_vram_mb * 100.0)), 1)
        if (vram_used_mb is not None and gpu_total_vram_mb > 0)
        else None
    )
    metrics: dict[str, Any] = {
        **mem,
        **dsk,
        "cpu_pct": cpu_pct,
        "cpu_cores": os.cpu_count() or 1,
        "gpu_name": gpu_name,
        "vram_total_mb": round(float(gpu_total_vram_mb), 1),
        "vram_used_mb": round(vram_used_mb, 1) if vram_used_mb is not None else None,
        "vram_used_pct": vram_pct,
    }
    health = evaluate_health(metrics, budget)
    return {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "metrics": metrics,
        "health": health,
        "budget": budget.to_dict(),
    }
