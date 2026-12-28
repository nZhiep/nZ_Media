---
ten: Chặng 0 - Hợp đồng chung (core)
trang_thai: mới
---
# Mục tiêu
Chốt kiểu dữ liệu và trait dùng chung để hai bên code song song không đụng nhau.

# Luật làm việc chung
- Mỗi người chỉ sửa crate của mình (xem trường thu_muc của việc). Muốn đổi nz_core thì ghi nhat_ky nêu lý do, Claude là chủ nz_core.
- Chỉ hỗ trợ: H.264, AAC, WAV, PNG, JPG. Định dạng khác báo lỗi gọn, không cố xử lý.
- Zero runtime dependency: một file .exe. Dùng crate Rust biên dịch tĩnh được, không tự viết lại thứ đã có crate tốt.
- V1 chạy CPU (rayon + SIMD), chưa dùng wgpu.
- Xong việc: đặt trang_thai=xong và ghi nhat_ky (số liệu đo, đường dẫn kết quả).

# Phạm vi test (người dùng chốt)
Giai đoạn này chỉ để test, CHƯA tích hợp vào nZ_System. Mọi code nằm trong C:\nZ_System\nZ_Media, tự chứa. Không sửa manager, packaging, manifest hay file có sẵn của nZ_System; không commit/push khi chưa được phép.
