"""Giao diện dòng lệnh (CLI: nz-comic) cho nZ ComicVideoEditor."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from nzcomic import APP_NAME, APP_VERSION, align, media, nzm_render, render
from nzcomic.config import load_cuda_dlls
from nzcomic.project import ComicProject, OutputTargets, SyncSettings, TransitionSettings, VideoSettings


def main(argv: list[str] | None = None) -> int:
    load_cuda_dlls()
    parser = argparse.ArgumentParser(
        prog="nz-comic",
        description=f"{APP_NAME} v{APP_VERSION} — Tự động ghép ảnh truyện tranh & giọng đọc thành video mượt mà.",
    )
    sub = parser.add_subparsers(dest="cmd")

    p_gui = sub.add_parser("gui", help="Mở giao diện Desktop kéo thả tiếng Việt")
    p_gui.add_argument("path", nargs="?", default=None, help="Thư mục dự án, *.nzmproject/ hoặc file .nzcomic.json")
    p_gui.add_argument("--project", default=None, help="Thư mục dự án thống nhất *.nzmproject/")

    p_run = sub.add_parser("build", help="Đồng bộ và xuất video tự động từ dòng lệnh")
    p_run.add_argument("folder", nargs="?", help="Thư mục dự án tổng (chứa Image/, audio, text)")
    p_run.add_argument("--project", default=None, help="Thư mục dự án thống nhất *.nzmproject/ (tự nạp ảnh/giọng/kịch bản & đồng bộ ngược)")
    p_run.add_argument("--images", help="Thư mục ảnh truyện tranh")
    p_run.add_argument("--audio", help="Đường dẫn tệp âm thanh giọng đọc")
    p_run.add_argument("--script", help="Đường dẫn tệp văn bản truyện (.txt)")
    p_run.add_argument("--out-dir", help="Thư mục lưu đầu ra")
    p_run.add_argument("--name", default="", help="Tên tệp đầu ra (không kèm đuôi)")
    p_run.add_argument("--size", default="1920x1080", help="Kích thước WxH (VD: 1920x1080, 1080x1920)")
    p_run.add_argument("--fit", default="blur_bg", choices=["blur_bg", "contain_dark", "contain_paper", "cover", "stretch"])
    p_run.add_argument("--transition", default="fade", help="Hiệu ứng chuyển cảnh (fade, dissolve, auto_comic, slideleft, none...)")
    p_run.add_argument("--trans-dur", type=float, default=0.65, help="Thời lượng chuyển cảnh (giây)")
    p_run.add_argument("--ocr", default="qwen3vl", choices=["qwen3vl", "winocr", "hybrid", "rapidocr"], help="Bộ đọc ảnh (qwen3vl, winocr, hybrid, rapidocr)")
    p_run.add_argument("--sync", default="ai_whisper", choices=["ai_whisper", "fast_vad"], help="Chế độ đồng bộ")
    p_run.add_argument("--whisper-model", default="small", help="Mô hình Whisper (tiny, small, medium, large-v3)")
    p_run.add_argument("--max-clips", type=int, default=None, help="Chỉ xuất thử N cảnh đầu tiên")
    p_run.add_argument("--no-video", action="store_true", help="Chỉ đồng bộ & xuất timeline/concat/SRT, không render MP4")
    p_run.add_argument("--engine", choices=["classic", "nzm"], default=None,
                       help="Bộ dựng video: classic = FFmpeg (mặc định, đủ codec) | nzm = GPU dựng một lượt (MP4 H.264). "
                            "Bỏ trống: theo lựa chọn đã lưu trong app hoặc env NZ_COMIC_ENGINE")

    args = parser.parse_args(argv)
    if not args.cmd or args.cmd == "gui":
        from nzcomic.gui import launch_gui

        raw_path = getattr(args, "path", None)
        nzm_proj = getattr(args, "project", None)
        if not nzm_proj and raw_path and str(raw_path).endswith(".nzmproject"):
            nzm_proj = raw_path
            raw_path = None
        return launch_gui(initial_path=raw_path, nzm_project=nzm_proj)

    if args.cmd == "build":
        nzm_dir: Path | None = None
        if getattr(args, "project", None):
            from nzcomic import nzm_project_bridge as bridge
            from nz_media_sdk.project import PROJECT_FILENAME, NzmProject

            p_raw = Path(args.project)
            nzm_dir = p_raw.parent if p_raw.name == PROJECT_FILENAME else p_raw
            if (nzm_dir / PROJECT_FILENAME).is_file():
                nzm_proj = NzmProject.open(nzm_dir)
                if not args.images and (nzm_dir / "assets" / "images").is_dir():
                    if any((nzm_dir / "assets" / "images").iterdir()):
                        args.images = str(nzm_dir / "assets" / "images")
                if not args.audio:
                    raw_aud = str(nzm_proj.artifacts.get("vocals_wav") or "").strip()
                    if raw_aud:
                        ap_cand = Path(raw_aud)
                        if not ap_cand.is_absolute():
                            ap_cand = (nzm_dir / ap_cand).resolve()
                        if ap_cand.is_file():
                            args.audio = str(ap_cand)
                if not args.script and (nzm_dir / "script").is_dir():
                    scripts = sorted((nzm_dir / "script").glob("*.md")) + sorted((nzm_dir / "script").glob("*.txt"))
                    if scripts:
                        args.script = str(scripts[0])
            if not args.out_dir:
                args.out_dir = str(nzm_dir / "renders")

        inputs = []
        if args.folder:
            inputs.append(args.folder)
        if args.images:
            inputs.append(args.images)
        if args.audio:
            inputs.append(args.audio)
        if args.script:
            inputs.append(args.script)
        disc = media.discover_project_inputs(inputs)

        if not disc.images:
            print("Lỗi: Không tìm thấy ảnh truyện tranh nào.", file=sys.stderr)
            return 1
        if not disc.audio_path:
            print("Lỗi: Không tìm thấy tệp âm thanh giọng đọc.", file=sys.stderr)
            return 1

        w_str, h_str = args.size.lower().split("x", 1)
        width, height = int(w_str), int(h_str)

        sync_cfg = SyncSettings(
            sync_mode=args.sync,
            ocr_mode=args.ocr,
            whisper_model=args.whisper_model,
            snap_silence=True,
        )
        print(f"=== {APP_NAME} v{APP_VERSION} ===")
        print(f"• Ảnh truyện : {len(disc.images)} trang ({disc.images[0].name} -> {disc.images[-1].name})")
        print(f"• Giọng đọc  : {disc.audio_path}")
        print(f"• Văn bản    : {disc.script_path or '(Không dùng file text)'}")

        clips, dur = align.build_aligned_timeline(
            image_paths=disc.images,
            audio_path=disc.audio_path,
            script_path=disc.script_path,
            settings=sync_cfg,
            progress=lambda m, p: print(f"[{int(p * 100):3d}%] {m}"),
        )

        out_dir = Path(args.out_dir) if args.out_dir else (disc.audio_path.parent / "Output_ComicVideo")
        basename = args.name or f"{disc.audio_path.stem}_ComicVideo"

        proj = ComicProject(
            title=disc.audio_path.stem,
            image_dir=str(disc.image_dir or ""),
            audio_path=str(disc.audio_path),
            script_path=str(disc.script_path or ""),
            audio_duration=dur,
            output_dir=str(out_dir),
            output_basename=basename,
            video=VideoSettings(width=width, height=height, fit_mode=args.fit,
                                render_engine=args.engine or nzm_render.load_engine_pref()),
            transitions=TransitionSettings(transition_type=args.transition, duration_sec=args.trans_dur),
            sync=sync_cfg,
            outputs=OutputTargets(export_video=not args.no_video),
            clips=clips,
        )
        saved_json = out_dir / f"{basename}.nzcomic.json"
        proj.save_json(saved_json)

        rep = render.export_all_outputs(
            project=proj,
            status=lambda m, p: print(f"[{int(p * 100):3d}%] {m}"),
            max_clips=args.max_clips,
        )
        if nzm_dir is not None:
            from nzcomic import nzm_project_bridge as bridge
            from nz_media_sdk.project import NzmProject

            bridge.sync_from_nzcomic(nzm_dir, saved_json)
            if rep.video_path and Path(rep.video_path).is_file():
                nzm_proj = NzmProject.open(nzm_dir)
                with nzm_proj.lock():
                    try:
                        rel = Path(rep.video_path).resolve().relative_to(nzm_proj.project_dir.resolve()).as_posix()
                    except ValueError:
                        rel = str(rep.video_path)
                    nzm_proj.artifacts["final_mp4"] = rel
                    nzm_proj.mark_step_clean("final_mp4")
                    nzm_proj.save()
        print("\n✓ HOÀN TẤT:")
        if rep.video_path:
            print(f"  Video        : {rep.video_path} ({rep.encoder_used})")
        for note in rep.notes:
            print(f"  Ghi chú      : {note}")
        if rep.ffmpeg_concat_path:
            print(f"  FFmpeg Concat: {rep.ffmpeg_concat_path}")
        if rep.timeline_json_path:
            print(f"  Timeline JSON: {rep.timeline_json_path}")
        if rep.srt_path:
            print(f"  Phụ đề SRT   : {rep.srt_path}")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
