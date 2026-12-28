#!/usr/bin/env python3
"""Tách giọng / nhạc nền bằng MDX-Net ONNX trên DirectML / CPU (0% PyTorch, 0% CUDA).

Giao diện CLI theo thiết kế AI_ENGINE_DESIGN.md mục 3.3:
    separate_dml.py <input> --stem vocals|music|both --out-dir <dir>
        [--model <path_or_id>] [--sr 16000|44100|48000] [--mono]
        [--block-s 60] [--context-s 2] [--audio-index 0]
        [--backend auto|gpu|cpu] [--models-dir <dir>] [--overlap 0.25] [--json]

    separate_dml.py --download-model [--model <id>] [--models-dir <dir>] [--json]

Phụ thuộc: stdlib + numpy + scipy + soundfile + onnxruntime (từ shared/ort_dml).
Đọc video/non-wav qua PyAV (`av`) hoặc fallback `imageio_ffmpeg`.
"""
from __future__ import annotations

import argparse
import contextlib
import gc
import hashlib
import io
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import numpy as np
from scipy.signal import resample_poly

# Đảm bảo UTF-8 trên Windows stdout/stderr để không lỗi ký tự tiếng Việt trong JSON
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

DEFAULT_MODEL_ID = "mdx-vocals-v1"
_MEDIA_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODELS_DIR = Path(os.environ.get("NZM_MODELS_DIR") or (_MEDIA_ROOT / "models")) / "separate"
DEFAULT_ORT_DML_DIR = Path(os.environ.get("NZM_ORT_DML_DIR") or (_MEDIA_ROOT / "shared" / "ort_dml"))
MODEL_SR = 44100
SUPPORTED_SR = (16000, 44100, 48000)


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    filename: str
    url: str
    sha256: str
    uvr_md5: str
    n_fft: int
    dim_f: int
    dim_t: int
    hop_length: int
    compensate: float
    primary_stem: str  # "vocals" hoặc "music"
    sample_rate: int = MODEL_SR


# Danh mục model MDX-Net mở đã kiểm chứng hash + thông số chính xác từ UVR model_data_new.json
MODEL_REGISTRY: dict[str, ModelSpec] = {
    "mdx-vocals-v1": ModelSpec(
        model_id="mdx-vocals-v1",
        filename="Kim_Vocal_2.onnx",
        url="https://huggingface.co/seanghay/uvr_models/resolve/main/Kim_Vocal_2.onnx",
        sha256="ce74ef3b6a6024ce44211a07be9cf8bc6d87728cc852a68ab34eb8e58cde9c8b",
        uvr_md5="970b3f9492014d18fefeedfe4773cb42",
        n_fft=7680,
        dim_f=3072,
        dim_t=256,
        hop_length=1024,
        compensate=1.009,
        primary_stem="vocals",
        sample_rate=44100,
    ),
}

MODEL_ALIASES: dict[str, str] = {
    "mdx-vocals-v1": "mdx-vocals-v1",
    "kim_vocal_2": "mdx-vocals-v1",
    "kim_vocal_2.onnx": "mdx-vocals-v1",
    "kim-vocal-2": "mdx-vocals-v1",
}

_SPECS_BY_UVR_MD5: dict[str, ModelSpec] = {s.uvr_md5: s for s in MODEL_REGISTRY.values()}
_SPECS_BY_SHA256: dict[str, ModelSpec] = {s.sha256: s for s in MODEL_REGISTRY.values()}

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_JSON_MODE = False


def emit_progress(stage: str, progress: float, detail: str = "") -> None:
    """Ghi một dòng tiến trình JSONL lên stderr (không làm hỏng JSON stdout)."""
    payload: dict[str, Any] = {
        "stage": stage,
        "progress": round(max(0.0, min(1.0, float(progress))), 4),
    }
    if detail:
        payload["detail"] = detail
    sys.stderr.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stderr.flush()


def emit_json(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _load_onnxruntime() -> Any:
    """Nạp `onnxruntime` ưu tiên từ `<nZ_Media>/shared/ort_dml` để có DmlExecutionProvider."""
    ort_dir = DEFAULT_ORT_DML_DIR
    if ort_dir.is_dir():
        ort_str = str(ort_dir.resolve())
        if ort_str not in sys.path:
            sys.path.insert(0, ort_str)
    import onnxruntime as ort  # noqa: PLC0415

    return ort


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _uvr_md5_file(path: Path) -> str:
    size = path.stat().st_size
    with open(path, "rb") as f:
        if size > 10000 * 1024:
            f.seek(-10000 * 1024, 2)
        return hashlib.md5(f.read()).hexdigest()


def download_model(spec: ModelSpec, models_dir: Path, force: bool = False) -> Path:
    """Tải model nguyên tử (.part + Range resume) và kiểm tra SHA-256."""
    models_dir.mkdir(parents=True, exist_ok=True)
    target = models_dir / spec.filename
    sidecar = models_dir / f"{spec.filename}.sha256"

    if target.is_file() and not force:
        if sidecar.is_file():
            parts = sidecar.read_text(encoding="utf-8").strip().split()
            recorded = parts[0].lower() if parts else ""
            if recorded == spec.sha256.lower() and _sha256_file(target) == spec.sha256.lower():
                return target
        elif _sha256_file(target) == spec.sha256.lower():
            sidecar.write_text(f"{spec.sha256}  {spec.filename}\n", encoding="utf-8")
            return target

    part = models_dir / f"{spec.filename}.part"
    existing = part.stat().st_size if part.is_file() and not force else 0
    headers = {"User-Agent": "nZ_Media-SeparateDML/1.0"}
    mode = "wb"
    if existing > 0:
        headers["Range"] = f"bytes={existing}-"
        mode = "ab"

    emit_progress("Tải model", 0.0, spec.filename)
    req = urllib.request.Request(spec.url, headers=headers)
    with urllib.request.urlopen(req, timeout=120) as resp:
        status = getattr(resp, "status", 200)
        if existing > 0 and status != 206:
            existing = 0
            mode = "wb"
        content_len = int(resp.headers.get("Content-Length") or 0)
        total = existing + content_len
        done = existing
        last_pct = -1
        with open(part, mode) as f:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if total > 0:
                    pct = int(done * 100 / total)
                    if pct >= last_pct + 5 or pct == 100:
                        last_pct = pct
                        emit_progress("Tải model", done / total, f"{done // (1024 * 1024)}MB/{total // (1024 * 1024)}MB")

    digest = _sha256_file(part)
    if spec.sha256 and digest.lower() != spec.sha256.lower():
        part.unlink(missing_ok=True)
        raise RuntimeError(f"SHA-256 model không khớp: mong đợi {spec.sha256}, nhận {digest}")

    os.replace(part, target)
    sidecar.write_text(f"{digest}  {spec.filename}\n", encoding="utf-8")
    emit_progress("Tải model", 1.0, spec.filename)
    return target


def resolve_model(model_arg: Optional[str], models_dir: Path, auto_download: bool = True) -> tuple[Path, ModelSpec]:
    """Giải quyết `--model` (ID/alias hoặc đường dẫn file `.onnx`)."""
    raw = (model_arg or DEFAULT_MODEL_ID).strip()
    key = raw.lower()
    if key in MODEL_ALIASES:
        spec = MODEL_REGISTRY[MODEL_ALIASES[key]]
        candidate = models_dir / spec.filename
        if candidate.is_file():
            return candidate, spec
        if not auto_download:
            raise FileNotFoundError(f"Chưa có model {spec.filename} trong {models_dir}")
        return download_model(spec, models_dir), spec

    path = Path(raw)
    if not path.is_file():
        raise FileNotFoundError(f"Không tìm thấy file model hoặc model ID không hợp lệ: {raw}")

    sha = _sha256_file(path)
    if sha in _SPECS_BY_SHA256:
        return path, _SPECS_BY_SHA256[sha]
    uvr = _uvr_md5_file(path)
    if uvr in _SPECS_BY_UVR_MD5:
        return path, _SPECS_BY_UVR_MD5[uvr]

    # Suy luận thông số cơ bản cho file ONNX MDX-Net tùy chỉnh dựa trên shape đầu vào
    ort = _load_onnxruntime()
    tmp_sess = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    inp_shape = tmp_sess.get_inputs()[0].shape
    del tmp_sess
    if len(inp_shape) != 4 or inp_shape[1] != 4:
        raise ValueError(f"Input shape ONNX không phải MDX-Net [B, 4, dim_f, dim_t]: {inp_shape}")
    dim_f = int(inp_shape[2])
    dim_t = int(inp_shape[3])
    # Suy đoán n_fft chuẩn UVR từ dim_f
    n_fft = {3072: 7680, 2560: 6144, 2048: 6144}.get(dim_f, max(dim_f * 2, 4096))
    spec = ModelSpec(
        model_id=path.stem,
        filename=path.name,
        url="",
        sha256=sha,
        uvr_md5=uvr,
        n_fft=n_fft,
        dim_f=dim_f,
        dim_t=dim_t,
        hop_length=1024,
        compensate=1.035,
        primary_stem="vocals",
        sample_rate=MODEL_SR,
    )
    return path, spec


# ---------------------------------------------------------------------------
# STFT / iSTFT tương thích chính xác PyTorch/UVR (không cần torch)
# ---------------------------------------------------------------------------

def periodic_hann(n_fft: int) -> np.ndarray:
    """Cửa sổ Hann tuần hoàn giống `torch.hann_window(n_fft, periodic=True)`."""
    return np.hanning(n_fft + 1)[:-1].astype(np.float32)


def stft_mdx(audio: np.ndarray, n_fft: int, hop_length: int, window: np.ndarray) -> np.ndarray:
    """Tính STFT một phía (center=True, pad_mode='reflect') cho mảng (C, N).

    Trả về mảng complex64 shape `(C, n_fft // 2 + 1, n_frames)`.
    """
    if audio.ndim == 1:
        audio = audio[None, :]
    pad = n_fft // 2
    padded = np.pad(audio.astype(np.float32, copy=False), ((0, 0), (pad, pad)), mode="reflect")
    # sliding_window_view tạo view (C, n_total - n_fft + 1, n_fft) rồi cắt bước hop_length
    frames = np.lib.stride_tricks.sliding_window_view(padded, window_shape=n_fft, axis=-1)[:, ::hop_length, :]
    windowed = frames * window[None, None, :]
    spec = np.fft.rfft(windowed, n=n_fft, axis=-1)
    return np.transpose(spec, (0, 2, 1)).astype(np.complex64, copy=False)


def istft_mdx(spec: np.ndarray, n_fft: int, hop_length: int, window: np.ndarray, length: int) -> np.ndarray:
    """Nghịch đảo STFT (overlap-add chuẩn hóa bởi tổng bình phương cửa sổ) cho `(C, n_bins, n_frames)`.

    Trả về mảng float32 shape `(C, length)`.
    """
    channels, _n_bins, n_frames = spec.shape
    pad = n_fft // 2
    expected = n_fft + hop_length * (n_frames - 1)
    # (C, n_frames, n_fft)
    frames = np.fft.irfft(np.transpose(spec, (0, 2, 1)), n=n_fft, axis=-1).astype(np.float32, copy=False)
    frames *= window[None, None, :]

    out = np.zeros((channels, expected), dtype=np.float32)
    win_sq = (window * window).astype(np.float32, copy=False)
    norm = np.zeros(expected, dtype=np.float32)
    for t in range(n_frames):
        s = t * hop_length
        e = s + n_fft
        out[:, s:e] += frames[:, t, :]
        norm[s:e] += win_sq

    valid = norm > 1e-11
    out[:, valid] /= norm[valid]
    trimmed = out[:, pad:expected - pad]
    if trimmed.shape[1] < length:
        trimmed = np.pad(trimmed, ((0, 0), (0, length - trimmed.shape[1])), mode="constant")
    return trimmed[:, :length]


def _make_overlap_window(chunk_size: int, overlap: float) -> np.ndarray:
    """Tạo cửa sổ nối trơn (flat-top + nửa Hann ở 2 mép chồng lấn)."""
    fade = int(round(chunk_size * max(0.0, min(0.49, overlap))))
    win = np.ones(chunk_size, dtype=np.float32)
    if fade > 0:
        t = np.linspace(0.0, math.pi, fade, dtype=np.float32)
        ramp = 0.5 * (1.0 - np.cos(t))
        # Tránh trọng số bằng 0 ở biên để an toàn khi chuẩn hóa
        ramp = np.maximum(ramp, 1e-4)
        win[:fade] = ramp
        win[-fade:] = ramp[::-1]
    return win


def create_session(model_path: Path, backend: str, warnings: list[str]) -> tuple[Any, str, str]:
    """Khởi tạo ONNX Runtime session theo chính sách `--backend auto|gpu|cpu`."""
    ort = _load_onnxruntime()
    avail = ort.get_available_providers()
    has_dml = "DmlExecutionProvider" in avail

    if backend == "cpu":
        sess = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        return sess, "cpu", "CPU"

    if backend == "gpu":
        if not has_dml:
            raise RuntimeError(
                f"DirectML (DmlExecutionProvider) không khả dụng. Providers hiện có: {avail}"
            )
        so = ort.SessionOptions()
        so.enable_mem_pattern = False
        so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        sess = ort.InferenceSession(
            str(model_path),
            sess_options=so,
            providers=["DmlExecutionProvider", "CPUExecutionProvider"],
        )
        active = sess.get_providers()
        if "DmlExecutionProvider" not in active:
            raise RuntimeError(f"Không kích hoạt được DmlExecutionProvider. Active providers: {active}")
        return sess, "directml", "DirectML GPU"

    # backend == "auto"
    if has_dml:
        try:
            so = ort.SessionOptions()
            so.enable_mem_pattern = False
            so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            sess = ort.InferenceSession(
                str(model_path),
                sess_options=so,
                providers=["DmlExecutionProvider", "CPUExecutionProvider"],
            )
            if "DmlExecutionProvider" in sess.get_providers():
                return sess, "directml", "DirectML GPU"
            warnings.append("DmlExecutionProvider không kích hoạt được trong session; tự lùi về CPU.")
        except Exception as exc:
            warnings.append(f"DirectML khởi tạo thất bại ({exc}); tự lùi về CPU.")
    else:
        warnings.append("Không có DmlExecutionProvider; chạy trên CPU.")

    sess = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
    return sess, "cpu", "CPU"


def run_mdx_block(
    block_audio: np.ndarray,
    sess: Any,
    input_name: str,
    spec: ModelSpec,
    window: np.ndarray,
    overlap: float = 0.25,
    chunk_cb: Optional[Any] = None,
) -> np.ndarray:
    """Tách stem chính của một khối stereo `(2, N)` tại `spec.sample_rate`."""
    chunk_size = spec.hop_length * (spec.dim_t - 1)
    n_bins = spec.n_fft // 2 + 1
    n_samples = block_audio.shape[1]
    if n_samples == 0:
        return np.zeros((2, 0), dtype=np.float32)

    # Đệm thêm nếu khối ngắn hơn 1 chunk để tránh lỗi reflect pad vượt quá độ dài mảng
    min_len = max(chunk_size, n_samples)
    if n_samples < chunk_size:
        work = np.pad(block_audio, ((0, 0), (0, chunk_size - n_samples)), mode="constant")
    else:
        work = block_audio

    step = max(1, int(round(chunk_size * (1.0 - max(0.0, min(0.49, overlap))))))
    starts: list[int] = list(range(0, max(1, min_len - chunk_size + 1), step))
    last_start = max(0, min_len - chunk_size)
    if starts[-1] != last_start:
        starts.append(last_start)

    ov_win = _make_overlap_window(chunk_size, overlap)
    acc = np.zeros((2, min_len), dtype=np.float32)
    weight = np.zeros(min_len, dtype=np.float32)

    for idx, s in enumerate(starts):
        seg = work[:, s:s + chunk_size]
        stft_full = stft_mdx(seg, spec.n_fft, spec.hop_length, window)  # (2, n_bins, dim_t)
        stft_cut = stft_full[:, :spec.dim_f, :]
        spec_4ch = np.stack(
            [stft_cut[0].real, stft_cut[0].imag, stft_cut[1].real, stft_cut[1].imag],
            axis=0,
        )[None, ...].astype(np.float32, copy=False)  # (1, 4, dim_f, dim_t)

        pred_4ch = sess.run(None, {input_name: spec_4ch})[0][0]  # (4, dim_f, dim_t)
        pred_spec = np.zeros((2, n_bins, spec.dim_t), dtype=np.complex64)
        pred_spec[0, :spec.dim_f, :] = pred_4ch[0] + 1j * pred_4ch[1]
        pred_spec[1, :spec.dim_f, :] = pred_4ch[2] + 1j * pred_4ch[3]

        wav_chunk = istft_mdx(pred_spec, spec.n_fft, spec.hop_length, window, length=chunk_size)
        acc[:, s:s + chunk_size] += wav_chunk * ov_win[None, :]
        weight[s:s + chunk_size] += ov_win

        if chunk_cb is not None:
            chunk_cb(idx + 1, len(starts))

    acc /= np.maximum(weight[None, :], 1e-8)
    out = acc[:, :n_samples] * float(spec.compensate)
    return out


# ---------------------------------------------------------------------------
# Đọc / ghi / resample âm thanh (0% torch)
# ---------------------------------------------------------------------------

def _resample_stereo(audio: np.ndarray, src_sr: int, dst_sr: int, target_len: Optional[int] = None) -> np.ndarray:
    if src_sr == dst_sr:
        out = audio.astype(np.float32, copy=False)
    else:
        g = math.gcd(int(src_sr), int(dst_sr))
        up = int(dst_sr) // g
        down = int(src_sr) // g
        out = resample_poly(audio.astype(np.float32, copy=False), up, down, axis=-1).astype(np.float32)
    if target_len is not None:
        if out.shape[1] > target_len:
            out = out[:, :target_len]
        elif out.shape[1] < target_len:
            out = np.pad(out, ((0, 0), (0, target_len - out.shape[1])), mode="constant")
    return out


def _to_stereo(data: np.ndarray) -> np.ndarray:
    """Chuyển mảng `(N,)` hoặc `(N, C)` từ soundfile sang `(2, N)` float32."""
    if data.ndim == 1:
        mono = data.astype(np.float32, copy=False)
        return np.stack([mono, mono], axis=0)
    # soundfile trả (N, C)
    if data.shape[1] == 1:
        mono = data[:, 0].astype(np.float32, copy=False)
        return np.stack([mono, mono], axis=0)
    if data.shape[1] == 2:
        return data.T.astype(np.float32, copy=False).copy()
    if data.shape[1] == 6:
        # 5.1 (FL, FR, FC, LFE, BL, BR): giữ lời thoại ở center, hệ số cố định tránh pumping giữa các khối
        scale = np.float32(1.0 / (1.0 + 0.7071))
        fl = data[:, 0].astype(np.float32, copy=False)
        fr = data[:, 1].astype(np.float32, copy=False)
        fc = data[:, 2].astype(np.float32, copy=False)
        bl = data[:, 4].astype(np.float32, copy=False)
        br = data[:, 5].astype(np.float32, copy=False)
        left = (fl + 0.7071 * fc + 0.7071 * bl) * scale
        right = (fr + 0.7071 * fc + 0.7071 * br) * scale
        return np.stack([left, right], axis=0).astype(np.float32, copy=False)
    # Đa kênh khác: trộn các kênh chẵn vào L và lẻ vào R, chia đều theo số kênh mỗi bên
    even = data[:, 0::2].astype(np.float32, copy=False).mean(axis=1)
    odd = data[:, 1::2].astype(np.float32, copy=False).mean(axis=1)
    return np.stack([even, odd], axis=0).astype(np.float32, copy=False)


def _decode_non_wav_to_wav(input_path: Path, dst_wav: Path, target_sr: int, audio_index: int = 0) -> None:
    """Giải mã file audio/video non-WAV sang WAV stereo PCM16 bằng PyAV hoặc imageio_ffmpeg."""
    try:
        import av  # noqa: PLC0415
        import soundfile as sf  # noqa: PLC0415

        with av.open(str(input_path)) as container:
            streams = list(container.streams.audio)
            if not streams:
                raise RuntimeError(f"Không tìm thấy luồng âm thanh trong {input_path}")
            if audio_index >= len(streams):
                raise RuntimeError(f"audio_index={audio_index} vượt quá số luồng âm thanh ({len(streams)})")
            stream = streams[audio_index]
            resampler = av.AudioResampler(format="s16", layout="stereo", rate=target_sr)
            with sf.SoundFile(str(dst_wav), mode="w", samplerate=target_sr, channels=2, subtype="PCM_16") as wf:
                for frame in container.decode(stream):
                    for resampled in resampler.resample(frame):
                        arr = resampled.to_ndarray()  # (1, N*2) packed s16
                        wf.write(arr.reshape(-1, 2))
                for resampled in resampler.resample(None):
                    arr = resampled.to_ndarray()
                    wf.write(arr.reshape(-1, 2))
        return
    except Exception:
        pass

    import imageio_ffmpeg  # noqa: PLC0415

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    cmd = [
        ffmpeg, "-hide_banner", "-nostdin", "-y", "-v", "error",
        "-i", str(input_path),
        "-map", f"0:a:{audio_index}",
        "-vn", "-ac", "2", "-ar", str(target_sr), "-c:a", "pcm_s16le",
        str(dst_wav),
    ]
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=600,
        encoding="utf-8",
        errors="replace",
        creationflags=_NO_WINDOW,
    )
    if res.returncode != 0 or not dst_wav.is_file():
        raise RuntimeError(f"Giải mã âm thanh thất bại: {(res.stderr or '')[-400:]}")


def _write_wav_atomic(path: Path, audio: np.ndarray, sr: int, mono: bool = False) -> None:
    """Ghi WAV PCM_16 nguyên tử qua file `.part.wav`. `audio` có shape `(2, N)`."""
    import soundfile as sf  # noqa: PLC0415

    path.parent.mkdir(parents=True, exist_ok=True)
    clean = np.nan_to_num(audio, nan=0.0, posinf=1.0, neginf=-1.0)
    if mono:
        data = np.clip(clean.mean(axis=0), -1.0, 1.0).astype(np.float32, copy=False)
    else:
        data = np.clip(clean.T, -1.0, 1.0).astype(np.float32, copy=False)
    tmp = path.with_name(path.name + ".part.wav")
    try:
        sf.write(str(tmp), data, sr, subtype="PCM_16", format="WAV")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def separate_file(
    input_path: Path,
    out_dir: Path,
    stem: str,
    model_arg: Optional[str],
    sr_out: int,
    mono: bool,
    block_s: float,
    context_s: float,
    overlap: float,
    audio_index: int,
    backend: str,
    models_dir: Path,
) -> dict[str, Any]:
    import soundfile as sf  # noqa: PLC0415

    t0 = time.perf_counter()
    warnings: list[str] = []

    if not input_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy file đầu vào: {input_path}")
    if sr_out not in SUPPORTED_SR:
        raise ValueError(f"--sr phải thuộc {SUPPORTED_SR}, nhận {sr_out}")
    if block_s <= 0:
        raise ValueError("--block-s phải > 0")
    if context_s < 0:
        raise ValueError("--context-s phải >= 0")

    model_path, spec = resolve_model(model_arg, models_dir, auto_download=True)
    emit_progress("Nạp model", 0.02, spec.model_id)
    sess, backend_used, device_name = create_session(model_path, backend, warnings)
    input_name = sess.get_inputs()[0].name
    window = periodic_hann(spec.n_fft)

    need_vocals = stem in ("vocals", "both")
    need_music = stem in ("music", "both")
    out_dir.mkdir(parents=True, exist_ok=True)
    voc_path = out_dir / "vocals.wav"
    mus_path = out_dir / "music.wav"
    voc_tmp = out_dir / "vocals.wav.part.wav"
    mus_tmp = out_dir / "music.wav.part.wav"
    voc_writer: Any = None
    mus_writer: Any = None
    committed = False
    channels_out = 1 if mono else 2
    pad_m = 0 if sr_out == spec.sample_rate else int(0.25 * spec.sample_rate)

    def _write_block(writer: Any, seg: np.ndarray, pad_l: int, core_out: int) -> None:
        if core_out <= 0:
            return
        if sr_out == spec.sample_rate:
            chunk = seg[:, :core_out]
        else:
            left_out = int(round(pad_l * sr_out / spec.sample_rate))
            res = _resample_stereo(seg, spec.sample_rate, sr_out)
            chunk = res[:, left_out:left_out + core_out]
        if chunk.shape[1] < core_out:
            chunk = np.pad(chunk, ((0, 0), (0, core_out - chunk.shape[1])), mode="constant")
        chunk = np.nan_to_num(chunk, nan=0.0, posinf=1.0, neginf=-1.0)
        if mono:
            data = np.clip(chunk.mean(axis=0), -1.0, 1.0).astype(np.float32, copy=False)
        else:
            data = np.clip(chunk.T, -1.0, 1.0).astype(np.float32, copy=False)
        writer.write(data)

    try:
        if need_vocals:
            voc_writer = sf.SoundFile(
                str(voc_tmp), mode="w", samplerate=sr_out, channels=channels_out,
                subtype="PCM_16", format="WAV",
            )
        if need_music:
            mus_writer = sf.SoundFile(
                str(mus_tmp), mode="w", samplerate=sr_out, channels=channels_out,
                subtype="PCM_16", format="WAV",
            )

        with tempfile.TemporaryDirectory(prefix="nzm_sep_") as td:
            if input_path.suffix.lower() == ".wav":
                wav_path = input_path
            else:
                emit_progress("Đọc âm thanh", 0.05, input_path.name)
                wav_path = Path(td) / "decoded.wav"
                _decode_non_wav_to_wav(input_path, wav_path, spec.sample_rate, audio_index=audio_index)

            with sf.SoundFile(str(wav_path), mode="r") as rf:
                src_sr = rf.samplerate
                src_frames = len(rf)
                duration = src_frames / float(src_sr) if src_sr > 0 else 0.0
                total_model = int(round(duration * spec.sample_rate))
                total_out = int(round(duration * sr_out))

                block_src = max(1, int(round(block_s * src_sr)))
                ctx_src = int(round(context_s * src_sr))

                written_model = 0
                written_out = 0
                pos_src = 0
                while pos_src < src_frames:
                    core_src = min(block_src, src_frames - pos_src)
                    a_src = max(0, pos_src - ctx_src)
                    b_src = min(src_frames, pos_src + core_src + ctx_src)

                    rf.seek(a_src)
                    raw = rf.read(b_src - a_src, dtype="float32", always_2d=True)
                    mix_src = _to_stereo(raw)
                    mix_model = _resample_stereo(mix_src, src_sr, spec.sample_rate)

                    left_trim = int(round((pos_src - a_src) * spec.sample_rate / src_sr))
                    core_model = int(round(core_src * spec.sample_rate / src_sr))
                    core_out = int(round(core_src * sr_out / src_sr))
                    # Đảm bảo không lệch mẫu tích lũy ở khối cuối
                    if pos_src + core_src >= src_frames:
                        core_model = max(0, total_model - written_model)
                        core_out = max(0, total_out - written_out)

                    block_start_prog = 0.08 + 0.88 * (pos_src / max(1, src_frames))
                    block_span_prog = 0.88 * (core_src / max(1, src_frames))

                    def _cb(done_c: int, total_c: int) -> None:
                        frac = done_c / max(1, total_c)
                        sec_done = min(duration, (pos_src + core_src * frac) / max(1, src_sr))
                        emit_progress(
                            "Tách giọng",
                            block_start_prog + block_span_prog * frac,
                            f"{sec_done:.1f}s/{duration:.1f}s",
                        )

                    try:
                        primary = run_mdx_block(
                            mix_model, sess, input_name, spec, window, overlap=overlap, chunk_cb=_cb
                        )
                    except Exception as exc:
                        if backend == "auto" and backend_used == "directml":
                            warnings.append(f"DirectML lỗi khi tách khối ({exc}); chuyển khối còn lại sang CPU.")
                            del sess
                            gc.collect()
                            sess, backend_used, device_name = create_session(model_path, "cpu", warnings)
                            input_name = sess.get_inputs()[0].name
                            primary = run_mdx_block(
                                mix_model, sess, input_name, spec, window, overlap=overlap, chunk_cb=_cb
                            )
                        else:
                            raise

                    # Cắt bỏ phần đệm ngữ cảnh, giữ đệm nhỏ pad_m nếu cần resample sang sr_out
                    end_trim = left_trim + core_model
                    pad_l = min(pad_m, left_trim)
                    max_avail_r = max(0, mix_model.shape[1] - end_trim)
                    pad_r = min(pad_m, max_avail_r)
                    seg_start = left_trim - pad_l
                    seg_end = end_trim + pad_r

                    mix_seg = mix_model[:, seg_start:seg_end]
                    prim_seg = primary[:, seg_start:seg_end]
                    expected_seg = pad_l + core_model + pad_r
                    if mix_seg.shape[1] < expected_seg:
                        miss = expected_seg - mix_seg.shape[1]
                        mix_seg = np.pad(mix_seg, ((0, 0), (0, miss)), mode="constant")
                    if prim_seg.shape[1] < expected_seg:
                        miss = expected_seg - prim_seg.shape[1]
                        prim_seg = np.pad(prim_seg, ((0, 0), (0, miss)), mode="constant")

                    if spec.primary_stem == "vocals":
                        if need_vocals:
                            _write_block(voc_writer, prim_seg, pad_l, core_out)
                        if need_music:
                            _write_block(mus_writer, mix_seg - prim_seg, pad_l, core_out)
                    else:
                        if need_music:
                            _write_block(mus_writer, prim_seg, pad_l, core_out)
                        if need_vocals:
                            _write_block(voc_writer, mix_seg - prim_seg, pad_l, core_out)

                    written_model += core_model
                    written_out += core_out
                    pos_src += core_src

        if voc_writer is not None:
            voc_writer.close()
            voc_writer = None
        if mus_writer is not None:
            mus_writer.close()
            mus_writer = None

        outputs: dict[str, str] = {}
        if need_vocals:
            os.replace(voc_tmp, voc_path)
            outputs["vocals"] = str(voc_path.resolve())
        if need_music:
            os.replace(mus_tmp, mus_path)
            outputs["music"] = str(mus_path.resolve())
        committed = True
    finally:
        if voc_writer is not None:
            try:
                voc_writer.close()
            except Exception:
                pass
        if mus_writer is not None:
            try:
                mus_writer.close()
            except Exception:
                pass
        if not committed:
            if voc_tmp.exists():
                voc_tmp.unlink(missing_ok=True)
            if mus_tmp.exists():
                mus_tmp.unlink(missing_ok=True)

    # Giải phóng phiên ORT sớm để trả VRAM ngay
    del sess
    gc.collect()

    emit_progress("Hoàn tất", 1.0, f"{duration:.1f}s")
    elapsed_ms = int(round((time.perf_counter() - t0) * 1000.0))
    return {
        "ok": True,
        "backend_used": backend_used,
        "device": device_name,
        "model": spec.model_id,
        "model_file": str(model_path.resolve()),
        "sample_rate": sr_out,
        "mono": bool(mono),
        "outputs": outputs,
        "duration": round(duration, 4),
        "elapsed_ms": elapsed_ms,
        "warnings": warnings,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Tách giọng/nhạc nền bằng MDX-Net ONNX trên DirectML/CPU (0% PyTorch, 0% CUDA)."
    )
    p.add_argument("input", nargs="?", help="Đường dẫn file audio/video đầu vào")
    p.add_argument("--stem", choices=("vocals", "music", "both"), default="both", help="Stem cần xuất")
    p.add_argument("--out-dir", dest="out_dir", help="Thư mục ghi kết quả vocals.wav / music.wav")
    p.add_argument("--model", default=DEFAULT_MODEL_ID, help="Model ID (mdx-vocals-v1) hoặc đường dẫn .onnx")
    p.add_argument("--models-dir", dest="models_dir", default=str(DEFAULT_MODELS_DIR), help="Thư mục lưu model")
    p.add_argument("--sr", type=int, choices=SUPPORTED_SR, default=44100, help="Tần số lấy mẫu đầu ra")
    p.add_argument("--mono", action="store_true", help="Xuất mono thay vì stereo")
    p.add_argument("--block-s", type=float, default=60.0, help="Kích thước khối streaming (giây)")
    p.add_argument("--context-s", type=float, default=2.0, help="Đệm ngữ cảnh mỗi biên khối (giây)")
    p.add_argument("--overlap", type=float, default=0.25, help="Tỉ lệ chồng lấn giữa các chunk MDX (0..0.49)")
    p.add_argument("--audio-index", type=int, default=0, help="Chỉ số luồng âm thanh trong file video")
    p.add_argument("--backend", choices=("auto", "gpu", "cpu"), default="auto", help="Backend suy luận")
    p.add_argument("--download-model", action="store_true", help="Chỉ tải & kiểm chứng model rồi thoát")
    p.add_argument("--json", action="store_true", help="Xuất kết quả JSON duy nhất ra stdout")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    global _JSON_MODE
    t0 = time.perf_counter()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    want_json = "--json" in raw_argv
    parser = build_parser()
    err_buf = io.StringIO()
    try:
        if want_json:
            with contextlib.redirect_stderr(err_buf):
                args = parser.parse_args(raw_argv)
        else:
            args = parser.parse_args(raw_argv)
    except SystemExit as exc:
        if want_json and exc.code not in (0, None):
            msg = err_buf.getvalue().strip() or f"Tham số CLI không hợp lệ (exit {exc.code})"
            emit_json({
                "ok": False,
                "backend_used": "none",
                "error": msg,
                "elapsed_ms": int(round((time.perf_counter() - t0) * 1000.0)),
                "warnings": [],
            })
            return int(exc.code) if isinstance(exc.code, int) else 2
        raise
    _JSON_MODE = bool(args.json)

    try:
        models_dir = Path(args.models_dir)
        if args.download_model:
            model_path, spec = resolve_model(args.model, models_dir, auto_download=True)
            # Nếu đã có sẵn thì resolve_model trả về ngay; bảo đảm verify/sidecar tồn tại
            if spec.url:
                model_path = download_model(spec, models_dir, force=False)
            payload = {
                "ok": True,
                "backend_used": "none",
                "model": spec.model_id,
                "model_file": str(model_path.resolve()),
                "sha256": spec.sha256,
                "elapsed_ms": int(round((time.perf_counter() - t0) * 1000.0)),
                "warnings": [],
            }
            if args.json:
                emit_json(payload)
            else:
                print(f"Đã sẵn sàng model: {model_path}")
            return 0

        if not args.input or not args.out_dir:
            parser.error("Cần truyền <input> và --out-dir (hoặc dùng --download-model).")

        result = separate_file(
            input_path=Path(args.input),
            out_dir=Path(args.out_dir),
            stem=args.stem,
            model_arg=args.model,
            sr_out=args.sr,
            mono=args.mono,
            block_s=args.block_s,
            context_s=args.context_s,
            overlap=args.overlap,
            audio_index=args.audio_index,
            backend=args.backend,
            models_dir=models_dir,
        )
        if args.json:
            emit_json(result)
        else:
            print(f"[{result['backend_used']}] Xong trong {result['elapsed_ms']} ms → {result['outputs']}")
        return 0
    except SystemExit as exc:
        if args.json and exc.code not in (0, None):
            emit_json({
                "ok": False,
                "backend_used": "none",
                "error": f"Tham số CLI không hợp lệ (exit {exc.code})",
                "elapsed_ms": int(round((time.perf_counter() - t0) * 1000.0)),
                "warnings": [],
            })
            return int(exc.code) if isinstance(exc.code, int) else 2
        raise
    except Exception as exc:
        elapsed_ms = int(round((time.perf_counter() - t0) * 1000.0))
        payload = {
            "ok": False,
            "backend_used": "none",
            "error": str(exc),
            "elapsed_ms": elapsed_ms,
            "warnings": [],
        }
        if args.json:
            emit_json(payload)
        else:
            sys.stderr.write(f"LỖI: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
