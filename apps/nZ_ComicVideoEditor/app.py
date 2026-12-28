"""Điểm khởi chạy giao diện Desktop của nZ ComicVideoEditor (hỗ trợ bàn giao --handoff từ nZ VN Speker)."""
from __future__ import annotations

import sys

from nzcomic import handoff
from nzcomic.gui import launch_gui

if __name__ == "__main__":
    hdata = handoff.parse_handoff_from_argv(sys.argv[1:])
    arg_path = None
    if not hdata and len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        arg_path = sys.argv[1]
    raise SystemExit(launch_gui(initial_path=arg_path, handoff_data=hdata or None))
