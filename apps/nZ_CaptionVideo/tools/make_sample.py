"""Tạo video thử tiếng Việt: giọng đọc edge-tts + khoảng lặng (thử lọc câu bịa).

python tools/make_sample.py samples
(cần edge-tts: pip install edge-tts)
"""
import asyncio
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from nzcap.media import ffmpeg_exe  # noqa: E402

PARTS = [
    ("vi-VN-HoaiMyNeural", "Xin chào các bạn, hôm nay mình sẽ hướng dẫn cách làm phụ đề tự động cho video. "
     "Phần mềm sẽ nghe âm thanh, nhận dạng lời nói và hiện chữ đúng lúc người nói."),
    ("vi-VN-NamMinhNeural", "Sau khoảng lặng này là đoạn thứ hai. Chúng ta có thể chọn phông chữ, màu sắc, "
     "vị trí, và cho chữ hiện dần theo từng từ giống như karaoke."),
]


async def tts(voice, text, out):
    import edge_tts

    await edge_tts.Communicate(text, voice).save(out)


def main(outdir):
    os.makedirs(outdir, exist_ok=True)
    ff = ffmpeg_exe()
    files = []
    for i, (voice, text) in enumerate(PARTS):
        f = os.path.join(outdir, f"part{i}.mp3")
        asyncio.run(tts(voice, text, f))
        files.append(f)
    speech = os.path.join(outdir, "speech.m4a")
    # 1s lặng + đoạn 1 + 3s lặng + đoạn 2 + 1s lặng
    fc = ("[0]aresample=48000,aformat=channel_layouts=stereo[x0];"
          "[1]aresample=48000,aformat=channel_layouts=stereo[x1];"
          "[3][x0][2][x1][4]concat=n=5:v=0:a=1[a]")
    subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", "-i", files[0], "-i", files[1],
                    "-f", "lavfi", "-t", "3", "-i", "anullsrc=r=48000:cl=stereo",
                    "-f", "lavfi", "-t", "1", "-i", "anullsrc=r=48000:cl=stereo",
                    "-f", "lavfi", "-t", "1", "-i", "anullsrc=r=48000:cl=stereo",
                    "-filter_complex", fc, "-map", "[a]", "-c:a", "aac", "-b:a", "192k", speech],
                   check=True)
    video = os.path.join(outdir, "test_vi.mp4")
    subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "gradients=s=1280x720:c0=0x1d3557:c1=0x457b9d:speed=0.01:r=30",
                    "-i", speech, "-shortest", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                    "-pix_fmt", "yuv420p", "-c:a", "copy", video], check=True)
    print(video)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "samples")
