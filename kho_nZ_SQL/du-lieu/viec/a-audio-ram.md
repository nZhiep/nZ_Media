---
ten: nz_audio: giảm đỉnh RAM với âm thanh dài (bỏ clone thừa, xử lý theo khối nơi có thể)
trang_thai: xong
uu_tien: 4
nguoi_lam: @nguoi/claude
thuoc: @muc_tieu/chang-4-v2-gpu-mo-rong
thu_muc: crates/nz_audio
---
Mục 2 của ROADMAP_V2 (đã chỉnh): 60 phút stereo 48 kHz f32 ≈ 1,38 GB/buffer; đỉnh RAM đến từ giữ cả buffer và các `clone`, KHÔNG phải `prefix: Vec<f64>` trong `Limiter` (biến `prefix` thật ở `ducking.rs` là `Vec<u32>` theo cửa sổ nhỏ). Việc: đo đỉnh RAM thật của `voice_polish`+limiter+BGM với tệp 60 phút tổng hợp, tìm các `clone`/bản sao trung gian, xử lý theo khối cho các bước không cần toàn cục (EQ, nén, ducking), giữ chuẩn hoá LUFS cần đo toàn bộ nhưng không giữ thêm bản sao. Test độ giống kết quả cũ (lệch ≤ 1e-6) và ghi đỉnh RAM trước/sau.

## Bàn giao (xong)
- Đo thật: tệp tổng hợp 60 phút stereo 48 kHz f32 (1,30 GiB), `nzm run` = voice_polish + bgm_ducking (limiter có chạy). Đỉnh working set: nhạc nền 60 phút 3,45 → 2,37 GiB; nhạc nền 5 phút (lặp) 2,37 → 1,30 GiB. Thời gian 32,6 → 30,8 s. File WAV ra GIỐNG TỪNG BIT (SHA-256 trùng).
- Nguyên nhân thật: (1) `mix_with_ducking` cấp bộ đệm kết quả mới; (2) `trim_silence` giữ cả bản gốc + bản cắt; (3) reader WAV `collect()` làm Vec tăng gấp đôi (đỉnh ~2×); (4) `Limiter` giữ `g`+`m`+`prefix f64` dài bằng cả file — ROADMAP nói không phải là sai, đây vẫn là Vec<f64> trong Limiter (~2,5× bộ đệm khi limiter kích hoạt).
- Sửa: `trim_silence_in_place`, `mix_with_ducking_in_place`, `voice_polish_in_place` (hàm cũ giữ làm bản bọc), Limiter theo khối 2^18 khung, `read_wav` try_reserve_exact theo header, `read_mp3` reserve theo num_frames; nz_recipe exec và nz_timeline jump_cut dùng bản tại chỗ.
- Test: `reference.rs` giữ bản gốc từ git làm chuẩn: trim/ducking/polish trùng từng bit, limiter lệch ≤ 1e-6; 210 test pass, clippy sạch.
- Chưa làm: nhạc nền vẫn nạp cả file; WAV/MP3 khác 48 kHz (resample) vẫn giữ bản vào + bản ra cùng lúc (cần resample theo khối); chưa đo MP3 60 phút thật.
