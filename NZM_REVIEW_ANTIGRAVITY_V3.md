# NZM — Nghiệm thu bốn vấn đề vòng 2

**Bản kiểm tra** — `6b6fd2c` so với `ae4ebbd`, Windows x64, RTX 5060.

**Kết luận** — Cả bốn lỗi đã có bản sửa và vượt qua kiểm tra trực tiếp trên máy hiện tại. Có thể đóng ba mục về hủy tác vụ, callback FFmpeg và quy tắc nZ SQL. Mục cài đặt đã khôi phục được hai gói runtime từ đầu. Còn một bước nghiệm thu độc lập trên Windows sạch.

| Mục | Kiểm tra độc lập | Kết quả |
|---|---|---|
| Runtime AI | Trích xuất tools và runtime_packs.json từ Git vào thư mục tạm trống. Chạy trình cài, tải 5 wheel có SHA-256, dùng hai thư mục runtime vừa tạo. | MDX tách giọng và YAMNet phân loại mẫu 10,4 giây thành công. TTS xuất WAV 48 kHz dài 0,83 giây. Cả ba báo DirectML. |
| Hủy tác vụ | Chạy Manager trên máy cục bộ và giao diện Qt WebEngine ở chế độ ẩn. Chọn và bấm Hủy cho một tác vụ chờ rồi một tác vụ đang chạy tiến trình Python. | Cả hai trả về cancelled, hiện “Đã hủy”, ẩn nút. Mỗi tác vụ giữ nguyên 2 lượt truy vấn trạng thái sau khi chờ thêm 1,55 giây, dài hơn hai chu kỳ hỏi 700 ms. |
| ValueError | Chạy lại trường hợp FFmpeg tạo 0,2 giây im lặng, duration bằng 1, callback ném ValueError khi tiến độ dưới 100%. | Bên gọi nhận đúng ngoại lệ tại 20%. Không còn thông báo hoàn tất giả. Test dọn tiến trình cũng đạt. |
| nZ SQL | Đọc lại bản ghi GPU và chạy kiểm tra enum theo luat.json. | 5/5 mục tiêu hợp lệ. Trạng thái chặng 4 là “đang làm”. Ghi chú chờ nghiệm thu RTX 4060 nằm trong nội dung. |

**Phạm vi** — 18/18 test Manager và 52/52 test CaptionVideo đạt. Doctor đạt 16/16 trên máy hiện tại. Vòng này tập trung vào bốn mục của [báo cáo V2](NZM_REVIEW_ANTIGRAVITY_V2.md). Không chạy lại toàn bộ Rust và các app khác.

**Việc còn lại trước khi xác nhận bộ cài độc lập** — Thử trên Windows sạch từ đúng commit, không có môi trường Python của dự án, bản build, model hay cache cũ. Làm theo README, build CLI, cài phụ thuộc và tải model, sau đó chạy Doctor cùng ba tác vụ AI. Lần thử này đã dùng Python trong .venv, nzm.exe và model có sẵn để kiểm tra riêng khả năng khôi phục hai gói runtime.
