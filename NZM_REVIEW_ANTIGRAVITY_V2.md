# NZM — Đánh giá sau cập nhật vòng 2

**28/12/2026 · Bản Git ae4ebbd · Windows x64 · RTX 5060**

**Kết luận** — Có thể dùng bản này làm mốc phát triển trên máy hiện tại. Cả hai lỗi TranslateVideo đã được xử lý, 10 bài kiểm thử mới đều đạt. Ưu tiên tiếp theo là bảo đảm cài được từ Git trên máy sạch và khép kín luồng hủy tác vụ từ giao diện đến tiến trình. Chưa đủ bằng chứng để xác nhận bộ cài độc lập.

So với [báo cáo vòng 1](NZM_REVIEW_ANTIGRAVITY.md), điểm đánh giá kỹ thuật chủ quan tăng từ **8,3 lên 8,6/10** nhờ khả năng bảo trì, kiểm thử và chẩn đoán. Chưa có phép đo mới để nâng điểm tốc độ dựng, độ chính xác tiếng Việt hay chất lượng hoạt hình.

## 1. Kiểm chứng độc lập

| Hạng mục | Vòng 1 | Vòng 2 |
|---|---:|---:|
| Rust | 320 đạt, 1 bỏ qua | 320 đạt, 1 bỏ qua |
| CaptionVideo | 46 đạt | 50 đạt |
| ComicVideoEditor | 22 đạt | 22 đạt |
| TranslateVideo | 242 đạt, 2 lỗi | 244 đạt |
| VN TTS | 26 đạt | 26 đạt |
| VideoDownloader | 12 đạt | 12 đạt |
| Manager và SDK | 6 đạt | 12 đạt |
| **Tổng test** | **674 đạt, 2 lỗi, 1 bỏ qua** | **686 đạt, 0 lỗi, 1 bỏ qua** |
| Doctor trên máy hiện tại | 15/15 | 16/16 |

Đã chạy lại `cargo test --workspace --locked --offline --quiet`, `bin/nzm-sys.bat doctor` và `python -W always::ResourceWarning -m unittest discover -s tests` trong từng app và Manager với Python của .venv, Qt offscreen. Bài Rust bỏ qua vẫn là đo thời gian D3D11. Kết quả khớp với số liệu trong commit. Doctor được tính riêng.

## 2. Các sửa đổi đáng giữ

- **Git** — Có mốc mã nguồn với 898 tệp được theo dõi. Kho sạch trước khi tạo báo cáo này. Đã loại dữ liệu người dùng, môi trường, model và sản phẩm build. Bản cũ chưa có mốc Git tương ứng nên việc so sánh dựa trên báo cáo vòng 1 và mã hiện tại.
- **TranslateVideo** — Test mới kiểm tra trực tiếp cờ chuyển cho renderer và thứ tự tìm thư mục. Hai tham chiếu API cũ đã được thay bằng kiểm tra hành vi. Giữ đủ 244 bài.
- **CaptionVideo** — Quản lý Popen bằng khối with, dừng và chờ tiến trình khi có lỗi. Đã thêm bốn test. Không thấy lại cảnh báo luồng chưa đóng trong bộ test. Còn một trường hợp ngoại lệ ở mục 3.
- **SDK** — Ba ứng dụng dùng chung [handoff.py](shared_code/nz_media_sdk/handoff.py). Test kiểm tra tương thích dữ liệu cũ, đường dẫn tiếng Việt và định vị 5 ứng dụng. Chưa xác nhận luồng mở đủ 5 ứng dụng thật.
- **Doctor** — Kiểm tra 8/8 launcher và xác minh 5 mục bằng SHA-256, gồm MDX và YAMNet. Doctor phân biệt 3 snapshot VieNeu-TTS hiện có nhưng chưa có hash chuẩn. Cần bổ sung suy luận mẫu để xác nhận khả năng chạy.
- **Manager** — Cơ chế giới hạn lịch sử ưu tiên loại tác vụ đã kết thúc, giữ tác vụ đang chạy. Có API hủy và hỗ trợ dừng tiến trình gắn với tác vụ. Hàng đợi vẫn nằm trong RAM.
- **Tài liệu** — README đã đủ 13 crate. Bản ghi GPU giữ lịch sử và bổ sung tiến độ mới. Còn một lỗi dữ liệu cần sửa.

## 3. Bốn việc nên giao tiếp cho Antigravity

### 1 · Cao — Cài lại từ Git còn thiếu bước cung cấp runtime AI

[.gitignore](.gitignore) loại `shared/ort_dml/` và `shared/tts_deps/`. Git không theo dõi nội dung hai thư mục. [setup_env.ps1](setup_env.ps1#L98) chỉ in thông tin hai gói ở cuối script. [runtime_packs.json](runtime_packs.json) mô tả vị trí nhưng chưa có bước khôi phục hai thư mục trong hướng dẫn cài mới. Doctor kiểm tra trực tiếp các thư mục này. Kết quả 16/16 dựa trên máy đã có sẵn chúng.

**Đề xuất** — Cung cấp gói phụ thuộc có phiên bản, nguồn lấy và hash hoặc script cài lại từng gói. Nếu gói được phân phối riêng, ghi rõ cách nhận và đặt đúng vị trí trong README.

**Nghiệm thu** — Trên Windows sạch, lấy đúng commit, làm theo README, không mượn thư mục từ máy phát triển. Chạy Doctor, tách giọng, phân loại và tạo một câu TTS. Ghi lại model và backend thực dùng. Đây là đánh giá qua mã và danh sách tệp Git, chưa phải kết quả thử trên máy sạch.

### 2 · Cao — Giao diện chưa xử lý trạng thái đã hủy

[server.py](manager/media_manager/server.py#L290) đã hỗ trợ hủy. [app.js](manager/media_manager/ui/app.js#L129) thiếu nhãn cho `cancelled`. Dòng 141 chỉ dừng bộ hẹn giờ khi nhận `done` hoặc `error`. Dòng 161 đặt chu kỳ 700 ms. Nếu API trả về `cancelled` và tác vụ vẫn được chọn, giao diện có thể tiếp tục hỏi trạng thái. Chưa thấy nút gọi API hủy trong mã giao diện.

**Nghiệm thu** — Thử hủy một tác vụ đang chờ và một tác vụ đang chạy từ giao diện. Hiện “Đã hủy”, ngừng truy vấn, không báo hoàn tất, không để tiến trình liên quan chạy ngầm. Kiểm tra cả việc chuyển sang tác vụ khác. Phát hiện này dựa trên đọc mã, chưa thao tác GUI.

### 3 · Vừa — CaptionVideo có thể báo thành công dù callback báo lỗi

**Đã tái hiện** tại [media.py](apps/nZ_CaptionVideo/nzcap/media.py#L121). Dùng FFmpeg tạo 0,2 giây im lặng, truyền duration bằng 1 giây và callback ném ValueError khi tiến độ dưới 100%. Quan sát được tiến độ 0,2 rồi 1,0 và hàm trả về thành công. Khối bắt ValueError bao trùm cả chuyển đổi số và gọi callback. [Test hiện tại](apps/nZ_CaptionVideo/tests/test_media.py#L63) dùng RuntimeError nên chưa phát hiện ca này.

**Nghiệm thu** — Chỉ bắt ValueError khi đọc giá trị thời gian. Gọi callback ngoài khối đó. Thêm test cho ValueError phát ra từ callback, kiểm tra ngoại lệ đến được bên gọi, tiến trình đóng và không báo 100% sau lỗi. Dòng tiến độ sai định dạng vẫn được bỏ qua an toàn.

### 4 · Vừa — Trạng thái GPU không thuộc danh sách hợp lệ của nZ SQL

Đã đối chiếu 5 mục tiêu với [luat.json](kho_nZ_SQL/luat.json#L33). Chỉ [chặng 4](kho_nZ_SQL/du-lieu/muc_tieu/chang-4-v2-gpu-mo-rong.md#L3) sai giá trị. Trường trạng thái chứa cả ghi chú về V2.1/V2.2 và RTX 4060, trong khi luật chỉ nhận mới, đang làm, xong hoặc hủy.

**Nghiệm thu** — Đặt trường thành `trang_thai: đang làm`, chuyển ghi chú vào nội dung. Kiểm tra đủ 5/5 mục hợp lệ. Tách kết quả đã đo trên RTX 5060 khỏi mục tiêu chờ thử RTX 4060.

## 4. Sau khi xử lý bốn mục trên

Giữ các việc chưa nghiệm thu từ vòng 1 gồm dựng phim 30–60 phút để đo RAM, VRAM và lệch tiếng, lưu và khôi phục hàng đợi sau khi khởi động lại, đánh giá nhận dạng tiếng Việt trên bộ mẫu có bản chép chuẩn và chạy một dự án hoàn chỉnh từ đầu vào tới MP4. Chưa chạy lại benchmark GPU hoặc đo ASR ở vòng này.
