"""Chạy BÊN TRONG Python dùng chung (có vieneu): đọc loạt câu bằng engine của nZ VN Speker, ghi từng file mp3.

Dùng: python tts_worker.py jobs.json <thư mục vi_tts> <voice> <tone> <speed>
"""
import json
import os
import sys
from pathlib import Path


def main() -> int:
    jobs_file, vi_dir, voice, tone, speed = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], float(sys.argv[5])
    sys.path.insert(0, vi_dir)
    os.chdir(vi_dir)
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    import tts_engine  # type: ignore[import-not-found]

    # Thử lần lượt các thư mục dữ liệu của VN Speker cho tới khi tìm thấy giọng (giọng tùy chỉnh/clone nằm ở thư mục dữ liệu riêng)
    dirs = [d for d in os.environ.get("NZTV_TTS_DATA_DIRS", "").split(os.pathsep) if d.strip()]
    if not dirs:
        print("Không có thư mục dữ liệu VN Speker đọc được (có thể liên kết `data` bị Windows chặn, WinError 448). "
              "Hãy mở nZ VN Speker một lần hoặc đặt biến NZTV_TTS_DATA trỏ tới thư mục chứa custom_voices.json.", flush=True)
        return 2
    vid = None
    seen: list[str] = []
    for d in dirs:
        try:
            tts_engine.set_data_dir(Path(d))
        except Exception as e:
            print(f"! set_data_dir({d}): {e}", flush=True)
            continue
        vid = tts_engine.resolve_voice_id(voice)
        if vid:
            print(f"Giọng '{voice}' lấy từ {d}", flush=True)
            break
        try:
            seen += [k for k, p in tts_engine.list_all_voices().items() if not p.get("builtin")]
        except Exception:
            pass
    if not vid:
        print(f"Không tìm thấy giọng '{voice}' (VN Speker). Đã tìm trong: {'; '.join(dirs)}", flush=True)
        if seen:
            print("Giọng tùy chỉnh đang có: " + ", ".join(sorted(set(seen))), flush=True)
        print("Hãy chọn lại giọng ở tab ② Giọng đọc (bấm “Tải danh sách giọng”), hoặc tạo giọng đó trong nZ VN Speker.", flush=True)
        return 2
    jobs = json.loads(Path(jobs_file).read_text(encoding="utf-8"))
    batch = 16
    for i in range(0, len(jobs), batch):
        chunk = jobs[i:i + batch]
        mp3s = tts_engine.synthesize_batch_mp3([j["text"] for j in chunk], vid, tone=tone, speed=speed)
        for j, data in zip(chunk, mp3s):
            Path(j["out"]).parent.mkdir(parents=True, exist_ok=True)
            Path(j["out"]).write_bytes(data)
        print(f"Đã đọc {min(i + batch, len(jobs))}/{len(jobs)} câu", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
