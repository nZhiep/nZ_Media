#!/usr/bin/env python3
"""Công cụ đo kiểm WER/CER/RTF giữa các mô hình ASR qua `dist/nzm.exe transcribe` (NZM 0.4 — V0).

Cách dùng:
    python tools/bench_asr_wer.py --self-test [--out-json report.json] [--out-md report.md]
    python tools/bench_asr_wer.py --manifest clips.json --models small-q5,large-v3-turbo-q5 \
        [--lang vi] [--hotwords "Lâm Phong,Huyền Thiên"] [--out-json report.json] [--out-md report.md]

Định dạng manifest JSON (mảng object hoặc {"clips": [...]}):
    [
        {"clip_id": "c1", "audio": "path/to/clip1.wav", "reference": "Xin chào Việt Nam.", "audio_s": 3.2}
    ]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

# Đảm bảo UTF-8 trên Windows stdout/stderr để không lỗi tiếng Việt.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

_TOOLS_DIR = Path(__file__).resolve().parent
_MEDIA_ROOT = _TOOLS_DIR.parent
_SHARED_CODE_DIR = _MEDIA_ROOT / "shared_code"
if _SHARED_CODE_DIR.is_dir() and str(_SHARED_CODE_DIR) not in sys.path:
    sys.path.insert(0, str(_SHARED_CODE_DIR))

from nz_media_sdk.vietnamese_ai import compare_asr_models  # noqa: E402

DEFAULT_NZM_EXE = Path(os.environ.get("NZM_EXE") or (_MEDIA_ROOT / "dist" / "nzm.exe"))
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _format_markdown(summary: dict[str, Any], *, title: str = "Báo cáo so sánh ASR WER/CER/RTF") -> str:
    lines = [
        f"# {title}",
        "",
        "| Mô hình | Số mẫu | Mean WER | Mean CER | Mean RTF |",
        "|---|---:|---:|---:|---:|",
    ]
    for model, info in sorted(summary.items(), key=lambda kv: kv[1].get("mean_wer", 1.0)):
        rtf_val = info.get("mean_rtf")
        rtf_str = f"{rtf_val:.3f}" if isinstance(rtf_val, (int, float)) else "N/A"
        lines.append(
            f"| `{model}` | {info['count']} | {info['mean_wer'] * 100:.2f}% | "
            f"{info['mean_cer'] * 100:.2f}% | {rtf_str} |"
        )
    lines.append("")
    return "\n".join(lines)


def _load_manifest(manifest_path: Path) -> list[dict[str, Any]]:
    raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    clips = raw.get("clips") if isinstance(raw, dict) else raw
    if not isinstance(clips, list):
        raise ValueError("Manifest phải là mảng JSON hoặc object có khóa 'clips'.")
    out: list[dict[str, Any]] = []
    base = manifest_path.parent
    for idx, item in enumerate(clips):
        if not isinstance(item, dict):
            raise ValueError(f"clips[{idx}] phải là JSON object.")
        audio_raw = str(item.get("audio") or item.get("path") or "").strip()
        if not audio_raw:
            raise ValueError(f"clips[{idx}] thiếu trường 'audio'.")
        ap = Path(audio_raw)
        if not ap.is_absolute():
            ap = (base / ap).resolve()
        out.append(
            {
                "clip_id": str(item.get("clip_id") or item.get("id") or f"clip_{idx}"),
                "audio": str(ap),
                "reference": str(item.get("reference") or item.get("text") or ""),
                "audio_s": float(item.get("audio_s", 0.0) or 0.0),
            }
        )
    return out


def _run_nzm_transcribe(
    nzm_exe: Path,
    audio_path: str,
    model: str,
    lang: str,
    hotwords: str,
) -> tuple[str, float, float]:
    cmd = [
        str(nzm_exe),
        "transcribe",
        audio_path,
        "--model",
        model,
        "--lang",
        lang,
        "--json",
    ]
    if hotwords:
        cmd.extend(["--hotwords", hotwords])

    t0 = time.perf_counter()
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        creationflags=_NO_WINDOW,
    )
    elapsed_s = time.perf_counter() - t0
    if proc.returncode != 0:
        raise RuntimeError(
            f"nzm transcribe thất bại ({model}, {audio_path}): "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )
    raw = (proc.stdout or "").strip()
    payload = json.loads(raw) if raw else {}
    segs = payload.get("segments") or []
    if segs:
        text = " ".join(str(s.get("text", "")).strip() for s in segs if str(s.get("text", "")).strip()).strip()
        audio_s = float(payload.get("duration") or max((float(s.get("end", 0.0)) for s in segs), default=0.0))
    else:
        text = str(payload.get("text", "")).strip()
        audio_s = float(payload.get("duration") or 0.0)
    return text, audio_s, elapsed_s


def _run_self_test() -> dict[str, Any]:
    records = [
        {
            "clip_id": "syn_1",
            "reference": "Xin chào, tôi là Lâm Phong đến từ Hà Nội!",
            "model": "small-q5",
            "hypothesis": "Xin chào tôi là Lam Phong đến từ Hà nội",
            "audio_s": 3.0,
            "elapsed_s": 0.45,
        },
        {
            "clip_id": "syn_2",
            "reference": "Hệ thống nZ Media hỗ trợ phụ đề tiếng Việt rất tốt.",
            "model": "small-q5",
            "hypothesis": "Hệ thống nZ Media hỗ trợ phụ đề tiếng việt tốt",
            "audio_s": 4.0,
            "elapsed_s": 0.60,
        },
        {
            "clip_id": "syn_1",
            "reference": "Xin chào, tôi là Lâm Phong đến từ Hà Nội!",
            "model": "large-v3-turbo-q5",
            "hypothesis": "Xin chào, tôi là Lâm Phong đến từ Hà Nội.",
            "audio_s": 3.0,
            "elapsed_s": 0.90,
        },
        {
            "clip_id": "syn_2",
            "reference": "Hệ thống nZ Media hỗ trợ phụ đề tiếng Việt rất tốt.",
            "model": "large-v3-turbo-q5",
            "hypothesis": "Hệ thống nZ Media hỗ trợ phụ đề tiếng Việt rất tốt.",
            "audio_s": 4.0,
            "elapsed_s": 1.15,
        },
    ]
    return compare_asr_models(records)


def _write_outputs(
    payload: dict[str, Any],
    md_text: str,
    out_json: str,
    out_md: str,
) -> None:
    if out_json:
        p = Path(out_json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if out_md:
        p = Path(out_md)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(md_text, encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Đo kiểm WER/CER/RTF cho mô hình ASR qua nzm.exe")
    p.add_argument("--manifest", default="", help="Đường dẫn file manifest JSON")
    p.add_argument(
        "--models",
        default="small-q5,large-v3-turbo-q5",
        help="Danh sách mô hình phân tách bởi dấu phẩy",
    )
    p.add_argument("--lang", default="vi", help="Mã ngôn ngữ ASR (mặc định: vi)")
    p.add_argument("--hotwords", default="", help="Chuỗi từ khóa ưu tiên --hotwords")
    p.add_argument("--nzm-exe", default=str(DEFAULT_NZM_EXE), help="Đường dẫn tới nzm.exe")
    p.add_argument("--out-json", default="", help="Đường dẫn xuất báo cáo JSON")
    p.add_argument("--out-md", default="", help="Đường dẫn xuất bảng Markdown")
    p.add_argument("--self-test", action="store_true", help="Chạy kiểm thử tổng hợp offline")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.self_test:
        summary = _run_self_test()
        md = _format_markdown(summary, title="Self-test so sánh ASR WER/CER/RTF")
        payload = {"ok": True, "self_test": True, "models": summary}
        _write_outputs(payload, md, args.out_json, args.out_md)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if not args.manifest:
        print("LỖI: Cần truyền --manifest <clips.json> hoặc --self-test.", file=sys.stderr)
        return 2

    manifest_path = Path(args.manifest)
    if not manifest_path.is_file():
        print(f"LỖI: Không tìm thấy manifest: {manifest_path}", file=sys.stderr)
        return 1

    nzm_exe = Path(args.nzm_exe)
    if not nzm_exe.is_file():
        print(f"LỖI: Không tìm thấy nzm.exe: {nzm_exe}", file=sys.stderr)
        return 1

    models = [m.strip() for m in str(args.models).split(",") if m.strip()]
    if not models:
        print("LỖI: Danh sách --models rỗng.", file=sys.stderr)
        return 2

    clips = _load_manifest(manifest_path)
    records: list[dict[str, Any]] = []
    for model in models:
        for clip in clips:
            hyp, detected_s, elapsed_s = _run_nzm_transcribe(
                nzm_exe, clip["audio"], model, args.lang, args.hotwords
            )
            audio_s = clip["audio_s"] if clip["audio_s"] > 0.0 else detected_s
            records.append(
                {
                    "clip_id": clip["clip_id"],
                    "reference": clip["reference"],
                    "model": model,
                    "hypothesis": hyp,
                    "audio_s": audio_s,
                    "elapsed_s": elapsed_s,
                }
            )

    summary = compare_asr_models(records)
    md = _format_markdown(summary)
    payload = {
        "ok": True,
        "self_test": False,
        "clip_count": len(clips),
        "models": summary,
    }
    _write_outputs(payload, md, args.out_json, args.out_md)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
