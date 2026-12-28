"""Hậu kỳ âm thanh bằng nzm (nZ_Media, Rust) cho nZ VN Speker — luồng THỨ HAI, chọn được.

Hai chế độ (công tắc `post_engine` trong data/settings.json, cờ `--post` của cli.py, hoặc env NZ_TTS_POST):
  classic — luồng hiện tại, thuần Python: chuẩn hóa đỉnh 0.92 + cắt lặng theo khối (tts_engine._trim_silence_pcm).
  nzm     — đoạn tiếng sau pitch/tốc độ/vang đi qua `nzm`: cắt lặng (rút quãng nghỉ dài) -> EQ giọng -> nén
            -> chuẩn hóa -16 LUFS -> limiter. Độ lớn đều giữa các đoạn nên ghép MP3 không bị to/nhỏ lệch nhau.

nzm lỗi / không có / đoạn quá ngắn thì `process()` trả None và tts_engine tự dùng luồng classic cho đoạn đó
(không bao giờ làm hỏng việc xuất MP3). Mọi thông báo ghi ra stderr — stdout của MCP server là kênh giao thức.

nzm.exe được tìm theo thứ tự: env NZM_EXE -> <gốc nZ System>\\shared\\nz_media\\nzm.exe (thư viện dùng chung `nz-media`:
`nz runtime install nz-media`, hoặc tự kéo theo khi cài nZ VN Speker với thành phần "Hậu kỳ nzm") -> bin -> PATH.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import Optional

import numpy as np

MODES = {
    "classic": "Hiện tại (Python)",
    "nzm": "nzm mới (Rust: cắt lặng + EQ + nén + LUFS)",
}
DEFAULT_MODE = "classic"
SETTINGS_KEY = "post_engine"
ENV_MODE = "NZ_TTS_POST"
ENV_EXE = "NZM_EXE"
ENV_LUFS = "NZ_TTS_LUFS"

# Tham số hậu kỳ giọng đọc (op `audio_trim_silence` + `audio_voice_polish` của nzm, xem `nzm ops`)
TRIM_THRESHOLD_DB = -50.0   # dưới mức này coi là im lặng
TRIM_PAD_MS = 80            # đệm giữ lại ở đầu/cuối đoạn: 2 đoạn nối nhau còn ~160 ms nghỉ tự nhiên
TRIM_MAX_GAP_MS = 350       # quãng lặng giữa câu dài hơn mức này bị rút còn mức này
TARGET_LUFS = -16.0         # đổi bằng env NZ_TTS_LUFS (vd -14 to hơn); -16 là chuẩn podcast
CEILING_DB = -1.5
MIN_SECONDS = 0.15          # ngắn hơn: nzm không đo được độ lớn -> để luồng classic lo
TIMEOUT_S = 60

_mode = DEFAULT_MODE
_exe: Optional[Path] = None
_exe_searched = False
_warned: set[str] = set()
last_error: str = ""        # lỗi gần nhất của nzm (GUI/CLI có thể hiện); rỗng nếu lần gần nhất ổn


def _warn(key: str, msg: str) -> None:
    """Báo một lần cho mỗi loại lỗi, ra stderr."""
    if key not in _warned:
        _warned.add(key)
        print(f"[nzm_post] {msg}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------- tìm nzm.exe
def _candidates() -> list[Path]:
    out: list[Path] = []
    e = os.environ.get(ENV_EXE, "").strip()
    if e:
        out.append(Path(e))
    roots: list[Path] = []
    r = os.environ.get("NZ_MEDIA_ROOT", "").strip()
    if r:
        roots.append(Path(r))
    for p in Path(__file__).resolve().parents:
        if any((p / d).is_dir() for d in ("shared", "apps", "manager")) or (p / "Cargo.toml").is_file():
            roots.append(p)
    for root in roots:
        out.append(root / "dist" / "nzm.exe")
        out.append(root / "target" / "release" / "nzm.exe")
        out.append(root / "bin" / "nzm.exe")
    return out


def find_nzm(refresh: bool = False) -> Optional[Path]:
    global _exe, _exe_searched
    if _exe_searched and not refresh:
        return _exe
    _exe, _exe_searched = None, True
    for c in _candidates():
        try:
            if c.is_file():
                _exe = c.resolve()
                break
        except OSError:
            continue
    if _exe is None:
        w = shutil.which("nzm")
        if w:
            _exe = Path(w).resolve()
    return _exe


def available() -> bool:
    return find_nzm() is not None


# ---------------------------------------------------------------- công tắc chế độ
def get_mode() -> str:
    return _mode


def set_mode(mode: str) -> str:
    """Đặt chế độ. Chọn `nzm` khi chưa cài nzm thì báo lỗi (để GUI/CLI nói rõ), không im lặng lùi."""
    global _mode
    if mode not in MODES:
        raise ValueError(f"Chế độ hậu kỳ không hợp lệ: {mode!r}. Dùng: {', '.join(MODES)}")
    if mode == "nzm" and not available():
        raise RuntimeError(
            "Chưa cài nzm. Cài thư viện dùng chung \"nz-media\" trong nZ System (`nz runtime install nz-media`) "
            "hoặc đặt biến môi trường NZM_EXE trỏ tới nzm.exe."
        )
    _mode = mode
    return _mode


def active() -> bool:
    """Luồng nzm đang bật VÀ dùng được. Cũng là điều kiện đưa vào khóa cache."""
    return _mode == "nzm" and available()


def load_saved_mode(settings_file: Path) -> None:
    """Khôi phục chế độ lúc khởi động: env NZ_TTS_POST > settings.json > classic. Không bao giờ ném lỗi."""
    want = os.environ.get(ENV_MODE, "").strip().lower()
    if not want:
        try:
            want = str(json.loads(Path(settings_file).read_text(encoding="utf-8")).get(SETTINGS_KEY, "")).strip().lower()
        except Exception:
            want = ""
    if want not in MODES:
        return
    try:
        set_mode(want)
    except Exception as e:   # nzm chưa cài: giữ classic, nhưng cho người dùng biết vì sao
        _warn("load", f"đã chọn hậu kỳ nzm nhưng không dùng được ({e}) — dùng luồng hiện tại")


# ---------------------------------------------------------------- xử lý một đoạn
def _target_lufs() -> float:
    try:
        v = float(os.environ.get(ENV_LUFS, ""))
        if -30.0 <= v <= -6.0:
            return v
    except ValueError:
        pass
    return TARGET_LUFS


def process(y: np.ndarray, sr: int, trim: bool = True) -> Optional[tuple[np.ndarray, int]]:
    """Đưa một đoạn tiếng mono float32 qua nzm. Trả (mono float32, sample_rate_mới) hoặc None nếu phải dùng classic."""
    global last_error
    exe = find_nzm()
    if exe is None:
        last_error = "không tìm thấy nzm.exe"
        _warn("missing", "không tìm thấy nzm.exe — dùng luồng hiện tại")
        return None
    y = np.asarray(y, dtype=np.float32)
    if y.ndim > 1:
        y = y.mean(axis=1)
    if len(y) < int(sr * MIN_SECONDS):
        return None

    pipeline: list[dict] = []
    if trim:
        pipeline.append({"op": "audio_trim_silence", "threshold_db": TRIM_THRESHOLD_DB,
                         "pad_ms": TRIM_PAD_MS, "max_gap_ms": TRIM_MAX_GAP_MS})
    pipeline.append({"op": "audio_voice_polish", "trim_silence": False,
                     "target_lufs": _target_lufs(), "ceiling_db": CEILING_DB})
    recipe = {"input": "in.wav", "pipeline": pipeline, "output": "out.wav"}

    try:
        with tempfile.TemporaryDirectory(prefix="nzm_tts_") as tmp:
            d = Path(tmp)
            with wave.open(str(d / "in.wav"), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(int(sr))
                w.writeframes((np.clip(y, -1.0, 1.0) * 32767.0).round().astype("<i2").tobytes())
            (d / "r.json").write_text(json.dumps(recipe), encoding="utf-8")
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # không nháy cửa sổ console khi chạy từ GUI
            r = subprocess.run([str(exe), "run", "r.json", "--no-measure"], cwd=tmp, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT_S, creationflags=flags)
            if r.returncode != 0:
                msg = (r.stderr or r.stdout or "").strip().splitlines()
                raise RuntimeError(f"nzm mã {r.returncode}: {msg[-1][:200] if msg else '(không có thông báo)'}")
            with wave.open(str(d / "out.wav"), "rb") as w:
                ch, sw, osr, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
                raw = w.readframes(n)
        if sw != 2 or n == 0:
            raise RuntimeError(f"đầu ra nzm không dùng được (sampwidth={sw}, frames={n})")
        out = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        if ch > 1:
            out = out.reshape(-1, ch).mean(axis=1)
        last_error = ""
        return np.ascontiguousarray(out, dtype=np.float32), int(osr)
    except Exception as e:
        last_error = str(e)
        _warn("fail", f"nzm lỗi ({e}) — đoạn này dùng luồng hiện tại")
        return None
