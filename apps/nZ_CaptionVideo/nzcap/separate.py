"""Tách giọng khỏi nhạc nền bằng Demucs (htdemucs) — chỉ để máy NGHE rõ hơn.

Kết quả (giọng, 16kHz mono) chỉ dùng cho nhận dạng; video xuất ra vẫn dùng âm thanh gốc.
Xử lý theo khối 60s để video 1 giờ không ngốn RAM/VRAM (8GB trên RTX 4060/5060).
"""
from __future__ import annotations

import os
import wave
from typing import Callable, Optional

import numpy as np

from . import media, nzm_separate

MODEL = "htdemucs"
BLOCK = 60.0      # giây mỗi khối
CONTEXT = 2.0     # giây đệm hai bên mỗi khối (cắt bỏ sau khi tách) để không lộ đường nối

ProgressCb = Optional[Callable[[float], None]]


def available() -> bool:
    if nzm_separate.resolve_engine() == "nzm":
        return nzm_separate.available()
    try:
        import demucs  # noqa: F401
        import torch  # noqa: F401
        return True
    except Exception:
        return False


def torch_cuda() -> bool:
    try:
        import torch

        return torch.cuda.is_available()
    except Exception:
        return False


def separate_vocals(video: str, tmpdir: str, audio_index: int = 0, duration: float = 0.0,
                    device: str = "auto", progress: ProgressCb = None) -> np.ndarray:
    """Trả về giọng (float32, 16kHz, mono)."""
    if nzm_separate.resolve_engine() == "nzm":
        return nzm_separate.separate_vocals_nzm(
            video, tmpdir, audio_index=audio_index, duration=duration,
            device=device, progress=progress, block_s=BLOCK, context_s=CONTEXT,
        )
    import julius
    import torch
    from demucs.apply import apply_model
    from demucs.pretrained import get_model

    if device == "auto":
        device = "cuda" if torch.cuda.is_available() else "cpu"
    progress = progress or (lambda p: None)

    model = get_model(MODEL)
    model.eval()
    sr = model.samplerate
    vocal_idx = model.sources.index("vocals")

    wav_path = os.path.join(tmpdir, "mix44k.wav")
    media.run_ffmpeg(["-i", video, "-map", f"0:a:{audio_index}", "-vn", "-ac", "2", "-ar", str(sr),
                      "-c:a", "pcm_s16le", wav_path], duration=duration,
                     progress=lambda p: progress(p * 0.05))

    out_parts: list[np.ndarray] = []
    with wave.open(wav_path, "rb") as wf:
        total = wf.getnframes()
        block, ctx = int(BLOCK * sr), int(CONTEXT * sr)
        pos = 0
        while pos < total:
            a = max(0, pos - ctx)
            b = min(total, pos + block + ctx)
            wf.setpos(a)
            raw = np.frombuffer(wf.readframes(b - a), dtype=np.int16).astype(np.float32) / 32768.0
            x = torch.from_numpy(raw.reshape(-1, 2).T.copy())            # (2, n)
            ref = x.mean(0)
            mean, std = ref.mean(), ref.std() + 1e-8
            with torch.inference_mode():
                y = apply_model(model, ((x - mean) / std)[None], device=device, split=True,
                                overlap=0.25, shifts=1, progress=False)[0, vocal_idx]
            y = y * std + mean
            y = y.mean(0)                                                # mono
            y = y[pos - a: pos - a + min(block, total - pos)]            # bỏ phần đệm
            y16 = julius.resample_frac(y.float().cpu(), sr, 16000)
            out_parts.append(y16.numpy().astype(np.float32))
            pos += block
            progress(0.05 + 0.95 * min(1.0, pos / total))

    del model
    if device == "cuda":
        torch.cuda.empty_cache()
    return np.concatenate(out_parts) if out_parts else np.zeros(0, np.float32)
