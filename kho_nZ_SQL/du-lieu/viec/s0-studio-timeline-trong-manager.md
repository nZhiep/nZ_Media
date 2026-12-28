---
ten: S0 - Khung Studio timeline trong manager/ (xem trước khung hình & 4 track)
trang_thai: xong
uu_tien: 3
thuoc: @muc_tieu/chang-7-ai-viet-mcp-va-studio
---
Đã xây dựng tab **Studio dựng phim** (`data-tab="film_studio"`) cùng backend `manager/media_manager/studio.py` và các route `/api/studio/*` (xác thực `X-NZ-Token`, khóa đường dẫn `_guard_project_path()`).
Hỗ trợ xem trước khung PNG thật qua `dist/nzm.exe preview` trả dạng `data:image/png;base64,...` và thanh thời gian 4 track (`Hình/Cảnh`, `Giọng đọc`, `Phụ đề`, `Camera`).
