"""Mô tả cảnh bằng Qwen3-VL (nZ VisionAI): lấy vài khung hình đều nhau → mô tả ngắn → dùng làm ngữ cảnh khi dịch."""
from __future__ import annotations

import os
import sys
from typing import Callable, Optional

from . import env, media, proc
from .project import Project

Log = Optional[Callable[[str], None]]
PROMPT = ("Mô tả NGẮN (1 câu tiếng Việt) cảnh trong ảnh: có những nhân vật/con vật/đồ vật gì, đang làm gì. "
          "Không suy đoán ngoài những gì thấy.")


def sample_times(duration: float, n: int) -> list[float]:
    """n mốc thời gian đều nhau, nằm giữa các đoạn (tránh khung đầu/cuối thường là tiêu đề). Hàm thuần."""
    n = max(1, n)
    return [round(duration * (i + 0.5) / n, 2) for i in range(n)]


def join_descriptions(descs: list[str]) -> str:
    """Gộp các mô tả thành một đoạn ngữ cảnh gọn, bỏ câu trùng/trống. Hàm thuần."""
    seen, out = set(), []
    for d in descs:
        d = " ".join(d.split()).strip(" .")
        if d and d.lower() not in seen:
            seen.add(d.lower())
            out.append(d)
    return "; ".join(out)


def default_image_chat() -> Callable[[str], str]:
    d = env.prepare_vision()
    if str(d) not in sys.path:
        sys.path.insert(0, str(d))
    from nzvision import client  # type: ignore[import-not-found]

    return lambda path: client.chat_image(path, PROMPT, max_tokens=120, temperature=0.1)


def describe(project: Project, n: int = 5, chat_image: Callable[[str], str] | None = None, force: bool = False,
             log: Log = None) -> str:
    sig = f"{os.stat(project.video).st_size}:{n}"
    if not force and project.settings.get("scene") and project.settings.get("scene_sig") == sig:
        return project.settings["scene"]
    chat_image = chat_image or default_image_chat()
    descs = []
    for i, t in enumerate(sample_times(project.duration, n), 1):
        proc.check()
        png = project.path("scene", f"s_{i}.png")
        rc = media.run([media.find_ffmpeg(), "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", project.video,
                        "-frames:v", "1", "-vf", "scale='min(768,iw)':-2", str(png)])
        if rc != 0 or not png.is_file():
            continue
        try:
            descs.append(chat_image(str(png)))
        except Exception as e:  # noqa: BLE001 - một khung lỗi không làm hỏng cả bước
            if log:
                log(f"! Không mô tả được khung {i}: {e}")
        if log:
            log(f"Mô tả cảnh {i}/{n}")
    text = join_descriptions(descs)
    project.settings["scene"], project.settings["scene_sig"] = text, sig
    project.save()
    return text
