# nZ_Media — Thiết kế Kiến trúc Giai đoạn Sản xuất Tự động (`NZM 0.2 → 1.0`)

**Bản 0.1 · 28/12/2026** · Mốc mã nguồn nền: commit `6b6fd2c` (`694 đạt / 0 lỗi / 1 bỏ qua`, Doctor `16/16`, Zero-CUDA runtime cài lại sạch từ PyPI).

Tài liệu này cụ thể hóa **7 mảng đề xuất của Codex** (từ bộ công cụ xử lý media → hệ thống sản xuất nội dung tự động, ổn định và có thể mở rộng) thành kiến trúc kỹ thuật bám sát mã nguồn thật của `nZ_Media`.

- Lộ trình thực thi & tiêu chí nghiệm thu: [ROADMAP_PRODUCTION.md](ROADMAP_PRODUCTION.md)
- Các thiết kế/lộ trình nền trước đó: [AI_ENGINE_DESIGN.md](AI_ENGINE_DESIGN.md), [ROADMAP_AI_ENGINE.md](ROADMAP_AI_ENGINE.md), [ANIMATION_DESIGN.md](ANIMATION_DESIGN.md), [ROADMAP_ANIMATION.md](ROADMAP_ANIMATION.md), [ROADMAP_V2.md](ROADMAP_V2.md), [CONTRACT.md](CONTRACT.md)

---

## 1. Đối chiếu hiện trạng `nZ_Media` với 7 mảng đề xuất

| Ưu tiên | Mảng nâng cấp | Phiên bản | Đã có sẵn trong mã nguồn (tái sử dụng) | Khoảng trống cần xây mới |
|---|---|---|---|---|
| **P0** | Quản lý tài nguyên & kiểm thử tải dài | `0.2` | `nzm gpu-info` (DXGI VRAM/adapter), `tts_dml.py --serve-stdio` (idle unload + lock), `jobs.py` (`cancel()`, kill tiến trình con), `install_ai_runtime.py` (5 wheel ghim SHA-256) | Bộ theo dõi RAM/VRAM/CPU/Disk tập trung, slot cấp phát `gpu_heavy`/`gpu_light`, tự giải phóng `nZ_VisionAI` & ONNX worker khi rảnh, watchdog tiến trình treo, bộ stress test 6 kịch bản (`tools/stress_suite.py`) |
| **P1** | Dự án dùng chung (`*.nzmproject`) | `0.3` | `shared_code/nz_media_sdk/handoff.py`, 3 định dạng app riêng (`nzcap/project.py`, `nzcomic/project.py`, `nztv/project.py`), `tools/impact_a7.py`, `nz_timeline/src/{cache,parts,batch}.rs` | Thư mục dự án thống nhất `*.nzmproject/`, schema `project.json`, `dirty graph` lan truyền thay đổi từ câu thoại → TTS → khẩu hình → `part` (A8), lock/atomic save đa app |
| **P1** | Hàng đợi sản xuất & khôi phục | `0.3` | `manager/media_manager/jobs.py` (RAM, eviction bảo toàn job đang chạy, `cancel()`), `server.py` + `app.js` (nút Hủy, trạng thái `cancelled`, `jobPollSeq`) | SQLite WAL bền vững qua mất điện, DAG bước (`download → caption → translate → tts → timeline → render → qc`), pause/resume, retry backoff, priority, skip-if-valid, ETA, bảng điều khiển hàng loạt trong UI |
| **P1** | Nâng cấp AI tiếng Việt | `0.4` | `whisper.cpp` + Silero VAD + `hotwords`/`--prompt` + `avg_logprob`/`no_speech_prob`/`compression_ratio` (`crates/nz_ai`), `separate_dml.py`, `classify_dml.py`, `tts_dml.py` + A9 cảm xúc, `nZ_VisionAI` (Qwen3-VL-4B) | Từ điển tên riêng theo dự án, diarization ONNX/DirectML, tự nhận dạng lại câu tin cậy thấp bằng `large-v3-turbo-q5`, forced alignment, bảng phát âm tên riêng trước `sea_g2p`, tự căn thời lượng giọng, VisionAI phân tích bố cục truyện tranh & QA phụ đề |
| **P2** | MCP Server & kết nối `nZ SQL 2` | `0.5` | `apps/nZ_vi_tts/mcp_server.py` (mẫu MCP cục bộ), `kho_nZ_SQL` (luật schema chặt chẽ + `test_sql2_schema.py`), `manager` REST API | MCP Server hợp nhất 12 tool (`manager/media_manager/mcp_server.py` + `bin/nzm-mcp.bat`), nối Resource Governor + Production Queue, cầu hai chiều `nZ SQL 2 ↔ *.nzmproject` |
| **P2** | NZM Animation Engine nâng cao | `0.6` | A0–A9 đã có: `crates/nz_animation/src/{lib,lip,motion,skeleton,viseme}.rs`, `nz_timeline/src/{actors,dialogue,parts,cache,batch}.rs`, 2-bone chưa IK, khóa chân trụ A6, khẩu hình A5 chờ chấm mù | Thư viện cấp hệ thống (Character / Motion / Scene Template), **2-bone IK** & thích ứng địa hình, **Camera Director** tự chọn góc máy, **Continuity Check** xuyên cảnh, **Incremental Render** tự động theo dirty graph |
| **P3** | Studio dựng phim trực quan | `0.7` → `1.0` | `nZ Media System` desktop hub (`manager/`), `preview --debug-rig`, `gui.py` (Qt6/WebView), 5 app chuyên biệt | Timeline kéo-thả trên `manager/`, chỉnh sửa trực quan nối thẳng `*.nzmproject`, bảng duyệt QA (visual diff, lệch A/V, phụ đề), dây chuyền sản xuất tự động qua đêm (`1.0`) |

---

## 2. Kiến trúc bộ ba nền tảng P0–P1 (`0.2` + `0.3`)

```text
                    nZ Media System (manager/)
            ┌────────────────────────────────────┐
            │  UI (Apps · Queue · Resources ·    │
            │      AI/Models · Studio · Docs)    │
            └───────────────┬────────────────────┘
                            │
        ┌───────────────────┼───────────────────┐
        ▼                   ▼                   ▼
 Resource Manager    Production Queue     NZM Project SDK
 (VRAM/RAM/CPU/      (SQLite WAL DAG,     (shared_code/
  Disk, Leases,       Pause/Resume,        nz_media_sdk/
  Idle Evict,         Retry, Recovery,     project.py +
  Watchdog)           Skip-if-valid, ETA)  Dirty Graph)
        │                   │                   │
        └───────────────────┼───────────────────┘
                            ▼
    5 App + nzm.exe + DirectML ONNX + whisper.cpp + VisionAI
```

### 2.1. Resource Manager (P0 — `NZM 0.2`)

Mục tiêu chuẩn thiết kế: **RTX 5060 (~7,9 GB VRAM dùng được)**, co giãn tự động cho máy 4–16 GB VRAM. Không dùng CUDA toolkit; mọi phép đo VRAM/GPU đều qua DXGI / Win32 API.

- **Vị trí mã nguồn dự kiến:**
  - `shared_code/nz_media_sdk/resources.py` — API nhẹ để cả `manager/`, `tools/*_dml.py` và 5 app cùng đọc snapshot tài nguyên & xin cấp slot (lease).
  - `manager/media_manager/resources.py` — bộ thu thập telemetry định kỳ, cấp phát slot tập trung, watchdog tiến trình treo, và endpoint `/api/resources`.
- **Telemetry thu thập (không phụ thuộc ngoài nếu có thể):**
  - **RAM / CPU / Disk:** Win32 `GlobalMemoryStatusEx`, `GetSystemTimes`, `shutil.disk_usage`.
  - **GPU / VRAM:** đọc adapter từ `nzm gpu-info --json` (cache tĩnh), mức dùng VRAM thực tế qua Windows Performance Counters (`PDH` GPU Adapter Memory / Dedicated Usage) hoặc `dxgi` `QueryVideoMemoryInfo` (mở rộng tùy chọn trong `nz_gpu_d3d11`).
- **Phân hạng slot & ngân sách mặc định (máy 8 GB VRAM):**

| Hạng slot | Giới hạn đồng thời | Thành phần sử dụng |
|---|---:|---|
| `gpu_heavy` | **1** | `nZ_VisionAI` (Qwen3-VL-4B), `separate_dml.py` (MDX-Net), `nzm run` 4K/GPU nặng |
| `gpu_light` | **2** (tối đa 1 nếu đang có `gpu_heavy`) | `classify_dml.py` (YAMNet), `tts_dml.py` codec DirectML |
| `cpu_worker` | `max(1, cpu_cores // 2)` | `whisper.cpp` CPU, `ffmpeg`/PyAV encode phụ, đóng gói audio |

- **Ngưỡng cảnh báo & bảo vệ:**
  - **Vàng (cảnh báo):** VRAM ≥ 75% · RAM ≥ 80% · Ổ đĩa làm việc < 10 GB → không nhận thêm job `gpu_heavy` mới, ưu tiên xả model rảnh.
  - **Đỏ (chặn / tự lùi CPU):** VRAM ≥ 88% · RAM ≥ 90% · Ổ đĩa < 3 GB → tạm dừng cấp slot mới; nếu bước đang dùng `backend=auto` và backend hỗ trợ CPU thì chuyển sang CPU và ghi cảnh báo rõ ràng (tuyệt đối giữ quy tắc: **nếu người dùng ép `--backend gpu` thì báo lỗi rõ, không âm thầm lùi**).
- **Giải phóng model khi rảnh (`idle_unload_s`):**
  - Tổng quát hóa cơ chế khóa & tự xả đã có trong `tts_dml.py --serve-stdio` sang: `nZ_VisionAI` server (mặc định 120s rảnh), worker `separate_dml.py` / `classify_dml.py` thường trú (60s rảnh), và giải phóng trước khi cấp slot `gpu_heavy` cho tác vụ khác.
- **Xử lý video/audio dài theo đoạn (`chunking`):**
  - Liên kết việc `a-audio-ram` (`kho_nZ_SQL`): loại bỏ bản sao `Vec` thừa trong `nz_audio`, giữ nguyên streaming theo khối trong `separate_dml.py` và `audio_prep.rs`.
- **Watchdog tiến trình treo:**
  - Mỗi tiến trình con ghi heartbeat (dòng stdout/stderr hoặc cập nhật `progress`). Quá `stall_timeout_s` (cấu hình theo loại bước, vd 180s cho render, 300s cho model download) → chụp log cuối → kill cả cây tiến trình con (`taskkill /T /F` hoặc Job Object trên Windows) → đánh dấu lỗi để Queue tự thử lại hoặc báo người dùng.
- **Bộ kiểm thử tải dài (`tools/stress_suite.py`):**

| Kịch bản | Mục đích | Chỉ số & ngưỡng Đạt |
|---|---|---|
| Video 1080p dài 60 phút | RAM & đồng bộ A/V | Đỉnh RAM ổn định (không tăng tuyến tính), lệch A/V cuối phim ≤ 1 khung (≤ 33 ms @ 30fps) |
| Video 4K dài 15 phút | VRAM & NVENC | Không OOM/TDR trên 8 GB VRAM, `nzm` hoàn tất sạch hoặc fallback đúng quy ước |
| TTS 1.000 câu liên tiếp | Rò rỉ bộ nhớ | Độ tăng RAM sau câu 100→1.000 ≤ 150 MB, 0 file `.part`/`.tmp` rò rỉ |
| Render 100 video liên tiếp | Độ ổn định | 100/100 file MP4 hợp lệ (giải mã được), 0 `ResourceWarning`, số handle không tăng |
| Chạy đồng thời 3 ứng dụng | Tranh chấp tài nguyên | Resource Manager xếp hàng đúng slot `gpu_heavy=1`, không treo hay crash app nào |
| Tắt tiến trình giữa chừng | Khả năng khôi phục | Khởi động lại Manager tự phát hiện `interrupted`, không hỏng SQLite/project, `resume` hoàn tất đúng |

### 2.2. NZM Project — Định dạng dự án dùng chung (`*.nzmproject/`, P1 — `NZM 0.3`)

Mỗi dự án là một **thư mục tự chứa** (dễ backup, đồng bộ, xem bằng Git/Explorer, không nhốt dữ liệu trong binary đóng):

```text
My_Film.nzmproject/
├── project.json            # Chỉ mục, metadata, glossary, đồ thị hash phụ thuộc
├── script/                 # Kịch bản gốc, bản dịch, ghi chú cảnh
├── characters/             # Khai báo nhân vật, tham chiếu rig & giọng
├── scenes/                 # Phân cảnh JSON + tham chiếu template
├── assets/
│   ├── images/             # Ảnh nền, nhân vật, overlay
│   ├── audio/              # Nhạc nền, SFX, file tách stem
│   └── videos/             # Video nguồn & clip phụ
├── subtitles/              # SRT/VTT/JSON theo ngôn ngữ
├── voices/                 # Audio từng câu TTS + lịch khẩu hình cache
├── timeline/               # Timeline NZM & cấu hình từng part (A8)
├── renders/                # Bản preview & MP4 xuất cuối
├── cache/                  # Cache tính toán (có thể xóa dựng lại)
└── history/                # Ảnh chụp lịch sử chỉnh sửa (rollback nhẹ)
```

- **Schema tối thiểu của `project.json` (`schema_version: 1`):**
  - `project_id`, `name`, `created_at`, `updated_at`, `sql2_vault` (tùy chọn liên kết `nZ SQL 2`).
  - `settings`: `fps`, `width`, `height`, `language_src`, `language_dst`, `ai_profile` (`auto`/`nzm`/`legacy`).
  - `glossary`: từ điển tên riêng / thuật ngữ cố định của dự án (dùng chung cho ASR `--hotwords`, Translate và TTS).
  - `characters`: ánh xạ `character_id → {voice_id, rig_ref, pronunciation_overrides}`.
  - `segments[]`: mỗi câu có `id`, `start`, `end`, `speaker`, `src_text`, `dst_text`, `voice_file`, `viseme_file`, `hashes: {text, voice, viseme}`.
  - `scenes[]`: mỗi cảnh trỏ danh sách `segment_ids`, `part_timeline`, `render_part_path`, `hashes: {scene_input, part_output}`.
  - `artifacts`: ánh xạ đầu ra chuẩn (`source_video`, `vocals_wav`, `music_wav`, `final_mp4`, `qa_report`).
- **Đồ thị phụ thuộc & lan truyền bẩn (`dirty graph`):**
  ```text
  src_text / glossary
      └─► dst_text (bước translate)
              └─► voice_file (bước tts)
                      └─► viseme_file (bước lip-sync A7)
                              └─► scene part_output (bước render A8)
                                      └─► final_mp4 (ghép nhanh A8)
  ```
  - Sửa 1 câu `dst_text` → hàm `mark_dirty(segment_id)` chỉ vô hiệu hóa đúng `voice_file`, `viseme_file` và `part_output` chứa câu đó (dùng lại logic `tools/impact_a7.py` + cache từng `part` của A8).
  - Đổi nhạc nền → giữ nguyên toàn bộ `voice_file`, `viseme_file` và các `part` hình ảnh; chỉ trộn lại audio + ghép MP4.
- **SDK & tương thích ngược:**
  - Tạo `shared_code/nz_media_sdk/project.py` (đọc/ghi nguyên tử `.tmp` → `os.replace`, lockfile `.project.lock` kèm PID + timestamp để tránh ghi chồng khi 2 app mở cùng dự án).
  - Mở rộng `shared_code/nz_media_sdk/handoff.py` hỗ trợ cờ `--project <path.nzmproject>` song song các cờ cũ (`--audio`, `--video`, `--script`).
  - Cung cấp bộ chuyển đổi nhập/xuất giữa `*.nzmproject` với 3 định dạng hiện có (`.nztv`, `.nzcap`, `.nzcomic`) — không phá vỡ dữ liệu cũ.

### 2.3. NZM Production Queue (P1 — `NZM 0.3`)

Mở rộng trực tiếp `manager/media_manager/jobs.py` (hiện chỉ lưu RAM tối đa 60 job) thành **dây chuyền sản xuất bền vững**:

- **Lưu trữ:** `data/_system/queue.sqlite` chế độ **WAL** (`synchronous=NORMAL`), 3 bảng chính:
  - `jobs` (`id`, `project_path`, `title`, `priority`, `status`, `created_at`, `updated_at`, `error`, `eta_s`, `meta_json`)
  - `job_steps` (`id`, `job_id`, `step_key`, `depends_on_json`, `resource_class`, `input_hash`, `output_path`, `status`, `attempts`, `max_retries`, `progress`, `duration_ms`, `error`)
  - `job_events` (`id`, `job_id`, `step_key`, `ts`, `level`, `message`) — giữ log tách khỏi RAM.
- **Máy trạng thái:** `queued → waiting_resource → running → paused | interrupted | done | error | cancelled`.
- **Các cơ chế bắt buộc:**
  - **DAG phụ thuộc:** bước con chỉ chạy khi mọi bước trong `depends_on_json` đạt `done`.
  - **Skip-if-valid:** trước khi chạy một bước, kiểm tra `output_path` tồn tại + `input_hash` khớp lần chạy thành công gần nhất → bỏ qua ngay.
  - **Retry tự động:** lỗi tạm thời (mạng tải, tranh chấp file, lỗi tiến trình con transient) thử lại tối đa `max_retries` (mặc định 2) với backoff `5s → 20s`.
  - **Tạm dừng / Tiếp tục:** dừng cấp bước mới (hoặc gửi cờ tạm dừng sau bước hiện tại) và giữ nguyên trạng thái để tiếp tục sau.
  - **Khôi phục sau mất điện / tắt đột ngột:** khi Manager khởi động, quét toàn bộ bước còn ở `running` → chuyển về `interrupted` → kiểm chứng lại file đầu ra dở (dọn `.part`/`.tmp`) → cho phép người dùng bấm `Tiếp tục` (hoặc tự động theo cấu hình) đúng từ bước bị ngắt.
  - **ETA động:** trung bình trượt thời gian chạy theo từng `step_key` (chuẩn hóa theo giây video / số câu) nhân với các bước chưa chạy.
- **Tích hợp UI (`manager/media_manager/ui/`):** thêm tab/bảng **Dây chuyền sản xuất** hiển thị cột `Công việc | Bước hiện tại | Tiến độ | Tài nguyên | ETA | Trạng thái | Hành động (Tạm dừng / Tiếp tục / Thử lại / Hủy)`.

---

## 3. Thiết kế các chặng mở rộng (`0.4 → 1.0`)

### 3.1. Nâng cấp AI tiếng Việt (`NZM 0.4`, P1)

- **ASR (`crates/nz_ai` + `nzcap/transcribe.py`):**
  - Tự nạp `glossary` từ `*.nzmproject` làm `--prompt`/`--hotwords`.
  - Gắn cờ câu nghi ngờ từ `avg_logprob`, `no_speech_prob`, `compression_ratio` (đã xuất sẵn trong JSON của `nzm transcribe`).
  - Tự chạy lại đúng đoạn bị gắn cờ bằng `large-v3-turbo-q5` (chỉ khi model có sẵn).
  - Thêm diarization nhẹ trên ONNX/DirectML (tách nhãn người nói `SPK_0`, `SPK_1`...) và căn chỉnh lời thoại theo kịch bản gốc.
  - Bộ đo chuẩn WER tiếng Việt (5 clip ngoài Git) đối chiếu `small-q5` vs `large-v3-turbo-q5`.
- **TTS (`tools/tts_dml.py` + `apps/nZ_vi_tts` + A9):**
  - Lưu thư viện giọng nhân vật trong `*.nzmproject/characters/` để giữ nhất quán qua nhiều tập.
  - Bộ nhớ cách phát âm tên riêng (bảng thay thế regex/từ vựng trước `sea_g2p`).
  - Gắn cảm xúc & khoảng nghỉ theo từng câu (tương thích trực tiếp A9).
  - Tự căn thời lượng giọng theo cảnh (co giãn tốc độ trong biên tự nhiên `0.90×–1.18×`, vượt ngưỡng thì cảnh báo cắt/rút gọn lời).
- **VisionAI (`shared_code/nZ_VisionAI`):**
  - Nhận diện nhân vật xuyên cảnh, tách bố cục truyện tranh (panel & thứ tự đọc), phát hiện người đang nói, gợi ý chuyển động camera (pan/zoom/focus), và QA tự động phát hiện phụ đề bị che hoặc vượt vùng an toàn.

### 3.2. NZM MCP Server & kết nối `nZ SQL 2` (`NZM 0.5`, P2)

```text
           Codex / Antigravity (AI điều phối)
                    │
         ┌──────────┴──────────┐
         ▼                     ▼
     nZ SQL 2              nZ Media (MCP)
  (Bộ nhớ dự án:        (Công cụ sản xuất:
   nhân vật, thế giới,   12 tool thống nhất,
   kịch bản, quy tắc,    qua Resource Manager
   quyết định, lịch sử)  & Production Queue)
         │                     │
         └──────────┬──────────┘
                    ▼
          My_Film.nzmproject → MP4
```

- **Triển khai:** `manager/media_manager/mcp_server.py` + launcher `bin/nzm-mcp.bat` (chạy stdio MCP, khóa đường dẫn an toàn trong thư mục gốc/project được phép).
- **12 công cụ MCP chuẩn:** `nzm_project`, `nzm_assets`, `nzm_transcribe`, `nzm_translate`, `nzm_tts`, `nzm_character`, `nzm_animation`, `nzm_timeline`, `nzm_preview`, `nzm_render`, `nzm_queue`, `nzm_quality_check`.
- **Nguyên tắc vận hành:** các thao tác nặng (`render`, `transcribe`, `separate`, batch `tts`) mặc định đẩy vào `Production Queue` và trả `job_id` để AI theo dõi tiến độ / hủy / khôi phục, không treo kết nối MCP.

### 3.3. NZM Animation Engine nâng cao (`NZM 0.6`, P2)

Kế thừa trọn vẹn A0–A9 hiện có (không phá vỡ timeline cũ):
- **Character / Motion / Scene Template Library:** chuẩn hóa manifest cấp hệ thống (`library/`) và cấp dự án (`*.nzmproject/{characters,scenes}/`).
- **Inverse Kinematics (2-bone IK):** bổ sung bộ giải IK tay/chân trong `crates/nz_animation/src/skeleton.rs`, mở rộng từ 1 điểm trụ (A6) lên 2 chân + thích ứng độ cao địa hình cơ bản.
- **Camera Director:** tự sinh khung keyframe pan/zoom/chuyển cảnh dựa theo lượt thoại (`dialogue.rs`), cảm xúc và kích thước nhân vật.
- **Continuity Check:** kiểm tra tính nhất quán giữa các cảnh liên tiếp (hướng nhìn `facing`, vị trí, biểu cảm, trang phục/biến thể, ánh sáng).
- **Incremental Render:** nối tự động `dirty graph` của `*.nzmproject` vào `parts` (A8) để chỉ dựng lại cảnh bị sửa.

### 3.4. Studio trực quan (`NZM 0.7`, P3) & Dây chuyền hoàn chỉnh (`NZM 1.0`)

- Tích hợp giao diện **Studio** ngay trong `manager/` (xem trước cảnh, thanh timeline nhiều track hình/giọng/phụ đề/camera, bảng thuộc tính và bảng QA visual diff + đồng bộ A/V).
- **`NZM 1.0`:** hoàn tất vòng lặp tự động khép kín từ kịch bản `nZ SQL 2` → `*.nzmproject` → `Production Queue` qua đêm → QA tự động → xuất MP4 thành phẩm, kèm tài liệu vận hành & khôi phục sự cố đầy đủ.
