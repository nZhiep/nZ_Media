"""Lệnh nz-vision: install | status | start | stop | describe <ảnh> | ask <ảnh> "câu hỏi"."""
from __future__ import annotations

import argparse
import json
import sys

from nzvision import APP_NAME, APP_VERSION, client, server, setup


def main(argv=None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog="nz-vision", description=f"{APP_NAME} v{APP_VERSION} — Qwen3-VL-4B local")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("install", help="Tải engine llama.cpp + model Qwen3-VL-4B (~3 GB) vào shared/ai_models")
    sub.add_parser("status")
    sub.add_parser("start")
    sub.add_parser("stop", help="Tắt server, giải phóng VRAM")
    p_d = sub.add_parser("describe")
    p_d.add_argument("image")
    p_a = sub.add_parser("ask")
    p_a.add_argument("image")
    p_a.add_argument("prompt")
    a = ap.parse_args(argv)

    if a.cmd == "install":
        st = setup.install_all(progress=lambda m, p: print(f"[{int(p * 100):3d}%] {m}", flush=True))
        print(json.dumps(st, ensure_ascii=False, indent=2))
    elif a.cmd == "status":
        st = setup.status()
        st["server_port"] = server.running_port()
        print(json.dumps(st, ensure_ascii=False, indent=2))
    elif a.cmd == "start":
        print("Cổng:", server.ensure_server(status_cb=print))
    elif a.cmd == "stop":
        print("Đã tắt." if server.stop_server() else "Server không chạy.")
    elif a.cmd == "describe":
        print(json.dumps(client.describe_comic_page(a.image, status_cb=print), ensure_ascii=False, indent=2))
    elif a.cmd == "ask":
        print(client.chat_image(a.image, a.prompt, status_cb=print))
    else:
        ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
