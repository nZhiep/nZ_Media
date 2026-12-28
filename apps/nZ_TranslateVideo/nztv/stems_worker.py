"""Chạy BÊN TRONG Python dùng chung (có demucs/torch): tách âm thanh video thành NHẠC (không giọng).

Dùng: python stems_worker.py <video> <out_music.wav> [device]
Ghi wav stereo 44.1 kHz 16-bit gồm mọi nguồn trừ giọng (trống + bass + nhạc cụ + tiếng nền).
Xử lý theo khối 60s để video dài không ngốn RAM/VRAM.
"""
import os
import subprocess
import sys
import tempfile
import wave

BLOCK = 60.0
CONTEXT = 2.0
MODEL = "htdemucs"


def main() -> int:
    video, out = sys.argv[1], sys.argv[2]
    device = sys.argv[3] if len(sys.argv) > 3 else "auto"
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    import numpy as np
    import torch
    from demucs.apply import apply_model
    from demucs.pretrained import get_model

    ffmpeg = os.environ["NZTV_FFMPEG_EXE"]
    if device == "auto":
        device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"Nạp model {MODEL} (lần đầu sẽ tải về ~80 MB)...", flush=True)
    model = get_model(MODEL)
    model.eval()
    sr = model.samplerate
    voc = model.sources.index("vocals")

    with tempfile.TemporaryDirectory() as td:
        mix = os.path.join(td, "mix.wav")
        r = subprocess.run([ffmpeg, "-y", "-v", "error", "-i", video, "-vn", "-ac", "2", "-ar", str(sr),
                            "-c:a", "pcm_s16le", mix], capture_output=True, text=True)
        if r.returncode != 0:
            print("Không đọc được âm thanh video:", r.stderr[-300:], flush=True)
            return 2
        with wave.open(mix, "rb") as wf, wave.open(out, "wb") as wo:
            wo.setnchannels(2)
            wo.setsampwidth(2)
            wo.setframerate(sr)
            total = wf.getnframes()
            block, ctx = int(BLOCK * sr), int(CONTEXT * sr)
            pos = 0
            while pos < total:
                a, b = max(0, pos - ctx), min(total, pos + block + ctx)
                wf.setpos(a)
                raw = np.frombuffer(wf.readframes(b - a), dtype=np.int16).astype(np.float32) / 32768.0
                x = torch.from_numpy(raw.reshape(-1, 2).T.copy())
                ref = x.mean(0)
                mean, std = ref.mean(), ref.std() + 1e-8
                with torch.inference_mode():
                    ys = apply_model(model, ((x - mean) / std)[None], device=device, split=True,
                                     overlap=0.25, shifts=1, progress=False)[0]
                keep = [i for i in range(ys.shape[0]) if i != voc]
                y = ys[keep].sum(0) * std + mean          # (2, n) nhạc không giọng
                y = y[:, pos - a: pos - a + min(block, total - pos)]
                pcm = (y.clamp(-1, 1).T.contiguous().cpu().numpy() * 32767).astype(np.int16)
                wo.writeframes(pcm.tobytes())
                pos += block
                print(f"Tách nhạc {min(100, int(100 * pos / total))}%", flush=True)
    if device == "cuda":
        torch.cuda.empty_cache()
    return 0


if __name__ == "__main__":
    sys.exit(main())
