# nZ_Media • Lộ trình cập nhật hoạt hình 2D

**Bản đề xuất 0.2 ngày 28/12/2026 · Đã có bản thử A0–A9 trong mã nguồn. A5 chờ duyệt ẩn tên.** Các mã A0–A9 dưới đây dùng để theo dõi công việc, không thay số phiên bản của NZM. [Thiết kế và mẫu dữ liệu](ANIMATION_DESIGN.md)

## Phạm vi đã chốt

Hoạt hình trong NZM dừng ở A9. A1–A8 gồm dựng hình, khẩu hình và ghép cảnh. A9 là tiện ích giọng tùy chọn. Việc dựng timeline bằng Rust phải chạy được khi thiếu tiện ích này. Các tính năng biên kịch, suy luận và ghi nhớ nằm ở [nZ Animation Studio](../../projects/nZ_AnimationStudio/README.md), có cách đóng gói và kho dữ liệu riêng.

## Việc bảo trì tiếp theo

- [ ] Đo số lần dùng lại bộ đệm với khớp chuyển động liên tục trước khi sửa khóa tọa độ. So hình, vị trí tiếp đất và thời gian với cùng cảnh.
- [ ] Kiểm tra chế độ khẩu hình trong `dialogue.rs` và chỉ số nhân vật ngoài phạm vi.
- [ ] Thử trường hợp tràn thời gian trong `join.rs` trước khi ghi đầu ra.
- [ ] Hoàn thành đánh giá ẩn tên A5. Chỉ so tốc độ khi cùng phân cảnh, đầu vào và cấu hình mã hóa.

## Đích phát hành

| Mốc | Người dựng làm được gì? | Điều kiện |
|---|---|---|
| Bản thử A0–A1 | Xem thỏ Bông bước vào cảnh, đứng lại và chớp mắt | Hình học và thứ tự lớp ổn định khi xem trước |
| Bản dùng thử A2–A3 | Thay tệp giọng để thỏ tự nói, xuất MP4 có phụ đề bằng CPU hoặc GPU | Đạt kiểm thử đồng bộ, tương thích và hiệu năng |
| Bản kể chuyện A4–A5 | Ghép từng câu TTS, hội thoại, chuyển cảnh và khẩu hình tiếng Việt | Hai nhân vật nói đúng lượt, mốc thoại chỉnh được |
| Bản mở rộng A6–A7 | Dùng chung động tác và dựng hàng loạt | Kiểm chứng lợi ích khi dùng lại tài nguyên |

**Thứ tự đề xuất** là A0 → A1 → A2 → A3 → A4. Sau đó ưu tiên A5 nếu thoại chưa tự nhiên. A6 chỉ cần khi bộ tư thế không đáp ứng được động tác. A7 có thể bắt đầu sau A4 mà không cần chờ hệ xương.

So với bản 0.1, hội thoại chuyển từ A6 lên A4, hệ xương từ A4 sang A6, dựng hàng loạt tách thành A7. Xem [bộ mẫu Bông](examples/bong/README.md) để chạy thử. Ô chưa đánh dấu còn cần triển khai hoặc nghiệm thu.

## Kết quả thử A0–A1 ngày 28/12/2026

- CLI, timeline và chuyển động đã qua 76 bài thử (18 + 48 + 10). Hai mươi mốc tua ngược cho cùng khung với phát tuần tự. Đã kiểm tra lật ảnh, độ mờ, phụ đề, chuyển cảnh, lớp logo, chớp mắt và nhánh từ chối GPU ở 720p và 1080p.
- Mẫu Bông dùng 8 tư thế bước chân, đi 640 px trong 4 giây. Bản A1 xuất 240 khung H.264, AAC 48 kHz. Giọng bắt đầu ở khoảng giây 4,60. Đã kiểm tra lại hình và tiếng bằng giải mã MP4.
- Số đo một lượt CPU trên cùng máy, không phải cam kết tốc độ. Nền 3,45 giây, ảnh phủ A0 3,55 giây, nhân vật A1 4,18 giây. Hai phép đo đầu dùng bản dist cũ, phép đo cuối dùng bản release A1. Chưa đo hiệu năng GPU cho nhân vật.
- Bản thử không thay thế bản phân phối. Cần duyệt độ tự nhiên của dáng đi và phát triển tiếp A2. Chưa có phép khóa chân trụ. Chưa đánh dấu hoàn tất các mục có phần kiểm thử còn thiếu.

## Danh sách triển khai

### A0 · Chuẩn bị cảnh chuẩn và đo phiên bản gốc

- [ ] Định nghĩa schema theo từng mốc phát hành. Chuẩn bị dữ liệu kiểm thử cho hướng, tỉ lệ, độ mờ, biểu cảm, chu kỳ, cảnh và clip giọng. Từ chối rõ trường chưa hỗ trợ.
- [x] Chuẩn bị bộ ảnh thỏ Bông theo [quy ước bộ ảnh](ANIMATION_DESIGN.md#quy-ước-bộ-ảnh-thử-nghiệm), một nền 1920 × 1080, giọng sạch 8 giây và một câu phụ đề. Ghi nguồn và quyền sử dụng tài nguyên.
- [x] Thử `overlays.path` với một ảnh, thay phiên hai ảnh mắt ở giây 4,2. Dùng `nzm check`, `preview` và `run` trên cùng timeline. Ghi phiên bản tệp thực thi và cấu hình máy.
- [x] Lưu khung chuẩn tại giây 0, 2, 4, 4,2 và 7,5. Tạo thêm cảnh chỉ có nền để đo chi phí ghép lớp.

**Đạt khi** góc trái thân tại giây 0, 2 và 4 lần lượt là (160,430), (480,430) và (800,430). Mắt nhắm ở giây 4,2. Tệp MP4 phát đủ cảnh và âm thanh. Đây là thử dịch ảnh, chưa đánh giá dáng đi.

### A1 · Hướng nhìn, động tác, biểu cảm và kiểm tra bộ ảnh

Phụ thuộc A0. Phạm vi dự kiến gồm `crates/nz_animation`, bộ đọc timeline, `render.rs`, kiểm tra tệp và tài liệu CLI.

- [x] Nhận dữ liệu nhân vật phiên bản 1, kiểm tra đường dẫn, mốc, ảnh và ID. Tách phần đọc dữ liệu khỏi phần tính tư thế. Giai đoạn này báo lỗi nếu yêu cầu nhép miệng chưa hỗ trợ.
- [x] Dựng CPU cho tư thế thân, điểm neo mặt, mắt và miệng khép. Hỗ trợ `walk`, `idle`, chớp tự động và chớp theo mốc. Thử thêm nhịp thở theo `cycle_s`, biểu cảm vui và chuyển hướng giữa đường.
- [x] Hỗ trợ `facing`, `scale`, `opacity`, `fade_in`, `fade_out` và `expressions`. Kiểm tra ảnh bất đối xứng khi lật, hai tỉ lệ 0,5 và 2, che khuất giữa thân và mắt khi cả nhóm mờ.
- [x] Thêm `preview --debug-rig`. Hiện neo chân, tâm mặt, khung bao và trạng thái từng kênh trên PNG. Xác nhận tắt cờ không để lại dấu kiểm tra.
- [x] A1–A2 ép CPU khi `auto` gặp nhân vật ở cả khâu chọn writer lẫn nguồn. Ép GPU báo lỗi trước khi tạo MP4. Thử ở 720p và 1080p trên máy có GPU, giữ nguyên lựa chọn backend với phim thường.
- [ ] Kiểm thử tua ngược, gọi lặp một khung và đổi seed. Thử tình huống có phụ đề, chuyển nền và lớp logo cùng lúc.

**Đạt khi** thỏ đi 640 px qua 5 chu kỳ, dừng đúng giây 4. Mắt và miệng bám theo điểm mặt khi đầu nhún. Xem trước ngẫu nhiên 20 khung và dựng liên tục cho cùng danh sách ảnh và tọa độ. Xem ở tốc độ thường và 0,25× để phát hiện trượt chân, hở khớp hay nhảy hình.

### A2 · Nhép miệng theo giọng

Phụ thuộc A1. Trọng tâm ở bước đọc giọng trong `nz_timeline/src/lib.rs`, bộ tính khẩu hình mới và các bài thử `jump.rs`.

- [x] Chuẩn bị `Arc<PreparedAnimation>` trước cắt lặng. Đếm lượt đọc giọng trong run, dry-run và preview. Mỗi lệnh cần phân tích chỉ đọc một lần. Khi tái tạo nguồn CPU, dùng lại lịch cũ.
- [x] Đối chiếu RMS, ngưỡng động và ngưỡng động kèm lọc thử 300–2500 Hz trên cùng giọng trước/sau hậu kỳ. Đếm lần mở trong im lặng, âm nhỏ bị bỏ và khoảng mở liên tục sai theo nhãn người duyệt.
- [x] Tạo lịch khép, hé, mở từ giọng gốc. Dùng chung lịch cho xem trước và xuất. Đặt mặc định miệng khép ngoài khoảng thoại.
- [x] Thử giọng nhỏ, giọng lớn, khoảng lặng, âm thanh chỉ ở một kênh, im hoàn toàn, nhiễu nền và tệp ngắn hơn cảnh. Cảnh báo khi khoảng thoại vượt độ dài giọng.
- [x] Tạo tín hiệu thử có đoạn bật và tắt đã biết, thử ở 24, 29,97 và 30 fps. Bật cắt lặng giữa hai câu và so mốc trước/sau cắt.

**Đạt khi** im hoàn toàn không mở miệng. Với tín hiệu thử, sai lệch mở/khép tối đa 80 ms so với mốc đã gán sau cắt. Trên cùng thời điểm đầu ra, xem trước và dựng liên tục chọn cùng khẩu hình. Nghe lại tối thiểu 10 câu tiếng Việt, đánh dấu từng chỗ rung miệng hoặc mở sai lúc nghỉ. Chưa dùng kết quả này để tuyên bố nhận diện âm vị.

#### Kết quả kiểm thử A2

- [Phim mẫu và hướng dẫn](examples/bong/A2.md) dùng chế độ adaptive. Bộ kiểm thử có 93 bài qua trên ba crate gồm nz_animation (21), nz_timeline (54) và nz_cli (18).
- Hai xung giọng thử, mỗi xung dài một giây. So bốn cạnh bật/tắt trước và sau khi cắt lặng ở 24, 29,97 và 30 fps. Sai số lớn nhất lần lượt là 41,7 ms, 37,9 ms và 33,4 ms. Khi bật cắt lặng, sai số lớn nhất của cả ba tốc độ là 34,5 ms. Xem trước cho cùng điểm ảnh với khung dựng liên tục tại các mốc đã thử. Mô phỏng mất thiết bị dùng lại lịch đúng với nguồn CPU.
- Nghe 10 câu Piper của một giọng tiếng Việt và kiểm tra lịch theo từng khoảng câu. So cùng tệp trước và sau audio_voice_polish với trim_silence tắt. Cả ba chế độ đều mở miệng ở 10/10 câu, không mở trong các khoảng nghỉ giữa câu đã trừ 60 ms mỗi biên. Lịch được lấy mẫu mỗi 10 ms. Kết quả chưa đánh giá độ chính xác từng âm tiết.
- Khoảng mở tối đa của energy là 800 ms trên cả hai tệp. Adaptive trước hiệu chỉnh giữ mở 780 ms ở giọng gốc và 790 ms sau xử lý. Sau hiệu chỉnh, adaptive và filtered cùng đạt 450 ms. Đây là số đo trên bộ thử cụ thể. Không áp trần thời gian mở cho lời nói dài.

### A3 · GPU, tương thích và phát hành dùng thử

Phụ thuộc A2. Phạm vi gồm `gpu.rs`, `backend.rs`, `bench.rs`, lớp gọi CLI, tài liệu và đóng gói.

- [x] Dùng chung danh sách lớp với CPU. Nạp mỗi ảnh dùng lại lên D3D11, tránh tải toàn khung qua lại. Đo cả `cpu`, `gpu` và `auto`.
- [x] So ảnh alpha ở nền trắng, đen và màu bão hòa. Thử viền tóc, tai, hai mức thu phóng và nhóm mờ. Đo thời gian sao chép vùng nền từng lớp. Chỉ thêm shader chuyên dụng sau khi xác định điểm nghẽn.
- [x] Mô phỏng mất thiết bị. Kiểm tra lịch miệng không đổi khi tạo lại nguồn và thông báo dựng lại nếu writer mất thiết bị.
- [x] Chạy bộ thử cũ, kiểm tra timeline không có `animation`, lỗi tài nguyên, driver không hỗ trợ và việc chạy lại bằng CPU. Kiểm tra cả bản phát hành đóng gói.
- [x] Cập nhật `GUIDE.md`, `CONTRACT.md`, ví dụ chạy được kèm tài nguyên, danh sách giới hạn và hướng dẫn quay về bản cũ. Lưu bản NZM trước cập nhật và timeline gốc riêng.

**Đạt khi** CPU và GPU chọn cùng tư thế, cùng vị trí, cùng mốc miệng. Đối chiếu PNG trước mã hóa, kiểm tra riêng viền bán trong suốt. Phim 60 giây lệch âm hình ở cuối không quá một khung so với mốc thử. Không có lỗi mới trong các timeline cũ. Nếu chưa đạt tốc độ mục tiêu bên dưới, công bố số thực và điểm nghẽn trước khi mở rộng.

#### Kết quả kiểm thử A3 ngày 28/12/2026

- [Chạy và khôi phục bản thử](examples/bong/A3.md). Đã giữ bản A2 cùng timeline gốc riêng. Bản thử không thay thế NZM trong hệ thống. Tài nguyên và lời thoại của phim 8 giây giữ nguyên như A2.
- Bảy cặp PNG 1920 × 1080 trước mã hóa tại 0, 1,5, 2,2, 2,6, 4,2, 5,9 và 7,5 giây khớp từng điểm ảnh. Bộ thử bổ sung gồm viền bán trong suốt trên nhiều màu nền, lật hình, đổi cỡ, làm mờ, thứ tự lớp và tua ngược. Thử một tư thế ở sáu vị trí và mức mờ chỉ cần một lần nạp. Mất thiết bị được mô phỏng riêng cho nguồn và thông báo lỗi bộ ghi.
- Cảnh thử 1.800 khung 1920 × 1080 ở 30 fps, giọng và phụ đề lặp, một nhân vật đi qua lại. Đo từ lúc gọi lệnh đến khi ghi xong trên i5-10400 và Radeon RX 580. Bỏ lượt làm nóng, ba lượt CPU là 24,736 / 24,082 / 25,170 giây, GPU là 18,232 / 17,618 / 18,002 giây, tự động là 17,813 / 17,711 / 17,614 giây. Trung vị tương ứng **24,736 / 18,002 / 17,711 giây**. Tự động chọn GPU. Mốc hình và tiếng ở giây 59,800 lệch khoảng 0,063 ms khi giải mã cả ba bản lượt cuối. Chưa đo thời gian làm tài nguyên hoặc chi phí sản xuất.
- Cảnh dọc chuẩn giới hạn ở 60 khung dù yêu cầu 120. Trung vị thời gian dựng và ghi MP4 trong lệnh bench là 1,297 giây CPU và 0,708 giây GPU. Báo cáo trả tên `H264 Encoder MFT` ở GPU, không trả tên ở CPU. Số liệu từng lượt và cảnh 60 giây có trong ZIP.
- 268 bài kiểm thử tự động đã qua. Phép đo D3D11 chạy riêng trên vùng 454 × 682 cho trung vị 14,94 µs khi sao chép nền, 37,92 µs khi ghép cả lớp gồm sao chép, 528,16 µs khi nạp ảnh. Vì vậy ưu tiên dùng lại ảnh đã nạp.
- Kiểm tra gói giải nén mới với cả bảy timeline, đối chiếu PNG, ép adapter không tồn tại, dựng lại bằng CPU và tự động. Phạm vi phát hành là bản dùng thử Windows x64. Đánh giá trên các dòng GPU khác và duyệt dáng đi vẫn cần thực hiện riêng.

### A4 · Hội thoại theo clip và chuyển cảnh

Phụ thuộc A3. Thay đổi bộ đọc AudioCfg, khâu trộn, kiểm tra tài nguyên và hai đường ghép khung. Giữ khả năng đọc `audio.voice` cũ.

- [x] Đặt từng tệp TTS bằng `audio.clips[].start` và `actor_id`. Kiểm tra ID, khoảng hợp lệ, xung đột với voice, clip cùng người chồng nhau và đỉnh tín hiệu khi trộn.
- [x] Tính lịch riêng từng giọng rồi áp bản đồ cắt chung. Thử hai người nói luân phiên, chồng lời và một người im lặng khi người kia nói.
- [x] Ghép nhóm theo `scene` trước hiệu ứng cảnh. Thử fade từ đen, slide_left, camera zoom cùng một nhân vật toàn cục. Thử hướng nhìn về bạn diễn bằng neo chân.

**Đạt khi** clip đặt ở 4,6 giây bắt đầu tại mẫu 220800 trên trục 48 kHz trước cắt mà không cần đệm thủ công. Nhân vật theo cảnh mờ và trượt cùng nền, lớp toàn cục giữ vị trí. Không nhân đôi hình hoặc tiếng tại vùng chuyển cảnh.

#### Kết quả thử A4 ngày 28/12/2026

- [Phim mẫu và cách dựng lại](examples/bong/A4.md) dùng tám clip, hai nhân vật nói, bướm toàn cục cùng ba số trong vườn táo. Bản tự động chọn Radeon RX 580, xuất đủ 489 khung 1080p30 trong 6,05 giây ở một lần đo toàn lệnh. Dùng lại giọng A2.
- Mốc 4,6 giây bắt đầu ở mẫu 220800. Đã kiểm tra hai người nói luân phiên, cùng nói, một người im lặng, đổi thứ tự clip, câu liền nhau, ngăn chồng cùng người, hạn chế đỉnh và lỗi ID, tệp hoặc khoảng thoại. Tám cặp PNG CPU/GPU sai khác tối đa một mức trên 255 mỗi kênh RGB.
- Tách nhóm theo cảnh, thử fade, slide_left, ken_burns, blur, hướng nhìn qua lại và lớp toàn cục. Khi thử cắt lặng, cả tám phụ đề được dịch và NZM cảnh báo phần cắt đi qua chuyển cảnh. Bản mẫu giữ nguyên khoảng nghỉ.
- Tệp thực thi A3 và timeline gốc đã lưu riêng. Phiên bản thử A4 giữ nguyên bản hệ thống. Ngữ điệu chưa thay đổi.

### A5 · Khẩu hình tiếng Việt

- [x] Bổ sung ảnh môi tròn, môi dẹt và nhóm khẩu hình cần thiết sau khi xem mẫu. Nhập mốc chỉnh tay trước, thử căn chỉnh tự động sau.
- [x] Kiểm tra đầu ra thực tế của nZ_vi_tts. Nếu cần mô hình căn chỉnh, để công cụ tùy chọn bên ngoài xuất tệp thời gian. Duy trì khả năng chạy độc lập của NZM.
- [x] Dựng 20 cặp cùng giọng, cùng hình cho A2 và A5. Có âm khép môi, âm tròn môi, nghỉ giữa câu và tốc độ khác nhau.
- [ ] Thu phiếu đánh giá ẩn tên, ghi lỗi từng câu và xác nhận ngưỡng 15/20.

**Đạt khi** mốc tay được ưu tiên, phần thiếu dùng được chế độ âm lượng và ít nhất 15/20 câu được người duyệt đánh giá khớp hơn A2 khi giấu tên phiên bản. Ghi lại lỗi theo câu để người dựng sửa được.

#### Kết quả kỹ thuật A5 ngày 28/12/2026

- [Hướng dẫn và mẫu](examples/bong/A5.md) có 56 mốc tự động và 12 chỉnh tay trong phim. Tám câu giữ nguyên dữ liệu AAC so với A4. CPU và GPU chênh tối đa 1/255 ở bảy cặp PNG.
- 284 bài kiểm thử workspace qua, gồm ưu tiên mốc tay, phục hồi sau mốc, khoảng liền kề, nhiều nhân vật, tua ngược, cắt lặng và lỗi tệp. Đã chạy riêng phép đo D3D11.
- Đã chạy thử CLI Đọc Việt ở CPU int8, đầu ra MP3 48 kHz không có mốc âm vị. Đã thử riêng bộ căn chỉnh Piper với WAV và phát tệp MP3 gốc trong NZM. Bộ căn chỉnh bên ngoài là tùy chọn.
- Bộ 20 câu dài 41,5 giây, có 185 mốc tự động, dùng bản thực thi A2 đã lưu và bản A5, cùng nguồn tiếng. Phiếu HTML trong ZIP đổi bên theo từng câu. Chưa có số phiếu của người duyệt. Chưa kết luận A5 khớp hơn A2.

### A6 · Hệ xương và thư viện động tác

- [x] Thêm cha–con, điểm xoay, giới hạn góc, nội suy và kiểm tra vòng lặp. Làm mẫu vẫy tay, gật đầu, sau đó đến khóa chân trụ, chạy và nhảy.
- [x] Tách động tác khỏi bộ ảnh. Gắn cùng động tác vẫy tay cho thỏ và gấu có tỉ lệ khác nhau.

**Đạt khi** hai nhân vật dùng cùng dữ liệu động tác, không tách vai hoặc khuỷu. Mục tiêu thử nghiệm là chân trụ trượt tối đa 3 px ở 1080p trong khoảng tiếp đất đã đánh dấu.

#### Kết quả thử A6 ngày 28/12/2026

- [Phim mẫu và cách dựng lại](examples/bong/A6.md) có 492 khung 1080p30. Bông và Gấu dùng cùng thư viện wave, nod, run, jump và các tư thế chuyển tiếp. Chiều dài cánh tay là 65 và 73 px. Đã kiểm tra 1.200 vị trí vai và khuỷu trong các đoạn vẫy tay mà không phát hiện hở khớp.
- [Đo lại dấu giày](tools/measure_a6.py) trên 112 khung trong 12 khoảng trụ ở bản MP4. Độ lệch lớn nhất là 0,457 px khi chạy và 0,788 px khi nhảy. Mục tiêu là tối đa 3 px. Bài thử thu phóng 1,5 lần và lật ngang lệch tối đa 0,5 px.
- 291 bài kiểm thử workspace qua, phép đo D3D11 chạy riêng cũng qua. Bảy cặp PNG CPU và GPU khớp từng kênh RGB. Đã lưu A5 và timeline gốc, giữ nguyên bản NZM cài trong hệ thống. Phần chấm ẩn tên khẩu hình A5 vẫn chờ người duyệt.
- Giới hạn của A6 là một điểm trụ tại một thời điểm. Bộ dựng bù dịch chuyển cả nhóm trước camera. Thay tốc độ chạy hay tỉ lệ có thể cần biên tập lại các mốc nhả chân. Chưa có tự động thích ứng địa hình.

### A7 · Lưu đệm và sản xuất hàng loạt

- [x] Lưu lịch khẩu hình theo nội dung giọng, cấu hình và phiên bản thuật toán. Đo riêng lúc chưa có bộ nhớ đệm và lúc đã dùng lại.
- [x] Dựng hai tập dùng chung nhân vật. Thay một câu thoại cùng độ dài, sau đó thay câu khác độ dài để thử việc cập nhật mốc và cắt lặng.
- [x] Đánh giá dựng lại từng đoạn. Khi vị trí hoặc phần chồng cảnh thay đổi, đánh dấu lại cả vùng bị ảnh hưởng.

**Đạt khi** một câu mới chỉ cần phân tích lại giọng đã đổi. Kết quả có bộ nhớ đệm phải cùng tư thế, mốc tiếng và chuyển cảnh với dựng mới hoàn toàn.

#### Kết quả thử A7 ngày 28/12/2026

- [Hai tập Bông và Gấu](examples/bong/A7.md) có 14 lượt thoại, 10 câu khác nhau. Lệnh `batch` mất 19,69 giây khi bắt đầu với đệm trống và 19,49 giây khi dùng lại đủ 14 lượt. Chưa có bằng chứng tăng tốc xuất MP4 đáng kể.
- Cả hai trường hợp thay giọng cùng độ dài và khác độ dài đều chỉ phân tích lại 1/7 câu. Sáu MP4 cho dữ liệu hình, tiếng và mốc phát sau giải mã khớp theo từng tập. Đã thử phục hồi tệp đệm hỏng.
- [Công cụ đánh giá](tools/impact_a7.py) đánh dấu từ 4,8 đến 10,7 giây khi giảm chồng cảnh từ 0,6 xuống 0,3 giây. Đổi đường đi hoặc bản đồ cắt sẽ đánh dấu cả tập. Giữ dựng toàn bộ MP4 vì khung H.264 có thể phụ thuộc khung trước.

### A8 · Dựng lại theo cảnh và ghép nhanh

- [x] Lưu đệm từng timeline độc lập theo cấu hình và tệp nguồn. Phát hiện tệp đệm hỏng.
- [x] Ghép trực tiếp H.264 tương thích, dùng tiếng tổng liên tục, kiểm tra mốc của từng khung.
- [x] [Mai dậy muộn](examples/mai/A8.md) có tám cảnh, một nhân vật mới, 960 khung 1080p30 và chín câu thoại. Đổi phụ đề cảnh soạn cặp chỉ dựng lại một cảnh. Đổi tiếng nền dùng lại cả tám.
- Giới hạn hiện tại là cắt thẳng giữa các phần. Chuyển cảnh cần chồng khung phải nằm trong một phần. Dọn đệm thủ công. Chưa có bộ nhớ GPU dùng chung giữa các phiên.

### A9 · Giọng nhân vật và ngữ điệu

- [x] Chọn giọng theo vai, dùng bản thu sẵn hoặc Đọc Việt. Có mười lựa chọn chất giọng kể cả gốc, tám lựa chọn cảm xúc, mức nhấn nhá và điểm nhấn riêng theo câu.
- [x] [Giao diện và lệnh voice](examples/mai/a9/A9.md) nghe thử, lưu cấu hình, xuất WAV và ghép MP4. Bộ đệm giữ riêng từng câu.
- [x] Mai có 27 bản đọc sẵn từ ba giọng Đọc Việt cho chín câu. Đã căn lại mốc khẩu hình của bản Mai xuất kèm. Bông và Gấu có giọng khác nhau trên cùng kịch bản.
- Đã kiểm thử riêng thay một câu, thay người nói, bản thu hỏng và chống ghi đè nguồn. Không phát hiện trễ ở chín điểm đối chiếu bản phối với hai MP4. Giao diện ghép nhanh giữ hình cũ. Cần căn miệng lại nếu nhịp đọc thay đổi nhiều.
- Chưa có kết quả chấm mù về độ tự nhiên của các giọng và cảm xúc.

## Cách đo lợi ích thực tế

Kết quả ban đầu trên Radeon RX 580 8 GB với bài thử ảnh dọc 1080 × 1920 của NZM là 128,5 khung/giây trên CPU và 115,2 trên GPU. Bài thử chỉ đo dựng khung, chưa có nhân vật và chưa mã hóa. Không dùng hai số này để dự báo thời gian hoàn thành một tập phim.

| Bài đo | Nội dung | Chỉ số cần ghi |
|---|---|---|
| Nền | 60 giây, 1920 × 1080, 30 fps, không nhân vật | Thời gian xuất MP4, RAM, VRAM |
| Một nhân vật | Cùng nền, thêm bước đi, mắt, thoại và phụ đề | Thời gian phân tích giọng, dựng, mã hóa, tổng thời gian |
| Hai nhân vật (A4) | Cùng nền, hai nhân vật và lượt thoại riêng | Số lượt nạp ảnh, RAM và VRAM đỉnh, khung bị chậm |
| Tập dài | 5 phút lặp bộ ảnh, có cắt lặng | Độ lệch cuối phim, bộ nhớ theo phút, lỗi khi tua |

Ở A0 và A3, đối chiếu lệnh chuẩn `nzm bench video --scenario 1080x1920-anh --frames 120 --backend gpu --encode` với `--backend cpu`. Ghi số khung thực đo và tên bộ mã hóa. Đây là cảnh nền dọc tham chiếu. Đo riêng phim ngang có nhân vật bằng `nzm run` đến khi ghi xong MP4. Không suy thời gian xuất từ phép đo chỉ dựng khung hoặc từ máy RTX khác.

Chạy một lượt làm nóng rồi đo ba lượt mỗi chế độ, báo trung vị và giữ kết quả từng lượt. Cố định bitrate, giọng, nền và đầu ra giữa các chế độ. Mục tiêu A3 là xuất cảnh một nhân vật 60 giây trong tối đa 60 giây trên ít nhất một đường dựng của máy thử. Ghi riêng thời gian chuẩn bị ảnh, thu hoặc tạo giọng và sửa tay.

Để đo tiết kiệm, so hai lần làm cùng một cảnh mới bằng cách nhập mốc thủ công và bằng mẫu hành động. Ghi số phút thao tác, số lần sửa, lượng token thực tế nếu có thống kê và tiền dịch vụ nếu dùng. Tính riêng công tạo bộ ảnh lần đầu. Chỉ kết luận tiết kiệm sau khi có số đo.

## Thứ tự ưu tiên khi gặp giới hạn

1. Nếu dáng đi chưa tự nhiên, sửa bộ tư thế và điểm tiếp đất trước khi tối ưu GPU.
2. Nếu thoại lệch sau cắt lặng, dừng phát hành A3 và kiểm tra việc quy đổi thời gian hai lần.
3. Nếu GPU chậm hơn CPU, đo riêng chi phí tải ảnh và mã hóa. Giữ cả hai đường và ghi kết quả theo máy.
4. Nếu ứng dụng cũ cần quay lại, dùng tệp thực thi đã lưu và timeline cũ. Giữ nguyên dự án có `animation` để mở lại bằng bản hỗ trợ.
