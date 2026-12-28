---
ten: nz_core: Frame, AudioBuffer, TextLayer, lỗi, trait Filter + VideoIO
trang_thai: xong
uu_tien: 1
nguoi_lam: @nguoi/claude
thuoc: @muc_tieu/chang-0-hop-dong
thu_muc: nZ_Media/crates/nz_core
---
# Việc
Tạo workspace Rust nZ_Media và crate nz_core, kèm CONTRACT.md.

# Gồm
- Frame (RGBA8, width/height/stride, pts), AudioBuffer (f32 stereo 48kHz), TextLayer (nội dung, font, vị trí, thời gian, hiệu ứng từng từ).
- Trait Filter: fn apply(&self, frame: &mut Frame, ctx: &Ctx).
- Trait VideoIO tối thiểu: read_frame, read_audio, write_frame, write_audio, finish.
- Kiểu lỗi chung, quy ước màu (BT.709).

# Xong khi
cargo build sạch; CONTRACT.md mô tả từng kiểu. Đây là việc chặn mọi việc khác nên làm trước.
