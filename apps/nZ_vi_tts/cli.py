"""Doc Viet CLI (100% Local - Giong Bac, ho tro GPU CUDA + Batching / CPU int8 / Nano / fp32).
  py cli.py read bai.txt -o bai.mp3 --speed 1.15 --voice thien_minh_nhanh [--mode gpu_turbo] [--post nzm] [--play]
  py cli.py read - < bai.txt            (doc stdin)
  py cli.py say "Xin chao" --voice nam_tram_ma_mi --play
  py cli.py app                          (mo app web local)
  py cli.py voices                       (xem tat ca giong Bac local)
"""
import argparse, sys, os, time, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import deps
deps.reexec_venv()

import tts_engine
import nzm_post
from server import get_audio_batch, get_voices, resolve_voice, TONES, split_chunks
for _s in (sys.stdout, sys.stderr):
    try: _s.reconfigure(encoding="utf-8")
    except Exception: pass


def synth_text(text, voice, speed, tone="goc"):
    chunks = split_chunks(text)
    if not chunks:
        sys.exit("Khong co van ban de doc.")
    t0 = time.time()
    done = [0]

    def prog(n):
        done[0] += n
        print(f"\r  {done[0]}/{len(chunks)} doan ({tts_engine.get_mode()})", end="", file=sys.stderr, flush=True)

    parts = get_audio_batch(chunks, voice, tone=tone, speed=speed, on_progress=prog)
    print(f"\r  xong {len(chunks)} doan trong {time.time()-t0:.2f}s ({tts_engine.get_mode()})", file=sys.stderr)
    return b"".join(parts)


def main(argv=None) -> int:
    import json
    import shutil
    import subprocess

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("read", "say"):
        p = sub.add_parser(name)
        p.add_argument("src", help="duong dan file .txt/.md (hoac - cho stdin) / cau van ban")
        p.add_argument("-o", "--out")
        p.add_argument("--voice", default="mai_anh", help="ID giong Bac. Xem: cli.py voices")
        p.add_argument("--tone", default="goc", help="sac thai: " + ", ".join(TONES))
        p.add_argument("--speed", type=float, default=1.0, help="0.5-2.0 (mac dinh 1.0)")
        p.add_argument("--mode", default="", help="che do tang toc: " + ", ".join(tts_engine.ENGINE_MODES))
        p.add_argument("--workers", type=int, default=2)
        p.add_argument("--post", choices=list(nzm_post.MODES), default=None,
                       help="hau ky am thanh: classic = luong hien tai (Python) | nzm = luong moi (Rust: cat lang + EQ + nen + -16 LUFS). "
                            "Mac dinh: theo cai dat da luu (data/settings.json) hoac env NZ_TTS_POST")
        p.add_argument("--play", action="store_true", help="mo file mp3 bang trinh phat mac dinh")
        p.add_argument("--sql-vault", default=None, help="kho Media nZ SQL 2 (tra giong nhan vat & luu nguoc trang thai da_doc)")
        p.add_argument("--character", default=None, help="ten nhan vat de tu dong chon giong TTS tu bang thuat_ngu trong kho nZ SQL 2")
        p.add_argument("--project", default=None, help="thu muc du an *.nzmproject/ (dang ky giong doc)")
        p.add_argument("--segment-id", default=None, help="ID segment trong *.nzmproject/ khi dung read/say --project")

    p_proj = sub.add_parser("project", help="Tong hop giong doc cho cac segment ban trong *.nzmproject/")
    p_proj.add_argument("--project", required=True, help="thu muc du an *.nzmproject/")
    p_proj.add_argument("--voice", default="mai_anh", help="giong mac dinh neu nhan vat chua co voice_id")
    p_proj.add_argument("--tone", default="goc", help="sac thai: " + ", ".join(TONES))
    p_proj.add_argument("--speed", type=float, default=1.0, help="0.5-2.0")
    p_proj.add_argument("--force-all", action="store_true", help="tong hop lai tat ca segment thay vi chi segment ban")

    p_app = sub.add_parser("app")
    p_app.add_argument("--project", default=None, help="mo san goi du an *.nzmproject/")
    sub.add_parser("voices")
    a = ap.parse_args(argv)

    voices = get_voices()
    if a.cmd == "voices":
        for k, v in voices.items():
            print(f"{k:20s} - {v}")
        return 0

    if a.cmd == "app":
        import gui_qt
        hdata = {"project_path": a.project} if getattr(a, "project", None) else None
        return int(gui_qt.run_app(handoff_data=hdata))

    if a.cmd == "project":
        import nzm_project_bridge
        from nz_media_sdk.project import PROJECT_FILENAME, NzmProject

        pdir = Path(a.project)
        if pdir.name == PROJECT_FILENAME:
            pdir = pdir.parent
        proj = NzmProject.open(pdir)
        if a.force_all:
            with proj.lock():
                for seg in proj.segments:
                    seg.setdefault("hashes", {})["voice"] = ""
                proj.save()

        def _cli_synth(seg: dict, out_wav: Path) -> None:
            txt = str(seg.get("dst_text") or seg.get("src_text") or "").strip()
            spk = str(seg.get("speaker") or "").strip()
            ch = proj.characters.get(spk) if isinstance(proj.characters, dict) else None
            req_voice = str((ch or {}).get("voice_id") or a.voice or "mai_anh").strip()
            v_id = resolve_voice(req_voice) or resolve_voice("mai_anh") or "mai_anh"
            raw_bytes = synth_text(txt, v_id, float(a.speed), str(a.tone or "goc"))
            if raw_bytes[:4] == b"RIFF":
                out_wav.parent.mkdir(parents=True, exist_ok=True)
                out_wav.write_bytes(raw_bytes)
                return
            ffmpeg = shutil.which("ffmpeg")
            if ffmpeg:
                out_wav.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(prefix="nzm_cli_tts_") as td:
                    tmp_mp3 = Path(td) / "in.mp3"
                    tmp_wav = out_wav.with_name(out_wav.name + ".tmp.wav")
                    tmp_mp3.write_bytes(raw_bytes)
                    proc = subprocess.run(
                        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(tmp_mp3), str(tmp_wav)],
                        capture_output=True,
                        text=True,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    if proc.returncode == 0 and tmp_wav.is_file():
                        os.replace(tmp_wav, out_wav)
                        return
            out_wav.parent.mkdir(parents=True, exist_ok=True)
            out_wav.write_bytes(raw_bytes)

        res = nzm_project_bridge.synthesize_dirty_segments(pdir, synth_fn=_cli_synth)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if a.mode:
        tts_engine.set_mode(a.mode, warmup=False)
    if a.post:
        try:
            nzm_post.set_mode(a.post)
        except (RuntimeError, ValueError) as e:
            sys.exit(str(e))

    def _load_sql2_eco():
        try:
            import nz_handoff
            app_dir, _ = nz_handoff.locate_app("sql2ai")
            if app_dir and (app_dir / "nzsql2" / "ecosystem.py").is_file():
                s = str(app_dir)
                if s not in sys.path:
                    sys.path.insert(0, s)
            from nzsql2 import ecosystem
            return ecosystem
        except Exception:
            return None

    eco = _load_sql2_eco()
    vault = eco.resolve_media_vault(a.sql_vault) if eco else None
    if eco and vault and a.character and a.voice == "mai_anh":
        try:
            ginfo = eco.load_media_glossary(vault)
            voices_map = ginfo.get("voices") or {}
            mapped = voices_map.get(a.character) or voices_map.get(a.character.lower())
            if mapped and resolve_voice(mapped):
                a.voice = mapped
                print(f"  giong tu nZ SQL 2 ({a.character}): {mapped}", file=sys.stderr)
        except Exception:
            pass

    voice = resolve_voice(a.voice)
    if not voice:
        sys.exit(f"Giong khong hop le: {a.voice}. Chay 'cli.py voices' de xem danh sach giong Bac.")
    if not 0.5 <= a.speed <= 2.0:
        sys.exit("--speed phai trong khoang 0.5-2.0")
    if a.cmd == "say":
        text = a.src
    elif a.src == "-":
        text = sys.stdin.buffer.read().decode("utf-8")
    else:
        text = Path(a.src).read_text(encoding="utf-8")
    if a.tone not in TONES:
        sys.exit(f"--tone khong hop le. Dung: {', '.join(TONES)}")

    print(f"  hau ky: {nzm_post.get_mode()}" + (f" ({nzm_post.find_nzm()})" if nzm_post.active() else ""), file=sys.stderr)
    data = synth_text(text, voice, a.speed, a.tone)
    out = Path(a.out) if a.out else Path(tempfile.gettempdir()) / f"docviet_{int(time.time())}.mp3"
    out.write_bytes(data)
    if getattr(a, "project", None):
        import nzm_project_bridge  # noqa: F401
        from nz_media_sdk.project import PROJECT_FILENAME, NzmProject

        pdir = Path(a.project)
        if pdir.name == PROJECT_FILENAME:
            pdir = pdir.parent
        proj = NzmProject.open(pdir) if (pdir / PROJECT_FILENAME).is_file() else NzmProject.create(pdir)
        with proj.lock():
            proj.ensure_layout()
            dst_voice = proj.project_dir / "voices" / out.name
            shutil.copy2(out, dst_voice)
            rel_voice = f"voices/{out.name}"
            if getattr(a, "segment_id", None):
                seg = proj._find_segment(a.segment_id)
                seg["voice_file"] = rel_voice
                proj.mark_step_clean("voice", segment_id=a.segment_id)
            else:
                proj.artifacts["vocals_wav"] = rel_voice
                proj.mark_step_clean("audio_mix")
            proj.save()
    if eco and vault:
        try:
            ep_title = out.stem if a.cmd == "say" and a.out else (Path(a.src).stem if a.cmd == "read" and a.src != "-" else (a.character or out.stem))
            eco.record_media_episode(
                vault,
                title=ep_title,
                status="da_doc",
                audio_file=str(out.resolve()),
                script_text=text,
                source_app="nZ VN Speker",
            )
        except Exception:
            pass
    print(out.resolve())
    if a.play:
        os.startfile(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
