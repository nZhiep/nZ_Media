# nZ Media (NZM) — Đánh giá hệ thống và bàn giao phát triển

**Gửi Antigravity · 28/12/2026 · Windows x64 · NZM 0.1.0**

**Khuyến nghị cho đợt phát triển kế tiếp** — Giữ kiến trúc Rust, Python và JSON/CLI. Ưu tiên tạo mốc mã nguồn có thể khôi phục, xử lý hai lỗi kiểm thử TranslateVideo và đồng bộ tài liệu. Sau đó, kiểm tra một quy trình sản xuất hoàn chỉnh trước khi mở rộng tính năng.

**Kết quả tại lần đánh giá** — 674 bài kiểm thử đạt, 2 lỗi, 1 bỏ qua. Media Doctor đạt 15/15. GPU RTX 5060 đã dựng và mã hóa MP4 thành công. Điểm tổng thể **8,3/10** là nhận định kỹ thuật cho mục tiêu sản xuất nội dung cá nhân trên Windows, không phải tỷ lệ sẵn sàng phát hành.

Mọi đường dẫn trong báo cáo tính từ thư mục gốc nZ_Media. Các mục P0–P3 là đề xuất để chủ dự án và Antigravity sắp xếp công việc. Báo cáo không thay đổi chỉ đạo đang có của chủ dự án.

## 1. Kiến trúc và điểm mạnh cần giữ

| Thành phần | Giá trị hiện có | Điều cần bảo vệ khi sửa |
|---|---|---|
| Lõi Rust | 13 crate chia theo chức năng. Riêng timeline có 81 test, audio có 51 test. | Giữ kết quả dựng ổn định khi thay backend hoặc tối ưu bộ nhớ. |
| JSON và CLI | Recipe, timeline, schema, check, dry-run, preview, run, film và batch hỗ trợ tự động hóa. | Giữ tương thích dự án cũ, mã thoát, JSON đầu ra và thông báo lỗi. |
| GPU Windows | D3D11, Media Foundation và NVIDIA H.264 Encoder MFT đã hoạt động trên máy thử. | Duy trì đường CPU dự phòng. Khi ép GPU, báo rõ nếu không dùng được. |
| AI cục bộ | whisper.cpp, Silero VAD, ONNX/DirectML, OCR WinRT, TTS và VisionAI phục vụ nhiều ứng dụng. | Ghi rõ model và thiết bị thực dùng, vị trí dữ liệu, lý do chuyển backend. |
| Manager | Quản lý 5 ứng dụng, dịch vụ VisionAI, model, môi trường Python và Doctor tại một nơi. | Đảm bảo mở từ Manager và từ CLI cho cùng cấu hình. |
| Hoạt hình 2D | Rig, khẩu hình, lời thoại, timeline và dựng theo lô có thể tái sử dụng qua nhiều tập. | Giữ các dự án mẫu làm dữ liệu kiểm thử hồi quy. |

**Bản đồ mã nguồn**

- Dữ liệu, âm thanh, ảnh, chữ và hiệu ứng nằm trong `crates/nz_core`, `nz_audio`, `nz_image`, `nz_text`, `nz_effects`.
- Đọc ghi video, GPU và quét chữ nằm trong `nz_videoio_mf`, `nz_gpu_d3d11`, `nz_scan`.
- Hoạt hình, mô tả công việc, dựng phim, AI và dòng lệnh nằm trong `nz_animation`, `nz_recipe`, `nz_timeline`, `nz_ai`, `nz_cli`.
- Giao diện và nghiệp vụ nằm trong `apps/` và `manager/media_manager/`. Công cụ phụ trợ nằm trong `tools/`, `shared/` và `shared_code/`.

Tệp thực thi khoảng 5,48 MiB. Dung lượng triển khai còn gồm Python, thư viện phụ trợ, runtime và model. Nên công bố riêng dung lượng bộ cài tối thiểu và từng gói AI.

## 2. Điểm theo từng mảng

| Mảng | Điểm / 10 | Nhận xét |
|---|---:|---|
| Kiến trúc | 9 | Phân vai tốt giữa lõi xử lý, ứng dụng và giao diện tự động hóa. |
| Lõi Rust | 9 | Bộ test rộng, có thể dùng chung cho nhiều ứng dụng. |
| GPU và video | 9 | Tốc độ tốt trên mẫu ngắn. Cần kiểm tra tải dài và cảnh nhiều lớp. |
| Âm thanh | 8,5 | Nhiều phép xử lý có kiểm thử. Chưa đo đỉnh RAM khi xử lý phim dài. |
| Hoạt hình 2D | 8 | Có thành phần để tự động hóa. Chưa nghiệm thu chất lượng cả tập. |
| AI không CUDA | 8,5 | Nhiều lựa chọn chạy cục bộ. Cần kiểm tra từng model bằng suy luận thực. |
| Nhận dạng tiếng Việt | 7 | Nhanh trên mẫu thử, còn nhầm tên riêng và từ ngắn. |
| Hệ sinh thái ứng dụng | 8 | Đã có cơ chế bàn giao dữ liệu. Một số mã dùng chung bị sao chép. |
| Media Manager | 8 | Tiện quản lý. Doctor chưa phát hiện một số lỗi tích hợp. |
| Bảo trì | 7 | Thiếu mốc Git tại thư mục gốc và có tài liệu lỗi thời. |
| Kiểm thử | 8,5 | Nhiều bài tự động. Còn thiếu bằng chứng về quy trình dài xuyên ứng dụng. |
| Đóng gói | 7,5 | Đã có môi trường riêng. Chưa xác nhận trên Windows sạch. |

## 3. Kết quả kiểm tra và giới hạn

### Kiểm thử tự động

| Bộ kiểm thử | Đạt | Lỗi | Bỏ qua | Trọng tâm phát triển |
|---|---:|---:|---:|---|
| Rust workspace | 320 | 0 | 1 | Bài bỏ qua đo thời gian GPU tại `nz_gpu_d3d11/src/kernels/overlay.rs`. |
| CaptionVideo | 46 | 0 | 0 | Đóng luồng FFmpeg, đánh dấu câu nhận dạng kém tin cậy. |
| ComicVideoEditor | 22 | 0 | 0 | Kiểm thử một chương từ ảnh đến giọng đọc và video. |
| TranslateVideo | 242 | 2 | 0 | Xử lý hai tham chiếu API cũ ở mục 4. |
| VN TTS | 26 | 0 | 0 | Chuẩn hóa giọng nhân vật và kiểm thử theo lô. |
| VideoDownloader | 12 | 0 | 0 | Giữ thay đổi của nguồn tải tách khỏi lõi media. |
| Manager | 6 | 0 | 0 | Kiểm thử lỗi môi trường, tác vụ đồng thời và khởi động lại. |
| **Tổng** | **674** | **2** | **1** | **677 bài được ghi nhận** |

Đây là các bộ Cargo và unittest đã chạy. Một số bài dùng mô phỏng. Chưa kiểm tra thủ công mọi giao diện, dịch vụ tải trực tuyến, toàn bộ model, các script riêng trong `tools/` hay mọi tổ hợp backend.

### GPU và xuất video

RTX 5060, 7.895 MiB VRAM theo GPU Info. Khi xuất MP4, NZM báo dùng NVIDIA H.264 Encoder MFT.

| Kịch bản | Dựng hình | Dựng, mã hóa và ghi MP4 | Số khung tương ứng |
|---|---:|---:|---:|
| 1080 × 1920, ảnh | 324,9 fps | 321,2 fps | 60 / 60 |
| 1080 × 1920, clip | 282,5 fps | 363,6 fps | 60 / 78 |
| 3840 × 2160, ảnh, mục tiêu 60 fps | 100,5 fps | 149,5 fps | 60 / 120 |

Hai cột đo ở các lượt riêng. Số khung khác nhau nên không dùng tỷ lệ giữa hai cột để kết luận về chi phí mã hóa. Các mẫu ngắn chưa dự báo được thời gian xuất phim dài. GPU Info trả danh sách bộ giải mã H.264 phần cứng trống, vì vậy chỉ xác nhận tăng tốc dựng và mã hóa trong các bài trên.

### AI và hoạt hình

Doctor đạt 15/15. Kiểm tra SHA-256 thành công với `whisper-runtime`, `silero-vad` và `small-q5`. OCR WinRT báo có `en-US` và `zh-Hans-CN`. Các biến thể Whisper khác chưa được cài trong lần đo.

Nhận dạng `examples/bong/mix-a9.wav` dài 10,4 giây bằng CPU, small-q5, tiếng Việt, không trúng cache, mất 2,131 giây. Đối chiếu với `examples/bong/voices-a9.json` cho thấy một số sai khác.

| Lời trong kịch bản | Kết quả nhận dạng |
|---|---|
| Xin chào bạn Gấu | Xin chào bạn cấu |
| Chào thỏ Bông | Chào thỏa bông |
| Gật đầu nào | Vật đầu nào |
| Giỏi quá | Dòi quá |

Một mẫu chưa đại diện cho tiếng Việt nói chung. Cần nghe lại âm thanh và xác nhận bản chép chuẩn trước khi tính tỷ lệ lỗi từ. Với dự án đã có lời thoại, nên thử căn thời gian theo lời gốc. Với âm thanh mới, thử từ điển tên riêng và so sánh small-q5 với large-v3-turbo-q5 trên cùng bộ mẫu.

Lệnh check xác nhận `examples/bong/story-a7-1.json` hợp lệ, 2 cảnh, 10,4 giây, 0 cảnh báo. Chất lượng khẩu hình, chuyển cảnh và đồng bộ tiếng vẫn cần xem trên phim đã xuất.

## 4. Việc cần xử lý và tiêu chí nghiệm thu

### P0 — Tạo mốc ổn định

**P0.1 · Bảo vệ mã nguồn.** Khi kiểm tra, Git không nhận diện thư mục dự án là repository. Xác định nơi lưu lịch sử hiện có trước khi khởi tạo kho riêng. Rà soát `.gitignore`, loại thông tin bí mật, dữ liệu cá nhân, cache, model lớn, môi trường Python và sản phẩm build. Giữ fixture cần thiết hoặc hướng dẫn cách lấy lại.

**Đạt khi** có mốc phiên bản truy xuất được, có thể khôi phục vào thư mục khác và chạy lại các bộ test với phụ thuộc đã ghi rõ.

**P0.2 · Sửa hai lỗi TranslateVideo.** Hai lỗi đều là AttributeError khi test truy cập tên không còn tồn tại. Chưa có bằng chứng hai chức năng tương ứng hỏng khi người dùng chạy app.

| Vị trí trong apps/nZ_TranslateVideo/ | Phát hiện | Hướng kiểm tra |
|---|---|---|
| `tests/test_build_modes.py:82` | Mock `nztv.verify.verify_and_fix` thất bại. | Đọc `nztv/pipeline.py`, hàm `step_render`. Xác nhận hành vi khi `verify=True` và `with_covers=False`. Kiểm tra tham số truyền cho renderer và kết quả khi tắt vùng che. |
| `tests/test_logic.py:471` | `nztv.env._common_locations()` không tồn tại. | Đọc `nztv/env.py`, hàm `system_roots()`. Kiểm thử thứ tự ưu tiên, loại trùng và xử lý thư mục thiếu theo quy ước hiện hành. |

**Đạt khi** hai tình huống có kiểm thử hành vi thực, toàn bộ TranslateVideo chạy không lỗi và không tăng số test bỏ qua. Tránh xóa test hoặc thêm hàm rỗng chỉ để vượt kiểm thử.

**P0.3 · Đồng bộ tài liệu.** `kho_nZ_SQL/du-lieu/muc_tieu/chang-4-v2-gpu-mo-rong.md` vẫn ghi GPU chưa bắt đầu ngày 17/12/2026. README thiếu `nz_scan`. Đối chiếu với `ROADMAP_V2.md`, các bản ghi công việc và mã đang chạy.

**Đạt khi** tài liệu liệt kê đủ 13 crate, phân biệt phần GPU đã đo, phần chưa nghiệm thu và chỉ đạo tạm dừng trước đây. Giữ lịch sử quyết định của chủ dự án.

### P1 — Tăng độ tin cậy vận hành

| Vấn đề và bằng chứng | Đề xuất | Tiêu chí nghiệm thu |
|---|---|---|
| Doctor tại `manager/media_manager/runtime.py` chấp nhận từ 2 launcher. `ai_hub.py` nhận diện một số model ONNX qua file và TTS qua thư mục, dung lượng. | Tách kiểm tra nhanh, chạy chức năng mẫu và kiểm tra toàn quy trình. Hiển thị riêng tình trạng đã cài, đã xác minh và đã chạy thành công. | Thử trên bản sao với launcher thiếu hoặc model mẫu hỏng. Doctor chỉ đúng mục lỗi. Model tùy chọn chưa cài được ghi rõ. |
| CaptionVideo phát `ResourceWarning` khi dùng FFmpeg. Xem `apps/nZ_CaptionVideo/nzcap/media.py:108`. | Quản lý vòng đời tiến trình và stdout ở cả nhánh thành công, hủy và lỗi callback. | Lặp lại ba tình huống, không còn cảnh báo luồng chưa đóng hay tiến trình con bỏ lại. |
| Ba bản mã bàn giao dữ liệu có SHA-256 giống nhau tại `apps/nZ_CaptionVideo/nzcap/handoff.py`, `apps/nZ_ComicVideoEditor/nzcomic/handoff.py`, `apps/nZ_vi_tts/nz_handoff.py`. | Tách phần chung vào SDK Python. Giữ lớp tương thích cho cách gọi cũ trong khi chuyển từng app. | Cả ba app đọc được JSON bàn giao cũ và mới, kể cả đường dẫn có dấu và khoảng trắng. |
| Launcher và môi trường Python có thay đổi trong lúc đánh giá. Lần kiểm tra cuối thấy launcher ưu tiên môi trường nội bộ. | Thử trên Windows sạch, đường dẫn khác, không có nZ_System hay cache AI cũ. Ghi rõ bước cần mạng khi cài đặt. | Từ Manager và CLI mở được 5 ứng dụng, chạy tác vụ mẫu offline sau khi chuẩn bị model, báo rõ phụ thuộc thiếu. |
| Chưa có số liệu phim dài. | Dựng bài 30–60 phút có clip, ảnh, chữ, chuyển cảnh, nhiều lớp tiếng. Theo dõi RAM, VRAM, thời gian, lỗi và đồng bộ. | MP4 đọc lại được đến cuối. Báo cáo số khung, lệch âm hình đầu/giữa/cuối, bộ nhớ đỉnh và biến động qua các lần chạy. |

### P2 — Sản xuất hàng loạt

1. **Hàng đợi công việc.** `manager/media_manager/jobs.py` lưu trong RAM, loại mục cũ nhất khi vượt 60 mục. Thử giữ một tác vụ dài trong khi gửi hơn 60 tác vụ khác. Bảo đảm tác vụ đang chạy vẫn theo dõi được. Lưu trạng thái để khởi động lại, hủy và thử lại an toàn.
2. **Dự án dùng chung.** Thống nhất mã dự án, phiên bản JSON, đường dẫn tài sản, đơn vị thời gian, ngôn ngữ, giọng và phụ đề. Nghiệm thu bằng một dự án chuyển qua nhận dạng, sửa phụ đề, tạo giọng, dựng và đọc lại MP4 mà không nhập lại dữ liệu.
3. **Chất lượng tiếng Việt.** Dùng bộ mẫu có tên riêng, giọng vùng miền, nhạc nền và hội thoại. So sánh lỗi từ, lỗi tên riêng, thời gian, RAM và VRAM. Chỉ đổi model mặc định khi có kết quả so sánh.

### P3 — Mở rộng tự động hóa và Animation Studio

Ưu tiên một tập mẫu hoàn chỉnh từ kịch bản, phân cảnh, chọn nhân vật, TTS, khẩu hình, preview đến MP4. Dùng schema và CLI sẵn có để AI kiểm tra trước khi dựng. Lưu lại phiên bản tài sản và tham số để dựng lại từng cảnh. Nghiệm thu bằng việc sửa một câu thoại, dựng lại cảnh liên quan và xác nhận các cảnh khác giữ nguyên.

## 5. Lệnh tái kiểm tra

Chạy PowerShell từ gốc dự án với Rust, phụ thuộc Cargo đã có sẵn và Python trong `.venv`. Dùng thư mục làm việc riêng nếu đang có tác vụ sản xuất vì test và benchmark có thể tạo cache hoặc file tạm.

```powershell
cargo test --workspace --locked --offline
.\bin\nzm-sys.bat doctor
.\dist\nzm.exe gpu-info --json
.\dist\nzm.exe ocr-info
.\dist\nzm.exe models verify
.\dist\nzm.exe check examples/bong/story-a7-1.json
.\dist\nzm.exe transcribe examples/bong/mix-a9.wav --lang vi --json
.\dist\nzm.exe bench video --backend gpu --scenario 1080x1920-anh --frames 90 --encode
.\dist\nzm.exe bench video --backend gpu --scenario 1080x1920-clip --frames 60 --encode
.\dist\nzm.exe bench video --backend gpu --scenario 3840x2160@60-anh --frames 60 --encode
```

Khi so tốc độ nhận dạng, kiểm tra `cache_hit`. Với `models verify`, đọc trạng thái từng mục để phân biệt biến thể khác, model tùy chọn thiếu và lỗi toàn vẹn.

```powershell
$env:PYTHONUTF8 = '1'
$env:QT_QPA_PLATFORM = 'offscreen'
$python = (Resolve-Path .venv/Scripts/python.exe).Path
$suites = @(Get-ChildItem apps -Directory) + @(Get-Item manager)
$failed = @()
foreach ($suite in $suites) {
    Write-Host $suite.Name
    Push-Location $suite.FullName
    try {
        & $python -m unittest discover -s tests
        if ($LASTEXITCODE -ne 0) { $failed += $suite.Name }
    } finally {
        Pop-Location
    }
}
if ($failed.Count) { throw ('Bộ test lỗi — ' + ($failed -join ', ')) }
```

Tại lúc đóng gói báo cáo, `dist/nzm.exe` và `target/release/nzm.exe` có cùng SHA-256 là `4A36A13523242191EE9732181008F84B3B910F01CE79A1F7608CB4A04318B529`. Hai file trùng nhau chưa chứng minh chúng được build từ mã nguồn mới nhất. Khi nghiệm thu phiên bản mới, ghi lại mã phiên bản nguồn và hash của binary đã chạy.

**Kết quả đề nghị Antigravity bàn giao sau mỗi đợt** — Liệt kê file thay đổi, hành vi trước và sau, lệnh đã chạy, số bài đạt/lỗi/bỏ qua, dữ liệu đo được, phần chưa xác minh và cách quay lại mốc ổn định. Cập nhật trạng thái nZ SQL tương ứng để lần phát triển tiếp theo có thể bắt đầu từ bằng chứng mới nhất.
