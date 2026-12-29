"""Gỡ băng giọng đọc truyện có mốc thời gian từng câu/từ bằng faster-whisper (GPU CUDA / CPU) kèm cache."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from . import nzm_asr
from .config import cache_root_dir, choose_whisper_device, cpu_threads

TranscribeStatusCb = Optional[Callable[[str, float], None]]

_whisper_cache: dict[tuple[str, str, str], object] = {}


@dataclass
class AsrWord:
    start: float
    end: float
    word: str


@dataclass
class AsrSegment:
    start: float
    end: float
    text: str
    words: list[AsrWord] = field(default_factory=list)


@dataclass
class AsrTranscript:
    audio_path: str
    duration: float
    model: str
    device: str
    segments: list[AsrSegment]


def _get_whisper_model(model_name: str, device: str, compute_type: str):
    from faster_whisper import WhisperModel

    key = (model_name, device, compute_type)
    if key not in _whisper_cache:
        _whisper_cache.clear()
        _whisper_cache[key] = WhisperModel(
            model_name,
            device=device,
            compute_type=compute_type,
            cpu_threads=cpu_threads() if device == "cpu" else 0,
        )
    return _whisper_cache[key]


def _cache_path_for(audio_path: Path, model_name: str, language: str) -> Path:
    st = audio_path.stat()
    raw_key = f"{audio_path.resolve()}|{st.st_size}|{int(st.st_mtime)}|{model_name}|{language}"
    digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:20]
    return cache_root_dir() / f"asr_{digest}.json"


def transcribe_voiceover(
    audio_path: str | Path,
    audio_samples_16k: np.ndarray,
    duration: float,
    language: str = "vi",
    model_name: str = "large-v3-turbo-q5",
    device: str = "auto",
    batch_size: int = 16,
    use_cache: bool = True,
    status: TranscribeStatusCb = None,
    should_stop: Optional[Callable[[], bool]] = None,
    asr_engine: str = "",
) -> AsrTranscript:
    p = Path(audio_path)
    if nzm_asr.resolve_engine(asr_engine) == "nzm":
        seg_dicts, model_used, backend_used, dur_used = nzm_asr.transcribe_nzm(
            p,
            language=language or "vi",
            model=model_name or "large-v3-turbo-q5",
            device=device,
            use_cache=use_cache,
            status=status,
            should_stop=should_stop,
        )
        segs = [
            AsrSegment(
                start=s["start"],
                end=s["end"],
                text=s["text"],
                words=[AsrWord(w["start"], w["end"], w["word"]) for w in s["words"]],
            )
            for s in seg_dicts
        ]
        return AsrTranscript(
            audio_path=str(p),
            duration=dur_used or duration,
            model=model_used,
            device=backend_used,
            segments=segs,
        )

    cache_f = _cache_path_for(p, model_name, language)
    if use_cache and cache_f.is_file():
        try:
            raw = json.loads(cache_f.read_text(encoding="utf-8"))
            segs = [
                AsrSegment(
                    start=float(s["start"]),
                    end=float(s["end"]),
                    text=str(s["text"]),
                    words=[AsrWord(float(w["start"]), float(w["end"]), str(w["word"])) for w in s.get("words", [])],
                )
                for s in raw.get("segments", [])
            ]
            if segs:
                if status:
                    status("Đã nạp mốc thời gian giọng đọc từ bộ nhớ đệm", 1.0)
                return AsrTranscript(
                    audio_path=str(p),
                    duration=float(raw.get("duration", duration)),
                    model=str(raw.get("model", model_name)),
                    device=str(raw.get("device", "cache")),
                    segments=segs,
                )
        except Exception:
            pass

    dev = choose_whisper_device(device=device, model=model_name)
    if status:
        status(f"Nạp mô hình AI Whisper ({dev.model} trên {dev.device.upper()})...", 0.02)
    model = _get_whisper_model(dev.model, dev.device, dev.compute_type)

    kwargs = dict(
        language=language or None,
        beam_size=3,
        word_timestamps=True,
        vad_filter=True,
        vad_parameters=dict(min_silence_duration_ms=380, speech_pad_ms=220),
    )

    if dev.device == "cuda" and batch_size > 1:
        from faster_whisper import BatchedInferencePipeline

        pipe = BatchedInferencePipeline(model=model)
        seg_iter, tinfo = pipe.transcribe(audio_samples_16k, batch_size=batch_size, **kwargs)
    else:
        seg_iter, tinfo = model.transcribe(audio_samples_16k, condition_on_previous_text=False, **kwargs)

    total_dur = max(1.0, float(tinfo.duration or duration or 1.0))
    segments: list[AsrSegment] = []
    for s in seg_iter:
        if should_stop and should_stop():
            raise InterruptedError("Đã huỷ quá trình nhận diện giọng đọc.")
        words = [
            AsrWord(round(float(w.start), 3), round(float(w.end), 3), w.word.strip())
            for w in (s.words or [])
            if w.word and w.word.strip()
        ]
        txt = (s.text or "").strip()
        if txt:
            segments.append(AsrSegment(start=round(float(s.start), 3), end=round(float(s.end), 3), text=txt, words=words))
        if status:
            pct = min(0.99, max(0.05, float(s.end) / total_dur))
            status(f"Đang gỡ băng giọng đọc ({int(s.end)}s / {int(total_dur)}s)...", pct)

    segments.sort(key=lambda x: x.start)
    result = AsrTranscript(
        audio_path=str(p),
        duration=duration,
        model=dev.model,
        device=dev.device,
        segments=segments,
    )

    if use_cache and segments:
        try:
            cache_f.write_text(json.dumps(asdict(result), ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    if status:
        status("Đã gỡ băng giọng đọc hoàn tất", 1.0)
    return result
