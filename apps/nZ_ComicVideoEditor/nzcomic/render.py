"""Bộ dàn khung ảnh truyện tranh (Blur Backdrop / Fit / Cover) và kết xuất Video mượt mà bằng GPU NVENC / FFmpeg."""
from __future__ import annotations

import concurrent.futures
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from . import exporters, media, nzm_render
from .project import ClipSegment, ComicProject
from .transitions import resolve_xfade_name

RenderStatusCb = Optional[Callable[[str, float], None]]


def compose_comic_frame(
    img_path: str | Path,
    width: int,
    height: int,
    fit_mode: str = "blur_bg",
) -> Image.Image:
    """Dàn 1 trang truyện vào khung hình đích (W × H) sắc nét, không méo chữ, có nền mờ điện ảnh."""
    with Image.open(img_path) as raw:
        src = raw.convert("RGB")

    sw, sh = src.size
    if sw <= 0 or sh <= 0:
        return Image.new("RGB", (width, height), (14, 17, 23))

    if fit_mode == "stretch":
        return src.resize((width, height), Image.Resampling.LANCZOS)

    if fit_mode == "cover":
        scale = max(width / sw, height / sh)
        nw, nh = max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))
        resized = src.resize((nw, nh), Image.Resampling.LANCZOS)
        left = max(0, (nw - width) // 2)
        top = max(0, (nh - height) // 2)
        return resized.crop((left, top, left + width, top + height))

    # Các chế độ giữ trọn 100% trang truyện (blur_bg, contain_dark, contain_paper)
    pad_ratio = 0.965 if fit_mode == "blur_bg" else 1.0
    scale = min((width * pad_ratio) / sw, (height * pad_ratio) / sh)
    fg_w = max(2, int(round(sw * scale)))
    fg_h = max(2, int(round(sh * scale)))
    fg = src.resize((fg_w, fg_h), Image.Resampling.LANCZOS)

    if fit_mode == "contain_paper":
        canvas = Image.new("RGB", (width, height), (242, 238, 229))
    elif fit_mode == "contain_dark":
        canvas = Image.new("RGB", (width, height), (13, 16, 23))
    else:
        # Nền mờ nghệ thuật: scale nhỏ làm mờ cực nhanh rồi phóng đầy khung + giảm sáng để nổi bật chữ truyện
        bg_scale = max(width / sw, height / sh)
        small_w = max(32, int(round(sw * bg_scale * 0.18)))
        small_h = max(32, int(round(sh * bg_scale * 0.18)))
        bg_small = src.resize((small_w, small_h), Image.Resampling.BILINEAR)
        bg_blur = bg_small.filter(ImageFilter.GaussianBlur(radius=6))
        bg_dark = ImageEnhance.Brightness(bg_blur).enhance(0.42)
        bg_sat = ImageEnhance.Color(bg_dark).enhance(0.85)
        bg_full = bg_sat.resize((max(width, int(small_w / 0.18)), max(height, int(small_h / 0.18))), Image.Resampling.BILINEAR)
        bx = max(0, (bg_full.width - width) // 2)
        by = max(0, (bg_full.height - height) // 2)
        canvas = bg_full.crop((bx, by, bx + width, by + height))

        # Đổ bóng mềm dưới trang truyện để tách bạch hoàn toàn khỏi nền
        shadow_margin = 16
        shadow = Image.new("RGBA", (fg_w + shadow_margin * 2, fg_h + shadow_margin * 2), (0, 0, 0, 0))
        draw = ImageDraw.Draw(shadow)
        draw.rectangle(
            [shadow_margin, shadow_margin, shadow_margin + fg_w, shadow_margin + fg_h],
            fill=(0, 0, 0, 155),
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(radius=8))
        sx = (width - fg_w) // 2 - shadow_margin
        sy = (height - fg_h) // 2 - shadow_margin + 3
        rgba_canvas = canvas.convert("RGBA")
        rgba_canvas.alpha_composite(shadow, dest=(max(0, sx), max(0, sy)))
        canvas = rgba_canvas.convert("RGB")

    fx = (width - fg_w) // 2
    fy = (height - fg_h) // 2
    canvas.paste(fg, (fx, fy))
    return canvas


def blend_transition_preview(
    frame_a: Image.Image,
    frame_b: Image.Image,
    transition_type: str,
    alpha: float,
) -> Image.Image:
    """Mô phỏng trực tiếp hiệu ứng chuyển cảnh ngay trên khung Preview của ứng dụng Desktop (alpha: 0.0 -> 1.0)."""
    alpha = min(1.0, max(0.0, float(alpha)))
    if frame_a.size != frame_b.size:
        frame_b = frame_b.resize(frame_a.size, Image.Resampling.BILINEAR)
    w, h = frame_a.size

    if transition_type == "none":
        return frame_a if alpha < 0.5 else frame_b

    if transition_type in ("fadeblack", "fadewhite"):
        mid_color = (0, 0, 0) if transition_type == "fadeblack" else (255, 255, 255)
        solid = Image.new("RGB", (w, h), mid_color)
        if alpha < 0.5:
            return Image.blend(frame_a, solid, alpha * 2.0)
        return Image.blend(solid, frame_b, (alpha - 0.5) * 2.0)

    if transition_type in ("slideleft", "smoothleft"):
        shift = int(round(w * alpha))
        out = Image.new("RGB", (w, h))
        out.paste(frame_a, (-shift, 0))
        out.paste(frame_b, (w - shift, 0))
        return out

    if transition_type in ("slideright", "smoothright"):
        shift = int(round(w * alpha))
        out = Image.new("RGB", (w, h))
        out.paste(frame_a, (shift, 0))
        out.paste(frame_b, (shift - w, 0))
        return out

    if transition_type == "slideup":
        shift = int(round(h * alpha))
        out = Image.new("RGB", (w, h))
        out.paste(frame_a, (0, -shift))
        out.paste(frame_b, (0, h - shift))
        return out

    if transition_type == "slidedown":
        shift = int(round(h * alpha))
        out = Image.new("RGB", (w, h))
        out.paste(frame_a, (0, shift))
        out.paste(frame_b, (0, shift - h))
        return out

    if transition_type in ("wipeleft", "wiperight"):
        cut = int(round(w * alpha))
        out = frame_a.copy()
        if cut > 0:
            if transition_type == "wipeleft":
                region = frame_b.crop((w - cut, 0, w, h))
                out.paste(region, (w - cut, 0))
            else:
                region = frame_b.crop((0, 0, cut, h))
                out.paste(region, (0, 0))
        return out

    if transition_type == "circleopen":
        mask = Image.new("L", (w, h), 0)
        draw = ImageDraw.Draw(mask)
        max_r = int((w * w + h * h) ** 0.5 * 0.55)
        r = int(max_r * alpha)
        cx, cy = w // 2, h // 2
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=255)
        return Image.composite(frame_b, frame_a, mask)

    return Image.blend(frame_a, frame_b, alpha)


def _segment_encode_args(encoder: str, quality: int, fps: int) -> list[str]:
    gop = str(max(24, fps * 2))
    if encoder == "libx264":
        return [
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", str(quality),
            "-pix_fmt", "yuv420p",
            "-bf", "0",
            "-g", gop,
        ]
    return [
        "-c:v", encoder,
        "-preset", "p4",
        "-tune", "hq",
        "-rc", "vbr",
        "-cq", str(quality),
        "-b:v", "0",
        "-pix_fmt", "yuv420p",
        "-bf", "0",
        "-g", gop,
    ]


def _ken_burns_vf(mode: str, clip_idx: int, frames: int, width: int, height: int, fps: int) -> str:
    if mode == "none" or frames <= 2:
        return ""
    eff = mode
    if mode == "alternate":
        eff = "gentle_zoom_in" if (clip_idx % 2 == 0) else "gentle_zoom_out"

    denom = max(1, frames - 1)
    if eff == "gentle_zoom_in":
        return (
            f"scale={width * 2}:{height * 2},"
            f"zoompan=z='1.0+0.06*on/{denom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            f":d={frames}:s={width}x{height}:fps={fps}"
        )
    if eff == "gentle_zoom_out":
        return (
            f"scale={width * 2}:{height * 2},"
            f"zoompan=z='1.06-0.06*on/{denom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            f":d={frames}:s={width}x{height}:fps={fps}"
        )
    if eff == "pan_vertical":
        return (
            f"scale={width * 2}:{height * 2},"
            f"zoompan=z='1.08':x='iw/2-(iw/zoom/2)':y='(ih-ih/zoom)*on/{denom}'"
            f":d={frames}:s={width}x{height}:fps={fps}"
        )
    return ""


@dataclass
class ExportReport:
    video_path: str = ""
    ffmpeg_concat_path: str = ""
    timeline_json_path: str = ""
    timeline_csv_path: str = ""
    srt_path: str = ""
    framed_images_dir: str = ""
    encoder_used: str = ""
    notes: list[str] = None  # type: ignore[assignment]

    def __post_init__(self):
        if self.notes is None:
            self.notes = []


def export_all_outputs(
    project: ComicProject,
    status: RenderStatusCb = None,
    should_stop: Optional[Callable[[], bool]] = None,
    max_clips: Optional[int] = None,
) -> ExportReport:
    """Xuất toàn bộ các dữ liệu đầu ra người dùng đã chọn (Video mượt, FFmpeg concat list, SRT, JSON/CSV)."""
    if not project.clips:
        raise ValueError("Dự án chưa có phân đoạn ảnh nào để xuất.")

    project.ensure_contiguous_timeline()
    out_dir = Path(project.output_dir or Path(project.audio_path).parent / "Output_ComicVideo")
    out_dir.mkdir(parents=True, exist_ok=True)
    base = (project.output_basename or "comic_video").strip()
    if max_clips is not None and max_clips < len(project.clips):
        clips = project.clips[:max_clips]
        base = f"{base}_xemthu_{max_clips}canh"
    else:
        clips = project.clips

    total_span_start = clips[0].start_sec
    total_span_end = clips[-1].end_sec
    total_span_dur = max(0.5, total_span_end - total_span_start)

    report = ExportReport()
    w, h = project.video.normalized_size()
    fps = max(15, min(60, int(project.video.fps)))

    def _notify(msg: str, pct: float):
        if status:
            status(msg, min(1.0, max(0.0, pct)))

    # 1. Xuất các tệp dữ liệu nhẹ (JSON/CSV, SRT, FFmpeg concat)
    if project.outputs.export_timeline_json:
        _notify("Đang xuất bảng dữ liệu Timeline (JSON & CSV)...", 0.02)
        jp, cp = exporters.export_timeline_json_and_csv(project, out_dir, base)
        report.timeline_json_path = str(jp)
        report.timeline_csv_path = str(cp)

    if project.outputs.export_subtitles_srt:
        _notify("Đang xuất phụ đề truyện (.SRT)...", 0.04)
        sp = exporters.export_subtitles_srt(project, out_dir / f"{base}_phude.srt")
        report.srt_path = str(sp)

    if project.outputs.export_ffmpeg_concat and not project.outputs.export_framed_images:
        fp = exporters.export_ffmpeg_concat_txt(clips, out_dir / f"{base}_concat.txt")
        report.ffmpeg_concat_path = str(fp)

    # Luồng nzm (tùy chọn): dựng cả video một lượt trên GPU. Không dùng được (định dạng/codec ngoài phạm vi, chưa cài nzm...)
    # hoặc nzm lỗi giữa chừng thì tự dùng luồng FFmpeg bên dưới, kèm ghi chú trong báo cáo.
    if project.outputs.export_video and (project.video.render_engine or "classic") == "nzm":
        ok, why = nzm_render.can_use(project, clips, max_clips)
        if not ok:
            report.notes.append(f"Dùng luồng hiện tại (FFmpeg) thay vì nzm: {why}.")
        else:
            nzm_out = out_dir / f"{base}.mp4"
            try:
                info = nzm_render.render(project, clips, nzm_out, status=status, should_stop=should_stop)
                report.video_path = str(nzm_out)
                report.encoder_used = info["encoder"]
                report.notes.extend(info["notes"])
                report.notes.append(f"Dựng bằng nzm trong {info['seconds']}s.")
                _notify("Đã xuất video hoàn tất!", 1.0)
                return report
            except media.FFmpegCancelled:
                raise
            except Exception as exc:
                report.notes.append(f"nzm lỗi ({exc}) — dựng lại bằng luồng hiện tại (FFmpeg).")
                nzm_out.unlink(missing_ok=True)

    need_frames = project.outputs.export_video or project.outputs.export_framed_images
    if not need_frames:
        _notify("Đã xuất xong các tệp dữ liệu!", 1.0)
        return report

    with tempfile.TemporaryDirectory(prefix="nzcomic_render_") as tmp_str:
        tmp_dir = Path(tmp_str)
        frames_dir = (out_dir / f"{base}_frames") if project.outputs.export_framed_images else (tmp_dir / "frames")
        frames_dir.mkdir(parents=True, exist_ok=True)
        if project.outputs.export_framed_images:
            report.framed_images_dir = str(frames_dir)

        # 2. Dàn khung toàn bộ ảnh song song đa luồng (1 lần duy nhất mỗi ảnh, tiết kiệm 99.9% thời gian làm mờ nền)
        N = len(clips)
        prepared_paths: list[Path] = [frames_dir / f"frame_{i:04d}.jpg" for i in range(N)]

        def _prep_one(idx: int) -> Path:
            im = compose_comic_frame(clips[idx].image_path, w, h, project.video.fit_mode)
            dst = prepared_paths[idx]
            im.save(dst, format="JPEG", quality=95, subsampling=0)
            return dst

        _notify(f"Đang dàn khung {N} trang truyện ({w}×{h})...", 0.08)
        workers = min(8, max(2, os.cpu_count() or 4))
        done_cnt = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(_prep_one, i): i for i in range(N)}
            for fut in concurrent.futures.as_completed(futs):
                if should_stop and should_stop():
                    pool.shutdown(wait=False, cancel_futures=True)
                    raise media.FFmpegCancelled("Đã huỷ quá trình dàn khung ảnh.")
                fut.result()
                done_cnt += 1
                _notify(f"Đã dàn khung {done_cnt}/{N} trang truyện ({w}×{h})...", 0.08 + 0.12 * (done_cnt / N))

        if project.outputs.export_ffmpeg_concat and project.outputs.export_framed_images:
            fp = exporters.export_ffmpeg_concat_txt(clips, out_dir / f"{base}_concat.txt", prepared_paths)
            report.ffmpeg_concat_path = str(fp)

        if not project.outputs.export_video:
            _notify("Đã hoàn tất xuất dữ liệu & khung ảnh!", 1.0)
            return report

        # 3. Kết xuất Video mượt mà không lệch mili-giây nào
        encoder = media.pick_best_encoder(project.video.encoder)
        report.encoder_used = encoder
        ext = (project.video.container or "mp4").lower().lstrip(".")
        if ext not in ("mp4", "mkv", "mov"):
            ext = "mp4"
        out_video = out_dir / f"{base}.{ext}"

        # Quy đổi toàn bộ ranh giới sang số khung hình nguyên chính xác tuyệt đối (0.000s trôi nhịp dù dài 2 tiếng)
        cum_frames = [int(round((c.start_sec - total_span_start) * fps)) for c in clips]
        cum_frames.append(int(round(total_span_dur * fps)))

        trans_cfg = project.transitions
        use_kb = trans_cfg.ken_burns != "none"
        raw_trans_frames = int(round(max(0.0, trans_cfg.duration_sec) * fps))

        # Tính số khung chuyển cảnh thực tế tại từng mối nối i -> i+1
        trans_frames: list[int] = []
        trans_names: list[str] = []
        for i in range(N - 1):
            eff_id = clips[i].transition if clips[i].transition != "default" else trans_cfg.transition_type
            xf_name = resolve_xfade_name(eff_id, i, clips[i + 1].is_new_chapter)
            if xf_name == "none" or raw_trans_frames < 2:
                trans_frames.append(0)
                trans_names.append("none")
            else:
                len_a = cum_frames[i + 1] - cum_frames[i]
                len_b = cum_frames[i + 2] - cum_frames[i + 1]
                tf = min(raw_trans_frames, int(len_a * 0.4), int(len_b * 0.4))
                if tf < 2:
                    trans_frames.append(0)
                    trans_names.append("none")
                else:
                    trans_frames.append(tf)
                    trans_names.append(xf_name)

        any_transition = any(tf > 0 for tf in trans_frames)

        # Nhánh siêu tốc: Không hiệu ứng chuyển cảnh & Không Ken Burns -> chạy thẳng 1 lệnh FFmpeg concat demuxer
        if not any_transition and not use_kb:
            _notify(f"Đang ghép video trực tiếp bằng {encoder.upper()}...", 0.22)
            fast_list = tmp_dir / "fast_concat.txt"
            exporters.export_ffmpeg_concat_txt(clips, fast_list, prepared_paths)

            vf_parts = []
            if trans_cfg.fade_in_start:
                vf_parts.append("fade=t=in:st=0:d=0.5")
            if trans_cfg.fade_out_end and total_span_dur > 1.5:
                vf_parts.append(f"fade=t=out:st={max(0.0, total_span_dur - 0.6):.3f}:d=0.6")

            cmd_args = [
                "-f", "concat", "-safe", "0", "-i", str(fast_list),
                "-ss", f"{total_span_start:.3f}", "-t", f"{total_span_dur:.3f}",
                "-i", str(Path(project.audio_path).resolve()),
                "-map", "0:v:0", "-map", "1:a:0",
                "-r", str(fps),
            ]
            if vf_parts:
                cmd_args += ["-vf", ",".join(vf_parts)]
            cmd_args += _segment_encode_args(encoder, project.video.quality_cq, fps)
            cmd_args += ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest"]
            if ext in ("mp4", "mov") and project.video.youtube_faststart:
                cmd_args += ["-movflags", "+faststart"]
            cmd_args.append(str(out_video))

            media.run_ffmpeg(
                cmd_args,
                duration=total_span_dur,
                progress=lambda p: _notify(f"Đang xuất video ({int(p * 100)}%)...", 0.22 + 0.76 * p),
                should_stop=should_stop,
            )
            report.video_path = str(out_video)
            _notify("Đã xuất video hoàn tất!", 1.0)
            return report

        # Nhánh mượt cao cấp: Tách từng phân đoạn Thân (Body) + Chuyển cảnh 2-ảnh (Xfade) -> Stream-Copy không giới hạn độ dài
        seg_dir = tmp_dir / "segs"
        seg_dir.mkdir(parents=True, exist_ok=True)
        seg_files: list[Path] = []
        enc_args = _segment_encode_args(encoder, project.video.quality_cq, fps)

        total_frames_all = max(1, cum_frames[-1])
        rendered_frames = 0

        for i in range(N):
            if should_stop and should_stop():
                raise media.FFmpegCancelled("Đã huỷ quá trình kết xuất video.")

            left_half = (trans_frames[i - 1] - (trans_frames[i - 1] // 2)) if i > 0 else 0
            right_half = (trans_frames[i] // 2) if i < N - 1 else 0
            body_f = max(1, (cum_frames[i + 1] - cum_frames[i]) - left_half - right_half)

            body_seg = seg_dir / f"seg_{i:04d}_body.mkv"
            kb_filter = _ken_burns_vf(trans_cfg.ken_burns, i, body_f, w, h, fps)

            vf_chain = []
            if kb_filter:
                vf_chain.append(kb_filter)
            if i == 0 and trans_cfg.fade_in_start and body_f > int(fps * 0.5):
                vf_chain.append("fade=t=in:st=0:d=0.45")
            if i == N - 1 and trans_cfg.fade_out_end and body_f > int(fps * 0.7):
                fade_st = max(0.0, (body_f / fps) - 0.55)
                vf_chain.append(f"fade=t=out:st={fade_st:.3f}:d=0.55")

            if kb_filter:
                b_args = ["-i", str(prepared_paths[i])]
            else:
                b_args = ["-loop", "1", "-framerate", str(fps), "-i", str(prepared_paths[i])]
            if vf_chain:
                b_args += ["-vf", ",".join(vf_chain)]
            b_args += ["-r", str(fps), "-frames:v", str(body_f), *enc_args, "-an", str(body_seg)]

            body_dur_s = body_f / float(fps)
            base_pct = 0.22 + 0.68 * (rendered_frames / total_frames_all)
            span_pct = 0.68 * (body_f / total_frames_all)
            media.run_ffmpeg(
                b_args,
                duration=body_dur_s,
                progress=lambda p, bp=base_pct, sp=span_pct, idx=i: _notify(
                    f"Đang dựng cảnh {idx + 1}/{N} ({encoder.upper()})...", bp + sp * p
                ),
                should_stop=should_stop,
            )
            seg_files.append(body_seg)
            rendered_frames += body_f

            # Dựng đoạn chuyển cảnh mượt giữa ảnh i và ảnh i+1
            if i < N - 1 and trans_frames[i] > 0:
                tf = trans_frames[i]
                tdur = tf / float(fps)
                xf_name = trans_names[i]
                xf_seg = seg_dir / f"seg_{i:04d}_xfade.mkv"

                # Cấp dư 2 frame cho từng nhánh loop để bộ lọc xfade không thiếu mẫu cuối
                pad_dur = f"{tdur + (2.0 / fps):.4f}"
                fc = (
                    f"[0:v]fps={fps},format=yuv420p,settb=AVTB[v0];"
                    f"[1:v]fps={fps},format=yuv420p,settb=AVTB[v1];"
                    f"[v0][v1]xfade=transition={xf_name}:duration={tdur:.4f}:offset=0,format=yuv420p[outv]"
                )
                x_args = [
                    "-loop", "1", "-framerate", str(fps), "-t", pad_dur, "-i", str(prepared_paths[i]),
                    "-loop", "1", "-framerate", str(fps), "-t", pad_dur, "-i", str(prepared_paths[i + 1]),
                    "-filter_complex", fc,
                    "-map", "[outv]",
                    "-r", str(fps),
                    "-frames:v", str(tf),
                    *enc_args,
                    "-an",
                    str(xf_seg),
                ]
                _notify(f"Đang tạo chuyển cảnh mượt {i + 1} → {i + 2} ({xf_name})...", 0.22 + 0.68 * (rendered_frames / total_frames_all))
                media.run_ffmpeg(x_args, duration=tdur, should_stop=should_stop)
                seg_files.append(xf_seg)
                rendered_frames += tf

        # 4. Nối toàn bộ phân đoạn không mã hóa lại (Stream Copy) + lồng giọng đọc chuẩn YouTube/TikTok
        _notify("Đang đóng gói video hoàn chỉnh & ghép âm thanh giọng đọc...", 0.92)
        seg_list_file = tmp_dir / "segments.txt"
        seg_lines = [f"file '{sf.resolve().as_posix()}'" for sf in seg_files]
        seg_list_file.write_text("\n".join(seg_lines) + "\n", encoding="utf-8")

        mux_args = [
            "-fflags", "+genpts",
            "-f", "concat", "-safe", "0", "-i", str(seg_list_file),
            "-ss", f"{total_span_start:.3f}", "-t", f"{total_span_dur:.3f}",
            "-i", str(Path(project.audio_path).resolve()),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        ]
        if ext in ("mp4", "mov") and project.video.youtube_faststart:
            mux_args += ["-movflags", "+faststart"]
        mux_args.append(str(out_video))

        media.run_ffmpeg(
            mux_args,
            duration=total_span_dur,
            progress=lambda p: _notify(f"Đang đóng gói tệp {out_video.name}...", 0.92 + 0.08 * p),
            should_stop=should_stop,
        )
        report.video_path = str(out_video)

    _notify("Đã xuất video hoàn chỉnh thành công!", 1.0)
    return report
