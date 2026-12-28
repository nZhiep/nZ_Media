---
ten: R2 - Bộ kiểm thử tải dài tools/stress_suite.py (6 kịch bản) & tối ưu RAM audio dài
trang_thai: đang làm
uu_tien: 1
thuoc: @muc_tieu/chang-5-tai-nguyen-va-tai-dai
phu_thuoc: [@viec/r1-resource-governor-idle-evict]
thu_muc: tools, crates/nz_audio
---
Triển khai đủ 6 kịch bản kiểm thử độ bền: (1) 1080p 60 phút, (2) 4K 15 phút, (3) TTS 1.000 câu, (4) render 100 video liên tiếp, (5) chạy đồng thời 3 app, (6) tắt đột ngột giữa chừng. Liên kết tối ưu RAM từ `[[@viec/a-audio-ram]]`.

## Tiến độ (2026-12-28)
- Đã hoàn thiện khung `tools/stress_suite.py` đủ 6 kịch bản (`--mode quick|full`, báo cáo JSON/Markdown, Win32 RSS qua `K32GetProcessMemoryInfo`) và `manager/tests/test_stress_suite.py`.
- Còn lại: chạy chế độ `--mode full` (1080p 60 phút, 4K 15 phút, 1.000 câu TTS, 100 render) và tối ưu `a-audio-ram`.
