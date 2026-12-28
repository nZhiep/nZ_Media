---
ten: R0 - Resource Telemetry & cấu hình ngân sách tài nguyên (RTX 5060 8 GB)
trang_thai: cần làm
uu_tien: 1
thuoc: @muc_tieu/chang-5-tai-nguyen-va-tai-dai
thu_muc: shared_code/nz_media_sdk, manager/media_manager
---
Xây bộ đo RAM/CPU/Disk (Win32/`shutil`) và GPU/VRAM (DXGI/PDH không dùng CUDA), định nghĩa ngưỡng vàng (75% VRAM / 80% RAM / <10 GB đĩa) và đỏ (88% VRAM / 90% RAM / <3 GB đĩa), thêm `GET /api/resources` và hiển thị tóm tắt trong Doctor + UI.
