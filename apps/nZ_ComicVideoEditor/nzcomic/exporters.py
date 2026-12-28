"""Xuất các định dạng dữ liệu đầu ra chuẩn của nZ ComicVideoEditor (FFmpeg concat demuxer, JSON/CSV Timeline, phụ đề SRT)."""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Optional

from .project import ClipSegment, ComicProject, format_srt_time
from .transitions import resolve_xfade_name


def export_ffmpeg_concat_txt(
    clips: list[ClipSegment],
    out_path: str | Path,
    image_override_paths: Optional[list[Path]] = None,
) -> Path:
    """Xuất tệp danh sách ghép chuẩn FFmpeg concat demuxer (file + duration)."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = ["# Danh sách ghép video tạo bởi nZ ComicVideoEditor"]
    last_img_str = ""
    for idx, clip in enumerate(clips):
        img_p = (
            image_override_paths[idx]
            if (image_override_paths and idx < len(image_override_paths))
            else Path(clip.image_path)
        )
        escaped = img_p.resolve().as_posix().replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
        lines.append(f"duration {clip.duration_sec:.3f}")
        last_img_str = escaped
    # Quy ước của FFmpeg concat demuxer: lặp lại ảnh cuối không kèm duration để giữ khung cuối cùng
    if last_img_str:
        lines.append(f"file '{last_img_str}'")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def export_timeline_json_and_csv(project: ComicProject, base_dir: Path, basename: str) -> tuple[Path, Path]:
    """Xuất bảng dữ liệu Timeline ra JSON và CSV (UTF-8-SIG mở trực tiếp bằng Excel đúng tiếng Việt)."""
    base_dir.mkdir(parents=True, exist_ok=True)
    json_path = base_dir / f"{basename}_timeline.json"
    csv_path = base_dir / f"{basename}_timeline.csv"

    w, h = project.video.normalized_size()
    records = []
    for c in project.clips:
        eff = c.transition if c.transition != "default" else project.transitions.transition_type
        xfade = resolve_xfade_name(eff, c.index, c.is_new_chapter)
        records.append(
            {
                "stt": c.index + 1,
                "anh": c.image_name,
                "duong_dan_anh": c.image_path,
                "bat_dau_giay": round(c.start_sec, 3),
                "ket_thuc_giay": round(c.end_sec, 3),
                "thoi_luong_giay": c.duration_sec,
                "do_tin_cay": c.confidence,
                "hieu_ung_chuyen": xfade,
                "doan_van": f"{c.para_start + 1}..{c.para_end}",
                "chu_ocr": c.ocr_text,
                "noi_dung_khop": c.matched_text,
            }
        )

    payload = {
        "project_title": project.title,
        "audio_path": project.audio_path,
        "script_path": project.script_path,
        "audio_duration_sec": round(project.audio_duration, 3),
        "resolution": f"{w}x{h}",
        "fps": project.video.fps,
        "fit_mode": project.video.fit_mode,
        "default_transition": project.transitions.transition_type,
        "transition_duration_sec": project.transitions.duration_sec,
        "clip_count": len(records),
        "clips": records,
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "stt",
                "anh",
                "bat_dau_giay",
                "ket_thuc_giay",
                "thoi_luong_giay",
                "do_tin_cay",
                "hieu_ung_chuyen",
                "doan_van",
                "chu_ocr",
                "noi_dung_khop",
                "duong_dan_anh",
            ],
        )
        writer.writeheader()
        writer.writerows(records)

    return json_path, csv_path


def export_subtitles_srt(project: ComicProject, out_path: str | Path) -> Path:
    """Xuất tệp phụ đề .SRT tương ứng với từng khung tranh & lời truyện khớp."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    blocks: list[str] = []
    for idx, c in enumerate(project.clips, 1):
        st = format_srt_time(c.start_sec)
        en = format_srt_time(c.end_sec)
        txt = (c.matched_text or c.ocr_text or c.image_name).strip()
        if len(txt) > 220:
            txt = txt[:217].rstrip() + "..."
        blocks.append(f"{idx}\n{st} --> {en}\n{txt}\n")
    out.write_text("\n".join(blocks), encoding="utf-8")
    return out
