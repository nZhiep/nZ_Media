---
ten: Q2 - Production Queue bền vững trên SQLite WAL (DAG, skip-if-valid, retry, recovery)
trang_thai: xong
uu_tien: 1
thuoc: @muc_tieu/chang-6-du-an-va-hang-doi-san-xuat
phu_thuoc: [@viec/r1-resource-governor-idle-evict, @viec/q0-nzm-project-sdk]
thu_muc: manager/media_manager, manager/tests
---
Mở rộng `jobs.py` sang `data/_system/queue.sqlite` (WAL): bảng `jobs`, `job_steps`, `job_events`, DAG phụ thuộc, skip-if-valid theo `input_hash`, retry backoff, priority, pause/resume, ETA động, và tự khôi phục `interrupted` sau mất điện/tắt ngang.

## Hoàn tất (2026-12-28)
- Tạo `manager/media_manager/queue.py` (`ProductionQueue`, SQLite WAL, `contextlib.closing` 0 `ResourceWarning`, Kahn cycle detection, skip-if-valid qua `.nzmhash`/DB, tích hợp `ResourceGovernor`, backoff retry, ETA động, khôi phục `interrupted` + dọn `.part`/`.tmp`).
- Thêm HTTP routes `/api/queue*` trong `manager/media_manager/server.py`.
- Kiểm thử: `manager/tests/test_production_queue.py` (5/5 pass).
