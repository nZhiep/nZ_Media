---
ten: nz_timeline: chế độ jump_cut — cắt lặng đồng bộ cả hình lẫn mốc SRT (thay cho việc cấm trim_silence)
trang_thai: xong
uu_tien: 4
nguoi_lam: @nguoi/claude
thuoc: @muc_tieu/chang-4-v2-gpu-mo-rong
thu_muc: crates/nz_timeline, crates/nz_audio
---
Hiện `nz_timeline` cấm `audio_trim_silence` và ép `trim_silence=false` để hình/tiếng/SRT không lệch. Thêm chế độ `jump_cut` tuỳ chọn: đọc `TrimReport::removed`, bỏ các khoảng tương ứng trên dòng thời gian (hình + tiếng), dịch lại mốc SRT/karaoke và các chuyển cảnh nằm trong/giáp khoảng bị cắt; cảnh báo khi cắt phạm vào chuyển cảnh. Test: tổng thời lượng, mốc phụ đề sau cắt, A/V vẫn khớp. Ưu tiên thấp, làm sau các việc GPU.

## Bàn giao (xong)
- `audio.jump_cut`: `true` | `{threshold_db, min_silence_ms, pad_ms, max_gap_ms|null, srt_out}`. Code: `nz_timeline/src/jump.rs` (JumpMap, RetimedSource, retime_srt, JumpCutReport) + nối vào spec/lib (render, dry-run, preview).
- Cách làm: giọng cắt bằng trim_silence; khung ở t' dựng từ timeline gốc ở to_orig(t') nên hình/hiệu ứng/karaoke tự khớp. Chuyển cảnh rơi vào đoạn bỏ → cảnh báo. srt_out ghi SRT đã dịch mốc.
- Test: 203 pass (+16), clippy -D warnings sạch. Docs: CONTRACT.md, GUIDE.md đã cập nhật.
- Chưa chạy thử với clip video thật qua MF writer (test dùng Mock writer).
