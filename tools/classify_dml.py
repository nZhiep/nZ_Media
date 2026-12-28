#!/usr/bin/env python3
"""Phân loại âm thanh (speech / sing / music) bằng YAMNet ONNX trên DirectML / CPU (0% PyTorch, 0% transformers).

Giao diện CLI theo thiết kế AI_ENGINE_DESIGN.md mục 3.4:
    classify_dml.py <input> --spans prescan|<spans.json>
        [--model yamnet-onnx-v1] [--music-threshold 0.4]
        [--backend auto|gpu|cpu] [--models-dir <dir>]
        [--audio-index 0] [--download-model] [--json]

    classify_dml.py --download-model [--model yamnet-onnx-v1] [--models-dir <dir>] [--json]

Phụ thuộc: stdlib + numpy + scipy + soundfile/wave + onnxruntime (từ shared/ort_dml).
Đọc video/non-wav qua PyAV (`av`) hoặc fallback `imageio_ffmpeg`.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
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

DEFAULT_MODEL_ID = "yamnet-onnx-v1"
_MEDIA_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODELS_DIR = Path(os.environ.get("NZM_MODELS_DIR") or (_MEDIA_ROOT / "models")) / "classify"
DEFAULT_ORT_DML_DIR = Path(os.environ.get("NZM_ORT_DML_DIR") or (_MEDIA_ROOT / "shared" / "ort_dml"))

SR = 16000
WIN = 10.0
PATCH_SAMPLES = 15600  # 0.975 s @ 16 kHz (đầu vào cố định của yamnet_wave15600.onnx)
HOP_SAMPLES = 7680     # 0.48 s @ 16 kHz (bước trượt chuẩn của YAMNet)

# Đồng bộ nguyên văn với apps/nZ_CaptionVideo/nzcap/audio_classify.py
SPEECH_LABELS = [
    "Speech",
    "Male speech, man speaking",
    "Female speech, woman speaking",
    "Child speech, kid speaking",
    "Conversation",
    "Narration, monologue",
    "Speech synthesizer",
    "Babbling",
]
SING_LABELS = [
    "Singing",
    "Choir",
    "Yodeling",
    "Chant",
    "Male singing",
    "Female singing",
    "Child singing",
    "Rapping",
    "Humming",
    "Song",
    "Vocal music",
    "A capella",
    "Lullaby",
    "Christmas music",
]
MUSIC_LABELS = ["Music"]

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_JSON_MODE = False


@dataclass(frozen=True)
class ModelFile:
    filename: str
    url: str
    sha256: str


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    model_file: ModelFile
    class_map_file: ModelFile
    input_name: str = "waveform"
    output_name: str = "scores"
    patch_samples: int = PATCH_SAMPLES
    hop_samples: int = HOP_SAMPLES
    sample_rate: int = SR


# Model YAMNet ONNX cố định shape [15600] -> scores [1, 521], STFT/log-mel tích hợp sẵn trong graph.
# Xuất từ google/yamnet (Apache-2.0) bởi Bragi GmbH, sai số tối đa 6.0e-6 so với TF Hub.
MODEL_REGISTRY: dict[str, ModelSpec] = {
    "yamnet-onnx-v1": ModelSpec(
        model_id="yamnet-onnx-v1",
        model_file=ModelFile(
            filename="yamnet_wave15600.onnx",
            url="https://huggingface.co/bragigmbh/yamnet-onnx/resolve/main/yamnet_wave15600.onnx",
            sha256="eeb6971b50009526c918a324b8816c83b266856830c375cb3181efbce0f727a3",
        ),
        class_map_file=ModelFile(
            filename="yamnet_class_map.csv",
            url="https://huggingface.co/bragigmbh/yamnet-onnx/resolve/main/yamnet_class_map.csv",
            sha256="cdf24d193e196d9e95912a2667051ae203e92a2ba09449218ccb40ef787c6df2",
        ),
    ),
}

MODEL_ALIASES: dict[str, str] = {
    "yamnet-onnx-v1": "yamnet-onnx-v1",
    "yamnet": "yamnet-onnx-v1",
    "yamnet-onnx": "yamnet-onnx-v1",
    "yamnet_wave15600": "yamnet-onnx-v1",
    "yamnet_wave15600.onnx": "yamnet-onnx-v1",
}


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
    ort_dir = Path(os.environ.get("NZM_ORT_DML_DIR") or DEFAULT_ORT_DML_DIR)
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


def _download_file(spec: ModelFile, models_dir: Path, force: bool = False) -> Path:
    """Tải file model nguyên tử (.part + Range resume) và kiểm tra SHA-256 + sidecar .sha256."""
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
    headers = {"User-Agent": "nZ_Media-ClassifyDML/1.0"}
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
        total = content_len + (existing if mode == "ab" else 0)
        downloaded = existing if mode == "ab" else 0
        last_report = 0.0
        with open(part, mode) as out:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                downloaded += len(chunk)
                now = time.monotonic()
                if total > 0 and (now - last_report >= 0.2 or downloaded >= total):
                    emit_progress(
                        "Tải model",
                        downloaded / total,
                        f"{spec.filename} ({downloaded / (1024 * 1024):.1f}/{total / (1024 * 1024):.1f} MB)",
                    )
                    last_report = now

    digest = _sha256_file(part).lower()
    if digest != spec.sha256.lower():
        try:
            part.unlink()
        except OSError:
            pass
        raise RuntimeError(
            f"SHA-256 không khớp cho {spec.filename}: nhận {digest}, cần {spec.sha256}"
        )

    os.replace(part, target)
    sidecar.write_text(f"{digest}  {spec.filename}\n", encoding="utf-8")
    emit_progress("Tải model", 1.0, f"Đã xác minh {spec.filename}")
    return target


def download_model(spec: ModelSpec, models_dir: Path, force: bool = False) -> tuple[Path, Path]:
    model_path = _download_file(spec.model_file, models_dir, force=force)
    class_map_path = _download_file(spec.class_map_file, models_dir, force=force)
    return model_path, class_map_path


def resolve_model(
    model_arg: Optional[str],
    models_dir: Path,
    allow_download: bool = False,
) -> tuple[Path, Path, ModelSpec]:
    raw = (model_arg or DEFAULT_MODEL_ID).strip()
    key = MODEL_ALIASES.get(raw.lower())
    if key is not None:
        spec = MODEL_REGISTRY[key]
        model_path = models_dir / spec.model_file.filename
        class_map_path = models_dir / spec.class_map_file.filename
        if model_path.is_file() and class_map_path.is_file():
            return model_path, class_map_path, spec
        if allow_download:
            model_path, class_map_path = download_model(spec, models_dir)
            return model_path, class_map_path, spec
        raise RuntimeError(
            f"Chưa có model {spec.model_id} tại {models_dir}. "
            "Chạy với --download-model để tải (~16 MB)."
        )

    # Cho phép truyền đường dẫn trực tiếp tới file .onnx kèm yamnet_class_map.csv cùng thư mục
    cand = Path(raw)
    if cand.is_file():
        class_map = cand.parent / "yamnet_class_map.csv"
        if not class_map.is_file():
            raise RuntimeError(f"Thiếu yamnet_class_map.csv cạnh {cand}")
        spec = MODEL_REGISTRY[DEFAULT_MODEL_ID]
        return cand, class_map, spec

    raise RuntimeError(
        f"Không nhận diện được model '{raw}'. Hỗ trợ: {', '.join(MODEL_REGISTRY.keys())}"
    )


def load_class_indices(class_map_path: Path) -> dict[str, list[int]]:
    """Ánh xạ yamnet_class_map.csv -> chỉ số nhãn cho (speech, sing, music)."""
    names: dict[str, int] = {}
    with open(class_map_path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            display_name = (row.get("display_name") or "").strip()
            idx_str = (row.get("index") or "").strip()
            if display_name and idx_str:
                names[display_name] = int(idx_str)

    indices = {
        "speech": [names[n] for n in SPEECH_LABELS if n in names],
        "sing": [names[n] for n in SING_LABELS if n in names],
        "music": [names[n] for n in MUSIC_LABELS if n in names],
    }
    for group, idxs in indices.items():
        if not idxs:
            raise RuntimeError(f"Không tìm thấy nhãn AudioSet nào cho nhóm '{group}' trong {class_map_path}")
    return indices


def create_session(model_path: Path, backend: str, warnings: list[str]) -> tuple[Any, str]:
    """Khởi tạo phiên ONNX Runtime DirectML hoặc CPU; ép lỗi nếu --backend gpu thiếu DML."""
    ort = _load_onnxruntime()
    avail = list(ort.get_available_providers())
    has_dml = "DmlExecutionProvider" in avail

    want = (backend or "auto").strip().lower()
    if want == "gpu":
        if not has_dml:
            raise RuntimeError(
                f"Đã yêu cầu --backend gpu nhưng không có DmlExecutionProvider "
                f"(khả dụng: {avail}). Kiểm tra {DEFAULT_ORT_DML_DIR}."
            )
        so = ort.SessionOptions()
        so.enable_mem_pattern = False
        so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        sess = ort.InferenceSession(
            str(model_path),
            sess_options=so,
            providers=["DmlExecutionProvider", "CPUExecutionProvider"],
        )
        if "DmlExecutionProvider" not in sess.get_providers():
            raise RuntimeError("DmlExecutionProvider không kích hoạt được khi nạp model.")
        return sess, "directml"

    if want == "cpu":
        sess = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        return sess, "cpu"

    # auto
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
                return sess, "directml"
            warnings.append("DmlExecutionProvider không kích hoạt; đã lùi về CPU.")
        except Exception as exc:
            warnings.append(f"DirectML lỗi khởi tạo ({exc}); đã lùi về CPU.")
    else:
        warnings.append(f"Không có DmlExecutionProvider (khả dụng: {avail}); chạy CPU.")

    sess = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
    return sess, "cpu"


def _to_mono_f32(arr: np.ndarray) -> np.ndarray:
    if arr.ndim == 2:
        return np.ascontiguousarray(arr.mean(axis=1), dtype=np.float32)
    return np.ascontiguousarray(arr, dtype=np.float32)


def _resample_to_sr(audio: np.ndarray, orig_sr: int, target_sr: int) -> np.ndarray:
    if orig_sr == target_sr or audio.size == 0:
        return np.ascontiguousarray(audio, dtype=np.float32)
    g = math.gcd(int(orig_sr), int(target_sr))
    up = int(target_sr) // g
    down = int(orig_sr) // g
    return np.ascontiguousarray(resample_poly(audio, up, down), dtype=np.float32)


def _read_wav_stdlib(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    if sw == 2:
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 4:
        arr = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    elif sw == 1:
        arr = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise RuntimeError(f"Định dạng PCM WAV không hỗ trợ: sampwidth={sw}")
    if ch > 1:
        arr = arr.reshape(-1, ch).mean(axis=1)
    return np.ascontiguousarray(arr, dtype=np.float32), int(sr)


def _load_audio_pyav(path: Path, audio_index: int, target_sr: int) -> np.ndarray:
    import av  # noqa: PLC0415

    chunks: list[np.ndarray] = []
    with av.open(str(path)) as container:
        audio_streams = [s for s in container.streams if s.type == "audio"]
        if not audio_streams:
            raise RuntimeError(f"Không có luồng âm thanh trong {path}")
        if audio_index >= len(audio_streams):
            raise RuntimeError(
                f"audio_index={audio_index} vượt số luồng âm thanh ({len(audio_streams)})"
            )
        stream = audio_streams[audio_index]
        resampler = av.AudioResampler(format="flt", layout="mono", rate=target_sr)
        for frame in container.decode(stream):
            for out_frame in resampler.resample(frame):
                arr = out_frame.to_ndarray()
                chunks.append(arr.reshape(-1).astype(np.float32, copy=False))
        for out_frame in resampler.resample(None):
            arr = out_frame.to_ndarray()
            chunks.append(arr.reshape(-1).astype(np.float32, copy=False))
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.ascontiguousarray(np.concatenate(chunks), dtype=np.float32)


def _load_audio_ffmpeg(path: Path, audio_index: int, target_sr: int) -> np.ndarray:
    import imageio_ffmpeg  # noqa: PLC0415

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        tmp_wav = Path(tf.name)
    try:
        cmd = [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-i",
            str(path),
            "-map",
            f"0:a:{max(0, int(audio_index))}",
            "-ac",
            "1",
            "-ar",
            str(target_sr),
            "-f",
            "wav",
            "-acodec",
            "pcm_s16le",
            str(tmp_wav),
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
        if res.returncode != 0:
            raise RuntimeError(f"ffmpeg giải mã lỗi: {res.stderr.strip()}")
        audio, sr = _read_wav_stdlib(tmp_wav)
        return _resample_to_sr(audio, sr, target_sr)
    finally:
        try:
            tmp_wav.unlink()
        except OSError:
            pass


def load_audio_mono(path: Path, audio_index: int = 0, target_sr: int = SR) -> np.ndarray:
    """Đọc file âm thanh/video sang mono float32 @ target_sr (ưu tiên soundfile/wave -> PyAV -> ffmpeg)."""
    if not path.is_file():
        raise RuntimeError(f"Không tìm thấy file đầu vào: {path}")

    ext = path.suffix.lower()
    if audio_index == 0 and ext in (".wav", ".flac", ".ogg", ".aiff", ".aif"):
        try:
            import soundfile as sf  # noqa: PLC0415

            data, sr = sf.read(str(path), dtype="float32", always_2d=False)
            return _resample_to_sr(_to_mono_f32(data), int(sr), target_sr)
        except Exception:
            if ext == ".wav":
                audio, sr = _read_wav_stdlib(path)
                return _resample_to_sr(audio, sr, target_sr)

    try:
        return _load_audio_pyav(path, audio_index, target_sr)
    except Exception:
        return _load_audio_ffmpeg(path, audio_index, target_sr)


def prescan_spans(duration: float, step: float = 30.0) -> list[tuple[float, float]]:
    """Cửa sổ 10 s cách nhau `step` giây — khớp audio_classify.prescan_spans()."""
    spans: list[tuple[float, float]] = []
    t = 0.0
    while t < duration:
        spans.append((t, min(duration, t + WIN)))
        t += step
    return [s for s in spans if s[1] - s[0] >= 2.0] or [(0.0, max(duration, 0.1))]


def parse_spans_file(path: Path) -> list[tuple[float, float]]:
    """Đọc spans.json định dạng [[start, end], ...]."""
    if not path.is_file():
        raise RuntimeError(f"Không tìm thấy file spans: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(f"spans.json không hợp lệ ({path}): {exc}") from exc
    if not isinstance(raw, list):
        raise RuntimeError("spans.json phải là mảng JSON [[start, end], ...].")
    spans: list[tuple[float, float]] = []
    for i, item in enumerate(raw):
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise RuntimeError(f"Phần tử spans[{i}] phải là cặp [start, end].")
        s, e = float(item[0]), float(item[1])
        if not (math.isfinite(s) and math.isfinite(e)) or e < s:
            raise RuntimeError(f"Khoảng spans[{i}] không hợp lệ: [{s}, {e}].")
        spans.append((max(0.0, s), max(0.0, e)))
    return spans


def slice_patches(seg: np.ndarray, patch_samples: int = PATCH_SAMPLES, hop_samples: int = HOP_SAMPLES) -> list[np.ndarray]:
    """Chia một đoạn âm thanh thành các patch cố định 15600 mẫu (0.975 s) bước 7680 mẫu (0.48 s)."""
    seg = np.nan_to_num(seg, nan=0.0, posinf=1.0, neginf=-1.0)
    n = int(seg.shape[0])
    if n == 0:
        return [np.zeros(patch_samples, dtype=np.float32)]
    if n <= patch_samples:
        out = np.zeros(patch_samples, dtype=np.float32)
        out[:n] = np.clip(seg, -1.0, 1.0)
        return [out]

    patches: list[np.ndarray] = []
    pos = 0
    while pos < n:
        end = pos + patch_samples
        if end <= n:
            patches.append(np.ascontiguousarray(np.clip(seg[pos:end], -1.0, 1.0), dtype=np.float32))
            if end == n:
                break
        else:
            # Bao phủ phần đuôi nếu còn ít nhất 1 bước hop (0.48 s) chưa được lấy mẫu riêng
            if n - pos >= hop_samples:
                buf = np.zeros(patch_samples, dtype=np.float32)
                buf[: n - pos] = np.clip(seg[pos:n], -1.0, 1.0)
                patches.append(buf)
            break
        pos += hop_samples
    return patches


def compute_music_ratio(scores: list[dict[str, float]], music_threshold: float) -> float:
    if not scores:
        return 0.0
    return sum(1 for s in scores if float(s["music"]) >= music_threshold) / len(scores)


def classify_audio(
    audio: np.ndarray,
    spans: list[tuple[float, float]],
    session: Any,
    spec: ModelSpec,
    class_idx: dict[str, list[int]],
    progress: bool = True,
) -> list[dict[str, float]]:
    """Chấm điểm từng span bằng trung bình xác suất YAMNet theo các patch 0.975 s, rồi lấy max theo nhóm nhãn."""
    results: list[dict[str, float]] = []
    total = len(spans)
    if total == 0:
        return results

    sr = spec.sample_rate
    inp_name = spec.input_name
    out_name = spec.output_name
    speech_idx = class_idx["speech"]
    sing_idx = class_idx["sing"]
    music_idx = class_idx["music"]
    n_samples = int(audio.shape[0])

    for i, (s, e) in enumerate(spans):
        a = max(0, min(n_samples, int(round(s * sr))))
        b = max(a, min(n_samples, int(round(e * sr))))
        seg = audio[a:b]
        patches = slice_patches(seg, spec.patch_samples, spec.hop_samples)

        frame_scores = [
            session.run([out_name], {inp_name: patch})[0][0]
            for patch in patches
        ]
        mean_prob = np.mean(np.stack(frame_scores, axis=0), axis=0)

        results.append(
            {
                "start": round(float(s), 4),
                "end": round(float(e), 4),
                "speech": round(float(mean_prob[speech_idx].max()), 6),
                "sing": round(float(mean_prob[sing_idx].max()), 6),
                "music": round(float(mean_prob[music_idx].max()), 6),
            }
        )
        if progress:
            emit_progress("Phân loại âm thanh", (i + 1) / total, f"{i + 1}/{total} cửa sổ")
    return results


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Phân loại lời nói / lời hát / nhạc bằng YAMNet ONNX (DirectML / CPU, 0% PyTorch)."
    )
    p.add_argument("input", nargs="?", help="File audio hoặc video đầu vào.")
    p.add_argument(
        "--spans",
        default="prescan",
        help="'prescan' (10 s mỗi 30 s) hoặc đường dẫn file spans.json ([[start, end], ...]).",
    )
    p.add_argument("--model", default=DEFAULT_MODEL_ID, help=f"ID model hoặc đường dẫn .onnx (mặc định: {DEFAULT_MODEL_ID}).")
    p.add_argument("--music-threshold", type=float, default=0.4, help="Ngưỡng nhạc để tính music_ratio (mặc định: 0.4).")
    p.add_argument("--backend", choices=("auto", "gpu", "cpu"), default="auto", help="Backend thực thi (mặc định: auto).")
    p.add_argument("--models-dir", default=str(DEFAULT_MODELS_DIR), help="Thư mục lưu model classify.")
    p.add_argument("--audio-index", type=int, default=0, help="Chỉ số luồng âm thanh trong video (mặc định: 0).")
    p.add_argument("--download-model", action="store_true", help="Tải và kiểm chứng SHA-256 model nếu chưa có.")
    p.add_argument("--json", action="store_true", help="Xuất đúng 1 JSON object lên stdout.")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    global _JSON_MODE
    t0 = time.perf_counter()
    parser = build_parser()
    args = parser.parse_args(argv)
    _JSON_MODE = bool(args.json)

    models_dir = Path(args.models_dir)
    warnings: list[str] = []
    backend_used = ""
    model_id = str(args.model or DEFAULT_MODEL_ID)

    try:
        # Chế độ chỉ tải model
        if args.download_model and not args.input:
            model_path, class_map_path, spec = resolve_model(args.model, models_dir, allow_download=True)
            payload = {
                "ok": True,
                "backend_used": "",
                "model": spec.model_id,
                "model_path": str(model_path),
                "class_map_path": str(class_map_path),
                "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                "warnings": warnings,
            }
            if args.json:
                emit_json(payload)
            else:
                print(f"Đã sẵn sàng model {spec.model_id}: {model_path}")
            return 0

        if not args.input:
            parser.error("Cần truyền đường dẫn <input> (hoặc dùng --download-model).")

        model_path, class_map_path, spec = resolve_model(
            args.model, models_dir, allow_download=bool(args.download_model)
        )
        model_id = spec.model_id
        class_idx = load_class_indices(class_map_path)

        emit_progress("Nạp model", 0.05, spec.model_id)
        session, backend_used = create_session(model_path, args.backend, warnings)

        input_path = Path(args.input)
        emit_progress("Đọc âm thanh", 0.1, input_path.name)
        audio = load_audio_mono(input_path, audio_index=args.audio_index, target_sr=spec.sample_rate)
        duration = float(audio.shape[0]) / float(spec.sample_rate)

        spans_arg = str(args.spans or "prescan").strip()
        if spans_arg.lower() == "prescan":
            spans = prescan_spans(duration)
        else:
            spans = parse_spans_file(Path(spans_arg))

        scores = classify_audio(audio, spans, session, spec, class_idx, progress=True)
        ratio = compute_music_ratio(scores, float(args.music_threshold))
        elapsed_ms = int((time.perf_counter() - t0) * 1000)

        payload = {
            "ok": True,
            "backend_used": backend_used,
            "model": model_id,
            "duration": round(duration, 4),
            "music_ratio": round(ratio, 6),
            "scores": scores,
            "elapsed_ms": elapsed_ms,
            "warnings": warnings,
        }
        if args.json:
            emit_json(payload)
        else:
            print(
                f"ok backend={backend_used} model={model_id} duration={duration:.2f}s "
                f"music_ratio={ratio:.3f} spans={len(scores)} elapsed_ms={elapsed_ms}"
            )
        return 0
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        if args.json:
            emit_json(
                {
                    "ok": False,
                    "error": str(exc),
                    "backend_used": backend_used,
                    "model": model_id,
                    "elapsed_ms": elapsed_ms,
                    "warnings": warnings,
                }
            )
        else:
            sys.stderr.write(f"Lỗi: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
