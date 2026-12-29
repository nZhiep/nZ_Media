"""Điểm khởi chạy giao diện Desktop của nZ ComicVideoEditor (hỗ trợ bàn giao --handoff từ nZ VN Speker)."""
from __future__ import annotations

from pathlib import Path
import sys

from nzcomic import handoff
from nzcomic.gui import launch_gui

if __name__ == "__main__":
    hdata = handoff.parse_handoff_from_argv(sys.argv[1:])
    nzm_proj = hdata.get("project_path") if isinstance(hdata, dict) else None
    arg_path = None
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        cand = sys.argv[1]
        if cand.endswith(".nzmproject") or (Path(cand).is_dir() and (Path(cand) / "project.json").is_file()):
            nzm_proj = cand
        elif not hdata:
            arg_path = cand
    raise SystemExit(launch_gui(initial_path=arg_path, handoff_data=hdata or None, nzm_project=nzm_proj))
