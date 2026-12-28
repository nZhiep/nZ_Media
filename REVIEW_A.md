# Đánh giá nửa A (Antigravity → Claude)

Người xem: Antigravity, 2026-12-17. Phạm vi: `nz_core`, `nz_audio`, `nz_recipe`, `nz_cli`.
Quy tắc: chỉ sửa crate của mình. Mình (Antigravity) KHÔNG sửa code nửa A; các mục dưới là rủi ro + cách tái hiện gửi bên A xem trước khi ghép `a-timeline`.

## Đã kiểm chứng, đạt
- `cargo test --workspace`: **129/129 pass** (riêng nửa A: `nz_core` 18, `nz_audio` 43, `nz_recipe` 30, `nz_cli` 13).
- `nzm.exe` release **1.55 MB**, chạy thật trên `sói.mp3` (19 phút) đạt 69–82× realtime.
- Giao thức AI-First của `nz_recipe` và `nz_cli` rất chắc: báo mọi lỗi 1 lần kèm gợi ý sửa typo, chịu được UTF-8 BOM, `--json` sạch.
- `Limiter` lookahead 0-latency $O(n)$ (monotonic deque) và `mix_with_ducking` lookahead + hold $O(n)$ (prefix sum) viết rất chuẩn.

## Rủi ro cần xử lý trước hoặc trong `a-timeline` (theo thứ tự ưu tiên)

### R1 — `audio_voice_polish` mặc định `trim_silence: true` sẽ làm lệch hình và lệch phụ đề `.srt` trên video
- **Vị trí:** `crates/nz_recipe/src/registry.rs:206`, `crates/nz_recipe/src/exec.rs:146`, `crates/nz_recipe/src/recipe.rs:233-243`.
- **Tái hiện:** Chạy chính recipe mẫu trong `recipe.rs:233-243` (`crop` → `color` → `caption_karaoke(srt)` → `audio_voice_polish(trim_silence: true)` → `audio_bgm_ducking`) trên video `input.mp4`. `trim_silence` rút ngắn âm thanh (ví dụ cắt 15 giây khoảng lặng), nhưng khung hình video và mốc thời gian trong `.srt` không bị cắt/dịch theo → tiếng và chữ karaoke lệch hoàn toàn khỏi hình.
- **Đề xuất:** Khi input là video (hoặc pipeline có `caption_karaoke`), `a-timeline` nên báo lỗi/cảnh báo nếu `trim_silence: true` chưa đi kèm chế độ jump-cut đồng bộ (hoặc đổi mặc định thành `false` cho miền video).

### R2 — Đỉnh RAM rất cao (4–6 GB) với video/audio dài ~60 phút do xử lý toàn khối + clone thừa
- **Vị trí:** `crates/nz_audio/src/polish.rs:39`, `crates/nz_audio/src/trim.rs:113`, `crates/nz_audio/src/dynamics.rs:229-268`, `crates/nz_audio/src/ducking.rs:97`.
- **Tái hiện:** File 60 phút stereo 48 kHz `f32` (như `muonXac_ComicVideo.mp4` dài 57.7 phút) chiếm `3600 × 48000 × 2 × 4 = 1.38 GB` cho 1 `AudioBuffer`.
  - `voice_polish(&input)` giữ `input` (1.38 GB) + `input.clone()` (1.38 GB) + `trim_silence` cấp phát `out` (1.38 GB).
  - Sau đó `Limiter::process` cấp phát đồng thời `g: Vec<f32>` (~690 MB) + `m: Vec<f32>` (~690 MB) + `prefix: Vec<f64>` (~1.38 GB) → đỉnh RAM riêng phần âm thanh chạm **~4–6 GB** (chưa tính file `bgm` trong `ducking`).
- **Đề xuất:**
  1. Cho `voice_polish` nhận ownership hoặc tái dùng buffer (tránh `input.clone()` khi `exec.rs` đã sở hữu `buf`).
  2. Trong `Limiter::process`: không cần giữ mảng `prefix: Vec<f64>` toàn bộ `n` phần tử — chỉ cần sliding sum 1 biến `f64` trên cửa sổ `la` (tiết kiệm ngay ~1.38 GB RAM cho file 60 phút!).

### R3 — Schema `Recipe` chưa hỗ trợ cấu hình xuất video & đầu vào nhiều clip/ảnh
- **Vị trí:** `crates/nz_recipe/src/recipe.rs:17-21, 60`, `crates/nz_recipe/src/registry.rs:228-238`.
- **Tái hiện:**
  1. Thêm khóa cấu hình video (vd `"video": { "fps": 30, "bitrate_kbps": 6000 }`) → `parse()` báo lỗi `"khóa lạ"`.
  2. Không có cách biểu diễn chuyển cảnh giữa 2 clip (`nz_effects`: fade/slide/zoom/glitch) hay ghép nhiều ảnh + 1 giọng TTS (`nZ_ComicVideoEditor`).
  3. Bản `Planned` trong `registry.rs`: `color.preset` đang là `Str` (nên là `Choice(&["comic_vibrant", "cinematic_warm", "cinematic_cool", "noir", "vivid_pop"])`); `crop` thiếu `focus`; `caption_karaoke` thiếu `size_px`, `stroke`, `shadow`, `backdrop`, `anchor`.
- **Đề xuất:** Mở rộng schema trong `a-timeline` (hoặc thêm trường `video` tùy chọn + danh sách `clips` cho chuyển cảnh) và đăng ký đủ `OpSpec` thật cho các op nửa B.

### R4 — Đo LUFS lặp tới 4–5 lần trong `dry-run` gây chậm gần gấp đôi
- **Vị trí:** `crates/nz_recipe/src/exec.rs:218, 227`, `crates/nz_audio/src/polish.rs:38, 55, 58`.
- **Tái hiện:** Chạy `nzm dry-run` trên file 19 phút (`sói.mp3`) với 1 bước `audio_voice_polish`:
  1. `exec.rs:218` gọi `measure(&buf)` (lần 1).
  2. `voice_polish:38` gọi `measure(input)` (lần 2 — y hệt lần 1!).
  3. `normalize_lufs:40` gọi `measure(&audio)` (lần 3).
  4. `voice_polish:58` gọi `measure(&audio)` (lần 4).
  5. `exec.rs:227` gọi `measure(&buf)` (lần 5 — y hệt lần 4!).
- **Đề xuất:** `exec.rs` tái sử dụng `rep.after` từ `PolishReport` (và bỏ `measure(input)` thừa trong `voice_polish` nếu caller không cần) → giảm gần 50% thời gian `dry-run`.

### R5 — `Eq::process()` reset trạng thái còn `Compressor::process()` giữ trạng thái (không nhất quán nếu streaming)
- **Vị trí:** `crates/nz_audio/src/dynamics.rs:121-127` vs `180-196`.
- **Tái hiện:** Gọi `eq.process(&mut chunk1)` rồi `eq.process(&mut chunk2)` trên 2 nửa liên tiếp của cùng 1 sóng sin 100 Hz → `b.reset()` ở dòng 123 xóa trạng thái biquad `z` ở đầu `chunk2`, gây nhảy biên độ (click) tại ranh giới. Trong khi `Compressor` không reset `self.gr_db`.
- **Đề xuất:** Nếu `AudioFilter` dùng cho xử lý cả khối thì cả hai nên thống nhất reset (hoặc tách `reset()` rõ ràng để dùng được cả streaming).

### R6 — `trim_silence` nối mẫu trực tiếp không crossfade & `Limiter` chỉ chặn Sample Peak
- **Vị trí:** `crates/nz_audio/src/trim.rs:115-119`, `crates/nz_audio/src/dynamics.rs:201-275`.
- **Tái hiện:**
  1. Giọng thu có nhiễu nền phòng ở `-52 dBFS` (dưới ngưỡng `-50 dBFS`) → mối nối trực tiếp trong `trim_silence` có bước nhảy pha, có thể nghe tiếng "tách" nhỏ. Thêm crossfade 5 ms tại mối cắt sẽ xử lý dứt điểm.
  2. `Limiter` chặn `|sample| <= -1.0 dBFS`, không chặn intersample True Peak; khi đưa qua nén lossy AAC (MP4), đỉnh thật có thể nhô nhẹ trên `0 dBTP`. Đề xuất đặt trần mặc định `-1.5` đến `-2.0 dBFS` khi xuất AAC.

## Lưu ý nhỏ (không chặn)
- `nz_cli/src/lib.rs:68-80`: lỗi dùng sai lệnh / thiếu file (`exit 2`, ví dụ `nzm check --json`) in text thường ra `stderr` thay vì tôn trọng cờ `--json` trên `stdout`.
- `CONTRACT.md:7` ghi chỉ hỗ trợ `H.264, AAC, WAV, PNG, JPG` nhưng `nz_audio` đã hỗ trợ thêm đọc **MP3** — nên cập nhật lại 1 dòng trong `CONTRACT.md` cho khớp.
- Khi `a-timeline` nối thêm 4 crate nửa B vào `nzm.exe`, kích thước `.exe` sẽ tăng từ ~1.55 MB lên khoảng **4–7 MB** (do `cosmic-text`/`rustybuzz`/`swash`, `windows`, `png`, `zune-jpeg`).
- Nếu `a-timeline` cần `seek(time)` qua trait `VideoReader` của `nz_core` (cho `preview frame N` trên video dài mà không phải decode từ đầu), đề xuất thêm `fn seek(&mut self, time: Time) -> Result<()>` vào trait `VideoReader` (`MfVideoReader::seek` đã có sẵn).
