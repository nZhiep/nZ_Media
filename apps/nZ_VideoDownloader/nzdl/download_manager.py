"""Trình quản lý hàng đợi tải đa luồng cho nZ VideoDownloader."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Optional

from .config import AppConfig, append_history
from .cookie_manager import CookieManager
from .douyin_extractor import DouyinExtractor
from .media_converter import (
    build_base_name,
    convert_to_mp3,
    download_stream_with_fallback,
    embed_mp3_metadata,
    unique_path,
)
from .models import (
    CookieRequiredError,
    DownloadFormat,
    DownloadTask,
    MediaInfo,
    MediaType,
    Platform,
    QualityPreset,
    TaskStatus,
)
from .url_parser import parse_single_url
from .ytdlp_extractor import YtDlpExtractor

TaskCallback = Callable[[DownloadTask], None]


class DownloadManager:
    """Điều phối phân tích, tự động cookie, tải MP4/MP3/Slides và báo tiến trình về UI/CLI."""

    def __init__(
        self,
        config: AppConfig,
        cookie_manager: CookieManager,
        on_update: Optional[TaskCallback] = None,
    ):
        self.config = config
        self.cookie_manager = cookie_manager
        self.on_update = on_update
        self._tasks: dict[str, DownloadTask] = {}
        self._cancelled: set[str] = set()
        self._seq_counter: int = 0
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=max(1, min(config.max_concurrent, 4)))

    def _emit(self, task: DownloadTask) -> None:
        if self.on_update:
            self.on_update(task)

    def get_task(self, task_id: str) -> Optional[DownloadTask]:
        with self._lock:
            return self._tasks.get(task_id)

    def list_tasks(self) -> list[DownloadTask]:
        with self._lock:
            return list(self._tasks.values())

    def enqueue(
        self,
        url: str,
        fmt: Optional[DownloadFormat] = None,
        quality: Optional[QualityPreset] = None,
        output_dir: Optional[str] = None,
        mp3_bitrate: Optional[str] = None,
        custom_name: str = "",
        seq_index: Optional[int] = None,
    ) -> DownloadTask:
        parsed = parse_single_url(url)
        with self._lock:
            self._seq_counter += 1
            idx = seq_index if seq_index is not None else self._seq_counter
        task = DownloadTask(
            task_id=uuid.uuid4().hex[:10],
            url=parsed.raw_url,
            platform=parsed.platform,
            fmt=fmt or DownloadFormat(self.config.default_format),
            quality=quality or QualityPreset(self.config.default_quality),
            mp3_bitrate=mp3_bitrate or self.config.mp3_bitrate,
            output_dir=output_dir or str(self.config.resolved_output_dir()),
            custom_name=custom_name.strip(),
            seq_index=idx,
            status=TaskStatus.QUEUED,
            status_text="Đang chờ trong hàng đợi...",
        )
        with self._lock:
            self._tasks[task.task_id] = task
        self._emit(task)
        self._executor.submit(self._run_task, task.task_id)
        return task

    def retry(self, task_id: str) -> Optional[DownloadTask]:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return None
            self._cancelled.discard(task_id)
            task.status = TaskStatus.QUEUED
            task.progress = 0.0
            task.error_message = ""
            task.status_text = "Đang thử lại..."
        self._emit(task)
        self._executor.submit(self._run_task, task_id)
        return task

    def cancel(self, task_id: str) -> None:
        with self._lock:
            self._cancelled.add(task_id)
            task = self._tasks.get(task_id)
            if task and task.status in (TaskStatus.QUEUED, TaskStatus.RESOLVING, TaskStatus.DOWNLOADING):
                task.status = TaskStatus.CANCELLED
                task.status_text = "Đã hủy"
                self._emit(task)

    def _is_cancelled(self, task_id: str) -> bool:
        with self._lock:
            return task_id in self._cancelled

    def run_sync(self, task: DownloadTask) -> DownloadTask:
        """Chạy đồng bộ 1 task (dùng cho CLI)."""
        with self._lock:
            self._tasks[task.task_id] = task
        self._run_task(task.task_id)
        return task

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _run_task(self, task_id: str) -> None:
        task = self.get_task(task_id)
        if not task or self._is_cancelled(task_id):
            return

        out_dir = Path(task.output_dir or self.config.resolved_output_dir())
        out_dir.mkdir(parents=True, exist_ok=True)

        try:
            task.status = TaskStatus.RESOLVING
            task.progress = 2.0
            task.status_text = "Đang phân tích liên kết..."
            self._emit(task)

            def _status(msg: str) -> None:
                task.status_text = msg
                self._emit(task)

            def _progress(pct: float, msg: str) -> None:
                task.progress = pct
                task.status_text = msg
                self._emit(task)

            info: MediaInfo
            if task.platform == Platform.DOUYIN:
                extractor = DouyinExtractor(self.cookie_manager)
                info = extractor.extract(task.url, quality=task.quality, status_cb=_status)
            else:
                yt = YtDlpExtractor(self.cookie_manager)
                info = yt.extract(task.url, quality=task.quality, platform_hint=task.platform)

            if self._is_cancelled(task_id):
                return

            task.info = info
            task.title = info.title
            task.author = info.author
            task.cover_url = info.cover_url
            task.media_type = info.media_type
            task.used_cookie = info.used_cookie
            self._emit(task)

            base_name = build_base_name(
                info,
                self.config.filename_template,
                custom_name=task.custom_name,
                seq_index=task.seq_index,
            )
            cookie_header = self.cookie_manager.state.cookie_header if self.cookie_manager.state.valid else ""
            outputs: list[str] = []

            # Trường hợp bài đăng bộ ảnh (Slides/Note)
            if info.media_type == MediaType.SLIDES or (task.fmt == DownloadFormat.SLIDES and info.image_urls):
                outputs = self._download_slides(task, info, out_dir, base_name, cookie_header, _progress)
            elif info.extractor == "yt_dlp" and task.platform != Platform.DOUYIN:
                outputs = self._download_via_ytdlp(task, info, out_dir, base_name, _progress)
            else:
                outputs = self._download_native_video_or_audio(
                    task, info, out_dir, base_name, cookie_header, _progress
                )

            if self._is_cancelled(task_id):
                return

            task.output_paths = outputs
            task.progress = 100.0
            task.status = TaskStatus.DONE
            task.status_text = f"Hoàn tất ({len(outputs)} tệp)"
            self._emit(task)

            append_history(
                {
                    "time": task.created_at,
                    "platform": task.platform.value,
                    "title": task.title,
                    "author": task.author,
                    "format": task.fmt.value,
                    "url": task.url,
                    "outputs": outputs,
                    "used_cookie": task.used_cookie,
                }
            )
        except InterruptedError:
            task.status = TaskStatus.CANCELLED
            task.status_text = "Đã hủy"
            self._emit(task)
        except CookieRequiredError as exc:
            task.status = TaskStatus.NEED_COOKIE
            task.error_message = str(exc)
            task.status_text = "Cần Cookie / Xác minh Douyin"
            self._emit(task)
        except Exception as exc:
            task.status = TaskStatus.ERROR
            task.error_message = str(exc)
            task.status_text = f"Lỗi: {str(exc)[:90]}"
            self._emit(task)

    def _download_slides(
        self,
        task: DownloadTask,
        info: MediaInfo,
        out_dir: Path,
        base_name: str,
        cookie_header: str,
        progress_cb: Callable[[float, str], None],
    ) -> list[str]:
        task.status = TaskStatus.DOWNLOADING
        slide_dir = unique_path(out_dir / base_name)
        slide_dir.mkdir(parents=True, exist_ok=True)
        outputs: list[str] = []
        total_imgs = len(info.image_urls)

        for idx, img_url in enumerate(info.image_urls, start=1):
            if self._is_cancelled(task.task_id):
                raise InterruptedError()
            ext = ".jpg"
            if ".png" in img_url.lower():
                ext = ".png"
            elif ".webp" in img_url.lower():
                ext = ".webp"
            dest = slide_dir / f"{idx:02d}{ext}"
            download_stream_with_fallback(
                [img_url],
                dest,
                headers=info.headers,
                cookie_header=cookie_header,
                cancel_check=lambda: self._is_cancelled(task.task_id),
            )
            outputs.append(str(dest))
            pct = (idx / max(total_imgs, 1)) * 85.0
            progress_cb(pct, f"Đang tải ảnh {idx}/{total_imgs}...")

        if info.audio_url and task.fmt in (DownloadFormat.MP3, DownloadFormat.BOTH, DownloadFormat.SLIDES):
            task.status = TaskStatus.CONVERTING
            progress_cb(90.0, "Đang tải & xuất nhạc nền MP3...")
            tmp_audio = slide_dir / "_bg_music.tmp"
            download_stream_with_fallback(
                [info.audio_url],
                tmp_audio,
                headers=info.headers,
                cookie_header=cookie_header,
                cancel_check=lambda: self._is_cancelled(task.task_id),
            )
            mp3_dest = slide_dir / f"{base_name}.mp3"
            convert_to_mp3(tmp_audio, mp3_dest, bitrate=task.mp3_bitrate)
            tmp_audio.unlink(missing_ok=True)
            embed_mp3_metadata(
                mp3_dest,
                title=info.title,
                author=info.author,
                cover_url=info.cover_url,
                save_cover=self.config.save_cover_in_mp3,
            )
            outputs.append(str(mp3_dest))

        return outputs

    def _download_native_video_or_audio(
        self,
        task: DownloadTask,
        info: MediaInfo,
        out_dir: Path,
        base_name: str,
        cookie_header: str,
        progress_cb: Callable[[float, str], None],
    ) -> list[str]:
        task.status = TaskStatus.DOWNLOADING
        outputs: list[str] = []

        # Nếu chỉ tải MP3 và có sẵn audio_url riêng → tải audio trực tiếp nhanh hơn; nếu lỗi thì fallback sang tải video rồi tách MP3
        if task.fmt == DownloadFormat.MP3:
            mp3_dest = unique_path(out_dir / f"{base_name}.mp3")
            tmp_src = out_dir / f".{task.task_id}_src.tmp"
            try:
                src_urls = ([info.audio_url] if info.audio_url else []) + info.video_urls
                download_stream_with_fallback(
                    src_urls,
                    tmp_src,
                    headers=info.headers,
                    cookie_header=cookie_header,
                    progress_cb=lambda p, m: progress_cb(p * 0.85, m),
                    cancel_check=lambda: self._is_cancelled(task.task_id),
                )
                task.status = TaskStatus.CONVERTING
                progress_cb(90.0, f"Đang chuyển đổi sang MP3 ({task.mp3_bitrate})...")
                convert_to_mp3(tmp_src, mp3_dest, bitrate=task.mp3_bitrate)
                embed_mp3_metadata(
                    mp3_dest,
                    title=info.title,
                    author=info.author,
                    cover_url=info.cover_url,
                    save_cover=self.config.save_cover_in_mp3,
                )
                outputs.append(str(mp3_dest))
            finally:
                tmp_src.unlink(missing_ok=True)
            return outputs

        # Tải MP4 không logo (dùng cho cả MP4 và BOTH)
        mp4_dest = unique_path(out_dir / f"{base_name}.mp4")
        scale = 0.82 if task.fmt == DownloadFormat.BOTH else 0.98
        download_stream_with_fallback(
            info.video_urls,
            mp4_dest,
            headers=info.headers,
            cookie_header=cookie_header,
            progress_cb=lambda p, m: progress_cb(p * scale, m),
            cancel_check=lambda: self._is_cancelled(task.task_id),
        )
        outputs.append(str(mp4_dest))

        if task.fmt == DownloadFormat.BOTH:
            task.status = TaskStatus.CONVERTING
            progress_cb(88.0, f"Đang tách nhạc MP3 ({task.mp3_bitrate})...")
            mp3_dest = unique_path(out_dir / f"{base_name}.mp3")
            convert_to_mp3(mp4_dest, mp3_dest, bitrate=task.mp3_bitrate)
            embed_mp3_metadata(
                mp3_dest,
                title=info.title,
                author=info.author,
                cover_url=info.cover_url,
                save_cover=self.config.save_cover_in_mp3,
            )
            outputs.append(str(mp3_dest))

        return outputs

    def _download_via_ytdlp(
        self,
        task: DownloadTask,
        info: MediaInfo,
        out_dir: Path,
        base_name: str,
        progress_cb: Callable[[float, str], None],
    ) -> list[str]:
        task.status = TaskStatus.DOWNLOADING
        yt = YtDlpExtractor(self.cookie_manager)
        outputs: list[str] = []

        if task.fmt == DownloadFormat.MP3:
            tpl = str(out_dir / f"{base_name}.%(ext)s")
            files = yt.download_direct(
                task.url, tpl, DownloadFormat.MP3, task.quality, task.mp3_bitrate, progress_cb
            )
            for f in files:
                p = Path(f)
                if p.suffix.lower() == ".mp3":
                    embed_mp3_metadata(
                        p,
                        title=info.title,
                        author=info.author,
                        cover_url=info.cover_url,
                        save_cover=self.config.save_cover_in_mp3,
                    )
            return files

        tpl = str(out_dir / f"{base_name}.%(ext)s")
        scale = 0.82 if task.fmt == DownloadFormat.BOTH else 0.98
        files = yt.download_direct(
            task.url,
            tpl,
            DownloadFormat.MP4,
            task.quality,
            task.mp3_bitrate,
            lambda p, m: progress_cb(p * scale, m),
        )
        outputs.extend(files)

        if task.fmt == DownloadFormat.BOTH and files:
            task.status = TaskStatus.CONVERTING
            progress_cb(88.0, f"Đang tách nhạc MP3 ({task.mp3_bitrate})...")
            mp3_dest = unique_path(out_dir / f"{base_name}.mp3")
            convert_to_mp3(Path(files[0]), mp3_dest, bitrate=task.mp3_bitrate)
            embed_mp3_metadata(
                mp3_dest,
                title=info.title,
                author=info.author,
                cover_url=info.cover_url,
                save_cover=self.config.save_cover_in_mp3,
            )
            outputs.append(str(mp3_dest))

        return outputs
