"""Các bước của quy trình + chạy trọn gói + hàng đợi nhiều video."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Callable, Optional

from . import asr, covers, env, proc, render, scene, subs, translate, tts
from .project import Cover, Project, Segment

Log = Optional[Callable[[str], None]]

DEFAULTS = dict(
    source="speech", language="zh", ocr_interval=0.2, context="", style=translate.DEFAULT_STYLE, use_scene=True, voice="ngoc_huyen", tone="goc",
    speed=1.0, auto_shorten=True, detect_covers=True, cover_interval=0.2, cover_scope="bottom", cover_expand=8,
    with_covers=True, with_subs=True, with_voice=True, keep_original="duck",
    sub_position="auto", sub_box=False, font="Arial", size_pct=4.6, encoder="auto", quality=20, preset="balanced", engine="nzm", out="",
)


def _say(log: Log, msg: str) -> None:
    (log or print)(msg)


# ---------------------------------------------------------------- các bước
def step_transcribe(video: str, language: str = "zh", model: str | None = None, force: bool = False, log: Log = None) -> Project:
    p = Project.load_or_create(video)
    _say(log, "[1/5] Nhận dạng lời nói (CaptionVideo)...")
    segs = asr.transcribe(p, language=language, model=model, force=force, log=log)
    p.settings["source"] = "speech"
    p.save()
    _say(log, f"→ {len(segs)} câu. Sửa tay tại {p.file} nếu cần.")
    return p


def step_ocr_source(video: str, interval: float = 0.2, log: Log = None) -> Project:
    """Dùng chữ phụ đề Trung cứng (OCR) làm câu nguồn thay cho nhận dạng giọng nói."""
    p = Project.load_or_create(video)
    _say(log, "[1/5] Đọc phụ đề Trung cứng trong hình (OCR)...")
    dets, _, _ = covers.scan(p, interval, log=log, top=covers.BAND_TOP)
    items = covers.subtitle_segments(dets, interval, p.height, frame_w=p.width)
    if not items:
        raise RuntimeError("Không đọc được phụ đề Trung nào trong hình (thử nguồn nhận dạng giọng nói).")
    old = {s.zh: s for s in p.segments}
    segs = []
    for i, it in enumerate(items, 1):
        s = Segment(id=i, start=it["start"], end=it["end"], zh=it["text"])
        prev = old.get(s.zh)
        if prev:
            s.vi, s.skip, s.locked = prev.vi, prev.skip, prev.locked
        segs.append(s)
    # giữ lại câu người dùng tự thêm (không có chữ gốc)
    extra = [s for s in p.segments if not s.zh and s.vi]
    p.segments = sorted(segs + extra, key=lambda s: s.start)
    for i, s in enumerate(p.segments, 1):
        s.id = i
    p.settings["source"] = "ocr"
    p.save()
    _say(log, f"→ {len(segs)} câu từ phụ đề. Sửa tay tại {p.file} nếu cần.")
    return p


def _sql2_eco():
    """Nạp best-effort `nzsql2.ecosystem` từ nZ System (không lỗi nếu chưa cài sql2ai)."""
    import sys

    try:
        sql_dir = env.partner_dir("sql2ai")
        if sql_dir and (sql_dir / "nzsql2" / "ecosystem.py").is_file() and str(sql_dir) not in sys.path:
            sys.path.insert(0, str(sql_dir))
        else:
            here = Path(__file__).resolve()
            for root in here.parents:
                for cand in (root / "apps" / "sql2ai", root / "sources" / "nZ_SQL2AI"):
                    if (cand / "nzsql2" / "ecosystem.py").is_file() and str(cand) not in sys.path:
                        sys.path.insert(0, str(cand))
                        break
        from nzsql2 import ecosystem  # type: ignore[import-not-found]
        return ecosystem
    except Exception:
        return None


def step_translate(video: str, glossary_file: str | None = None, overwrite: bool = False, context: str | None = None,
                   use_scene: bool = False, style: str | None = None, log: Log = None,
                   chat: Callable[[str], str] | None = None, sql_vault: str | None = None) -> Project:
    p = Project.load(video)
    if context is not None:
        p.settings["context"] = context
    if style is not None:
        p.settings["style"] = style
    if sql_vault is not None:
        p.settings["sql_vault"] = sql_vault
    st = p.settings.get("style", translate.DEFAULT_STYLE)
    gl: dict[str, str] = {}
    eco = _sql2_eco()
    vault = eco.resolve_media_vault(sql_vault or p.settings.get("sql_vault")) if eco else None
    if eco and vault:
        try:
            ginfo = eco.load_media_glossary(vault)
            gl.update(ginfo.get("glossary") or {})
            if gl:
                _say(log, f"  → Nạp {len(gl)} thuật ngữ từ kho nZ SQL 2 ({Path(vault).name}).")
        except Exception as e:
            _say(log, f"! Bỏ qua glossary nZ SQL 2: {e}")
    if p.settings.get("glossary"):
        gl.update(dict(p.settings["glossary"]))
    if glossary_file:
        gl.update(json.loads(Path(glossary_file).read_text(encoding="utf-8")))
    gl_arg = gl or None
    ctx = p.settings.get("context", "")
    if use_scene:
        _say(log, "[2/5] Mô tả cảnh bằng Qwen3-VL để dịch đúng ngữ cảnh...")
        try:
            sc = scene.describe(p, log=log)
            if sc:
                ctx = (ctx + "\n" if ctx else "") + "Nội dung hình ảnh: " + sc
        except proc.Cancelled:
            raise
        except Exception as e:  # noqa: BLE001 - mô tả cảnh là phần phụ: lỗi thì dịch không có nó
            _say(log, f"! Bỏ qua mô tả cảnh: {e}")
    _say(log, "[2/5] Dịch Trung → Việt (Qwen3-VL local)...")
    auto = {} if overwrite else dict(p.settings.get("auto_glossary") or {})   # đã chốt từ lần trước thì giữ (người dùng có thể sửa trong project.json)
    got_terms: dict[str, str] = {}
    n = translate.translate_segments(p.segments, chat=chat, glossary=gl_arg, overwrite=overwrite, context=ctx,
                                     ocr_noise=p.settings.get("source") == "ocr", style=st,
                                     log=lambda m: _say(log, m), terms=auto or None, terms_out=got_terms)
    if got_terms:
        p.settings["auto_glossary"] = got_terms
    p.save()
    if eco and vault:
        try:
            eco.record_media_episode(
                vault,
                title=Path(video).stem,
                status="da_dich",
                source_file=str(video),
                script_text=subs.build_srt(p.segments),
                source_app="nZ TranslateVideo",
            )
        except Exception:
            pass
    _say(log, f"→ Đã dịch {n} câu. Có thể sửa bản dịch trong project.json rồi chạy tiếp.")
    return p


def _vi_contains(a: str, b: str, min_len: int = 8) -> bool:
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= min_len and short in long_


def merge_repeated_lines(p: Project, max_gap: float = 0.6) -> int:
    """Gộp các câu liền nhau có LỜI VIỆT giống hệt nhau (cùng một phụ đề bị tách thành nhiều câu → giọng đọc lặp lại).
    Câu gộp kéo dài từ đầu câu trước đến cuối câu sau và phải tạo lại giọng. Trả số câu đã gộp; không đụng câu khóa/bỏ qua."""
    def key(s: Segment) -> str:
        return covers._norm(s.vi).lower()

    out: list[Segment] = []
    merged = 0
    for s in sorted(p.segments, key=lambda s: s.start):
        prev = out[-1] if out else None
        if (prev and key(s) and (key(s) == key(prev) or _vi_contains(key(s), key(prev))) and not (s.skip or prev.skip or s.locked or prev.locked)
                and s.start - prev.end <= max_gap):
            prev.end = max(prev.end, s.end)
            if len(s.zh) > len(prev.zh):
                prev.zh = s.zh
            if len(key(s)) > len(key(prev)):
                prev.vi = s.vi        # lời Việt đầy đủ hơn (câu kia chỉ là đoạn đầu/cuối của nó)
            prev.audio, prev.tts_dur, prev.rate, prev.overflow = "", 0.0, 1.0, 0.0
            merged += 1
        else:
            out.append(s)
    if merged:
        p.segments = out
        for i, s in enumerate(p.segments, 1):
            s.id = i
    return merged


def step_speak(video: str, voice: str = "ngoc_huyen", tone: str = "goc", speed: float = 1.0, auto_shorten: bool = True,
               log: Log = None, chat: Callable[[str], str] | None = None) -> Project:
    p = Project.load(video)
    _say(log, "[3/5] Tạo giọng đọc Việt (VN Speker)...")
    try:   # câu Việt còn lẫn chữ Hán (từ khó/tên riêng không dịch) → giọng đọc ra vô nghĩa: dịch nốt trước khi đọc
        fx, st = translate.fix_leftover_cjk(p.segments, chat, context=p.settings.get("context", ""), log=lambda m: _say(log, m))
        if fx or st:
            p.save()
            _say(log, f"→ Sửa chữ Hán còn sót trong {fx + st} câu trước khi đọc.")
    except proc.Cancelled:
        raise
    except Exception as e:  # noqa: BLE001
        _say(log, f"! Không kiểm tra được chữ Hán còn sót: {e}")
    n_rep = merge_repeated_lines(p)
    if n_rep:
        p.save()
        _say(log, f"→ Gộp {n_rep} câu lặp liền nhau (cùng lời, bị tách do đọc phụ đề lệch) để giọng không đọc 2 lần.")
    n = tts.synthesize(p, voice=voice, tone=tone, speed=speed, log=log)
    over = [s for s in p.segments if s.overflow > 0.05]
    if over and auto_shorten:
        _say(log, f"{len(over)} câu đọc vượt khung — nhờ AI rút gọn...")
        try:
            changed = translate.shorten_segments(p.segments, chat=chat, context=p.settings.get("context", ""),
                                                 log=lambda m: _say(log, m))
        except proc.Cancelled:
            raise
        except Exception as e:  # noqa: BLE001
            changed = []
            _say(log, f"! Không rút gọn được: {e}")
        if changed:
            p.save()
            tts.synthesize(p, voice=voice, tone=tone, speed=speed, log=log, only_ids={s.id for s in changed})
            p = Project.load(video)
            over = [s for s in p.segments if s.overflow > 0.05]
    if over:
        _say(log, f"→ {n} câu. Còn {len(over)} câu vượt khung (đã tăng tốc tối đa): "
                  + ", ".join(f"#{s.id}" for s in over[:15]) + " — nên rút gọn tay (ô đỏ ở bảng).")
    else:
        _say(log, f"→ {n} câu, đều vừa khung thời gian.")
    return p


def _focus(p: Project):
    """Vùng tập trung quét lưu trong dự án: `(roi, trange)`; `roi=None` nếu chưa chọn."""
    r = p.settings.get("scan_roi")
    t = p.settings.get("scan_trange")
    roi = tuple(int(v) for v in r) if r and len(r) == 4 else None
    return roi, (tuple(float(v) for v in t) if t and len(t) == 2 else None)


def step_covers(video: str, interval: float = 0.2, scope: str = "bottom", log: Log = None,
                roi: tuple | None = None, trange: tuple | None = None, full_scan: bool = False,
                always: bool | None = None, expand_px: int | None = None) -> Project:
    p = Project.load_or_create(video)
    exp = p.cover_expand() if expand_px is None else max(0, int(expand_px))
    if scope in ("zones", "roi") and roi is None:
        zones = p.scan_zones()
        if zones and (scope == "zones" or len(zones) >= 1):
            if scope == "zones":
                _say(log, f"[4/5] Quét thời gian ẩn/hiện trên {len(zones)} vùng chọn cố định (+{exp}px)...")
                found = covers.detect_zones(p, zones, interval=interval, expand_px=exp, log=log)
                _say(log, f"→ {len(found)} đoạn xoá chữ từ {len(zones)} vùng chọn cố định.")
                return p
            # scope == "roi" (tương thích cũ): nếu có nhiều hơn 1 vùng trong scan_zones thì dùng detect_zones
            if len(zones) > 1:
                _say(log, f"[4/5] Quét thời gian ẩn/hiện trên {len(zones)} vùng chọn cố định (+{exp}px)...")
                found = covers.detect_zones(p, zones, interval=interval, expand_px=exp, log=log)
                _say(log, f"→ {len(found)} đoạn xoá chữ từ {len(zones)} vùng chọn cố định.")
                return p
        roi, trange = _focus(p)
        if always is None:
            always = bool(p.settings.get("scan_always"))
        if roi is None:
            raise RuntimeError("Chưa chọn vùng tập trung quét. Vẽ một hoặc nhiều hộp lên chữ rồi bấm "
                               "“📌 Thêm vào vùng quét” (hoặc CLI: covers detect --roi x,y,w,h).")
    _say(log, "[4/5] Quét chữ Trung để che (OCR)...")
    found = covers.detect(p, interval=interval, scope="every" if scope == "roi" else scope, log=log,
                          roi=roi, trange=trange, full_scan=full_scan, always=bool(always), expand_px=exp)
    _say(log, f"→ {len(found)} vùng chữ. Xem/sửa bằng `nztv covers list` hoặc trong project.json.")
    return p


def add_cover(video: str, x: int, y: int, w: int, h: int, start: float = 0.0, end: float = 1e9,
              mode: str = "solid", color: str = "") -> Cover:
    p = Project.load_or_create(video)
    c = Cover(id=p.next_cover_id(), x=x, y=y, w=w, h=h, start=start, end=end, mode=mode, color=color, note="thủ công", fixed_box=True)
    p.covers.append(c)
    p.save()
    return c


def render_kwargs(s: dict) -> dict:
    return dict(out=s.get("out") or None, keep_original=s.get("keep_original", "duck"),
                sub_position=s.get("sub_position", "auto"), sub_box=s.get("sub_box", False), font=s.get("font", "Arial"),
                size_pct=s.get("size_pct", 4.6), encoder=s.get("encoder", "auto"), quality=s.get("quality", 20),
                preset=s.get("preset", "balanced"),
                with_covers=s.get("with_covers", True), with_subs=s.get("with_subs", True),
                with_voice=s.get("with_voice", True), engine=s.get("engine") or render.nzm_render.load_engine_pref())


def step_render(video: str, log: Log = None, verify: bool = False, **kw) -> Path:
    del verify
    sql_vault = kw.pop("sql_vault", None)
    p = Project.load(video)
    with_covers = kw.get("with_covers", True)
    with_subs = kw.get("with_subs", True)
    with_voice = kw.get("with_voice", True)
    parts = [lbl for on, lbl in ((with_covers, "xoá/che chữ"), (with_subs, "phụ đề Việt"), (with_voice, "giọng Việt")) if on]
    desc = " + ".join(parts) if parts else "giữ nguyên hình"
    _say(log, f"[5/5] Dựng video ({desc})...")
    out = render.render(p, log=log, **kw)
    eco = _sql2_eco()
    vault = eco.resolve_media_vault(sql_vault or p.settings.get("sql_vault")) if eco else None
    if eco and vault:
        try:
            eco.record_media_episode(
                vault,
                title=Path(video).stem,
                status="da_sub",
                source_file=str(video),
                video_file=str(out),
                script_text=subs.build_srt(p.segments),
                source_app="nZ TranslateVideo",
            )
        except Exception:
            pass
    _say(log, f"✓ Xong: {out}")
    return out


def step_preview(video: str, start: float, length: float = 10.0, log: Log = None, **kw) -> Path:
    """Dựng thử một đoạn ngắn để xem nhanh (file tạm trong thư mục dự án)."""
    p = Project.load(video)
    out = p.path("preview.mp4")
    kw = {**kw, "out": out, "preview_start": max(0.0, start), "preview_len": length}
    render.render(p, log=log, **kw)
    return out


def step_preview_erase(video: str, log: Log = None, **kw) -> Path:
    """Dựng thử NHANH phần xoá/che chữ trên CẢ VIDEO (bỏ phụ đề & giọng Việt, chất lượng nháp) để kiểm tra trước khi build."""
    p = Project.load(video)
    if not p.covers:
        raise RuntimeError("Chưa có vùng che/xoá chữ nào để xem thử.")
    out = p.path("preview_erase.mp4")
    q = max(26, int(kw.get("quality", 20)))
    _say(log, f"Dựng thử xoá chữ cả video ({len(p.covers)} vùng, chất lượng nháp CQ {q})...")
    render.render(
        p, out=out, keep_original="duck",
        encoder=kw.get("encoder", "auto"), quality=q, preset="fast",
        with_covers=True, with_subs=False, with_voice=False,
        engine=kw.get("engine") or render.nzm_render.load_engine_pref(), log=log,
    )
    _say(log, f"✓ Đã xong bản xem thử xoá chữ cả video: {out}")
    return out


# ---------------------------------------------------------------- chạy trọn gói
def run_prepare(video: str, settings: dict | None = None, log: Log = None) -> Project:
    """Bước 1–4 theo cấu hình (câu nguồn, dịch, giọng đọc, quét vùng che chữ); chưa dựng. Giao diện dừng ở đây cho người dùng kiểm tra."""
    s = {**DEFAULTS, **(settings or {})}
    with_covers = bool(s.get("with_covers", True))
    with_subs = bool(s.get("with_subs", True))
    with_voice = bool(s.get("with_voice", True))
    if not (with_covers or with_subs or with_voice):
        raise ValueError("Cần chọn ít nhất một mục: xoá/che chữ, phụ đề dịch hoặc đổi giọng.")
    need_text = with_subs or with_voice
    need_covers = with_covers and bool(s.get("detect_covers", True))
    proc.check()
    if need_text:
        if s["source"] == "ocr":
            step_ocr_source(video, s["ocr_interval"], log=log)
        else:
            step_transcribe(video, language=s["language"], log=log)
        proc.check()
        step_translate(video, context=s["context"] or None, use_scene=s["use_scene"],
                       style=s.get("style", translate.DEFAULT_STYLE), log=log, sql_vault=s.get("sql_vault"))
        proc.check()
    if with_voice:
        step_speak(video, s["voice"], s["tone"], s["speed"], s["auto_shorten"], log=log)
        proc.check()
    if need_covers:
        # Nếu bước 1 đã OCR ở chu kỳ mịn hơn (vd 0.2s vs 0.5s), dùng lại luôn chu kỳ đó để tận dụng cache OCR,
        # vừa nhanh hơn vừa tránh xóa/tách lại toàn bộ khung hình.
        cover_iv = min(s["cover_interval"], s["ocr_interval"]) if (need_text and s["source"] == "ocr") else s["cover_interval"]
        step_covers(video, interval=cover_iv, scope=s["cover_scope"], log=log,
                    full_scan=s.get("full_scan", False), expand_px=s.get("cover_expand"))
        proc.check()
    return Project.load_or_create(video)


def run_project(video: str, settings: dict | None = None, log: Log = None) -> Path:
    """Chạy đủ 5 bước theo cấu hình (dùng chung cho hàng đợi và `nztv run`; giao diện dừng giữa bước 4 và 5)."""
    s = {**DEFAULTS, **(settings or {})}
    run_prepare(video, s, log=log)
    return step_render(video, log=log, **render_kwargs(s))


def run_batch(videos: list[str], settings: dict | None = None, log: Log = None) -> list[tuple[str, str, str]]:
    """Xử lý lần lượt nhiều video; một video lỗi không làm dừng cả hàng đợi (trừ khi bấm Dừng).

    Trả [(video, 'ok'|'lỗi'|'dừng', kết quả/thông báo)].
    """
    results: list[tuple[str, str, str]] = []
    for i, v in enumerate(videos, 1):
        _say(log, f"\n##### Video {i}/{len(videos)}: {Path(v).name} #####")
        try:
            proj = Project.load_or_create(v)
            proj.settings = {**proj.settings, **(settings or {})}
            proj.save()
            out = run_project(v, proj.settings, log=log)
            results.append((v, "ok", str(out)))
        except proc.Cancelled:
            results.append((v, "dừng", "Đã dừng"))
            _say(log, "⏹ Đã dừng hàng đợi.")
            break
        except Exception as e:  # noqa: BLE001 - ghi lại rồi sang video kế tiếp
            results.append((v, "lỗi", str(e)))
            _say(log, f"✗ {Path(v).name}: {e}")
    ok = sum(1 for r in results if r[1] == "ok")
    _say(log, f"\nHàng đợi xong: {ok}/{len(videos)} video thành công.")
    return results


def export_srt(video: str, sql_vault: str | None = None) -> Path:
    p = Project.load(video)
    out = Path(video).with_suffix(".vi.srt")
    srt_txt = subs.build_srt(p.segments)
    out.write_text(srt_txt, encoding="utf-8")
    eco = _sql2_eco()
    vault = eco.resolve_media_vault(sql_vault or p.settings.get("sql_vault")) if eco else None
    if eco and vault:
        try:
            eco.record_media_episode(
                vault,
                title=Path(video).stem,
                status="da_sub",
                source_file=str(video),
                srt_file=str(out),
                script_text=srt_txt,
                source_app="nZ TranslateVideo",
            )
        except Exception:
            pass
    return out


def export_bilingual_srt(video: str) -> Path:
    """SRT song ngữ (Việt + Trung) để đối chiếu/chia sẻ."""
    p = Project.load(video)
    lines = []
    for i, s in enumerate([s for s in p.segments if not s.skip and s.vi.strip()], 1):
        lines.append(f"{i}\n{subs.srt_time(s.start)} --> {subs.srt_time(s.end)}\n{s.vi}\n{s.zh}\n")
    out = Path(video).with_suffix(".vi-zh.srt")
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def list_voices() -> list[tuple[str, str]]:
    """[(id, nhãn)] giọng của VN Speker."""
    py = env.python_with("vieneu") or env.shared_python() or env.require_python()
    vi = env.require_partner("vi_tts")
    # Gộp giọng ở mọi thư mục dữ liệu của VN Speker (giọng tùy chỉnh/clone có thể nằm ngoài <vi_tts>/data)
    code = ("import sys,json,os;sys.path.insert(0,sys.argv[1]);import tts_engine as t\n"
            "out={}\n"
            "for d in sys.argv[2:]:\n"
            "    try: t.set_data_dir(d)\n"
            "    except Exception: continue\n"
            "    for k,v in t.list_all_voices().items(): out.setdefault(k,v.get('label',k))\n"
            "print(json.dumps(out,ensure_ascii=False))")
    dirs = [str(d) for d in env.tts_data_dirs(vi)]
    if not dirs:
        raise RuntimeError("Không có thư mục dữ liệu VN Speker đọc được (liên kết `data` có thể bị Windows chặn, WinError 448). "
                           "Đặt biến NZTV_TTS_DATA trỏ tới thư mục chứa custom_voices.json (vd data\\vi_tts\\data trong thư mục nZ System).")
    r = subprocess.run([str(py), "-c", code, str(vi), *dirs], cwd=str(vi), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=dict(os.environ, PYTHONUTF8="1", DOCVIET_IN_VENV="1"),
                       creationflags=proc.NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError("Không lấy được danh sách giọng:\n" + r.stderr[-300:])
    return sorted(json.loads(r.stdout.strip().splitlines()[-1]).items())
