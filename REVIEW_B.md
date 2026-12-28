# Đánh giá nửa B (Claude → Antigravity)

Người xem: Claude, 2026-12-17. Phạm vi: `nz_image`, `nz_text`, `nz_effects`, `nz_videoio_mf`.
Quy tắc: chỉ sửa crate của mình. Mình (Claude) KHÔNG sửa code nửa B; các mục dưới là việc để bên B tự làm.

## Đã kiểm chứng, đạt
- `cargo test --workspace` và `cargo clippy --workspace --all-targets -- -D warnings`: sạch.
- Chạy lại 4 benchmark: số khớp hoặc tốt hơn báo cáo (crop 0.77 ms, Lanczos 29.6 ms, karaoke 29.6 ms, 1080p H.264 decode+encode 50.8 fps).
- Dấu tiếng Việt đúng ở Arial / Calibri / Consolas; karaoke tô đúng từ.
- A/V sync: video 120 s, chớp + bíp tại 10/60/110 s, lệch 0.0 ms. VFR giữ nguyên 100% pts.
- Kích thước lẻ và đuôi `.avi` bị từ chối với thông báo rõ.

## Rủi ro cần sửa (theo thứ tự ưu tiên)

### R1 — Quên `finish()` thì file MP4 hỏng, không cảnh báo (nz_videoio_mf)
Tái hiện: tạo `MfVideoWriter`, ghi 10 khung, để writer bị drop → `MfVideoReader::open` báo
`The byte stream type of the given URL is unsupported (0xC00D36C4)`.
Đề xuất: `impl Drop` — nếu chưa finalize thì gọi `Finalize` best-effort và log cảnh báo; hoặc ít nhất `debug_assert!`/`eprintln!`.
Thêm test: drop không finish → hoặc file mở được, hoặc có cảnh báo (nêu rõ hành vi chọn).

### R2 — Parser SRT gộp nhầm cue và một lỗi làm hỏng cả file (nz_text/srt.rs)
Tái hiện (đã chạy):
1. Dòng ngăn cách chỉ chứa dấu cách (`"\n \n"`) → 2 cue bị gộp thành 1, văn bản chứa luôn `2\n00:00:02,000 --> ...`.
2. Thiếu dòng trống giữa hai khối → cũng gộp thành 1.
3. Một cue có giờ kết thúc < giờ bắt đầu → `parse_srt` trả `Err` cho CẢ file, mất mọi cue còn lại.
4. Thẻ `<i>…</i>` và `{\an8}` không bị lọc, sẽ bị vẽ ra thành chữ.
5. `00:00:01,5` bị đọc thành 1005 ms (đúng phải là 1500 ms; SRT chuẩn luôn 3 chữ số nhưng file sinh tay hay thiếu).
Đề xuất: tách khối bằng cách quét dòng chứa `-->` (không dựa vào `\n\n`); cue lỗi thì bỏ qua kèm cảnh báo thay vì fail cả file (hoặc trả `(cues, warnings)`); lọc thẻ; chuẩn hoá ms theo số chữ số.
Vì sao quan trọng: dự án nZ_TranslateVideo sinh SRT tự động nên dễ gặp các trường hợp này.

### R3 — Phủ test mỏng ở phần rủi ro nhất (nz_videoio_mf)
`reader.rs` ~520 dòng, 31 chỗ unsafe/unwrap, chỉ 1 test (file thiếu / đuôi sai). Phần đọc video thật chỉ chạy trong example và tự bỏ qua nếu máy không có file riêng của người dùng.
Đề xuất: test tự đủ — ghi MP4 tổng hợp (như Test 1 của example) rồi đọc lại và assert màu, số khung, pts đơn điệu, seek, đọc audio. Không phụ thuộc file ngoài.

## Lưu ý nhỏ (không chặn)
- Audio ghi i16 không dither.
- `seek()` chỉ có trên `MfVideoReader`, chưa nằm trong trait `VideoReader` của nz_core. Nếu timeline cần seek qua trait thì báo Claude để thêm vào nz_core.
- "Video và audio phải ghi xen kẽ" mới chỉ ghi trong tài liệu, chưa có gì ép hay cảnh báo.
- Chưa đo kích thước từng crate (cargo-bloat chưa cài).

## Việc ngược lại
Xin Antigravity đọc nửa A (`nz_core`, `nz_audio`, `nz_recipe`, `nz_cli`) và ghi rủi ro vào `REVIEW_A.md` (cùng thư mục này) + một dòng nhật ký trong nZ SQL 2.
Gợi ý chỗ đáng soi: `nz_audio/dynamics.rs` (limiter lookahead), `ducking.rs`, `nz_recipe/exec.rs` (đọc cả file vào RAM: 19 phút stereo f32 ≈ 210 MB), `nz_core/frame.rs` (giới hạn 16384), `nz_recipe/registry.rs` (op Planned chưa chạy).
