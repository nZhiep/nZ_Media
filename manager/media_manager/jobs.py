"""Hệ thống tác vụ nền (Job Runner) với tiến độ và log trực tiếp cho giao diện nZ Media."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_MUTATION_KINDS = frozenset({
    "model",
    "runtime",
    "build",
    "ai",
    "cleanup",
    "studio",
})


_TERMINAL_STATUSES = frozenset({"done", "error", "cancelled"})


class JobCancelled(RuntimeError):
    """Tác vụ nền đã bị hủy theo yêu cầu người dùng."""


class JobStalledError(TimeoutError):
    """Tiến trình con bị treo (không có phản hồi stdout/stderr trong stall_timeout_s)."""


def _kill_process_tree(proc: subprocess.Popen[Any]) -> None:
    """Dọn sạch tiến trình con và toàn bộ cây tiến trình phụ thuộc."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                timeout=5.0,
                creationflags=_NO_WINDOW,
            )
        except Exception:
            pass
    if proc.poll() is None:
        try:
            proc.kill()
        except Exception:
            pass


@dataclass
class Job:
    id: str
    title: str
    kind: str
    status: str = "queued"  # queued | running | done | error | cancelled
    progress: int = 0
    step: str = "Đang chờ..."
    logs: list[str] = field(default_factory=list)
    result: Any = None
    error: str = ""
    created_at: str = field(default_factory=lambda: time.strftime("%H:%M:%S"))
    finished_at: str = ""

    def to_dict(self, since_log: int = 0) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "kind": self.kind,
            "status": self.status,
            "progress": self.progress,
            "step": self.step,
            "logs": self.logs[since_log:],
            "log_count": len(self.logs),
            "result": self.result,
            "error": self.error,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
        }


class JobContext:
    def __init__(self, job: Job, lock: threading.RLock):
        self._job = job
        self._lock = lock
        self.cancel_event = threading.Event()
        self._proc: subprocess.Popen[Any] | None = None

    def log(self, message: str) -> None:
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {message}"
        with self._lock:
            self._job.logs.append(line)
            if len(self._job.logs) > 2000:
                self._job.logs = self._job.logs[-1500:]

    def progress(self, percent: int, step: str | None = None) -> None:
        with self._lock:
            self._job.progress = max(0, min(100, int(percent)))
            if step is not None:
                self._job.step = step

    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise JobCancelled("Tác vụ đã bị hủy.")

    def attach_process(self, proc: subprocess.Popen[Any]) -> None:
        with self._lock:
            self._proc = proc
            already_cancelled = self.cancel_event.is_set()
        if already_cancelled and proc.poll() is None:
            _kill_process_tree(proc)

    def detach_process(self, proc: subprocess.Popen[Any]) -> None:
        with self._lock:
            if self._proc is proc:
                self._proc = None

    def request_cancel(self) -> None:
        with self._lock:
            self.cancel_event.set()
            proc = self._proc
        if proc is not None and proc.poll() is None:
            _kill_process_tree(proc)


class JobManager:
    def __init__(self, max_keep: int = 60) -> None:
        self._lock = threading.RLock()
        self._mutation_lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._contexts: dict[str, JobContext] = {}
        self._order: list[str] = []
        self._max_keep = max(1, int(max_keep))

    def _evict_finished_locked(self) -> None:
        """Chỉ loại bỏ tác vụ đã kết thúc cũ nhất; tuyệt đối giữ nguyên tác vụ queued/running."""
        while len(self._order) > self._max_keep:
            evict_idx: int | None = None
            for i in range(len(self._order) - 1, -1, -1):
                jid = self._order[i]
                j = self._jobs.get(jid)
                if j is None or j.status in _TERMINAL_STATUSES:
                    evict_idx = i
                    break
            if evict_idx is None:
                break
            old_id = self._order.pop(evict_idx)
            self._jobs.pop(old_id, None)
            self._contexts.pop(old_id, None)

    def submit(
        self,
        title: str,
        kind: str,
        fn: Callable[[JobContext], Any],
        *,
        resource_class: str | None = None,
    ) -> Job:
        job_id = uuid.uuid4().hex[:10]
        job = Job(id=job_id, title=title, kind=kind)
        ctx = JobContext(job, self._lock)
        with self._lock:
            self._jobs[job_id] = job
            self._contexts[job_id] = ctx
            self._order.insert(0, job_id)
            self._evict_finished_locked()

        def runner() -> None:
            use_mut = kind in _MUTATION_KINDS
            lease_id: str | None = None
            gov = None
            if use_mut:
                if ctx.is_cancelled():
                    with self._lock:
                        job.status = "cancelled"
                        job.step = "Đã hủy"
                        job.finished_at = time.strftime("%H:%M:%S")
                        self._evict_finished_locked()
                    return
                ctx.progress(0, "Đang chờ tác vụ trước hoàn tất...")
                self._mutation_lock.acquire()
            try:
                if ctx.is_cancelled():
                    with self._lock:
                        job.status = "cancelled"
                        job.step = "Đã hủy"
                        job.finished_at = time.strftime("%H:%M:%S")
                    ctx.log(f"⊘ Đã hủy trước khi chạy: {title}")
                    return
                if resource_class:
                    from . import resources as _res
                    gov = _res.GOVERNOR

                    def _on_wait(rc: str) -> None:
                        with self._lock:
                            job.step = f"Đang chờ tài nguyên ({rc})..."
                        ctx.log(f"⏳ Đang chờ slot tài nguyên: {rc}")

                    try:
                        ls = gov.acquire(
                            resource_class,
                            owner=f"{job_id}:{title}",
                            cancel_event=ctx.cancel_event,
                            on_wait=_on_wait,
                        )
                        lease_id = ls.id
                    except _res.ResourceCancelled as exc:
                        raise JobCancelled(str(exc)) from exc
                with self._lock:
                    job.status = "running"
                    job.step = "Đang khởi chạy..."
                ctx.log(f"Bắt đầu: {title}")
                res = fn(ctx)
                if ctx.is_cancelled():
                    raise JobCancelled("Tác vụ đã bị hủy.")
                with self._lock:
                    job.status = "done"
                    job.progress = 100
                    job.step = "Hoàn tất"
                    job.result = res
                    job.finished_at = time.strftime("%H:%M:%S")
                ctx.log(f"✓ Hoàn tất: {title}")
            except JobCancelled:
                ctx.log(f"⊘ Đã hủy: {title}")
                with self._lock:
                    job.status = "cancelled"
                    job.step = "Đã hủy"
                    job.finished_at = time.strftime("%H:%M:%S")
            except Exception as exc:
                tb = traceback.format_exc()
                ctx.log(f"✗ Lỗi: {exc}")
                for line in tb.strip().splitlines()[-6:]:
                    ctx.log(line)
                with self._lock:
                    job.status = "error"
                    job.error = str(exc)
                    job.step = "Thất bại"
                    job.finished_at = time.strftime("%H:%M:%S")
            finally:
                if gov is not None and lease_id is not None:
                    gov.release(lease_id)
                if use_mut:
                    self._mutation_lock.release()
                with self._lock:
                    self._evict_finished_locked()

        t = threading.Thread(target=runner, name=f"nz-media-job-{job_id}", daemon=True)
        t.start()
        return job

    def cancel(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            j = self._jobs.get(job_id)
            ctx = self._contexts.get(job_id)
            if j is None:
                return None
            if j.status in _TERMINAL_STATUSES:
                return {"ok": True, "cancelled": False, "status": j.status}
            if j.status == "queued":
                if ctx is not None:
                    ctx.request_cancel()
                j.status = "cancelled"
                j.step = "Đã hủy"
                j.finished_at = time.strftime("%H:%M:%S")
                self._evict_finished_locked()
                return {"ok": True, "cancelled": True, "status": j.status}
            status_now = j.status
        if ctx is not None:
            ctx.request_cancel()
        return {"ok": True, "cancelled": True, "status": status_now}

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "id": j.id,
                    "title": j.title,
                    "kind": j.kind,
                    "status": j.status,
                    "progress": j.progress,
                    "step": j.step,
                    "created_at": j.created_at,
                    "finished_at": j.finished_at,
                }
                for jid in self._order
                if (j := self._jobs.get(jid)) is not None
            ]

    def get_job(self, job_id: str, since_log: int = 0) -> dict[str, Any] | None:
        with self._lock:
            j = self._jobs.get(job_id)
            return j.to_dict(since_log=max(0, int(since_log))) if j is not None else None


JOBS = JobManager()


def run_streaming_cmd(
    cmd: list[str],
    ctx: JobContext,
    *,
    cwd: Path | str | None = None,
    env: dict[str, str] | None = None,
    parse_jsonl_progress: bool = True,
    capture_stdout: bool = False,
    timeout_s: float = 1800.0,
    stall_timeout_s: float | None = None,
) -> tuple[int, str]:
    """Chạy tiến trình con, đọc stdout/stderr song song chống deadlock, kèm watchdog treo."""
    run_env = dict(os.environ if env is None else env)
    run_env.setdefault("PYTHONUTF8", "1")
    run_env.setdefault("PYTHONIOENCODING", "utf-8")

    ctx.log("$ " + " ".join(str(x) for x in cmd))
    proc = subprocess.Popen(
        [str(x) for x in cmd],
        cwd=str(cwd) if cwd else None,
        env=run_env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_NO_WINDOW,
    )

    out_chunks: list[str] = []
    finished = threading.Event()
    timed_out = threading.Event()
    stalled = threading.Event()
    last_activity = [time.monotonic()]

    def _on_timeout() -> None:
        if not finished.is_set() and proc.poll() is None:
            timed_out.set()
            _kill_process_tree(proc)

    def _stall_watchdog() -> None:
        if stall_timeout_s is None or stall_timeout_s <= 0:
            return
        poll_iv = max(0.05, min(0.25, stall_timeout_s / 3.0))
        while not finished.wait(timeout=poll_iv):
            if proc.poll() is not None:
                return
            idle_s = time.monotonic() - last_activity[0]
            if idle_s >= stall_timeout_s and not ctx.is_cancelled():
                stalled.set()
                ctx.log(f"⚠ Phát hiện tiến trình treo ({idle_s:.1f}s không phản hồi) — đang dọn cây tiến trình...")
                _kill_process_tree(proc)
                return

    def _read_stderr() -> None:
        if not proc.stderr:
            return
        for raw in proc.stderr:
            last_activity[0] = time.monotonic()
            line = raw.strip()
            if not line:
                continue
            if parse_jsonl_progress and line.startswith("{"):
                try:
                    evt = json.loads(line)
                    if isinstance(evt, dict) and "stage" in evt and "progress" in evt:
                        pct = int(round(float(evt["progress"]) * 100))
                        detail = str(evt.get("detail") or "").strip()
                        step = f"{evt['stage']} ({detail})" if detail else str(evt["stage"])
                        ctx.progress(pct, step)
                        continue
                except Exception:
                    pass
            ctx.log(line)

    timer = threading.Timer(timeout_s, _on_timeout)
    timer.daemon = True
    timer.start()
    ctx.attach_process(proc)
    t_err = threading.Thread(target=_read_stderr, daemon=True)
    t_err.start()
    t_watch: threading.Thread | None = None
    if stall_timeout_s is not None and stall_timeout_s > 0:
        t_watch = threading.Thread(target=_stall_watchdog, daemon=True)
        t_watch.start()
    try:
        if proc.stdout:
            for raw in proc.stdout:
                last_activity[0] = time.monotonic()
                if ctx.is_cancelled():
                    _kill_process_tree(proc)
                    proc.wait()
                    raise JobCancelled("Tác vụ đã bị hủy.")
                if capture_stdout:
                    out_chunks.append(raw)
                else:
                    s = raw.rstrip("\r\n")
                    if s:
                        ctx.log(s)
        rc = proc.wait()
        t_err.join(timeout=3.0)
        if ctx.is_cancelled():
            raise JobCancelled("Tác vụ đã bị hủy.")
    finally:
        finished.set()
        timer.cancel()
        if t_watch is not None:
            t_watch.join(timeout=1.0)
        ctx.detach_process(proc)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    if stalled.is_set():
        raise JobStalledError(f"Tiến trình bị treo (không phản hồi sau {stall_timeout_s:.1f}s).")
    if timed_out.is_set():
        raise TimeoutError(f"Lệnh vượt quá thời gian chờ ({timeout_s:.0f}s).")
    return rc, "".join(out_chunks)
