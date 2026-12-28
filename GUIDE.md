# nZ_Media — Hướng dẫn Chi tiết: Sử dụng, Gọi lệnh & Nhúng vào Ứng dụng

> **nZ_Media** là bộ động cơ xử lý **Ảnh + Chữ tiếng Việt + Âm thanh + Hiệu ứng + Video MP4 (H.264/AAC)** viết bằng **Rust**, đóng gói thành **1 file `nzm.exe` duy nhất (~3.8 MB)**, **0 phụ thuộc runtime** (không cần cài FFmpeg, Python, ImageMagick hay DLL ngoài), thiết kế chuẩn **AI-First** cho người và AI cùng vận hành trên Windows.

---

## Hoạt hình 2D • bản thử A9

[Chọn giọng cho từng vai và cảm xúc cho từng câu](examples/mai/a9/A9.md). Bản Windows A9 kèm ứng dụng `NZM-Voice/NZM-Voice.exe`. Dùng `nzm voice list --json` để xem danh sách. Chạy `nzm voice examples/mai/a9/voices.json` trước khi ghép bằng `nzm film examples/mai/a9/film.json`. Dự án cũ dùng lệnh cũ như trước.


[Mai dậy muộn](examples/mai/A8.md) có tám cảnh 1080p30. Lệnh `nzm film examples/mai/film.json --json` ghép các cảnh độc lập và mã hóa tiếng tổng một lượt. Có thể thay từng phần bằng timeline JSON, dùng `--cache` để giữ MP4 của cảnh chưa đổi. Mẫu Mai có bộ vẽ Python riêng nếu cần chỉnh chuyển động.


[Dựng hai tập và thử thay một câu thoại](examples/bong/A7.md) bằng `nzm batch examples/bong/batch-a7.json --cache out/cache`. Có thể thêm `--cache out/cache` cho từng lệnh `run`, `dry-run` hoặc `preview` trên timeline. Bộ đệm lưu lịch miệng theo nội dung câu. Video vẫn được dựng đầy đủ.

[Xem Bông và Gấu tập thể dục](examples/bong/A6.md). Dùng [story-a6.json](examples/bong/story-a6.json) để thử hai nhân vật dùng chung [thư viện động tác](examples/bong/a6/motions.json). Xem khớp và vòng chân trụ bằng `preview --at 5.3 --debug-rig`. Tệp A1–A5 không cần bổ sung xương.

[Xem phim, chấm 20 câu và chỉnh từng âm](examples/bong/A5.md). Bản A5 đọc tệp `visemes` tùy chọn trong câu thoại hoặc `lip_sync`. Mốc tay ghi đè mốc tự động tại đúng khoảng cần sửa. Các đoạn trống vẫn nhép theo âm lượng. Dùng [mẫu hai người nói](examples/bong/story-a5.json) hoặc [mẫu một đường giọng](examples/bong/a5/panel-a5.json).

[Bông và Cáo Nhỏ đếm táo](examples/bong/A4.md) minh họa hai cảnh, tám câu thoại riêng, hướng nhìn về bạn diễn và một con bướm bay qua chuyển cảnh. Dùng [story-a4.json](examples/bong/story-a4.json) với bản A4. Khi có `audio.clips`, đặt từng tệp theo thời gian gốc và bỏ `voice` cùng `lip_sync` thủ công.

Xem [hướng dẫn A2 với ba khẩu hình](examples/bong/A2.md) hoặc [cảnh A1 dùng miệng tĩnh](examples/bong/README.md). [Bản thử A3](examples/bong/A3.md) chạy được cả hai mẫu trên CPU và D3D11. Từ 1.000.000 pixel, `auto` ưu tiên GPU thật nếu mở được thiết bị. Chọn `--backend cpu` để dựng lại khi gặp lỗi driver. Lệnh `preview --debug-rig` hiển thị điểm neo và tư thế.

## Mục lục
1. [Tổng quan kiến trúc & Phạm vi hỗ trợ](#1-tổng-quan-kiến-trúc--phạm-vi-hỗ-trợ)
2. [Build & Kiểm thử từ mã nguồn](#2-build--kiểm-thử-từ-mã-nguồn)
3. [Cách dùng dòng lệnh `nzm.exe` (CLI)](#3-cách-dùng-dòng-lệnh-nzmexe-cli)
4. [Cách viết file Recipe Âm thanh (`pipeline`)](#4-cách-viết-file-recipe-âm-thanh-pipeline)
5. [Cách viết file Timeline Video (`scenes`)](#5-cách-viết-file-timeline-video-scenes)
6. [Cách gọi & nhúng vào ứng dụng khác (Python, PowerShell, AI Agent, Rust)](#6-cách-gọi--nhúng-vào-ứng-dụng-khác)
7. [Lỗi thường gặp & Lưu ý kỹ thuật quan trọng](#7-lỗi-thường-gặp--lưu-ý-kỹ-thuật-quan-trọng)

---

## 1. Tổng quan kiến trúc & Phạm vi hỗ trợ

### Bản đồ 9 crate trong workspace `C:\nZ_system\nZ_Media`

| Crate | Vai trò | Hiệu năng thực tế (release CPU) |
|---|---|---|
| `nz_core` | Hợp đồng chung (0 phụ thuộc ngoài): `Frame` (RGBA8 straight alpha), `AudioBuffer` (f32 stereo 48 kHz), `TextLayer`, `Time` (`i64` µs), `Rational`, trait `Filter` / `FrameTransform` / `AudioFilter` / `VideoReader` / `VideoWriter`, chuyển màu BT.709 | — |
| `nz_audio` | Đọc/ghi WAV, đọc MP3 (`symphonia`), resample (`rubato`), cắt khoảng lặng có crossfade 5 ms, chuẩn hóa LUFS (`ebur128`), EQ giọng, Compressor, Limiter lookahead $O(n)$, Auto-ducking nhạc nền | **69–82× realtime** (file 19 phút polish ~17s) |
| `nz_image` | Đọc/ghi PNG & JPG (`png`, `zune-jpeg`, `jpeg-encoder`), `CropRect`, `CropRatio` (9:16, 16:9, 1:1), `ResizeLanczos`, `FitCanvas` (hậu cảnh mờ), `ColorAdjust`, `Sharpen`, `Lut3D` (`.cube`), 5 `ColorPreset`, `Vignette`, `RoundedCorners`, `BorderFrame`, `GaussianBlur` | 1080p: crop **0.9 ms**, color **12.6 ms**, Lanczos **30.7 ms** |
| `nz_text` | Vẽ chữ tiếng Việt bằng `cosmic-text`/`swash` (đúng OpenType GPOS cho dấu ghép `ế ộ ử ữ ậ ệ ổ ừ`), viền (stroke), bóng đổ, hộp nền bo góc, parser `.srt` bền bỉ (lọc thẻ HTML/ASS, chịu lỗi từng cue) + karaoke từng từ | 1080p: plain **8.1 ms**, full karaoke **~30–50 ms** (trong timeline có cache còn **~1 ms**) |
| `nz_effects` | `KenBurns`, `CameraShake`, `FadeToColor`, `GlitchFilter` + chuyển cảnh 2 khung (`CrossFade`, `SlideTransition`, `ZoomTransition`, `GlitchTransition`) tối ưu SWAR số nguyên 8-bit & Q16 | 1080×1920: fade **1.8 ms**, slide **1.7 ms**, glitch **1.8 ms**, Ken Burns **5.2 ms**, zoom **5.9 ms**, shake **6.2 ms** |
| `nz_videoio_mf` | Backend Windows Media Foundation cho `VideoReader` & `VideoWriter` (MP4 H.264 + AAC), đổi màu chuẩn BT.709/BT.601 (cả dải Limited lẫn Full), giữ nguyên VFR `pts`, hỗ trợ `seek()`, có `Drop` tự `Finalize()` best-effort | 720p encode **179.7 fps**; 1080p decode+reencode **~50 fps**, A/V sync 120s lệch **0.0 ms** |
| `nz_recipe` | Bộ đọc/kiểm lỗi Recipe JSON (`Registry`, `OpSpec`, JSON Schema draft-07), báo mọi lỗi một lần kèm đường dẫn & gợi ý sửa typo, chạy `dry-run` / `run` âm thanh | — |
| `nz_timeline` | Dựng video streaming đa cảnh (ảnh + clip video + chuyển cảnh + chữ karaoke cache + âm thanh) bằng đường ống 2 luồng `dựng khung \| mã hóa H.264` | Video 1080×1920 13.5s (405 khung) dựng **~16s** (trước tối ưu `nz_effects`), sau tối ưu nhanh hơn nữa |
| `nz_cli` | File thực thi duy nhất `nzm.exe` (logic nằm trong lib `nz_cli::main_with`, có thể gọi lại từ Rust) | Release **`~3.83 MB`** |

### Định dạng hỗ trợ (chặt chẽ)
- **Video:** `.mp4` (đọc thêm `.m4v`, `.mov` nếu chứa H.264 + AAC; ghi `.mp4` H.264 + AAC).
- **Âm thanh:** đọc `.wav`, `.mp3`; ghi `.wav` (PCM 16-bit / Float32) hoặc AAC trong `.mp4`.
- **Ảnh:** đọc/ghi `.png`, `.jpg` / `.jpeg`.
- **Phụ đề & Font:** `.srt` (tự xử lý BOM, `\r\n`, lọc thẻ `<i>`, `{\an8}`), `.ttf` / `.otf` hoặc tên font hệ thống Windows.
- **Định dạng ngoài danh sách trên** (MKV, WebM, HEVC/H.265, AV1, WebP, GIF, OGG, 5.1…) trả về `Error::Unsupported` gọn gàng.

---

## 2. Build & Kiểm thử từ mã nguồn

### Yêu cầu môi trường (chỉ cần lúc build, máy chạy `.exe` KHÔNG cần cài gì)
- **Windows 10/11 (x64)**
- **Rust** (`cargo`, `rustc` — đã kiểm chứng trên `1.100.0`)
- **Visual Studio Build Tools 2022** với workload **"Desktop development with C++"** (cần `link.exe` của MSVC)
- Chạy lệnh từ **PowerShell** hoặc **Developer Command Prompt** *(KHÔNG dùng Git Bash vì `link` của coreutils đè lên `link.exe`)*.

### Lệnh build & test
```powershell
cd C:\nZ_system\nZ_Media

# 1. Kiểm tra cảnh báo toàn bộ 9 crate
cargo clippy --workspace --all-targets -- -D warnings

# 2. Chạy toàn bộ unit test + integration test (155 test, tự đủ không cần file ngoài)
cargo test --workspace

# 3. Build 1 file thực thi duy nhất (tối ưu LTO fat + strip)
cargo build --release -p nz_cli
# Kết quả: C:\nZ_system\nZ_Media\target\release\nzm.exe (~3.8 MB)
```

---

## 3. Cách dùng dòng lệnh `nzm.exe` (CLI)

`nzm.exe` tự động phân biệt **Recipe âm thanh** (JSON có khóa `"pipeline"`) và **Timeline video** (JSON có khóa `"scenes"`).

### Danh sách lệnh đầy đủ

| Lệnh | Mục đích |
|---|---|
| `nzm check <file.json>` | Kiểm cú pháp, tham số, phạm vi và sự tồn tại của file tham chiếu — báo **mọi lỗi 1 lần** kèm gợi ý sửa typo |
| `nzm dry-run <file.json>` | Chạy thật trong bộ nhớ (đo LUFS, dựng thử khung mẫu, ước lượng thời gian), **KHÔNG ghi file** |
| `nzm run <file.json>` | Chạy và xuất file kết quả (`.wav` với recipe, `.mp4` với timeline) |
| `nzm preview <timeline.json> --at <giây> --out <anh.png>` | Dựng đúng 1 khung tại mốc `<giây>` ra file PNG để người hoặc AI tự kiểm bố cục chữ/màu |
| `nzm schema` | In JSON Schema (draft-07) của recipe để đưa cho AI |
| `nzm ops` | In danh sách toàn bộ op, tham số, phạm vi và mặc định (Markdown) |
| `nzm timeline` | In ví dụ mẫu + toàn bộ quy tắc của file timeline JSON |
| `nzm info <file.wav\|mp3>` | Đo thời lượng, độ lớn LUFS, đỉnh thật (dBTP) và đỉnh mẫu (dBFS) |
| `nzm bench [số_phút]` | Đo tốc độ DSP âm thanh trên tín hiệu tổng hợp (mặc định 5 phút) |
| `nzm version` | In phiên bản `nzm` |

### Tùy chọn & Mã thoát (Exit Code)
- `--json`: **MỌI kết quả, kể cả lỗi dùng sai lệnh**, đều in ra **1 object JSON trên `stdout`** có trường `"ok": true | false`.
- `--no-measure`: Bỏ bước đo LUFS sau từng op (chạy nhanh hơn trên file âm thanh dài).
- `--at <giây>`, `--out <file.png>`: Dùng cho lệnh `preview`.
- **Mã thoát:**
  - `0`: Thành công
  - `1`: Lỗi recipe/timeline hoặc lỗi xử lý file
  - `2`: Dùng sai cú pháp lệnh / thiếu tham số

### Quy trình chuẩn 4 bước (khuyên dùng)
```powershell
# Bước 1: Kiểm lỗi cấu trúc & đường dẫn file
.\nzm.exe check du_an.json

# Bước 2: Chạy nháp đo thông số & ước lượng thời gian (không ghi đĩa)
.\nzm.exe dry-run du_an.json

# Bước 3 (nếu là timeline video): Xuất 1 ảnh kiểm tra chữ/màu tại giây thứ 2.5
.\nzm.exe preview du_an.json --at 2.5 --out preview.png

# Bước 4: Xuất file thật
.\nzm.exe run du_an.json
```

---

## 4. Cách viết file Recipe Âm thanh (`pipeline`)

Dùng để xử lý giọng đọc từ `nZ_vi_tts` / thu âm (`.wav`, `.mp3`) và xuất ra `.wav`.
Đường dẫn tương đối trong JSON được tính **so với thư mục chứa file JSON** (hỗ trợ cả file UTF-8 có BOM do PowerShell 5.1 / Notepad tạo ra).

### Ví dụ hoàn chỉnh (`audio_recipe.json`)
```json
{
  "name": "Xu ly giong TTS + nhac nen",
  "input": "giong_tho.mp3",
  "pipeline": [
    {
      "op": "audio_voice_polish",
      "trim_silence": true,
      "eq": true,
      "compress": true,
      "target_lufs": -16.0,
      "ceiling_db": -1.5
    },
    {
      "op": "audio_bgm_ducking",
      "file": "nhac_nen.mp3",
      "duck_db": -14.0,
      "bgm_gain_db": -6.0,
      "loop": true
    }
  ],
  "output": "out/giong_sach.wav"
}
```

### 7 Op âm thanh chạy trực tiếp trong Recipe

| Op | Chức năng | Tham số chính (mặc định) |
|---|---|---|
| `audio_trim_silence` | Cắt lặng đầu/cuối, rút khoảng nghỉ dài ở giữa (có crossfade 5 ms chống tiếng tách) | `threshold_db` (-50), `min_silence_ms` (250), `pad_ms` (100), `max_gap_ms` (450, `0` = giữ nguyên) |
| `audio_normalize_lufs` | Chuẩn hóa độ lớn theo EBU R128 | `target_lufs` (-16.0) |
| `audio_eq_voice` | EQ giọng đọc (cắt ù 80Hz, ấm 180Hz, rõ chữ 3kHz, dịu âm xì 9kHz) | *(không có tham số)* |
| `audio_compress` | Nén động học làm đều giọng | `threshold_db` (-20), `ratio` (3.0), `attack_ms` (8), `release_ms` (140), `knee_db` (8), `makeup_db` (0) |
| `audio_limiter` | Limiter lookahead chặn đỉnh mẫu | `ceiling_db` (-1.5) |
| `audio_voice_polish` | Chuỗi gộp: cắt lặng → EQ → nén → LUFS → limiter | `trim_silence` (true), `eq` (true), `compress` (true), `target_lufs` (-16), `ceiling_db` (-1.5) |
| `audio_bgm_ducking` | Trộn nhạc nền tự hạ khi có giọng (lookahead + hold + limiter sau trộn) | `file` *(bắt buộc)*, `duck_db` (-14), `threshold_db` (-45), `attack_ms` (60), `release_ms` (500), `hold_ms` (250), `lookahead_ms` (100), `bgm_gain_db` (0), `loop` (true), `ceiling_db` (-1.5) |

---

## 5. Cách viết file Timeline Video (`scenes`)

Dùng để ghép **nhiều ảnh truyện tranh + clip video + hiệu ứng + chuyển cảnh + phụ đề karaoke tiếng Việt + giọng/nhạc nền** thành 1 file `.mp4` (H.264 BT.709 + AAC 48 kHz stereo).

### Ví dụ hoàn chỉnh (`comic_short.json`)
```json
{
  "name": "Tap 1 - Doan mo dau",
  "output": "out/tap1_9_16.mp4",
  "video": {
    "width": 1080,
    "height": 1920,
    "fps": 30,
    "video_bitrate_kbps": 6000,
    "audio_bitrate_kbps": 128,
    "background": "blur"
  },
  "audio": {
    "voice": "giong_da_cat_lang.wav",
    "pipeline": [
      { "op": "audio_voice_polish", "trim_silence": false, "target_lufs": -16.0 },
      { "op": "audio_bgm_ducking", "file": "bgm.mp3", "duck_db": -14.0, "bgm_gain_db": -8.0 }
    ]
  },
  "captions": {
    "srt": "phu_de.srt",
    "font": "C:\\Windows\\Fonts\\arialbd.ttf",
    "size_px": 56,
    "color": "#FFFFFF",
    "highlight": "#FFD700",
    "karaoke": true,
    "stroke_px": 4,
    "y": 0.86,
    "max_width": 0.88,
    "backdrop": true
  },
  "scenes": [
    {
      "image": "tranh_01.png",
      "duration": 4.0,
      "fit": "contain",
      "effects": [
        { "op": "color", "preset": "comic_vibrant" },
        { "op": "ken_burns", "start_scale": 1.0, "end_scale": 1.18, "from_x": 0.5, "to_x": 0.5 },
        { "op": "fade_in", "duration": 0.4, "color": "#000000" }
      ]
    },
    {
      "image": "tranh_02.jpg",
      "duration": 4.5,
      "fit": "cover",
      "transition_in": { "type": "slide_left", "duration": 0.5 },
      "effects": [
        { "op": "vignette", "strength": 0.35, "softness": 0.5 },
        { "op": "camera_shake", "amplitude_px": 18, "start": 0.6, "duration": 0.5 }
      ]
    },
    {
      "video": "clip_hanh_dong.mp4",
      "from": 12.0,
      "duration": 5.5,
      "fit": "cover",
      "transition_in": { "type": "zoom_in", "duration": 0.4 },
      "effects": [
        { "op": "fade_out", "duration": 0.5 }
      ]
    }
  ]
}
```

### Bảng tham chiếu nhanh các mục trong Timeline

- **`video`** *(tùy chọn, mặc định 1080×1920 @ 30fps, 6000/128 kbps, nền `"blur"`)*:
  - `width`, `height`: số chẵn trong `16..=8192`.
  - `fps`: số nguyên `1..=120`, hoặc `23.976`, `29.97`, `59.94`.
  - `video_bitrate_kbps`: `200..=100000`; `audio_bitrate_kbps`: `96..=192` (tự làm tròn về 96/128/160/192).
  - `background`: `"blur"` (hậu cảnh mờ) hoặc mã màu `"#RRGGBB"` / `"#RRGGBBAA"`.
- **`scenes[]`** *(bắt buộc ≥ 1 cảnh)*:
  - Chọn **`image`** (`.png`/`.jpg`) HOẶC **`video`** (`.mp4`/`.m4v`/`.mov`, kèm `from` giây bắt đầu trong clip, mặc định `0`).
  - `duration`: giây (`0.1..=36000`).
  - `fit`: `"cover"` (cắt đầy khung, mặc định) hoặc `"contain"` (giữ nguyên toàn ảnh trên nền `video.background`).
  - `transition_in` *(chỉ từ cảnh thứ 2 trở đi)*: `{ "type": "...", "duration": 0.5 }` với `type` là một trong: `fade`, `slide_left`, `slide_right`, `slide_up`, `slide_down`, `zoom_in`, `zoom_out`, `glitch`. Chuyển cảnh chồng 2 cảnh đúng `duration` giây (`start[k] = end[k-1] - duration`).
  - `effects[]`:
    - `color`: chọn `preset` (`comic_vibrant`, `cinematic_warm`, `cinematic_cool`, `noir`, `vivid_pop`) HOẶC tham số rời (`brightness`, `contrast`, `saturation`, `gamma`, `temperature`).
    - `vignette`: `strength` (0..1), `softness` (0.05..1).
    - `blur`: `radius` (0.5..64).
    - `ken_burns`: `start_scale`, `end_scale`, `from_x`, `from_y`, `to_x`, `to_y`, `start`, `duration`.
    - `camera_shake`: `amplitude_px` (0..400), `start`, `duration` (0.05..60).
    - `fade_in` / `fade_out`: `duration` (0.05..60), `color` (`"#000000"`).
- **`captions`** *(tùy chọn)*: `srt` *(bắt buộc)*, `font` (tên font hoặc đường dẫn `.ttf`/`.otf`), `size_px` (56), `color` (`#FFFFFF`), `highlight` (`#FFD700`), `karaoke` (`false`/`true`), `stroke_px` (4), `x` (0.5, tâm ngang theo tỉ lệ khung), `y` (0.88), `anchor` (`bottom` = `y` là đáy khối chữ, mặc định; `center` = `y` là tâm khối chữ), `max_width` (0.9), `backdrop` (`false`/`true`).
- **`overlays`** *(tùy chọn, mảng)*: dán ảnh (logo/icon PNG, có thể trong suốt) lên hình để che vật chuyển động hoặc đóng dấu kênh. Mỗi phần tử: `image` *(bắt buộc)*, `start`/`end` *(giây, bắt buộc)*, `opacity` (1.0), và vị trí là MỘT trong hai: `x`,`y`,`w`,`h` (đứng yên; điểm ảnh, góc trên trái) HOẶC `path`: mảng mốc `[t, x, y, w, h]` với `t` tăng dần (nội suy tuyến tính giữa mốc, ngoài hai đầu giữ mốc đầu/cuối; ảnh co về `w x h` ở mỗi khung bằng Lanczos có nhân alpha trước nên không viền đen). Thứ tự vẽ: hình -> `erase_regions` -> `overlays` -> `captions` (phụ đề luôn nằm trên cùng). CPU và GPU cho kết quả khớp.
- **`audio`** *(tùy chọn)*: `voice` (`.wav`/`.mp3`) + `pipeline` (dùng cùng op như Recipe âm thanh, **TRỪ `audio_trim_silence` và `trim_silence: true`** vì sẽ làm lệch hình & phụ đề) + `jump_cut` (tùy chọn): `true` hoặc `{ "threshold_db": -50, "min_silence_ms": 250, "pad_ms": 100, "max_gap_ms": 450, "srt_out": "ra/phu_de_da_cat.srt" }` — cắt lặng giọng và cắt luôn hình + chữ karaoke theo cùng các đoạn đó (xem `audio.jump_cut` trong CONTRACT.md).
  - *Lưu ý:* Tiếng gốc của clip `scenes[].video` KHÔNG được trộn vào — toàn bộ âm thanh đầu ra đi từ `audio.voice`. Tổng thời lượng video = `max(hình, giọng)`.

---

## 6. Cách gọi & nhúng vào ứng dụng khác

### Cách A — Nhúng vào app Python (khuyên dùng cho `nZ_ComicVideoEditor`, `nZ_CaptionVideo`, `nZ_vi_tts`)

Chỉ cần đặt 1 file `nzm.exe` đi kèm app rồi gọi qua `subprocess` với cờ `--json`:

```python
import json
import subprocess
from pathlib import Path

NZM_EXE = Path(r"C:\nZ_system\nZ_Media\target\release\nzm.exe")


def run_nzm(args: list[str]) -> dict:
    """Gọi nzm.exe ở chế độ --json. Luôn trả dict có khóa 'ok'."""
    cmd = [str(NZM_EXE), *args, "--json"]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    data = json.loads(proc.stdout)
    if proc.returncode != 0 or not data.get("ok"):
        raise RuntimeError(f"nzm lỗi (code={proc.returncode}): {json.dumps(data, ensure_ascii=False)}")
    return data


# Ví dụ 1: Kiểm lỗi timeline trước khi chạy
check = run_nzm(["check", "comic_short.json"])

# Ví dụ 2: Xuất khung preview kiểm tra bố cục chữ tại giây thứ 2.0
run_nzm(["preview", "comic_short.json", "--at", "2.0", "--out", "preview.png"])

# Ví dụ 3: Render thật (đọc báo cáo thời gian, số khung, LUFS...)
result = run_nzm(["run", "comic_short.json"])
print("Xong:", result["report"]["output"], result["report"]["elapsed_ms"], "ms")
```

### Cách B — Cho AI Agent khác tự vận hành `nzm.exe` (Giao thức AI-First)

Đưa đoạn hướng dẫn ngắn sau vào prompt của bất kỳ AI nào:
1. Chạy `nzm ops` (hoặc `nzm schema`) và `nzm timeline` để lấy đúng tên op + tham số.
2. Sinh file JSON (recipe hoặc timeline).
3. Chạy `nzm check <file.json> --json` — nếu `ok: false`, đọc mảng `issues` (có `path` và gợi ý typo) để tự sửa trong 1 lượt.
4. Nếu là video: chạy `nzm preview <file.json> --at <giây> --out preview.png --json`, mở ảnh kiểm tra chữ/màu, rồi mới chạy `nzm run <file.json> --json`.

### Cách C — Nhúng trực tiếp trong dự án Rust

#### C.1. Gọi toàn bộ CLI trong bộ nhớ (không cần spawn tiến trình)
```rust
// Cargo.toml: nz_cli = { path = "../nZ_Media/crates/nz_cli" }
let args: Vec<String> = ["run", "comic_short.json", "--json"]
    .into_iter().map(String::from).collect();
let (mut out, mut err) = (Vec::new(), Vec::new());
let code = nz_cli::main_with(&args, &mut out, &mut err);
assert_eq!(code, 0);
```

#### C.2. Gọi lẻ từng crate theo nhu cầu

**Xử lý ảnh + chữ tiếng Việt (`nz_image` + `nz_text`):**
```rust
use nz_core::{Anchor, Ctx, Filter, FrameTransform, Placement, Rational, Rgba, Stroke, TextLayer, Time};
use nz_image::{load_image, save_png, ColorPreset, CropFocus, CropRatio, ResizeLanczos};
use nz_text::{parse_srt_with_warnings, srt_to_layers, TextOverlay};

let ctx = Ctx { time: Time::from_secs_f64(1.5), frame_index: 45, fps: Rational::new(30, 1)? };
let raw = load_image("tranh.png")?;
let cropped = CropRatio::vertical_9_16(CropFocus::Center).apply(&raw, &ctx)?;
let mut frame = ResizeLanczos::new(1080, 1920)?.resize(&cropped)?;
ColorPreset::ComicVibrant.apply(&mut frame, &ctx)?;

let (cues, _warnings) = parse_srt_with_warnings(&std::fs::read_to_string("vi.srt")?);
let mut tmpl = TextLayer::new("", r"C:\Windows\Fonts\arialbd.ttf", 56.0);
tmpl.highlight = Some(Rgba::from_hex("#FFD700")?);
tmpl.stroke = Some(Stroke { width_px: 4.0, color: Rgba::BLACK });
tmpl.placement = Placement { x: 0.5, y: 0.86, anchor: Anchor::BottomCenter, max_width: Some(0.88) };
TextOverlay::new(srt_to_layers(&cues, &tmpl)).apply(&mut frame, &ctx)?;

save_png(&frame, "out.png")?;
```

**Đọc/ghi MP4 trực tiếp (`nz_videoio_mf`):**
```rust
use nz_core::{AudioBuffer, Rational, VideoOptions, VideoReader, VideoWriter, SAMPLE_RATE};
use nz_videoio_mf::{MfVideoReader, MfVideoWriter};

let mut reader = MfVideoReader::open("in.mp4")?;
let info = reader.info().clone();
let opts = VideoOptions {
    width: info.width, height: info.height, fps: info.fps,
    video_bitrate_kbps: 6000, audio_bitrate_kbps: 128,
};
let mut writer: Box<dyn VideoWriter> = Box::new(MfVideoWriter::create("out.mp4", opts, info.has_audio)?);

let mut audio_written = 0usize;
while let Some(frame) = reader.read_frame()? {
    let pts = frame.pts;
    writer.write_frame(&frame)?;
    // BẮT BUỘC ghi xen kẽ audio theo khung hình để không kẹt bộ đệm MP4 muxer!
    if info.has_audio {
        let target = AudioBuffer::frame_at(pts);
        while audio_written < target {
            let Some(chunk) = reader.read_audio((target - audio_written).min(4800))? else { break };
            audio_written += chunk.frames();
            writer.write_audio(&chunk)?;
        }
    }
}
writer.finish()?; // Bắt buộc gọi để ghi moov atom hoàn chỉnh
```

---

### 6.x Đã nhúng trong nZ System: nZ VN Speker (TTS)

- **Cài vào system (thư viện dùng chung `nz-media`):** nzm là gói dùng chung kiểu `native-bin` của manager (`catalog.SHARED_PACKS["nz-media"]`), cài một lần vào `shared\nz_media\` cho mọi app dùng. `nz runtime install nz-media` (hoặc nút Cài trong tab Thư viện dùng chung của giao diện nZ System) chạy `cargo build --release -p nz_cli`, đưa `nzm.exe` vào `nZ_Media\dist\` rồi chép sang `shared\nz_media\` (kèm `VERSION.txt`) và tạo lệnh `bin\nzm.bat`. Sửa mã Rust xong thì cài lại: `nz runtime install nz-media --force` (nút "Cài lại"); gỡ: `nz runtime uninstall nz-media`. Cài nZ VN Speker với thành phần "Hậu kỳ âm thanh nzm" (mặc định bật) thì gói tự được cài kèm; không dựng được (máy không có Rust và chưa có `dist\nzm.exe`) thì chỉ cảnh báo, TTS vẫn cài và dùng luồng hiện tại. App tìm nzm theo thứ tự: env `NZM_EXE` → `shared\nz_media\nzm.exe` → `bin\nzm.exe` → PATH.
- **Cách nhúng:** `sources/nZ_vi_tts/nzm_post.py` ghi từng đoạn tiếng ra WAV tạm, chạy `nzm run` với recipe `audio_trim_silence` + `audio_voice_polish` (cắt lặng → EQ → nén → -16 LUFS → limiter), đọc WAV 48 kHz kết quả rồi mã hóa MP3 như cũ. Mỗi đoạn một lần gọi (~40–90 ms).
- **Công tắc `classic | nzm`:** ô "Hậu kỳ" trên GUI (lưu `post_engine` trong `data/settings.json`), `cli.py --post`, env `NZ_TTS_POST`. `classic` giữ nguyên luồng Python cũ. Cache của hai luồng tách khóa (`+nzm`).
- **An toàn:** thiếu nzm thì ô chọn bị khóa; nzm lỗi/đoạn <0,15 s thì đoạn đó tự lùi về `classic`, lỗi in ra stderr một lần. Mức to nhỏ đổi bằng env `NZ_TTS_LUFS`.
- **Số đo (24 đoạn giọng thật):** độ lệch độ lớn giữa các đoạn 1,59 dB (classic) → 0,30 dB (nzm); xử lý 117 → 217 ms/đoạn.

## 7. Lỗi thường gặp & Lưu ý kỹ thuật quan trọng

| Tình huống / Lỗi | Nguyên nhân & Cách xử lý |
|---|---|
| `audio_trim_silence ... timeline không cho dùng` | Timeline cấm cắt lặng giọng vì sẽ làm giọng ngắn hơn hình và lệch phụ đề `.srt`. **Cách làm đúng:** bật `audio.jump_cut` (cắt giọng + hình + phụ đề cùng lúc); hoặc chạy 1 recipe âm thanh riêng để cắt lặng giọng trước → tạo/khớp `.srt` theo giọng đã cắt → mới đưa vào timeline với `trim_silence: false`. |
| `H.264 cần width và height chẵn` | Chuẩn NV12 4:2:0 của H.264 yêu cầu kích thước chẵn (ví dụ `1080×1920`, không dùng `1081×1920`). |
| `chưa hỗ trợ: container .mkv / codec HEVC` | `nZ_Media` chỉ nhận MP4 (H.264 + AAC), WAV, MP3 (đọc), PNG, JPG. File định dạng lạ cần chuyển sơ sang H.264/AAC trước. |
| Tự gọi `MfVideoWriter` bị treo khi ghi file dài | Đẩy quá nhiều khung hình video trước mà không đẩy audio khiến MP4 muxer chờ luồng audio. Luôn **ghi xen kẽ `write_frame` và `write_audio`** (writer sẽ in cảnh báo ra `stderr` nếu video chạy trước audio > 2s). |
| Quên gọi `writer.finish()` | `MfVideoWriter` có `Drop` tự gọi `Finalize()` best-effort kèm cảnh báo để cứu file không hỏng, nhưng code chuẩn vẫn **nên gọi `writer.finish()?`** để bắt được lỗi ghi đĩa. |
| File âm thanh quá dài (≥ 60 phút) ăn nhiều RAM | Toàn bộ luồng âm thanh được nạp `f32` stereo 48 kHz trong RAM (~1.38 GB cho 60 phút) để đo LUFS & lookahead ducking chính xác. Còn hình video được dựng **streaming từng khung** (~32 MB cho hàng đợi 4 khung 1080×1920). |
| Muốn tăng tốc GPU (RTX 4060 / 5060) | Xem [CONTRACT.md](CONTRACT.md) (mục Quyết định GPU `wgpu` DX12 + MF phần cứng) và [ROADMAP_V2.md](ROADMAP_V2.md) — đường CPU hiện tại luôn được giữ làm fallback chuẩn. |
