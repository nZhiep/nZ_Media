"""Nhận dạng lời nói bằng faster-whisper (VAD + thời gian từng từ)."""
from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from typing import Callable, Optional

from . import media
from . import nzm_asr
from .config import choose_device, cpu_threads
from . import audio_classify as ac
from . import separate as sep
from .audio_classify import ClassifyOptions
from .filters import FilterOptions, apply_filters
from .project import Segment, Transcript, Word

StatusCb = Optional[Callable[[str, float], None]]   # (giai đoạn, 0..1)


class Cancelled(Exception):
    pass


@dataclass
class TranscribeOptions:
    language: str = "vi"
    model: str | None = None            # None = theo thiết bị (GPU large-v3 / CPU small)
    device: str = "auto"
    compute_type: str | None = None
    beam_size: int = 5
    batch_size: int = 8                 # chỉ dùng trên GPU (BatchedInferencePipeline)
    vad: bool = True
    vad_min_silence_ms: int = 500
    vad_speech_pad_ms: int = 300
    hotwords: str = ""                  # tên riêng/thuật ngữ, cách nhau bằng dấu phẩy
    audio_index: int = 0
    filters: FilterOptions = field(default_factory=FilterOptions)
    # M2 — nhận diện nhạc / lời hát và tách giọng
    classify: str = "auto"              # auto (có thư viện thì bật) | on | off
    separate: str = "auto"              # auto (nhạc nhiều thì bật) | on | off
    separate_music_ratio: float = 0.3   # tỉ lệ nhạc tối thiểu để auto tách giọng
    classify_opts: ClassifyOptions = field(default_factory=ClassifyOptions)
    # Chuyển đổi M1: "legacy" (faster-whisper) | "nzm" (whisper.cpp, 0% PyTorch/CUDA) | "auto"
    asr_engine: str = ""


_model_cache: dict[tuple, object] = {}


def _read_wav(path: str):
    import wave

    import numpy as np

    with wave.open(path, "rb") as w:
        raw = w.readframes(w.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def _write_wav_16k(path: str, audio) -> None:
    import wave

    import numpy as np

    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim > 1:
        arr = arr.mean(axis=1)
    arr = np.nan_to_num(arr, nan=0.0, posinf=1.0, neginf=-1.0)
    pcm = (np.clip(arr, -1.0, 1.0) * 32767.0).round().astype(np.int16)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm.tobytes())


def _load_model(name: str, device: str, compute_type: str):
    from faster_whisper import WhisperModel

    key = (name, device, compute_type)
    if key not in _model_cache:
        _model_cache.clear()      # chỉ giữ 1 model để tiết kiệm VRAM
        _model_cache[key] = WhisperModel(name, device=device, compute_type=compute_type,
                                         cpu_threads=cpu_threads() if device == "cpu" else 0)
    return _model_cache[key]


def transcribe(video: str, opts: TranscribeOptions | None = None, status: StatusCb = None,
               should_stop: Callable[[], bool] | None = None) -> Transcript:
    opts = opts or TranscribeOptions()
    status = status or (lambda stage, p: None)
    engine = nzm_asr.resolve_engine(opts.asr_engine)
    if engine == "nzm":
        info = media.probe(video)
        if not info.audio:
            raise ValueError("Video không có luồng âm thanh.")
        st = os.stat(video)
        with tempfile.TemporaryDirectory(prefix="nzcap_") as tmp:
            wav = os.path.join(tmp, "audio.wav")
            status("Tách âm thanh", 0.0)
            media.extract_audio(video, wav, opts.audio_index, info.duration,
                                progress=lambda p: status("Tách âm thanh", p))
            audio = _read_wav(wav)
            asr_wav = wav

            use_cls = opts.classify == "on" or (opts.classify == "auto" and ac.available())
            clf = None
            music_ratio = -1.0
            do_sep = opts.separate == "on" and sep.available()
            try:
                if use_cls:
                    status("Nạp bộ phân loại âm thanh", 0.0)
                    clf = ac.AudioClassifier(device=opts.device)
                if opts.separate == "auto" and sep.available() and clf is not None:
                    sep_is_nzm = sep.nzm_separate.resolve_engine() == "nzm" and sep.nzm_separate.available()
                    feasible = sep_is_nzm or sep.torch_cuda() or info.duration <= 600
                    if feasible:
                        sc = clf.score(audio, ac.prescan_spans(info.duration), opts.classify_opts.batch_size,
                                       progress=lambda p: status("Quét nhạc nền", p))
                        music_ratio = ac.music_ratio(sc, opts.classify_opts)
                        do_sep = music_ratio >= opts.separate_music_ratio
                if do_sep:
                    if should_stop and should_stop():
                        raise Cancelled()
                    voc_audio = sep.separate_vocals(video, tmp, opts.audio_index, info.duration,
                                                    device=opts.device,
                                                    progress=lambda p: status("Tách giọng khỏi nhạc", p))
                    voc_wav = os.path.join(tmp, "vocals_16k.wav")
                    _write_wav_16k(voc_wav, voc_audio)
                    asr_wav = voc_wav

                segments, lang, model_name, backend = nzm_asr.transcribe_nzm(
                    asr_wav,
                    language=opts.language or "vi",
                    model=opts.model,
                    beam_size=opts.beam_size,
                    vad=opts.vad,
                    hotwords=opts.hotwords,
                    device=opts.device,
                    status=status,
                    should_stop=should_stop,
                    cancelled_exc=Cancelled,
                )
                if clf is not None:
                    spans = ac.text_spans(segments)
                    if spans:
                        sc = clf.score(audio, spans, opts.classify_opts.batch_size,
                                       progress=lambda p: status("Nhận diện lời hát / nhạc", p))
                        ac.label_segments(segments, sc, opts.classify_opts)
            finally:
                if clf is not None:
                    clf.close()
        apply_filters(segments, opts.filters)
        status("Xong", 1.0)
        return Transcript(
            video=os.path.abspath(video), video_size=st.st_size, video_mtime=st.st_mtime,
            duration=info.duration, language=lang, model=model_name, device=backend,
            audio_index=opts.audio_index, segments=segments, classified=clf is not None,
            separated=do_sep, music_ratio=round(music_ratio, 3))

    dev = choose_device(opts.device, opts.model, opts.compute_type)

    info = media.probe(video)
    if not info.audio:
        raise ValueError("Video không có luồng âm thanh.")
    st = os.stat(video)

    with tempfile.TemporaryDirectory(prefix="nzcap_") as tmp:
        wav = os.path.join(tmp, "audio.wav")
        status("Tách âm thanh", 0.0)
        media.extract_audio(video, wav, opts.audio_index, info.duration,
                            progress=lambda p: status("Tách âm thanh", p))

        audio = _read_wav(wav)   # float32 16kHz mono — tự đọc, không phụ thuộc PyAV
        asr_audio = audio

        # ---- quét nhạc + tách giọng (nếu cần) ----
        use_cls = opts.classify == "on" or (opts.classify == "auto" and ac.available())
        clf = None
        music_ratio = -1.0
        do_sep = opts.separate == "on" and sep.available()
        if use_cls:
            status("Nạp bộ phân loại âm thanh", 0.0)
            clf = ac.AudioClassifier()
        if opts.separate == "auto" and sep.available() and clf is not None:
            feasible = sep.torch_cuda() or info.duration <= 600   # CPU: chỉ tự tách với video ngắn
            if feasible:
                sc = clf.score(audio, ac.prescan_spans(info.duration), opts.classify_opts.batch_size,
                               progress=lambda p: status("Quét nhạc nền", p))
                music_ratio = ac.music_ratio(sc, opts.classify_opts)
                do_sep = music_ratio >= opts.separate_music_ratio
        if do_sep:
            if should_stop and should_stop():
                raise Cancelled()
            asr_audio = sep.separate_vocals(video, tmp, opts.audio_index, info.duration,
                                            progress=lambda p: status("Tách giọng khỏi nhạc", p))

        status(f"Nạp mô hình {dev.model} ({dev.device})", 0.0)
        model = _load_model(dev.model, dev.device, dev.compute_type)

        kwargs = dict(
            language=opts.language or None,
            beam_size=opts.beam_size,
            word_timestamps=True,
            vad_filter=opts.vad,
            vad_parameters=dict(min_silence_duration_ms=opts.vad_min_silence_ms,
                                speech_pad_ms=opts.vad_speech_pad_ms),
            hotwords=opts.hotwords or None,
        )
        if dev.device == "cuda" and opts.batch_size > 1:
            from faster_whisper import BatchedInferencePipeline

            pipe = BatchedInferencePipeline(model=model)
            seg_iter, tinfo = pipe.transcribe(asr_audio, batch_size=opts.batch_size, **kwargs)
        else:
            seg_iter, tinfo = model.transcribe(asr_audio, condition_on_previous_text=False, **kwargs)

        total = tinfo.duration or info.duration or 1.0
        segments: list[Segment] = []
        status("Nhận dạng lời nói", 0.0)
        for s in seg_iter:
            if should_stop and should_stop():
                raise Cancelled()
            words = [Word(round(w.start, 3), round(w.end, 3), w.word.strip(), round(w.probability, 3))
                     for w in (s.words or []) if w.word.strip()]
            segments.append(Segment(
                start=round(s.start, 3), end=round(s.end, 3), text=s.text.strip(), words=words,
                avg_logprob=round(s.avg_logprob, 3), no_speech_prob=round(s.no_speech_prob, 3),
                compression_ratio=round(s.compression_ratio, 3)))
            status("Nhận dạng lời nói", min(1.0, s.end / total))

        segments.sort(key=lambda s: s.start)
        # ---- gắn nhãn lời nói / lời hát / nhạc (trên âm thanh gốc, không phải giọng đã tách) ----
        if clf is not None:
            spans = ac.text_spans(segments)
            sc = clf.score(audio, spans, opts.classify_opts.batch_size,
                           progress=lambda p: status("Nhận diện lời hát / nhạc", p))
            ac.label_segments(segments, sc, opts.classify_opts)
            clf.close()

    apply_filters(segments, opts.filters)
    status("Xong", 1.0)
    return Transcript(
        video=os.path.abspath(video), video_size=st.st_size, video_mtime=st.st_mtime,
        duration=info.duration, language=tinfo.language, model=dev.model, device=dev.device,
        audio_index=opts.audio_index, segments=segments, classified=clf is not None,
        separated=do_sep, music_ratio=round(music_ratio, 3))


def classify_transcript(t: Transcript, video: str, o: ClassifyOptions | None = None,
                        status: StatusCb = None) -> Transcript:
    """Gắn nhãn cho kết quả nhận dạng cũ (không phải nhận dạng lại)."""
    o = o or ClassifyOptions()
    status = status or (lambda stage, p: None)
    info = media.probe(video)
    with tempfile.TemporaryDirectory(prefix="nzcap_") as tmp:
        wav = os.path.join(tmp, "audio.wav")
        media.extract_audio(video, wav, t.audio_index, info.duration,
                            progress=lambda p: status("Tách âm thanh", p))
        audio = _read_wav(wav)
    status("Nạp bộ phân loại âm thanh", 0.0)
    clf = ac.AudioClassifier()
    sc = clf.score(audio, ac.text_spans(t.segments), o.batch_size,
                   progress=lambda p: status("Nhận diện lời hát / nhạc", p))
    ac.label_segments(t.segments, sc, o)
    clf.close()
    t.classified = True
    return t
