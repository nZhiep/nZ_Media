---
ten: Chặng 6 (NZM 0.3) - Dự án dùng chung (*.nzmproject) & Hàng đợi sản xuất bền vững
trang_thai: đang làm
---
Mục tiêu P1 tạo xương sống phối hợp toàn bộ 5 ứng dụng: định dạng dự án thư mục thống nhất `*.nzmproject/` kèm `dirty graph` (sửa 1 câu chỉ dựng lại đúng giọng/khẩu hình/`part` A8), và `Production Queue` bền vững bằng SQLite WAL (DAG bước, skip-if-valid, pause/resume, retry backoff, ETA, khôi phục sau mất điện).

Thiết kế: `PRODUCTION_DESIGN.md` mục 2.2–2.3 · Lộ trình: `ROADMAP_PRODUCTION.md` (`Q0–Q3`).
