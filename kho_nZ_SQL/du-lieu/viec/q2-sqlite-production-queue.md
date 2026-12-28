---
ten: Q2 - Production Queue bền vững trên SQLite WAL (DAG, skip-if-valid, retry, recovery)
trang_thai: cần làm
uu_tien: 1
thuoc: @muc_tieu/chang-6-du-an-va-hang-doi-san-xuat
phu_thuoc: [@viec/r1-resource-governor-idle-evict, @viec/q0-nzm-project-sdk]
thu_muc: manager/media_manager, manager/tests
---
Mở rộng `jobs.py` sang `data/_system/queue.sqlite` (WAL): bảng `jobs`, `job_steps`, `job_events`, DAG phụ thuộc, skip-if-valid theo `input_hash`, retry backoff, priority, pause/resume, ETA động, và tự khôi phục `interrupted` sau mất điện/tắt ngang.
