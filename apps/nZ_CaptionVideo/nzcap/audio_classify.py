"""Phân loại âm thanh: lời nói / lời hát / nhạc — bằng AST (Audio Spectrogram Transformer, AudioSet 527 nhãn).

Dùng để:
- quét thưa cả video → tỉ lệ nhạc (quyết định có tách giọng Demucs không)
- gắn nhãn cho từng từ đã nhận dạng → bỏ qua / đánh dấu lời bài hát, bỏ chữ "bịa" trên nền nhạc
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np

from .project import Segment

# transformers 5 mặc định bật "kernels" (tải kernel từ Hub) — không cần, và bản đóng gói không có gói này
os.environ.setdefault("USE_HUB_KERNELS", "0")

SR = 16000
WIN = 10.0              # AST nhận đúng 10.24s → dùng cửa sổ 10s cho đỡ phí
MODEL_NAME = "MIT/ast-finetuned-audioset-10-10-0.4593"

SPEECH_LABELS = ["Speech", "Male speech, man speaking", "Female speech, woman speaking",
                 "Child speech, kid speaking", "Conversation", "Narration, monologue",
                 "Speech synthesizer", "Babbling"]
SING_LABELS = ["Singing", "Choir", "Yodeling", "Chant", "Male singing", "Female singing",
               "Child singing", "Rapping", "Humming", "Song", "Vocal music", "A capella",
               "Lullaby", "Christmas music"]
MUSIC_LABELS = ["Music"]

KINDS = ("speech", "lyrics", "music")
KIND_LABELS = {"speech": "Lời nói", "lyrics": "Lời bài hát", "music": "Nhạc (chữ nghi bịa)"}

ProgressCb = Optional[Callable[[float], None]]


@dataclass
class ClassifyOptions:
    sing_threshold: float = 0.25     # điểm "hát" tối thiểu để coi là lời bài hát
    sing_vs_speech: float = 0.7      # hát >= nói * hệ số này
    speech_threshold: float = 0.15
    music_threshold: float = 0.4
    batch_size: int = 16


@dataclass
class Scores:
    start: float
    end: float
    speech: float
    sing: float
    music: float

    def kind(self, o: ClassifyOptions) -> str:
        if self.sing >= o.sing_threshold and self.sing >= self.speech * o.sing_vs_speech:
            return "lyrics"
        if self.speech >= o.speech_threshold:
            return "speech"
        if self.music >= o.music_threshold:
            return "music"
        return "speech"     # không chắc → giữ như lời nói (bộ lọc độ tin cậy lo phần còn lại)


def available() -> bool:
    from . import nzm_classify

    if nzm_classify.resolve_engine() == "nzm":
        return nzm_classify.available()
    try:
        import torch  # noqa: F401
        import transformers  # noqa: F401
        return True
    except Exception:
        return False


class AudioClassifier:
    def __init__(self, device: str = "auto"):
        from . import nzm_classify

        if nzm_classify.resolve_engine() == "nzm":
            self._nzm = nzm_classify.NzmAudioClassifier(device=device)
            self.device = self._nzm.device
            self.torch = None
            self.model = None
            return
        self._nzm = None

        import torch
        from transformers import ASTFeatureExtractor, ASTForAudioClassification

        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        self.device = device
        self.torch = torch
        self.fe = ASTFeatureExtractor.from_pretrained(MODEL_NAME)
        self.model = ASTForAudioClassification.from_pretrained(MODEL_NAME, use_kernels=False).eval().to(device)
        if device == "cuda":
            self.model = self.model.half()
        names = {v: int(k) for k, v in self.model.config.id2label.items()}
        self.idx = {g: [names[n] for n in labels if n in names]
                    for g, labels in (("speech", SPEECH_LABELS), ("sing", SING_LABELS),
                                      ("music", MUSIC_LABELS))}

    def close(self):
        if getattr(self, "_nzm", None) is not None:
            self._nzm.close()
            self._nzm = None
            return
        del self.model
        if self.device == "cuda":
            self.torch.cuda.empty_cache()

    def score(self, audio: np.ndarray, spans: list[tuple[float, float]], batch_size: int = 16,
              progress: ProgressCb = None) -> list[Scores]:
        if getattr(self, "_nzm", None) is not None:
            raw = self._nzm.score(audio, spans, batch_size=batch_size, progress=progress)
            return [Scores(r["start"], r["end"], r["speech"], r["sing"], r["music"]) for r in raw]
        out: list[Scores] = []
        torch = self.torch
        for b in range(0, len(spans), batch_size):
            batch = spans[b:b + batch_size]
            clips = []
            for s, e in batch:
                c = audio[int(s * SR):int(e * SR)]
                clips.append(c if len(c) >= SR // 4 else np.pad(c, (0, SR // 4 - len(c))))
            feats = self.fe(clips, sampling_rate=SR, return_tensors="pt")["input_values"].to(self.device)
            if self.device == "cuda":
                feats = feats.half()
            with torch.inference_mode():
                prob = torch.sigmoid(self.model(input_values=feats).logits.float()).cpu().numpy()
            for (s, e), p in zip(batch, prob):
                out.append(Scores(s, e, float(p[self.idx["speech"]].max()),
                                  float(p[self.idx["sing"]].max()), float(p[self.idx["music"]].max())))
            if progress:
                progress(min(1.0, (b + len(batch)) / len(spans)))
        return out


# ---------- các cửa sổ cần chấm điểm ----------
def prescan_spans(duration: float, step: float = 30.0) -> list[tuple[float, float]]:
    """Cửa sổ 10s cách nhau `step` giây — quét thưa cả video."""
    spans, t = [], 0.0
    while t < duration:
        spans.append((t, min(duration, t + WIN)))
        t += step
    return [s for s in spans if s[1] - s[0] >= 2.0] or [(0.0, max(duration, 0.1))]


def text_spans(segments: list[Segment], max_gap: float = 1.0) -> list[tuple[float, float]]:
    """Gộp các câu sát nhau thành vùng có chữ, rồi chia vùng thành cửa sổ <= 10s."""
    regions: list[list[float]] = []
    for s in sorted(segments, key=lambda x: x.start):
        if not s.words:
            continue
        a, b = s.words[0].start, s.words[-1].end
        if regions and a - regions[-1][1] <= max_gap:
            regions[-1][1] = max(regions[-1][1], b)
        else:
            regions.append([a, b])
    spans = []
    for a, b in regions:
        n = max(1, math.ceil((b - a) / WIN))
        step = (b - a) / n
        for i in range(n):
            s, e = a + i * step, a + (i + 1) * step
            if e - s < 2.0:          # quá ngắn → nới ra hai bên để đủ ngữ cảnh
                mid = (s + e) / 2
                s, e = max(0.0, mid - 1.0), mid + 1.0
            spans.append((s, e))
    return spans


def music_ratio(scores: list[Scores], o: ClassifyOptions) -> float:
    if not scores:
        return 0.0
    return sum(1 for s in scores if s.music >= o.music_threshold) / len(scores)


def label_segments(segments: list[Segment], scores: list[Scores], o: ClassifyOptions) -> None:
    """Gắn kind cho từng từ (theo cửa sổ chứa điểm giữa của từ) và cho cả câu (đa số)."""
    if not scores:
        return
    starts = np.array([s.start for s in scores])
    for seg in segments:
        counts: dict[str, int] = {}
        for w in seg.words:
            mid = (w.start + w.end) / 2
            i = int(np.searchsorted(starts, mid, side="right")) - 1
            i = min(max(i, 0), len(scores) - 1)
            # chọn cửa sổ gần nhất nếu từ nằm ngoài
            if not (scores[i].start <= mid <= scores[i].end) and i + 1 < len(scores):
                if abs(scores[i + 1].start - mid) < abs(mid - scores[i].end):
                    i += 1
            w.kind = scores[i].kind(o)
            counts[w.kind] = counts.get(w.kind, 0) + 1
        if counts:
            seg.kind = max(counts, key=counts.get)
