"""Lồng phụ đề vào video.

- burn(): khắc chữ vào hình. Hình mã hóa lại (NVENC trên RTX 4060/5060, không có thì x264).
  Mặc định bật chế độ chuẩn YouTube (H.264 High yuv420p + CFR + GOP 2s + AAC 48kHz + faststart,
  xóa metadata lỗi) để up YouTube/TikTok duyệt nhanh, không bị kẹt 99%.
  Tắt `youtube_compat` để chép nguyên âm thanh gốc (-c:a copy).
- soft(): phụ đề rời, không mã hóa lại gì cả.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import media, nzm_render
from .media import ProgressCb

# codec âm thanh chép thẳng được vào MP4 (chỉ dùng khi tắt youtube_compat)
MP4_AUDIO_OK = {"aac", "mp3", "ac3", "eac3", "alac", "opus", "flac", "mp2"}

ENCODERS = {
    "h264_nvenc": "H.264 (NVIDIA NVENC)",
    "hevc_nvenc": "H.265/HEVC (NVIDIA NVENC)",
    "av1_nvenc": "AV1 (NVIDIA NVENC — RTX 40/50)",
    "libx264": "H.264 (CPU x264)",
}


@dataclass
class EncodeOptions:
    encoder: str = "auto"      # auto | h264_nvenc | hevc_nvenc | av1_nvenc | libx264
    quality: int = 19          # NVENC -cq / x264 -crf: càng nhỏ càng đẹp (17–23 hợp lý)
    preset: str = ""           # để trống = mặc định theo encoder
    youtube_compat: bool = True  # chuẩn YouTube/MXH: H.264 High + CFR + AAC 48kHz + faststart
    engine: str = "classic"    # classic (FFmpeg + ASS) | nzm (GPU dựng một lượt — MP4 H.264)


def pick_encoder(name: str = "auto") -> str:
    if name != "auto":
        return name
    return "h264_nvenc" if media.has_encoder("h264_nvenc") else "libx264"


def _gop_for_fps(fps: float) -> str:
    base = fps if (10.0 <= fps <= 120.0) else 30.0
    return str(max(24, int(round(base * 2))))


def _video_args(enc: str, q: int, preset: str, src_pix: str, fps: float = 30.0,
                youtube_compat: bool = True) -> list[str]:
    ten_bit = "10" in (src_pix or "")
    gop = _gop_for_fps(fps)
    if enc == "libx264":
        args = ["-c:v", "libx264", "-preset", preset or "medium", "-crf", str(q), "-pix_fmt", "yuv420p"]
        if youtube_compat:
            args += ["-profile:v", "high", "-bf", "2", "-g", gop, "-maxrate", "35M", "-bufsize", "70M"]
        return args

    pix = "yuv420p" if youtube_compat else ("p010le" if (ten_bit and enc != "h264_nvenc") else "yuv420p")
    args = ["-c:v", enc, "-preset", preset or "p5", "-tune", "hq", "-rc", "vbr",
            "-cq", str(q), "-b:v", "0", "-spatial-aq", "1", "-pix_fmt", pix]
    if youtube_compat:
        args += ["-maxrate", "35M", "-bufsize", "70M", "-g", gop]
        if enc == "h264_nvenc":
            args += ["-profile:v", "high", "-bf", "2"]
    return args


def fix_container(out: str, info: media.MediaInfo, youtube_compat: bool = False) -> tuple[str, str]:
    """Nếu âm thanh gốc không chép được vào MP4 (khi tắt youtube_compat) thì đổi sang MKV."""
    if youtube_compat:
        return out, ""
    p = Path(out)
    if p.suffix.lower() in (".mp4", ".m4v", ".mov"):
        bad = [a.codec for a in info.audio if a.codec not in MP4_AUDIO_OK]
        if bad:
            newp = str(p.with_suffix(".mkv"))
            return newp, (f"Âm thanh gốc ({', '.join(bad)}) không chép nguyên vào MP4 được "
                          f"→ xuất MKV để giữ nguyên chất lượng: {newp}")
    return out, ""


def burn(video: str, ass_path: str, out: str, enc: EncodeOptions | None = None,
         progress: ProgressCb = None, fonts_dir: str | None = None,
         should_stop=None, *, captions=None, style=None, mode: str = "line",
         seg=None, mark_lyrics: bool = True) -> tuple[str, str]:
    """Khắc phụ đề vào video. Trả (file ra, cảnh báo).

    Khi `enc.engine == "nzm"` và có đủ `captions`/`style`: thử dựng trực tiếp bằng `nzm` (GPU).
    Nếu ngoài phạm vi hỗ trợ của `nzm` hoặc `nzm` gặp lỗi giữa chừng thì tự động lùi sang luồng
    FFmpeg + ASS hiện tại kèm ghi chú rõ ràng trong chuỗi cảnh báo.
    """
    enc = enc or EncodeOptions()
    info = media.probe(video)
    out, warn = fix_container(out, info, youtube_compat=enc.youtube_compat)
    notes: list[str] = [warn] if warn else []

    if (enc.engine or "classic") == "nzm":
        if captions is None or style is None:
            notes.append("Dùng luồng hiện tại (FFmpeg) thay vì nzm: thiếu dữ liệu phụ đề/kiểu chữ.")
        else:
            ok, why = nzm_render.can_use(video, info, out, enc, mode, style, fonts_dir=fonts_dir)
            if not ok:
                notes.append(f"Dùng luồng hiện tại (FFmpeg) thay vì nzm: {why}.")
            else:
                try:
                    res = nzm_render.render(
                        video,
                        captions,
                        out,
                        style,
                        mode=mode,
                        enc=enc,
                        seg=seg,
                        mark_lyrics=mark_lyrics,
                        progress=progress,
                        should_stop=should_stop,
                        info=info,
                    )
                    notes.extend(res["notes"])
                    notes.append(f"Dựng bằng {res['encoder']} trong {res['seconds']}s.")
                    return out, "\n".join(notes)
                except media.FFmpegCancelled:
                    raise
                except Exception as exc:
                    notes.append(f"nzm lỗi ({exc}) — dựng lại bằng luồng hiện tại (FFmpeg).")
                    Path(out).unlink(missing_ok=True)

    encoder = pick_encoder(enc.encoder)
    with tempfile.TemporaryDirectory(prefix="nzcap_burn_") as tmp:
        # chạy ffmpeg trong thư mục tạm, tên file đơn giản → khỏi lo escape đường dẫn Windows
        shutil.copy(ass_path, os.path.join(tmp, "sub.ass"))
        vf = "ass=sub.ass"
        if fonts_dir and os.path.isdir(fonts_dir):
            shutil.copytree(fonts_dir, os.path.join(tmp, "fonts"))
            vf += ":fontsdir=fonts"

        args: list[str] = []
        if enc.youtube_compat:
            # Tái tạo PTS sạch cho nguồn VFR / tải từ mạng → tránh YouTube treo 99%
            args += ["-fflags", "+genpts"]

        args += ["-i", os.path.abspath(video), "-map", "0:v:0", "-map", "0:a?",
                 "-vf", vf, *_video_args(encoder, enc.quality, enc.preset, info.pix_fmt,
                                         fps=info.fps, youtube_compat=enc.youtube_compat)]

        if enc.youtube_compat:
            args += ["-fps_mode", "cfr", "-map_metadata", "-1", "-map_chapters", "-1"]
            if info.audio:
                args += ["-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                         "-af", "aresample=async=1:first_pts=0"]
        else:
            args += ["-c:a", "copy", "-map_metadata", "0", "-map_chapters", "0"]

        if Path(out).suffix.lower() in (".mp4", ".m4v", ".mov"):
            args += ["-movflags", "+faststart"]
        args.append(os.path.abspath(out))
        media.run_ffmpeg(args, duration=info.duration, progress=progress, cwd=tmp,
                         should_stop=should_stop)
    return out, "\n".join(notes)


def soft(video: str, sub_path: str, out: str, language: str = "vie",
         progress: ProgressCb = None, should_stop=None) -> tuple[str, str]:
    """Gắn phụ đề rời (bật/tắt được). Không mã hóa lại hình lẫn tiếng."""
    info = media.probe(video)
    out, warn = fix_container(out, info, youtube_compat=False)
    is_mp4 = Path(out).suffix.lower() in (".mp4", ".m4v", ".mov")
    sub_codec = "mov_text" if is_mp4 else ("ass" if sub_path.lower().endswith(".ass") else "srt")
    if is_mp4 and sub_path.lower().endswith(".ass"):
        warn = (warn + "\n" if warn else "") + "MP4 không giữ được kiểu chữ ASS — chỉ còn chữ thường."
    args = ["-i", os.path.abspath(video), "-i", os.path.abspath(sub_path),
            "-map", "0:v?", "-map", "0:a?", "-map", "1:0", "-c", "copy", "-c:s", sub_codec,
            "-metadata:s:s:0", f"language={language}", "-disposition:s:0", "default"]
    if is_mp4:
        args += ["-movflags", "+faststart"]
    args.append(os.path.abspath(out))
    media.run_ffmpeg(args, duration=info.duration, progress=progress, should_stop=should_stop)
    return out, warn
