"""Run inside the local Đọc Việt environment. Input via JSON on stdin only."""
from pathlib import Path
import json
import os
import sys

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", NZ_TTS_POST="classic")
sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
import tts_engine as tts

if __name__=="__main__":
    jobs=json.loads(sys.stdin.buffer.read().decode("utf8"))
    tts.set_mode("cpu_int8",warmup=False)
    for job in jobs:
        if job["voice"] not in tts.BUILTIN_VOICES or job["tone"] not in tts.TONES:
            raise ValueError("Không có giọng hoặc sắc thái Đọc Việt")
        clip=tts.synthesize_mp3(job["text"],job["voice"],tone=job["tone"],speed=job["speed"])
        if not clip:
            raise RuntimeError("Đọc Việt trả về bản thu rỗng")
        Path(job["output"]).write_bytes(clip)
