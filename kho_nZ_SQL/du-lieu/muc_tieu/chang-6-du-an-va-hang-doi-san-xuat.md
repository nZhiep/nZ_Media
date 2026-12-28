---
ten: Chặng 6 (NZM 0.3) - Dự án dùng chung (*.nzmproject) & Hàng đợi sản xuất bền vững
trang_thai: xong
---
Mục tiêu P1 tạo xương sống phối hợp toàn bộ 5 ứng dụng: định dạng dự án thư mục thống nhất `*.nzmproject/` kèm `dirty graph` (sửa 1 câu chỉ dựng lại đúng giọng/khẩu hình/`part` A8), và `Production Queue` bền vững bằng SQLite WAL (DAG bước, skip-if-valid, pause/resume, retry backoff, ETA, khôi phục sau mất điện).

Thiết kế: `PRODUCTION_DESIGN.md` mục 2.2–2.3 · Lộ trình: `ROADMAP_PRODUCTION.md` (`Q0–Q3`).

## Hoàn tất (2026-12-28)
- `Q0`: `shared_code/nz_media_sdk/project.py` + cờ `--project` trong `handoff.py`.
- `Q1`: `shared_code/nz_media_sdk/incremental.py` (`nzm.exe check` đạt 0 cảnh báo trên từng part) + 5 bridge `nzm_project_bridge.py` cho cả 5 app (`nzdl`, `nzcap`, `nztv`, `vi_tts`, `nzcomic`).
- `Q2`: `manager/media_manager/queue.py` (SQLite WAL, DAG chống vòng lặp, skip-if-valid theo `input_hash`, retry backoff, ưu tiên P1–P5, ETA động, khôi phục `interrupted` + dọn `.part`).
- `Q3`: tab **Dây chuyền** trong `nZ Media System` UI + REST API `/api/queue/*` + test lô 5 công việc.
