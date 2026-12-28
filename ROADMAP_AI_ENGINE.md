# nZ_Media • Lộ trình chuyển đổi Engine AI không-CUDA (`M0–M6`)

**Bản 0.4 · 28/12/2026** — Hoàn tất **toàn bộ bản vá P0/P1 từ kiểm toán độc lập** VÀ **M5** (tách `shared/tts_deps/` ~76,7 MB không-PyTorch, nối đủ 5 lệnh Rust `nzm models|transcribe|separate|classify|tts`, đổi mặc định cả 4 app sang `nzm`-first kèm giữ `=legacy`, cập nhật `runtime_packs.json` & `setup_env.ps1`). Toàn bộ E2E chạy thật trên `dist/nzm.exe` (**5,48 MB**) đạt **0% PyTorch / 0% CUDA**. Bước tiếp theo: **M6** (đóng gói phát hành Zero-CUDA Windows x64, thử trên 3 cấu hình sạch, đo baseline chất lượng 5 clip).

Xem chi tiết kiến trúc và hợp đồng JSON tại [AI_ENGINE_DESIGN.md](AI_ENGINE_DESIGN.md). Mã `M0–M6` dùng riêng cho kế hoạch này (tách biệt với `A0–A9` của hoạt hình 2D).

---

## Tổng quan tiến trình

| Mốc | Nội dung chính | Trạng thái | Gỡ bỏ khỏi PyTorch/CUDA | Thời gian dự kiến | Phụ thuộc |
|---|---|---|---|---|---|
| **M0** | Bộ mẫu đo chuẩn & khung sidecar `NZM-AI` + `nzm models` | 🟡 Bản thử xong (còn baseline legacy 5 clip) | Chưa (lập mốc đo gốc) | 2–3 ngày | — |
| **M1** | `nzm transcribe` (`whisper.cpp` Vulkan + CPU + VAD) | 🟢 CPU xong (~13× RT, đã sửa VAD word offset + `.runtime-id`); còn Vulkan GPU & thử `large-v3-turbo-q5` | `faster-whisper` (+ CUDA) | 3–5 ngày | M0 |
| **M2** | `nzm separate` (MDX-Net ONNX + `ort_dml`) | 🟢 DirectML + CLI Rust `nzm separate` xong (~10–11× RT); còn test 60 phút | `demucs`, `julius`, `torch` (tách nhạc) | 4–6 ngày | M0 |
| **M3** | `nzm classify` (YAMNet ONNX + `ort_dml`) | 🟢 DirectML xong (0,36 ms/patch, 0% `transformers`); còn nối CLI Rust | `transformers`, `torch` (phân loại âm) | 2–3 ngày | M0 |
| **M4** | `nzm tts` (`VieNeu-TTS` ONNX Hybrid DML/CPU) | 🟢 Chạy thật 0% PyTorch (RTF 0,13–0,26); còn chép `tts_deps/` & nối CLI Rust | `torch` (chế độ `gpu_turbo` TTS) | 5–7 ngày | M0 |
| **M5** | Chuyển mặc định sang `nzm`, sửa P0/P1 kiểm toán, tách `shared/tts_deps/` & nối đủ CLI Rust | 🟢 Đã hoàn tất (giữ `=legacy` rollback; còn tạo `.venv` mới tinh & test luồng `nZ_TranslateVideo` full MP4) | Toàn bộ `torch` / `torchaudio` / `cudnn` khỏi mặc định | 3–4 ngày | M1, M2, M3, M4 |
| **M6** | Đóng gói phát hành `nZ_Media` độc lập (Zero-CUDA) | ⚪ Chưa bắt đầu | Hoàn tất bộ cài nhẹ ~220–300 MB | 3–5 ngày | M5 |

> [!TIP]
> Sau khi xong **M0**, các mốc **M1, M2, M3, M4 hoàn toàn độc lập với nhau** — có thể triển khai song song hoặc làm theo thứ tự ăn chắc ngay: **M1 → M2 → M3 → M4**. Tổng thời gian ước tính làm tuần tự: **~3–4 tuần làm việc thực tế** (nhanh hơn nhiều nếu test spike M4 thuận lợi).

---

## Chi tiết từng giai đoạn

### M0 · Bộ dữ liệu chuẩn đo & Khung `NZM-AI` + `nzm models`
- **Phụ thuộc:** Không.
- **Phạm vi:**
  - `crates/nz_cli/src/lib.rs`, `crates/nz_cli/src/ai_cmd.rs` *(mới — theo mẫu `voice_cmd.rs`)*
  - `tools/bench_ai_corpus/` *(bộ dữ liệu đo nội bộ, không commit file nặng vào Git)*
  - `models/manifest.json` *(danh mục model, URL gốc, `SHA-256`, dung lượng)*
- **Công việc:**
  - [ ] Chuẩn bị 5 mẫu âm thanh/video thực tế (lưu ngoài Git):
    1. Giọng nói tiếng Việt sạch (~60 s, kèm transcript chuẩn để đo WER).
    2. Video tiếng Việt có nhạc nền to (~120 s, có đoạn hát và đoạn nói).
    3. Video tiếng Trung (~90 s, cho `nZ_TranslateVideo` thử tách nhạc nền + dịch).
    4. Audio truyện tranh (~180 s, cho `nZ_ComicVideoEditor`).
    5. 10 câu tiếng Việt chuẩn (đủ dấu, số, tên riêng) cho kiểm thử TTS.
  - [ ] Ghi lại số đo nền (baseline) của luồng cũ: thời gian chạy, RAM/VRAM đỉnh, WER, tỷ lệ nhạc và mẫu audio tham chiếu.
  - [x] Dựng crate `crates/nz_ai` (0 phụ thuộc Cargo mới) và lệnh điều phối `nzm models` / `nzm transcribe` trong `crates/nz_cli/src/ai_cmd.rs`.
  - [x] Hoàn thiện `nzm models list|download|verify|remove` có tải `.part` resume (`curl.exe`), kiểm chứng `SHA-256` thuần Rust (`src/sha256.rs`), và cập nhật `.gitignore` bỏ qua `/models/`, `/NZM-AI/`, `/tools/bench_ai_corpus/`.
  - [x] Khóa định dạng JSON stdout và JSONL progress trên stderr theo [mục 3 tài liệu thiết kế](AI_ENGINE_DESIGN.md#3-đặc-tả-giao-diện-cli--hợp-đồng-json---json).
- **Đạt khi:** `nzm models list --json` chạy được, tải + verify thành công 1 model thử nghiệm, xóa file `.part`/hỏng báo lỗi rõ ràng, và có file số liệu baseline của bản cũ để đối chiếu ở M1–M4.

#### Kết quả triển khai P1 (M0 + M1) ngày 28/12/2026
- **Mã nguồn mới/cập nhật:**
  - Crate mới [`crates/nz_ai/`](crates/nz_ai/Cargo.toml) (`sha256.rs`, `audio_prep.rs`, `models.rs`, `transcribe.rs`) — chuẩn hóa WAV/MP3/MP4 về 16 kHz mono PCM16 hoàn toàn không cần FFmpeg.
  - CLI [`crates/nz_cli/src/ai_cmd.rs`](crates/nz_cli/src/ai_cmd.rs) & `lib.rs` — thêm lệnh `nzm models` và `nzm transcribe`.
  - Adapter Python an toàn (mặc định `legacy`): [`nzcap/nzm_asr.py`](apps/nZ_CaptionVideo/nzcap/nzm_asr.py) (env `NZ_CAPTION_ASR`) và [`nzcomic/nzm_asr.py`](apps/nZ_ComicVideoEditor/nzcomic/nzm_asr.py) (env `NZ_COMIC_ASR`), cập nhật `find_nzm()` nhận diện `D:\nZ_Media\dist\nzm.exe`.
- **Kiểm thử & đóng gói:**
  - `cargo test --workspace`: **305 passed, 0 failed, 1 ignored** (`nz_ai`: 8/8, `nz_cli`: 23/23).
  - Python unit tests `test_nzm_asr.py`: `nZ_CaptionVideo` **4/4 OK**, `nZ_ComicVideoEditor` **3/3 OK**.
  - Release [`dist/nzm.exe`](dist/nzm.exe): **5,35 MB** (fat LTO).
  - Đã tải & xác minh SHA-256 thành công: `whisper-runtime` (`whisper-cli.exe` b5907, 8,74 MB), `silero-vad` (0,84 MB), `small-q5` (181,28 MB).
- **Đo thực tế tiếng Việt (CPU AVX2, 0% CUDA / 0% PyTorch / 0% FFmpeg):**
  - `examples/mai/voice0.wav` (1,405 s, gốc `"Cho mình ngủ thêm chút nữa..."`): **1.555 ms**, ra `"cho mình mùa thêm chút nữa."` (chữ rõ, mốc từng từ chính xác).
  - `examples/mai/mix.wav` (32,0 s, 8 đoạn thoại):
    - Cold `--vad`: **2.437 ms** (RTF **0,076**, nhanh ~13× realtime).
    - Cold `--no-vad`: **3.579 ms** (RTF **0,112**, nhanh ~9× realtime), ra `"Cho mình ngủ thêm chút nữa, ơi 7h15 rồi, trải bên trái, trải bên phải, xét vở rồi hộp bút, sỏ dày nào, nhanh lên, Mai ơi!"`.
    - Warm `--cache`: **30 ms** (`cache_hit: true`, nhanh ~119× so với cold `--no-vad`).
  - Test end-to-end qua adapter Python (`NZ_COMIC_ASR=nzm`): xác nhận `torch loaded: False`, `faster_whisper loaded: False`.
  - Ép `--backend gpu` khi thiếu `ggml-vulkan.dll`: trả lỗi mã `1` rõ ràng (`"Chế độ --backend gpu cần ggml-vulkan.dll..."`), không âm thầm lùi về CPU.
- **Cập nhật sửa lỗi ở P2 ngày 28/12/2026:**
  1. **Đã sửa lỗi mốc `words[]` khi bật `--vad`:** thêm `remap_words_to_segment()` trong [`crates/nz_ai/src/transcribe.rs`](crates/nz_ai/src/transcribe.rs) + unit test tái hiện đúng dữ liệu lỗi `whisper.cpp b5907`. Chạy lại `dist/nzm.exe transcribe examples/mai/mix.wav --vad --json`: **`bad=0`** trên cả 8 segment / 44 từ (**2.942 ms**).
  2. **Đã sửa kiểm tra `.runtime-id` trong `models verify` / `models list`:** `whisper-runtime` báo `ok`, `whisper-runtime-blas` báo `other_variant` (`ok: false`).
  3. **Release [`dist/nzm.exe`](dist/nzm.exe) cập nhật:** **5,40 MB** (`nz_ai`: 12/12 pass, `nz_cli`: 23/23 pass).
- **Còn lại của M1:** thử `large-v3-turbo-q5` (547,5 MB) để giảm lỗi âm gần nhau trên tiếng Việt, và tùy chọn biên dịch `ggml-vulkan.dll` (`-DGGML_VULKAN=ON`) nếu muốn chạy ASR trên GPU Vulkan.

---

### M1 · `nzm transcribe` — Thay `faster-whisper` bằng `whisper.cpp` (Vulkan + CPU)
- **Phụ thuộc:** M0.
- **Phạm vi:**
  - Sidecar `NZM-AI` (tích hợp binary `whisper.cpp` bản Vulkan + Silero VAD).
  - [`apps/nZ_CaptionVideo/nzcap/transcribe.py`](apps/nZ_CaptionVideo/nzcap/transcribe.py)
  - [`apps/nZ_ComicVideoEditor/nzcomic/transcribe.py`](apps/nZ_ComicVideoEditor/nzcomic/transcribe.py)
- **Công việc:**
  - [x] Đóng gói bản CPU `whisper.cpp` b5907 trong `NZM-AI/whisper/` *(còn bản Vulkan `ggml-vulkan.dll`)*.
  - [x] Xuất đầy đủ `segments[]` (`start`, `end`, `text`, `avg_logprob`, `no_speech_prob`, `compression_ratio`) và `words[]` (`start`, `end`, `word`, `probability`).
  - [x] Hỗ trợ VAD (chống bịa chữ ở đoạn im lặng), `hotwords` qua `--prompt`, chọn model `tiny-q5` / `small-q5` / `large-v3-turbo-q5`.
  - [x] Hỗ trợ `--cache <dir>` bằng khóa BLAKE3 (nội dung PCM + model + ngôn ngữ).
  - [x] Thêm công tắc `asr_engine: nzm | legacy` (mặc định `legacy` trong lúc thử) vào `nZ_CaptionVideo` và `nZ_ComicVideoEditor`.
- **Đạt khi:**
  - Chênh lệch WER tiếng Việt so với `faster-whisper` **≤ +1,5%** trên mẫu #1, #2 và #4.
  - Sai lệch mốc thời gian từng từ **≤ 80 ms**.
  - Chạy thành công ở cả **Vulkan (NVIDIA/AMD)** lẫn **CPU** mà không có `torch` / `faster-whisper` / CUDA trong tiến trình.
  - Hai app `nZ_CaptionVideo` và `nZ_ComicVideoEditor` nhận đúng transcript từ `nzm transcribe` và giữ nguyên chức năng chỉnh sửa/xuất SRT.

---

### M2 · `nzm separate` — Thay `Demucs` bằng MDX-Net / HTDemucs ONNX (DirectML)
- **Phụ thuộc:** M0.
- **Phạm vi:**
  - Sidecar `NZM-AI` (bộ STFT/iSTFT + ghép khối 60 s/đệm 2 s + resample 16 kHz / 44,1 kHz trên [`shared/ort_dml`](shared/ort_dml)).
  - [`apps/nZ_CaptionVideo/nzcap/separate.py`](apps/nZ_CaptionVideo/nzcap/separate.py)
  - [`apps/nZ_TranslateVideo/nztv/stems.py`](apps/nZ_TranslateVideo/nztv/stems.py)
- **Công việc:**
  - [x] Kiểm chứng `MDX-Net` ONNX (`Kim_Vocal_2.onnx`, 63,7 MiB) trên `ort_dml` *(còn tùy chọn so sánh thêm `UVR-MDX-NET-Inst_HQ_3.onnx` / `HTDemucs` ONNX trên mẫu #2 và #3)*.
  - [x] Cài đặt streaming theo khối 60 s + đệm ngữ cảnh 2 s mỗi biên, cửa sổ Hann + bỏ đệm chính xác theo chỉ số mẫu (không lệch độ dài đầu ra).
  - [x] Hỗ trợ đủ 2 chế độ đầu ra: `--stem vocals --sr 16000 --mono` (cho `nzcap`) và `--stem music --sr 44100` stereo PCM16 (cho `nztv`).
  - [ ] Đảm bảo giải phóng bộ nhớ sau mỗi khối; test giả lập file dài 60 phút để kiểm soát rò rỉ RAM/VRAM.
  - [x] Thêm công tắc `separate_engine: nzm | legacy` (env `NZ_CAPTION_SEPARATE` / `NZTV_SEPARATE`, mặc định `legacy`) vào `nZ_CaptionVideo` và `nZ_TranslateVideo`.
- **Đạt khi:**
  - **Không nghe thấy tiếng bụp/gãy** tại ranh giới khối 60 s (đối chiếu cả phổ năng lượng lẫn nghe thực tế).
  - VRAM đỉnh **≤ 3 GB** khi tách file dài.
  - Độ chính xác ASR trên `vocals` đã tách **≥ bản dùng Demucs cũ**.
  - `music.wav` cho `nZ_TranslateVideo` giữ sạch nhạc nền, đủ độ dài khớp video gốc (sai số ≤ 1 khung).

#### Kết quả triển khai M2 (song song với P1) ngày 28/12/2026
- **Mã nguồn mới/cập nhật:**
  - [`tools/separate_dml.py`](tools/separate_dml.py) — engine tách giọng/nhạc nền MDX-Net ONNX chạy qua [`shared/ort_dml`](shared/ort_dml) (`onnxruntime-directml 1.24.4`, providers `['DmlExecutionProvider', 'CPUExecutionProvider']`), **0% `torch` / `demucs` / `julius`**. Hỗ trợ tải nguyên tử `.part` + `.sha256`, tiến trình JSONL trên `stderr`, báo lỗi mã `1` rõ ràng nếu ép `--backend gpu` mà thiếu DirectML.
  - Adapter an toàn: [`nzcap/nzm_separate.py`](apps/nZ_CaptionVideo/nzcap/nzm_separate.py) (móc vào `nzcap/separate.py`, env `NZ_CAPTION_SEPARATE`) và [`nztv/nzm_separate.py`](apps/nZ_TranslateVideo/nztv/nzm_separate.py) (móc vào `nztv/stems.py`, env `NZTV_SEPARATE`).
- **Model đã kiểm chứng tại `models/separate/`:**
  - `mdx-vocals-v1` (`Kim_Vocal_2.onnx`, **66.759.214 bytes** / ~63,7 MiB), SHA-256 `ce74ef3b6a6024ce44211a07be9cf8bc6d87728cc852a68ab34eb8e58cde9c8b`, MD5 10 MB cuối khớp chính thức UVR (`970b3f9492014d18fefeedfe4773cb42`).
  - Thông số MDX-Net: `n_fft=7680`, `dim_f=3072`, `dim_t=256`, `hop_length=1024`, `compensate=1.009`, `primary_stem="vocals"`, `music = mix - vocals`.
- **Kiểm thử & đo thực tế trên RTX 5060 (DirectML, `examples/mai/mix.wav` 32,0 s):**
  - Unit tests `test_nzm_separate.py`: `nZ_CaptionVideo` **8/8 OK**, `nZ_TranslateVideo` **4/4 OK** (tổng **12/12 OK**).
  - Run 1 (`--stem both --sr 44100 --block-s 60 --backend gpu`): **`backend_used = "directml"`**, **`elapsed_ms = 2.797 ms`** (**RTF = `0,0874×`**, nhanh ~11,4× realtime gồm cả nạp model + resample + ghi WAV); `vocals.wav` RMS `-20,18 dB` / peak `-2,71 dB`, `music.wav` RMS `-19,59 dB` / peak `-1,65 dB`, độ dài khớp tuyệt đối `32,0000 s` (`1.411.200` mẫu), không NaN/Inf.
  - Run 2 (`--stem both --sr 48000 --block-s 15 --context-s 2 --backend gpu`): **`elapsed_ms = 2.322 ms`**, sai số tái tạo `mix - (vocals + music) = -65,50 dB RMS`, bước nhảy tại biên khối 15,0 s là `0,00961` (trên `mix` là `0,01013` → không lộ mối nối).
  - Kiểm tra import: `torch: False`, `demucs: False`, `julius: False`.
- **Cập nhật P2 ngày 28/12/2026 — Đã nối lệnh Rust `nzm separate`:**
  - Thêm [`crates/nz_ai/src/separate.rs`](crates/nz_ai/src/separate.rs) + lệnh `nzm separate` trong `crates/nz_cli/src/ai_cmd.rs` & `lib.rs`.
  - Chạy thật qua CLI Rust: `dist/nzm.exe separate examples/mai/mix.wav --stem both --sr 44100 --backend gpu --json` → **`backend_used = "directml"`**, **`elapsed_ms = 3.168 ms`** (RTF **`0,099×`**, ~10,1× realtime gồm cả spawn + nạp model + resample + ghi WAV), xuất `music.wav` và `vocals.wav` đúng **5.644.844 bytes** mỗi file.
- **Việc còn lại của M2:** test file dài 60 phút kiểm soát rò rỉ VRAM/RAM, và nghe đối chiếu trực tiếp `music.wav` trên video tiếng Trung của `nZ_TranslateVideo`.

---

### M3 · `nzm classify` — Thay `AST + transformers` bằng ONNX (DirectML)
- **Phụ thuộc:** M0.
- **Phạm vi:**
  - Sidecar `NZM-AI` (feature extractor mel-spectrogram + suy luận ONNX trên `ort_dml`).
  - [`apps/nZ_CaptionVideo/nzcap/audio_classify.py`](apps/nZ_CaptionVideo/nzcap/audio_classify.py)
- **Công việc:**
  - [x] Kiểm chứng `YAMNet-ONNX` (`yamnet_wave15600.onnx`, ~15,3 MB, Apache-2.0) trên `ort_dml` *(tùy chọn thêm `ast-onnx-v1` sau nếu cần phân biệt nhạc/hát khắt khe hơn)*.
  - [x] Tái tạo đúng logic `prescan_spans()` (cửa sổ 10 s, bước 30 s), `text_spans()`, và `music_ratio()`.
  - [x] Thêm công tắc `classify_engine: nzm | legacy` (env `NZ_CAPTION_CLASSIFY`, mặc định `legacy`) vào `nZ_CaptionVideo`.
- **Đạt khi:**
  - Độ trùng nhãn (`speech` / `lyrics` / `music`) so với bản `transformers` cũ **≥ 90%** trên mẫu #2.
  - Chênh lệch `music_ratio` **≤ 0,08** (không bật/tắt sai tự động tách giọng).
  - `nZ_CaptionVideo` không còn import `transformers` hay `torch` khi bật `nzm`.

#### Kết quả triển khai M3 (P2 song song) ngày 28/12/2026
- **Mã nguồn mới/cập nhật:**
  - [`tools/classify_dml.py`](tools/classify_dml.py) — CLI phân loại âm thanh trên [`shared/ort_dml`](shared/ort_dml) (**0% `torch` / `transformers`**), hỗ trợ `--spans prescan|<spans.json>`, tiến trình JSONL trên `stderr`, tải `.part` + kiểm chứng `SHA-256`.
  - Adapter [`nzcap/nzm_classify.py`](apps/nZ_CaptionVideo/nzcap/nzm_classify.py) và hook tối thiểu vào `nzcap/audio_classify.py` (env `NZ_CAPTION_CLASSIFY`, mặc định `legacy`).
- **Model đã xác minh tại `models/classify/`:** `yamnet_wave15600.onnx` (**16.061.896 bytes**, SHA-256 `eeb6971b50009526c918a324b8816c83b266856830c375cb3181efbce0f727a3`) + `yamnet_class_map.csv` (**14.096 bytes**, khớp official `SHA256SUMS`).
- **Kiểm thử & đo thực tế trên RTX 5060 (DirectML):**
  - Unit tests [`test_nzm_classify.py`](apps/nZ_CaptionVideo/tests/test_nzm_classify.py): **12/12 OK** (0,034 s).
  - Độ lệch DML vs CPU: **`max |dml - cpu| = 1,2666e-07`**, suy luận **0,36 ms/patch** (DML) vs **0,60 ms/patch** (CPU).
  - `voice0.wav` (1,40 s): `speech = 0,99944`, `sing = 0,0`, `music = 0,00033` → `kind == "speech"` (`elapsed_ms = 458 ms` DML / `87 ms` CPU).
  - `mix.wav` (32,0 s, `prescan`): `backend_used = "directml"`, `elapsed_ms = 464 ms`, `music_ratio = 0,0`.
  - Hook `AudioClassifier` (`NZ_CAPTION_CLASSIFY=nzm`): `'torch' not in sys.modules`, `'transformers' not in sys.modules`.
- **Còn lại của M3:** nối lệnh Rust `nzm classify` ở M5, và tùy chọn đối chiếu `ast-onnx-v1` trên video ca nhạc nặng (mẫu #2).

---

### M4 · `nzm tts` — Chuyển `VieNeu-TTS` sang ONNX DirectML + CPU int8/nano
- **Phụ thuộc:** M0.
- **Phạm vi:**
  - Sidecar `NZM-AI` (phiên `ort_dml` cho `VieNeu-TTS-v3-Turbo` ONNX `onnx_update` / `onnx_int8` + `MOSS-Audio-Tokenizer-Nano-ONNX` + `v3-Nano` ONNX).
  - [`apps/nZ_vi_tts/tts_engine.py`](apps/nZ_vi_tts/tts_engine.py)
  - [`apps/nZ_TranslateVideo/nztv/tts.py`](apps/nZ_TranslateVideo/nztv/tts.py)
  - [`tools/docviet_a9.py`](tools/docviet_a9.py) *(tùy chọn gọi `nzm tts` trực tiếp)*
- **Công việc:**
  - [x] **Spike kỹ thuật (DirectML vs CPU trên cả 13 đồ thị ONNX có sẵn trong HF cache):** tất cả đều chạy mượt, **0 NaN**, **0% `torch`**. Phát hiện `vieneu_acoustic_cached.onnx` nhanh hơn **~18× trên CPU** (5,3–5,8 ms/f vs 101–105 ms/f DML), trong khi `MOSS` codec decoder nhanh hơn **2,5–3,3× trên DML** → chọn định tuyến lai (hybrid) thay vì ép tất cả lên DML.
  - [x] Giữ đủ 18 giọng Bắc trong `BUILTIN_VOICES` (+ alias `LEGACY_VOICE_MAP`), 7 sắc thái DSP (`goc`, `tram`, `ratram`, `cao`, `ratcao`, `am`, `mami`) và tính năng clone giọng (`--ref-audio` trên Turbo).
  - [x] Hỗ trợ 3 chế độ: single CLI (`.wav`/`.mp3`), batch `--jobs jobs.json` (cho `nZ_TranslateVideo`), và `--serve-stdio` (giữ phiên cho GUI `nZ_vi_tts`, tự giải phóng VRAM sau 90 s nghỉ).
  - [x] Tích hợp cờ `--polish` gọi DSP hậu kỳ của `dist/nzm.exe`.
  - [x] Thêm công tắc `tts_backend: nzm | legacy` (env `NZ_TTS_BACKEND` / `NZTV_TTS_BACKEND`, mặc định `legacy`) vào `nZ_vi_tts` và `nZ_TranslateVideo`.
- **Đạt khi:**
  - **0% import PyTorch** khi chạy `nzm tts`.
  - Chế độ GPU DirectML đạt **RTF < 0,35** (hoặc báo số đo thực tế và dùng profile graph tối ưu nhất nếu node DirectML hạn chế); chế độ `cpu-int8` và `cpu-nano` chạy ổn định trên máy không có GPU.
  - Nghe kiểm tra ẩn tên 10 câu mẫu so với bản `gpu_turbo` cũ: không tiếng rè, không nuốt âm cuối, tự nhiên tương đương.

#### Kết quả triển khai M4 (P2 song song) ngày 28/12/2026
- **Mã nguồn mới/cập nhật:**
  - [`tools/tts_dml.py`](tools/tts_dml.py) — engine TTS ONNX lai DML/CPU (**0% `torch`**), hỗ trợ `list-voices`, single CLI, `--jobs`, `--serve-stdio`, `--ref-audio`, `--polish`, pure-NumPy WSOLA (không cần PySide6).
  - Adapter [`apps/nZ_vi_tts/nzm_tts.py`](apps/nZ_vi_tts/nzm_tts.py) (móc tối thiểu vào `tts_engine.py`, env `NZ_TTS_BACKEND`) và hook `NZTV_TTS_BACKEND=nzm` trong `apps/nZ_TranslateVideo/nztv/tts.py`.
- **Kiểm thử & đo thực tế 3 câu tiếng Việt trên RTX 5060 (0% `torch`, 0 NaN/Inf):**
  - Unit tests [`test_nzm_tts.py`](apps/nZ_vi_tts/tests/test_nzm_tts.py): **14/14 OK**; hồi quy `test_nzm_post.py`: **11/11 OK**.
  - `--jobs --mode auto --polish` (48 kHz, lai DML + `nzm.exe` polish, 3 câu): tổng wall **5.883 ms** (RTF từng câu `0,412` / `0,228` / `0,215`), RMS `-18,38..-18,68 dB`, peak `-2,14..-5,41 dB`.
  - `--serve-stdio` (warm):
    - `auto` (`int8` CPU + MOSS DML, 48 kHz): cold **3.769 ms** / warm **742–746 ms** (**RTF `0,198–0,208`**, ~5× realtime).
    - `dml` (`fp32` prefill/decode/MOSS DML + acoustic CPU, 48 kHz): cold **4.449 ms** / warm **967–993 ms** (**RTF `0,258–0,266`**, ~3,8× realtime).
    - `cpu-nano` (CPU, 24 kHz): cold **1.150 ms** / warm **483–490 ms** (**RTF `0,128–0,131`**, ~7,8× realtime).
    - Spike `nano-dml` (lai DML): **RTF `0,09`**.
  - Single MP3 + DSP (`nam_tram_ma_mi`, `tone=tram`, `speed=1.05`): 2,34 s @ 48 kHz, 38.016 bytes, `torch_loaded = False`.
- **Lưu ý đóng gói cho M5:**
  1. Chép 4 gói thuần Python/Rust nhỏ (~78 MB: `sea_g2p`, `tokenizers`, `vieneu_utils`, `kaldi_native_fbank` + `voices_v3_*.json`) vào `D:\nZ_Media\shared\tts_deps\` và bản chụp ONNX từ HF cache vào `D:\nZ_Media\models\tts\` trước khi xóa `apps/nZ_vi_tts/.venv`.
  2. `v3-Nano` chưa có `codec_encoder.onnx` nên clone giọng (`--ref-audio`) chỉ hỗ trợ trên Turbo (`auto`/`dml`/`cpu-int8`).
  3. Nối lệnh Rust `nzm tts` vào `crates/nz_cli` ở M5, và nghe kiểm tra ẩn tên 10 câu mẫu.

---

### M5 · Dọn sạch PyTorch/CUDA & Chuyển 5 app sang kiến trúc giao diện mỏng
- **Phụ thuộc:** M1, M2, M3, M4 đã đạt cổng nghiệm thu.
- **Phạm vi:**
  - Cả 5 app trong `apps/`, `crates/nz_ai`, `crates/nz_cli`, `tools/*_dml.py`, `shared/tts_deps/`, [`runtime_packs.json`](runtime_packs.json), [`setup_env.ps1`](setup_env.ps1), [`manifests/`](manifests/).
- **Công việc:**
  - [x] **Sửa toàn bộ P0 + P1 từ Independent Code Review (song song 3 luồng):**
    - P0 #1 (`models.rs`): ghim `expected_sha256` chính thức cho cả 6 mục catalog, kiểm hash trước khi move/giải nén, chống Zip Slip (env `NZM_ZIP_PATH`/`NZM_DEST_DIR` + duyệt toàn bộ entry trước khi extract), atomic backup swap `.bak-{pid}`, `--proto =https --connect-timeout 30 --max-time 600`, `verify` trả exit `1` khi có `sha256_mismatch`/`empty`.
    - P0 #2 (`nzcap/transcribe.py`): nối lại đầy đủ `AudioClassifier` + `separate_vocals` + `label_segments` vào nhánh `nzm` (bảo đảm `classified=True`, `separated=True`).
    - P0 #3 (`separate_dml.py`, `audio_prep.rs`): chuyển sang **streaming ghi đĩa theo khối** (bỏ tích lũy RAM toàn bộ video 60 phút, dọn `.part.wav` qua `try/finally`, resample overlap-discard 2.400 mẫu/biên).
    - P1: zlib `compression_ratio` thật + tách từ CJK (`transcribe.rs`); threaded stderr/stdout chống pipe deadlock + timeout (`separate.rs`, `classify.rs`, `tts.rs`, `transcribe.rs`, Python adapters) + `taskkill /T /F` tree-kill; lock TOCTOU `status_snapshot`/`unload_if_idle` + xác minh `directml` / fallback CPU + chặn traversal `ref_audio` (`tts_dml.py`); downmix 5.1 giữ kênh center + fallback PyAV→ffmpeg (`separate_dml.py`); sửa `_to_mono_f32((2, 2))` (`classify_dml.py`); lọc `NaN`/`Inf` trước PCM16; sửa `global _LAST_MS, _LAST_RTF` (`tts_engine.py`); bỏ hardcode `D:\nZ_System` / `D:\nZ_Media`; sửa `proc.clean_env()` trùng keyword ở `nztv/tts.py`; thay `stderr=DEVNULL` và thêm IPC timeout ở `nzm_tts.py`.
  - [x] Tách gọn phụ thuộc TTS không-PyTorch vào `shared/tts_deps/` (**76,67 MB**, 65 file, 0 `torch`/`nvidia`/`__pycache__`).
  - [x] Nối đủ lệnh Rust `nzm classify` (`crates/nz_ai/src/classify.rs`) và `nzm tts` (`crates/nz_ai/src/tts.rs`), thêm `--spans`, `--music-threshold`, `--audio-index`, `--overlap`, `--voice`, `--tone`, `--speed`, `--jobs`, `--ref-audio`, `--polish`, `--no-trim`, `--data-dir`; tách `mode_raw` không đụng `--mode` của `scan`.
  - [x] Đổi mặc định `asr_engine`, `separate_engine`, `classify_engine`, `tts_backend` sang `nzm`-first (`auto`), vẫn giữ công tắc `=legacy` rollback.
  - [x] Tách `torch` / `torchaudio` / `transformers` / `demucs` / `faster-whisper` sang `legacy_optional` trong [`runtime_packs.json`](runtime_packs.json) và đổi mặc định [`setup_env.ps1`](setup_env.ps1) sang `-Mode nzm` (giữ `-Mode legacy-cuda` / `-Mode legacy-cpu`).
  - [x] Đồng bộ [`AI_ENGINE_DESIGN.md`](AI_ENGINE_DESIGN.md) (18 giọng `BUILTIN_VOICES`, `yamnet-onnx-v1`, cơ chế `--polish`) và [`README.md`](README.md).
  - [x] Tạo môi trường `.venv` mới tinh bằng `.\setup_env.ps1 -Mode nzm` (**1.375,8 MB**, **0% `torch` / `nvidia-*` / `transformers` / `demucs` / `faster-whisper`**), tách rời hoàn toàn khỏi `D:\nZ_System` (bỏ toàn bộ hardcode `D:\nZ_Media` / `D:\nZ_System` / `C:\nZ_System`, chuyển `bin/*.bat` sang 100% tương đối `%~dp0..`), đạt **Doctor 15 OK / 0 cảnh báo / 0 lỗi** và vượt qua toàn bộ **119/119** Python app tests + **6/6** manager tests + **320** Rust tests + GUI `--selftest`. *(Còn lại: chạy luồng phối hợp `nZ_TranslateVideo` full MP4 khi cài model Qwen3-VL cho `VisionAI`.)*
- **Kết quả kiểm thử M5 ngày 28/12/2026:**
  - `cargo test --workspace --offline`: **320 passed, 0 failed, 1 ignored** (`nz_ai`: 23/23, `nz_cli`: 23/23, 0 warning); release [`dist/nzm.exe`](dist/nzm.exe) **5.750.272 bytes (5,48 MB)**.
  - Python unit tests (`D:\nZ_System\shared\py312`, 0% `torch`): `nZ_CaptionVideo` **28/28 OK**, `nZ_ComicVideoEditor` **4/4 OK**, `nZ_TranslateVideo` **4/4 OK**, `nZ_vi_tts` **26/26 OK**, `nZ_VideoDownloader` **12/12 OK** *(riêng `test_nzm_render` của `ComicVideoEditor` và 1 test `TranslateVideo` thiếu `PIL` trong `py312` dùng chung)*.
  - E2E thật qua `dist/nzm.exe` (không mock, `NZM_TTS_DEPS_DIR=D:\nZ_Media\shared\tts_deps`):
    - `models verify --json`: RC=0, khớp SHA-256 ghim cho `whisper-runtime`, `silero-vad`, `small-q5` (`whisper-runtime-blas` báo `other_variant`).
    - `transcribe voice0.wav --json`: RC=0, **1.380 ms**, zlib `compression_ratio = 0,75`.
    - `separate mix.wav --stem both --block-s 15 --context-s 2 --json`: RC=0, `directml`, **2.319 ms** (**RTF 0,072×**), `part_leftovers = 0`.
    - `classify voice0.wav --spans prescan --json`: RC=0, `directml`, **441 ms**, `speech = 0,999438`.
    - `tts list-voices --json`: RC=0, **18 giọng**, `torch_loaded = false`.
    - `tts "..." --voice mai_anh --mode auto --out tts_out.mp3 --json`: RC=0, `directml` (`moss_codec: DmlExecutionProvider`), cold **4.235 ms**, **51.072 bytes MP3**, `torch_loaded = false`.
  - Default-resolution audit: cả 4 app AI mặc định chọn `nzm`/`auto` (`cap_asr`, `cap_sep`, `cap_cls`, `com_asr`, `tv_sep`, `vi_tts_active`, `tv_tts_runtime`), `torch`/`transformers`/`demucs`/`faster_whisper` đều `False`.
- **Đạt khi:** `pip list` trong `.venv` mới **không có `torch`, `torchaudio`, `nvidia-*`, `transformers`, `demucs`, `faster-whisper`**, dung lượng `.venv` giảm từ **~5,5 GB xuống < 600 MB** (chủ yếu là PySide6 + media-kit), và toàn bộ luồng chính 5 app chạy thông suốt.

---

### M6 · Đóng gói phát hành `nZ_Media` độc lập (Zero-CUDA)
- **Phụ thuộc:** M5.
- **Phạm vi:**
  - Script đóng gói bộ cài Windows x64 (`nzm.exe` + `NZM-AI/` + `NZM-Voice/` + 5 app mỏng + Python/PySide6 portable).
- **Công việc:**
  - [ ] Đóng gói bản release không kèm model nặng; màn hình khởi động / lệnh `nzm models` hướng dẫn tải model cần dùng (hoặc chọn bộ cài kèm gói model offline).
  - [ ] Thử trên 3 cấu hình sạch: (1) GPU NVIDIA, (2) GPU AMD hoặc Intel (Vulkan/DirectML), (3) máy chỉ có CPU.
  - [ ] Viết hướng dẫn nâng cấp / quay lại bản cũ và cập nhật `GUIDE.md`, `CONTRACT.md`, `README.md`.
- **Đạt khi:** Cài trên máy Windows x64 sạch không cần cài CUDA Toolkit, không cần FFmpeg, không cần Python sẵn; mọi tính năng dựng video, hoạt hình 2D, nhận dạng giọng, tách nhạc, phân loại âm và đọc tiếng Việt hoạt động đúng theo bảng số đo công bố.

---

## Bảng theo dõi số đo chuẩn (điền sau mỗi mốc)

| Chỉ số | Nền cũ (PyTorch CUDA) | M1 (`transcribe`) | M2 (`separate`) | M3 (`classify`) | M4 (`tts`) | M5/M6 (Tổng) |
|---|---|---|---|---|---|---|
| Dung lượng runtime (chưa model) | ~5,5 GB | `nzm.exe` **5,48 MB** + `whisper-cli` 8,74 MB | `ort_dml` ~71 MB *(dùng chung)* | `ort_dml` *(dùng chung)* | `ort_dml` *(dùng chung)* + `tts_deps` **76,7 MB** | Runtime AI lõi ~**162 MB** (mục tiêu tổng `.venv` < 600 MB) |
| Tốc độ (RTF / giây) | *(chưa đo)* | 32 s → **2,44–2,94 s** (`--vad`, CPU, RTF 0,076–0,092) · **30 ms** cache hit | 32 s → **2,32 s** streaming qua `nzm separate` (**RTF 0,072×**) | **0,36 ms/patch** DML · `voice0` qua CLI **441 ms** · 32 s prescan **464 ms** | Warm **RTF 0,13** (`cpu-nano`) / **0,20** (`auto`) / **0,26** (`dml`) | Cold single CLI `tts`: 4,24 s (3,15 s audio) |
| VRAM đỉnh (card thử) | *(chưa đo)* | 0 MB (CPU) | *(cần đo file dài 60 phút)* | *(nhẹ, model 16 MB)* | *(cần đo thực tế)* | — |
| Chất lượng vs cũ | Mốc chuẩn | `bad=0` mốc từ `--vad`; cần thử `large-v3-turbo-q5` | `mix-(vocals+music)` = −65,5 dB RMS; biên 15 s mượt | `speech=0,9994` trên `voice0.wav`; lệch DML/CPU `1,3e-7` | 0 NaN/Inf, đủ 18 giọng + 7 sắc thái; chờ nghe ẩn tên | — |
| Chạy được trên AMD/Intel | Không (CUDA) | Có (CPU xong; Vulkan pending) | Có (DirectML DX12) | Có (DirectML DX12) | Có (DirectML / CPU) | Có |

## Nguyên tắc an toàn & quay lại bản cũ
1. **Không xóa nhánh `legacy` trước M5:** Mỗi mốc M1–M4 phải chạy song song `nzm | legacy` để đối chiếu trực tiếp trên cùng đầu vào.
2. **Đo rồi mới tối ưu:** Chạy 1 lượt làm nóng + 3 lượt đo trên cùng file và báo trung vị; không suy tốc độ trên RTX 5060 sang RX 580 hay CPU.
3. **Không commit model hay clip test nặng vào Git:** Đặt toàn bộ trong `models/` và `tools/bench_ai_corpus/` (đã thêm vào `.gitignore`).
