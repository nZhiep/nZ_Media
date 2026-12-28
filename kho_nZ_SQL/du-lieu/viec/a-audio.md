---
ten: nz_audio: WAV IO, cắt khoảng lặng, LUFS, EQ+compressor, ducking
trang_thai: xong
uu_tien: 2
nguoi_lam: @nguoi/claude
thuoc: @muc_tieu/chang-2-am-thanh
phu_thuoc: [@viec/a-core]
thu_muc: nZ_Media/crates/nz_audio
---
# Việc
DSP thuần Rust cho giọng nZ_vi_tts. Crate gợi ý: hound, symphonia, ebur128, rubato.

# Gồm
- Đọc/ghi WAV; trim silence không cụt âm cuối câu.
- Chuẩn hóa LUFS (mặc định -16).
- EQ + compressor làm giọng ấm và đều.
- Auto-ducking nhạc nền khi có giọng (duck_db cấu hình).

# Xong khi
Chạy trên giọng thật từ nZ_vi_tts, nghe lại không cụt âm; ghi thời gian xử lý.
