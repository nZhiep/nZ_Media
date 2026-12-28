"""CLI trung tâm cho nZ Media System: gui | status | doctor | launch <id> | shims."""
from __future__ import annotations

import argparse
import json
import sys

from . import APP_NAME, APP_VERSION, DEFAULT_PORT, ai_hub, catalog, gui, launcher, paths, runtime


def _utf8_stdio() -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    _utf8_stdio()
    ap = argparse.ArgumentParser(prog="nzm-sys", description=f"{APP_NAME} v{APP_VERSION} — Trung tâm quản lý Media & AI")
    sub = ap.add_subparsers(dest="cmd")

    pg = sub.add_parser("gui", help="Mở giao diện Desktop nZ Media")
    pg.add_argument("--port", type=int, default=DEFAULT_PORT)
    pg.add_argument("--browser", action="store_true")
    pg.add_argument("--selftest", action="store_true")

    ps = sub.add_parser("status", help="Xem trạng thái phần cứng, models và các app")
    ps.add_argument("--json", action="store_true")

    pd = sub.add_parser("doctor", help="Kiểm tra sức khỏe toàn hệ nZ Media")
    pd.add_argument("--json", action="store_true")

    pl = sub.add_parser("launch", help="Mở một app theo id")
    pl.add_argument("app_id")

    sub.add_parser("shims", help="Tạo lại các lệnh CLI trong bin/")

    args = ap.parse_args(argv)
    cmd = args.cmd or "gui"

    if cmd == "gui":
        return gui.launch_gui(port=args.port, use_browser=args.browser, selftest=args.selftest)

    if cmd == "status":
        hw = ai_hub.inspect_hardware()
        apps = []
        for aid, man in catalog.load_manifests().items():
            sel = catalog.select_python_for_app(man)
            apps.append({"id": aid, "name": man["name"], "ready": sel["ready"], "source": sel["source"], "missing": sel["missing"]})
        payload = {"app": APP_NAME, "version": APP_VERSION, "hardware": hw, "apps": apps}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"{APP_NAME} v{APP_VERSION} ({paths.ROOT_DIR})")
            print(f"GPU: {hw['gpu_name']} ({hw['vram_mb']} MB VRAM) | nzm: {hw['nzm_version'] or 'thiếu'}")
            print(f"DirectML: {'OK' if hw['directml_ready'] else 'thiếu'} | tts_deps: {'OK' if hw['tts_deps_ready'] else 'thiếu'} | WinRT OCR: {'OK' if hw['ocr_available'] else 'thiếu'}")
            for a in apps:
                st = "✓ Sẵn sàng" if a["ready"] else f"⚠ Thiếu: {', '.join(a['missing'])}"
                print(f"  {a['id']:<20} {a['name']:<26} {st} ({a['source']})")
        return 0

    if cmd == "doctor":
        rep = runtime.run_doctor()
        if args.json:
            print(json.dumps(rep, ensure_ascii=False, indent=2))
        else:
            sm = rep["summary"]
            print(f"nZ Media Doctor — OK: {sm['ok']} | Cảnh báo: {sm['warn']} | Lỗi: {sm['error']}")
            icons = {"ok": "✓", "warn": "⚠", "error": "✗"}
            for c in rep["checks"]:
                print(f"  {icons.get(c['status'], '?')} {c['label']:<30} {c['detail']}")
        return 0 if rep["ok"] else 1

    if cmd == "launch":
        res = launcher.launch_app(args.app_id)
        print(json.dumps(res, ensure_ascii=False))
        return 0

    if cmd == "shims":
        res = runtime.generate_cli_shims()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
