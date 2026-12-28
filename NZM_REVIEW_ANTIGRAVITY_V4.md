# NZM — Đánh giá vòng 4 trước khi nghiệm thu dây chuyền sản xuất

**Mốc đánh giá** — Từ `6b6fd2c` đến `6bac8c0`, ngày 29/12/2026. Bản Studio đang được sửa trong lúc kiểm tra, chưa thuộc kết luận này.

**Kết luận** — Nền tảng đã tiến xa về tổ chức dự án, điều phối, tự động hóa và hoạt hình. Cần sửa bốn lỗi có thể làm sai trạng thái công việc hoặc sản phẩm trước khi giao xử lý hàng loạt không giám sát. Đề nghị mở lại phần nghiệm thu 0.3 và 0.5 trong ROADMAP_PRODUCTION.md.

## Kết quả độc lập

| Bộ kiểm thử | Đạt | Lỗi | Bỏ qua |
|---|---:|---:|---:|
| Rust workspace | 325 | 0 | 1 |
| Manager, SDK, MCP và các tích hợp | 74 | 0 | 0 |
| CaptionVideo / ComicVideoEditor | 52 / 22 | 0 | 0 |
| TranslateVideo / VN TTS / Downloader | 244 / 26 / 12 | 0 | 0 |
| **Tổng** | **755** | **0** | **1** |

**Bổ sung về Studio** — Sau lượt chạy trên, hai bài trong `manager/tests/test_studio_ui.py` vừa xuất hiện và đều đạt khi chạy riêng. Tổng cộng 757 bài đạt qua hai lượt ở hai thời điểm. Studio vẫn đang được chỉnh sửa, chưa nghiệm thu giao diện bằng thao tác thực tế.

Chạy Cargo với `--workspace --locked --offline`, unittest discovery riêng trong Manager và 5 app bằng Python của .venv, Qt offscreen. Các phép thử bổ sung dùng thư mục tạm, SQLite riêng, kho nZ SQL mẫu của `manager/tests/test_mcp_server.py`, gọi trực tiếp hàm MCP Python và dùng nzm.exe thật khi dựng. Chưa thử qua ứng dụng khách MCP bên ngoài.

## Bốn lỗi tái hiện được ngoài bộ test

### P0.1 — Hàng đợi có thể trả phim cũ sau khi sửa timeline

**Vị trí** — `manager/media_manager/mcp_server.py` phần submit_part và submit_full, `manager/media_manager/queue.py:450–474`.

1. Nhập tập mẫu tap-01, tạo timeline qua write_part_timelines. Chạy submit_part cho scene_0 với GPU.
2. Đổi video.fps từ 30 thành 25 trong cùng file, giữ nguyên đường dẫn. Lệnh nzm check trả mã 0.
3. Gửi lại cùng yêu cầu. Job báo done, bước dựng báo skipped. FFmpeg đọc MP4 vẫn là 30 fps.

Khóa hiện dùng đường dẫn timeline và backend. Cần tính từ nội dung timeline và các đầu vào ảnh hưởng tới kết quả, kể cả SRT, ảnh và âm thanh. Nếu dấu vết đầu ra hiện tại không khớp, đừng dùng một lần thành công cũ để cho phép bỏ qua.

**Đạt khi** thay FPS hoặc sửa SRT cùng đường dẫn đều dựng lại đúng cảnh. Trường hợp 30 → 25 → 30 cho đúng FPS cả ba lần. Lần thứ tư không đổi mới được bỏ qua.

### P0.2 — Phiên thứ hai đánh dấu nhầm tác vụ còn sống là bị gián đoạn

**Vị trí** — `manager/media_manager/queue.py:296–319,392–428`. Manager và MCP có thể mở cùng queue.sqlite.

Tạo ProductionQueue A trên SQLite tạm, chạy một bước chờ sự kiện. Khi bước đang chạy, mở ProductionQueue B trên cùng file, không cần khởi động bộ lập lịch B. Trạng thái job và bước của A đổi từ running sang interrupted trong khi hàm xử lý của A vẫn còn sống. Nhánh phục hồi còn có thao tác dọn file dở, nên có rủi ro ảnh hưởng đầu ra đang ghi. Chưa quan sát mất file trong thử nghiệm này.

**Đề xuất** — Giao quyền điều phối cho một tiến trình duy nhất hoặc lưu chủ sở hữu từng bước, thời hạn giữ quyền và tín hiệu còn sống. Chỉ phục hồi sau khi xác nhận chủ cũ đã ngừng. Nhận việc bằng giao dịch nguyên tử.

**Đạt khi** mở Manager và MCP đồng thời không làm gián đoạn nhau, không chạy trùng và không dọn file đang ghi. Dừng đột ngột tiến trình sở hữu rồi khởi động lại phải phục hồi đúng một lần.

### P0.3 — Dịch qua MCP báo xong nhưng chưa tạo bản dịch

**Vị trí** — `manager/media_manager/mcp_server.py:496–515`, `manager/media_manager/queue.py:322–330`.

Gọi nzm_translate với hành động queue trên dự án mẫu. Job trả done nhưng subtitles/translated.json chỉ chứa chữ ok và ký tự xuống dòng. Handler noop ghi dữ liệu mẫu. Kết luận này chỉ áp dụng cho đường gọi MCP nói trên, không suy rộng sang ứng dụng TranslateVideo.

**Đạt khi** dùng bộ dịch thật, kiểm tra JSON đọc được và các câu đích khớp mã câu nguồn. Khi chưa cấu hình bộ dịch, trả trạng thái chưa khả dụng. Không báo thành công hoặc tạo tệp giả.

### P1 — Đường dẫn MP4 được trả về có thể khác file thật

**Vị trí** — `manager/media_manager/mcp_server.py:929–946` và handler nzm_cmd trong queue.py.

Với dự án t.nzmproject, truyền timeline/part_scene_0.json hợp lệ vào submit_full. Timeline khai báo ../renders/part_scene_0.mp4. Job báo done và trả renders/t.mp4 nhưng chỉ có renders/part_scene_0.mp4. CLI thực hiện theo trường output trong timeline.

**Đạt khi** API trả đúng đường dẫn thực tế và kiểm tra file mới tạo đọc được trước khi báo done. Nếu submit_full không chấp nhận timeline từng phần, từ chối sớm kèm lý do. Bổ sung kiểm thử với đường dẫn tùy chỉnh.

## Điểm mạnh và phần còn thiếu

- Dự án chung, đồ thị phụ thuộc, hàng đợi SQLite, bộ quản lý tài nguyên và 12 công cụ MCP đã có mã và kiểm thử. Đã dựng được MP4 H.264 1080p từ timeline sinh ra bằng công cụ MCP.
- Có mô-đun tích hợp cho 5 ứng dụng. Trong mốc đã kiểm tra, chỉ thấy test nhập trực tiếp các mô-đun nzm_project_bridge. Cần chứng minh thao tác thật trong từng app cập nhật cùng dự án. Nút “Thêm lô mẫu” trong Manager đang mô phỏng các bước, đúng với nhãn mẫu.
- Test MCP đi từ kho mẫu tới kiểm tra timeline, QA và đồng bộ. Cần thêm nghiệm thu từ kho mẫu qua dịch, TTS, dựng, đọc lại hình tiếng và kiểm tra thay đổi một câu. Kiểm tra cả nội dung file, không chỉ trạng thái thành công.
- Chưa có kết luận mới về tải dài 6 kịch bản, cài Windows sạch, WER trên 5 clip và chất lượng chuyển động sau khi thêm IK, khóa chân và camera. Giữ các hạng mục này ở trạng thái chờ đo.

**Thứ tự đề xuất** — Sửa bốn lỗi trên và thêm kiểm thử hồi quy. Sau đó chạy một tập ngắn thật với Manager và MCP cùng mở, sửa một câu rồi đối chiếu sản phẩm trước và sau. Chỉ chạy lô dài khi kết quả ngắn đáng tin cậy.
