# nZ_Media — Hợp đồng chung (nz_core)

Phạm vi hiện tại: **bản test độc lập**, chưa tích hợp vào nZ_System. Việc phân công nằm trong kho nZ SQL 2 `nZ_Media`.

## Luật chung
- Mỗi người chỉ sửa crate của mình (xem trường `thu_muc` của việc). Muốn đổi `nz_core` thì ghi `nhat_ky` nêu lý do; Claude là chủ `nz_core`.
- Chỉ hỗ trợ **H.264, AAC, WAV, PNG, JPG**. Định dạng khác trả `Error::Unsupported`, không cố xử lý.
- Một file `.exe`, không cần cài gì lúc chạy. Dùng crate Rust biên dịch tĩnh cho thứ đã có lời giải (ảnh, giải mã âm thanh, resample, LUFS, shaping chữ). Không tự viết lại.
- **Quyết định 2026-12-17 (người dùng): dùng GPU tối đa khi có.** Hệ thống là cá nhân, ưu tiên nhanh và hiệu quả (máy đích: RTX 4060 / 5060). Dựng ảnh bằng **Direct3D 11 + HLSL Compute** (crate `nz_gpu_d3d11`, qua `windows-rs`; không khoá hãng, chung thiết bị với Media Foundation nên zero-copy), mã hoá bằng phần cứng qua Media Foundation (NVENC/QuickSync/AMD), không dùng CUDA và không dùng `wgpu` (MF chỉ nhận thiết bị D3D11). Chi tiết, hợp đồng API, dung sai, thứ tự việc: `muc_tieu/chang-4-v2-gpu-mo-rong` trong kho nZ SQL.
  - **Luôn giữ đường CPU (`rayon` + SIMD)** làm dự phòng khi không có GPU / driver lỗi; chọn tự động, có cờ để ép CPU. Vẫn một file `.exe`.
  - Kết quả GPU và CPU được phép lệch nhỏ (làm tròn, nội suy); không còn đòi giống hệt từng điểm ảnh giữa hai đường.
  - Giữ dữ liệu trên GPU suốt chuỗi hiệu ứng, chỉ tải về một lần mỗi khung (hoặc đưa thẳng cho bộ mã hoá), vì chuyển qua lại cho từng hiệu ứng sẽ mất hết lợi ích.
- Mọi hàm công khai trả `nz_core::Result<T>`; không `panic` với dữ liệu đầu vào xấu.
- Xong việc: đặt `trang_thai=xong`, ghi `nhat_ky` kèm số đo (ms/frame, kích thước, đường dẫn kết quả).

## Quy ước dữ liệu

| Kiểu | Quy ước |
|---|---|
| `Frame` | RGBA8, sRGB, **straight alpha** (không nhân trước), điểm ảnh liền nhau (`stride = width*4`, không padding). Cạnh 1..=16384. Có `pts: Time`. |
| `AudioBuffer` | f32, **stereo**, **48 kHz**, xen kẽ `L R L R`. Lớp đọc/ghi tự resample và đổi kênh ở biên; bên trong lõi không có tham số tần số/kênh. Biên độ danh nghĩa -1.0..=1.0 (không tự cắt đỉnh). |
| `Time` | `i64` micro giây. Dùng số nguyên để đồng bộ A/V không trôi. |
| `Rational` | fps dạng phân số (`30000/1001`). `frame_time(i)` tính từ chỉ số, không cộng dồn, nên không trôi. |
| `Rgba` | 4×u8. `from_hex("#RRGGBB" / "#RRGGBBAA")`. |
| YUV | **BT.709, limited range (16–235)** cho video HD. Hàm `rgb_to_yuv709` / `yuv709_to_rgb`. Nguồn BT.601 phải đổi đúng chuẩn trong backend, không để bạc màu. |
| `TextLayer` | Chỉ là dữ liệu. Vị trí theo tỉ lệ khung (0..1) + `Anchor`. Karaoke qua `words: Vec<WordTiming>` + `highlight`. Việc vẽ thuộc `nz_text`. |

## Trait

```rust
// Lọc tại chỗ (màu, vignette, chữ, hiệu ứng)
trait Filter: Send + Sync { fn name(&self)->&str; fn apply(&self, &mut Frame, &Ctx)->Result<()>; }

// Biến đổi ra khung mới, có thể đổi kích thước (crop, resize, xoay)
trait FrameTransform: Send + Sync { fn name(&self)->&str; fn apply(&self, &Frame, &Ctx)->Result<Frame>; }

// Âm thanh, xử lý cả khối, được giữ trạng thái
trait AudioFilter: Send { fn name(&self)->&str; fn process(&mut self, &mut AudioBuffer)->Result<()>; }

// Video, đọc/ghi tuần tự
trait VideoReader { info(), read_frame()->Option<Frame>, read_audio(max_frames)->Option<AudioBuffer> }
trait VideoWriter { write_frame(), write_audio(), finish(self: Box<Self>) }
```

`Ctx { time, frame_index, fps }` được Timeline truyền vào mỗi lần gọi.

> Ghi chú: kế hoạch ban đầu nói một trait `VideoIO`; bản này tách thành `VideoReader` + `VideoWriter` vì hai chiều không dùng chung trạng thái. Backend có thể cài cả hai trên một struct.

## Lưu ý riêng cho backend video (`nz_videoio_mf`)
- Video điện thoại thường **VFR**: phải trả khung đúng `pts` hoặc chuẩn hóa về CFR, không để tiếng lệch hình.
- `read_frame` trả RGBA8 đã đổi màu đúng chuẩn nguồn; `write_frame` nhận RGBA8 và tự đổi sang YUV BT.709.
- `finish()` bắt buộc gọi, nếu không file MP4 có thể hỏng.

## Môi trường build (Windows)
Cần **MSVC Build Tools** (workload "Desktop development with C++") để `cargo test` / `cargo build` liên kết được. Chạy lệnh cargo từ PowerShell hoặc Developer Prompt, không dùng Git Bash (lệnh `link` của coreutils đè lên `link.exe`).

## nz_audio — API dùng cho Recipe (`a-recipe`)

| Op gợi ý | Hàm / kiểu | Ghi chú |
|---|---|---|
| đọc/ghi WAV, đọc MP3 | `read_audio(path)` (theo đuôi .wav/.mp3), `read_wav`, `read_mp3`, `write_wav(path, &buf, WavFormat::{Pcm16,Float32})` | Tự mono→stereo, tự resample về 48 kHz. >2 kênh: `Unsupported`. |
| `trim_silence` | `trim_silence(&buf, &TrimOptions) -> (AudioBuffer, TrimReport)` | Giữ đệm 100 ms; rút quãng nghỉ giữa >450 ms còn 450 ms. Báo cáo liệt kê đoạn đã bỏ. |
| `normalize_lufs` | `normalize_lufs(&mut buf, target) -> gain_db`, `measure(&buf) -> Loudness` | Dưới -70 LUFS (cổng R128) coi là im lặng, không khuếch đại. Gain tối đa +30 dB. |
| `audio_voice_polish` | `voice_polish(&buf, &PolishOptions) -> (AudioBuffer, PolishReport)` | Cắt lặng → EQ → compressor → LUFS -16 → limiter -1 dBFS. Báo cáo đủ cho `dry-run`. |
| `audio_bgm_ducking` | `mix_with_ducking(&voice, &bgm, &DuckOptions) -> (AudioBuffer, DuckReport)` | Có nhìn trước + giữ; nhạc lặp nếu ngắn. Kết quả có thể vượt ±1.0: đưa qua `Limiter`. |
| `Eq` / `Compressor` / `Limiter` | cài `AudioFilter` | Dùng riêng được. |

## nz_recipe — giao thức Recipe (AI-first)

```json
{ "input": "giong.mp3",
  "pipeline": [ { "op": "audio_voice_polish" },
                { "op": "audio_bgm_ducking", "file": "nhac.mp3", "duck_db": -14 } ],
  "output": "final.wav" }
```
Đường dẫn tương đối được hiểu so với thư mục chứa file recipe. Khóa phụ cho phép: `$schema`, `name`, `note`.

| Việc | Cách |
|---|---|
| AI biết có op nào | `Registry::json_schema()` (draft-07) và `Registry::help()` (markdown) |
| Kiểm lỗi | `load(text, &reg)` → báo **mọi** lỗi một lần, mỗi lỗi có đường dẫn (`pipeline[2].duck_db`) và gợi ý sửa ("ý bạn là `...`?") |
| Dry-run | `run(&loaded, &reg, base, &RunOptions { write: false, .. })` → xử lý thật trong bộ nhớ, trả `RunReport` (JSON): độ dài, LUFS, đỉnh, ghi chú, ms từng bước |
| Chạy thật | `write: true` (output phải là `.wav`) |
| Thử nhanh | `cargo run --release -p nz_recipe --example recipe -- schema|help|check|dry-run|run <file.json>` |

**Cách thêm op của crate khác (`nz_image`, `nz_text`, `nz_effects`):** tạo `OpSpec` (tên, miền, tham số có kiểu/phạm vi/mặc định) và gọi `Registry::register`. Một `OpSpec` sinh ra kiểm lỗi, mặc định, JSON Schema và help — không viết lại ở chỗ khác. Op ảnh/chữ hiện là bản `Planned` (`crop`, `color`, `caption_karaoke`) chỉ để recipe mẫu hợp lệ; chủ crate đăng ký bản thật đè lên. Test `every_optional_param_has_a_valid_default` bắt tham số thiếu mặc định.

**Chưa có:** thực thi op ảnh/chữ/video và `preview frame N` — thuộc việc `a-timeline` (cần nối nz_image/nz_text/nz_videoio_mf).

## nz_cli — `nzm.exe`

Một file chạy duy nhất (bản release hiện ~1,5 MB, chưa gồm video/ảnh/chữ). Build: `cargo build --release -p nz_cli` → `target\release\nzm.exe`.

| Lệnh | Việc |
|---|---|
| `nzm check <recipe.json>` | Kiểm lỗi, báo mọi lỗi một lần kèm gợi ý sửa |
| `nzm dry-run <recipe.json>` | Chạy thật trong bộ nhớ, in báo cáo từng bước, **không ghi file** |
| `nzm run <recipe.json>` | Chạy và ghi output (`.wav`) |
| `nzm schema` / `nzm ops` | JSON Schema / tài liệu các op, để đưa cho AI |
| `nzm info <file.wav\|mp3>` | Thời lượng, LUFS, đỉnh |
| `nzm bench [phút]` | Đo tốc độ trên tín hiệu **tổng hợp** (không phải giọng thật) |

- `--json`: mọi kết quả, kể cả lỗi, là một object JSON trên stdout có trường `"ok"` (`{"ok":false,"issues":[{severity,path,message}]}`). Không có `--json` thì in tóm tắt cho người đọc, lỗi ra stderr.
- `--no-measure`: bỏ đo LUFS sau từng bước (nhanh hơn trên file dài).
- Mã thoát: `0` ổn · `1` recipe/xử lý lỗi · `2` dùng sai lệnh.
- Lỗi đọc file luôn nêu tên file. File recipe UTF-8 có BOM (PowerShell 5.1, Notepad) vẫn đọc được.
- Logic nằm ở `nz_cli` (lib, có test); `main.rs` chỉ gọi `main_with`. Có thể gọi `nz_cli::main_with(args, out, err)` từ nơi khác.
- Chưa nối `nz_image`/`nz_text`/`nz_effects`/`nz_videoio_mf`: việc đó thuộc `a-timeline`.

## nz_timeline (a-timeline) — ghép ảnh + video + chữ + giọng thành MP4

File JSON có khóa `scenes` là **timeline** (khác recipe âm thanh có `pipeline`). `nzm check|dry-run|run` tự nhận biết; thêm `nzm preview <t.json> --at <giây> --out <f.png>` và `nzm timeline` (in ví dụ + quy tắc).

| Việc | API |
|---|---|
| Đọc + kiểm toàn bộ (cú pháp, ngữ nghĩa, file tồn tại) | `nz_timeline::load(text, base_dir, &Registry)` → `Result<(Timeline, warnings), Vec<Issue>>` |
| Dry-run (xử lý âm thanh thật, dựng thử khung đại diện, ước lượng thời gian) | `dry_run` / `run_file(path, reg, false, ..)` |
| Dựng và ghi | `render_video(tl, base, reg, Box<dyn VideoWriter>, progress)` / `run_file(.., true, ..)` |
| Một khung ra PNG | `preview` / `preview_file` |
| Dựng một khung trong bộ nhớ | `Renderer::new(tl, base)?.render_at(Time, index)` |

Quy tắc đã chốt:
- **Không cắt lặng giọng trong timeline bằng op thường.** `audio_trim_silence` bị từ chối; `audio_voice_polish` được ép `trim_silence=false` (đặt `true` là lỗi). Lý do: hình và phụ đề giữ nguyên mốc giờ, giọng ngắn đi sẽ lệch. (Rủi ro do Antigravity nêu khi review nửa A.)
- **Backend GPU (a-gpu-render).** `--backend auto|cpu|gpu`. GPU ghép khung trên VRAM: ảnh nền cảnh ảnh tải lên một lần; Ken Burns / camera shake = `transform` song tuyến, fade in/out = `color_point`, 8 kiểu chuyển cảnh = `blend`, phụ đề = `overlay` (lớp chữ tải lại khi đổi câu/từ); màu/vignette/blur là hiệu ứng tĩnh nên vẫn tính một lần trên CPU lúc nạp. Cảnh clip: giải mã + khớp khung ở CPU, tải lên mỗi khung. **Mã hóa thẳng từ VRAM:** bộ dựng và bộ mã hóa dùng chung một `GpuContext` (`gpu::open_context`, một thiết bị cho mỗi adapter trong tiến trình); khung dựng xong đi `RGBA → NV12` trên GPU rồi vào NVENC/AMF/QSV, không tải về RAM (`hw::HwWriter`, `VideoWriter::write_gpu_image`; writer không nhận ảnh GPU hoặc đã lùi về phần mềm thì tải về RAM như cũ). `Report.encoder` nêu bộ mã hóa thực sự dùng. Mọi chuỗi lệnh GPU của nz_timeline đi qua một khóa toàn tiến trình (`gpu::lock`) vì kernel là cả chuỗi bind + Dispatch trên immediate context, hai luồng chen nhau sẽ ra khung hỏng. So CPU trên timeline phủ mọi hiệu ứng/chuyển cảnh/karaoke: lệch tối đa 2/255, PSNR ≥ 56 dB; MP4 ghi qua đường VRAM so khung dựng chuẩn ≥ 25 dB (đo ≈ 37 dB, MP4 CPU ≈ 30 dB). Mất thiết bị giữa chừng → tự làm tiếp bằng CPU từ đúng khung đó (giới hạn: nếu bộ mã hóa phần cứng gắn với thiết bị đã mất thì khung CPU làm tiếp có thể không ghi được). **`auto` chọn GPU khi** khung ≥ 1 MP và mở được GPU thật (`backend::auto_prefers_gpu`, `AUTO_MIN_PIXELS`); còn lại CPU. Đo RTX 5060, `nzm bench video --frames 120 --encode` (khung/s đầu-cuối, CPU → GPU, mã hóa phần cứng từ VRAM): 1080x1920 ảnh 147 → 291, 1080x1920 clip 109 → 156, 4K@30 ảnh 25 → 115, 4K@60 ảnh 30 → 148 (CPU không đạt 60 fps thời gian thực, GPU đạt). Cảnh clip vẫn giải mã + khớp khung ở CPU rồi tải lên mỗi khung (GPU decode: việc sau).
- **RAM âm thanh dài (a-audio-ram).** `voice_polish_in_place`, `trim_silence_in_place`, `mix_with_ducking_in_place` xử lý thẳng trong một bộ đệm; `Limiter` chạy theo khối 2^18 khung (không còn 3 mảng dài bằng cả file); `read_wav`/`read_mp3` cấp phát đúng một lần. Đo 60 phút stereo 48 kHz f32 (1,30 GiB), `nzm run` voice_polish + bgm_ducking, đỉnh working set: nhạc nền 60 phút 3,45 → 2,37 GiB; nhạc nền 5 phút (lặp) 2,37 → 1,30 GiB; file ra giống từng bit. Còn lại: nhạc nền nạp cả file; WAV/MP3 khác 48 kHz vẫn giữ cả bản vào lẫn bản resample cùng lúc.
- **Cắt lặng đồng bộ = `audio.jump_cut`** (a-jump-cut). `true` hoặc `{ threshold_db, min_silence_ms, pad_ms, max_gap_ms|null, srt_out }` (mặc định = `TrimOptions::default()`). Giọng bị cắt bằng `trim_silence`, mỗi khung ở thời điểm `t'` của video cuối được dựng từ khung timeline gốc ở `to_orig(t')` (nhảy qua các đoạn đã bỏ) nên hình, hiệu ứng, chữ karaoke tự khớp tiếng. Thời lượng cuối = phần hình gốc − tổng đoạn bỏ (giọng cắt dài hơn thì theo giọng). `dry-run`/`preview --at` tính theo video SAU khi cắt. Chuyển cảnh rơi vào đoạn bị bỏ → cảnh báo `scenes[i].transition_in`. `srt_out` ghi SRT đã dịch mốc (câu nằm trọn trong đoạn bỏ bị loại, đánh số lại). `Report.jump_cut` = `{ removed:[[s,e]..], removed_s, original_s, final_s, srt_out }`; không có đoạn nào bị bỏ thì `jump_cut` vắng. **Thứ tự:** cắt lặng chạy trên giọng GỐC, TRƯỚC `audio.pipeline` (vì pipeline có thể trộn nhạc nền `bgm_ducking`; cắt sau khi trộn thì nhạc nền lấp mất các khoảng lặng, không còn gì để cắt). Giọng thu nhỏ hoặc có ù nền thì chỉnh `threshold_db` cho hợp (mặc định -40 dB). **`srt_out`** đọc SRT bằng chính bộ đọc của phụ đề hiển thị (`nz_text::parse_srt_with_warnings`: chịu dòng trống chứa dấu cách / thiếu dòng trống, gỡ thẻ `<i>`/`{\an8}`), cue lỗi bị bỏ kèm cảnh báo `jump_cut.srt_out` trong báo cáo. `preview` chỉ đọc cả file giọng khi có `jump_cut`. Hiệu ứng theo `frame_index` dùng chỉ số khung của video SAU cắt, nên khung thứ i luôn cho cùng kết quả giữa `run` và `preview`.
- **Đo tốc độ (`nzm bench video`).** Kịch bản có clip đo ĐOẠN CUỐI timeline (nơi có cảnh clip) để `--frames` nhỏ vẫn đo cảnh clip (`first_frame` trong kết quả); `--encode` luôn chạy cả timeline nên có `encode_frames` riêng; kết quả nêu `adapter` và `encoder` (bộ mã hóa H.264 thật sự dùng). `dry-run` ước lượng thời gian mã hóa theo số điểm ảnh và backend (đo trên i5-14600KF + RTX 5060: CPU ~3,8 ns/điểm ảnh, GPU ~0,8 ns/điểm ảnh) và giữ cảnh báo lúc dựng thử (vd GPU mất, chuyển CPU). Khi lỗi giữa chừng, `run` xóa file .mp4 dở dang.
- Chuyển cảnh `transition_in` chồng hai cảnh đúng `duration` giây: `start[k] = end[k-1] - duration`. Cảnh đầu không có `transition_in` (dùng `fade_in`). Chuyển cảnh phải ngắn hơn cả hai cảnh và hai chuyển cảnh liền kề không được chồng nhau.
- Tổng thời lượng = max(hình, giọng). Giọng dài hơn hình: giữ khung cuối. Giọng ngắn hơn: đệm im lặng.
- Hiệu ứng tĩnh (`color`, `vignette`, `blur`) của cảnh ảnh được tính MỘT lần; chỉ hiệu ứng động (`ken_burns`, `camera_shake`, `fade_in/out`) chạy mỗi khung. Với cảnh video, mọi hiệu ứng chạy mỗi khung.
- Cảnh video đọc tuần tự, giữ khung gần nhất có `pts <= thời điểm cần` (khác fps vẫn đúng giờ); nhảy xa thì seek. Tiếng gốc của clip KHÔNG được đưa vào (chỉ dùng `audio.voice`); thiếu `audio` mà có cảnh video thì cảnh báo.
- Giọng được xử lý toàn bộ trong RAM (60 phút stereo f32 ≈ 1.4 GB). Hình thì streaming từng khung.
- `nz_recipe::apply_pipeline` / `read_audio_file` là điểm chung để recipe và timeline chạy cùng một bộ op âm thanh.

### Hiệu năng dựng (nz_timeline)
- `render_video` chạy **đường ống hai luồng**: luồng phụ dựng khung (`Renderer` được tạo trong chính luồng đó), luồng chính mã hóa H.264 + ghi âm. Kênh giữa hai luồng giới hạn `PIPELINE_DEPTH = 4` khung (≈ 8 MB/khung ở 1080x1920).
- **Phụ đề được cache theo trạng thái** (câu nào đang hiện, đã đọc tới từ thứ mấy): dựng lớp chữ trong suốt một lần, cắt sát, các khung sau chỉ dán lớp nhỏ. Test `cached_captions_match_direct_rendering_including_karaoke` đảm bảo kết quả khớp vẽ trực tiếp (lệch ≤ 2/255).
- Đã thử và **bỏ**: 2 luồng dựng song song (chậm hơn/không nhanh hơn vì rayon đã dùng hết lõi), và `-C target-cpu=x86-64-v2/v3` (không khác biệt ngoài nhiễu đo) → giữ nhị phân chạy được trên mọi CPU x86-64.
- `dry-run` ước lượng thời gian bằng khung đã làm nóng (dựng 2 khung liền nhau, chỉ đo khung sau); sai số vài chục %.

## Hoạt hình 2D · A3

- Dữ liệu `animation.version = 1` giữ nguyên cấu trúc A1 và A2. [Mẫu A3](examples/bong/story-a3.json) chỉ đổi tệp xuất. Khi thiếu `animation`, thứ tự dựng cũ vẫn áp dụng.
- Nguồn CPU và GPU cùng tính thời gian theo giọng gốc, thứ tự z ổn định, điểm neo, tư thế, hướng, mắt và miệng. Khi mất nguồn GPU, nguồn CPU mới dùng lại lịch đã chuẩn bị trước cắt lặng. Lỗi bộ ghi trên đường GPU giữ thông báo gốc và hướng dẫn dựng lại từ đầu bằng `--backend cpu`.
- Ghép nhóm RGBA sau lớp xóa và trước logo, phụ đề. Đổi cỡ bằng Lanczos trên màu đã nhân alpha rồi chuyển về alpha thẳng. Độ mờ nhóm áp dụng một lần khi ghép lên nền. Trên D3D11 chỉ sao chép phần giao của nhóm với khung. Chế độ chẩn đoán có thể tải thêm lớp chỉ dẫn toàn khung.
- Mỗi bộ dựng giữ tối đa 128 tư thế theo thứ tự sử dụng gần nhất với ngân sách 64 MiB dữ liệu RGBA. Một tư thế lớn hơn mức này được giữ riêng. Giới hạn này chỉ tính ảnh tư thế, không bao gồm ảnh gốc, vùng nhớ của driver và các tài nguyên khác. Di chuyển và đổi độ mờ dùng lại ảnh. Thay mắt, miệng, tư thế hoặc hướng có thể yêu cầu tạo ảnh mới.
- `auto` ưu tiên GPU thật khi chiều rộng nhân chiều cao đạt 1.000.000 pixel. Ép `gpu` với thiết bị không mở được phải báo lỗi. Mã hóa và dựng khung được chọn riêng. Xem [hướng dẫn chạy và khôi phục](examples/bong/A3.md).

## Hoạt hình 2D · A4

- [Mẫu thoại và chuyển cảnh](examples/bong/story-a4.json) dùng `animation.version = 1`. Nếu có `audio`, chọn đúng một nguồn `voice` hoặc mảng `clips` có ít nhất một phần tử. Mỗi clip cần `file` WAV/MP3, `actor_id` tồn tại và `start` theo giây gốc. Không dùng `lip_sync` thủ công với clips. Kiểm tra độ dài thực tế và trùng khoảng trước khi mở tệp đích.
- Mốc đặt clip làm tròn một lần tới mẫu gần nhất ở 48 kHz. Tệp giọng được giải mã thành stereo và phân tích adaptive riêng trước khi cộng vào tổng giọng. Thứ tự khai báo clip không ảnh hưởng thứ tự thời gian. Khoảng thoại dạng [đầu, cuối) thuộc khoảng nhân vật. Thoại cùng ID không chồng nhau. Khi đỉnh mẫu tổng vượt 1, báo cảnh báo và giới hạn ở −1 dBFS trước pipeline. Đây là giới hạn theo mẫu ở bước trộn, không bảo đảm đỉnh thực sau xử lý hoặc sau mã hóa AAC.
- Cắt lặng dùng một bản đồ từ tổng giọng trước pipeline. Lịch khẩu hình nằm trên trục gốc. Áp bản đồ chung cho hình và phụ đề. Cảnh báo nếu mốc cắt đi qua vùng chuyển cảnh.
- `scene` là chỉ số từ 0. Khoảng nhân vật phải nằm trong khoảng thực tế của cảnh sau khi trừ thời gian chồng. Ghép nhân vật lên nền đã căn khung trước bộ lọc tĩnh, camera, mờ dần và chuyển cảnh. Với bộ lọc tĩnh như blur, màu và vignette trên cảnh có nhân vật riêng, CPU xử lý cả nhóm trước khi tải lên D3D11. Lớp toàn cục ghép sau chuyển cảnh và xóa vùng, trước logo và phụ đề.
- `look_at` trỏ tới ID khác, so hoành độ neo chân gốc của hai nhân vật trước hiệu ứng camera. Nếu không có đích đang hiện diện hoặc cùng hoành độ thì dùng `facing`. Hai nhân vật có thể trỏ tới nhau mà không cần đánh giá đệ quy.

## Hoạt hình 2D · A5

- `animation.version` vẫn bằng 1. Tùy chọn `visemes` trỏ tới tệp JSON từ thư mục timeline. Với `audio.clips[i].visemes`, gốc là đầu tệp thoại. Với `animation.actors[i].lip_sync.visemes`, gốc là `lip_sync.start`. Không trừ thời gian cảnh lần nữa.
- [Mẫu tệp mốc](examples/bong/a5/bong0-1.json) yêu cầu `version` bằng 1. Hai mảng `manual` và `aligned` có thể bỏ trống. Mỗi phần tử gồm `start`, `end`, `shape`. Mốc tính theo giây, quy về micro giây, thuộc [đầu, cuối), không âm và không vượt khoảng thoại thực tế. Từ chối tên lạ, mốc đảo, mốc chồng trong cùng nguồn hoặc ảnh bắt buộc bị thiếu.
- Năm hình miệng gồm `closed`, `half`, `open`, `round` và `flat`. Bộ ảnh ba hình A2 vẫn dùng được nếu không gọi hai hình mới. Ảnh biểu cảm cùng tên có ưu tiên trước ảnh mặc định.
- Lấy mốc tay trước, sau đó mốc tự động, cuối cùng là âm lượng. Khi hết mốc ưu tiên, khôi phục hình đang hiệu lực kể cả khi hình nền đã đổi trong khoảng ghi đè. Lịch dùng lại cho xem trước, xuất, tua ngược, cắt lặng và phục hồi nguồn. Không đọc tệp theo từng khung. Xem [hướng dẫn A5](examples/bong/A5.md).

## Hoạt hình 2D · A6

- [Rig mẫu](examples/bong/a6/bong.json) giữ `version = 1`. Trường `skeleton` là tùy chọn. Ảnh nền tư thế tiếp tục có kích thước bằng `rig.size`. Mọi PNG bộ phận và đường dẫn `library` tính từ thư mục của rig. Cho phép xương không kèm ảnh và nhiều nút gốc. Thứ tự khai báo không ảnh hưởng quan hệ cha–con. Từ chối ID trùng, cha thiếu, chu trình, giới hạn đảo, mốc sai thứ tự, xương lạ và khoảng trụ không hợp lệ.
- Hỗ trợ 1–256 xương. Với xương gốc, `at` nằm trong hệ tọa độ rig, còn với xương con thì tính từ tâm xoay cha. `pivot` tính trên PNG. `limits` kẹp góc quay cục bộ trước khi cộng góc cha. Các lớp z bằng nhau vẽ theo thứ tự khai báo. `face_bone` cho mắt và miệng theo đầu. Thiếu trường này dùng cách ghép gương mặt cũ.
- [Thư viện phiên bản 1](examples/bong/a6/motions.json) có các tracks theo ID xương. Nội suy tuyến tính các mốc [giây cục bộ, góc độ, dx, dy]. `repeat` mặc định false. Khi có cả chu kỳ ảnh và chuyển động cùng tên thì kết hợp cả hai. Động tác chỉ có trong thư viện xương dùng nền idle. Khớp ngoài tracks giữ nguyên tư thế gốc.
- Mỗi mục `contacts` chỉ định một `bone` và `point` tính từ pivot, khoảng [start, end) cùng tùy chọn `release`. Các khoảng gồm cả nhả khóa không chồng nhau. Tái tính neo đường đi và hướng tại thời điểm tiếp đất rồi bù vị trí cả nhóm. Khi thả, độ bù giảm tuyến tính về 0. Camera và hiệu ứng cảnh áp dụng sau bước này.
- Cả hai backend dùng chung ảnh nhóm ghép trên CPU. Bộ nhớ đệm nhận diện cả tư thế khớp, hướng, mắt, miệng và ảnh nền. Chỉ tải lên GPU khi cần. Viền xoay lấy mẫu song tuyến tính trên màu đã nhân alpha rồi ghép theo alpha thẳng. Phần vượt khung rig bị cắt. Xem [giới hạn và phép đo A6](examples/bong/A6.md).

## Hoạt hình 2D · A7

- `batch` nhận danh sách JSON `{"version":1,"episodes":["a.json","b.json"]}`. Kiểm tra danh sách, tài nguyên và đích MP4/SRT trước khi mở bộ ghi đầu tiên. Dựng tuần tự, dừng ở tập lỗi. Đích của các tập đã hoàn thành được giữ lại. Mặc định dùng `.nzm-cache` cạnh danh sách.
- `--cache DIR` bật lưu lịch cho các lệnh timeline hoặc chọn thư mục chung cho batch. Khi không bật, JSON cũ không có trường `cache`. Báo cáo có `hits`, `misses`, `invalid`, `writes`, `errors`, `analysis_ms`, `lookup_ms`, `write_ms` và `records` theo thời gian nguồn (micro giây). Batch thành công có mảng `reports` theo thứ tự tập.
- Bộ đệm `mouth-v1` dùng BLAKE3 của PCM stereo 48 kHz, cửa sổ giọng, chế độ, phiên bản và nếu có thì nội dung tệp mốc và các hình miệng khả dụng. Khi thay thuật toán hoặc định dạng, tăng `VERSION` trong `cache.rs`. Ghi tệp tạm rồi đổi tên, kiểm tra khóa, tổng kiểm và thứ tự mốc khi đọc. Lỗi bộ đệm cho phép tính mới. Lỗi tài nguyên gốc vẫn trả lỗi.
- [Bộ thử A7](tools/test_a7.py) đo ảnh hưởng trước cắt lặng. Phân tích vùng thay đổi chỉ để tham khảo. Không dùng lại khung đã mã hóa.

## Hoạt hình 2D · A8

- Lệnh `film` trên Windows nhận `version: 1`, `shots` gồm đường dẫn timeline JSON hoặc H.264 MP4, `output` MP4 và `audio` tổng tùy chọn. Đường dẫn theo tệp danh sách. [Hợp đồng sử dụng](examples/mai/A8.md).
- `shots-v1` chứa các timeline đã dựng và tổng kiểm BLAKE3. Đổi phiên bản nhận dạng trong `film.rs` khi thay thuật toán dựng ảnh. Các tệp MP4 có sẵn được chuyển tiếp trực tiếp. Mỗi phần phải có thông số mã hóa tương thích, khung đều và không sắp lại thứ tự giải mã.
- [Bộ ghép](crates/nz_videoio_mf/src/join.rs) tính mốc từ chỉ số khung toàn phim, đặt lại thời điểm phát và giải mã, ghép luồng video nén rồi nén tiếng tổng một lượt. Nếu ghép lỗi, giữ tệp đích cũ.

## Hoạt hình 2D · A9

- `nzm voice list --json` và `nzm voice FILE --cache DIR --json` gọi ứng dụng phụ kèm theo ở `NZM-Voice/NZM-Voice.exe`. Tệp dự án không được chọn chương trình thực thi. Mẫu giọng và lệnh khác không đòi cài thêm vào nZ_System.
- [Danh sách thoại](examples/mai/a9/voices.json) nhận mốc giây, giọng từng vai, cảm xúc từng câu và điểm nhấn. Đầu ra là PCM16 stereo 48 kHz, thời lượng cố định. Chặn câu trùng của một vai, quá thời lượng, đích trùng tệp nguồn. Chỉ thay WAV sau khi trộn thành công. Báo cáo gồm số khung âm thanh, số lần dùng lại, số lần xử lý và thông tin từng câu.
- Thay đổi thuật toán cần tăng `VERSION` trong `tools/voice_a9.py`. Dấu vân tay bộ đệm dựa vào tiếng đầu vào sau khi căn độ dài và thông số xử lý câu. Kho bản thu Đọc Việt dùng khóa theo lời, giọng, sắc thái, tốc độ và phiên bản cầu nối.
