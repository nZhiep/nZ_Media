# Bông chào bạn • nZ_Media A1

Thỏ Bông đi 640 px, dừng ở giây 4, chớp mắt ở giây 4,2 rồi cười. Phần giọng đọc và phụ đề bắt đầu ở giây 4,6. Cảnh ngang dài 8 giây, 1920 × 1080, 30 khung/giây. Miệng dùng ảnh tĩnh. A2 mới đồng bộ khẩu hình với âm thanh.

## Chạy trên Windows

Giải nén cả gói vào một thư mục có quyền ghi. Từ thư mục có `nzm.exe`, mở PowerShell và chạy các lệnh sau. Khi làm việc trong kho mã nguồn, đứng tại `shared_code/nZ_Media` và thay `.\nzm.exe` bằng `.\target\release\nzm.exe` sau khi build.

```powershell
.\nzm.exe check examples/bong/story.json
.\nzm.exe preview examples/bong/story.json --at 4.2 --debug-rig --out out/kiem-tra.png
.\nzm.exe run examples/bong/story.json
```

Phim nằm ở `out/Bong-A1.mp4`. Chạy lại sẽ ghi vào cùng tên. Muốn giữ bản cũ, sửa `output` trước khi chạy. Xem trước thông thường thì bỏ `--debug-rig`. Dấu cộng hồng chỉ neo chân và tâm mặt, khung xanh chỉ biên ảnh nhân vật.

## Tạo biến thể

- `examples/bong/story.json` điều khiển nhân vật. Thử đổi `facing` từ `auto` sang `left` để lật thân và khuôn mặt cùng lúc. Đổi `scale` thành 0.75 để thu nhỏ theo neo chân.
- Mỗi mốc `path` gồm giây, x, y. Các mốc tăng dần. Thử thêm mốc `[7,480,910]` sau mốc giây 4, đồng thời đổi thời điểm kết thúc động tác đi bộ thành 7 để Bông quay về.
- `rig.json` dùng 8 tư thế bước chân và 1 tư thế đứng. Giữ cùng khung ảnh 320 × 480. Các tọa độ `offset` tính từ điểm mặt của từng tư thế.
- `base.json` chỉ có nền, tiếng và chữ. `overlay.json` dùng cách ghép lớp có sẵn của NZM để đối chiếu với nhân vật A1. Hai tệp này chạy được với bản cũ.
- Với [bản thử A3](A3.md), cả CPU và GPU đều đọc được mẫu này. Riêng tệp thực thi A1 dựng nhân vật bằng CPU. Chọn `auto` hoặc `cpu`. Ép `gpu` với nhân vật sẽ báo lỗi trước khi tạo phim. Nhân vật ở lớp toàn cục, chân chưa được khóa trên mặt đất.

## Tài nguyên thử nghiệm

Hình nền, từng bộ phận và tư thế Bông được vẽ bằng hình học riêng cho dự án. Câu thoại và phụ đề được viết cho cảnh này. Giọng tổng hợp cục bộ bằng Piper với mô hình `vi_VN-vais1000-medium` sẵn trên máy. Gói chỉ chứa âm thanh đã dựng, không đóng gói mô hình. Cần kiểm tra điều khoản của giọng trước khi phát hành thương mại.
