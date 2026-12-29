# Sổ tay Vận hành & Khôi phục Sự cố — nZ Media 1.0

Tài liệu này mô tả kiến trúc đầu-cuối, quy trình chạy lô qua đêm, quản trị tài nguyên trên GPU RTX 5060 (~7.9 GB VRAM), quy trình khôi phục sau mất điện/treo tiến trình, cổng kiểm tra chất lượng (QA) trước phát hành và ma trận xử lý sự cố cho hệ sinh thái **nZ Media 1.0** (`0% PyTorch / 0% CUDA`).

---

## 1. Kiến trúc đầu-cuối

```mermaid
flowchart LR
    SQL2["Kho nZ SQL 2<br/>(luat.json, du-lieu/)"] <-->|sql2_bridge.py| MCP["MCP Server<br/>(12 công cụ stdio)"]
    MCP <--> PROJ["Gói dự án<br/>*.nzmproject/"]
    SQL2 <--> PIPE["run_production_pipeline.py<br/>(Batch Orchestrator)"]
    PIPE --> PROJ
    PROJ --> QUEUE["ProductionQueue<br/>(SQLite WAL + DAG)"]
    MCP --> QUEUE
    QUEUE <--> RES["ResourceGovernor<br/>(Slot VRAM / CPU)"]
    QUEUE --> NZM["dist/nzm.exe<br/>(Direct3D11 / CPU)"]
    PROJ <--> STUDIO["Studio dựng phim<br/>(Web UI + QA diff)"]
    NZM --> OUT["Thành phẩm MP4<br/>+ qa_report.json"]
    OUT --> SQL2
```

### 12 công cụ MCP hợp nhất (`bin\nzm-mcp.bat`)
- **Lõi sản xuất (6):** `nzm_project`, `nzm_assets`, `nzm_transcribe`, `nzm_translate`, `nzm_tts`, `nzm_queue`.
- **Hoạt hình & QA (6):** `nzm_character`, `nzm_animation`, `nzm_timeline`, `nzm_preview`, `nzm_render`, `nzm_quality_check`.

Mọi công cụ tuân thủ:
- Công tắc tổng `data/_system/ai_control.json`.
- Khóa đường dẫn an toàn (`_guard_path()`), chống traversal.
- Không tự hạ `--backend gpu` về CPU.

---

## 2. Bắt đầu nhanh & Chạy lô qua đêm

Tất cả lệnh chạy bằng môi trường Python không-CUDA tại `D:\nZ_Media\.venv\Scripts\python.exe`.

### Kiểm tra sức khỏe hệ thống
```powershell
cd D:\nZ_Media
bin\nzm-sys.bat status
bin\nzm-sys.bat doctor
bin\nzm-sys.bat doctor --json
```

### Chạy MCP Server (stdio)
```powershell
D:\nZ_Media\bin\nzm-mcp.bat
```

### Chạy pipeline sản xuất hàng loạt (`tools/run_production_pipeline.py`)

**Tự kiểm thử nhanh (mock 2 tập + mô phỏng khôi phục `interrupted`):**
```powershell
D:\nZ_Media\.venv\Scripts\python.exe D:\nZ_Media\tools\run_production_pipeline.py --self-test
```

**Chạy thử khô (không mã hóa MP4, kiểm tra timeline thật bằng `nzm.exe check`):**
```powershell
D:\nZ_Media\.venv\Scripts\python.exe D:\nZ_Media\tools\run_production_pipeline.py `
  --vault D:\du_an\kho_nZ_SQL `
  --out-root D:\du_an\renders `
  --queue-db D:\nZ_Media\data\_system\queue.sqlite `
  --backend auto `
  --dry-run `
  --out-report D:\du_an\renders\batch_dry_report.json
```

**Chạy lô thật qua đêm (tự quét các mục `viec` có `trang_thai` là `cần làm` hoặc `đang làm`):**
```powershell
D:\nZ_Media\.venv\Scripts\python.exe D:\nZ_Media\tools\run_production_pipeline.py `
  --vault D:\du_an\kho_nZ_SQL `
  --out-root D:\du_an\renders `
  --queue-db D:\nZ_Media\data\_system\queue.sqlite `
  --backend auto `
  --out-report D:\du_an\renders\batch_report.json
```

**Chỉ chạy một số tập cụ thể & tiếp tục sau sự cố:**
```powershell
D:\nZ_Media\.venv\Scripts\python.exe D:\nZ_Media\tools\run_production_pipeline.py `
  --vault D:\du_an\kho_nZ_SQL `
  --episodes tap_01,tap_02,tap_03 `
  --out-root D:\du_an\renders `
  --queue-db D:\nZ_Media\data\_system\queue.sqlite `
  --backend gpu `
  --resume `
  --timeout 7200 `
  --out-report D:\du_an\renders\batch_resume_report.json
```

### Tóm tắt tham số CLI
| Cờ | Ý nghĩa |
|---|---|
| `--vault <dir>` | Thư mục kho `nZ SQL 2` (bắt buộc có `luat.json` và `du-lieu/`). |
| `--episodes <csv>` | Danh sách slug tập cách nhau bằng dấu phẩy; bỏ trống để tự quét `viec`. |
| `--out-root <dir>` | Thư mục chứa các gói `*.nzmproject/` đầu ra. |
| `--queue-db <path>` | File SQLite WAL của `ProductionQueue` (mặc định `<out-root>/queue.sqlite`). |
| `--backend auto\|cpu\|gpu` | Chế độ dựng hình; kiểm tra chặt, **không** tự hạ `gpu` xuống `cpu`. |
| `--audio-mode auto\|voiced\|silent` | Chế độ âm thanh: `voiced` tự tổng hợp giọng & kiểm tra luồng audio + khớp thoại; `silent` xác nhận phim câm. |
| `--silent` | Viết tắt cho `--audio-mode silent`. |
| `--allow-empty` | Trả `ok=true` thay vì lỗi khi không có tập nào ở trạng thái `cần làm` / `đang làm`. |
| `--dry-run` | Thay bước `render` bằng `noop`, tách biên nhận riêng và **không** làm đổi trạng thái kho `nZ SQL 2`. |
| `--resume` | Tìm job `interrupted \| paused \| queued` cùng `project_path` và gọi `resume_job()`. |
| `--out-report <path>` | Ghi báo cáo JSON tổng kết theo kiểu nguyên tử (`.tmp` → `os.replace`). |
| `--self-test` | Chạy kiểm thử tự chứa 2 tập + mô phỏng khôi phục sự cố trong thư mục tạm. |

### Luồng DAG 4 bước mỗi tập
- **Chạy thật (live):** `prepare` (`cpu_worker`) → `check` (`cpu_worker`, handler `nzm_check`, `max_retries=0`, ghi `cache/pipeline_check.json`) → `render` (`gpu_heavy` nếu `auto|gpu`, `cpu_worker` nếu `cpu`, xác minh MP4 giải mã được + luồng âm thanh theo `--audio-mode`) → `qa_gate` (`cpu_worker`).
- **Chạy thử (`--dry-run`):** dùng file biên nhận riêng (`*_dry.json`, `render_dry_receipt.json`) và giữ nguyên trạng thái kho `nZ SQL 2`.

---

## 3. Quản trị tài nguyên & Giới hạn RTX 5060 (~7.9 GB VRAM)

Cấu hình mặc định tại `shared_code/nz_media_sdk/resources.py` (`ResourceBudget`) và điều phối tại `manager/media_manager/resources.py` (`ResourceGovernor`):

| Hạng tài nguyên | Slot mặc định | Quy tắc co giãn |
|---|---:|---|
| `gpu_heavy` | `1` | Chỉ 1 tác vụ GPU nặng cùng lúc (ví dụ `nzm.exe run --backend gpu`). Trước khi cấp slot, tự gọi `evict_idle_models(force=False)`. |
| `gpu_light` | `2` | **Tự giảm xuống `1` slot** khi đang có tác vụ `gpu_heavy` chạy để tránh tràn VRAM 8 GB. |
| `cpu_worker` | `max(1, cpu_count // 2)` | Chạy song song cho chuẩn bị dự án, kiểm tra timeline, QA, render CPU. |

### Ngưỡng cảnh báo mặc định
- **VRAM:** cảnh báo `75%`, nguy kịch `88%`.
- **RAM:** cảnh báo `80%`, nguy kịch `90%`.
- **Ổ đĩa:** cảnh báo `< 10 GB`, nguy kịch `< 3 GB`.

### Tự xả model rảnh (`nZ_VisionAI`)
- Mặc định `vision_idle_unload_s = 90.0` giây.
- Khi cần cấp `gpu_heavy`, `ResourceGovernor` kiểm tra `last_used` trong `models/vision_ai/llama_server_state.json` (hoặc `shared/ai_models/llama_server_state.json`). Nếu đã rảnh >= 90s, hệ thống tự gọi `shared_code/nZ_VisionAI/cli.py stop` để trả lại VRAM.

### Quy tắc nghiêm ngặt cho `--backend gpu`
- Giá trị hợp lệ duy nhất: `auto`, `cpu`, `gpu`. Truyền giá trị khác sẽ báo lỗi `ValueError` (mã thoát `2`).
- Khi người dùng chỉ định `--backend gpu`:
  - `run_production_pipeline.py` giữ nguyên `["run", ..., "--backend", "gpu", "--json"]` và gán `resource_class="gpu_heavy"`.
  - `dist\nzm.exe` nếu không khởi tạo được GPU **sẽ báo lỗi ngay**, **tuyệt đối không tự lùi về CPU**.

---

## 4. Sổ tay khôi phục sau sự cố / mất điện (Disaster Recovery)

### 4.1. SQLite WAL (`data/_system/queue.sqlite`)
`ProductionQueue` luôn mở kết nối với:
```sql
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;
PRAGMA busy_timeout=5000;
```
Khi khởi động lại sau mất điện/kill tiến trình, `recover_on_startup()` tự động:
1. Quét mọi bước ở trạng thái `running` hoặc `waiting_resource`.
2. Dọn file tạm `.part` / `.tmp` tương ứng với `output_path`.
3. Chuyển các bước và job kẹt sang `interrupted` + ghi nhật ký vào `job_events`.

### 4.2. Phân biệt `resume` và `retry`
| Hành động | Bước bị ảnh hưởng | Bộ đếm `attempts` | Khi nào dùng |
|---|---|---|---|
| `resume_job()` (`--resume`) | Chỉ `interrupted`, `paused` → `queued` | Giữ nguyên | Sau mất điện, đóng app đột ngột hoặc tạm dừng thủ công. Bước `done` được giữ nguyên hoàn toàn. |
| `retry_job()` | `error`, `cancelled`, `interrupted`, `paused` → `queued` | Đặt lại `0`, `progress = 0` | Sau khi đã sửa nguyên nhân lỗi (thiếu file, GPU bận, sai recipe). |

Ngoài ra, nếu bước cũ có `output_path` tồn tại (> 0 byte) và sidecar `<output_path>.nzmhash` khớp `input_hash`, bộ lập lịch tự đánh dấu bước là `skipped` để tránh tính lại.

### 4.3. Dọn khóa `.project.lock` cũ (Stale PID)
Mỗi gói `*.nzmproject/` dùng khóa hợp tác `.project.lock` chứa PID tiến trình giữ khóa.
- `NzmProject.lock()` tự gọi `_is_pid_alive(pid)` (Windows `OpenProcess` + `GetExitCodeProcess`, POSIX `os.kill(pid, 0)`).
- Nếu PID đã chết, khóa cũ sẽ tự được giải phóng an toàn.
- Chỉ xóa thủ công khi đã xác nhận không còn tiến trình `python.exe` hoặc `nzm.exe` nào đang ghi vào gói dự án:
```powershell
Get-Process python, nzm -ErrorAction SilentlyContinue
Remove-Item "D:\du_an\renders\tap_01.nzmproject\.project.lock" -Force -ErrorAction SilentlyContinue
```

### 4.4. Dọn file tạm `.part` và `.tmp`
```powershell
Get-ChildItem -Path D:\du_an\renders -Recurse -Include *.part,*.tmp | Select-Object FullName, Length
# Sau khi kiểm tra chắc chắn không có job đang chạy:
Get-ChildItem -Path D:\du_an\renders -Recurse -Include *.part,*.tmp | Remove-Item -Force
```

### 4.5. Ghi ngược an toàn vào kho `nZ SQL 2`
- Chỉ cập nhật trường `trang_thai` của `du-lieu/viec/<slug>.md` bằng ghi nguyên tử (`.tmp` → `os.replace`), giữ nguyên thân Markdown và các khóa frontmatter khác.
- Giá trị trạng thái được xác thực nghiêm ngặt theo `luat.json` (`cần làm | đang làm | chờ | xong | hủy`).
- Nhật ký đồng bộ nối thêm vào `du-lieu/nhat_ky/nzm_sync.jsonl`.

---

## 5. Kiểm chứng trước phát hành & Cổng QA

Chạy theo thứ tự trước khi chốt lô sản xuất hoặc phát hành bản mới:

1. **Doctor toàn hệ:**
   ```powershell
   D:\nZ_Media\bin\nzm-sys.bat doctor
   ```
2. **Kiểm tra tải & phục hồi sự cố (`tools/stress_suite.py`):**
   ```powershell
   D:\nZ_Media\.venv\Scripts\python.exe D:\nZ_Media\tools\stress_suite.py --scenario all --mode quick
   D:\nZ_Media\.venv\Scripts\python.exe D:\nZ_Media\tools\stress_suite.py --scenario crash_recovery --mode quick
   ```
3. **Đo chuẩn ASR WER/CER/RTF (`tools/bench_asr_wer.py`):**
   ```powershell
   D:\nZ_Media\.venv\Scripts\python.exe D:\nZ_Media\tools\bench_asr_wer.py --self-test
   D:\nZ_Media\.venv\Scripts\python.exe D:\nZ_Media\tools\bench_asr_wer.py `
     --manifest D:\du_an\asr_clips.json `
     --models small-q5,large-v3-turbo-q5 `
     --lang vi `
     --out-md D:\du_an\asr_report.md
   ```
4. **Cổng QA tiền xuất trong pipeline:**
   - `dist\nzm.exe check <timeline> --json` phải trả `ok: true` và mã thoát `0`.
   - `vietnamese_ai.check_subtitle_layout()` không còn lỗi tràn dòng / lề an toàn / chồng lấn timestamp.
   - `animation_studio.check_continuity()` có `errors == 0`.
5. **Chấm mù khẩu hình A5 (HTML) & Studio QA diff:**
   - Dùng `nz_media_sdk.animation_studio` sinh trang HTML chấm mù A/B tất định để rà soát chất lượng khẩu hình trước khi chốt bản cuối.
   - Mở Studio dựng phim kiểm tra diff khung hình/phụ đề và báo cáo `cache/qa_report.json`.
6. **Kiểm thử tự động pipeline:**
   ```powershell
   cd D:\nZ_Media\manager
   D:\nZ_Media\.venv\Scripts\python.exe -W always::ResourceWarning -m unittest discover -s tests -p "test_production_pipeline.py" -v
   ```

---

## 6. Ma trận xử lý sự cố (Troubleshooting Matrix)

| Triệu chứng | Nguyên nhân thường gặp | Cách xử lý |
|---|---|---|
| `[BỊ CHẶN bởi AI Control] Công tắc tổng AI Control đang TẮT.` | `data/_system/ai_control.json` có `"enabled": false`, `"paused": true`, hoặc khóa công cụ trong `"disabled_tools"`. | Kiểm tra nội dung `data/_system/ai_control.json`; chỉ bật lại sau khi chủ hệ thống xác nhận. Không lách bằng shell. |
| `Backend không hợp lệ` (mã thoát `2`) | Truyền cờ `--backend` ngoài `auto \| cpu \| gpu`. | Sửa lại cờ `--backend` về đúng một trong ba giá trị hợp lệ. |
| `nzm.exe run --backend gpu` lỗi không có GPU | Driver Direct3D11/adapter GPU không khả dụng hoặc VRAM bị chiếm hết. | Chạy `dist\nzm.exe gpu-info --json`, dừng `nZ_VisionAI` (`cli.py stop`) để giải phóng VRAM, hoặc chủ động đổi sang `--backend cpu`. |
| Model AI hỏng / lỗi checksum | Tải dở hoặc sửa ngoài ý muốn. | Chạy `D:\nZ_Media\bin\nzm.bat models verify` để xác định file hỏng, sau đó `nzm models download <id>` để tải lại. |
| Lỗi `onnxruntime` / DirectML thiếu hoặc vỡ | Thư mục `shared/ort_dml` hoặc `shared/tts_deps` chưa cài đúng phiên bản. | Chạy lại bộ cài chuẩn SHA-256: `D:\nZ_Media\.venv\Scripts\python.exe D:\nZ_Media\tools\install_ai_runtime.py` (không dùng CUDA/PyTorch). |
| Job kẹt ở `interrupted` sau mất điện | Máy tắt khi `ProductionQueue` đang xử lý bước `running`/`waiting_resource`. | Chạy lại pipeline với `--resume` (cùng `--queue-db`), hệ thống tự dọn `.part` và tiếp tục từ bước chưa xong. |
| Ghi ngược kho `nZ SQL 2` báo lỗi enum | `trang_thai` không khớp danh sách `gia_tri` trong `luat.json`. | Đối chiếu `luat.json` (`cần làm \| đang làm \| chờ \| xong \| hủy`); không ghi tay ngoài schema. |
| `ResourceWarning` hoặc khóa SQLite `database is locked` | Kết nối `sqlite3` hoặc `ProductionQueue` không đóng sạch. | Luôn dùng `contextlib.closing(...)` cho `sqlite3.Connection`, đóng pipe `Popen` trong `finally`, và gọi `queue.stop()` khi thoát. |
