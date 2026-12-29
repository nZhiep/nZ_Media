"""nZ_CaptionVideo — dòng lệnh.

  python cli.py info                       kiểm tra GPU / ffmpeg / encoder
  python cli.py run video.mp4              tự động từ A→Z: nhận dạng + xuất video có phụ đề
  python cli.py transcribe video.mp4       chỉ nhận dạng → video.nzcap.json
  python cli.py render video.mp4 --mode karaoke --preset tiktok   xuất lại với kiểu khác
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")   # type: ignore[attr-defined]
sys.stderr.reconfigure(encoding="utf-8")   # type: ignore[attr-defined]

from nzcap import APP_NAME, APP_VERSION, config, media, nzm_render, render   # noqa: E402
from nzcap.filters import FilterOptions                         # noqa: E402
from nzcap.project import Transcript, default_project_path      # noqa: E402
from nzcap.segmenter import SegmentOptions, build_captions      # noqa: E402
from nzcap.style import MODE_LABELS, MODES, PRESETS, Style, get_preset   # noqa: E402
from nzcap.subtitles import auto_max_chars, write_ass, write_srt                 # noqa: E402
from nzcap.transcribe import TranscribeOptions, classify_transcript, transcribe   # noqa: E402
from nzcap import audio_classify                                  # noqa: E402


# ---------- hiển thị tiến độ ----------
class Bar:
    def __init__(self):
        self.stage, self.t0, self.last = "", time.time(), 0.0

    def __call__(self, stage: str, p: float) -> None:
        now = time.time()
        if stage != self.stage:
            if self.stage:
                sys.stderr.write("\n")
            self.stage, self.t0 = stage, now
        elif now - self.last < 0.2 and p < 1:
            return
        self.last = now
        n = int(p * 30)
        sys.stderr.write(f"\r  {stage:<28} [{'#' * n}{'.' * (30 - n)}] {p * 100:5.1f}%  "
                         f"{now - self.t0:6.1f}s")
        sys.stderr.flush()

    def done(self):
        if self.stage:
            sys.stderr.write("\n")
        self.stage = ""


# ---------- lệnh ----------
def cmd_info(_a) -> int:
    print(f"{APP_NAME} {APP_VERSION}")
    print("ffmpeg :", media.ffmpeg_exe())
    nzm_exe = nzm_render.find_nzm()
    print("nzm    :", str(nzm_exe) if nzm_exe else "chưa cài (nz runtime install nz-media)")
    print("Bộ dựng mặc định:", nzm_render.load_engine_pref())
    dlls = config.load_cuda_dlls()
    print("DLL CUDA (pip):", ", ".join(dlls) if dlls else "không có")
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version,compute_cap",
                            "--format=csv,noheader"], capture_output=True, text=True, timeout=10)
        print("GPU    :", r.stdout.strip() or "không thấy")
    except Exception:
        print("GPU    : không thấy nvidia-smi")
    n = config.cuda_device_count()
    print("CUDA cho nhận dạng:", f"{n} thiết bị" if n else "không (sẽ chạy CPU)")
    if n:
        try:
            import ctranslate2

            print("  kiểu tính hỗ trợ:", ", ".join(sorted(ctranslate2.get_supported_compute_types("cuda"))))
        except Exception as e:
            print("  LỖI khi dùng GPU:", e)
    try:
        import torch

        tc = torch.cuda.is_available()
        name = torch.cuda.get_device_name(0) if tc else ""
        print(f"torch {torch.__version__} (lời hát/tách giọng):", f"GPU {name}" if tc else "CPU")
    except Exception as e:
        print("torch: chưa cài (tắt nhận diện lời hát/tách giọng) —", type(e).__name__)
    for enc, label in render.ENCODERS.items():
        print(f"  {'OK ' if media.has_encoder(enc) else ' - '} {label}")
    d = config.choose_device()
    print(f"Mặc định: {d.device} · model {d.model} · {d.compute_type}")
    return 0


def _topts(a) -> TranscribeOptions:
    return TranscribeOptions(language=a.language, model=a.model, device=a.device,
                             hotwords=a.hotwords or "", audio_index=a.audio_track,
                             batch_size=a.batch_size, classify=a.classify, separate=a.separate,
                             filters=FilterOptions(enabled=not a.no_filter))


def _do_transcribe(a, bar: Bar) -> Transcript:
    proj = Path(a.project) if a.project else default_project_path(a.video)
    want_model = config.choose_device(a.device, a.model).model
    if proj.exists() and not a.force:
        t = Transcript.load(proj)
        if t.matches(a.video, want_model) and not (a.separate == "on" and not t.separated):
            print(f"Dùng lại kết quả nhận dạng: {proj}")
            if not t.classified and a.classify != "off" and audio_classify.available():
                t = classify_transcript(t, a.video, status=bar)
                bar.done()
                t.save(proj)
                _print_kinds(t)
            return t
    t0 = time.time()
    t = transcribe(a.video, _topts(a), status=bar)
    bar.done()
    t.save(proj)
    dropped = [s for s in t.segments if s.dropped]
    print(f"Nhận dạng xong {len(t.kept)} câu trong {time.time() - t0:.0f}s "
          f"(video {t.duration / 60:.1f} phút, {t.device}, {t.model}) → {proj}")
    for s in dropped:
        print(f"  bỏ [{s.start:7.1f}s] {s.dropped}: {s.text[:70]}")
    if t.music_ratio >= 0:
        print(f"Nhạc nền chiếm ~{t.music_ratio * 100:.0f}% · tách giọng: {'có' if t.separated else 'không'}")
    _print_kinds(t)
    return t


def _print_kinds(t: Transcript) -> None:
    if not t.classified:
        return
    st = t.kind_stats()
    parts = [f"{audio_classify.KIND_LABELS.get(k, k)} {v:.0f}s" for k, v in st.items()]
    print("Phân loại chữ:", ", ".join(parts) or "không có")
    for s in t.kept:
        if s.kind != "speech":
            print(f"  [{s.start:7.1f}s] {audio_classify.KIND_LABELS.get(s.kind, s.kind)}: {s.text[:70]}")


def cmd_transcribe(a) -> int:
    _do_transcribe(a, Bar())
    return 0


def _style(a) -> Style:
    s = Style.load(a.style) if a.style else get_preset(a.preset)
    over = {}
    if a.font: over["font"] = a.font
    if a.size: over["size"] = a.size
    if a.color: over["color"] = a.color
    if a.highlight: over["highlight"] = a.highlight
    if a.upper: over["uppercase"] = True
    if a.box: over["box"] = True
    if a.anim: over["anim"] = a.anim
    if a.pos:
        x, y = (float(v) for v in a.pos.split(","))
        over["pos_x"], over["pos_y"] = x, y
    return replace(s, **over)


def _do_render(a, t: Transcript, bar: Bar) -> int:
    info = media.probe(a.video)
    w, h = info.display_size
    seg = SegmentOptions(max_chars=a.max_chars or auto_max_chars(w or 1920, h or 1080),
                         max_lines=a.max_lines)
    caps = build_captions(t.words(lyrics=a.lyrics, music=a.music_text), seg)
    style = _style(a)

    out = Path(a.out) if a.out else Path(a.video).with_name(Path(a.video).stem + "_caption.mp4")
    # Khi khắc chữ cứng, thêm hậu tố `_sub` để trình phát không tự nạp .ass/.srt cùng tên đè lên chữ đã khắc.
    sub_base = out if (a.subs_only or a.soft) else out.with_name(out.stem + "_sub")
    srt, ass = sub_base.with_suffix(".srt"), sub_base.with_suffix(".ass")
    mark = a.lyrics == "mark"
    write_srt(caps, srt, style, mark_lyrics=mark)
    write_ass(caps, ass, style, w or 1920, h or 1080, a.mode, seg, mark_lyrics=mark)
    print(f"{len(caps)} khung phụ đề · cách hiện: {MODE_LABELS[a.mode]} → {srt.name}, {ass.name}")

    def _sync_sql2(video_out: str = "") -> None:
        try:
            from nzcap import handoff as _hf
            app_dir, _ = _hf.locate_app("sql2ai")
            if app_dir and (app_dir / "nzsql2" / "ecosystem.py").is_file():
                s = str(app_dir)
                if s not in sys.path:
                    sys.path.insert(0, s)
            from nzsql2 import ecosystem as _eco
            vault = _eco.resolve_media_vault(getattr(a, "sql_vault", None))
            if vault:
                _eco.record_media_episode(
                    vault,
                    title=Path(a.video).stem,
                    status="da_sub",
                    source_file=str(a.video),
                    srt_file=str(srt),
                    video_file=video_out,
                    script_text=srt.read_text(encoding="utf-8", errors="replace"),
                    source_app="nZ CaptionVideo",
                )
        except Exception:
            pass

    if a.subs_only:
        _sync_sql2("")
        return 0

    t0 = time.time()
    if a.soft:
        res, warn = render.soft(a.video, str(ass if out.suffix.lower() == ".mkv" else srt), str(out),
                                progress=lambda p: bar("Gắn phụ đề rời", p))
    else:
        engine = a.engine or nzm_render.load_engine_pref()
        yt = not getattr(a, "copy_audio", False)
        encoder = a.encoder if engine == "nzm" else render.pick_encoder(a.encoder)
        label = "Khắc chữ (nzm)" if engine == "nzm" else f"Khắc chữ ({encoder})"
        res, warn = render.burn(
            a.video,
            str(ass),
            str(out),
            render.EncodeOptions(encoder, a.quality, youtube_compat=yt, engine=engine),
            progress=lambda p: bar(label, p),
            fonts_dir=a.fonts_dir,
            captions=caps,
            style=style,
            mode=a.mode,
            seg=seg,
            mark_lyrics=mark,
        )
    bar.done()
    if warn:
        print("Lưu ý:", warn)
    note = "chuẩn YouTube: H.264 + AAC 48kHz" if (not a.soft and not getattr(a, "copy_audio", False)) else "âm thanh chép nguyên bản gốc"
    print(f"Xong trong {time.time() - t0:.0f}s → {res}  ({note})")
    _sync_sql2(str(res))
    return 0


def cmd_render(a) -> int:
    proj = Path(a.project) if a.project else default_project_path(a.video)
    if not proj.exists():
        print(f"Chưa có kết quả nhận dạng ({proj}). Chạy 'transcribe' hoặc 'run' trước.")
        return 1
    return _do_render(a, Transcript.load(proj), Bar())


def cmd_run(a) -> int:
    bar = Bar()
    t = _do_transcribe(a, bar)
    return _do_render(a, t, bar)


def _resolve_nzm_project_dir(raw: str | None) -> Path | None:
    """Nhận diện `--project` có phải thư mục dự án thống nhất `*.nzmproject/` hay không."""
    if not raw:
        return None
    p = Path(raw)
    if p.name == "project.json" and (p.parent.name.endswith(".nzmproject") or p.is_file()):
        return p.parent
    if p.name.endswith(".nzmproject") or p.is_dir() or (p / "project.json").is_file():
        return p
    return None


def _ensure_shared_sdk() -> None:
    here = Path(__file__).resolve()
    for parent in here.parents:
        sc = parent / "shared_code"
        if (sc / "nz_media_sdk").is_dir():
            if str(sc) not in sys.path:
                sys.path.insert(0, str(sc))
            return


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="nzcap", description=f"{APP_NAME} — phụ đề tự động")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info", help="kiểm tra GPU/ffmpeg/encoder").set_defaults(fn=cmd_info)

    def add_tr(sp):
        sp.add_argument("--language", default="vi", help="ngôn ngữ (vi, en, …; '' = tự đoán)")
        sp.add_argument("--model", help="tiny/base/small/medium/large-v3/large-v3-turbo hoặc đường dẫn")
        sp.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"])
        sp.add_argument("--batch-size", type=int, default=8, help="GPU: số đoạn xử lý song song")
        sp.add_argument("--hotwords", help="tên riêng/thuật ngữ giúp nghe đúng, cách nhau dấu phẩy")
        sp.add_argument("--audio-track", type=int, default=0, help="luồng âm thanh thứ mấy (0 = đầu)")
        sp.add_argument("--no-filter", action="store_true", help="tắt lọc câu bịa")
        sp.add_argument("--classify", default="auto", choices=["auto", "on", "off"],
                        help="nhận diện lời hát/nhạc (auto = có thư viện thì bật)")
        sp.add_argument("--separate", default="auto", choices=["auto", "on", "off"],
                        help="tách giọng khỏi nhạc trước khi nhận dạng (auto = khi nhạc nền nhiều)")
        sp.add_argument("--force", action="store_true", help="nhận dạng lại, bỏ qua kết quả cũ")

    def add_rd(sp):
        sp.add_argument("--mode", default="line", choices=MODES,
                        help="; ".join(f"{k}={v}" for k, v in MODE_LABELS.items()))
        sp.add_argument("--preset", default="classic", choices=list(PRESETS))
        sp.add_argument("--style", help="file kiểu chữ .json (ghi đè --preset)")
        sp.add_argument("--font"); sp.add_argument("--size", type=float)
        sp.add_argument("--color"); sp.add_argument("--highlight")
        sp.add_argument("--upper", action="store_true", help="IN HOA")
        sp.add_argument("--box", action="store_true", help="khung nền sau chữ")
        sp.add_argument("--anim", choices=["none", "fade", "pop"])
        sp.add_argument("--pos", help="vị trí tự do 'x,y' theo %% khung, vd 50,85")
        sp.add_argument("--lyrics", default="skip", choices=["skip", "keep", "mark"],
                        help="lời bài hát: skip bỏ qua | keep giữ | mark giữ + nghiêng + ♪")
        sp.add_argument("--music-text", default="drop", choices=["drop", "keep"],
                        help="chữ nằm trên đoạn chỉ có nhạc (thường là bịa): drop bỏ | keep giữ")
        sp.add_argument("--max-chars", type=int, help="ký tự mỗi dòng (mặc định: ngang 42, dọc 24)")
        sp.add_argument("--max-lines", type=int, default=2, choices=[1, 2])
        sp.add_argument("-o", "--out", help="file video xuất (mặc định <tên>_caption.mp4)")
        sp.add_argument("--soft", action="store_true", help="phụ đề rời, không mã hóa lại")
        sp.add_argument("--subs-only", action="store_true", help="chỉ xuất .srt/.ass")
        sp.add_argument("--encoder", default="auto", choices=["auto", *render.ENCODERS])
        sp.add_argument("--engine", choices=["classic", "nzm"], default=None,
                        help="Bộ dựng video khi khắc chữ: classic = FFmpeg + ASS (mặc định) | "
                             "nzm = GPU dựng trực tiếp (MP4 H.264). Bỏ trống: theo app hoặc env NZ_CAPTION_ENGINE")
        sp.add_argument("--quality", type=int, default=19, help="CQ/CRF, nhỏ = đẹp hơn")
        sp.add_argument("--copy-audio", action="store_true", help="chép nguyên âm thanh gốc (tắt chế độ chuẩn YouTube)")
        sp.add_argument("--fonts-dir", help="thư mục chứa font riêng (.ttf/.otf)")
        sp.add_argument("--sql-vault", default=None, help="kho Media nZ SQL 2 (tự lưu ngược phụ đề .srt & trạng thái da_sub)")

    for name, fn, tr, rd in [("transcribe", cmd_transcribe, True, False),
                             ("render", cmd_render, False, True),
                             ("run", cmd_run, True, True)]:
        sp = sub.add_parser(name)
        sp.add_argument("video", nargs="?", default=None, help="file video đầu vào (bỏ trống nếu --project *.nzmproject đã có source_video)")
        sp.add_argument("--project", help="file kết quả nhận dạng (.nzcap.json) hoặc thư mục dự án *.nzmproject/")
        if tr: add_tr(sp)
        if rd: add_rd(sp)
        sp.set_defaults(fn=fn)

    a = p.parse_args(argv)
    nzm_dir = _resolve_nzm_project_dir(getattr(a, "project", None))
    a._nzm_project_dir = nzm_dir
    if nzm_dir is not None:
        _ensure_shared_sdk()
        from nz_media_sdk.project import PROJECT_FILENAME, NzmProject
        from nzcap import nzm_project_bridge as bridge

        proj = NzmProject.open(nzm_dir) if (nzm_dir / PROJECT_FILENAME).is_file() else None
        if not getattr(a, "video", None) and proj is not None:
            raw_sv = str(proj.artifacts.get("source_video") or "").strip()
            if raw_sv:
                sv = Path(raw_sv)
                if not sv.is_absolute():
                    sv = (nzm_dir / sv).resolve()
                a.video = str(sv)
        if not getattr(a, "video", None) or not os.path.isfile(a.video):
            print("Không tìm thấy source_video hợp lệ trong *.nzmproject/ (hãy truyền đường dẫn video).", file=sys.stderr)
            return 1
        cache_nzcap = nzm_dir / "cache" / "nzcap_bridge.nzcap.json"
        cache_nzcap.parent.mkdir(parents=True, exist_ok=True)
        if proj is not None and proj.segments and not cache_nzcap.is_file():
            bridge.export_to_nzcap(nzm_dir, cache_nzcap)
        a.project = str(cache_nzcap)
        if proj is not None and proj.glossary and hasattr(a, "hotwords") and not getattr(a, "hotwords", None):
            a.hotwords = ", ".join(str(k) for k in proj.glossary.keys() if str(k).strip())

    if hasattr(a, "video"):
        if not getattr(a, "video", None) or not os.path.isfile(a.video):
            print("Không thấy file:", getattr(a, "video", None))
            return 1

    rc = int(a.fn(a))
    if rc == 0 and nzm_dir is not None:
        from nzcap import nzm_project_bridge as bridge

        if getattr(a, "project", None) and Path(a.project).is_file():
            bridge.sync_from_nzcap(nzm_dir, a.project)
            bridge.write_srt(nzm_dir, use_dst=False)
    return rc


if __name__ == "__main__":
    sys.exit(main())
