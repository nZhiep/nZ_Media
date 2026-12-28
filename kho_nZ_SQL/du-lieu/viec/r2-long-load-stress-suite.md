---
ten: R2 - Bộ kiểm thử tải dài tools/stress_suite.py (6 kịch bản) & tối ưu RAM audio dài
trang_thai: cần làm
uu_tien: 1
thuoc: @muc_tieu/chang-5-tai-nguyen-va-tai-dai
phu_thuoc: [@viec/r1-resource-governor-idle-evict]
thu_muc: tools, crates/nz_audio
---
Triển khai đủ 6 kịch bản kiểm thử độ bền: (1) 1080p 60 phút, (2) 4K 15 phút, (3) TTS 1.000 câu, (4) render 100 video liên tiếp, (5) chạy đồng thời 3 app, (6) tắt đột ngột giữa chừng. Liên kết tối ưu RAM từ `[[@viec/a-audio-ram]]`.
