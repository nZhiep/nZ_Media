"""Dựng video cuối: che chữ Trung (drawbox/blur) → gắn phụ đề Việt (ass) → trộn giọng đọc Việt với âm thanh gốc."""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from . import logo, media, nzm_render, proc, stems, sublayout, subs, tts
from .project import Cover, Project

Log = Optional[Callable[[str], None]]


def _even(v: int) -> int:
    return v - (v % 2)


def clamp_cover(c: Cover, W: int, H: int) -> tuple[int, int, int, int]:
    x, y = max(0, min(c.x, W - 2)), max(0, min(c.y, H - 2))
    w, h = max(2, min(c.w, W - x)), max(2, min(c.h, H - y))
    return _even(x), _even(y), max(2, _even(w)), max(2, _even(h))


# Font dự phòng (đủ dấu tiếng Việt) luôn kèm theo font người dùng chọn
FALLBACK_FONTS = ("Arial", "Segoe UI")
_FONT_EXT = {".ttf", ".otf", ".ttc"}
_REG_SUFFIX = (" (TrueType)", " (OpenType)", " (All res)")


def pick_font_files(entries: list[tuple[str, str]], families: list[str]) -> list[str]:
    """Từ danh sách (tên hiển thị trong Windows, đường dẫn file) chọn các file của những họ font cần dùng
    (gồm cả bản đậm/nghiêng: "Arial Bold" thuộc họ "Arial"). Chỉ lấy .ttf/.otf/.ttc — bỏ font bitmap .fon
    mà libass không đọc được (nguồn của cảnh báo "Error getting metadata for embedded font 'vgasyst.fon'")."""
    want = [f.strip().lower() for f in families if f and f.strip()]
    out: list[str] = []
    for name, file in entries:
        n = name
        for suf in _REG_SUFFIX:
            if n.endswith(suf):
                n = n[: -len(suf)]
        n = n.strip().lower()
        if Path(file).suffix.lower() in _FONT_EXT and any(n == w or n.startswith(w + " ") for w in want):
            out.append(file)
    return out


def _installed_fonts() -> list[tuple[str, str]]:
    """Font đã cài trên Windows (hệ thống + riêng người dùng), đọc từ registry."""
    import os

    try:
        import winreg
    except ImportError:
        return []
    res: list[tuple[str, str]] = []
    sys_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    user_dir = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts"
    for hive, base in ((winreg.HKEY_LOCAL_MACHINE, sys_dir), (winreg.HKEY_CURRENT_USER, user_dir)):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as k:
                i = 0
                while True:
                    try:
                        name, val, _ = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    i += 1
                    p = Path(str(val))
                    res.append((name, str(p if p.is_absolute() else base / p)))
        except OSError:
            continue
    return res


def prepare_fonts(project: Project, font: str, installed: list[tuple[str, str]] | None = None) -> str | None:
    """Gom đúng các file font cần dùng vào <dự án>/fonts và trả tên thư mục (tương đối, ffmpeg chạy ở thư mục dự án).
    Nhanh hơn quét cả C:\\Windows\\Fonts và hết cảnh báo .fon. Không gom được thì trả None (dùng thư mục font hệ thống)."""
    import shutil

    files = pick_font_files(installed if installed is not None else _installed_fonts(), [font, *FALLBACK_FONTS])
    if not files:
        return None
    d = project.path("fonts", ".keep").parent
    try:
        for f in files:
            src = Path(f)
            dst = d / src.name
            if src.is_file() and (not dst.exists() or dst.stat().st_size != src.stat().st_size):
                shutil.copy2(src, dst)
    except OSError:
        return None
    return "fonts" if any(p.suffix.lower() in _FONT_EXT for p in d.iterdir()) else None


def _en(c: Cover) -> str:
    end = 999999 if c.end >= 1e8 else c.end
    return f"enable='between(t,{c.start},{end})'"


def _en_spans(spans: list[tuple[float, float]]) -> str:
    expr = "+".join(
        f"between(t,{s},{999999 if e >= 1e8 else e})"
        for s, e in spans
    )
    return f"enable='{expr}'"


def _coalesce_blur_covers(covers_list: list[Cover], W: int, H: int) -> list[tuple[int, int, int, int, list[tuple[float, float]]]]:
    """Gom các vùng `blur`/`erase` không chồng thời gian và có hộp gần trùng nhau thành 1 mắt lọc dùng chung `enable='between(...)+...'`.

    Giảm hàng chục nhánh `split -> crop -> boxblur -> overlay` nối tiếp về vài nhánh duy nhất, đồng thời gắn `enable`
    ngay trên `boxblur` để FFmpeg bỏ qua hoàn toàn phép làm mờ ở các khung hình không nằm trong khoảng thời gian che.
    """
    groups: list[list] = []
    for c in sorted(covers_list, key=lambda item: (item.start, item.end)):
        x, y, w, h = clamp_cover(c, W, H)
        placed = False
        for g in groups:
            gx, gy, gw, gh, spans = g
            last_end = spans[-1][1]
            # Không gộp nếu chồng thời gian; chỉ gộp khi cùng dải dọc & độ rộng gần nhau để không làm mờ lố ra ngoài.
            if c.start < last_end - 1e-4:
                continue
            if abs(y - gy) <= 28 and abs((y + h) - (gy + gh)) <= 28 and abs(x - gx) <= 56 and abs((x + w) - (gx + gw)) <= 56:
                nx0, ny0 = min(gx, x), min(gy, y)
                nx1, ny1 = max(gx + gw, x + w), max(gy + gh, y + h)
                g[0], g[1], g[2], g[3] = _even(nx0), _even(ny0), max(2, _even(nx1 - nx0)), max(2, _even(ny1 - ny0))
                spans.append((c.start, c.end))
                placed = True
                break
        if not placed:
            groups.append([x, y, w, h, [(c.start, c.end)]])
    return [(g[0], g[1], g[2], g[3], g[4]) for g in groups]


def _logo_step(project: Project, c: Cover, cur: str, nxt: str, idx: int, W: int, H: int) -> str:
    """Dán huy hiệu logo kênh lên vùng `c` (luồng FFmpeg: vị trí cố định = hộp hiện tại của vùng).

    Vật chuyển động (`c.path`) chỉ chạy đúng theo đường đi ở luồng nzm; ở đây dùng hộp tĩnh `x,y,w,h` của vùng."""
    badge = logo.make_badge(project, c)
    if badge is None:  # không có logo -> tô ô màu để vẫn che được
        color = (c.color or "#000000").lstrip("#")
        x, y, w, h = clamp_cover(c, W, H)
        return f"[{cur}]drawbox=x={x}:y={y}:w={w}:h={h}:color=0x{color}@1:t=fill:{_en(c)}[{nxt}]"
    bw, bh = logo.badge_size(c)
    x = int(round(c.x - (bw - c.w) / 2))
    y = int(round(c.y - (bh - c.h) / 2))
    fn = str(badge.resolve()).replace("\\", "/").replace(":", "\\:")
    return f"movie='{fn}',format=rgba[lg{idx}];[{cur}][lg{idx}]overlay={x}:{y}:format=auto:{_en(c)}[{nxt}]"


def video_filter(
    project: Project,
    ass_name: str | None,
    fontsdir: str | None = None,
    *,
    ass_solid: bool = False,
    coalesce_blur: bool = False,
    with_covers: bool = True,
) -> str:
    """Chuỗi filter_complex cho đường hình ([vout]). Hàm thuần để kiểm thử.

    Khi `ass_solid=True`, các vùng `solid` đã được vẽ bằng vector `\\p1` bên trong `ass_name` nên bỏ hẳn `drawbox`.
    Khi `coalesce_blur=True`, các vùng `blur`/`erase` cùng dải được gộp chung và bật cờ `enable` trên cả `boxblur`.
    Khi `with_covers=False`, bỏ qua toàn bộ vùng che/xoá chữ và logo.
    """
    W, H = project.width, project.height
    parts: list[str] = []
    cur = "0:v"
    step_idx = 0
    padded = project.padded_covers() if with_covers else []

    if coalesce_blur:
        blur_batch = [c for c in padded if c.mode in ("blur", "erase")]
        other_covers = [c for c in padded if c.mode not in ("blur", "erase") and not (ass_solid and c.mode == "solid")]
        for c in other_covers:
            x, y, w, h = clamp_cover(c, W, H)
            step_idx += 1
            nxt = f"v{step_idx}"
            if c.mode == "logo":
                parts.append(_logo_step(project, c, cur, nxt, step_idx, W, H))
            elif c.mode == "delogo":
                dx, dy = max(1, x), max(1, y)
                dw, dh = min(w, W - dx - 1), min(h, H - dy - 1)
                parts.append(f"[{cur}]delogo=x={dx}:y={dy}:w={max(2, dw)}:h={max(2, dh)}:{_en(c)}[{nxt}]")
            else:
                color = (c.color or "#000000").lstrip("#")
                parts.append(f"[{cur}]drawbox=x={x}:y={y}:w={w}:h={h}:color=0x{color}@1:t=fill:{_en(c)}[{nxt}]")
            cur = nxt
        for x, y, w, h, spans in _coalesce_blur_covers(blur_batch, W, H):
            step_idx += 1
            nxt = f"v{step_idx}"
            en = _en_spans(spans)
            parts.append(
                f"[{cur}]split[a{step_idx}][b{step_idx}];"
                f"[b{step_idx}]crop={w}:{h}:{x}:{y},boxblur=luma_radius=min(w\\,h)/6:luma_power=3:{en}[c{step_idx}];"
                f"[a{step_idx}][c{step_idx}]overlay={x}:{y}:{en}[{nxt}]"
            )
            cur = nxt
    else:
        for c in padded:
            if ass_solid and c.mode == "solid":
                continue
            x, y, w, h = clamp_cover(c, W, H)
            step_idx += 1
            nxt = f"v{step_idx}"
            if c.mode == "logo":
                parts.append(_logo_step(project, c, cur, nxt, step_idx, W, H))
            elif c.mode == "delogo":
                # delogo nội suy từ viền xung quanh (gần với vá nền); yêu cầu hộp nằm trọn trong khung, cách mép ≥1px
                dx, dy = max(1, x), max(1, y)
                dw, dh = min(w, W - dx - 1), min(h, H - dy - 1)
                parts.append(f"[{cur}]delogo=x={dx}:y={dy}:w={max(2, dw)}:h={max(2, dh)}:{_en(c)}[{nxt}]")
            elif c.mode in ("blur", "erase"):
                parts.append(
                    f"[{cur}]split[a{step_idx}][b{step_idx}];[b{step_idx}]crop={w}:{h}:{x}:{y},boxblur=luma_radius=min(w\\,h)/6:luma_power=3[c{step_idx}];"
                    f"[a{step_idx}][c{step_idx}]overlay={x}:{y}:{_en(c)}[{nxt}]"
                )
            else:
                color = (c.color or "#000000").lstrip("#")
                parts.append(f"[{cur}]drawbox=x={x}:y={y}:w={w}:h={h}:color=0x{color}@1:t=fill:{_en(c)}[{nxt}]")
            cur = nxt

    if ass_name:
        fd = f":fontsdir='{fontsdir}'" if fontsdir else ""
        parts.append(f"[{cur}]ass={ass_name}{fd}[vout]")
    else:
        parts.append(f"[{cur}]null[vout]")
    return ";".join(parts)


def audio_filter(has_orig_audio: bool, keep_original: str, has_voice: bool = True) -> str:
    """Đường âm thanh ([aout]).

    keep_original: none | duck | low | music.
    Input 0 = video gốc. Có giọng Việt: input 1 = giọng Việt; với 'music', input cuối (2 hoặc 1) = nhạc đã bỏ giọng gốc.
    """
    if keep_original == "music":
        if not has_voice:
            return "[1:a]anull[aout]"  # chỉ còn nhạc nền
        return ("[1:a]asplit=2[k][m];[2:a][k]sidechaincompress=threshold=0.03:ratio=3:attack=20:release=400[d];"
                "[d][m]amix=inputs=2:duration=first:normalize=0[aout]")
    if not has_orig_audio or keep_original == "none":
        return "[1:a]anull[aout]"
    if keep_original == "low":
        return "[0:a]volume=0.15[bg];[bg][1:a]amix=inputs=2:duration=first:normalize=0[aout]"
    return ("[1:a]asplit=2[k][m];[0:a][k]sidechaincompress=threshold=0.015:ratio=14:attack=15:release=350[d];"
            "[d][m]amix=inputs=2:duration=first:normalize=0[aout]")


def filter_args(graph: str, script_name: str, limit: int = 20000) -> list[str]:
    """Truyền filtergraph: inline nếu ngắn (chạy mọi bản ffmpeg); dài thì đọc từ file (ffmpeg>=7 dùng -/filter_complex)."""
    if len(graph) <= limit:
        return ["-filter_complex", graph]
    return ["-/filter_complex", script_name]


def encoder_args(encoder: str, quality: int, preset: str = "balanced") -> list[str]:
    p = (preset or "balanced").lower()
    if encoder.endswith("_nvenc"):
        nv_p = {"fast": "p3", "balanced": "p4", "quality": "p5"}.get(p, "p4")
        return ["-c:v", encoder, "-preset", nv_p, "-rc", "vbr", "-cq", str(quality), "-b:v", "0"]
    x264_p = {"fast": "veryfast", "balanced": "faster", "quality": "medium"}.get(p, "faster")
    return ["-c:v", encoder, "-preset", x264_p, "-crf", str(quality)]


def resolve_output(video: str, out) -> Path:
    """Đường dẫn file xuất: trống → `<video>_vi.mp4`; chỉ là tên (vd "test") → đặt cạnh video; thiếu đuôi → thêm .mp4;
    trỏ vào thư mục → `<thư mục>/<tên video>_vi.mp4` (trước đây tên không đuôi làm ffmpeg báo "Unable to choose an output format")."""
    v = Path(video)
    default = v.with_name(v.stem + "_vi.mp4")
    out = str(out or "").strip().strip('"')
    if not out:
        return default
    o = Path(out)
    if not o.is_absolute():
        o = v.parent / o
    if o.is_dir():
        return o / default.name
    if o.suffix.lower() not in (".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"):
        o = o.with_name(o.name + ".mp4")
    return o


def render(project: Project, out: str | Path | None = None, keep_original: str = "duck", sub_position: str = "auto",
           sub_box: bool = False, font: str = "Arial", size_pct: float = 4.6, encoder: str = "auto",
           quality: int = 20, with_voice: bool = True, with_subs: bool = True, with_covers: bool = True,
           log: Log = None, preview_start: float | None = None,
           preview_len: float = 10.0, engine: str | None = None, preset: str = "balanced") -> Path:
    out = resolve_output(project.video, out)
    voice = None
    music = None
    if keep_original == "music":
        if project.has_audio:
            music = stems.extract_music(project, log=log)
        else:
            keep_original = "none"
    if with_voice:
        voice = tts.mix_voice_track(project, log=log)

    # Đường tắt siêu tốc (-c:v copy): khi CHỈ đổi giọng (không xoá chữ, không phụ đề, không xem thử)
    # → giữ 100% chất lượng video gốc (0% suy hao) và xuất xong trong < 1 giây!
    has_video_edits = (with_covers and bool(project.covers)) or with_subs
    if not has_video_edits and preview_start is None:
        cmd = [media.find_ffmpeg(), "-y", "-hide_banner", "-i", project.video]
        if voice:
            cmd += ["-i", str(voice)]
        if music:
            cmd += ["-i", str(music)]
        has_new_audio = bool(voice or music)
        if has_new_audio:
            agraph = audio_filter(project.has_audio, keep_original, has_voice=bool(voice))
            cmd += ["-filter_complex", agraph, "-map", "0:v:0", "-c:v", "copy", "-map", "[aout]", "-c:a", "aac", "-b:a", "192k"]
        else:
            cmd += ["-map", "0:v:0", "-c:v", "copy"] + (["-map", "0:a?", "-c:a", "copy"] if project.has_audio else [])
        cmd += ["-movflags", "+faststart", str(out.resolve())]
        if log:
            log("Sao chép nguyên luồng hình gốc (-c:v copy, giữ 100% chất lượng)...")
        rc = media.run(cmd, cwd=str(project.dir), log=log)
        if rc != 0 or not out.is_file():
            raise RuntimeError("ffmpeg ghép âm thanh (-c:v copy) thất bại (xem log ở trên).")
        return out

    effective_sub_pos = "bottom" if (not with_covers and sub_position == "auto") else sub_position
    placement = sublayout.resolve(project, effective_sub_pos, sublayout.manual_from_settings(project.settings))
    pos = placement.mode
    solid_covers = [c for c in project.padded_covers() if c.mode == "solid"] if with_covers else []
    ass_name: str | None = None
    if with_subs or solid_covers:
        ass_path = project.path("subs.ass")
        ass_path.write_text(
            subs.build_ass(
                project,
                font=font,
                size_pct=size_pct,
                box=sub_box or pos == "cover",
                position=pos,
                ass_covers=solid_covers or None,
                placement=placement,
                include_subs=with_subs,
            ),
            encoding="utf-8-sig",
        )
        ass_name = ass_path.name
    srt_path: Path | None = None
    if with_subs:
        srt_path = project.path("subs.srt")
        srt_path.write_text(subs.build_srt(project.segments), encoding="utf-8")

    # Luồng nzm (tùy chọn): dựng cả video + phụ đề + ducking trên GPU một lượt.
    # Ngoài phạm vi (có vùng che chữ, xem thử, codec khác...) hoặc lỗi giữa chừng thì tự lùi sang FFmpeg.
    if (engine or nzm_render.load_engine_pref()) == "nzm":
        probe_info = None
        try:
            probe_info = media.probe(project.video)
        except Exception:
            pass
        ok, why = nzm_render.can_use(
            project,
            out,
            encoder=encoder,
            preview_start=preview_start,
            probe_info=probe_info,
        )
        if not ok:
            if log:
                log(f"Dùng luồng hiện tại (FFmpeg) thay vì nzm: {why}.")
        else:
            try:
                source_kbps = int((probe_info or {}).get("video_bitrate_kbps") or 0)
                info = nzm_render.render(
                    project,
                    out,
                    srt_path=srt_path,
                    voice=voice,
                    music=music,
                    keep_original=keep_original,
                    font=font,
                    size_pct=size_pct,
                    sub_box=sub_box or pos == "cover",
                    sub_position=pos,
                    quality=quality,
                    log=log,
                    placement=placement,
                    with_covers=with_covers,
                    source_kbps=source_kbps,
                    preview_start=preview_start,
                    preview_len=preview_len,
                )
                if log:
                    for note in info["notes"]:
                        log(f"Lưu ý: {note}")
                    log(f"Dựng bằng {info['encoder']} trong {info['seconds']}s.")
                return out
            except proc.Cancelled:
                raise
            except Exception as exc:  # noqa: BLE001
                if log:
                    log(f"nzm lỗi ({exc}) — dựng lại bằng luồng hiện tại (FFmpeg).")
                out.unlink(missing_ok=True)

    fontsdir = None
    if ass_name and _is_windows():
        fontsdir = prepare_fonts(project, font) or "C\\:/Windows/Fonts"
    parts = [video_filter(project, ass_name, fontsdir=fontsdir, ass_solid=bool(solid_covers),
                          coalesce_blur=True, with_covers=with_covers)]
    cmd = [media.find_ffmpeg(), "-y", "-hide_banner", "-i", project.video]
    if voice:
        cmd += ["-i", str(voice)]
    if music:
        cmd += ["-i", str(music)]
    if voice or music:
        parts.append(audio_filter(project.has_audio, keep_original, has_voice=bool(voice)))
    graph = ";".join(parts)
    script = project.path("filter.txt")
    script.write_text(graph, encoding="utf-8")  # bản lưu để người dùng xem/gỡ lỗi
    enc = media.pick_encoder(encoder)
    cmd += filter_args(graph, script.name) + ["-map", "[vout]"]
    has_new_audio = bool(voice or music)
    cmd += ["-map", "[aout]"] if has_new_audio else (["-map", "0:a?", "-c:a", "copy"] if project.has_audio else [])
    cmd += encoder_args(enc, quality, preset=preset) + ["-pix_fmt", "yuv420p"]
    if has_new_audio:
        cmd += ["-c:a", "aac", "-b:a", "192k"]
    if preview_start is not None:  # xem thử: cắt ở ĐẦU RA nên mốc thời gian của bộ lọc (che chữ, phụ đề) vẫn đúng
        cmd += ["-ss", f"{preview_start:.2f}", "-t", f"{preview_len:.2f}"]
    cmd += ["-movflags", "+faststart", str(out.resolve())]
    if log:
        log(f"Dựng video bằng {enc}...")
    rc = media.run(cmd, cwd=str(project.dir), log=log)
    if rc != 0 or not out.is_file():
        raise RuntimeError("ffmpeg dựng video thất bại (xem log ở trên).")
    return out


def _is_windows() -> bool:
    import os

    return os.name == "nt"
