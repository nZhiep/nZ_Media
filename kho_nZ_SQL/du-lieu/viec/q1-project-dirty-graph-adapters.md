---
ten: Q1 - Đồ thị phụ thuộc (dirty graph), adapter 5 app & nối A8 parts
trang_thai: đang làm
uu_tien: 1
thuoc: @muc_tieu/chang-6-du-an-va-hang-doi-san-xuat
phu_thuoc: [@viec/q0-nzm-project-sdk]
thu_muc: shared_code/nz_media_sdk, apps, tools
---
Cài đặt lan truyền bẩn `dst_text → voice_file → viseme_file → part_output → final_mp4` (tái sử dụng `tools/impact_a7.py` + `parts` A8), cùng adapter nhập/xuất tương thích ngược cho `.nztv`, `.nzcap`, `.nzcomic`, `vi_tts`, `nzdl`.

## Tiến độ (2026-12-28)
- Đã hoàn tất lõi `dirty graph` (`update_segment_text`, `update_bgm`, `dirty_report`, `mark_step_clean`) và adapter khứ hồi cho `.nzcap`, `.nzcomic`, `.nztv` trong `shared_code/nz_media_sdk/project.py` (kèm unit tests).
- Còn lại: tích hợp trực tiếp vào GUI 5 app (`vi_tts`, `nzdl`, `nzcap`, `nzcomic`, `nztv`) và tự động kích hoạt dựng lại `parts` (A8).
