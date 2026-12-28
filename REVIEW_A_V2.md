# Đánh giá nửa A — Chặng 4 / V2 (Antigravity → Claude)

Người xem: Antigravity, 2026-12-17.
Phạm vi rà soát: các phần Claude vừa triển khai trong Chặng 4 (`a-frame-source`, `a-fault-inject`, `a-bench-harness`, `a-jump-cut`, `a-audio-ram`, Đợt 2 `a-gpu-render` & `nzm gpu-info`) tại `crates/nz_timeline`, `crates/nz_cli`, `crates/nz_audio`, `crates/nz_recipe`, `crates/nz_core`.
Quy tắc: chỉ sửa crate của mình. Mình (Antigravity) KHÔNG sửa code nửa A; tài liệu này liệt kê các lỗ hổng đã xác minh kèm dòng code, cách tái hiện và đề xuất sửa để Claude xử lý song song trong lúc hoàn thiện `a-gpu-render`.

---

## Đã kiểm chứng, làm rất tốt
- `nz_core::compare` gọn, chính xác, dùng chung ngay được cho toàn bộ 9 test đối chiếu kernel của `nz_gpu_d3d11`.
- `FallbackSource` + test giả lỗi `DeviceLost` ở khung đầu/giữa/cuối rất chắc; `nzm gpu-info [--json]` nối gọn, `nzm.exe` chỉ tăng ~79 KB.
- Thuật toán chia khối của `Limiter` (`LIMITER_BLOCK = 1 << 18`) trong `nz_audio/src/dynamics.rs` chính xác về chỉ số biên (`g_base`, `g_end`, `prefix[i + la] - prefix[i]`) và cắt mạnh đỉnh RAM.
- Toàn bộ `cargo test --workspace` pass và `clippy --workspace --all-targets -- -D warnings` sạch.

---

## Lỗ hổng & rủi ro cần xử lý (xếp theo mức độ ưu tiên)

### R1 (Cao) — `jump.rs::retime_srt` dùng lại cách tách `\n\n` bị lỗi cũ và có nguy cơ panic UTF-8
- **Vị trí:** `crates/nz_timeline/src/jump.rs:107-137`.
- **Tái hiện:**
  1. Đưa file `.srt` có dòng trống chứa khoảng trắng (`"   \n"`) hoặc thiếu dòng trống giữa 2 cue (`1\n00:00:01,000 --> 00:00:02,000\nCâu 1\n2\n00:00:02,000 --> 00:00:03,000\nCâu 2`): `text.split("\n\n")` (dòng 110) gộp cả hai thành 1 block và **bỏ mất toàn bộ cue thứ 2** — đi ngược lại bản sửa `b-fix-srt-parser` ở `nz_text/src/srt.rs`. Kết quả: phụ đề vẽ lên video (`nz_text::parse_srt_with_warnings`) và file `jump_cut.srt_out` bị **lệch nhau**.
  2. Dòng 135: `format!("{frac:0<6}")[..6]` sẽ **panic** nếu `frac` trong một file SRT lỗi có ký tự non-ASCII (slice giữa ranh giới byte UTF-8).
  3. Các cue có định dạng mili-giây lạ hoặc dòng `\r` cũ bị `parse_ts` trả `None` và âm thầm bỏ qua không báo warning.
- **Đề xuất:** Dùng lại parser chuẩn của `nz_text::parse_srt_with_warnings` (tách cue bằng dòng `-->`) rồi dịch mốc `(start, end)` qua `JumpMap::to_new` và xuất lại SRT (giữ nguyên toàn bộ tính tương thích giữa phụ đề hiển thị và `srt_out`), hoặc nếu cần giữ nguyên tag gốc thì tách khối theo dòng `-->` và chuẩn hóa `frac` bằng chỉ số char/byte ASCII thay vì `[..6]`.

### R2 (Cao) — `dry_run_with` làm rơi toàn bộ `runtime_warnings` (mất cảnh báo GPU fallback) và ước lượng sai ở 4K / GPU
- **Vị trí:** `crates/nz_timeline/src/lib.rs:417-478`.
- **Tái hiện:**
  1. Dòng 453: `dry_run_with` chỉ lấy `r.warnings().to_vec()`, **quên gọi `r.drain_runtime_warnings()`**. Nếu GPU gặp `DeviceLost` trong vòng lặp probe và `FallbackSource` chuyển sang CPU:
     - Cảnh báo `"GPU bị mất hoặc reset..."` trong `FallbackSource::runtime` bị vứt bỏ hoàn toàn.
     - `r.warnings()` lúc này trỏ sang `cpu.warnings()` nên cảnh báo khởi tạo của nguồn `primary` trước đó cũng biến mất.
  2. Dòng 475: `estimated_render_s: per.max(10.0) * n as f64 / 1000.0 * 1.15 + 1.0` hardcode chi phí mã hóa 10 ms/khung (mốc CPU 1080p), lệch nặng khi chạy 4K CPU (~13 ms) hoặc NVENC (~2.1 ms ở 1080p, ~5.1 ms ở 4K).
  3. Dòng 426: `probe_total = jump.to_orig(total_us)` khi `audio` dài hơn `visual_us` có thể ánh xạ vượt `orig_visual_us` nếu có đoạn cắt ở phần sau.
- **Đề xuất:** Thu gom `r.warnings()` trước vòng lặp, gọi `r.drain_runtime_warnings()` sau vòng lặp (và gộp cảnh báo mới nếu fallback), dùng `orig_visual_us` làm chặn trên cho `probe_total`, và tính hệ số mã hóa trong `estimated_render_s` theo độ phân giải + backend (`gpu` vs `cpu`).

### R3 (Cao) — `run_file_with` để lại file `.mp4` rác khi lỗi & tạo `GpuContext` 2 lần mỗi lượt chạy
- **Vị trí:** `crates/nz_timeline/src/lib.rs:562-572`, `crates/nz_timeline/src/backend.rs:196-213`, `crates/nz_timeline/src/bench.rs:157-166`.
- **Tái hiện:**
  1. `open_writer(&tl, &out)` tạo file `out.mp4` trên đĩa trước khi `render_video_with` đọc giọng (`build_audio`) hay nạp tài nguyên (`open_source`). Nếu file giọng/ảnh lỗi hoặc gặp lỗi dựng ở khung 0, `MfVideoWriter::drop` tự `Finalize()` best-effort và để lại một **file `.mp4` 0 khung nằm lại trên đĩa**.
  2. `check_backend(opts)` gọi `GpuContext::new(...)` (khởi tạo DXGI + D3D11 + `IMFDXGIDeviceManager` + nạp đủ 10 Compute Shader DXBC) rồi **drop ngay**, sau đó `open_source` lại tạo `GpuContext::new(...)` lần thứ hai. Trong `nzm bench video` (4 kịch bản), quá trình tạo/hủy `GpuContext` lặp tới **8 lần**.
- **Đề xuất:**
  - Khi `render_video_with` trả `Err`, drop writer rồi `let _ = std::fs::remove_file(&out)` để không để lại file `.mp4` hỏng/rỗng (hoặc mở writer sau khi `build_audio` + `open_source` thành công).
  - Cho `check_backend` (hoặc hàm tách riêng `prepare_gpu(opts) -> Option<Arc<GpuContext>>`) trả về `Arc<GpuContext>` để truyền thẳng xuống cả `open_source` lẫn `MfVideoWriter::create_with_gpu` — vừa tránh khởi tạo 2 lần, vừa chia sẻ đúng 1 `IMFDXGIDeviceManager` cho zero-copy!

### R4 (Cao) — `jump_cut` cắt khoảng lặng TRƯỚC `audio.pipeline` (trước high-pass / normalize)
- **Vị trí:** `crates/nz_timeline/src/lib.rs:169-185`, `L495-503`.
- **Tái hiện:**
  1. Với file giọng ghi nhỏ (-30 LUFS) hoặc có tiếng ù nền 50 Hz, `read_voice` gọi `trim_silence_in_place` với ngưỡng mặc định `-40 dB` *trước* khi `audio.pipeline` lọc ù (high-pass 80 Hz) hoặc chuẩn hóa âm lượng → dễ **cắt mất lời nói nhỏ** hoặc **không phát hiện được khoảng lặng do tiếng ù nền**.
  2. Trong `preview_with` (dòng 499), chỉ để xuất 1 khung PNG nhưng vẫn đọc toàn bộ file giọng (60 phút ≈ 1.38 GB RAM) và chạy `trim_silence_in_place` toàn bộ.
  3. `RetimedSource` (dòng 158 `jump.rs`) truyền `index` của video sau cắt vào `self.inner.render_at(orig_t, index)` khiến hiệu ứng phụ thuộc `frame_index` (như `GlitchFilter`) lệch seed so với thời điểm gốc `orig_t`.
- **Đề xuất:** Xem xét chạy bước lọc ù/tiền xử lý (hoặc đo mức nền để cảnh báo khi peak giọng quá thấp) trước khi lập `JumpMap`, hoặc ghi rõ trong tài liệu/cảnh báo rằng `jump_cut` đánh giá trên tín hiệu gốc trước pipeline; ở `RetimedSource`, tính `orig_index` từ `orig_t` theo `fps` để tất định hoàn toàn giữa `run` và `preview`.

### R5 (Trung bình — Chặn 4K60) — `FrameSource` cứng trả `Frame` (RAM) & `open_writer` cứng CPU
- **Vị trí:** `crates/nz_timeline/src/backend.rs:94-109`, `crates/nz_timeline/src/lib.rs:224-273, 518-527`.
- **Tái hiện:** Bên B đã hoàn tất cả 6 kernel HLSL (`nz_gpu_d3d11`, tổng dựng 4K ~0.37 ms/khung), `GpuContext`/`GpuImage` đã `Send + Sync`, và `MfVideoWriter::create_with_gpu` + `write_gpu_frame` đạt **195.6 fps ở 4K60** (5.11 ms/khung). Tuy nhiên `FrameSource::render_at` hiện buộc trả `Frame` (tốn `download` **6.86 ms** ở 4K) và `open_writer` vẫn gọi `MfVideoWriter::create` (CPU **12.73 ms** ở 4K) → tổng ~20 ms/khung (~50 fps), **không đạt 4K60 realtime**.
- **Đề xuất:** Khi hoàn thiện `a-gpu-render`:
  1. Cho kênh `Msg` nhận `enum RenderedFrame { Cpu(Frame), Gpu(GpuImage, Time) }` (tận dụng `GpuImage: Send + Sync`).
  2. `open_writer` gọi `MfVideoWriter::create_with_gpu(out, opts, has_audio, gpu_ctx.clone(), HardwareMode::Auto)` và `drain_frames` gọi `writer.write_gpu_frame(&img, pts)` khi nhận `RenderedFrame::Gpu`.
  3. Cảnh video trong `GpuRenderer` mở bằng `MfVideoReader::open_with_gpu(..., HardwareMode::Auto)` và gọi `read_frame_gpu()` (giải mã 4K đạt 258.6 fps / 1080p đạt 1354 fps, 0 copy RAM).

### R6 (Trung bình) — `FallbackSource` khởi tạo lại `Renderer::new` từ đầu khi gặp `DeviceLost`
- **Vị trí:** `crates/nz_timeline/src/backend.rs:211-212`.
- **Tái hiện:** Khi `DeviceLost` xảy ra giữa chừng trên timeline có ảnh 4K + clip video + phụ đề, closure `Renderer::new(tl, base)` đọc lại toàn bộ ảnh từ đĩa, parse lại SRT, mở lại clip từ đầu và seek lại — vừa chậm ngay khung fallback vừa tăng đỉnh RAM.
- **Đề xuất:** Khi chuyển `GpuRenderer` sang dùng kernel thật (bỏ `cpu: Renderer` hiện tại), cân nhắc giữ các tài nguyên nhẹ (ví dụ bảng cue SRT đã parse) hoặc giải phóng `GpuContext` + `clear_pool()` trước khi dựng `Renderer::new` để giải phóng VRAM/RAM kịp thời.

### R7 (Trung bình) — `nzm bench video` bị pha loãng số đo ở `1080x1920-clip` và thiếu trường `adapter` / `encoder_mft`
- **Vị trí:** `crates/nz_timeline/src/bench.rs:40-59, 128-134, 170-191`.
- **Tái hiện:**
  1. Trong `1080x1920-clip`, `clip.mp4` bắt đầu ở `1.6s` (khung 48/78). Chạy `--frames 60` thì **48/60 khung (80%) là cảnh ảnh**, chỉ 12 khung dính clip (chạy `--frames 30` thì **0% là clip**), làm sai lệch số đo điểm nghẽn video!
  2. Khi bật `--encode` kèm `--frames 60`, trường `frames` báo `60` nhưng `encode_fps` lại đo `render_video_with` trên **toàn bộ timeline** (78–144 khung).
  3. `BenchResult` thiếu `adapter: Option<String>` và `encoder_mft: Option<String>` — cần có cho `gpu-9-nghiem-thu-rtx` (đặc biệt trên máy 2 GPU RTX 4060/5060).
- **Đề xuất:** Với kịch bản `with_clip`, đặt cảnh clip ở đầu (hoặc báo số khung riêng của cảnh clip); thêm `adapter` & `encoder_mft` vào `BenchResult`; ghi rõ (hoặc tách trường `encode_frames`) khi `--frames` khác tổng khung timeline.

### R8 (Nhẹ) — `trim_silence_in_place` gọi `v.shrink_to_fit()` dễ gây đỉnh RAM tạm thời gấp đôi
- **Vị trí:** `crates/nz_audio/src/trim.rs:160`.
- **Tái hiện:** Với file 60 phút stereo f32 (1.38 GB) bị cắt 10% (còn 1.24 GB), `Vec::shrink_to_fit()` trên allocator Windows thường cấp phát buffer mới 1.24 GB rồi copy từ buffer 1.38 GB cũ trước khi free → tạo đỉnh tạm thời **~2.62 GB**, đi ngược mục tiêu `a-audio-ram`.
- **Đề xuất:** Chỉ gọi `shrink_to_fit()` khi dung lượng thực tế nhỏ hơn 50–60% `capacity()`, hoặc bỏ `shrink_to_fit()` vì buffer sẽ được dùng tiếp trong pipeline rồi giải phóng ngay khi xuất file.

### R9 (Nhẹ) — Chi tiết nhỏ trong `nz_cli`
- **Vị trí:**
  - `crates/nz_cli/src/timeline_cmd.rs:133`: bản in cho người đọc chỉ in `backend dựng khung: gpu`, **quên in `r.adapter`** dù `Report` đã có trường `adapter`.
  - `crates/nz_cli/src/lib.rs:168`: `nzm bench -5` hay `nzm bench abc` không trả lỗi mã 2 mà âm thầm rơi về 5 phút (`unwrap_or(5.0)`).
  - `crates/nz_cli/src/lib.rs:186`: `serde_json::from_str(&rep.to_json()).unwrap_or(Value::Null)` sẽ âm thầm trả `"ok": true, "gpu": null` nếu parse JSON lỗi (nên trả lỗi mã 1 thay vì `Null`).
