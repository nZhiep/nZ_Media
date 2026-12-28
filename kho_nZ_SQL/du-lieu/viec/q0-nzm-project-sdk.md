---
ten: Q0 - Đặc tả & SDK thư mục dự án dùng chung (*.nzmproject)
trang_thai: xong
uu_tien: 1
thuoc: @muc_tieu/chang-6-du-an-va-hang-doi-san-xuat
thu_muc: shared_code/nz_media_sdk, manager/tests
---
Xây `shared_code/nz_media_sdk/project.py` cho định dạng thư mục `*.nzmproject/` (`project.json` schema v1, ghi atomic `.tmp` → `os.replace`, lockfile chống ghi chồng, đường dẫn tiếng Việt/khoảng trắng) và mở rộng `handoff.py` hỗ trợ `--project`.

## Hoàn tất (2026-12-28)
- Tạo `shared_code/nz_media_sdk/project.py` (`NzmProject`, ghi atomic `fsync`+`os.replace`, lockfile `.project.lock` tự dọn PID chết, snapshot `history/`, đường dẫn tiếng Việt/khoảng trắng).
- Mở rộng `shared_code/nz_media_sdk/handoff.py` hỗ trợ `--project <path>`.
- Kiểm thử: `manager/tests/test_project_sdk.py` pass toàn bộ.
