---
ten: Q3 - Giao diện dây chuyền sản xuất hàng loạt & kiểm thử chạy lô
trang_thai: xong
uu_tien: 2
thuoc: @muc_tieu/chang-6-du-an-va-hang-doi-san-xuat
phu_thuoc: [@viec/q2-sqlite-production-queue]
thu_muc: manager/media_manager/ui
---
Bổ sung bảng theo dõi lô sản xuất trong `nZ Media System` UI (Tập, Tiến độ, Bước, Chờ tài nguyên, ETA, Trạng thái, nút Tạm dừng/Tiếp tục/Thử lại/Hủy) và kiểm thử chạy lô 5 tập kèm 1 lỗi giả + 1 lần khởi động lại giữa chừng.

## Hoàn tất (2026-12-28)
- Thêm tab **Dây chuyền** (`data-tab="queue"`) trong `index.html`, `style.css`, `app.js` kèm badge sidebar, modal thêm lô mẫu, modal chi tiết DAG + sự kiện, nút Tạm dừng/Tiếp tục/Thử lại/Hủy/Xóa và polling tự dừng sạch khi rời tab hoặc hết job chạy.
- Kiểm thử qua `TestProductionQueueHttpApi` (lô 5 tình huống: OK, lỗi, hủy, pause/cancel, từ chối cycle HTTP 400 + xác nhận tài nguyên UI).
