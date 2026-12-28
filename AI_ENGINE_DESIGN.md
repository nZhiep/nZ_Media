# nZ_Media • Thiết kế Engine AI không-CUDA (`nzm-ai`)

**Bản đề xuất 0.1 · 28/12/2026** — Kế hoạch chuyển đổi toàn bộ 4 tác vụ AI đang kéo PyTorch + CUDA (~5,5 GB, chỉ chạy GPU NVIDIA) trong `D:\nZ_Media\apps\` sang đầu mối CLI `nzm` dùng **Vulkan (`whisper.cpp` / `llama.cpp`) + ONNX Runtime DirectML (`ort_dml`) + CPU dự phòng** (~130–180 MB runtime GPU, chạy trên mọi card NVIDIA, AMD và Intel).

Tài liệu liên quan: [Lộ trình phát triển M0–M6](ROADMAP_AI_ENGINE.md) · [Hợp đồng chung nZ_Media](CONTRACT.md) · [Thiết kế hoạt hình 2D](ANIMATION_DESIGN.md).

---

## Mục tiêu & nguyên tắc

- **Loại bỏ PyTorch + CUDA (~5,5 GB)** khỏi bộ `D:\nZ_Media`, thay bằng runtime AI gọn nhẹ ~130–180 MB chạy đa hãng GPU (NVIDIA / AMD / Intel) và có đường CPU dự phòng.
- **Giữ nguyên lõi `nzm.exe` gọn ~5 MB:** Không nhồi DLL AI vào `nzm.exe`. Toàn bộ backend AI đặt trong sidecar `NZM-AI/` nằm cạnh `nzm.exe`, thống nhất theo đúng mẫu kiến trúc A9 ([`crates/nz_cli/src/voice_cmd.rs`](crates/nz_cli/src/voice_cmd.rs) → `NZM-Voice/NZM-Voice.exe`).
- **Tách riêng Engine và Model:** Code điều phối, giao thức CLI `--json`, xử lý tiền/hậu kỳ âm thanh và cache đều nằm trong `nZ_Media`. File trọng số model (`.bin`, `.gguf`, `.onnx`) lưu tách riêng tại thư mục `models/`, tải theo nhu cầu kèm kiểm chứng `SHA-256`.
- **Chuyển đổi an toàn, không phá app cũ:** Trong các mốc M1–M4, mọi app giữ công tắc `engine: nzm | legacy`; chỉ gỡ mặc định PyTorch/CUDA sau khi từng mốc vượt cổng nghiệm thu ở M5.

> [!IMPORTANT]
> Lõi `nzm.exe` (`crates/`) hiện **đã 0% CUDA và 0% PyTorch**: dựng hình/hiệu ứng dùng **Direct3D 11 + HLSL Compute** (`nz_gpu_d3d11`), mã hóa/giải mã video dùng **Media Foundation** (`nz_videoio_mf`), quét chữ dùng **WinRT OCR** (`nz_scan`), và dự phòng bằng **CPU (`rayon`)**. Các app không dùng AI (`nZ_VideoDownloader`, `NZM-Voice` WORLD DSP) và `nZ_VisionAI` (`llama.cpp`) cũng không cần PyTorch.

---

## 1. Kiểm kê thực tế các điểm phụ thuộc PyTorch / CUDA

Rà soát trực tiếp mã nguồn trong `D:\nZ_Media\apps\` cho thấy có **đúng 4 tác vụ AI** đang kéo `torch` / `torchaudio` / `transformers`:

| # | Tác vụ AI | File nguồn hiện tại | Thư viện đang kéo | Yêu cầu I/O thực tế | Lệnh `nzm` thay thế |
|---|---|---|---|---|---|
| 1 | **Nhận dạng lời nói (ASR)** | [`nzcap/transcribe.py`](apps/nZ_CaptionVideo/nzcap/transcribe.py)<br>[`nzcomic/transcribe.py`](apps/nZ_ComicVideoEditor/nzcomic/transcribe.py)<br>*(được `nZ_TranslateVideo` gọi lại)* | `faster-whisper`, `ctranslate2` *(CUDA kéo DLL cuBLAS/cuDNN)* | Vào: audio/video (chuẩn hóa mono 16 kHz f32).<br>Tùy chọn: `language`, `beam_size`, `word_timestamps`, `vad_filter`, `hotwords`.<br>Ra: `segments[]` gồm `start`, `end`, `text`, `avg_logprob`, `no_speech_prob`, `compression_ratio`, `words[{start, end, word, probability}]`. | `nzm transcribe` *(Vulkan / CPU qua `whisper.cpp`)* |
| 2 | **Tách giọng / nhạc nền** | [`nzcap/separate.py`](apps/nZ_CaptionVideo/nzcap/separate.py)<br>[`nztv/stems_worker.py`](apps/nZ_TranslateVideo/nztv/stems_worker.py) | `demucs` (`htdemucs`), `torch`, `julius` | Vào: video/audio.<br>Xử lý theo khối **60 s + đệm ngữ cảnh 2 s mỗi biên** để tránh hết VRAM trên video dài.<br>Ra: `nzcap` cần **vocals 16 kHz mono f32**; `nztv` cần **music (no_vocals) 44,1 kHz stereo PCM16 WAV**. | `nzm separate` *(DirectML / CPU qua `ort_dml` + MDX-Net / HTDemucs ONNX)* |
| 3 | **Phân loại âm thanh** | [`nzcap/audio_classify.py`](apps/nZ_CaptionVideo/nzcap/audio_classify.py) | `transformers`, `torch` (`MIT/ast-finetuned-audioset-10-10-0.4593`) | Vào: audio 16 kHz mono + danh sách cửa sổ ~10 s (`prescan` hoặc vùng có chữ).<br>Ra: điểm `(speech, sing, music)` cho từng cửa sổ → tính `music_ratio` (tự bật tách giọng) và gắn nhãn `speech` / `lyrics` / `music`. | `nzm classify` *(DirectML / CPU qua `ort_dml` + AST-ONNX / YAMNet-ONNX)* |
| 4 | **Đọc tiếng Việt (TTS)** | [`nZ_vi_tts/tts_engine.py`](apps/nZ_vi_tts/tts_engine.py)<br>[`nztv/tts.py`](apps/nZ_TranslateVideo/nztv/tts.py)<br>[`tools/docviet_a9.py`](tools/docviet_a9.py) | `vieneu`, `torch` *(chỉ chế độ `gpu_turbo`)* | **Phát hiện quan trọng:** `VieNeu-TTS` **đã có sẵn model ONNX chính chủ** (`pnnbao-ump/VieNeu-TTS-v3-Turbo` nhánh `onnx_int8` & `onnx_update` + `OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX`, và `v3-Nano` `text_encoder.onnx`), hiện chỉ chạy ONNX trên CPU. Cần giữ **18 giọng Bắc** (`BUILTIN_VOICES`), clone giọng (`ref_audio`), sắc thái DSP và chế độ batch `jobs.json`. | `nzm tts` *(DirectML / CPU int8 / CPU nano qua `ort_dml`)* |

**Các thành phần đã 0% PyTorch (không cần viết lại):**
- `nzm.exe` core (dựng video, phụ đề, hoạt hình 2D A1–A8, hậu kỳ âm thanh DSP).
- `NZM-Voice` (đổi giọng WORLD vocoder A9).
- `nZ_VideoDownloader` (tải video/nhạc).
- `nZ_VisionAI` (`llama.cpp` Vulkan / CUDA độc lập).
- `RapidOCR` / `WinOCR` trong `nZ_ComicVideoEditor` (ONNX / Windows API).

**Tài nguyên sẵn có cục bộ:** [`shared/ort_dml`](shared/ort_dml) đã có `onnxruntime-directml 1.24.4` (~71 MB).

---

## 2. Kiến trúc tổng thể (`nzm` + `NZM-AI` Sidecar)

```mermaid
flowchart TD
    A1["nZ_CaptionVideo (UI mỏng)"] --> CLI["nzm.exe CLI (~5 MB, Rust)\n--json / stderr JSONL progress"]
    A2["nZ_ComicVideoEditor (UI mỏng)"] --> CLI
    A3["nZ_TranslateVideo (UI mỏng)"] --> CLI
    A4["nZ_vi_tts (UI mỏng)"] --> CLI
    A5["nZ_VideoDownloader / A9 Tools"] --> CLI

    CLI --> CORE["Lõi nzm (0% AI)\nD3D11 + Media Foundation + Rayon"]
    CLI --> VOICE["NZM-Voice/NZM-Voice.exe\nWORLD DSP (A9)"]
    CLI --> AI["NZM-AI/ (Sidecar AI)\nĐiều phối model, cache BLAKE3, vòng đời VRAM"]

    AI --> VK["whisper.cpp (+ llama.cpp khi cần)\nVulkan (NVIDIA/AMD/Intel) | CPU"]
    AI --> DML["ONNX Runtime DirectML (ort_dml)\nDirectML DX12 (NVIDIA/AMD/Intel) | CPU"]

    VK --> M["models/ (Tải theo nhu cầu, SHA-256)\nWhisper GGML · MDX-Net/HTDemucs ONNX\nAST/YAMNet ONNX · VieNeu-TTS ONNX"]
    DML --> M
```

### Vì sao KHÔNG tự viết mạng nơ-ron bằng shader `nz_gpu_d3d11` HLSL?
- `nz_gpu_d3d11` được thiết kế chuyên cho ảnh/video 2D (scale, blur, color, overlay, NV12).
- Các mạng AI (Transformer, Conformer, U-Net STFT, Audio Codec) đòi hỏi hàng trăm toán tử ma trận/tích chập đã tối ưu sâu (FlashAttention, quantized matmul, GEMM FP16/INT8). Tự viết lại bằng HLSL thuần sẽ mất nhiều tháng, chậm hơn backend chuẩn và dễ sai số.
- Dùng **Vulkan** (`whisper.cpp`) và **ONNX Runtime DirectML** (`ort_dml`) tận dụng trực tiếp tối ưu của nhà sản xuất GPU mà vẫn **0% CUDA, 0% PyTorch**, chạy thống nhất trên NVIDIA, AMD và Intel.

### Vì sao giữ sidecar `NZM-AI/` tách khỏi `nzm.exe`?
- Giữ đúng [hợp đồng `nzm.exe`](CONTRACT.md): một file thực thi Rust nhỏ gọn, không phụ thuộc DLL bên ngoài cho người chỉ dùng dựng video/hoạt hình.
- Cô lập rủi ro crash driver GPU của runtime AI khỏi tiến trình chính.
- Đồng nhất với cơ chế A9 đã triển khai ở [`crates/nz_cli/src/voice_cmd.rs`](crates/nz_cli/src/voice_cmd.rs): `nzm` chỉ gọi `NZM-AI` nằm ngay cạnh file thực thi, không cho phép file dự án tự chỉ định binary lạ.

### Chính sách vòng đời VRAM (cho GPU 6–8 GB như RTX 4060 / RX 580)
- **Nạp khi gọi, giải phóng ngay khi xong giai đoạn:** Với pipeline nhiều bước (ví dụ `nZ_CaptionVideo`: `separate` → giải phóng VRAM → `transcribe` → giải phóng VRAM → `classify`), tuyệt đối không giữ đồng thời 2–3 model lớn trên VRAM.
- **Tái sử dụng phiên khi xử lý lô:** `nzm tts jobs.json` nạp model 1 lần cho toàn bộ câu thoại; GUI `nZ_vi_tts` dùng chế độ worker giữ phiên (`--serve-stdio`) để đọc tương tác nhanh, tự động đóng & trả VRAM sau thời gian rảnh (mặc định 90 s giống `nZ_VisionAI`).
- **Tự lùi CPU có thông báo:** Khi `--backend auto`, nếu thiết bị Vulkan/DirectML lỗi khởi tạo hoặc thiếu bộ nhớ, ghi rõ cảnh báo trong trường `warnings[]` và chuyển sang CPU (không âm thầm làm sai kết quả). Nếu người dùng ép `--backend gpu`, báo lỗi mã `1` ngay.

---

## 3. Đặc tả giao diện CLI & Hợp đồng JSON (`--json`)

### Quy ước dùng chung cho mọi lệnh AI
- **Mã thoát:** `0` thành công · `1` lỗi xử lý / model / input · `2` sai cú pháp lệnh.
- **Stdout (`--json`):** Đúng 1 JSON object có `"ok": true | false`, `"backend_used": "vulkan" | "directml" | "cpu"`, `"device": "..."`, `"elapsed_ms"`, `"warnings": []`.
- **Stderr (tiến trình):** Các dòng JSONL `{"stage": "Tách giọng", "progress": 0.42, "detail": "120s/285s"}` để GUI Python cập nhật thanh tiến trình mượt mà mà không làm hỏng JSON trên stdout.
- **Cờ dùng chung:**
  - `--backend auto|gpu|cpu` (mặc định `auto`)
  - `--gpu <n>` (chọn adapter GPU số `n`)
  - `--models-dir <dir>` (mặc định `<thư_mục_nzm>/models` hoặc env `NZM_MODELS_DIR`)
  - `--cache <dir>` (lưu đệm kết quả bằng khóa BLAKE3 của nội dung âm thanh + cấu hình + phiên bản model)
  - `--json`

### 3.1. `nzm models` — Quản lý kho model
```text
nzm models list --json
nzm models download <model_id> [--models-dir <dir>] --json
nzm models verify [model_id] --json
nzm models remove <model_id> --json
```
- Tải nguyên tử qua file `.part` có hỗ trợ `Range` resume.
- Kiểm tra `SHA-256` sau khi tải xong mới đổi tên vào `models/<model_id>/`.
- Từ chối model sai tổng kiểm hoặc thiếu file phụ thuộc.

### 3.2. `nzm transcribe` — Nhận dạng lời nói (thay `faster-whisper`)
```text
nzm transcribe <audio|video> --lang vi --model large-v3-turbo-q5 \
    --word-timestamps --vad [--beam 5] [--hotwords "từ1,từ2"] \
    [--audio-index 0] [--separate auto|on|off] [--out <file.json>] --json
```
Đầu ra `stdout` (rút gọn):
```json
{
  "ok": true,
  "backend_used": "vulkan",
  "device": "AMD Radeon RX 580",
  "model": "large-v3-turbo-q5",
  "language": "vi",
  "duration": 184.2,
  "elapsed_ms": 14320,
  "segments": [
    {
      "start": 0.42,
      "end": 3.18,
      "text": "Xin chào các bạn đã quay trở lại.",
      "avg_logprob": -0.21,
      "no_speech_prob": 0.01,
      "compression_ratio": 1.32,
      "words": [
        {"start": 0.42, "end": 0.74, "word": "Xin", "probability": 0.98}
      ]
    }
  ],
  "warnings": []
}
```
*Ghi chú:* Khớp trực tiếp trường dữ liệu mà [`nzcap/transcribe.py`](apps/nZ_CaptionVideo/nzcap/transcribe.py) và [`nzcomic/transcribe.py`](apps/nZ_ComicVideoEditor/nzcomic/transcribe.py) đang sử dụng, nên lớp adapter Python rất mỏng.

### 3.3. `nzm separate` — Tách giọng & nhạc nền (thay `Demucs`)
```text
nzm separate <audio|video> --stem vocals|music|both --out-dir <dir> \
    [--model mdx-vocals-v1] [--sr 16000|44100|48000] [--mono] \
    [--block-s 60] [--context-s 2] [--audio-index 0] --json
```
- Chia luồng khối 60 s + đệm ngữ cảnh 2 s mỗi bên (cắt bỏ phần đệm sau khi tách) giống logic hiện tại của [`nzcap/separate.py`](apps/nZ_CaptionVideo/nzcap/separate.py) và [`nztv/stems_worker.py`](apps/nZ_TranslateVideo/nztv/stems_worker.py).
- Đầu ra:
```json
{
  "ok": true,
  "backend_used": "directml",
  "model": "mdx-vocals-v1",
  "sample_rate": 44100,
  "outputs": {
    "vocals": "out/vocals.wav",
    "music": "out/music.wav"
  },
  "duration": 184.2,
  "elapsed_ms": 22150,
  "warnings": []
}
```

### 3.4. `nzm classify` — Phân loại lời nói / lời hát / nhạc (thay `AST + transformers`)
```text
nzm classify <audio|video> --spans <prescan|spans.json> \
    [--model yamnet-onnx-v1] [--music-threshold 0.4] --json
```
- Khi `--spans prescan`: tự tạo cửa sổ 10 s cách nhau 30 s giống `ac.prescan_spans()`.
- Khi `--spans spans.json`: đọc mảng `[[start, end], ...]` theo giây.
- Đầu ra:
```json
{
  "ok": true,
  "backend_used": "directml",
  "model": "yamnet-onnx-v1",
  "music_ratio": 0.45,
  "scores": [
    {"start": 0.0, "end": 10.0, "speech": 0.87, "sing": 0.03, "music": 0.14}
  ],
  "warnings": []
}
```

### 3.5. `nzm tts` — Tổng hợp giọng đọc tiếng Việt (thay `VieNeu-TTS` PyTorch)
```text
# Một câu lẻ
nzm tts "Xin chào bạn" --voice mai_anh --tone goc --speed 1.0 \
    --mode auto|dml|cpu-int8|cpu-nano --out out.wav [--polish] --json

# Theo lô (nZ_TranslateVideo / A9)
nzm tts --jobs jobs.json --voice ngoc_huyen --mode auto [--polish] --json

# Clone giọng
nzm tts "Câu cần đọc" --ref-audio sample.wav --out out.wav --json

# Giữ phiên tương tác cho GUI nZ_vi_tts (JSONL qua stdin/stdout)
nzm tts --serve-stdio --mode auto --idle-unload-s 90

# Liệt kê giọng hỗ trợ
nzm tts list-voices --json
```
- Giữ toàn bộ **18 giọng Bắc mặc định** (`BUILTIN_VOICES`; cộng bí danh cũ `truc_ly_nhanh`) và bảng 7 sắc thái (`goc`, `tram`, `ratram`, `cao`, `ratcao`, `am`, `mami`) từ [`tts_engine.py`](apps/nZ_vi_tts/tts_engine.py).
- Cờ `--polish` hiện gọi `nzm.exe run` với recipe hậu kỳ (`audio_trim_silence` + `audio_voice_polish`, −16 LUFS, limiter); nếu thiếu `nzm.exe` hoặc đoạn quá ngắn sẽ tự lùi về chuẩn hóa đỉnh nội bộ. *(Hướng tối ưu in-process DLL/Rust để lại M6.)*

---

## 4. Quản lý Model, Bản quyền & Ngân sách dung lượng

| Hạng mục | Kiến trúc cũ (PyTorch + CUDA) | Kiến trúc mới (`nzm` + `NZM-AI`) |
|---|---|---|
| **Runtime dựng phim & âm thanh** | `nzm.exe` (~5 MB) | `nzm.exe` (~5 MB) |
| **Runtime GPU AI** | `torch+cu128` + `nvidia-cublas` + `nvidia-cudnn` + `transformers` (**~5.100 MB**, chỉ NVIDIA) | `whisper.cpp` Vulkan (~30–45 MB) + `onnxruntime-directml` (~71–100 MB) + glue/DSP (**~130–180 MB**, NVIDIA/AMD/Intel) |
| **Tổng bộ cài nền (chưa kèm model)** | **~5,5 GB** | **~220–300 MB** *(kèm Python/PySide6 mỏng cho GUI)* |
| **Model ASR (tải khi cần)** | `faster-whisper` (`small` ~480 MB / `large-v3` ~3 GB) | GGML `small-q5` (~190 MB) / `large-v3-turbo-q5` (~574 MB) |
| **Model tách giọng (tải khi cần)** | `htdemucs` (~84 MB / 320 MB) | `MDX-Net` ONNX (~60–130 MB) hoặc `HTDemucs` ONNX |
| **Model phân loại âm (tải khi cần)** | `AST` (~350 MB) | `AST-ONNX` (~100–350 MB) hoặc `YAMNet-ONNX` (~15 MB) |
| **Model TTS Việt (tải khi cần)** | `VieNeu-TTS` PyTorch + tokenizer (~600+ MB) | `VieNeu-TTS v3 Turbo` ONNX int8 / fp32 hoặc `v3 Nano` ONNX (~100–500 MB) |

**Giấy phép model mở:** Whisper (MIT), Demucs / MDX-Net (MIT), AST AudioSet (BSD-3-Clause), YAMNet (Apache-2.0), VieNeu-TTS (kiểm tra giấy phép model gốc trên Hugging Face trước khi phân phối thương mại — mặc định chỉ tải trực tiếp từ nguồn gốc lúc cài).

---

## 5. Rủi ro kỹ thuật & Phương án xử lý

| Rủi ro | Tác động | Cách kiểm soát / dự phòng |
|---|---|---|
| **DirectML lỗi FP16 NaN hoặc op không hỗ trợ trên `VieNeu-TTS` ONNX** | Sai tiếng, rè hoặc tụt tốc độ vì fallback CPU từng node | Chạy spike đo thực tế ở đầu M4 trên cả `onnx_update` (fp32) và `onnx_int8` + `MOSS-Audio-Tokenizer-Nano-ONNX`; cho phép tách graph (encoder DML, decoder CPU hoặc ngược lại) nếu cần. |
| **`whisper.cpp` kém `faster-whisper` về hotwords / dấu tiếng Việt** | Tụt độ chính xác tên riêng hoặc lệch mốc từng từ | Truyền `hotwords` qua `--prompt` (initial prompt), bật DTW word timestamps + Silero VAD; chốt cổng kiểm tra WER trên bộ mẫu M0 trước khi bỏ `legacy`. |
| **Tiếng "bụp/cắt" tại ranh giới khối 60 s ở `nzm separate`** | Lộ đường nối trên video dài | Dùng đúng đệm ngữ cảnh 2 s mỗi biên + cửa sổ Hann / crossfade tại bước ghép STFT; viết test tự động kiểm tra biên năng lượng giữa hai khối. |
| **Độ trễ khởi động lại sidecar mỗi câu khi đọc GUI** | Cảm giác khựng ở `nZ_vi_tts` | Batch `jobs.json` cho `nZ_TranslateVideo`/A9 và chế độ `--serve-stdio` giữ model trong RAM/VRAM khi đọc tương tác trên GUI. |
| **Mất thiết bị DirectML / driver AMD–Intel cũ** | Crash giữa chừng khi xuất video dài | Bắt ngoại lệ ở ranh giới khối, báo rõ mã lỗi hoặc tự chạy lại khối đó trên CPU nếu `--backend auto`. |
