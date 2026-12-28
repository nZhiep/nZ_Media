"""Dữ liệu nhận dạng + lưu/đọc file dự án (.nzcap.json)."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

FORMAT_VERSION = 1


@dataclass
class Word:
    start: float
    end: float
    text: str
    prob: float = 1.0
    kind: str = "speech"            # speech | lyrics | music (M2)


@dataclass
class Segment:
    start: float
    end: float
    text: str
    words: list[Word] = field(default_factory=list)
    kind: str = "speech"            # speech | music | lyrics | noise (M2)
    avg_logprob: float = 0.0
    no_speech_prob: float = 0.0
    compression_ratio: float = 0.0
    dropped: str = ""               # lý do bị lọc ("" = giữ)


@dataclass
class Transcript:
    video: str
    video_size: int
    video_mtime: float
    duration: float
    language: str
    model: str
    device: str
    audio_index: int = 0
    segments: list[Segment] = field(default_factory=list)
    classified: bool = False        # đã gắn nhãn lời nói / lời hát / nhạc chưa
    separated: bool = False         # có tách giọng (Demucs) trước khi nhận dạng không
    music_ratio: float = -1.0       # tỉ lệ nhạc khi quét thưa (-1 = không quét)
    captions: list | None = None    # phụ đề đã sửa trong giao diện (None = dựng lại từ các từ)
    ui: dict = field(default_factory=dict)   # thiết lập giao diện: kiểu chữ, cách hiện, chia dòng…
    version: int = FORMAT_VERSION

    @property
    def kept(self) -> list[Segment]:
        return [s for s in self.segments if not s.dropped]

    def words(self, lyrics: str = "keep", music: str = "drop") -> list[Word]:
        """Các từ sẽ thành phụ đề.

        lyrics: "skip" bỏ lời bài hát | "keep" giữ như lời nói | "mark" giữ + đánh dấu ♪
        music:  "drop" bỏ chữ nằm trên đoạn chỉ có nhạc (thường là chữ bịa) | "keep"
        """
        out = []
        for s in self.kept:
            for w in s.words:
                if w.kind == "lyrics" and lyrics == "skip":
                    continue
                if w.kind == "music" and music == "drop":
                    continue
                out.append(w)
        return out

    def kind_stats(self) -> dict[str, float]:
        """Số giây theo từng loại (chỉ tính câu được giữ)."""
        d: dict[str, float] = {}
        for s in self.kept:
            for w in s.words:
                d[w.kind] = d.get(w.kind, 0.0) + (w.end - w.start)
        return d

    # ---- lưu / đọc ----
    def save(self, path: str | os.PathLike) -> None:
        Path(path).write_text(json.dumps(asdict(self), ensure_ascii=False, indent=1),
                              encoding="utf-8")

    @classmethod
    def load(cls, path: str | os.PathLike) -> "Transcript":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        segs = []
        for s in d.pop("segments", []):
            words = [Word(**w) for w in s.pop("words", [])]
            segs.append(Segment(words=words, **s))
        return cls(segments=segs, **d)

    def matches(self, video: str, model: str | None = None) -> bool:
        """Kết quả cache còn dùng được cho video này không (cùng file, cùng model)."""
        try:
            st = os.stat(video)
        except OSError:
            return False
        if st.st_size != self.video_size or abs(st.st_mtime - self.video_mtime) > 1:
            return False
        return model is None or model == self.model


def default_project_path(video: str | os.PathLike) -> Path:
    v = Path(video)
    return v.with_name(v.stem + ".nzcap.json")
