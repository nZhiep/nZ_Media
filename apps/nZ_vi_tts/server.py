"""Doc Viet - app doc text tieng Viet 100% LOCAL (VieNeu-TTS v3 Turbo/Nano, giong mien Bac).

Ho tro 4 che do tang toc (GPU CUDA RTX + Batching, CPU ONNX int8, CPU Nano 24kHz, CPU fp32).
Khong phu thuoc bat ky API ngoai nao. Chay: start.bat hoac .venv\\Scripts\\python.exe server.py
"""
import base64
import hashlib
import json
import os
import re
import sys
import threading
import time
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, str(Path(__file__).parent))
import deps
deps.reexec_venv()
deps.ensure()

import tts_engine
from tts_engine import TONES, BASE_NORTH_VOICES, DEFAULT_FEMALE_VOICE, DEFAULT_MALE_VOICE, ENGINE_MODES

FROZEN = getattr(sys, "frozen", False)
ROOT = (Path(os.environ.get("APPDATA", Path.home())) / "nZ VN Speker") if FROZEN else Path(__file__).parent
if FROZEN:
    ROOT.mkdir(parents=True, exist_ok=True)
RES = Path(getattr(sys, "_MEIPASS", ROOT))
CACHE = ROOT / "cache"
CACHE.mkdir(exist_ok=True)
SETTINGS_FILE = ROOT / "data" / "settings.json"
PORT = 8765

tts_engine.set_data_dir(ROOT / "data")

# Khoi phuc che do engine da luu trong settings.json (neu co va hop le)
def _load_saved_engine_mode():
    try:
        d = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        m = d.get("engine_mode")
        if m in ENGINE_MODES:
            if m == "gpu_turbo" and not tts_engine.detect_cuda()["available"]:
                return
            tts_engine.set_mode(m, warmup=False)
    except Exception:
        pass

_load_saved_engine_mode()

# Khoi phuc luong hau ky am thanh (classic | nzm): env NZ_TTS_POST > settings.json ("post_engine") > classic
import nzm_post
nzm_post.load_saved_mode(SETTINGS_FILE)

import textnorm
from textnorm import normalize, is_skippable

VOICES = tts_engine.voices_label_map()


def get_voices() -> dict[str, str]:
    global VOICES
    VOICES = tts_engine.voices_label_map()
    return VOICES


def resolve_voice(voice: str) -> str | None:
    return tts_engine.resolve_voice_id(voice)


def _migrate_settings_dict(d: dict) -> dict:
    """Tu dong chuyen ID giong edge-tts cu (HoaiMy/NamMinh) sang giong Bac local moi."""
    if not isinstance(d, dict):
        return {}
    out = dict(d)
    if "voice" in out:
        nv = resolve_voice(out["voice"])
        if nv:
            out["voice"] = nv
    if "speakers" in out and isinstance(out["speakers"], str):
        try:
            sp = json.loads(out["speakers"])
            if isinstance(sp, dict) and isinstance(sp.get("list"), list):
                changed = False
                for item in sp["list"]:
                    if isinstance(item, dict) and "voice" in item:
                        nv = resolve_voice(item["voice"])
                        if nv and nv != item["voice"]:
                            item["voice"] = nv
                            changed = True
                if changed:
                    out["speakers"] = json.dumps(sp, ensure_ascii=False)
        except Exception:
            pass
    return out


# ---- Cache & tong hop cuc bo ----
_LOCKS, _LOCKS_G = {}, threading.Lock()


def _key(text: str, voice_id: str, tone: str, speed: float, raw: bool) -> str:
    sig = tts_engine.voice_signature(voice_id)
    spd = f"{speed:.2f}"
    tag = "raw" if raw else "trim"
    if nzm_post.active():
        tag += "+nzm"     # khoa rieng: doan da tao theo luong nzm khong lan voi cache cu (classic giu nguyen khoa cu)
    return hashlib.sha1(f"{sig}|{tone}|{spd}|{tag}|{text}".encode("utf-8")).hexdigest()


def cache_has(text: str, voice: str, tone: str = "goc", speed: float = 1.0, raw: bool = False) -> bool:
    text = normalize(text)
    if not text or is_skippable(text):
        return True
    vid = resolve_voice(voice)
    if not vid:
        return False
    return (CACHE / f"{_key(text, vid, tone, speed, raw)}.mp3").exists()


def get_audio(text: str, voice: str, tone: str = "goc", speed: float = 1.0, raw: bool = False) -> bytes:
    """Tong hop va cache MP3 100% cuc bo cho mot doan van ban."""
    text = normalize(text)
    if not text or is_skippable(text):
        return b""
    vid = resolve_voice(voice)
    if not vid:
        raise ValueError(f"Giọng không hợp lệ: {voice}")
    if tone not in TONES:
        tone = "goc"
    speed = max(0.5, min(2.0, float(speed)))

    key = _key(text, vid, tone, speed, raw)
    p = CACHE / f"{key}.mp3"
    if not p.exists():
        with _LOCKS_G:
            lk = _LOCKS.setdefault(key, threading.Lock())
        with lk:
            if not p.exists():
                mp3 = tts_engine.synthesize_mp3(text, vid, tone=tone, speed=speed, trim=not raw)
                tmp = p.with_suffix(f".{threading.get_ident()}.tmp")
                tmp.write_bytes(mp3)
                tmp.replace(p)
        with _LOCKS_G:
            _LOCKS.pop(key, None)
    return p.read_bytes()


def get_audio_batch(
    texts: list[str],
    voice: str,
    tone: str = "goc",
    speed: float = 1.0,
    raw: bool = False,
    on_progress=None,
    cancel_check=None,
    batch_size: int = 16,
) -> list[bytes]:
    """Tong hop hang loat nhieu doan cung giong (tan dung GPU static batching + cache MP3)."""
    vid = resolve_voice(voice)
    if not vid:
        raise ValueError(f"Giọng không hợp lệ: {voice}")
    if tone not in TONES:
        tone = "goc"
    speed = max(0.5, min(2.0, float(speed)))

    results: list[bytes | None] = [None] * len(texts)
    missing_idx: list[int] = []
    missing_norm: list[str] = []
    missing_paths: list[Path] = []

    for i, raw_t in enumerate(texts):
        if cancel_check and cancel_check():
            raise RuntimeError("Đã hủy")
        nt = normalize(raw_t)
        if not nt or is_skippable(nt):
            results[i] = b""
            if on_progress:
                on_progress(1)
            continue
        p = CACHE / f"{_key(nt, vid, tone, speed, raw)}.mp3"
        if p.exists():
            results[i] = p.read_bytes()
            if on_progress:
                on_progress(1)
        else:
            missing_idx.append(i)
            missing_norm.append(nt)
            missing_paths.append(p)

    # Xu ly cac doan chua co cache theo tung lo batch_size (GPU chạy 16 doan cung luc!)
    if missing_idx:
        if tts_engine.is_gpu_active() and len(missing_idx) > 1:
            for start in range(0, len(missing_idx), batch_size):
                if cancel_check and cancel_check():
                    raise RuntimeError("Đã hủy")
                sl_idx = missing_idx[start : start + batch_size]
                sl_txt = missing_norm[start : start + batch_size]
                sl_pth = missing_paths[start : start + batch_size]
                mp3s = tts_engine.synthesize_batch_mp3(
                    sl_txt, vid, tone=tone, speed=speed, trim=not raw, batch_size=batch_size
                )
                for idx_i, pth, mp3 in zip(sl_idx, sl_pth, mp3s):
                    tmp = pth.with_suffix(f".{threading.get_ident()}.tmp")
                    tmp.write_bytes(mp3)
                    tmp.replace(pth)
                    results[idx_i] = mp3
                    if on_progress:
                        on_progress(1)
        else:
            for idx_i, nt, pth in zip(missing_idx, missing_norm, missing_paths):
                if cancel_check and cancel_check():
                    raise RuntimeError("Đã hủy")
                mp3 = tts_engine.synthesize_mp3(nt, vid, tone=tone, speed=speed, trim=not raw)
                tmp = pth.with_suffix(f".{threading.get_ident()}.tmp")
                tmp.write_bytes(mp3)
                tmp.replace(pth)
                results[idx_i] = mp3
                if on_progress:
                    on_progress(1)

    return [b if b is not None else b"" for b in results]


def split_chunks(text, maxc=220):
    sents = []
    for para in re.split(r"\n+", text):
        buf = ""
        for s in re.findall(r"[^.!?…]+(?:[.!?…]+[\"”')\]]*|$)", para):
            buf += s
            if len(buf.strip()) >= 12:
                sents.append(buf.strip())
                buf = ""
        if buf.strip():
            if sents and len(buf.strip()) < 12:
                sents[-1] += " " + buf.strip()
            else:
                sents.append(buf.strip())
    chunks, cur = [], ""
    for s in sents:
        if cur and len(cur) + len(s) > maxc:
            chunks.append(cur)
            cur = s
        else:
            cur = (cur + " " + s).strip()
    if cur:
        chunks.append(cur)
    return chunks


# ---- Xuất mp3 theo tốc độ: dùng GPU batching khi có RTX, cực nhanh ----
JOBS = {}
EXPORT_MAXC, EXPORT_WORKERS = 240, 2


def run_export(jid, segs, speed, maxc=None, workers=None, exact=False):
    job = JOBS[jid]
    tasks = []
    for text, voice, tone in segs:
        vid = resolve_voice(voice)
        if not vid:
            job["err"] = f"Giọng không hợp lệ: {voice}"
            return
        for c in ([text] if exact else split_chunks(text, maxc or EXPORT_MAXC)):
            tasks.append((c, vid, tone, speed))
    job["total"] = len(tasks)
    job["cached"] = sum(1 for t in tasks if cache_has(*t)) if exact else 0

    try:
        # Gom cac doan lien tiep cung (vid, tone, speed) de tan dung GPU static batching
        out_parts: list[bytes] = []
        i = 0
        while i < len(tasks):
            if job.get("cancel"):
                raise RuntimeError("Đã hủy")
            _, vid, tone, spd = tasks[i]
            j = i + 1
            while j < len(tasks) and tasks[j][1] == vid and tasks[j][2] == tone and tasks[j][3] == spd:
                j += 1
            group_texts = [tasks[k][0] for k in range(i, j)]
            batch_mp3s = get_audio_batch(
                group_texts,
                vid,
                tone=tone,
                speed=spd,
                raw=False,
                on_progress=lambda n: job.__setitem__("done", job["done"] + n),
                cancel_check=lambda: bool(job.get("cancel")),
            )
            out_parts.extend(batch_mp3s)
            i = j

        data = b"".join(out_parts)
        out = ROOT / "output"
        out.mkdir(exist_ok=True)
        path = out / f"docviet_{jid}_{speed}x.mp3"
        path.write_bytes(data)
        job["path"] = str(path)
        job["data"] = data
    except Exception as e:
        job["err"] = str(e)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json_body(self, max_bytes=25_000_000):
        n = int(self.headers.get("Content-Length", 0))
        if n > max_bytes:
            raise ValueError("body quá lớn")
        return json.loads(self.rfile.read(n).decode("utf-8"))

    def _jsend(self, obj, code=200):
        self.send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/prepare":
            try:
                texts = self._json_body()["texts"]
                if not isinstance(texts, list) or len(texts) > 20000 or not all(isinstance(t, str) for t in texts):
                    raise ValueError
            except Exception:
                return self.send(400, b"bad request", "text/plain")
            return self._jsend(textnorm.prepare(texts))

        if path == "/api/rules":
            try:
                d = self._json_body()
            except Exception:
                return self.send(400, b"bad request", "text/plain")
            cfg, errs = textnorm.save_config(d if isinstance(d, dict) else {})
            if errs:
                return self._jsend({"ok": False, "errors": errs}, 400)
            return self._jsend({"ok": True, "config": cfg, "builtins": textnorm.builtin_info(cfg)})

        if path == "/api/settings":
            try:
                d = self._json_body(max_bytes=500_000)
                if not isinstance(d, dict) or len(json.dumps(d)) > 400_000 or not all(isinstance(k, str) and isinstance(v, str) for k, v in d.items()):
                    raise ValueError
            except Exception:
                return self.send(400, b"bad request", "text/plain")
            SETTINGS_FILE.parent.mkdir(exist_ok=True)
            tmp = SETTINGS_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(SETTINGS_FILE)
            return self.send(200, b"ok", "text/plain")

        if path == "/api/engine-mode":
            try:
                d = self._json_body()
                mode = str(d.get("mode", ""))
                tts_engine.set_mode(mode, warmup=True)
                # Luu vao settings.json de lan sau mo lai giu nguyen
                try:
                    cur = json.loads(SETTINGS_FILE.read_text(encoding="utf-8")) if SETTINGS_FILE.exists() else {}
                    if not isinstance(cur, dict):
                        cur = {}
                    cur["engine_mode"] = mode
                    SETTINGS_FILE.parent.mkdir(exist_ok=True)
                    tmp = SETTINGS_FILE.with_suffix(".tmp")
                    tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=1), encoding="utf-8")
                    tmp.replace(SETTINGS_FILE)
                except Exception:
                    pass
                return self._jsend({"ok": True, "status": tts_engine.engine_status()})
            except Exception as e:
                return self._jsend({"ok": False, "error": str(e)}, 400)

        if path == "/api/custom-voices":
            try:
                d = self._json_body(max_bytes=20_000_000)
                ref_bytes = None
                if d.get("refAudioBase64"):
                    b64 = str(d["refAudioBase64"])
                    if "," in b64:
                        b64 = b64.split(",", 1)[1]
                    ref_bytes = base64.b64decode(b64)
                    if len(ref_bytes) > 15_000_000:
                        raise ValueError("File giọng mẫu tối đa 15 MB.")
                prof = tts_engine.add_custom_voice(
                    name=str(d.get("name", "")),
                    gender=str(d.get("gender", "nu")),
                    base=str(d.get("base", "Mai Anh")),
                    pitch=float(d.get("pitch", 0.0)),
                    speed=float(d.get("speed", 1.0)),
                    reverb=float(d.get("reverb", 0.0)),
                    ref_audio_bytes=ref_bytes,
                    ref_filename=str(d.get("refFilename", "")),
                )
                return self._jsend({"ok": True, "voice": prof, "voices": get_voices(), "all": tts_engine.list_all_voices()})
            except Exception as e:
                return self._jsend({"ok": False, "error": str(e)}, 400)

        if path == "/api/custom-voices/delete":
            try:
                d = self._json_body()
                vid = str(d.get("id", ""))
                ok = tts_engine.delete_custom_voice(vid)
                if not ok:
                    return self._jsend({"ok": False, "error": "Không tìm thấy giọng tùy chỉnh để xóa."}, 404)
                return self._jsend({"ok": True, "voices": get_voices(), "all": tts_engine.list_all_voices()})
            except Exception as e:
                return self._jsend({"ok": False, "error": str(e)}, 400)

        if path == "/api/shutdown":
            if self.headers.get("X-Docviet") != "1":
                return self.send(403, b"forbidden", "text/plain")
            self.send(200, b"bye", "text/plain")
            threading.Timer(0.3, lambda: os._exit(0)).start()
            return

        if path != "/api/export/start":
            return self.send(404, b"not found", "text/plain")

        try:
            d = self._json_body(max_bytes=10_000_000)
            speed = float(d["speed"])
            raw = d.get("segments") or [{"text": d["text"], "voice": d["voice"], "tone": d.get("tone", "goc")}]
            segs = [(str(x["text"]).strip(), resolve_voice(x["voice"]), x.get("tone", "goc")) for x in raw]
        except Exception:
            return self.send(400, b"bad request", "text/plain")
        segs = [x for x in segs if x[0]]
        if not segs or not 0.5 <= speed <= 2.0 or any(v is None or t not in TONES for _, v, t in segs):
            return self.send(400, b"bad params", "text/plain")
        exact = bool(d.get("exact")) and speed == 1.0
        jid = uuid.uuid4().hex[:12]
        JOBS[jid] = {"done": 0, "total": 0, "cached": 0, "data": None, "err": None, "retries": 0, "last_err": "", "cancel": False}
        threading.Thread(target=run_export, args=(jid, segs, speed), kwargs={"exact": exact}, daemon=True).start()
        self._jsend({"id": jid})

    def send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            from appinfo import VERSION
            return self.send(
                200,
                (RES / "static/index.html").read_text(encoding="utf-8").replace("{{VERSION}}", VERSION).encode("utf-8"),
                "text/html; charset=utf-8",
            )
        if u.path == "/logo.png":
            return self.send(200, (RES / "static/logo.png").read_bytes(), "image/png")
        if u.path == "/api/voices":
            return self._jsend(get_voices())
        if u.path == "/api/tones":
            return self._jsend({k: v[0] for k, v in TONES.items()})
        if u.path == "/api/engine-status":
            return self._jsend(tts_engine.engine_status())
        if u.path == "/api/custom-voices":
            return self._jsend({
                "bases": [{"id": b[0], "label": b[1]} for b in BASE_NORTH_VOICES],
                "voices": tts_engine.list_all_voices(),
            })
        if u.path == "/api/settings":
            try:
                d = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            except Exception:
                d = {}
            return self._jsend(_migrate_settings_dict(d))
        if u.path == "/api/rules":
            cfg = textnorm.load_config()
            return self._jsend({"config": cfg, "builtins": textnorm.builtin_info(cfg)})
        if u.path == "/api/tts":
            q = parse_qs(u.query)
            text = q.get("text", [""])[0].strip()
            voice = resolve_voice(q.get("voice", [DEFAULT_FEMALE_VOICE])[0])
            tone = q.get("tone", ["goc"])[0]
            raw = q.get("raw", ["0"])[0] == "1"
            try:
                speed = float(q.get("speed", ["1.0"])[0])
            except Exception:
                speed = 1.0
            if not text or not voice or tone not in TONES or not (0.5 <= speed <= 2.0):
                return self.send(400, b"bad request", "text/plain")
            try:
                return self.send(200, get_audio(text, voice, tone=tone, speed=speed, raw=raw), "audio/mpeg")
            except Exception as e:
                return self.send(500, str(e).encode("utf-8"), "text/plain; charset=utf-8")
        if u.path == "/api/export/cancel":
            job = JOBS.get(parse_qs(u.query).get("id", [""])[0])
            if job:
                job["cancel"] = True
            return self.send(200, b"ok", "text/plain")
        if u.path in ("/api/export/status", "/api/export/file"):
            job = JOBS.get(parse_qs(u.query).get("id", [""])[0])
            if not job:
                return self.send(404, b"no job", "text/plain")
            if u.path.endswith("status"):
                return self._jsend({
                    "done": job["done"],
                    "total": job["total"],
                    "cached": job.get("cached", 0),
                    "ready": job["data"] is not None,
                    "err": job["err"],
                    "path": job.get("path"),
                    "retries": job.get("retries", 0),
                    "last_err": job.get("last_err", ""),
                })
            if job["data"] is None:
                return self.send(409, b"not ready", "text/plain")
            return self.send(200, job["data"], "audio/mpeg")
        self.send(404, b"not found", "text/plain")


class Server(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True


def make_server(port=PORT):
    tts_engine.start_warmup()
    return Server(("127.0.0.1", port), H)


if __name__ == "__main__":
    srv = make_server()
    st = tts_engine.engine_status()
    print(f"Doc Viet (100% Local - {st['mode_label']}) chay tai http://127.0.0.1:{PORT}  (Ctrl+C de thoat)")
    if "--no-open" not in sys.argv:
        webbrowser.open(f"http://127.0.0.1:{PORT}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
