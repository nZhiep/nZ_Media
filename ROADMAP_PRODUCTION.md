# nZ_Media — Lộ trình Phát triển Giai đoạn Sản xuất (`NZM 0.2 → 1.0`)

**Bản 0.1 · 28/12/2026** · Mốc nền: commit `6b6fd2c` (`cargo test`: 320 đạt / 0 lỗi / 1 bỏ qua · Python: 374 đạt / 0 lỗi · Doctor: `16/16` · dựng lại runtime AI sạch từ PyPI đã kiểm chứng trong thư mục tạm).

Tài liệu thiết kế kỹ thuật chi tiết: [PRODUCTION_DESIGN.md](PRODUCTION_DESIGN.md).
Kho theo dõi công việc đồng bộ: `kho_nZ_SQL/du-lieu/muc_tieu/chang-5..7` và `kho_nZ_SQL/du-lieu/viec/{r0..r3,q0..q3}`.

---

## 1. Tổng quan tiến trình

| Phiên bản | Ưu tiên | Trọng tâm | Mã mốc | Trạng thái | Phụ thuộc | Cổng hoàn thành (Exit Gate) |
|---|---|---|---|---|---|---|
| **NZM 0.2** | **P0** | Quản lý tài nguyên, kiểm thử tải dài & đóng gói | `R0–R3` | 🟡 Đang làm (`R0`/`R1` xong, `R2` harness xong) | Nền `6b6fd2c` | Đạt đủ 6 kịch bản `stress_suite.py` + cài sạch trên Windows trắng |
| **NZM 0.3** | **P1** | `*.nzmproject` dùng chung & Production Queue bền vững | `Q0–Q3` | 🟡 Đang nghiệm thu (V4: đã sửa khóa hàng đợi đa phiên P0.2 & skip-if-valid theo nội dung P0.1; còn chờ thao tác thực tế 5 app) | `R1` | Sửa 1 câu chỉ dựng lại phần liên quan; mất điện/tắt ngang khôi phục đúng bước |
| **NZM 0.4** | **P1** | Nâng cấp AI tiếng Việt (ASR, TTS, VisionAI) | `V0–V3` | 🟡 Đang làm (`V1–V3` xong, `V0` SDK/CLI xong chờ đo 5 clip thật) | `Q0` | Báo cáo WER 5 clip chuẩn, thư viện giọng nhân vật & QA phụ đề tự động |
| **NZM 0.5** | **P2** | NZM MCP Server (12 tool) & kết nối `nZ SQL 2` | `C0–C3` | 🟡 Đang nghiệm thu (V4: đã sửa P0.1/P0.3/P1; còn chờ kiểm thử qua MCP client ngoài IDE) | `Q2`, `V2` | AI điều phối trọn 1 tập mẫu từ `nZ SQL 2` → MP4 qua MCP |
| **NZM 0.6** | **P2** | Animation Engine nâng cao (IK, Camera, Continuity) | `E0–E3` | 🟡 Đang làm (`E0–E2` & Incremental Render `E3` xong, chờ người duyệt chấm mù A5) | `Q1`, `A0–A9` | Dùng lại thư viện nhân vật/động tác, 2-bone IK sạch, Incremental Render tự động |
| **NZM 0.7** | **P3** | Studio dựng phim trực quan | `S0–S2` | 🟡 Đang nghiệm thu (S0–S2 mã & HTTP/preview test xong; chờ nghiệm thu thao tác UI thực tế) | `Q1`, `E3` | Chỉnh phụ đề/giọng/cảnh trên timeline nối thẳng `*.nzmproject` |
| **NZM 1.0** | **GA** | Dây chuyền sản xuất nội dung tự động hoàn chỉnh | `GA` | 🟡 Đang làm (CLI dây chuyền + OPERATIONS_GUIDE.md + E2E self-test xong; chờ chạy thực tế qua đêm & máy trắng) | `0.2–0.7` | Chạy hàng loạt qua đêm ổn định từ kịch bản → QA → MP4 |

> [!TIP]
> **Thứ tự bắt đầu khuyến nghị (theo đề xuất Codex):** làm trọn bộ ba **`R0 → R1 → R2` (0.2)** rồi **`Q0 → Q1 → Q2 → Q3` (0.3)** trước khi mở rộng sang AI (`0.4`), MCP (`0.5`) và Animation (`0.6`).

## 2. Quan hệ với các lộ trình cũ

- **[ROADMAP_AI_ENGINE.md](ROADMAP_AI_ENGINE.md):** M0–M5 đã hoàn tất lõi Zero-CUDA; phần **M6 (đóng gói & thử trên máy sạch)** gộp vào **`R3`**, phần **baseline WER 5 clip** gộp vào **`V0`**.
- **[ROADMAP_V2.md](ROADMAP_V2.md):** phần **tối ưu RAM audio dài (`a-audio-ram`)** gộp vào **`R2`**, phần **nghiệm thu RTX 4060 (`gpu-9-nghiem-thu-rtx`)** gộp vào **`R3`**.
- **[ROADMAP_ANIMATION.md](ROADMAP_ANIMATION.md):** bản thử A0–A9 giữ nguyên làm nền cho **`E0–E3`**; việc **chấm mù khẩu hình A5** thực hiện song song trước hoặc trong **`0.6`**.

---

## 3. Chi tiết từng phiên bản

### NZM 0.2 · Quản lý tài nguyên, kiểm thử tải dài & đóng gói (P0)

#### `R0` · Resource Telemetry & Ngân sách tài nguyên
- **Phạm vi:** `shared_code/nz_media_sdk/resources.py`, `manager/media_manager/resources.py`, `manager/media_manager/server.py`, `manager/media_manager/runtime.py` (Doctor).
- **Công việc:**
  - [x] Thu thập RAM, CPU, ổ đĩa (Win32/`shutil`) và GPU/VRAM (DXGI `nzm gpu-info` + Windows PDH / dedicated VRAM usage, 0% CUDA).
  - [x] Định nghĩa cấu hình ngân sách mặc định cho RTX 5060 (~7,9 GB VRAM) và co giãn 4–16 GB.
  - [x] Thêm endpoint `GET /api/resources` và tóm tắt tài nguyên trong Doctor + header UI `manager/`.
- **Đạt khi:** trả JSON chính xác trên Windows, unit test mô phỏng ngưỡng vàng/đỏ pass, overhead < 1% CPU.

#### `R1` · Resource Governor, Idle Model Eviction & Watchdog
- **Phạm vi:** `manager/media_manager/resources.py`, `manager/media_manager/jobs.py`, `shared_code/nZ_VisionAI/nzvision/server.py`, `tools/{separate_dml,classify_dml,tts_dml}.py`.
- **Công việc:**
  - [x] Cài đặt cấp phát slot (`gpu_heavy=1`, `gpu_light<=2`, `cpu_worker`) chống tranh chấp giữa VisionAI, MDX-Net, TTS và render 4K.
  - [x] Tự giải phóng model rảnh (`idle_unload_s`) cho `nZ_VisionAI` và các worker ONNX (tương tự cơ chế hiện có của `tts_dml.py --serve-stdio`).
  - [x] Hỗ trợ tự lùi CPU có kiểm soát khi vượt ngưỡng đỏ **chỉ với `backend=auto`** (giữ lỗi rõ khi ép `--backend gpu`).
  - [x] Watchdog phát hiện tiến trình treo (không heartbeat) và dọn sạch cây tiến trình con.
- **Đạt khi:** test đồng thời 3 tác vụ nặng xếp hàng đúng slot, model rảnh tự xả VRAM, tiến trình treo giả lập bị thu hồi sạch không để lại zombie PID.

#### `R2` · Bộ kiểm thử tải dài (`tools/stress_suite.py`) & tối ưu RAM audio dài
- **Phạm vi:** `tools/stress_suite.py`, `crates/nz_audio/` (liên kết `kho_nZ_SQL/du-lieu/viec/a-audio-ram.md`).
- **Công việc:**
  - [ ] Tối ưu đỉnh RAM trong `nz_audio` (loại bỏ `clone` thừa khi xử lý file dài).
  - [ ] Triển khai đủ 6 kịch bản: (1) video 1080p 60 phút, (2) video 4K 15 phút, (3) TTS 1.000 câu, (4) render 100 video liên tiếp, (5) chạy đồng thời 3 ứng dụng, (6) tắt đột ngột giữa chừng.
  - [ ] Xuất báo cáo JSON/Markdown tự động ghi CPU, GPU, RAM/VRAM đỉnh, độ lệch A/V và rò rỉ handle.
- **Đạt khi:** 6/6 kịch bản có số đo thật trên RTX 5060 đạt ngưỡng thiết kế tại [PRODUCTION_DESIGN.md](PRODUCTION_DESIGN.md#21-resource-manager-p0--nzm-02).

#### `R3` · Nghiệm thu máy Windows trắng & đóng gói phát hành *(gộp M6 + `gpu-9-nghiem-thu-rtx`)*
- **Phạm vi:** `setup_env.ps1`, `tools/install_ai_runtime.py`, `README.md`, gói phát hành Windows x64.
- **Công việc:**
  - [ ] Clone đúng commit trên máy Windows trắng hoàn toàn (không mượn thư mục từ máy dev), chạy theo `README.md`, chạy `doctor` + suy luận mẫu `transcribe`/`separate`/`classify`/`tts`.
  - [ ] Nghiệm thu thêm trên **RTX 4060** nếu sẵn máy (`gpu-9-nghiem-thu-rtx`).
  - [ ] Đóng gói bản cài gọn Zero-CUDA, ghi SHA-256 của binary và danh sách model tùy chọn.
- **Đạt khi:** cài mới từ Git thành công 100%, Doctor `0` lỗi và xuất được 1 MP4 mẫu trên máy trắng.

---

### NZM 0.3 · `*.nzmproject` dùng chung & Production Queue (P1)

#### `Q0` · Đặc tả & SDK `*.nzmproject`
- **Phạm vi:** `shared_code/nz_media_sdk/project.py`, `shared_code/nz_media_sdk/handoff.py`, `manager/tests/test_project_sdk.py`.
- **Công việc:**
  - [x] Dựng khung thư mục chuẩn (`project.json`, `script/`, `characters/`, `scenes/`, `assets/`, `subtitles/`, `voices/`, `timeline/`, `renders/`, `cache/`, `history/`).
  - [x] Ghi file nguyên tử (`.tmp` → `os.replace`), lockfile nhẹ có PID, hỗ trợ đường dẫn tiếng Việt và khoảng trắng, tự nâng cấp schema (`schema_version: 1`).
  - [x] Mở rộng `handoff.py` thêm `--project <path.nzmproject>` tương thích ngược cờ cũ.
- **Đạt khi:** unit test đa luồng ghi/đọc, lock và đường dẫn có dấu pass 100%.

#### `Q1` · Đồ thị phụ thuộc (`dirty graph`) & adapter 5 ứng dụng
- **Phạm vi:** `shared_code/nz_media_sdk/project.py`, `apps/nZ_{VideoDownloader,CaptionVideo,TranslateVideo,vi_tts,ComicVideoEditor}/`, `tools/impact_a7.py`.
- **Công việc:**
  - [x] Triển khai tính `hash` & lan truyền bẩn `dst_text → voice_file → viseme_file → part_output → final_mp4`.
  - [x] Adapter nhập/xuất tương thích ngược cho `.nztv`, `.nzcap`, `.nzcomic`, `vi_tts`, `nzdl`.
  - [x] Nối `dirty graph` vào dựng lại từng `part` (A8) để không phải dựng lại cả tập.
- **Đạt khi:** sửa 1 câu phụ đề trong dự án nhiều cảnh → chỉ 1 câu TTS và đúng 1 `part` được đánh dấu bẩn và dựng lại; các phần khác giữ nguyên hash.

#### `Q2` · Production Queue bền vững (SQLite WAL)
- **Phạm vi:** `manager/media_manager/queue.py`, `manager/media_manager/server.py`, `manager/tests/test_production_queue.py`.
- **Công việc:**
  - [x] Lưu bảng `jobs`, `job_steps`, `job_events` vào `data/_system/queue.sqlite` (chế độ WAL).
  - [x] Cài đặt DAG bước, skip-if-valid theo `input_hash`, retry backoff, ưu tiên (`1–5`), pause/resume, ETA động.
  - [x] Tự động phát hiện job `running` bị đứt khi Manager khởi động lại → chuyển `interrupted` → kiểm chứng/dọn file dở → `resume` đúng bước.
- **Đạt khi:** tắt đột ngột tiến trình test giữa bước 3/6 → mở lại Manager khôi phục đúng bước 3 và bỏ qua bước 1–2 đã hợp lệ.

#### `Q3` · Giao diện dây chuyền sản xuất & kiểm thử chạy lô
- **Phạm vi:** `manager/media_manager/ui/{index.html,style.css,app.js}`.
- **Công việc:**
  - [x] Bổ sung giao diện bảng hàng đợi (Tập / Tiến độ / Bước / Chờ tài nguyên / ETA / Trạng thái / nút Tạm dừng · Tiếp tục · Thử lại · Hủy).
  - [x] Gắn hiển thị trạng thái `waiting_resource`, `paused`, `interrupted`, `cancelled`.
  - [x] Chạy thử lô 5 tập mẫu đầu-cuối (kể cả 1 tập lỗi giả và 1 lần tắt Manager giữa chừng).
- **Đạt khi:** giao lô qua giao diện chạy trọn, thao tác Pause/Resume/Retry/Cancel hoạt động mượt và lưu bền qua F5/restart.

---

### NZM 0.4 · Nâng cấp AI tiếng Việt (P1)

#### `V0` · ASR tiếng Việt & đối chiếu WER *(gộp baseline 5 clip của M0)*
- [ ] Chuẩn bị 5 clip đo chuẩn ngoài Git (có bản chép tay) để đo WER của `small-q5` vs `large-v3-turbo-q5` vs `legacy` (đã có CLI `tools/bench_asr_wer.py` kèm `--self-test`).
- [x] Nạp từ điển tên riêng từ `*.nzmproject` (`glossary`) vào `--hotwords` (`build_asr_hotwords`).
- [x] Tự gắn cờ câu độ tin cậy thấp (`avg_logprob`, `no_speech_prob`, `compression_ratio`) và hàm nhận dạng lại có chọn lọc bằng `large-v3-turbo-q5` (`flag_low_confidence_segments`, `redecode_flagged_segments`).
- **Đạt khi:** có bảng số đo WER/RTF thật và tỷ lệ sai tên riêng giảm rõ trên bộ mẫu.

#### `V1` · Diarization & căn chỉnh lời thoại theo kịch bản gốc
- [x] Gắn nhãn người nói (`SPK_0`, `SPK_1`...) thuần `wave` + `numpy` (0% PyTorch, `diarize_segments_lightweight`).
- [x] Căn chỉnh lời thoại tự động theo kịch bản có sẵn (`align_transcript_to_script`, DP đơn điệu giữ nguyên mốc thời gian).
- **Đạt khi:** phim hội thoại 2 người gán đúng lượt và mốc thời gian ổn định.

#### `V2` · TTS tiếng Việt nâng cao
- [x] Thư viện giọng nhân vật gắn `*.nzmproject/characters/` giữ nhất quán xuyên tập (`CharacterVoiceLibrary`).
- [x] Bảng nhớ cách phát âm tên riêng trước `sea_g2p` (`apply_pronunciation_dict` + nối `--pronunciation-json` và `pronunciations` trong `tools/tts_dml.py`).
- [x] Điều khiển cảm xúc/ngắt nghỉ theo câu (nối A9, `format_tts_utterance`) và tự căn thời lượng trong biên tự nhiên (`0.90×–1.18×`, `fit_speech_duration`).
- **Đạt khi:** 10 câu tên riêng/đa cảm xúc đọc đúng, không vỡ âm, có cảnh báo khi tràn khung.

#### `V3` · VisionAI sản xuất & QA tự động
- [x] Nhận diện nhân vật xuyên cảnh và phát hiện người đang nói (`analyze_scene_visuals` bọc lười `nzvision.client.chat_image`).
- [x] Phân tích bố cục khung truyện tranh (thứ tự panel/bong bóng) và gợi ý chuyển động camera (`suggest_camera_moves`).
- [x] Kiểm tra phụ đề bị che hoặc vượt khung hình an toàn (xuất báo cáo QA JSON, `check_subtitle_layout`).
- **Đạt khi:** bắt đúng các lỗi phụ đề tràn/che cố ý trên bộ mẫu QA.

---

### NZM 0.5 · NZM MCP Server & kết nối `nZ SQL 2` (P2)

#### `C0` · Khung MCP Server hợp nhất
- [x] Xây `manager/media_manager/mcp_server.py` + `bin/nzm-mcp.bat` (stdio, khóa quyền đường dẫn, AI Control, kết nối `Resource Manager` & `Production Queue`).
#### `C1` · 6 công cụ lõi
- [x] `nzm_project`, `nzm_assets`, `nzm_transcribe`, `nzm_translate`, `nzm_tts`, `nzm_queue`.
#### `C2` · 6 công cụ hoạt hình & kiểm chứng
- [x] `nzm_character`, `nzm_animation`, `nzm_timeline`, `nzm_preview`, `nzm_render`, `nzm_quality_check`.
#### `C3` · Cầu nối hai chiều `nZ SQL 2 ↔ nZ Media`
- [x] AI đọc nhân vật/kịch bản/quy tắc từ `nZ SQL 2` → tạo `*.nzmproject` → chạy dây chuyền qua `nzm_queue` → ghi ngược trạng thái & thành phẩm vào `nZ SQL 2` (`manager/media_manager/sql2_bridge.py`, xác thực `luat.json` & ghi `nzm_sync.jsonl`).
- **Đạt khi:** hoàn thành 1 tập mẫu end-to-end chỉ qua gọi MCP mà không lỗi khóa/tài nguyên (đã kiểm chứng bằng `manager/tests/test_mcp_server.py` kèm `nzm.exe check`).

---

### NZM 0.6 · NZM Animation Engine nâng cao (P2)

#### `E0` · Thư viện cấp hệ thống & dự án
- [x] Chuẩn hóa manifest và bộ tìm kiếm cho **Character Library**, **Motion Library** và **Scene Template** (`shared_code/nz_media_sdk/animation_studio.py` + `library/{characters,motions,scenes}/`).
#### `E1` · Inverse Kinematics (2-bone IK) & địa hình
- [x] Mở rộng `crates/nz_animation/src/skeleton.rs` hỗ trợ giải 2-bone IK tay/chân, thích ứng địa hình (`Terrain`: `clamp_feet`/`snap_feet`) và khóa đồng thời 2 chân trụ (`locks: Vec<Lock>`, hòa trộn mượt trong `actors.rs`).
#### `E2` · Camera Director & Continuity Check
- [x] Tự sinh chuyển động camera hợp lệ `spec.rs` theo lượt thoại/cảm xúc (`direct_scene_camera`, `build_full_timeline`, đã qua `nzm.exe check`) và kiểm tra nhất quán 5 luật giữa các cảnh (`check_continuity`).
#### `E3` · Incremental Render tự động & chấm mù A5
- [x] Nối `dirty graph` của `*.nzmproject` vào `parts` (A8) qua `run_incremental_render_plan`, đo thời gian dựng lại khi chỉ sửa 1 cảnh.
- [ ] Hoàn tất phiếu chấm mù khẩu hình A5 (đã có bộ sinh phiếu HTML & chấm điểm `generate_a5_blind_review_sheet` / `score_a5_blind_review`, chờ người duyệt chấm tay).

---

### NZM 0.7 · Studio dựng phim trực quan (P3) & NZM 1.0 (GA)

#### `S0` · Khung Studio timeline trong `manager/`
- [x] Giao diện xem trước khung hình, thanh thời gian đa track (hình, giọng, phụ đề, camera) và bảng thuộc tính (`manager/media_manager/studio.py`, tab `film_studio`, đã có test HTTP/preview PNG qua `nzm.exe preview`).
- [x] Nối dây thật cả 5 app (`nZ_VideoDownloader`, `nZ_CaptionVideo`, `nZ_TranslateVideo`, `nZ_vi_tts`, `nZ_ComicVideoEditor`) qua cờ `--project *.nzmproject` trên CLI và nút Mở/Lưu `.nzmproject` trực tiếp trên giao diện PySide6 ([test_five_apps_nzmproject_e2e.py](manager/tests/test_five_apps_nzmproject_e2e.py)).
#### `S1` · Chỉnh sửa trực quan nối thẳng `*.nzmproject`
- [x] Sửa phụ đề/giọng/thời lượng/cảnh trên UI tự cập nhật `dirty graph` và cho xem trước nhanh (đã có test cập nhật `segment`/`scene` & cô lập `dirty graph`).
#### `S2` · Bảng duyệt QA trước khi xuất MP4
- [x] Hiển thị cảnh báo phụ đề, lệch A/V, continuity check và so sánh trước/sau (nối nút xuất `incremental`/`full` qua `ProductionQueue`).
- [ ] Nghiệm thu thao tác UI Studio thực tế trên trình duyệt/desktop app với dự án nhiều cảnh.
#### `GA` · `NZM 1.0` — Dây chuyền sản xuất tự động hoàn chỉnh
- [x] Xây CLI dây chuyền tự động `tools/run_production_pipeline.py`, tài liệu [OPERATIONS_GUIDE.md](OPERATIONS_GUIDE.md) (gắn `/api/docs/ops_guide`) và kiểm thử E2E self-test.
- [x] Khắc phục toàn bộ phát hiện Codex V5 (`NZM_REVIEW_ANTIGRAVITY_V5.md` — `test_v5_review_fixes.py`): handler `nzm_check` chạy live từ thư mục trống & dừng trước render khi lỗi, `dry_run` tách biên nhận & không đổi kho nguồn, hủy liên phiên/liên tiến trình với `cancel_requested` & fencing chủ sở hữu, đồng bộ lại kịch bản bảo toàn sửa tay ở Studio + kiểm tra SRT, xác minh luồng video/audio qua `--audio-mode auto|voiced|silent`, cùng sửa triệt để `WinError 10053` và tranh chấp khóa `.project.lock`.
- [ ] Chạy thử nghiệm thực tế một mùa/lô tập phim qua đêm trên RTX 5060 từ kịch bản `nZ SQL 2` → QA → MP4 thành phẩm, đạt tiêu chuẩn ổn định của `0.2`, và kiểm chứng cài đặt trên máy Windows trắng.

---

## 4. Quy ước theo dõi tiến độ

- Chỉ đánh dấu `[x]` khi có unit test hoặc số đo thực tế tái lập được.
- Mọi kết quả đo phải ghi kèm: commit hash, cấu hình máy (CPU/GPU/VRAM), lệnh chạy và số liệu thật.
- Tách bạch rõ **đã đo thực tế**, **giả thuyết/mục tiêu**, và **chưa kiểm chứng**.
- Đồng bộ `trang_thai` trong `kho_nZ_SQL/du-lieu/{muc_tieu,viec}/` đúng theo enum của [luat.json](kho_nZ_SQL/luat.json).
