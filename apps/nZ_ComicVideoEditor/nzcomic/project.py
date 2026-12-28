"""Mô hình dữ liệu Dự án nZ ComicVideoEditor (.nzcomic.json)."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class ClipSegment:
    index: int
    image_path: str
    start_sec: float
    end_sec: float
    ocr_text: str = ""
    matched_text: str = ""
    para_start: int = 0
    para_end: int = 0
    confidence: float = 0.0
    is_new_chapter: bool = False
    transition: str = "default"   # "default" hoặc mã riêng cho cảnh này
    locked: bool = False          # Người dùng đã khóa mốc chỉnh tay
    ai_reason: str = ""           # Ghi chú suy luận ngữ cảnh (Intro / Cảnh / Outro) từ Qwen3-VL

    @property
    def duration_sec(self) -> float:
        return round(max(0.1, self.end_sec - self.start_sec), 3)

    @property
    def image_name(self) -> str:
        return Path(self.image_path).name


@dataclass
class VideoSettings:
    preset_id: str = "yt_1080p"
    width: int = 1920
    height: int = 1080
    fps: int = 30
    fit_mode: str = "blur_bg"
    encoder: str = "auto"
    quality_cq: int = 20
    container: str = "mp4"         # mp4 | mkv | mov
    youtube_faststart: bool = True
    render_engine: str = "classic"  # classic (FFmpeg) | nzm (GPU, dựng một lượt, chỉ MP4 H.264) — xem nzm_render.py

    def normalized_size(self) -> tuple[int, int]:
        w = max(320, int(self.width))
        h = max(320, int(self.height))
        # Codec yuv420p yêu cầu chiều rộng & chiều cao là số chẵn
        return (w + (w % 2), h + (h % 2))


@dataclass
class TransitionSettings:
    transition_type: str = "fade"
    duration_sec: float = 0.65
    ken_burns: str = "none"
    fade_in_start: bool = True
    fade_out_end: bool = True


@dataclass
class SyncSettings:
    sync_mode: str = "ai_whisper"   # ai_whisper | fast_vad
    ocr_mode: str = "qwen3vl"       # qwen3vl | winocr | hybrid | rapidocr
    whisper_model: str = "small"    # tiny | small | medium | large-v3
    snap_silence: bool = True
    ai_reasoning: bool = True       # Suy luận ngữ cảnh text giọng đọc (Intro / Cảnh / Outro) bằng Qwen3-VL
    min_clip_sec: float = 1.5


@dataclass
class OutputTargets:
    export_video: bool = True
    export_ffmpeg_concat: bool = True
    export_timeline_json: bool = True
    export_subtitles_srt: bool = False
    export_framed_images: bool = False


@dataclass
class ComicProject:
    title: str = "Dự án Truyện tranh mới"
    image_dir: str = ""
    audio_path: str = ""
    script_path: str = ""
    audio_duration: float = 0.0
    output_dir: str = ""
    output_basename: str = "comic_video"
    video: VideoSettings = field(default_factory=VideoSettings)
    transitions: TransitionSettings = field(default_factory=TransitionSettings)
    sync: SyncSettings = field(default_factory=SyncSettings)
    outputs: OutputTargets = field(default_factory=OutputTargets)
    clips: list[ClipSegment] = field(default_factory=list)

    def ensure_contiguous_timeline(self) -> None:
        """Đảm bảo các clip nối khít liên tục từ 0.0s tới hết audio_duration, không hở hay chồng lấn."""
        if not self.clips:
            return
        total = self.audio_duration if self.audio_duration > 0 else self.clips[-1].end_sec
        self.clips[0].start_sec = 0.0
        for i in range(len(self.clips)):
            self.clips[i].index = i
            if i > 0:
                self.clips[i].start_sec = round(self.clips[i - 1].end_sec, 3)
            if i == len(self.clips) - 1 and total > 0:
                self.clips[i].end_sec = round(total, 3)
            elif self.clips[i].end_sec <= self.clips[i].start_sec + 0.2:
                self.clips[i].end_sec = round(self.clips[i].start_sec + 1.0, 3)

    def save_json(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        return p

    @classmethod
    def load_json(cls, path: str | Path) -> "ComicProject":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        proj = cls(
            title=raw.get("title", "Dự án Truyện tranh"),
            image_dir=raw.get("image_dir", ""),
            audio_path=raw.get("audio_path", ""),
            script_path=raw.get("script_path", ""),
            audio_duration=float(raw.get("audio_duration", 0.0)),
            output_dir=raw.get("output_dir", ""),
            output_basename=raw.get("output_basename", "comic_video"),
            video=VideoSettings(**raw.get("video", {})),
            transitions=TransitionSettings(**raw.get("transitions", {})),
            sync=SyncSettings(**{k: v for k, v in raw.get("sync", {}).items() if k in SyncSettings.__dataclass_fields__}),
            outputs=OutputTargets(**{k: v for k, v in raw.get("outputs", {}).items() if k in OutputTargets.__dataclass_fields__}),
            clips=[ClipSegment(**c) for c in raw.get("clips", [])],
        )
        proj.ensure_contiguous_timeline()
        return proj


def format_timestamp(sec: float, with_ms: bool = True) -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:05.2f}" if with_ms else f"{h:02d}:{m:02d}:{int(s):02d}"
    return f"{m:02d}:{s:05.2f}" if with_ms else f"{m:02d}:{int(s):02d}"


def format_srt_time(sec: float) -> str:
    sec = max(0.0, float(sec))
    total_ms = int(round(sec * 1000))
    h = total_ms // 3_600_000
    rem = total_ms % 3_600_000
    m = rem // 60_000
    rem %= 60_000
    s = rem // 1000
    ms = rem % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
