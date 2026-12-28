"""Bộ điều phối tài nguyên tập trung (Resource Governor) cho nZ Media System."""
from __future__ import annotations

import sys
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterator

from . import ai_hub, paths

_sc = str(paths.SHARED_CODE_DIR)
if _sc not in sys.path:
    sys.path.insert(0, _sc)

from nz_media_sdk import resources as sdk_res  # noqa: E402

ResourceBudget = sdk_res.ResourceBudget
DEFAULT_BUDGET = sdk_res.DEFAULT_BUDGET
evaluate_health = sdk_res.evaluate_health
should_fallback_cpu = sdk_res.should_fallback_cpu

VALID_CLASSES = frozenset({"gpu_heavy", "gpu_light", "cpu_worker"})


class ResourceCancelled(RuntimeError):
    """Đã hủy trong lúc chờ cấp phát tài nguyên."""


@dataclass
class ResourceLease:
    id: str
    resource_class: str
    owner: str
    acquired_at: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "resource_class": self.resource_class,
            "owner": self.owner,
            "held_s": round(max(0.0, time.monotonic() - self.acquired_at), 2),
        }


def _evict_vision_ai_default(force: bool = False, *, idle_unload_s: float = DEFAULT_BUDGET.vision_idle_unload_s) -> dict[str, Any]:
    """Tự tắt nZ_VisionAI (llama-server) khi rảnh vượt ngưỡng hoặc khi cần thu hồi VRAM khẩn."""
    try:
        st = ai_hub.vision_ai_status()
    except Exception as exc:
        return {"component": "vision_ai", "evicted": False, "error": str(exc)}
    if not st.get("running"):
        return {"component": "vision_ai", "evicted": False, "reason": "not_running"}

    state_file = paths.MODELS_DIR / "vision_ai" / "llama_server_state.json"
    if not state_file.is_file():
        state_file = paths.ROOT_DIR / "shared" / "ai_models" / "llama_server_state.json"
    idle_for = 0.0
    if state_file.is_file():
        try:
            import json
            raw = json.loads(state_file.read_text(encoding="utf-8"))
            idle_for = max(0.0, time.time() - float(raw.get("last_used", 0) or 0))
        except Exception:
            idle_for = 0.0

    if not force and idle_for < idle_unload_s:
        return {
            "component": "vision_ai",
            "evicted": False,
            "reason": f"busy_recent ({idle_for:.0f}s < {idle_unload_s:.0f}s)",
        }

    try:
        import subprocess
        cli = paths.SHARED_CODE_DIR / "nZ_VisionAI" / "cli.py"
        py = paths.find_zero_torch_python()
        if not cli.is_file() or py is None:
            return {"component": "vision_ai", "evicted": False, "reason": "missing_cli"}
        r = subprocess.run(
            [str(py), str(cli), "stop"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return {
            "component": "vision_ai",
            "evicted": r.returncode == 0,
            "reason": "forced" if force else f"idle_{idle_for:.0f}s",
        }
    except Exception as exc:
        return {"component": "vision_ai", "evicted": False, "error": str(exc)}


class ResourceGovernor:
    """Quản lý slot gpu_heavy/gpu_light/cpu_worker, tự giải phóng model rảnh & snapshot tài nguyên."""

    def __init__(self, budget: ResourceBudget | None = None, *, register_defaults: bool = True) -> None:
        self.budget = budget or DEFAULT_BUDGET
        self._cond = threading.Condition(threading.RLock())
        self._leases: dict[str, ResourceLease] = {}
        self._evictors: dict[str, Callable[[bool], dict[str, Any]]] = {}
        self._eviction_history: list[dict[str, Any]] = []
        if register_defaults:
            self.register_evictor(
                "vision_ai",
                lambda force: _evict_vision_ai_default(force=force, idle_unload_s=self.budget.vision_idle_unload_s),
            )

    def _active_counts_locked(self) -> dict[str, int]:
        counts = {"gpu_heavy": 0, "gpu_light": 0, "cpu_worker": 0}
        for ls in self._leases.values():
            counts[ls.resource_class] = counts.get(ls.resource_class, 0) + 1
        return counts

    def _slot_limit_locked(self, resource_class: str) -> int:
        counts = self._active_counts_locked()
        if resource_class == "gpu_heavy":
            return max(1, self.budget.gpu_heavy_slots)
        if resource_class == "gpu_light":
            # Khi có tác vụ gpu_heavy đang chạy, giới hạn gpu_light còn 1 slot trên máy VRAM 8 GB
            return 1 if counts["gpu_heavy"] > 0 else max(1, self.budget.gpu_light_slots)
        return max(1, self.budget.cpu_worker_slots)

    def _can_acquire_locked(self, resource_class: str) -> bool:
        counts = self._active_counts_locked()
        return counts[resource_class] < self._slot_limit_locked(resource_class)

    def register_evictor(self, name: str, fn: Callable[[bool], dict[str, Any]]) -> None:
        with self._cond:
            self._evictors[name] = fn

    def evict_idle_models(self, force: bool = False) -> dict[str, Any]:
        with self._cond:
            items = list(self._evictors.items())
        results: list[dict[str, Any]] = []
        evicted_count = 0
        for name, fn in items:
            try:
                res = fn(force)
            except Exception as exc:
                res = {"component": name, "evicted": False, "error": str(exc)}
            res.setdefault("component", name)
            res["at"] = time.strftime("%H:%M:%S")
            results.append(res)
            if res.get("evicted"):
                evicted_count += 1
        with self._cond:
            self._eviction_history = (results + self._eviction_history)[:30]
        return {"ok": True, "evicted": evicted_count, "results": results}

    def acquire(
        self,
        resource_class: str,
        owner: str,
        *,
        cancel_event: threading.Event | None = None,
        timeout_s: float | None = None,
        on_wait: Callable[[str], None] | None = None,
    ) -> ResourceLease:
        if resource_class not in VALID_CLASSES:
            raise ValueError(f"Hạng tài nguyên không hợp lệ: {resource_class}")
        if resource_class == "gpu_heavy":
            # Thử xả model rảnh trước khi tranh slot GPU nặng
            self.evict_idle_models(force=False)

        deadline = (time.monotonic() + timeout_s) if timeout_s is not None else None
        notified_wait = False
        with self._cond:
            while not self._can_acquire_locked(resource_class):
                if cancel_event is not None and cancel_event.is_set():
                    raise ResourceCancelled("Đã hủy khi đang chờ tài nguyên.")
                if deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutError(f"Quá thời gian chờ slot tài nguyên `{resource_class}`.")
                if not notified_wait and on_wait is not None:
                    notified_wait = True
                    on_wait(resource_class)
                wait_s = 0.1
                if deadline is not None:
                    wait_s = min(wait_s, max(0.01, deadline - time.monotonic()))
                self._cond.wait(timeout=wait_s)
            if cancel_event is not None and cancel_event.is_set():
                raise ResourceCancelled("Đã hủy khi đang chờ tài nguyên.")
            lease = ResourceLease(
                id=uuid.uuid4().hex[:10],
                resource_class=resource_class,
                owner=owner,
                acquired_at=time.monotonic(),
            )
            self._leases[lease.id] = lease
            return lease

    def release(self, lease_id: str) -> None:
        with self._cond:
            if lease_id in self._leases:
                self._leases.pop(lease_id, None)
                self._cond.notify_all()

    @contextmanager
    def lease(
        self,
        resource_class: str,
        owner: str,
        *,
        cancel_event: threading.Event | None = None,
        timeout_s: float | None = None,
        on_wait: Callable[[str], None] | None = None,
    ) -> Iterator[ResourceLease]:
        ls = self.acquire(
            resource_class,
            owner,
            cancel_event=cancel_event,
            timeout_s=timeout_s,
            on_wait=on_wait,
        )
        try:
            yield ls
        finally:
            self.release(ls.id)

    def snapshot(self, force_gpu: bool = False) -> dict[str, Any]:
        hw = ai_hub.inspect_hardware(force=force_gpu)
        snap = sdk_res.snapshot_system_resources(
            paths.ROOT_DIR,
            gpu_total_vram_mb=float(hw.get("vram_mb") or 0.0),
            gpu_name=str(hw.get("gpu_name") or "CPU"),
            budget=self.budget,
            force_gpu=force_gpu,
        )
        with self._cond:
            counts = self._active_counts_locked()
            limits = {k: self._slot_limit_locked(k) for k in ("gpu_heavy", "gpu_light", "cpu_worker")}
            active = [ls.to_dict() for ls in self._leases.values()]
            history = list(self._eviction_history[:10])
        snap["slots"] = {
            k: {"active": counts[k], "limit": limits[k]}
            for k in ("gpu_heavy", "gpu_light", "cpu_worker")
        }
        snap["active_leases"] = active
        snap["recent_evictions"] = history
        return snap


GOVERNOR = ResourceGovernor()
