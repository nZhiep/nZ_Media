"""nztv — dịch video tiếng Trung sang tiếng Việt (phụ đề + giọng đọc + che chữ Trung)."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from nztv import APP_NAME, APP_VERSION, media, nzm_render, pipeline
from nztv.project import Project


def _utf8() -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def cmd_info(_a) -> int:
    from nztv import env

    print(f"{APP_NAME} v{APP_VERSION}")
    try:
        print("ffmpeg:", media.find_ffmpeg(), "| encoder:", media.pick_encoder())
    except Exception as e:
        print("ffmpeg: LỖI —", e)
    nzm_exe = nzm_render.find_nzm()
    print("nzm   :", str(nzm_exe) if nzm_exe else "chưa cài (nz runtime install nz-media)",
          "| mặc định:", nzm_render.load_engine_pref())
    from nztv import nzm_scan
    oi = nzm_scan.ocr_info()
    print("nzm scan:", ("sẵn sàng" if oi["supported"] else "chưa hỗ trợ"),
          "| WinRT OCR:", ("có (zh-Hans)" if oi["zh_available"] else ("có (chưa cài zh-Hans)" if oi["available"] else "không")))
    print("Python dùng chung:", env.shared_python() or "KHÔNG THẤY")
    from nztv import covers as _cv
    d = env.ort_dml_dir()
    print("OCR   :", ("GPU (DirectML)" if _cv.ocr_gpu_available() else "CPU (đã chọn --ocr-device cpu)") if d else
          f"CPU (chưa cài DirectML: pip install --target \"{env.ort_dml_install_dir()}\" --no-deps onnxruntime-directml)")
    for app in env.PARTNERS:
        print(f"{app:14}:", env.partner_dir(app) or "KHÔNG THẤY")
    return 0


def cmd_voices(_a) -> int:
    for vid, label in pipeline.list_voices():
        print(f"{vid:20} {label}")
    return 0


def cmd_covers(a) -> int:
    if a.action == "detect":
        roi = tuple(int(v) for v in a.roi.split(",")) if a.roi else None
        trange = tuple(float(v) for v in a.roi_time.split(",")) if a.roi_time else None
        if roi is not None and len(roi) != 4 or trange is not None and len(trange) != 2:
            print("--roi cần x,y,w,h và --roi-time cần từ,đến (giây)", file=sys.stderr)
            return 2
        pipeline.step_covers(a.video, interval=a.interval, scope=a.scope, roi=roi, trange=trange, full_scan=a.full_scan,
                             always=True if a.always else None, expand_px=a.expand)
    elif a.action == "add":
        if not a.box:
            print("Cần --box x,y,w,h", file=sys.stderr)
            return 2
        x, y, w, h = (int(v) for v in a.box.split(","))
        c = pipeline.add_cover(a.video, x, y, w, h, a.start, a.end, a.mode, a.color)
        if a.always or a.no_pad:
            p = Project.load(a.video)
            for k in p.covers:
                if k.id == c.id:
                    k.always, k.nopad = bool(a.always), bool(a.no_pad)
            p.save()
        print(f"Đã thêm vùng che #{c.id}")
    elif a.action == "set":
        if a.id is None:
            print("Cần --id <số vùng> (có thể lặp: --id 1 --id 2 hoặc --id all)", file=sys.stderr)
            return 2
        p = Project.load(a.video)
        n = 0
        for k in p.covers:
            if a.id == "all" or str(k.id) in str(a.id).split(","):
                if a.always is not None:
                    k.always = a.always
                if a.no_pad is not None:
                    k.nopad = a.no_pad
                n += 1
        p.save()
        print(f"Đã cập nhật {n} vùng")
    elif a.action == "pad":
        p = Project.load(a.video)
        if a.pad_before is not None:
            p.settings["cover_pad_before"] = a.pad_before
        if a.pad_after is not None:
            p.settings["cover_pad_after"] = a.pad_after
        p.save()
        print("Nới thời gian vùng che: trước %.2fs, sau %.2fs" % p.cover_pad())
    elif a.action == "track":
        from nztv import track
        if a.id is None or a.at is None:
            print("Cần --id <số vùng> và --at <giây vật đang nằm trong vùng đó>", file=sys.stderr)
            return 2
        c = track.track_cover(Project.load(a.video), int(a.id), a.at, log=print)
        print(f"Vùng #{c.id} (kiểu {c.mode}): {len(c.path)} mốc đường đi, {c.start:g}s→{c.end:g}s")
    elif a.action == "clear":
        p = Project.load(a.video)
        p.covers = []
        p.save()
        print("Đã xoá mọi vùng che.")
    else:
        p = Project.load(a.video)
        for c in p.covers:
            end = "hết" if c.end >= 1e8 else f"{c.end:g}s"
            print(f"#{c.id} x={c.x} y={c.y} w={c.w} h={c.h} {c.start:g}s→{end} {c.mode} {c.color or '(tự lấy màu)'} {c.note}")
        if not p.covers:
            print("Chưa có vùng che nào.")
    return 0


def main(argv=None) -> int:
    _utf8()
    ap = argparse.ArgumentParser(prog="nztv", description=__doc__)
    ap.add_argument("--ocr-device", choices=("auto", "gpu", "cpu"), help="thiết bị OCR: auto (mặc định, GPU nếu đã cài DirectML), gpu, cpu")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info", help="Kiểm tra ffmpeg và các app đối tác").set_defaults(fn=cmd_info)

    def v(name, help_):
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("video", nargs="?", default=None, help="Đường dẫn video (bỏ trống nếu --project *.nzmproject đã có source_video)")
        sp.add_argument("--project", default=None, help="Thư mục dự án thống nhất *.nzmproject/ (tự nhập/đồng bộ)")
        return sp

    sp = v("transcribe", "Nhận dạng lời nói tiếng Trung (CaptionVideo)")
    sp.add_argument("--language", default="zh"); sp.add_argument("--model"); sp.add_argument("--force", action="store_true")
    sp.set_defaults(fn=lambda a: bool(pipeline.step_transcribe(a.video, a.language, a.model, a.force)) and 0)

    sp = v("ocr-source", "Lấy câu nguồn từ phụ đề Trung cứng trong hình (thay cho nhận dạng giọng nói)")
    sp.add_argument("--interval", type=float, default=0.2, help="giây giữa 2 lần quét (nhỏ hơn = đúng giờ hơn, chậm hơn)")
    sp.set_defaults(fn=lambda a: bool(pipeline.step_ocr_source(a.video, a.interval)) and 0)

    sp = v("translate", "Dịch Trung → Việt bằng Qwen3-VL local")
    sp.add_argument("--glossary", help="file JSON {từ gốc: từ dịch}"); sp.add_argument("--overwrite", action="store_true")
    sp.add_argument("--context", help="mô tả bối cảnh/thể loại video để dịch đúng ngữ cảnh, vd: 'truyện mèo con nấu ăn, giọng dễ thương'")
    sp.add_argument("--scene", action="store_true", help="mô tả cảnh bằng AI để dịch đúng ngữ cảnh")
    sp.add_argument("--sql-vault", default=None, help="kho Media nZ SQL 2 (nạp glossary & lưu ngược bản dịch)")
    sp.set_defaults(fn=lambda a: bool(pipeline.step_translate(a.video, a.glossary, a.overwrite, a.context, a.scene, sql_vault=a.sql_vault)) and 0)

    sp = v("speak", "Tạo giọng đọc Việt (VN Speker)")
    sp.add_argument("--voice", default="ngoc_huyen"); sp.add_argument("--tone", default="goc")
    sp.add_argument("--speed", type=float, default=1.0)
    sp.add_argument("--no-shorten", action="store_true", help="không tự rút gọn câu vượt khung")
    sp.set_defaults(fn=lambda a: bool(pipeline.step_speak(a.video, a.voice, a.tone, a.speed, not a.no_shorten)) and 0)

    sp = sub.add_parser("covers", help="Quản lý vùng che chữ Trung: detect | add | list | clear | track (dò vật chuyển động cho vùng --id tại giây --at)")
    sp.add_argument("action", choices=["detect", "add", "list", "clear", "track", "set", "pad"])
    sp.add_argument("video", nargs="?", default=None)
    sp.add_argument("--project", default=None, help="Thư mục dự án thống nhất *.nzmproject/ (tự nhập/đồng bộ)")
    sp.add_argument("--interval", type=float, default=0.2, help="giây giữa 2 lần quét chữ")
    sp.add_argument("--box", help="x,y,w,h (pixel) cho add"); sp.add_argument("--start", type=float, default=0.0)
    sp.add_argument("--end", type=float, default=1e9); sp.add_argument("--mode", choices=["solid", "blur", "delogo", "logo"], default="solid",
                    help="logo = dán logo kênh (logo hệ thống, hoặc settings.cover_logo) lên vùng, che hẳn vật bên dưới")
    sp.add_argument("--color", default="")
    sp.add_argument("--full-scan", action="store_true", help="detect: OCR cả khung thay vì quét nhanh theo dải (chậm hơn, cho video có chữ không viền)")
    sp.add_argument("--roi", help="detect: chỉ quét hình chữ nhật x,y,w,h (vùng tập trung; nhanh, không đụng chữ ngoài vùng)")
    sp.add_argument("--roi-time", help="detect: chỉ quét đoạn từ,đến (giây), dùng cùng hoặc không cùng --roi")
    sp.add_argument("--id", default=None, help="track: số vùng che cần theo dõi | set: số vùng (a,b,c hoặc all)")
    sp.add_argument("--always", action=argparse.BooleanOptionalAction, default=None,
                    help="luôn hiện: xóa liên tục từ đầu đến cuối (detect --roi / add / set)")
    sp.add_argument("--no-pad", dest="no_pad", action="store_const", const=True, default=None,
                    help="bỏ nới thời gian cho vùng này (add / set)")
    sp.add_argument("--pad", dest="no_pad", action="store_const", const=False,
                    help="set: bật lại nới thời gian cho vùng")
    sp.add_argument("--pad-before", type=float, default=None, help="pad: nới sớm hơn (giây, áp cho mọi vùng)")
    sp.add_argument("--pad-after", type=float, default=None, help="pad: nới muộn hơn (giây, áp cho mọi vùng)")
    sp.add_argument("--at", type=float, default=None, help="track: giây mà vật đang nằm đúng trong hộp của vùng --id")
    sp.add_argument("--expand", type=int, default=None, help="detect: mở rộng thêm số pixel mỗi cạnh của vùng chọn/vùng che (mặc định 8px)")
    sp.add_argument("--scope", choices=["bottom", "all", "every", "roi", "zones"], default="bottom",
                    help="detect: zones = các vùng cố định đã chọn (chỉ dò thời gian ẩn/hiện) | roi = vùng tập trung | bottom = dải phụ đề dưới | all = mọi chữ chồng | every = cả chữ trong cảnh")
    sp.set_defaults(fn=cmd_covers)

    def add_render_opts(sp):
        sp.add_argument("-o", "--out")
        sp.add_argument("--keep-original", choices=["none", "duck", "low", "music"], default="duck",
                        help="âm thanh gốc: none tắt hẳn | duck nhỏ khi có giọng Việt | low nhỏ cố định | "
                             "music bỏ giọng gốc, giữ nhạc nền (tách bằng Demucs)")
        sp.add_argument("--sub-position", choices=["auto", "bottom", "cover", "manual"], default="auto",
                        help="manual = vị trí tự chỉnh đã lưu trong dự án (kéo phụ đề trên khung hình ở giao diện)")
        sp.add_argument("--sub-box", action="store_true"); sp.add_argument("--font", default="Arial")
        sp.add_argument("--size-pct", type=float, default=4.6)
        sp.add_argument("--encoder", default="auto"); sp.add_argument("--quality", type=int, default=20)
        sp.add_argument("--preset", choices=["fast", "balanced", "quality"], default="balanced",
                        help="tốc độ mã hoá FFmpeg: fast (nhanh nhất) | balanced (cân bằng) | quality (chậm hơn)")
        sp.add_argument("--engine", choices=["classic", "nzm"], default=None,
                        help="Bộ dựng video: classic = FFmpeg (mặc định, đủ che chữ & xem thử) | "
                             "nzm = GPU dựng một lượt (MP4 H.264, không vùng che). Bỏ trống: theo app hoặc env NZ_TV_ENGINE")
        sp.add_argument("--no-covers", action="store_true", help="không xoá/che chữ Trung khi dựng")
        sp.add_argument("--no-subs", action="store_true", help="không gắn phụ đề tiếng Việt khi dựng")
        sp.add_argument("--no-voice", action="store_true", help="không lồng giọng đọc tiếng Việt")

    def kw(a):
        return dict(out=a.out, keep_original=a.keep_original, sub_position=a.sub_position, sub_box=a.sub_box,
                    font=a.font, size_pct=a.size_pct, encoder=a.encoder, quality=a.quality, preset=a.preset,
                    with_covers=not a.no_covers, with_subs=not a.no_subs, with_voice=not a.no_voice,
                    engine=a.engine or nzm_render.load_engine_pref())

    def add_run_opts(sp):
        sp.add_argument("--scene", action="store_true", help="mô tả cảnh bằng AI từ vài khung hình để dịch đúng ngữ cảnh")
        sp.add_argument("--no-shorten", action="store_true", help="không tự rút gọn câu đọc vượt khung")
        sp.add_argument("--cover-scope", choices=["bottom", "all", "every"], default="bottom",
                        help="bottom: chỉ che dải phụ đề phía dưới | all: che mọi chữ Trung (cả logo/tiêu đề)")

    def run_settings(a):
        s = dict(source=a.source, language=a.language, voice=a.voice, tone=a.tone, speed=a.speed, context=a.context or "",
                 use_scene=a.scene, auto_shorten=not a.no_shorten, cover_scope=a.cover_scope,
                 detect_covers=not a.no_detect_covers, sql_vault=getattr(a, "sql_vault", None))
        s.update(pipeline.render_kwargs(dict(kw(a), out=a.out if len(getattr(a, "videos", [])) <= 1 else "")))
        return s

    def cmd_batch(a):
        res = pipeline.run_batch(a.videos, run_settings(a))
        for v_, st, info in res:
            print(f"[{st}] {v_} — {info}")
        return 0 if all(r[1] == "ok" for r in res) else 1

    sp = v("render", "Dựng video cuối"); add_render_opts(sp)
    sp.set_defaults(fn=lambda a: bool(pipeline.step_render(a.video, **kw(a))) and 0)

    sub.add_parser("voices", help="Liệt kê các giọng đọc Việt").set_defaults(fn=cmd_voices)

    sp = v("run", "Chạy trọn gói: nguồn câu → dịch → giọng → quét chữ → dựng")
    sp.add_argument("--language", default="zh"); sp.add_argument("--voice", default="ngoc_huyen")
    sp.add_argument("--source", choices=["speech", "ocr"], default="speech",
                    help="speech: nhận dạng giọng nói | ocr: đọc phụ đề Trung cứng trong hình")
    sp.add_argument("--context"); sp.add_argument("--tone", default="goc"); sp.add_argument("--speed", type=float, default=1.0)
    sp.add_argument("--sql-vault", default=None, help="kho Media nZ SQL 2")
    sp.add_argument("--no-detect-covers", action="store_true"); add_render_opts(sp); add_run_opts(sp)
    sp.set_defaults(fn=lambda a: bool(pipeline.run_project(a.video, run_settings(a))) and 0)

    sp = sub.add_parser("batch", help="Xử lý nhiều video lần lượt (một video lỗi không dừng cả hàng đợi)")
    sp.add_argument("videos", nargs="+")
    sp.add_argument("--language", default="zh"); sp.add_argument("--voice", default="ngoc_huyen")
    sp.add_argument("--source", choices=["speech", "ocr"], default="speech")
    sp.add_argument("--context"); sp.add_argument("--tone", default="goc"); sp.add_argument("--speed", type=float, default=1.0)
    sp.add_argument("--no-detect-covers", action="store_true"); add_render_opts(sp); add_run_opts(sp)
    sp.set_defaults(fn=cmd_batch)

    sp = v("export-srt", "Xuất phụ đề Việt .srt")
    sp.add_argument("--bilingual", action="store_true", help="song ngữ Việt + Trung")
    sp.add_argument("--sql-vault", default=None, help="kho Media nZ SQL 2 (tự lưu ngược .srt)")
    sp.set_defaults(fn=lambda a: print(pipeline.export_bilingual_srt(a.video) if a.bilingual else pipeline.export_srt(a.video, sql_vault=a.sql_vault)) or 0)

    a = ap.parse_args(argv)
    if getattr(a, "ocr_device", None):
        os.environ["NZTV_OCR_DEVICE"] = a.ocr_device

    nzm_dir: Path | None = None
    raw_proj = getattr(a, "project", None)
    if raw_proj:
        p = Path(raw_proj)
        nzm_dir = p.parent if p.name == "project.json" else p
        from nztv import nzm_project_bridge as bridge
        from nz_media_sdk.project import PROJECT_FILENAME, NzmProject

        proj = NzmProject.open(nzm_dir) if (nzm_dir / PROJECT_FILENAME).is_file() else None
        if not getattr(a, "video", None):
            if proj is None:
                print(f"Lỗi: Không tìm thấy {PROJECT_FILENAME} trong {nzm_dir}", file=sys.stderr)
                return 1
            raw_sv = str(proj.artifacts.get("source_video") or "").strip()
            if raw_sv:
                sv = Path(raw_sv)
                if not sv.is_absolute():
                    sv = (nzm_dir / sv).resolve()
                a.video = str(sv)
            if not getattr(a, "video", None):
                print("Lỗi: Dự án *.nzmproject chưa có source_video; hãy truyền thêm đường dẫn video.", file=sys.stderr)
                return 1
        if proj is not None:
            vp = Path(a.video)
            nztv_dir = vp.with_name(vp.stem + ".nztv")
            bridge.export_to_nztv(nzm_dir, nztv_dir)
            gfile = nztv_dir / "glossary.json"
            if getattr(a, "cmd", "") == "translate" and not getattr(a, "glossary", None) and gfile.is_file():
                a.glossary = str(gfile)
    elif hasattr(a, "video") and not getattr(a, "video", None):
        print("Lỗi: Cần truyền đường dẫn video hoặc --project *.nzmproject.", file=sys.stderr)
        return 2

    try:
        rc = int(a.fn(a))
        if rc == 0 and nzm_dir is not None and getattr(a, "video", None):
            from nztv import nzm_project_bridge as bridge

            vp = Path(a.video)
            nztv_dir = vp.with_name(vp.stem + ".nztv")
            if nztv_dir.is_dir():
                bridge.sync_from_nztv(nzm_dir, nztv_dir)
        return rc
    except (RuntimeError, FileNotFoundError, ValueError) as e:
        print(f"Lỗi: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
