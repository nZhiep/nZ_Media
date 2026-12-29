"""Tạo giọng đọc tiếng Việt bằng nZ VN Speker (vi_tts), khớp vào khung thời gian từng câu, rồi trộn thành 1 track."""
from __future__ import annotations

import array
import json
import os
import subprocess
import wave
from pathlib import Path
from typing import Callable, Optional

from . import proc, env, media
from .project import Project, Segment

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
Log = Optional[Callable[[str], None]]
SR = 48000
MAX_RATE = 1.3      # tăng tốc tối đa (tự nhiên); vượt thì để tràn sang khoảng trống sau câu
MAX_EXTRA_GAP = 1.0  # được mượn tối đa chừng này giây trống sau câu


def fit_rate(tts_dur: float, slot: float, extra_gap: float = 0.0, max_rate: float = MAX_RATE) -> tuple[float, float]:
    """Trả về (hệ số tăng tốc, số giây còn tràn). Hàm thuần."""
    room = max(slot, 0.05) + max(extra_gap, 0.0)
    if tts_dur <= room:
        return 1.0, 0.0
    rate = min(tts_dur / room, max_rate)
    return round(rate, 3), round(max(0.0, tts_dur / rate - room), 3)


def _find_nzm_tts_runtime() -> tuple[Optional[Path], Optional[Path]]:
    media_root = Path(__file__).resolve().parents[3]
    script_env = os.environ.get("NZM_TTS_SCRIPT", "").strip()
    script = Path(script_env) if script_env else (media_root / "tools" / "tts_dml.py")
    if not script.is_file():
        script = None

    py_env = os.environ.get("NZM_TTS_PYTHON", "").strip()
    if py_env:
        py_cand = Path(py_env)
        return (py_cand if py_cand.is_file() else None), script

    candidates = [
        media_root / ".venv" / "Scripts" / "python.exe",
        media_root / "shared" / "py312" / "Scripts" / "python.exe",
        env.shared_python(),
    ]
    for c in candidates:
        if c is not None and Path(c).is_file():
            return Path(c), script
    return None, script


def _run_tts_dml(cmd: list[str], cwd: str, env_map: dict[str, str], log: Log = None,
                 timeout_s: float = 1800.0) -> dict:
    import threading

    p = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env_map,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_NO_WINDOW,
    )
    finished = threading.Event()
    timed_out = threading.Event()
    err_tail: list[str] = []

    def watch_cancel() -> None:
        while not finished.wait(0.2):
            if proc.is_cancelled():
                proc.kill_tree(p)
                return

    def on_timeout() -> None:
        if not finished.is_set():
            timed_out.set()
            proc.kill_tree(p)

    def read_stderr() -> None:
        if not p.stderr:
            return
        for raw in p.stderr:
            line = raw.strip()
            if not line:
                continue
            try:
                evt = json.loads(line)
                if log and "progress" in evt:
                    pct = int(round(float(evt["progress"]) * 100))
                    log(f"Tổng hợp giọng đọc {pct}%")
                    continue
            except Exception:
                pass
            err_tail.append(line)
            if len(err_tail) > 12:
                del err_tail[0]

    timer = threading.Timer(timeout_s, on_timeout)
    timer.daemon = True
    timer.start()
    threading.Thread(target=watch_cancel, daemon=True).start()
    t_err = threading.Thread(target=read_stderr, daemon=True)
    t_err.start()
    try:
        stdout = p.stdout.read() if p.stdout else ""
        rc = p.wait()
        t_err.join(timeout=2.0)
    finally:
        finished.set()
        timer.cancel()
        if p.poll() is None:
            proc.kill_tree(p)
        if p.stdout:
            p.stdout.close()
        if p.stderr:
            p.stderr.close()

    if proc.is_cancelled():
        raise proc.Cancelled()
    if timed_out.is_set():
        raise TimeoutError(f"tts_dml.py vượt quá thời gian chờ ({timeout_s:.0f}s).")
    try:
        data = json.loads(stdout)
    except Exception as exc:
        detail = "\n".join(err_tail[-5:])
        raise RuntimeError(f"tts_dml.py không trả JSON hợp lệ (mã {rc}): {stdout[-300:]} {detail}") from exc
    if rc != 0 or not data.get("ok"):
        raise RuntimeError(f"Tạo giọng đọc (nzm tts_dml) thất bại: {data.get('error') or 'không rõ lỗi'}")
    if log:
        for w in data.get("warnings") or []:
            log(f"Cảnh báo TTS: {w}")
    return data


def _synthesize_nzm(project: Project, todo: list[Segment], jobs: list[dict], jobs_file: Path,
                    voice: str, tone: str, speed: float, log: Log = None) -> None:
    """Đọc lô câu qua sidecar không-PyTorch `tools/tts_dml.py --jobs` (M5 mặc định khi sẵn sàng)."""
    py, script = _find_nzm_tts_runtime()
    if py is None or script is None:
        raise RuntimeError(f"Thiếu runtime TTS không-PyTorch (python={py}, script={script}).")
    mode = os.environ.get("NZTV_TTS_MODE", "auto").strip() or "auto"
    cmd = [str(py), str(script), "--jobs", str(jobs_file), "--voice", voice, "--tone", tone,
           "--speed", str(speed), "--mode", mode, "--json"]
    if os.environ.get("NZTV_TTS_POLISH", "").strip().lower() in ("1", "true", "yes", "on"):
        cmd.append("--polish")
    try:
        vi_dir = env.require_partner("vi_tts")
        for d in env.tts_data_dirs(vi_dir):
            cmd.extend(["--data-dir", str(d)])
    except Exception:
        pass
    env_map = proc.clean_env()
    deps_dir = script.parent.parent / "shared" / "tts_deps"
    if deps_dir.is_dir() and not env_map.get("NZM_TTS_DEPS_DIR"):
        env_map["NZM_TTS_DEPS_DIR"] = str(deps_dir)
    if log:
        log("$ " + " ".join(cmd))
    try:
        timeout_s = max(10.0, float(os.environ.get("NZM_TTS_TIMEOUT_S", "1800")))
    except ValueError:
        timeout_s = 1800.0
    _run_tts_dml(cmd, cwd=str(script.parent), env_map=env_map, log=log, timeout_s=timeout_s)


def _has_speakable_text(text: str) -> bool:
    return any(ch.isalnum() for ch in str(text or ""))


def synthesize(project: Project, voice: str = "ngoc_huyen", tone: str = "goc", speed: float = 1.0,
               log: Log = None, only_ids: set[int] | None = None) -> int:
    """Đọc các câu có lời Việt (hoặc chỉ các id trong only_ids), rồi tính hệ số tăng tốc cho vừa khung."""
    backend = os.environ.get("NZTV_TTS_BACKEND", "auto").strip().lower() or "auto"
    if backend == "auto":
        py_nzm, script_nzm = _find_nzm_tts_runtime()
        backend = "nzm" if (py_nzm is not None and script_nzm is not None) else "legacy"
    speakable = [s for s in project.segments if not s.skip and _has_speakable_text(s.vi)]
    if not speakable:
        raise RuntimeError("Chưa có câu tiếng Việt nào để đọc (chạy `nztv translate` trước).")
    sig = f"{voice}|{tone}|{speed}"
    if only_ids is not None:
        todo = [s for s in speakable if s.id in only_ids]
    elif project.settings.get("tts_sig") == sig:  # cùng giọng: chỉ đọc câu mới/đã đổi lời
        todo = [
            s for s in speakable
            if not (s.audio and (project.dir / s.audio).is_file() and (project.dir / s.audio).stat().st_size > 0)
        ]
    else:
        todo = speakable
    if not todo:
        if log:
            log("Mọi câu đã có giọng đọc — không cần đọc lại.")
        _fit_all(project, speakable)
        return 0
    jobs = [{"id": s.id, "text": s.vi, "out": str(project.path("tts", f"seg_{s.id:04d}.mp3"))} for s in todo]
    jobs_file = project.path("tts_jobs.json")
    jobs_file.write_text(json.dumps(jobs, ensure_ascii=False), encoding="utf-8")
    if backend == "nzm":
        _synthesize_nzm(project, todo, jobs, jobs_file, voice, tone, speed, log=log)
    else:
        py = env.require_python("vieneu")
        vi_dir = env.require_partner("vi_tts")
        worker = Path(__file__).with_name("tts_worker.py")
        cmd = [str(py), str(worker), str(jobs_file), str(vi_dir), voice, tone, str(speed)]
        if log:
            log("$ " + " ".join(cmd))
        data_dirs = os.pathsep.join(str(d) for d in env.tts_data_dirs(vi_dir))
        rc, tail = proc.stream(cmd, cwd=str(vi_dir), env=proc.clean_env(DOCVIET_IN_VENV="1", NZTV_TTS_DATA_DIRS=data_dirs), log=log)
        if rc != 0:
            raise RuntimeError("Tạo giọng đọc thất bại:\n" + "\n".join(tail))
    for s in todo:
        out = Path(next(j["out"] for j in jobs if j["id"] == s.id))
        if not out.is_file() or out.stat().st_size == 0:
            try:
                out.unlink(missing_ok=True)
            except OSError:
                pass
            if log:
                log(f"⚠ Bỏ qua giọng câu #{s.id} ({s.vi!r}): file âm thanh rỗng (0 byte).")
            s.audio = ""
            s.tts_dur = 0.0
            continue
        s.audio = out.relative_to(project.dir).as_posix()
        s.tts_dur = round(media.audio_duration(out), 3)
    if only_ids is None:
        project.settings["tts_sig"] = sig
    _fit_all(project, speakable)
    return len(todo)


def _fit_all(project: Project, speakable: list[Segment]) -> None:
    """Tính hệ số tăng tốc/độ tràn của mọi câu có giọng (khoảng trống sau câu phụ thuộc câu kế tiếp nên tính lại tất cả)."""
    segs = project.segments
    for i, s in enumerate(segs):
        if s not in speakable or not s.audio:
            continue
        nxt = segs[i + 1].start if i + 1 < len(segs) else project.duration
        gap = min(max(0.0, nxt - s.end), MAX_EXTRA_GAP)
        s.rate, s.overflow = fit_rate(s.tts_dur, s.slot, gap)
    project.save()



def place_pcm(buf: bytearray, pcm: bytes, offset_samples: int) -> None:
    """Đặt PCM 16-bit mono vào track tại vị trí cho trước; vùng chồng lấn được cộng (có chặn tràn). Hàm thuần."""
    start = max(0, offset_samples) * 2
    end = min(len(buf), start + len(pcm))
    if end <= start:
        return
    chunk = pcm[: end - start]
    region = buf[start:end]
    if not any(region):  # không chồng lấn -> gán nhanh bằng slice
        buf[start:end] = chunk
        return
    a, b = array.array("h"), array.array("h")
    a.frombytes(bytes(region))
    b.frombytes(chunk)
    for k in range(len(a)):
        v = a[k] + b[k]
        a[k] = 32767 if v > 32767 else -32768 if v < -32768 else v
    buf[start:end] = a.tobytes()


def _decode(path: Path, rate: float) -> bytes:
    cmd = [media.find_ffmpeg(), "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(SR)]
    if abs(rate - 1.0) > 0.005:
        cmd += ["-af", f"atempo={rate}"]
    cmd += ["-f", "s16le", "-"]
    r = subprocess.run(cmd, capture_output=True, creationflags=_NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError(f"Không giải mã được {path.name}: {r.stderr.decode('utf-8', 'replace')[-200:]}")
    return r.stdout


def _voice_sig(project: Project, items: list[tuple[Segment, Path]]) -> str:
    parts = [f"{project.duration:.3f}"]
    for s, fp in items:
        try:
            st = fp.stat()
            meta = f"{st.st_size}:{st.st_mtime_ns}"
        except OSError:
            meta = "0:0"
        parts.append(f"{s.id}|{s.start:.3f}|{s.audio}|{s.rate:.4f}|{meta}")
    return json.dumps(parts, ensure_ascii=False)


def mix_voice_track(project: Project, out_wav: Path | None = None, log: Log = None) -> Path:
    """Ghép mọi câu đã đọc thành 1 file wav dài bằng video (giải mã song song + cache nếu không đổi)."""
    from concurrent.futures import ThreadPoolExecutor

    out_wav = out_wav or project.path("voice.wav")
    items: list[tuple[Segment, Path]] = []
    for s in project.segments:
        if s.skip or not s.audio:
            continue
        items.append((s, project.dir / s.audio))
    if not items:
        raise RuntimeError("Chưa có giọng đọc nào (chạy `nztv speak` trước).")

    sig_path = out_wav.with_suffix(".wav.sig")
    sig = _voice_sig(project, items)
    if out_wav.is_file() and out_wav.stat().st_size > 44 and sig_path.is_file():
        try:
            if sig_path.read_text(encoding="utf-8") == sig:
                if log:
                    log(f"Dùng lại track giọng đã ghép ({len(items)} câu, cache).")
                return out_wav
        except OSError:
            pass

    workers = min(8, os.cpu_count() or 4, len(items))
    if workers <= 1:
        decoded = [_decode(fp, s.rate) for s, fp in items]
    else:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            decoded = list(ex.map(lambda it: _decode(it[1], it[0].rate), items))

    total = int(project.duration * SR) + SR
    buf = bytearray(total * 2)
    for (s, _fp), pcm in zip(items, decoded):
        place_pcm(buf, pcm, int(s.start * SR))
    with wave.open(str(out_wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(bytes(buf))
    try:
        sig_path.write_text(sig, encoding="utf-8")
    except OSError:
        pass
    if log:
        log(f"Đã ghép {len(items)} câu thành {out_wav.name}")
    return out_wav
