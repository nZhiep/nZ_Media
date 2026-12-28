---
ten: Q1 - Đồ thị phụ thuộc (dirty graph), adapter 5 app & nối A8 parts
trang_thai: xong
uu_tien: 1
thuoc: @muc_tieu/chang-6-du-an-va-hang-doi-san-xuat
phu_thuoc: [@viec/q0-nzm-project-sdk]
thu_muc: shared_code/nz_media_sdk, apps, tools
---
Cài đặt lan truyền bẩn `dst_text → voice_file → viseme_file → part_output → final_mp4` (tái sử dụng `tools/impact_a7.py` + `parts` A8), cùng adapter nhập/xuất tương thích ngược cho `.nztv`, `.nzcap`, `.nzcomic`, `vi_tts`, `nzdl`.

## Hoàn tất (2026-12-28)
- Hoàn thiện `shared_code/nz_media_sdk/incremental.py` (`plan_incremental_rebuild`, `build_part_timeline`, `write_part_timelines` đã qua `dist\nzm.exe check` 0 cảnh báo).
- Tạo 5 bridge `nzm_project_bridge.py` cho `nzdl`, `nzcap`, `nztv`, `vi_tts` (chỉ tổng hợp lại câu bẩn), và `nzcomic`.
- Kiểm thử: `manager/tests/test_incremental_and_bridges.py` (3/3 pass, 0 `ResourceWarning`, đường dẫn tiếng Việt + khoảng trắng).
