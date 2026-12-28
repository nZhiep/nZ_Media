"""Video thử M2: nhạc nền tổng hợp + lời nói.

  0–4s     chỉ có nhạc
  4s–      đoạn 1: lời nói đè lên nhạc nền
  …        6s chỉ có nhạc (to)
  …        đoạn 2: lời nói không nhạc
python tools/make_music_sample.py samples   (cần chạy make_sample.py trước để có part0/part1.mp3)
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from nzcap.media import ffmpeg_exe, probe  # noqa: E402

# hợp âm Am ↔ F đổi mỗi 2s + tiếng trống trầm mỗi 0.5s + giai điệu rải
MUSIC = ("aevalsrc='"
         "0.10*(sin(2*PI*(220-45.4*mod(floor(t/2),2))*t)+sin(2*PI*261.6*t)"
         "+sin(2*PI*(329.6-68*mod(floor(t/2),2))*t))"
         "+0.35*sin(2*PI*55*t)*exp(-9*mod(t,0.5))"
         "+0.08*sin(2*PI*440*pow(2,mod(floor(t*4),4)*3/12)*t)"
         "':s=48000:d={d}")


def main(outdir):
    ff = ffmpeg_exe()
    p0, p1 = os.path.join(outdir, "part0.mp3"), os.path.join(outdir, "part1.mp3")
    d0, d1 = probe(p0).duration, probe(p1).duration
    total = 4 + d0 + 6 + d1 + 1
    music = MUSIC.format(d=round(4 + d0 + 6, 2))
    speech_start1 = 4000
    # nhạc: nhỏ (-12dB) khi có lời ở đoạn 1, to ở đoạn chỉ có nhạc
    vol = f"volume='if(between(t,4,{4 + d0:.2f}),0.35,0.9)':eval=frame"
    fc = (f"[2]{vol},aformat=channel_layouts=stereo,aresample=48000[m];"
          f"[0]aresample=48000,aformat=channel_layouts=stereo,adelay={speech_start1}|{speech_start1}[s0];"
          f"[1]aresample=48000,aformat=channel_layouts=stereo,adelay={int((4 + d0 + 6) * 1000)}|"
          f"{int((4 + d0 + 6) * 1000)}[s1];"
          f"[m][s0][s1]amix=inputs=3:duration=longest:normalize=0,atrim=0:{total:.2f}[a]")
    audio = os.path.join(outdir, "music_mix.m4a")
    subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", "-i", p0, "-i", p1,
                    "-f", "lavfi", "-i", music, "-filter_complex", fc, "-map", "[a]",
                    "-c:a", "aac", "-b:a", "192k", audio], check=True)
    video = os.path.join(outdir, "test_music.mp4")
    subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "gradients=s=1280x720:c0=0x2a1a3d:c1=0x7b2d5b:speed=0.01:r=30",
                    "-i", audio, "-shortest", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                    "-pix_fmt", "yuv420p", "-c:a", "copy", video], check=True)
    print(video, f"(đoạn 1: 4.0–{4 + d0:.1f}s có nhạc nền; nhạc riêng {4 + d0:.1f}–{10 + d0:.1f}s; "
                 f"đoạn 2 từ {10 + d0:.1f}s)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "samples")
