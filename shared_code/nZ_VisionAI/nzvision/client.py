"""Client gọi Qwen3-VL-4B qua API OpenAI-compatible nội bộ (127.0.0.1) — dùng chung cho mọi app nZ."""
from __future__ import annotations

import base64
import io
import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

from . import server

COMIC_PROMPT = (
    "Đây là 1 trang truyện tranh. Hãy trả về DUY NHẤT một JSON hợp lệ (không giải thích) với các khóa:\n"
    '"chapter": tiêu đề chương/cảnh nếu có (chuỗi, có thể rỗng),\n'
    '"dialogue": toàn bộ lời thoại + lời dẫn trong khung chữ, đúng thứ tự đọc, giữ nguyên dấu tiếng Việt, '
    "nếu chữ là ngôn ngữ khác thì dịch sang tiếng Việt (chuỗi),\n"
    '"sfx": danh sách chữ tượng thanh/hiệu ứng (mảng chuỗi),\n'
    '"scene": mô tả ngắn 1-2 câu tiếng Việt về bối cảnh, nhân vật, hành động, cảm xúc (chuỗi),\n'
    '"has_text": true nếu trang có lời thoại/lời dẫn, ngược lại false.'
)


def _encode_image(path: str | Path, max_side: int = 960) -> str:
    from PIL import Image

    with Image.open(path) as im:
        im = im.convert("RGB")
        w, h = im.size
        if max(w, h) > max_side:
            s = max_side / float(max(w, h))
            im = im.resize((int(w * s), int(h * s)), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _post_chat(port: int, body: dict[str, Any], timeout: float, json_mode: bool = False) -> str:
    payload = dict(body)
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    url = f"http://127.0.0.1:{port}/v1/chat/completions"

    def _send(p: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            url,
            data=json.dumps(p).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    try:
        data = _send(payload)
    except urllib.error.HTTPError as exc:
        if json_mode and exc.code in (400, 422):
            payload.pop("response_format", None)
            data = _send(payload)
        else:
            raise
    server.touch()
    return data["choices"][0]["message"]["content"]


def chat_text(prompt: str, max_tokens: int = 1600, temperature: float = 0.1,
              status_cb=None, timeout: float = 150.0, json_mode: bool = False) -> str:
    """Suy luận văn bản thuần bằng chính Qwen3-VL-4B local (không tốn thêm model hay VRAM)."""
    port = server.ensure_server(status_cb=status_cb)
    body = {
        "model": "qwen3-vl-4b",
        "temperature": temperature,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    return _post_chat(port, body, timeout=timeout, json_mode=json_mode)


def chat_image(image_path: str | Path, prompt: str, max_tokens: int = 700, temperature: float = 0.1,
               status_cb=None, timeout: float = 180.0, max_side: int = 960, json_mode: bool = False) -> str:
    port = server.ensure_server(status_cb=status_cb)
    body = {
        "model": "qwen3-vl-4b",
        "temperature": temperature,
        "max_tokens": max_tokens,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": _encode_image(image_path, max_side=max_side)}},
                {"type": "text", "text": prompt},
            ],
        }],
    }
    return _post_chat(port, body, timeout=timeout, json_mode=json_mode)


def extract_json_object(raw: str) -> dict[str, Any] | None:
    """Loại bỏ `<think>...</think>` rồi tách đối tượng JSON cân bằng ngoặc (tránh regex tham lam)."""
    cleaned = re.sub(r"<think>.*?</think>", "", str(raw or ""), flags=re.S | re.I)
    objs: list[dict[str, Any]] = []
    i = 0
    n = len(cleaned)
    while i < n:
        if cleaned[i] != "{":
            i += 1
            continue
        depth = 0
        in_str = False
        esc = False
        start = i
        j = i
        while j < n:
            ch = cleaned[j]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        cand = cleaned[start : j + 1]
                        try:
                            val = json.loads(cand)
                            if isinstance(val, dict):
                                objs.append(val)
                        except json.JSONDecodeError:
                            pass
                        i = j
                        break
            j += 1
        i += 1
    return objs[-1] if objs else None


def _parse_json(raw: str) -> tuple[dict[str, Any], bool]:
    obj = extract_json_object(raw)
    if obj is not None:
        return obj, True
    return {"chapter": "", "dialogue": raw.strip(), "sfx": [], "scene": "", "has_text": bool(raw.strip())}, False


def describe_comic_page(image_path: str | Path, status_cb=None) -> dict[str, Any]:
    raw = chat_image(image_path, COMIC_PROMPT, status_cb=status_cb, json_mode=True)
    d, valid = _parse_json(raw)
    raw_dlg = d.get("dialogue")
    if isinstance(raw_dlg, list):
        dlg_str = "\n".join(str(x).strip() for x in raw_dlg if str(x).strip())
    else:
        dlg_str = str(raw_dlg or "")
    return {
        "valid": valid,
        "chapter": str(d.get("chapter") or ""),
        "dialogue": dlg_str,
        "sfx": [str(x) for x in (d.get("sfx") or [])] if isinstance(d.get("sfx"), list) else [],
        "scene": str(d.get("scene") or ""),
        "has_text": bool(d.get("has_text", bool(dlg_str))),
    }


def is_available() -> bool:
    from . import setup
    st = setup.status()
    return st["model_ready"] and bool(st["engine_cuda"] or st["engine_vulkan"])
