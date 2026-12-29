"""Hàng đợi sản xuất bền vững (Production Queue) trên SQLite WAL cho nZ Media System (Q2)."""
from __future__ import annotations

import contextlib
import ctypes
import hashlib
import json
import os
import sqlite3
import subprocess
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Callable, Iterator

from . import jobs as jobs_mod
from . import paths, resources

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259
_ERROR_ACCESS_DENIED = 5

# Sổ đăng ký chủ sở hữu đang sống trong cùng tiến trình (Manager + MCP mở cùng queue.sqlite).
_LIVE_OWNERS_LOCK = threading.Lock()
_LIVE_OWNERS: set[str] = set()

JOB_TERMINAL = frozenset({"done", "error", "cancelled"})
STEP_DONE_OK = frozenset({"done", "skipped"})
STEP_TERMINAL = frozenset({"done", "skipped", "error", "cancelled"})

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    project_path TEXT NOT NULL DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 3,
    status TEXT NOT NULL DEFAULT 'queued',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL,
    error TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
    owner_id TEXT NOT NULL DEFAULT '',
    owner_pid INTEGER NOT NULL DEFAULT 0,
    lease_until REAL NOT NULL DEFAULT 0,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    cancel_requested_at REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS job_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    step_key TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL,
    depends_on_json TEXT NOT NULL DEFAULT '[]',
    resource_class TEXT,
    input_hash TEXT NOT NULL DEFAULT '',
    output_path TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'queued',
    attempts INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 2,
    progress INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    handler_kind TEXT NOT NULL DEFAULT 'noop',
    payload_json TEXT NOT NULL DEFAULT '{}',
    started_at REAL,
    finished_at REAL,
    owner_id TEXT NOT NULL DEFAULT '',
    owner_pid INTEGER NOT NULL DEFAULT 0,
    lease_until REAL NOT NULL DEFAULT 0,
    UNIQUE(job_id, step_key)
);

CREATE TABLE IF NOT EXISTS job_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    step_key TEXT,
    ts REAL NOT NULL,
    level TEXT NOT NULL DEFAULT 'info',
    message TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jobs_status_prio ON jobs(status, priority, created_at);
CREATE INDEX IF NOT EXISTS idx_steps_job_pos ON job_steps(job_id, position);
CREATE INDEX IF NOT EXISTS idx_events_job ON job_events(job_id, id);
"""


def _validate_dag(steps: list[dict[str, Any]]) -> None:
    if not steps:
        raise ValueError("Danh sách bước (steps) không được rỗng.")
    keys: list[str] = []
    seen: set[str] = set()
    for idx, st in enumerate(steps):
        k = str(st.get("step_key") or "").strip()
        if not k:
            raise ValueError(f"Bước thứ {idx + 1} thiếu step_key.")
        if k in seen:
            raise ValueError(f"Trùng lặp step_key: {k}")
        seen.add(k)
        keys.append(k)

    indegree: dict[str, int] = {k: 0 for k in keys}
    adj: dict[str, list[str]] = {k: [] for k in keys}
    for st in steps:
        k = str(st["step_key"]).strip()
        deps = st.get("depends_on") or []
        if not isinstance(deps, (list, tuple)):
            raise ValueError(f"depends_on của bước '{k}' phải là danh sách.")
        for d in deps:
            ds = str(d).strip()
            if ds not in seen:
                raise ValueError(f"Bước '{k}' phụ thuộc vào step_key không tồn tại: '{ds}'.")
            adj[ds].append(k)
            indegree[k] += 1

    q = deque(k for k in keys if indegree[k] == 0)
    visited = 0
    while q:
        cur = q.popleft()
        visited += 1
        for nxt in adj[cur]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                q.append(nxt)
    if visited != len(keys):
        raise ValueError("Đồ thị phụ thuộc DAG có vòng lặp (cycle).")


def _cleanup_partial_files(output_path: str) -> list[str]:
    removed: list[str] = []
    if not output_path:
        return removed
    p = Path(output_path)
    for cand in (
        Path(str(p) + ".part"),
        Path(str(p) + ".tmp"),
        p.with_suffix(p.suffix + ".part") if p.suffix else p,
        p.with_suffix(p.suffix + ".tmp") if p.suffix else p,
    ):
        try:
            if cand != p and cand.is_file():
                cand.unlink(missing_ok=True)
                removed.append(str(cand))
        except OSError:
            pass
    return removed


def _hash_sidecar(output_path: str) -> Path:
    return Path(str(output_path) + ".nzmhash")


def _write_hash_sidecar(output_path: str, input_hash: str) -> None:
    out_p = Path(output_path)
    if not input_hash or not out_p.is_file():
        return
    try:
        st = out_p.stat()
        sidecar = _hash_sidecar(output_path)
        tmp = sidecar.with_name(sidecar.name + ".tmp")
        payload = {
            "input_hash": input_hash,
            "size": int(st.st_size),
            "mtime_ns": int(st.st_mtime_ns),
        }
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, sidecar)
    except OSError:
        pass


def _is_pid_alive(pid: int) -> bool:
    try:
        pid_int = int(pid)
    except (TypeError, ValueError):
        return False
    if pid_int <= 0:
        return False
    if os.name == "nt":
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid_int)
        if not handle:
            return ctypes.get_last_error() == _ERROR_ACCESS_DENIED
        try:
            exit_code = wintypes.DWORD(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == _STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid_int, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _is_owner_alive(owner_id: str, owner_pid: int, lease_until: float, now: float) -> bool:
    oid = str(owner_id or "").strip()
    if not oid:
        return False
    with _LIVE_OWNERS_LOCK:
        if oid in _LIVE_OWNERS:
            return True
    if owner_pid == os.getpid():
        # Cùng PID nhưng không còn trong _LIVE_OWNERS => instance đã stop()/đã đóng.
        return False
    if owner_pid > 0 and _is_pid_alive(owner_pid):
        return lease_until <= 0.0 or lease_until > now
    return False


@contextlib.contextmanager
def _write_tx(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Giao dịch ghi nguyên tử `BEGIN IMMEDIATE` chống tranh chấp giữa Manager và MCP."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise


def _migrate_schema(conn: sqlite3.Connection) -> None:
    for table in ("jobs", "job_steps"):
        cols = {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if "owner_id" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN owner_id TEXT NOT NULL DEFAULT ''")
        if "owner_pid" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN owner_pid INTEGER NOT NULL DEFAULT 0")
        if "lease_until" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN lease_until REAL NOT NULL DEFAULT 0")
    job_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    if "cancel_requested" not in job_cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0")
    if "cancel_requested_at" not in job_cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN cancel_requested_at REAL NOT NULL DEFAULT 0")


def _verify_nzm_check_output(output_path: str) -> bool:
    """Xác minh file kết quả của bước `nzm_check` là JSON hợp lệ có `kind='nzm_check_result'` và `ok=True`."""
    out_p = Path(output_path)
    if not out_p.is_file():
        return False
    try:
        raw = out_p.read_text(encoding="utf-8-sig").strip()
        if not raw.startswith("{"):
            return False
        obj = json.loads(raw)
        return (
            isinstance(obj, dict)
            and obj.get("kind") == "nzm_check_result"
            and obj.get("ok") is True
        )
    except (OSError, json.JSONDecodeError, ValueError):
        return False


def _verify_rendered_output(output_path: str) -> None:
    """Xác minh file đầu ra tồn tại, khác rỗng và đúng header container với MP4/MOV/M4V."""
    out_p = Path(output_path)
    if not out_p.is_file():
        raise RuntimeError(f"Đầu ra dự kiến không tồn tại: {out_p}")
    size = out_p.stat().st_size
    if size <= 0:
        raise RuntimeError(f"Đầu ra dự kiến rỗng (0 byte): {out_p}")
    if out_p.suffix.lower() in (".mp4", ".m4v", ".mov"):
        with open(out_p, "rb") as fh:
            header = fh.read(64)
        if b"ftyp" not in header:
            raise RuntimeError(f"File video không có header ISO BMFF hợp lệ (ftyp): {out_p}")


class StepContext:
    def __init__(
        self,
        queue: "ProductionQueue",
        job_id: str,
        step_key: str,
        payload: dict[str, Any],
        output_path: str,
        cancel_event: threading.Event,
    ) -> None:
        self._queue = queue
        self.job_id = job_id
        self.step_key = step_key
        self.payload = payload
        self.output_path = output_path
        self.cancel_event = cancel_event
        self._proc: subprocess.Popen[Any] | None = None
        self._lock = threading.Lock()

    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise jobs_mod.JobCancelled("Tác vụ đã bị hủy.")

    def log(self, message: str, level: str = "info") -> None:
        self._queue._add_event(self.job_id, self.step_key, message, level=level)

    def progress(self, percent: int) -> None:
        self._queue._update_step_progress(self.job_id, self.step_key, percent)

    def attach_process(self, proc: subprocess.Popen[Any]) -> None:
        with self._lock:
            self._proc = proc
            cancelled = self.cancel_event.is_set()
        if cancelled and proc.poll() is None:
            jobs_mod._kill_process_tree(proc)

    def detach_process(self, proc: subprocess.Popen[Any]) -> None:
        with self._lock:
            if self._proc is proc:
                self._proc = None

    def kill_active_process(self) -> None:
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            jobs_mod._kill_process_tree(proc)

    def run_cmd(
        self,
        cmd: list[str],
        *,
        cwd: str | Path | None = None,
        env: dict[str, str] | None = None,
        timeout_s: float = 1800.0,
    ) -> tuple[int, str]:
        self.check_cancelled()
        run_env = dict(os.environ if env is None else env)
        run_env.setdefault("PYTHONUTF8", "1")
        run_env.setdefault("PYTHONIOENCODING", "utf-8")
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
        self.attach_process(proc)
        out_chunks: list[str] = []
        finished = threading.Event()
        timed_out = threading.Event()

        def _on_timeout() -> None:
            if not finished.is_set() and proc.poll() is None:
                timed_out.set()
                jobs_mod._kill_process_tree(proc)

        def _read_stderr() -> None:
            if not proc.stderr:
                return
            for raw in proc.stderr:
                s = raw.strip()
                if s:
                    self.log(s)

        timer = threading.Timer(timeout_s, _on_timeout)
        timer.daemon = True
        timer.start()
        t_err = threading.Thread(target=_read_stderr, daemon=True)
        t_err.start()
        try:
            if proc.stdout:
                for raw in proc.stdout:
                    if self.is_cancelled():
                        jobs_mod._kill_process_tree(proc)
                        proc.wait()
                        raise jobs_mod.JobCancelled("Tác vụ đã bị hủy.")
                    out_chunks.append(raw)
            rc = proc.wait()
            t_err.join(timeout=2.0)
            if self.is_cancelled():
                raise jobs_mod.JobCancelled("Tác vụ đã bị hủy.")
        finally:
            finished.set()
            timer.cancel()
            if self.is_cancelled() and proc.poll() is None:
                jobs_mod._kill_process_tree(proc)
                try:
                    proc.wait(timeout=3.0)
                except Exception:
                    pass
            self.detach_process(proc)
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
        if timed_out.is_set():
            raise TimeoutError(f"Lệnh vượt quá thời gian chờ ({timeout_s:.0f}s).")
        return rc, "".join(out_chunks)


class ProductionQueue:
    """Hàng đợi sản xuất hàng loạt bền vững trên SQLite WAL có DAG, retry & khôi phục sau tắt đột ngột."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        *,
        governor: resources.ResourceGovernor | None = None,
        retry_backoff_base_s: float = 5.0,
        max_concurrent_steps: int = 2,
        auto_start: bool = False,
        lease_ttl_s: float = 15.0,
    ) -> None:
        self.db_path = Path(db_path) if db_path is not None else (paths.SYSTEM_DATA_DIR / "queue.sqlite")
        self.governor = governor if governor is not None else resources.GOVERNOR
        self.retry_backoff_base_s = float(retry_backoff_base_s)
        self.max_concurrent_steps = max(1, int(max_concurrent_steps))
        self.lease_ttl_s = max(1.0, float(lease_ttl_s))
        self.owner_id = f"pid:{os.getpid()}:q:{uuid.uuid4().hex[:8]}"
        with _LIVE_OWNERS_LOCK:
            _LIVE_OWNERS.add(self.owner_id)

        self._cond = threading.Condition(threading.RLock())
        self._stop_event = threading.Event()
        self._scheduler_thread: threading.Thread | None = None
        self._active_workers: dict[str, threading.Thread] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._active_contexts: dict[str, StepContext] = {}
        self._pause_requested: set[str] = set()
        self._handlers: dict[str, Callable[[StepContext], Any]] = {}
        self._initialized = False

        self._register_default_handlers()
        if db_path is not None or self.db_path.is_file():
            self._ensure_initialized()
        if auto_start:
            self.start()

    def _connect(self, *, autocommit: bool = False) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        kwargs: dict[str, Any] = {"timeout": 15.0}
        if autocommit:
            kwargs["isolation_level"] = None
        conn = sqlite3.connect(str(self.db_path), **kwargs)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=15000;")
        conn.execute("PRAGMA foreign_keys=ON;")
        if not self._initialized:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _ensure_initialized(self) -> None:
        with self._cond:
            if self._initialized:
                return
            with contextlib.closing(self._connect()) as conn:
                with conn:
                    conn.executescript(_SCHEMA_SQL)
                    _migrate_schema(conn)
            self._initialized = True
            self.recover_on_startup()

    def _register_default_handlers(self) -> None:
        def _noop(ctx: StepContext) -> dict[str, Any]:
            ctx.check_cancelled()
            if ctx.output_path:
                out_p = Path(ctx.output_path)
                out_p.parent.mkdir(parents=True, exist_ok=True)
                if not out_p.exists():
                    out_p.write_text("ok\n", encoding="utf-8")
            ctx.progress(100)
            return {"ok": True}

        def _nzm_check(ctx: StepContext) -> dict[str, Any]:
            exe = paths.find_nzm_exe()
            if exe is None:
                raise RuntimeError("Không tìm thấy dist\\nzm.exe.")
            timeline = str(ctx.payload.get("timeline") or "").strip()
            if not timeline:
                raw_args = [str(x) for x in (ctx.payload.get("args") or [])]
                if "check" in raw_args:
                    idx = raw_args.index("check")
                    if idx + 1 < len(raw_args):
                        timeline = str(raw_args[idx + 1]).strip()
            if not timeline:
                raise RuntimeError("Thiếu đường dẫn timeline cho bước nzm_check.")
            cwd_raw = str(ctx.payload.get("cwd") or "").strip()
            cwd_path = Path(cwd_raw) if cwd_raw else paths.ROOT_DIR
            rc, out = ctx.run_cmd([str(exe), "check", timeline, "--json"], cwd=cwd_path)
            parsed: dict[str, Any] = {}
            raw = (out or "").strip()
            if raw:
                try:
                    cand = json.loads(raw)
                    if isinstance(cand, dict):
                        parsed = cand
                except json.JSONDecodeError:
                    parsed = {}
            ok = (rc == 0) and bool(parsed) and (parsed.get("ok") is True)
            if not ok:
                if ctx.output_path:
                    try:
                        Path(ctx.output_path).unlink(missing_ok=True)
                    except OSError:
                        pass
                    try:
                        _hash_sidecar(ctx.output_path).unlink(missing_ok=True)
                    except OSError:
                        pass
                err_msg = str(parsed.get("error") or out[-300:] or f"nzm check thoát mã {rc}").strip()
                raise RuntimeError(f"nzm check thất bại (rc={rc}): {err_msg}")
            if ctx.output_path:
                out_p = Path(ctx.output_path)
                out_p.parent.mkdir(parents=True, exist_ok=True)
                tmp = out_p.with_name(out_p.name + f".{os.getpid()}.tmp")
                result_doc = {
                    "kind": "nzm_check_result",
                    "ok": True,
                    "returncode": 0,
                    "timeline": timeline,
                    "checked_at": time.time(),
                    "payload": parsed,
                }
                with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(json.dumps(result_doc, ensure_ascii=False, indent=2))
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, out_p)
            ctx.progress(100)
            return {"ok": True, "timeline": timeline, "output_path": ctx.output_path, "payload": parsed}

        def _nzm_cmd(ctx: StepContext) -> dict[str, Any]:
            exe = paths.find_nzm_exe()
            if exe is None:
                raise RuntimeError("Không tìm thấy dist\\nzm.exe.")
            args = [str(x) for x in (ctx.payload.get("args") or [])]
            cwd_raw = str(ctx.payload.get("cwd") or "").strip()
            cwd_path = Path(cwd_raw) if cwd_raw else paths.ROOT_DIR
            rc, out = ctx.run_cmd([str(exe), *args], cwd=cwd_path)
            if rc != 0:
                raise RuntimeError(f"nzm thoát mã {rc}: {out[-300:]}")
            if ctx.output_path and ctx.payload.get("verify_output", True):
                _verify_rendered_output(ctx.output_path)
            ctx.progress(100)
            return {"ok": True, "stdout": out[-1000:], "output_path": ctx.output_path}

        def _python_tool(ctx: StepContext) -> dict[str, Any]:
            py = paths.find_zero_torch_python()
            script = str(ctx.payload.get("script") or "").strip()
            if py is None or not script:
                raise RuntimeError("Thiếu Python hoặc đường dẫn script.")
            sp = Path(script)
            if not sp.is_absolute():
                sp = paths.ROOT_DIR / sp
            args = [str(x) for x in (ctx.payload.get("args") or [])]
            rc, out = ctx.run_cmd([str(py), str(sp), *args], cwd=paths.ROOT_DIR)
            if rc != 0:
                raise RuntimeError(f"{sp.name} thoát mã {rc}: {out[-300:]}")
            ctx.progress(100)
            return {"ok": True, "stdout": out[-1000:]}

        self._handlers["noop"] = _noop
        self._handlers["nzm_check"] = _nzm_check
        self._handlers["nzm_cmd"] = _nzm_cmd
        self._handlers["python_tool"] = _python_tool

    def register_handler(self, kind: str, fn: Callable[[StepContext], Any]) -> None:
        with self._cond:
            self._handlers[str(kind)] = fn

    def start(self) -> None:
        self._ensure_initialized()
        with _LIVE_OWNERS_LOCK:
            _LIVE_OWNERS.add(self.owner_id)
        with self._cond:
            if self._scheduler_thread is not None and self._scheduler_thread.is_alive():
                return
            self._stop_event.clear()
            t = threading.Thread(target=self._scheduler_loop, name="nzm-prod-queue", daemon=True)
            self._scheduler_thread = t
            t.start()

    def stop(self, timeout_s: float = 3.0) -> None:
        with self._cond:
            self._stop_event.set()
            for ev in self._cancel_events.values():
                ev.set()
            for ctx in self._active_contexts.values():
                ctx.kill_active_process()
            self._cond.notify_all()
            sched = self._scheduler_thread
            workers = list(self._active_workers.values())
        if sched is not None and sched.is_alive():
            sched.join(timeout=timeout_s)
        for w in workers:
            if w.is_alive():
                w.join(timeout=timeout_s)
        with _LIVE_OWNERS_LOCK:
            _LIVE_OWNERS.discard(self.owner_id)

    def _refresh_lease(self, job_id: str, step_id: int) -> None:
        if not self._initialized:
            return
        lease = time.time() + self.lease_ttl_s
        try:
            with contextlib.closing(self._connect()) as conn:
                with conn:
                    conn.execute(
                        "UPDATE job_steps SET lease_until=? WHERE id=? AND owner_id=?",
                        (lease, step_id, self.owner_id),
                    )
                    conn.execute(
                        "UPDATE jobs SET lease_until=?, updated_at=? WHERE id=? AND owner_id=?",
                        (lease, time.time(), job_id, self.owner_id),
                    )
        except sqlite3.Error:
            pass

    def recover_on_startup(self) -> dict[str, Any]:
        """Chỉ khôi phục các bước/job mồ côi khi chủ sở hữu cũ đã dừng hoặc hết lease."""
        now = time.time()
        recovered_jobs: set[str] = set()
        cleaned_files: list[str] = []
        with contextlib.closing(self._connect(autocommit=True)) as conn:
            with _write_tx(conn):
                stuck_steps = conn.execute(
                    "SELECT id, job_id, step_key, output_path, owner_id, owner_pid, lease_until "
                    "FROM job_steps WHERE status IN ('running', 'waiting_resource')"
                ).fetchall()
                for row in stuck_steps:
                    if _is_owner_alive(
                        str(row["owner_id"] or ""),
                        int(row["owner_pid"] or 0),
                        float(row["lease_until"] or 0.0),
                        now,
                    ):
                        # Phiên khác vẫn đang chạy hợp lệ — TUYỆT ĐỐI không đụng trạng thái hay file .part!
                        continue
                    cleaned = _cleanup_partial_files(row["output_path"])
                    cleaned_files.extend(cleaned)
                    conn.execute(
                        "UPDATE job_steps SET status='interrupted', error=?, owner_id='', owner_pid=0, lease_until=0 "
                        "WHERE id=?",
                        ("Bị gián đoạn do khởi động lại.", row["id"]),
                    )
                    conn.execute(
                        "INSERT INTO job_events(job_id, step_key, ts, level, message) VALUES(?,?,?,?,?)",
                        (row["job_id"], row["step_key"], now, "warn", "Phát hiện bước bị gián đoạn khi khởi động lại."),
                    )
                    recovered_jobs.add(row["job_id"])

                stuck_jobs = conn.execute(
                    "SELECT id, owner_id, owner_pid, lease_until FROM jobs "
                    "WHERE status IN ('running', 'waiting_resource')"
                ).fetchall()
                for row in stuck_jobs:
                    if _is_owner_alive(
                        str(row["owner_id"] or ""),
                        int(row["owner_pid"] or 0),
                        float(row["lease_until"] or 0.0),
                        now,
                    ):
                        continue
                    active_cnt = conn.execute(
                        "SELECT COUNT(*) AS cnt FROM job_steps "
                        "WHERE job_id=? AND status IN ('running', 'waiting_resource')",
                        (row["id"],),
                    ).fetchone()["cnt"]
                    if int(active_cnt) == 0:
                        recovered_jobs.add(row["id"])

                for jid in recovered_jobs:
                    jrow = conn.execute(
                        "SELECT status, cancel_requested FROM jobs WHERE id=?",
                        (jid,),
                    ).fetchone()
                    if jrow is not None and (
                        str(jrow["status"] or "") == "cancelling" or int(jrow["cancel_requested"] or 0) != 0
                    ):
                        conn.execute(
                            "UPDATE job_steps SET status='cancelled', finished_at=?, error='Đã hủy khi chủ tác vụ dừng.', "
                            "owner_id='', owner_pid=0, lease_until=0 "
                            "WHERE job_id=? AND status NOT IN ('done','skipped','error')",
                            (now, jid),
                        )
                        conn.execute(
                            "UPDATE jobs SET status='cancelled', updated_at=?, finished_at=?, error='Đã hủy.', "
                            "owner_id='', owner_pid=0, lease_until=0 WHERE id=?",
                            (now, now, jid),
                        )
                    else:
                        conn.execute(
                            "UPDATE jobs SET status='interrupted', updated_at=?, error=?, owner_id='', owner_pid=0, lease_until=0 "
                            "WHERE id=?",
                            (now, "Bị gián đoạn do khởi động lại — có thể Tiếp tục.", jid),
                        )
        return {"recovered_jobs": sorted(recovered_jobs), "cleaned_files": cleaned_files}

    def _add_event(self, job_id: str, step_key: str | None, message: str, level: str = "info") -> None:
        if not self._initialized:
            return
        with contextlib.closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    "INSERT INTO job_events(job_id, step_key, ts, level, message) VALUES(?,?,?,?,?)",
                    (job_id, step_key, time.time(), level, str(message)),
                )

    def _update_step_progress(self, job_id: str, step_key: str, percent: int) -> None:
        pct = max(0, min(100, int(percent)))
        now = time.time()
        with contextlib.closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    "UPDATE job_steps SET progress=? WHERE job_id=? AND step_key=?",
                    (pct, job_id, step_key),
                )
                conn.execute("UPDATE jobs SET updated_at=? WHERE id=?", (now, job_id))

    def _is_step_valid_for_skip(self, conn: sqlite3.Connection, project_path: str, step_row: sqlite3.Row) -> bool:
        out_path = str(step_row["output_path"] or "").strip()
        in_hash = str(step_row["input_hash"] or "").strip()
        if not out_path or not in_hash:
            return False
        op = Path(out_path)
        if not op.is_file():
            return False
        try:
            st = op.stat()
        except OSError:
            return False
        if st.st_size <= 0:
            return False
        payload = json.loads(step_row["payload_json"] or "{}")
        handler_kind = str(step_row["handler_kind"] or "")
        if handler_kind == "nzm_check":
            if not _verify_nzm_check_output(out_path):
                return False
        elif handler_kind == "nzm_cmd" and payload.get("verify_output", True):
            try:
                _verify_rendered_output(out_path)
            except Exception:
                return False
        if str(payload.get("expected_valid_hash") or "") == in_hash:
            return True
        sidecar = _hash_sidecar(out_path)
        if sidecar.is_file():
            # Sidecar là nguồn sự thật của file hiện đang nằm trên đĩa — không fallback về lịch sử cũ nếu lệch!
            try:
                raw = sidecar.read_text(encoding="utf-8").strip()
                if raw.startswith("{"):
                    obj = json.loads(raw)
                    return (
                        isinstance(obj, dict)
                        and str(obj.get("input_hash") or "") == in_hash
                        and int(obj.get("size", -1)) == int(st.st_size)
                    )
                return raw == in_hash
            except (OSError, json.JSONDecodeError, ValueError):
                return False
        # Chỉ khi không có sidecar: kiểm tra lần chạy GẦN NHẤT đã ghi `output_path` (tránh lỗi 30→25→30).
        prev = conn.execute(
            "SELECT s.input_hash FROM job_steps s "
            "WHERE s.output_path=? AND s.status IN ('done', 'skipped') AND s.job_id != ? "
            "ORDER BY COALESCE(s.finished_at, 0) DESC, s.id DESC LIMIT 1",
            (out_path, step_row["job_id"]),
        ).fetchone()
        return prev is not None and str(prev["input_hash"] or "") == in_hash

    def submit(
        self,
        title: str,
        steps: list[dict[str, Any]],
        *,
        project_path: str = "",
        priority: int = 3,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._ensure_initialized()
        _validate_dag(steps)
        prio = max(1, min(5, int(priority)))
        job_id = uuid.uuid4().hex[:12]
        now = time.time()
        with contextlib.closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    "INSERT INTO jobs(id, title, project_path, priority, status, created_at, updated_at, meta_json) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (
                        job_id,
                        str(title or "Công việc không tên").strip(),
                        str(project_path or ""),
                        prio,
                        "queued",
                        now,
                        now,
                        json.dumps(meta or {}, ensure_ascii=False),
                    ),
                )
                for pos, st in enumerate(steps):
                    rc = st.get("resource_class")
                    if rc is not None:
                        rc = str(rc).strip() or None
                    conn.execute(
                        "INSERT INTO job_steps("
                        "job_id, step_key, title, position, depends_on_json, resource_class, "
                        "input_hash, output_path, status, max_retries, handler_kind, payload_json"
                        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            job_id,
                            str(st["step_key"]).strip(),
                            str(st.get("title") or st["step_key"]).strip(),
                            pos,
                            json.dumps(list(st.get("depends_on") or []), ensure_ascii=False),
                            rc,
                            str(st.get("input_hash") or ""),
                            str(st.get("output_path") or ""),
                            "queued",
                            max(0, int(st.get("max_retries", 2))),
                            str(st.get("handler_kind") or "noop"),
                            json.dumps(st.get("payload") or {}, ensure_ascii=False),
                        ),
                    )
                conn.execute(
                    "INSERT INTO job_events(job_id, step_key, ts, level, message) VALUES(?,?,?,?,?)",
                    (job_id, None, now, "info", f"Đã đưa vào hàng đợi ({len(steps)} bước, ưu tiên P{prio})."),
                )
        self.start()
        with self._cond:
            self._cond.notify_all()
        job = self.get_job(job_id)
        assert job is not None
        return job

    def _pick_ready_step(self) -> tuple[sqlite3.Row, str] | None:
        now = time.time()
        # Lấy snapshot trạng thái trong bộ nhớ TRƯỚC khi mở giao dịch SQLite để tránh đảo thứ tự khóa.
        with self._cond:
            busy_ids = set(self._active_workers.keys()) | set(self._pause_requested)
        with contextlib.closing(self._connect(autocommit=True)) as conn:
            with _write_tx(conn):
                job_rows = conn.execute(
                    "SELECT id, project_path, status FROM jobs "
                    "WHERE status IN ('queued', 'running') AND COALESCE(cancel_requested, 0) = 0 "
                    "ORDER BY priority ASC, created_at ASC"
                ).fetchall()
                for jr in job_rows:
                    jid = jr["id"]
                    if jid in busy_ids:
                        continue
                    step_rows = conn.execute(
                        "SELECT * FROM job_steps WHERE job_id=? ORDER BY position ASC",
                        (jid,),
                    ).fetchall()
                    # Chặn 2 phiên chạy trùng cùng một job nếu phiên kia đang giữ bước sống.
                    if any(
                        sr["status"] in ("running", "waiting_resource")
                        and _is_owner_alive(
                            str(sr["owner_id"] or ""),
                            int(sr["owner_pid"] or 0),
                            float(sr["lease_until"] or 0.0),
                            now,
                        )
                        for sr in step_rows
                    ):
                        continue
                    status_by_key = {sr["step_key"]: sr["status"] for sr in step_rows}
                    for sr in step_rows:
                        if sr["status"] != "queued":
                            continue
                        deps = json.loads(sr["depends_on_json"] or "[]")
                        if all(status_by_key.get(d) in STEP_DONE_OK for d in deps):
                            if self._is_step_valid_for_skip(conn, jr["project_path"], sr):
                                conn.execute(
                                    "UPDATE job_steps SET status='skipped', progress=100, finished_at=?, "
                                    "owner_id='', owner_pid=0, lease_until=0 WHERE id=?",
                                    (now, sr["id"]),
                                )
                                conn.execute(
                                    "INSERT INTO job_events(job_id, step_key, ts, level, message) VALUES(?,?,?,?,?)",
                                    (jid, sr["step_key"], now, "info", "Bỏ qua (đầu ra còn hợp lệ theo input_hash)."),
                                )
                                conn.execute("UPDATE jobs SET updated_at=? WHERE id=?", (now, jid))
                                status_by_key[sr["step_key"]] = "skipped"
                                continue
                            # Nhận quyền thực thi nguyên tử trước khi nhả transaction.
                            claim_status = "waiting_resource" if sr["resource_class"] else "running"
                            lease = now + self.lease_ttl_s
                            cur = conn.execute(
                                "UPDATE job_steps SET status=?, owner_id=?, owner_pid=?, lease_until=? "
                                "WHERE id=? AND status='queued'",
                                (claim_status, self.owner_id, os.getpid(), lease, sr["id"]),
                            )
                            if cur.rowcount != 1:
                                continue
                            conn.execute(
                                "UPDATE jobs SET status=?, owner_id=?, owner_pid=?, lease_until=?, updated_at=? "
                                "WHERE id=?",
                                (claim_status, self.owner_id, os.getpid(), lease, now, jid),
                            )
                            return sr, jr["project_path"]
                    # Nếu tất cả bước đã xong/skip thì chốt job done
                    if step_rows and all(sr["status"] in STEP_DONE_OK for sr in step_rows):
                        conn.execute(
                            "UPDATE jobs SET status='done', updated_at=?, finished_at=?, "
                            "owner_id='', owner_pid=0, lease_until=0 WHERE id=?",
                            (now, now, jid),
                        )
                        conn.execute(
                            "INSERT INTO job_events(job_id, step_key, ts, level, message) VALUES(?,?,?,?,?)",
                            (jid, None, now, "info", "✓ Hoàn tất toàn bộ các bước."),
                        )
        return None

    def _scheduler_loop(self) -> None:
        while not self._stop_event.is_set():
            dispatched = False
            with self._cond:
                for jid, wt in list(self._active_workers.items()):
                    if not wt.is_alive():
                        self._active_workers.pop(jid, None)
                can_dispatch = len(self._active_workers) < self.max_concurrent_steps
            if can_dispatch:
                picked = self._pick_ready_step()
                if picked is not None:
                    step_row, _proj = picked
                    jid = step_row["job_id"]
                    skey = step_row["step_key"]
                    cancel_ev = threading.Event()
                    t = threading.Thread(
                        target=self._run_step_worker,
                        args=(step_row, cancel_ev),
                        name=f"nzm-q-{jid[:6]}-{skey}",
                        daemon=True,
                    )
                    with self._cond:
                        self._active_workers[jid] = t
                        self._cancel_events[jid] = cancel_ev
                    t.start()
                    dispatched = True
            if not dispatched:
                with self._cond:
                    self._cond.wait(timeout=0.15)

    def _check_owned_and_not_cancelled(
        self,
        conn: sqlite3.Connection,
        job_id: str,
        step_id: int,
    ) -> tuple[bool, bool]:
        """Kiểm tra bước/job vẫn thuộc `self.owner_id` và chưa có yêu cầu hủy."""
        jrow = conn.execute(
            "SELECT status, owner_id, cancel_requested FROM jobs WHERE id=?",
            (job_id,),
        ).fetchone()
        srow = conn.execute(
            "SELECT status, owner_id FROM job_steps WHERE id=?",
            (step_id,),
        ).fetchone()
        if jrow is None or srow is None:
            return False, True
        cancel_req = (
            int(jrow["cancel_requested"] or 0) != 0
            or str(jrow["status"] or "") in ("cancelled", "cancelling")
            or str(srow["status"] or "") == "cancelled"
        )
        still_owned = (
            str(srow["owner_id"] or "") == self.owner_id
            and str(jrow["owner_id"] or "") == self.owner_id
            and str(srow["status"] or "") in ("running", "waiting_resource")
        )
        return still_owned, cancel_req

    def _run_step_worker(self, step_row: sqlite3.Row, cancel_ev: threading.Event) -> None:
        jid = step_row["job_id"]
        skey = step_row["step_key"]
        step_id = step_row["id"]
        resource_class = step_row["resource_class"]
        handler_kind = step_row["handler_kind"]
        payload = json.loads(step_row["payload_json"] or "{}")
        out_path = str(step_row["output_path"] or "")
        in_hash = str(step_row["input_hash"] or "")
        max_retries = int(step_row["max_retries"])
        attempts = int(step_row["attempts"])

        ctx = StepContext(self, jid, skey, payload, out_path, cancel_ev)
        with self._cond:
            self._active_contexts[jid] = ctx
            handler = self._handlers.get(handler_kind)

        lease_id: str | None = None
        hb_stop = threading.Event()

        def _heartbeat_loop() -> None:
            lease_interval = max(0.2, min(4.0, self.lease_ttl_s / 3.0))
            last_lease_ts = time.monotonic()
            while not hb_stop.wait(0.04):
                if self._stop_event.is_set() or cancel_ev.is_set():
                    break
                try:
                    with contextlib.closing(self._connect()) as conn:
                        jrow = conn.execute(
                            "SELECT status, owner_id, cancel_requested FROM jobs WHERE id=?",
                            (jid,),
                        ).fetchone()
                        if (
                            jrow is None
                            or int(jrow["cancel_requested"] or 0) != 0
                            or str(jrow["status"] or "") in ("cancelled", "cancelling")
                            or (str(jrow["owner_id"] or "") and str(jrow["owner_id"] or "") != self.owner_id)
                        ):
                            cancel_ev.set()
                            ctx.kill_active_process()
                            break
                except sqlite3.Error:
                    pass
                now_m = time.monotonic()
                if now_m - last_lease_ts >= lease_interval:
                    self._refresh_lease(jid, step_id)
                    last_lease_ts = now_m

        hb_thread = threading.Thread(target=_heartbeat_loop, name=f"nzm-hb-{jid[:6]}", daemon=True)
        hb_thread.start()
        try:
            if cancel_ev.is_set() or self._stop_event.is_set():
                raise jobs_mod.JobCancelled("Tác vụ đã bị hủy.")
            if handler is None:
                raise RuntimeError(f"Chưa đăng ký handler cho loại bước '{handler_kind}'.")

            if resource_class:
                now = time.time()
                lease = now + self.lease_ttl_s
                with contextlib.closing(self._connect(autocommit=True)) as conn:
                    with _write_tx(conn):
                        still_owned, cancel_req = self._check_owned_and_not_cancelled(conn, jid, step_id)
                        if cancel_req:
                            raise jobs_mod.JobCancelled("Tác vụ đã bị hủy.")
                        if not still_owned:
                            return
                        conn.execute(
                            "UPDATE job_steps SET status='waiting_resource', owner_id=?, owner_pid=?, lease_until=? WHERE id=? AND owner_id=?",
                            (self.owner_id, os.getpid(), lease, step_id, self.owner_id),
                        )
                        conn.execute(
                            "UPDATE jobs SET status='waiting_resource', owner_id=?, owner_pid=?, lease_until=?, updated_at=? WHERE id=? AND owner_id=?",
                            (self.owner_id, os.getpid(), lease, now, jid, self.owner_id),
                        )
                try:
                    ls = self.governor.acquire(
                        resource_class,
                        owner=f"queue:{jid}:{skey}",
                        cancel_event=cancel_ev,
                        on_wait=lambda rc: self._add_event(jid, skey, f"Đang chờ slot tài nguyên {rc}..."),
                    )
                    lease_id = ls.id
                except resources.ResourceCancelled as exc:
                    raise jobs_mod.JobCancelled(str(exc)) from exc

            while True:
                if cancel_ev.is_set() or self._stop_event.is_set():
                    raise jobs_mod.JobCancelled("Tác vụ đã bị hủy.")
                attempts += 1
                t0 = time.monotonic()
                now = time.time()
                lease = now + self.lease_ttl_s
                with contextlib.closing(self._connect(autocommit=True)) as conn:
                    with _write_tx(conn):
                        still_owned, cancel_req = self._check_owned_and_not_cancelled(conn, jid, step_id)
                        if cancel_req:
                            raise jobs_mod.JobCancelled("Tác vụ đã bị hủy.")
                        if not still_owned:
                            return
                        conn.execute(
                            "UPDATE job_steps SET status='running', attempts=?, started_at=?, error='', "
                            "owner_id=?, owner_pid=?, lease_until=? WHERE id=? AND owner_id=?",
                            (attempts, now, self.owner_id, os.getpid(), lease, step_id, self.owner_id),
                        )
                        conn.execute(
                            "UPDATE jobs SET status='running', started_at=COALESCE(started_at, ?), updated_at=?, "
                            "owner_id=?, owner_pid=?, lease_until=? WHERE id=? AND owner_id=?",
                            (now, now, self.owner_id, os.getpid(), lease, jid, self.owner_id),
                        )
                # Xóa sidecar cũ ngay trước khi chạy lại để lỗi giữa chừng không để lại hash cũ.
                if out_path:
                    try:
                        _hash_sidecar(out_path).unlink(missing_ok=True)
                    except OSError:
                        pass
                self._add_event(jid, skey, f"Bắt đầu bước '{skey}' (lần {attempts}).")
                try:
                    handler(ctx)
                    if cancel_ev.is_set():
                        raise jobs_mod.JobCancelled("Tác vụ đã bị hủy.")
                    dur_ms = int(round((time.monotonic() - t0) * 1000))
                    fin = time.time()
                    with contextlib.closing(self._connect(autocommit=True)) as conn:
                        with _write_tx(conn):
                            still_owned, cancel_req = self._check_owned_and_not_cancelled(conn, jid, step_id)
                            if cancel_req:
                                raise jobs_mod.JobCancelled("Tác vụ đã bị hủy.")
                            if not still_owned:
                                return
                            conn.execute(
                                "UPDATE job_steps SET status='done', progress=100, duration_ms=?, finished_at=?, "
                                "owner_id='', owner_pid=0, lease_until=0 WHERE id=? AND owner_id=?",
                                (dur_ms, fin, step_id, self.owner_id),
                            )
                            conn.execute(
                                "UPDATE jobs SET updated_at=? WHERE id=? AND owner_id=?",
                                (fin, jid, self.owner_id),
                            )
                    # Chỉ ghi sidecar SAU KHI giao dịch chốt `done` thành công.
                    if out_path and in_hash:
                        _write_hash_sidecar(out_path, in_hash)
                    self._add_event(jid, skey, f"✓ Hoàn tất '{skey}' ({dur_ms} ms).")
                    break
                except jobs_mod.JobCancelled:
                    raise
                except Exception as exc:
                    dur_ms = int(round((time.monotonic() - t0) * 1000))
                    self._add_event(jid, skey, f"✗ Lỗi ở '{skey}' (lần {attempts}): {exc}", level="error")
                    if attempts <= max_retries and not cancel_ev.is_set() and not self._stop_event.is_set():
                        backoff = self.retry_backoff_base_s * (2 ** max(0, attempts - 1))
                        self._add_event(jid, skey, f"Sẽ thử lại '{skey}' sau {backoff:.2f}s...", level="warn")
                        if cancel_ev.wait(timeout=backoff) or self._stop_event.is_set():
                            raise jobs_mod.JobCancelled("Tác vụ đã bị hủy khi chờ thử lại.")
                        continue
                    fin = time.time()
                    with contextlib.closing(self._connect(autocommit=True)) as conn:
                        with _write_tx(conn):
                            still_owned, cancel_req = self._check_owned_and_not_cancelled(conn, jid, step_id)
                            if cancel_req:
                                raise jobs_mod.JobCancelled("Tác vụ đã bị hủy.")
                            if not still_owned:
                                return
                            conn.execute(
                                "UPDATE job_steps SET status='error', duration_ms=?, finished_at=?, error=?, "
                                "owner_id='', owner_pid=0, lease_until=0 WHERE id=? AND owner_id=?",
                                (dur_ms, fin, str(exc), step_id, self.owner_id),
                            )
                            conn.execute(
                                "UPDATE jobs SET status='error', updated_at=?, finished_at=?, error=?, "
                                "owner_id='', owner_pid=0, lease_until=0 WHERE id=? AND owner_id=?",
                                (fin, fin, f"Bước '{skey}' lỗi: {exc}", jid, self.owner_id),
                            )
                    return

            # Sau khi bước xong: kiểm tra hủy, pause hoặc hoàn tất toàn job
            now = time.time()
            with self._cond:
                paused = jid in self._pause_requested
                if paused:
                    self._pause_requested.discard(jid)
            with contextlib.closing(self._connect(autocommit=True)) as conn:
                with _write_tx(conn):
                    jrow = conn.execute(
                        "SELECT status, owner_id, cancel_requested FROM jobs WHERE id=?",
                        (jid,),
                    ).fetchone()
                    if jrow is None:
                        return
                    if int(jrow["cancel_requested"] or 0) != 0 or str(jrow["status"] or "") in ("cancelled", "cancelling"):
                        raise jobs_mod.JobCancelled("Tác vụ đã bị hủy.")
                    if str(jrow["owner_id"] or "") != self.owner_id:
                        return
                    rem = conn.execute(
                        "SELECT status FROM job_steps WHERE job_id=?",
                        (jid,),
                    ).fetchall()
                    if rem and all(r["status"] in STEP_DONE_OK for r in rem):
                        conn.execute(
                            "UPDATE jobs SET status='done', updated_at=?, finished_at=?, "
                            "owner_id='', owner_pid=0, lease_until=0 WHERE id=? AND owner_id=? AND cancel_requested=0",
                            (now, now, jid, self.owner_id),
                        )
                        conn.execute(
                            "INSERT INTO job_events(job_id, step_key, ts, level, message) VALUES(?,?,?,?,?)",
                            (jid, None, now, "info", "✓ Hoàn tất toàn bộ các bước."),
                        )
                    elif paused:
                        conn.execute(
                            "UPDATE jobs SET status='paused', updated_at=?, "
                            "owner_id='', owner_pid=0, lease_until=0 WHERE id=? AND owner_id=? AND cancel_requested=0",
                            (now, jid, self.owner_id),
                        )
                        conn.execute(
                            "INSERT INTO job_events(job_id, step_key, ts, level, message) VALUES(?,?,?,?,?)",
                            (jid, skey, now, "warn", "Đã tạm dừng sau khi hoàn tất bước hiện tại."),
                        )
                    else:
                        conn.execute(
                            "UPDATE jobs SET status='queued', updated_at=?, "
                            "owner_id='', owner_pid=0, lease_until=0 WHERE id=? AND owner_id=? AND cancel_requested=0",
                            (now, jid, self.owner_id),
                        )
        except jobs_mod.JobCancelled:
            ctx.kill_active_process()
            if out_path:
                try:
                    _hash_sidecar(out_path).unlink(missing_ok=True)
                except OSError:
                    pass
            if not self._stop_event.is_set():
                now = time.time()
                with contextlib.closing(self._connect(autocommit=True)) as conn:
                    with _write_tx(conn):
                        jrow = conn.execute(
                            "SELECT status, owner_id, cancel_requested FROM jobs WHERE id=?",
                            (jid,),
                        ).fetchone()
                        if jrow is not None and str(jrow["status"] or "") not in ("done", "error"):
                            if str(jrow["owner_id"] or "") == self.owner_id or int(jrow["cancel_requested"] or 0) != 0:
                                conn.execute(
                                    "UPDATE job_steps SET status='cancelled', finished_at=?, "
                                    "owner_id='', owner_pid=0, lease_until=0 "
                                    "WHERE job_id=? AND status NOT IN ('done','skipped','error') "
                                    "AND (owner_id=? OR owner_id='')",
                                    (now, jid, self.owner_id),
                                )
                                conn.execute(
                                    "UPDATE jobs SET status='cancelled', updated_at=?, finished_at=?, "
                                    "owner_id='', owner_pid=0, lease_until=0 WHERE id=? "
                                    "AND status NOT IN ('done','error')",
                                    (now, now, jid),
                                )
                                conn.execute(
                                    "INSERT INTO job_events(job_id, step_key, ts, level, message) VALUES(?,?,?,?,?)",
                                    (jid, skey, now, "warn", "⊘ Chủ tác vụ đã dừng tiến trình và xác nhận hủy."),
                                )
        finally:
            hb_stop.set()
            hb_thread.join(timeout=1.0)
            if lease_id is not None:
                self.governor.release(lease_id)
            with self._cond:
                self._active_contexts.pop(jid, None)
                self._cancel_events.pop(jid, None)
                self._active_workers.pop(jid, None)
                self._cond.notify_all()

    def pause_job(self, job_id: str) -> dict[str, Any] | None:
        self._ensure_initialized()
        now = time.time()
        with self._cond:
            with contextlib.closing(self._connect()) as conn:
                row = conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
                if row is None:
                    return None
                st = row["status"]
                if st in JOB_TERMINAL or st == "paused":
                    return self.get_job(job_id)
                if job_id in self._active_workers:
                    self._pause_requested.add(job_id)
                    with conn:
                        conn.execute(
                            "INSERT INTO job_events(job_id, step_key, ts, level, message) VALUES(?,?,?,?,?)",
                            (job_id, None, now, "warn", "Đã yêu cầu tạm dừng sau khi bước hiện tại kết thúc."),
                        )
                else:
                    with conn:
                        conn.execute(
                            "UPDATE jobs SET status='paused', updated_at=? WHERE id=?",
                            (now, job_id),
                        )
                        conn.execute(
                            "INSERT INTO job_events(job_id, step_key, ts, level, message) VALUES(?,?,?,?,?)",
                            (job_id, None, now, "warn", "Đã tạm dừng công việc."),
                        )
        return self.get_job(job_id)

    def resume_job(self, job_id: str) -> dict[str, Any] | None:
        self._ensure_initialized()
        now = time.time()
        with self._cond:
            self._pause_requested.discard(job_id)
            with contextlib.closing(self._connect()) as conn:
                row = conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
                if row is None:
                    return None
                if row["status"] in ("done", "cancelled"):
                    return self.get_job(job_id)
                with conn:
                    interrupted = conn.execute(
                        "SELECT id, output_path FROM job_steps WHERE job_id=? AND status IN ('interrupted', 'paused')",
                        (job_id,),
                    ).fetchall()
                    for sr in interrupted:
                        _cleanup_partial_files(sr["output_path"])
                        conn.execute(
                            "UPDATE job_steps SET status='queued', error='', owner_id='', owner_pid=0, lease_until=0 WHERE id=?",
                            (sr["id"],),
                        )
                    conn.execute(
                        "UPDATE jobs SET status='queued', updated_at=?, error='', owner_id='', owner_pid=0, lease_until=0, "
                        "cancel_requested=0, cancel_requested_at=0 WHERE id=?",
                        (now, job_id),
                    )
                    conn.execute(
                        "INSERT INTO job_events(job_id, step_key, ts, level, message) VALUES(?,?,?,?,?)",
                        (job_id, None, now, "info", "▶ Đã tiếp tục công việc."),
                    )
        self.start()
        with self._cond:
            self._cond.notify_all()
        return self.get_job(job_id)

    def retry_job(self, job_id: str) -> dict[str, Any] | None:
        self._ensure_initialized()
        now = time.time()
        with self._cond:
            self._pause_requested.discard(job_id)
            with contextlib.closing(self._connect()) as conn:
                row = conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
                if row is None:
                    return None
                with conn:
                    reset_rows = conn.execute(
                        "SELECT id, output_path FROM job_steps "
                        "WHERE job_id=? AND status IN ('error', 'cancelled', 'interrupted', 'paused')",
                        (job_id,),
                    ).fetchall()
                    for sr in reset_rows:
                        _cleanup_partial_files(sr["output_path"])
                        conn.execute(
                            "UPDATE job_steps SET status='queued', attempts=0, progress=0, error='', owner_id='', owner_pid=0, lease_until=0 WHERE id=?",
                            (sr["id"],),
                        )
                    conn.execute(
                        "UPDATE jobs SET status='queued', updated_at=?, finished_at=NULL, error='', owner_id='', owner_pid=0, lease_until=0, "
                        "cancel_requested=0, cancel_requested_at=0 WHERE id=?",
                        (now, job_id),
                    )
                    conn.execute(
                        "INSERT INTO job_events(job_id, step_key, ts, level, message) VALUES(?,?,?,?,?)",
                        (job_id, None, now, "info", "↻ Đã xếp hàng thử lại từ bước lỗi/chưa xong."),
                    )
        self.start()
        with self._cond:
            self._cond.notify_all()
        return self.get_job(job_id)

    def cancel_job(self, job_id: str, *, wait_confirm_s: float = 5.0) -> dict[str, Any] | None:
        self._ensure_initialized()
        now = time.time()
        with self._cond:
            self._pause_requested.discard(job_id)
            ev = self._cancel_events.get(job_id)
            ctx = self._active_contexts.get(job_id)
            worker_t = self._active_workers.get(job_id)
            if ev is not None:
                ev.set()
            if ctx is not None:
                ctx.kill_active_process()

        wait_remote = False
        remote_owner_id = ""
        remote_owner_pid = 0
        remote_lease = 0.0
        with contextlib.closing(self._connect(autocommit=True)) as conn:
            with _write_tx(conn):
                row = conn.execute(
                    "SELECT status, owner_id, owner_pid, lease_until FROM jobs WHERE id=?",
                    (job_id,),
                ).fetchone()
                if row is None:
                    return None
                if row["status"] in JOB_TERMINAL:
                    return self.get_job(job_id)
                active_steps = conn.execute(
                    "SELECT owner_id, owner_pid, lease_until FROM job_steps "
                    "WHERE job_id=? AND status IN ('running', 'waiting_resource')",
                    (job_id,),
                ).fetchall()
                for sr in active_steps:
                    oid = str(sr["owner_id"] or "")
                    opid = int(sr["owner_pid"] or 0)
                    olease = float(sr["lease_until"] or 0.0)
                    if oid and oid != self.owner_id and _is_owner_alive(oid, opid, olease, now):
                        wait_remote = True
                        remote_owner_id = oid
                        remote_owner_pid = opid
                        remote_lease = olease
                        break
                if not wait_remote:
                    j_oid = str(row["owner_id"] or "")
                    j_pid = int(row["owner_pid"] or 0)
                    j_lease = float(row["lease_until"] or 0.0)
                    if j_oid and j_oid != self.owner_id and _is_owner_alive(j_oid, j_pid, j_lease, now):
                        wait_remote = True
                        remote_owner_id = j_oid
                        remote_owner_pid = j_pid
                        remote_lease = j_lease

                if wait_remote:
                    conn.execute(
                        "UPDATE jobs SET cancel_requested=1, cancel_requested_at=?, status='cancelling', updated_at=? "
                        "WHERE id=? AND status NOT IN ('done','error','cancelled')",
                        (now, now, job_id),
                    )
                    conn.execute(
                        "INSERT INTO job_events(job_id, step_key, ts, level, message) VALUES(?,?,?,?,?)",
                        (job_id, None, now, "warn", "⊘ Đã lưu yêu cầu hủy; đang chờ chủ tác vụ dừng tiến trình."),
                    )
                else:
                    conn.execute(
                        "UPDATE job_steps SET status='cancelled', finished_at=?, owner_id='', owner_pid=0, lease_until=0 "
                        "WHERE job_id=? AND status NOT IN ('done','skipped','error')",
                        (now, job_id),
                    )
                    conn.execute(
                        "UPDATE jobs SET cancel_requested=1, cancel_requested_at=?, status='cancelled', updated_at=?, finished_at=?, "
                        "owner_id='', owner_pid=0, lease_until=0 WHERE id=? AND status NOT IN ('done','error')",
                        (now, now, now, job_id),
                    )
                    conn.execute(
                        "INSERT INTO job_events(job_id, step_key, ts, level, message) VALUES(?,?,?,?,?)",
                        (job_id, None, now, "warn", "⊘ Đã hủy công việc."),
                    )

        if wait_remote:
            deadline = time.monotonic() + max(0.2, float(wait_confirm_s))
            while time.monotonic() < deadline:
                with contextlib.closing(self._connect()) as conn:
                    jrow = conn.execute(
                        "SELECT status, owner_id, owner_pid, lease_until FROM jobs WHERE id=?",
                        (job_id,),
                    ).fetchone()
                if jrow is None or str(jrow["status"] or "") in JOB_TERMINAL:
                    break
                cur_oid = str(jrow["owner_id"] or "") or remote_owner_id
                cur_pid = int(jrow["owner_pid"] or 0) or remote_owner_pid
                cur_lease = float(jrow["lease_until"] or 0.0) or remote_lease
                if cur_oid and not _is_owner_alive(cur_oid, cur_pid, cur_lease, time.time()):
                    fin_now = time.time()
                    with contextlib.closing(self._connect(autocommit=True)) as conn:
                        with _write_tx(conn):
                            conn.execute(
                                "UPDATE job_steps SET status='cancelled', finished_at=?, owner_id='', owner_pid=0, lease_until=0 "
                                "WHERE job_id=? AND status NOT IN ('done','skipped','error')",
                                (fin_now, job_id),
                            )
                            conn.execute(
                                "UPDATE jobs SET status='cancelled', updated_at=?, finished_at=?, "
                                "owner_id='', owner_pid=0, lease_until=0 WHERE id=? AND status NOT IN ('done','error')",
                                (fin_now, fin_now, job_id),
                            )
                    break
                time.sleep(0.03)
        elif worker_t is not None and worker_t.is_alive():
            worker_t.join(timeout=min(max(0.2, float(wait_confirm_s)), 3.0))

        with self._cond:
            self._cond.notify_all()
        return self.get_job(job_id)

    def delete_job(self, job_id: str) -> bool:
        self._ensure_initialized()
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                return False
            if row["status"] not in JOB_TERMINAL:
                raise ValueError("Chỉ xóa được công việc đã kết thúc (done/error/cancelled).")
            with conn:
                conn.execute("DELETE FROM jobs WHERE id=?", (job_id,))
        return True

    def _estimate_eta_from_conn(self, conn: sqlite3.Connection, steps: list[sqlite3.Row]) -> float:
        remaining = [sr for sr in steps if sr["status"] not in STEP_TERMINAL]
        if not remaining:
            return 0.0
        total_s = 0.0
        for sr in remaining:
            avg_row = conn.execute(
                "SELECT AVG(duration_ms) AS avg_ms FROM job_steps "
                "WHERE step_key=? AND status='done' AND duration_ms > 0",
                (sr["step_key"],),
            ).fetchone()
            est_s = (float(avg_row["avg_ms"]) / 1000.0) if (avg_row and avg_row["avg_ms"]) else 10.0
            frac = 1.0 - max(0.0, min(1.0, float(sr["progress"]) / 100.0))
            total_s += est_s * frac
        return round(total_s, 1)

    def estimate_eta_s(self, job_id: str) -> float:
        if not self._initialized:
            return 0.0
        with contextlib.closing(self._connect()) as conn:
            steps = conn.execute("SELECT * FROM job_steps WHERE job_id=?", (job_id,)).fetchall()
            return self._estimate_eta_from_conn(conn, steps)

    def _format_job_row(self, conn: sqlite3.Connection, jr: sqlite3.Row, include_detail: bool = False) -> dict[str, Any]:
        steps = conn.execute(
            "SELECT * FROM job_steps WHERE job_id=? ORDER BY position ASC",
            (jr["id"],),
        ).fetchall()
        total = len(steps)
        done_cnt = sum(1 for sr in steps if sr["status"] in STEP_DONE_OK)
        pct = int(round(sum(100 if sr["status"] in STEP_DONE_OK else int(sr["progress"]) for sr in steps) / total)) if total else 0
        cur_step = next((sr for sr in steps if sr["status"] in ("running", "waiting_resource", "interrupted", "error")), None)
        if cur_step is None:
            cur_step = next((sr for sr in steps if sr["status"] == "queued"), None)
        eta_s = 0.0 if jr["status"] in JOB_TERMINAL else self._estimate_eta_from_conn(conn, steps)
        out: dict[str, Any] = {
            "id": jr["id"],
            "title": jr["title"],
            "project_path": jr["project_path"],
            "priority": jr["priority"],
            "status": jr["status"],
            "progress_pct": pct,
            "current_step": cur_step["step_key"] if cur_step is not None else "",
            "current_step_title": cur_step["title"] if cur_step is not None else "",
            "current_resource": (cur_step["resource_class"] or "") if cur_step is not None else "",
            "eta_s": eta_s,
            "steps_done": done_cnt,
            "steps_total": total,
            "created_at": jr["created_at"],
            "updated_at": jr["updated_at"],
            "started_at": jr["started_at"],
            "finished_at": jr["finished_at"],
            "error": jr["error"],
            "meta": json.loads(jr["meta_json"] or "{}"),
        }
        if include_detail:
            out["steps"] = [
                {
                    "step_key": sr["step_key"],
                    "title": sr["title"],
                    "position": sr["position"],
                    "depends_on": json.loads(sr["depends_on_json"] or "[]"),
                    "resource_class": sr["resource_class"],
                    "input_hash": sr["input_hash"],
                    "output_path": sr["output_path"],
                    "status": sr["status"],
                    "attempts": sr["attempts"],
                    "max_retries": sr["max_retries"],
                    "progress": sr["progress"],
                    "duration_ms": sr["duration_ms"],
                    "error": sr["error"],
                    "handler_kind": sr["handler_kind"],
                }
                for sr in steps
            ]
            ev_rows = conn.execute(
                "SELECT step_key, ts, level, message FROM job_events WHERE job_id=? ORDER BY id DESC LIMIT 100",
                (jr["id"],),
            ).fetchall()
            out["events"] = [
                {
                    "step_key": er["step_key"],
                    "ts": er["ts"],
                    "level": er["level"],
                    "message": er["message"],
                }
                for er in reversed(ev_rows)
            ]
        return out

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        if not self._initialized:
            return None
        with contextlib.closing(self._connect()) as conn:
            jr = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            return self._format_job_row(conn, jr, include_detail=True) if jr is not None else None

    def list_jobs(self, limit: int = 100) -> list[dict[str, Any]]:
        if not self._initialized:
            return []
        with contextlib.closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY priority ASC, created_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
            return [self._format_job_row(conn, jr, include_detail=False) for jr in rows]

    def summary(self) -> dict[str, int]:
        counts = {
            "running": 0,
            "waiting_resource": 0,
            "cancelling": 0,
            "queued": 0,
            "paused": 0,
            "interrupted": 0,
            "done": 0,
            "error": 0,
            "cancelled": 0,
            "total": 0,
        }
        if not self._initialized:
            return counts
        with contextlib.closing(self._connect()) as conn:
            rows = conn.execute("SELECT status, COUNT(*) AS cnt FROM jobs GROUP BY status").fetchall()
            for r in rows:
                st = str(r["status"])
                cnt = int(r["cnt"])
                if st in counts:
                    counts[st] = cnt
                counts["total"] += cnt
        return counts


QUEUE = ProductionQueue(auto_start=False)
