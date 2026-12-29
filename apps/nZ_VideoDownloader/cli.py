"""nZ VideoDownloader CLI (`nzdl`) — tải nhanh video Douyin không logo & đa nền tảng từ terminal."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nzdl import __version__
from nzdl.config import load_config
from nzdl.cookie_manager import CookieManager, SUPPORTED_BROWSERS
from nzdl.download_manager import DownloadManager
from nzdl.douyin_extractor import DouyinExtractor
from nzdl.models import (
    CookieMode,
    DownloadFormat,
    DownloadTask,
    Platform,
    QualityPreset,
    TaskStatus,
)
from nzdl.url_parser import extract_links_from_text
from nzdl.ytdlp_extractor import YtDlpExtractor


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="nzdl",
        description="nZ VideoDownloader — Tải video Douyin không logo, MP4/MP3 & tự động Cookie",
    )
    p.add_argument("inputs", nargs="*", help="URL hoặc đoạn văn bản chia sẻ từ Douyin/TikTok/YouTube...")
    p.add_argument(
        "-f",
        "--format",
        choices=[e.value for e in DownloadFormat],
        default=None,
        help="Định dạng xuất: mp4, mp3, both (cả MP4 + MP3), slides (bộ ảnh)",
    )
    p.add_argument(
        "-q",
        "--quality",
        choices=[e.value for e in QualityPreset],
        default=None,
        help="Chất lượng video: best, 1080p, 720p",
    )
    p.add_argument("--mp3-bitrate", default=None, help="Bitrate MP3 (vd: 192k, 320k)")
    p.add_argument("-o", "--output", default=None, help="Thư mục lưu tệp tải về")
    p.add_argument("-n", "--name", default=None, help="Tên tệp tùy ý hoặc mẫu (hỗ trợ {title}, {author}, {date}, {n})")
    p.add_argument(
        "--cookie-mode",
        choices=[e.value for e in CookieMode],
        default=None,
        help="Chế độ Cookie: auto, browser, manual, off",
    )
    p.add_argument(
        "--browser",
        choices=list(SUPPORTED_BROWSERS),
        default=None,
        help="Trình duyệt ưu tiên lấy Cookie",
    )
    p.add_argument(
        "--sync-cookie",
        nargs="?",
        const="auto",
        default=None,
        help="Trích xuất/đồng bộ Cookie Douyin từ trình duyệt rồi thoát",
    )
    p.add_argument("--info", action="store_true", help="Chỉ phân tích thông tin video, không tải")
    p.add_argument("--sql-vault", default=None, help="Kho Media nZ SQL 2 (tự ghi nhận tap_video với trạng thái tai_xong)")
    p.add_argument("--project", default=None, help="Thư mục dự án thống nhất *.nzmproject/ (tự đăng ký source_video)")
    p.add_argument("--copy-to-project", action="store_true", help="Sao chép video tải về vào assets/videos/ trong *.nzmproject/")
    p.add_argument("--register-file", default=None, help="Đăng ký trực tiếp một file video cục bộ vào --project mà không cần tải")
    p.add_argument("-V", "--version", action="version", version=f"nZ VideoDownloader {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = _build_parser().parse_args(argv)
    cfg = load_config()

    if args.cookie_mode:
        cfg.cookie_mode = args.cookie_mode
    if args.browser:
        cfg.preferred_browser = args.browser

    cm = CookieManager(cfg)

    if args.sync_cookie is not None:
        if args.sync_cookie == "auto":
            st = cm.ensure_auto_cookie(force_refresh=True)
        else:
            st = cm.extract_from_browser(args.sync_cookie)
        print(f"[Cookie] {'OK' if st.valid else 'THẤT BẠI'} — {st.message}")
        return 0 if st.valid else 1

    if args.register_file:
        if not args.project:
            print("Lỗi: --register-file yêu cầu truyền thêm --project <*.nzmproject>.", file=sys.stderr)
            return 2
        src_file = Path(args.register_file)
        if not src_file.is_file():
            print(f"Lỗi: Không tìm thấy file {src_file}", file=sys.stderr)
            return 1
        from nzdl import nzm_project_bridge as bridge

        saved = bridge.register_download(
            args.project,
            src_file,
            title=(args.name or src_file.stem),
            copy_into_assets=bool(args.copy_to_project),
        )
        print(f"[OK] Đã đăng ký vào {saved}")
        return 0

    joined = " ".join(args.inputs).strip()
    links = extract_links_from_text(joined)
    if not links:
        print("Không tìm thấy URL hợp lệ. Ví dụ: nzdl \"https://v.douyin.com/xxxx/\" --format mp4")
        return 2

    quality = QualityPreset(args.quality or cfg.default_quality)

    if args.info:
        for idx, lk in enumerate(links, start=1):
            print(f"[{idx}/{len(links)}] Đang phân tích ({lk.platform.value}): {lk.raw_url}")
            if lk.platform == Platform.DOUYIN:
                info = DouyinExtractor(cm).extract(lk.raw_url, quality=quality, status_cb=print)
            else:
                info = YtDlpExtractor(cm).extract(lk.raw_url, quality=quality, platform_hint=lk.platform)
            print(f"  Tiêu đề : {info.title}")
            print(f"  Tác giả : {info.author}")
            print(f"  Loại    : {info.media_type.value} | Nguồn: {info.extractor} | Cookie: {info.used_cookie or 'không cần'}")
            if info.video_url:
                print(f"  Video   : {info.video_url[:90]}...")
            if info.image_urls:
                print(f"  Bộ ảnh  : {len(info.image_urls)} ảnh")
        return 0

    def _on_update(task: DownloadTask) -> None:
        print(f"\r[{task.status.value.upper():11}] {task.progress:5.1f}% | {task.status_text[:72]:<72}", end="", flush=True)

    mgr = DownloadManager(cfg, cm, on_update=_on_update)
    fmt = DownloadFormat(args.format or cfg.default_format)
    bitrate = args.mp3_bitrate or cfg.mp3_bitrate
    out_dir = args.output or str(cfg.resolved_output_dir())

    def _sync_sql2_dl(dl_task: DownloadTask) -> None:
        try:
            from pathlib import Path as _P
            here = _P(__file__).resolve()
            for root in (here.parents[2], here.parents[1]):
                for cand in (root / "apps" / "sql2ai", root / "sources" / "nZ_SQL2AI"):
                    if (cand / "nzsql2" / "ecosystem.py").is_file() and str(cand) not in sys.path:
                        sys.path.insert(0, str(cand))
                        break
            from nzsql2 import ecosystem as _eco
            vault = _eco.resolve_media_vault(args.sql_vault)
            if not vault or not dl_task.output_paths:
                return
            first_file = dl_task.output_paths[0]
            _eco.record_media_episode(
                vault,
                title=dl_task.title or _P(first_file).stem,
                status="tai_xong",
                source_file=str(first_file),
                source_app="nZ VideoDownloader",
                extra_meta={"url": dl_task.url, "platform": dl_task.platform.value},
            )
        except Exception:
            pass

    failed = 0
    for idx, lk in enumerate(links, start=1):
        print(f"\n=== [{idx}/{len(links)}] {lk.raw_url} ({fmt.value.upper()}) ===")
        custom_name = (args.name or "").strip()
        if custom_name and len(links) > 1 and not any(tok in custom_name for tok in ("{n}", "{index}", "{title}", "{id}")):
            custom_name = f"{custom_name}_{{n}}"
        task = DownloadTask(
            task_id=f"cli{idx}",
            url=lk.raw_url,
            platform=lk.platform,
            fmt=fmt,
            quality=quality,
            mp3_bitrate=bitrate,
            output_dir=out_dir,
            custom_name=custom_name,
            seq_index=idx,
        )
        mgr.run_sync(task)
        print()
        if task.status == TaskStatus.DONE:
            for p in task.output_paths:
                print(f"  [OK] {p}")
            _sync_sql2_dl(task)
            if args.project and task.output_paths:
                from nzdl import nzm_project_bridge as bridge

                bridge.register_download(
                    args.project,
                    task.output_paths[0],
                    title=task.title,
                    copy_into_assets=bool(args.copy_to_project),
                )
        else:
            failed += 1
            print(f"  [LỖI] {task.error_message or task.status_text}")

    mgr.shutdown()
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
