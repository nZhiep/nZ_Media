# nZ_Media

Bộ công cụ xử lý **Ảnh + Chữ tiếng Việt + Âm thanh + Video MP4 (H.264/AAC) + Hoạt hình 2D** độc lập, đã tách khỏi `nZ_System`.

## Cấu trúc thư mục

- `manager/` — Trung tâm **nZ Media System** (`media_manager`: giao diện quản lý desktop kiểu `nZ_System`, mở/dừng cả 5 app, chỉnh backend AI Zero-CUDA/Legacy, tải & kiểm chứng SHA-256 models, điều khiển `nZ VisionAI`, thử nhanh `nzm`, xem tài liệu & Doctor).
- `nZ_Media.bat` / `nZ_Media.vbs` — Mở nhanh **nZ Media System** (`.vbs` chạy ẩn console).
- `bin/` — Các lệnh CLI shims (**9 CLI shims**: `nzm.bat`, `nzm-sys.bat`, `nzm-mcp.bat`, `nzcap.bat`, `nz-comic.bat`, `nztv.bat`, `nz-tts.bat`, `nzdl.bat`, `nz-vision.bat`).
- `crates/` — Workspace Rust chính gồm 13 crate (`nz_core`, `nz_audio`, `nz_image`, `nz_text`, `nz_effects`, `nz_videoio_mf`, `nz_gpu_d3d11`, `nz_animation`, `nz_recipe`, `nz_scan`, `nz_timeline`, `nz_ai`, `nz_cli`).
- `tools/` — Công cụ Python/PowerShell đi kèm (bao gồm `run_production_pipeline.py`, `stress_suite.py`, `bench_asr_wer.py`, sidecar đổi giọng A9 `NZM-Voice`, căn chỉnh viseme, kiểm thử A6–A9).
- `examples/` — Dữ liệu và phim mẫu hoạt hình 2D (Bông, Mai...).
- `dist/` — Binary `nzm.exe` dựng sẵn (tích hợp CLI AI không-CUDA: `models`, `transcribe`, `separate`, `classify`, `tts`).
- `kho_nZ_SQL/` — Kho tài liệu/trạng thái nZ SQL 2 của `nZ_Media`.
- `shared_code/nz_media_sdk/` — SDK Python dùng chung cho 5 app (hiện có `handoff.py` kèm wrapper tương thích ngược ở các app).
- `apps/` — 5 ứng dụng Python đi theo:
  - `nZ_ComicVideoEditor` — Dựng video từ truyện tranh (OCR, khớp giọng, chuyển cảnh).
  - `nZ_CaptionVideo` — Nhận dạng lời nói & tạo/khắc phụ đề video tiếng Việt.
  - `nZ_TranslateVideo` — Dịch video Trung → Việt (phụ đề + giọng đọc + che chữ).
  - `nZ_vi_tts` — Đọc văn bản tiếng Việt offline (VieNeu-TTS / Đọc Việt).
  - `nZ_VideoDownloader` — Tải video Douyin không logo, TikTok, YouTube, Bilibili (`nzdl`).
- `data/video_downloader/` — Dữ liệu & cấu hình người dùng đã chuyển của `nZ_VideoDownloader`.
- `shared/ort_dml/` — `onnxruntime-directml` 1.24.4 (~71 MB, dùng chung đa hãng GPU NVIDIA/AMD/Intel).
- `shared/tts_deps/` — Bộ phụ thuộc TTS không-PyTorch tách gọn (`sea_g2p`, `tokenizers`, `vieneu_utils`, `kaldi_native_fbank`, `vieneu/assets/*.json`, ~78 MB).
- `shared_code/nZ_VisionAI/` — Bản copy riêng của `nZ_VisionAI` (bản gốc vẫn được giữ tại `D:\nZ_System\shared_code\nZ_VisionAI` cho `nZ_SQL2AI`, `nZ_AI_Mutitask`, `nZ_Blender`).
- `manifests/` — Các file manifest gốc từ `nZ_System` (giữ để tham khảo).
- `runtime_packs.json` — Định nghĩa gói Python mặc định không-CUDA (`nzm-ai-core`, `media-kit`, `ui-pyside6`, `mcp-sdk`) và các gói `legacy_optional` (PyTorch/CUDA).
- `setup_env.ps1` — Script tạo `.venv` Python 3.12 (mặc định `-Mode nzm`, 0% PyTorch/CUDA; có tùy chọn `-Mode legacy-cuda` / `-Mode legacy-cpu` để quay lại nhánh cũ).

## Build `nzm.exe` từ mã nguồn

Yêu cầu: Windows x64, Rust (`cargo`), MSVC Build Tools ("Desktop development with C++"). Chạy từ PowerShell:

```powershell
# Kiểm tra toàn bộ test Rust
cargo test --workspace

# Build binary duy nhất target\release\nzm.exe
cargo build --release -p nz_cli
```

Sau khi build, có thể đặt biến môi trường `NZM_EXE=D:\nZ_Media\target\release\nzm.exe` hoặc chép `nzm.exe` vào `dist\`.

## Cài môi trường Python (mặc định 0% PyTorch / 0% CUDA)

```powershell
# Mặc định: chạy DirectML + CPU + whisper.cpp (không cần CUDA)
.\setup_env.ps1 -Mode nzm

# Tải runtime & model ASR mở kèm kiểm chứng SHA-256
.\dist\nzm.exe models download whisper-runtime
.\dist\nzm.exe models download silero-vad
.\dist\nzm.exe models download small-q5

# Tùy chọn quay lại nhánh PyTorch cũ (chỉ dùng nếu cần đối chiếu/rollback)
.\setup_env.ps1 -Mode legacy-cuda   # hoặc -Mode legacy-cpu
```

> Lưu ý: Để ép một app quay lại backend cũ, đặt biến môi trường `=legacy` (`NZ_CAPTION_ASR`, `NZ_CAPTION_SEPARATE`, `NZ_CAPTION_CLASSIFY`, `NZ_COMIC_ASR`, `NZTV_SEPARATE`, `NZTV_TTS_BACKEND`, `NZ_TTS_BACKEND`). `nZ_VisionAI` chạy Qwen3-VL-4B qua binary `llama.cpp` độc lập, không dùng PyTorch CUDA.

## Tài liệu chi tiết

- [GUIDE.md](GUIDE.md) — Hướng dẫn sử dụng CLI `nzm.exe`, recipe, timeline.
- [CONTRACT.md](CONTRACT.md) — Hợp đồng kỹ thuật chung của workspace.
- [ANIMATION_DESIGN.md](ANIMATION_DESIGN.md) — Thiết kế hoạt hình 2D (A1–A9).
- [ROADMAP_ANIMATION.md](ROADMAP_ANIMATION.md) — Lộ trình và kết quả kiểm thử hoạt hình 2D.
- [AI_ENGINE_DESIGN.md](AI_ENGINE_DESIGN.md) — Thiết kế engine AI không-CUDA (`nzm-ai`: Vulkan + DirectML thay PyTorch CUDA).
- [ROADMAP_AI_ENGINE.md](ROADMAP_AI_ENGINE.md) — Lộ trình và tiêu chí nghiệm thu chuyển đổi AI (`M0–M6`).
- [PRODUCTION_DESIGN.md](PRODUCTION_DESIGN.md) — Thiết kế kiến trúc giai đoạn sản xuất tự động (`NZM 0.2 → 1.0`: Resource Manager, `*.nzmproject`, Production Queue, AI tiếng Việt, MCP Server, Animation nâng cao, Studio).
- [ROADMAP_PRODUCTION.md](ROADMAP_PRODUCTION.md) — Lộ trình triển khai & tiêu chí nghiệm thu giai đoạn `NZM 0.2 → 1.0` (`R0–R3`, `Q0–Q3`, `V0–V3`, `C0–C3`, `E0–E3`, `S0–S2`).
- [OPERATIONS_GUIDE.md](OPERATIONS_GUIDE.md) — Hướng dẫn vận hành dây chuyền sản xuất tự động (`NZM 1.0`), giám sát tài nguyên, xử lý & khôi phục sự cố.

## Dung lượng thực tế

- **Lõi Zero-CUDA runtime:** `dist\nzm.exe` (~5,5 MB) + `shared\ort_dml\` (~71 MB) + `shared\tts_deps\` (~77 MB).
- **Môi trường Python độc lập `.venv`** (`.\setup_env.ps1 -Mode nzm`): ~1,38 GB (0% PyTorch / CUDA).
- **Kho model AI tải tùy chọn** (`models\`, `NZM-AI\`, cache TTS ONNX): tùy model người dùng chọn tải.

## Cài mới từ Git trên máy Windows sạch

Yêu cầu: Windows 10/11 x64, Python 3.12 (hoặc `uv`), Rust (`cargo`) + MSVC Build Tools. Không cần copy thư mục nào từ máy phát triển.

```powershell
# 1. Lấy mã nguồn
git clone https://github.com/nZhiep/nZ_Media.git
cd nZ_Media

# 2. Tạo .venv Python 3.12 (0% PyTorch/CUDA) và tự tải + xác minh SHA-256
#    5 wheel chính thức vào shared\ort_dml\ và shared\tts_deps\
.\setup_env.ps1 -Mode nzm

#    (Có thể chạy riêng/kiểm tra lại bất kỳ lúc nào:)
.\.venv\Scripts\python.exe tools\install_ai_runtime.py --check
.\.venv\Scripts\python.exe tools\install_ai_runtime.py

# 3. Biên dịch lõi nzm.exe
cargo build --release -p nz_cli
New-Item -ItemType Directory -Force dist | Out-Null
Copy-Item target\release\nzm.exe dist\nzm.exe -Force

# 4. Tạo lại 9 CLI shim tương đối trong bin\
.\bin\nzm-sys.bat shims

# 5. Tải các model AI cần dùng
.\dist\nzm.exe models download whisper-runtime
.\dist\nzm.exe models download silero-vad
.\dist\nzm.exe models download small-q5
.\.venv\Scripts\python.exe tools\separate_dml.py --download-model
.\.venv\Scripts\python.exe tools\classify_dml.py --download-model
.\.venv\Scripts\python.exe tools\install_ai_runtime.py --download-tts-models

# 6. Kiểm tra sức khỏe toàn hệ
.\bin\nzm-sys.bat doctor
```

Các gói runtime AI dùng chung (ghim phiên bản & SHA-256 đầy đủ trong `runtime_packs.json` mục `shared_ai_runtime`):
- `shared/ort_dml/`: `onnxruntime-directml==1.24.4` (cp312-win_amd64)
- `shared/tts_deps/`: `sea-g2p==0.11.0`, `tokenizers==0.23.3`, `kaldi-native-fbank==1.23.3`, và chỉ `vieneu_utils/` + `vieneu/assets/` từ `vieneu==3.8.7` (0% PyTorch).

## Thiết lập nhanh (máy đã có sẵn môi trường)

1. Repo chính thức: https://github.com/nZhiep/nZ_Media
2. Chạy `.\setup_env.ps1 -Mode nzm` (thêm `-SkipSharedRuntime` nếu không muốn tải lại `shared\ort_dml\` / `shared\tts_deps\`).
3. Chạy `cargo build --release -p nz_cli` và chép `target\release\nzm.exe` vào `dist\nzm.exe` (hoặc đặt biến `NZM_EXE`).
4. Chạy `.\bin\nzm-sys.bat doctor` để kiểm tra toàn bộ lõi, GPU, OCR, model SHA-256, CLI shims và 5 ứng dụng.
