"""MCP server cho AI Client: doc van ban tieng Viet 100% LOCAL (giong Bac, dung cli.py)."""
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import deps
deps.reexec_venv()
if os.environ.get("DOCVIET_AUTO_PIP") == "1":
    deps.ensure(deps.MCP, quiet=True)
try:
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations
except ImportError as exc:
    print(f"[doc-viet-mcp] Thiếu gói `mcp`: {exc}. Cài shared pack `mcp-sdk` hoặc đặt DOCVIET_AUTO_PIP=1.", file=sys.stderr, flush=True)
    raise
import tts_engine

HERE = Path(__file__).parent
OUT = HERE / "output"
OUT.mkdir(exist_ok=True)
LOG = HERE / "mcp_server.log"
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)

tts_engine.set_data_dir(HERE / "data")
mcp = MCPServer(
    "doc-viet",
    instructions=(
        "doc-viet (nZ VN Speker): đọc văn bản tiếng Việt 100% OFFLINE/LOCAL thành file MP3 (giọng miền Bắc, VieNeu-TTS). "
        "Dùng `doc_van_ban` khi người dùng muốn nghe/đọc to/xuất audio MP3 tiếng Việt. "
        "Dùng `mo_app_doc` khi muốn mở giao diện chọn giọng/clone giọng. "
        "Không dùng khi người dùng chỉ bảo 'đọc file' để xem/phân tích văn bản hay code."
    ),
)


def _check_ai_control() -> None:
    """Tôn trọng công tắc tổng AI Control (nếu tồn tại trong nZ Media)."""
    cands = []
    if os.environ.get("NZ_MEDIA_ROOT"):
        cands.append(Path(os.environ["NZ_MEDIA_ROOT"]) / "data" / "_system" / "ai_control.json")
    for p in HERE.resolve().parents:
        cands.append(p / "data" / "_system" / "ai_control.json")
    cfg_path = next((c for c in cands if c.is_file()), None)
    if not cfg_path:
        return
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return
    if not isinstance(cfg, dict):
        return
    if cfg.get("enabled") is False:
        raise RuntimeError("[BỊ CHẶN bởi AI Control] Công tắc tổng AI Control đang TẮT. Mở nZ Media để bật lại.")
    if cfg.get("enforce_direct_mcp") is True and cfg.get("app_permissions", {}).get("vi_tts") is False:
        raise RuntimeError("[BỊ CHẶN bởi AI Control] Ứng dụng 'vi_tts' chưa được cấp quyền AI điều khiển (enforce_direct_mcp=true).")


def spawn(args):
    py = str(deps.venv_python() or sys.executable)
    cmd = [py, str(HERE / "cli.py"), *args]
    grp = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    log = open(LOG, "ab")
    try:
        kw = dict(stdout=log, stderr=log, stdin=subprocess.DEVNULL, cwd=str(HERE))
        try:
            return subprocess.Popen(cmd, creationflags=FLAGS | grp | 0x01000000, **kw)
        except OSError:
            return subprocess.Popen(cmd, creationflags=FLAGS | grp, **kw)
    finally:
        log.close()


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=False,
    )
)
def doc_van_ban(text: str, speed: float = 1.0, voice: str = "mai_anh", tone: str = "goc", play: bool = True) -> str:
    """Đọc to văn bản TIẾNG VIỆT hoàn toàn OFFLINE/LOCAL (VieNeu-TTS giọng miền Bắc) và lưu thành file mp3.

    Không gửi dữ liệu ra internet, không phụ thuộc API ngoài. Chạy nền: gọi xong trả về ngay,
    file mp3 được tạo rồi tự phát nếu play=True.

    Args:
        text: nội dung tiếng Việt cần đọc (không giới hạn độ dài, tự chia đoạn).
        speed: tốc độ 0.5-2.0 (1.0 bình thường; "đọc nhanh" ~1.2, "đọc chậm" ~0.85).
        voice: ID giọng miền Bắc: "mai_anh" (hoặc "nu"), "truc_ly_nhanh", "thien_minh_nhanh",
               "nam_tram_ma_mi" (nam trầm ma mị), "thien_minh" (hoặc "nam"), "hai_dang",
               "truc_ly", "ngoc_huyen", "ngoc_linh", "doan_trang", "quynh_anh", "thien_tam_duc",
               "minh_duc", "pham_tuyen", "thanh_binh", "quoc_tuan", "xuan_vinh", "adam_bua",
               hoặc bất kỳ giọng tùy chỉnh nào người dùng đã tạo.
        tone: sắc thái giọng: "goc", "tram", "ratram", "cao", "ratcao", "am", "mami".
        play: tự mở file bằng trình phát mặc định khi tạo xong.
    """
    _check_ai_control()
    if not text or not text.strip():
        raise ValueError("Không có văn bản để đọc (text rỗng).")
    if not 0.5 <= speed <= 2.0:
        raise ValueError(f"speed phải trong khoảng 0.5-2.0 (nhận {speed}).")
    vid = tts_engine.resolve_voice_id(voice)
    if not vid:
        avail = ", ".join(tts_engine.voices_label_map().keys())
        raise ValueError(f"voice không hợp lệ: {voice}. Giọng khả dụng: {avail}")
    if tone not in tts_engine.TONES:
        raise ValueError(f"tone phải là một trong: {', '.join(tts_engine.TONES.keys())}.")
    stamp = f"{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    src = OUT / f"{stamp}.txt"
    src.write_text(text, encoding="utf-8")
    mp3 = OUT / f"{stamp}.mp3"
    args = ["read", str(src), "-o", str(mp3), "--speed", str(speed), "--voice", vid, "--tone", tone]
    if play:
        args.append("--play")
    spawn(args)
    return (
        f"Đã bắt đầu tạo giọng đọc 100% local ({len(text)} ký tự, tốc độ {speed}x, giọng {vid}, sắc thái {tone}). "
        f"File sẽ có tại {mp3} sau ít giây{' và tự phát' if play else ''}. "
        f"Nếu không thấy file, xem log: {LOG}"
    )


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
def mo_app_doc() -> str:
    """Mở app Đọc Việt (100% offline local tại http://127.0.0.1:8765) để dán văn bản, chọn 19+ giọng Bắc,
    tạo giọng custom / clone giọng mẫu, chỉnh tốc độ khi đang phát, có thanh tiến độ và tua."""
    _check_ai_control()
    import socket
    s = socket.socket()
    s.settimeout(0.5)
    up = s.connect_ex(("127.0.0.1", 8765)) == 0
    s.close()
    if up:
        os.startfile("http://127.0.0.1:8765")
        return "App đã chạy sẵn, đã mở lại trang http://127.0.0.1:8765."
    spawn(["app"])
    return "Đã khởi động app 100% local và mở trình duyệt tại http://127.0.0.1:8765."


if __name__ == "__main__":
    mcp.run()
