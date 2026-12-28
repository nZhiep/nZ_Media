# nZ_Media • Thiết kế hoạt hình nhân vật 2D

**Bản đề xuất 0.2 · 28/12/2026** — A1–A9 đã có bản thử trong mã nguồn. Xem [hệ xương và mẫu chạy nhảy](examples/bong/A6.md). Xem [hướng dẫn A5](examples/bong/A5.md). Xem [mẫu hội thoại và chuyển cảnh A4](examples/bong/A4.md). Xem [cách chạy A3 và quay lại A2](examples/bong/A3.md). Xem [mẫu A2 có nhép miệng](examples/bong/story-a2.json) và [hướng dẫn chạy](examples/bong/A2.md). A5 chờ người xem đánh giá. [A7 dựng nhiều tập và lưu lịch khẩu hình](examples/bong/A7.md). [Lộ trình và tiêu chí nghiệm thu](ROADMAP_ANIMATION.md)

Bản 0.2 tiếp thu phản biện của Antigravity. Số 0.2 chỉ bản tài liệu. `version: 1` là phiên bản dữ liệu được đề xuất. A1–A3 dùng một giọng và nhân vật toàn cục. A4 bổ sung thoại theo clip và nhân vật theo cảnh. Tính năng chưa hỗ trợ phải báo lỗi ngay khi kiểm tra tệp.

## Mục tiêu của bản đầu

Một nhân vật thỏ đi từ trái vào khung hình, dừng lại, chớp mắt rồi nói “Chào bạn, mình là Bông!”. Sau câu nói, miệng khép và nhân vật đứng yên. Người dựng có thể thay giọng, đổi thời lượng bước đi hoặc xem trước một khung mà không cần vẽ lại cả cảnh.

**Ưu tiên làm được một cảnh hoàn chỉnh bằng bộ ảnh rời.** Dùng chuỗi tư thế vẽ sẵn cho bước chân và thay ảnh mắt, miệng theo thời gian. Chỉ thêm hệ xương khi cần đổi biên độ, hướng tay chân hoặc dùng chung động tác giữa nhiều nhân vật. Bản đầu chưa cần trình biên tập đồ họa, mô hình sinh video hay dịch vụ nhận diện tiếng nói.

## 1. Tận dụng phần nào của NZM?

| Nền tảng đã có | Cách dùng và phần còn thiếu |
|---|---|
| [Timeline và bộ đọc JSON](crates/nz_timeline/src/spec.rs) | `overlays[].path` nhận các mốc `[t,x,y,w,h]` theo giây và pixel, nội suy tuyến tính. Đủ để dịch chuyển ảnh. Muốn thấy chân bước phải thay tư thế hoặc điều khiển khớp. |
| [Dựng CPU](crates/nz_timeline/src/render.rs) và [D3D11](crates/nz_timeline/src/gpu.rs) | Hai đường đều ghép lớp ảnh. Dùng chung bộ tính tư thế để tránh lệch mắt, miệng giữa hai đường. |
| [Âm thanh và xem trước](crates/nz_timeline/src/lib.rs) | `audio.voice` là một tệp giọng. Hiện `preview` có thể bỏ qua đọc tiếng nếu không cắt lặng. Khi có nhép miệng, phải có dữ liệu khẩu hình trước khi xem khung. |
| [Bản đồ cắt lặng](crates/nz_timeline/src/jump.rs) | `RetimedSource` đã chuyển thời gian đầu ra về mốc gốc. Dùng chung mốc cho thân, mắt và miệng. |
| [Đọc Việt](../../sources/nZ_vi_tts/cli.py) | Dùng tệp giọng thành phẩm. Chưa giả định công cụ xuất mốc âm vị. Cho phép dùng giọng thu riêng. |

Giữ [hợp đồng nZ_Media](CONTRACT.md) về một tệp thực thi Windows, ảnh RGBA8 sRGB alpha thẳng, âm thanh nội bộ stereo 48 kHz f32, thời gian micro giây và đường CPU dự phòng. Bộ ảnh và tệp giọng là dữ liệu dự án. Chưa cần sửa `nz_core`.

## 2. Hai mức tích hợp

**Thử nghiệm với NZM hiện hành.** Một ảnh nhân vật có thể đi từ x = 160 tới x = 800 trong 4 giây bằng đoạn JSON dưới đây. Đây là một phần của timeline đã có cảnh nền dài ít nhất 8 giây. Tọa độ là góc trên trái. Từ giây 4 đến trước giây 8 ảnh giữ vị trí cuối.

```json
{
  "overlays": [{
    "image": "bong.png", "start": 0, "end": 8,
    "path": [[0,160,430,320,480], [4,800,430,320,480]]
  }]
}
```

Thử chớp mắt bằng hai lớp cùng vị trí hiển thị luân phiên trên thân vẽ sẵn chưa có mắt. Thử nghiệm này kiểm tra thứ tự lớp và thời gian. Với cảnh dài, tránh tạo một overlay riêng cho mọi khung miệng vì số đối tượng và số lần nạp ảnh sẽ tăng theo thời lượng.

**Tích hợp vào workspace.** Thêm crate Rust `nz_animation` trong workspace `crates/*`. Để `nz_timeline` gọi crate này, tránh phụ thuộc ngược. Giữ việc đọc tệp, giải mã, chọn backend và xuất phim ở các thành phần hiện có.

| Bước | Trách nhiệm |
|---|---|
| Đọc và kiểm tra | `nz_timeline` đọc trường tùy chọn `animation`, giải đường dẫn, gom lỗi theo trường qua `Issue`. CLI dùng cùng quy tắc cho kiểm tra, xem trước và xuất phim. |
| Chuẩn bị | `nz_animation` chuyển động tác thành chuỗi tư thế, lịch chớp mắt và khẩu hình. Chỉ lưu mốc thay đổi, tham chiếu ảnh theo ID. |
| Tính tại thời điểm t | Tra mốc bằng tìm kiếm nhị phân. Trả danh sách ảnh theo thứ tự vẽ, vị trí, kích thước và độ mờ. Không ghi nhớ số khung đã phát. |
| Ghép khung | Sau chuyển cảnh và xóa vùng, ghép nhân vật, sau đó đến `overlays` hiện có và cuối cùng là phụ đề. Lưu lại ảnh đã giải mã theo đường dẫn và texture theo thiết bị. |
| Xuất | Giữ đường Media Foundation H.264/AAC. Nếu mất thiết bị và bộ mã hóa không thể tiếp tục, báo lỗi và đề nghị dựng lại từ đầu bằng CPU. |

### Chuẩn bị một lần cho mỗi lần chạy

1. Kiểm tra khả năng dựng trước khi tạo tệp. Trong A1–A2, nếu có nhân vật, `auto` và `cpu` dùng CPU, còn `gpu` báo chưa hỗ trợ. Áp dụng chung tại [resolve_gpu và open_source](crates/nz_timeline/src/backend.rs), kể cả khi `run_file_with` chọn thiết bị cho writer trước khi mở nguồn. Giữ chính sách cũ cho timeline thường.
2. Đọc giọng một lần, tính lịch miệng trên dữ liệu gốc trước `trim_silence_in_place`. Hoàn thành lịch tư thế và mắt, tạo `Arc<PreparedAnimation>` bất biến chỉ giữ mốc và ID tài nguyên. Cắt lặng, xử lý tiếng và tạo `JumpMap` từ chính bộ đệm vừa đọc. Không giữ thêm bản sao toàn bộ giọng.
3. Truyền cùng lịch vào hàm mở nguồn, cả nhánh CPU tạo lại trong `FallbackSource`. Đổi thứ tự chuẩn bị ở `dry_run_with` và `preview_with` để có lịch trước khi mở renderer. Với `render_video_core`, truyền kết quả qua hàm tạo nguồn. Giữ đường nhanh khi xem trước không cần giọng. Không chia sẻ texture giữa hai thiết bị.
4. A3 dùng cùng chính sách cho cảnh có hoặc không có nhân vật. Chế độ tự động ưu tiên GPU thật từ một triệu pixel. CPU và D3D11 dùng chung danh sách lớp. Mỗi bộ dựng giữ các tư thế đã ghép theo thứ tự lần sử dụng gần nhất. Giới hạn là 128 ảnh và 64 MiB RGBA, riêng tư thế lớn hơn ngân sách được giữ một mình. Đổi vị trí và độ mờ không làm mất ảnh đã lưu. Nếu mất thiết bị, kiểm tra riêng nguồn khung và bộ mã hóa. Tạo lại nguồn CPU không bảo đảm writer phần cứng còn hoạt động.

### Thứ tự ghép lớp

A1–A3 vẽ nhân vật toàn cục sau chuyển cảnh, trước logo và phụ đề. Nhân vật không tự mờ theo nền. Đặt `fade_in` và `fade_out` riêng nếu cần. Từ A4, trường `scene` là chỉ số cảnh tính từ 0. Khi có trường này, ghép nhân vật trên nền đã căn khung trước chuỗi hiệu ứng cảnh, sau đó mới chuyển cảnh. Như vậy camera, hiệu ứng mờ và trượt tác động lên toàn cảnh. Khi hai cảnh chồng nhau, dựng từng nhóm riêng rồi trộn đúng một lần. Lớp toàn cục vẫn nằm trên hai nhóm. Giá trị z chỉ so sánh trong cùng nhóm.

## 3. Giao diện dự kiến cho AI và ứng dụng

**Ví dụ dữ liệu A2.** Các tên ảnh dưới đây để minh họa. Dùng tệp [compare-a2.json](examples/bong/compare-a2.json) để chạy với bộ ảnh đi kèm. Bản mới cần giữ nguyên hành vi với timeline cũ và báo lỗi rõ nếu gặp phiên bản mới hơn.

```json
{
  "output": "bong-chao-ban.mp4",
  "video": {"width": 1920, "height": 1080, "fps": 30},
  "scenes": [{"image": "san-co.png", "duration": 8}],
  "audio": {"voice": "bong.wav"},
  "animation": {
    "version": 1, "seed": 17,
    "actors": [{
      "id": "bong", "rig": "bong/rig.json", "z": 0,
      "facing": "auto", "scale": 1, "opacity": 1,
      "fade_in": 0.2, "fade_out": 0.4,
      "expressions": [{"t": 4, "name": "happy"}],
      "start": 0, "end": 8,
      "path": [[0,320,910], [4,960,910]],
      "actions": [
        {"name": "walk", "start": 0, "end": 4},
        {"name": "idle", "start": 4, "end": 8}
      ],
      "blink": {"mode": "auto", "at": [4.2]},
      "lip_sync": {"mode": "energy", "start": 4.6, "end": 7.4}
    }]
  }
}
```

- Mọi thời điểm tính bằng giây trên timeline gốc, khoảng hiệu lực `[start,end)`. Tệp giọng mẫu dài 8 giây, đã đặt câu nói đúng giây 4,6. Khoảng nhép miệng chỉ giới hạn phân tích, không tự chèn im lặng hay dịch tiếng.
- `path` của nhân vật là `[t,x,y]` tại điểm neo giữa hai chân, đơn vị pixel đầu ra. Trục x sang phải, y xuống dưới. Giữ vị trí đầu/cuối ngoài các mốc. Vẽ theo z tăng dần, cùng z theo thứ tự khai báo.
- Mỗi nhân vật có một hành động thân tại một thời điểm. Khoảng trống dùng `idle`. Mắt và miệng là hai kênh độc lập. Ưu tiên mốc chớp mắt do người dựng đặt và loại các lần chớp tự động quá gần mốc đó.
- Tệp trong timeline tính từ thư mục timeline, ảnh bộ phận tính từ thư mục chứa `rig.json`. Kiểm tra ID trùng, thời gian ngoài cảnh, mốc không tăng, động tác chồng nhau, thiếu tư thế, thiếu ảnh và thiếu giọng. Ví dụ lỗi `animation.actors[0].actions[1].start` phải nêu đoạn xung đột.

### Hướng, tỉ lệ và thời gian

- `facing` nhận `right` (hướng gốc mặc định), `left` và `auto`. Với auto, xét dấu vận tốc ngang đoạn hiện tại. Khi đứng hoặc đi thẳng dọc, lấy hướng ngang gần nhất trước đó, mặc định phải. Tính trước các đoạn hướng để tua ngược cho cùng kết quả.
- `scale` là hệ số cố định dương, mặc định 1. Với neo chân màn hình P, neo gốc A, điểm cục bộ Q, đặt điểm tại `P + scale × (d × (Q.x − A.x), Q.y − A.y)`, d bằng −1 khi quay trái và +1 khi quay phải. Ảnh lật có chiều rộng gốc w dùng Q.x + w để tính mép trái mới. Lật cả điểm ảnh và vị trí. Chỉ làm tròn ở bước vẽ.
- `opacity` thuộc [0,1], mặc định 1. Hai khoảng mờ tính bằng giây, mặc định 0, không âm, tổng không vượt tuổi nhân vật. Hệ số cuối bằng opacity nhân với hai đường dốc tuyến tính giới hạn trong [0,1]. Khoảng 0 có hệ số 1. Ghép thân, mắt, miệng thành một nhóm rồi áp độ mờ một lần để tránh thấy thân xuyên qua mặt.
- Trong mỗi động tác nhiều tư thế, khai báo đúng một trong `stride_px` hoặc `cycle_s`, đều phải dương. Pha là phần lẻ của quãng đường từ đầu động tác chia cho `stride_px × scale`, hoặc thời gian từ đầu động tác chia cho `cycle_s`. Chọn chỉ số bằng phần nguyên của pha nhân số tư thế. Một tư thế tĩnh không cần chu kỳ.
- `expressions` là mảng mốc tăng nghiêm ngặt. Giữ biểu cảm gần nhất, trước mốc đầu dùng bộ gốc. Biến thể trong rig chỉ thay các ảnh được khai báo, phần thiếu kế thừa từng trạng thái gốc. Tên lạ báo lỗi. Nhắm mắt vẫn ưu tiên khi vui, khẩu hình vẫn do giọng quyết định.

### Quy ước bộ ảnh thử nghiệm

Mỗi tư thế thân là PNG trong suốt, có cùng khung 320 × 480 và điểm neo chân (160, 480). Thân có tai và chân, chừa vùng mắt và miệng. Mắt và miệng là ảnh cắt nhỏ, với `face` đo từ góc trên trái ảnh thân. `offset` đo từ điểm `face` của tư thế hiện tại đến góc trên trái ảnh bộ phận trước khi lật và co giãn. Mỗi tư thế lưu vị trí khuôn mặt để khi đầu nhún, mắt và miệng cũng di chuyển.

```json
{
  "version": 1, "size": [320,480], "anchor": [160,480],
  "poses": {
    "rest": {"image": "rest.png", "face": [160,200]},
    "inhale": {"image": "inhale.png", "face": [160,198]},
    "left": {"image": "left.png", "face": [160,196]},
    "right": {"image": "right.png", "face": [160,196]}
  },
  "actions": {
    "idle": {"poses": ["rest"]},
    "breathe": {"poses": ["rest","inhale"], "cycle_s": 2.4},
    "walk": {"poses": ["left","rest","right","rest"], "stride_px": 128}
  },
  "eyes": {"offset": [-60,-28], "open": "eyes.png", "closed": "blink.png"},
  "expressions": {"happy": {"eyes": {"open": "smile-eyes.png"}}},
  "mouth": {"offset": [-24,20], "closed": "m0.png", "half": "m1.png", "open": "m2.png"}
}
```

Tại giây 4, tư thế nghỉ có góc thân (800,430), tâm mặt (960,630), mắt ở (900,602), miệng ở (936,650). Dùng các giá trị này để phát hiện sai điểm neo. Một chu kỳ bước dài 128 px, đoạn đi 640 px có 5 chu kỳ. Chọn tư thế theo quãng đường đã đi, dừng khi vận tốc bằng 0. Bốn tư thế là mức thử kỹ thuật, tăng lên 6–8 nếu chân trượt hoặc dáng giật.

### Quy tắc của bản thử A1

- Bỏ trường `animation` khi không dùng nhân vật. `actors: []` bị từ chối. Mỗi nhân vật cần `id`, `rig`, `start`, `end` và ít nhất một điểm `path`. Không có hành động thì dùng `idle`.
- `blink.mode` nhận `auto`, `manual` hoặc `off`. Bỏ cả khối để tắt. Dùng SplitMix64 với seed và ID cố định. Mốc tay nhắm mắt 130 ms. Hành động bước giữ tư thế nếu quãng đường dừng tăng.
- `expressions[].name` bằng `default` để về bộ gốc. Ảnh mắt và miệng phải nằm trong khung thân để không bị cắt. `rig.size` phải khớp từng PNG thân. Bản mẫu dùng điểm mặt (170,200) lệch phải 10 px để thử đối xứng, khác điểm (160,200) trong ví dụ tối giản trên.
- Chỉ ghép một nhóm ảnh RGBA cho mỗi nhân vật rồi mới lật, thay đổi kích thước và độ mờ. CPU lưu tư thế vừa ghép và ảnh nguồn theo nhân vật. Chưa chia sẻ ảnh giữa các nhân vật. A1 chưa đọc âm thanh để điều khiển miệng.

## 4. Đồng bộ chớp mắt và giọng

**A2 đã triển khai.** Tùy chọn `lip_sync` nhận `mode` (energy, adaptive, filtered), `start` và `end` theo giây gốc. Ba ảnh `mouth.closed`, `mouth.half`, `mouth.open` dùng chung offset. Khi có biểu cảm, chọn ảnh theo trạng thái hiện tại rồi dùng ảnh gốc nếu thiếu. Lịch theo từng nhân vật được tính từ giọng gốc trước cắt. Truy vấn nhị phân bằng micro giây sau ánh xạ về mốc gốc. Chưa có phân tích âm vị.

Thiếu `audio.voice`, sai khoảng hoặc thiếu một trong ba ảnh thì lệnh kiểm tra báo lỗi. Khoảng thoại dài hơn tệp giọng sẽ được giới hạn khi đọc âm thanh và có cảnh báo. Không bật nhép miệng hoặc cắt lặng thì xem trước không đọc tệp tiếng. Khi bật, mỗi lần chạy phân tích một lần. Từng lệnh xem trước riêng vẫn phải nạp lại giọng.

**Mắt.** Sinh lịch một lần theo seed và ID ổn định. Thử khoảng cách 2–5 giây, nhắm 100–160 ms, tránh trong vòng 0,5 giây quanh mốc chớp mắt đã đặt. Các số này là tham số tinh chỉnh. Khi xem lại đúng một khung, lịch phải giống lúc xuất cả phim.

**Miệng theo âm lượng.** Phân tích giọng riêng trước khi trộn nhạc. Khởi đầu bằng cửa sổ 20 ms (960 mẫu mỗi kênh), bước 10 ms. Tính RMS trên cả hai kênh, đổi sang dB với sàn hữu hạn, ước lượng nền và mức nói trong đoạn thoại. Tệp im hoàn toàn luôn khép miệng. Dùng ngưỡng mở cao hơn ngưỡng đóng, giữ trạng thái ngắn để tránh rung. Có ba mức khép, hé, mở. Dừng cưỡng bức ở cuối đoạn thoại. Cách này không phân biệt âm tròn môi và âm khép môi.

**Thử nghiệm với giọng nén.** So sánh `energy` với `adaptive` dùng đường bao năng lượng cục bộ. Thử thêm Biquad khoảng 300–2500 Hz ở nhánh phân tích, giữ nguyên tiếng phát. Đo riêng giọng thô và giọng hậu kỳ qua nZ_vi_tts. Chỉ chọn bộ lọc khi giảm hiện tượng há miệng liên tục mà không bỏ âm nhỏ hoặc làm tăng trễ.

**Thời gian.** Phân tích trên giọng gốc trước cắt lặng. Tái sử dụng bộ đệm vừa đọc, lưu mốc rồi mới cắt. Lấy thời gian khung từ `Rational::frame_time`; khi cắt lặng, bên trong renderer nhận thời gian gốc từ `RetimedSource`. Không dịch mốc lần hai. Nếu tốc độ giọng thay đổi, phân tích lại tệp đã đổi tốc độ và cập nhật mốc cảnh. Xem trước và xuất phim dùng chung hàm chuẩn bị. Không có nhép miệng thì giữ cách xem trước nhanh hiện tại.

**A5 đã triển khai.** [Bộ ghép mốc](crates/nz_animation/src/viseme.rs) nhận tệp JSON có hai mảng manual và aligned. [Công cụ tùy chọn](tools/viseme_piper.py) tạo mốc từ thời lượng Piper và thử căn với WAV bằng DTW. NZM chạy độc lập. Một mốc có thời gian đầu, cuối và tên hình miệng, ví dụ `closed` cho /m/, `round` cho /u/. Ưu tiên mốc tay, sau đó mốc đã căn chỉnh, cuối cùng dùng âm lượng ở phần trống. Không suy thời lượng âm vị từ số chữ hoặc coi phụ đề cấp câu là mốc âm vị.

## 5. Hội thoại theo clip và theo cảnh (A4)

Đoạn dưới thay khối `audio` cũ trong một timeline có hai nhân vật `bong` và `gau`. A4 nhận đúng một nguồn giữa `voice` và `clips`. Chế độ clip tự gán khẩu hình theo `actor_id`, không khai báo thêm khoảng `lip_sync` thủ công trên cùng nhân vật.

```json
{
  "audio": {
    "clips": [
      {"actor_id": "bong", "start": 4.6, "file": "chao-ban.wav"},
      {"actor_id": "gau", "start": 6.1, "file": "chao-bong.wav"}
    ]
  }
}
```

- Đặt clip bằng mốc gốc tuyệt đối, đổi sang chỉ số mẫu 48 kHz một lần. Khoảng trống tự điền im lặng. Phân tích từng clip độc lập, cộng mốc bắt đầu đúng một lần rồi mới trộn. Thoại khác người có thể chồng, cùng người chồng nhau báo lỗi. Kiểm tra đỉnh hỗn hợp, dùng limiter nếu cần.
- Xác thực ID và khoảng clip nằm trọn trong thời gian nhân vật hiện diện. Nhân vật theo cảnh dùng mốc gốc tuyệt đối trong khoảng `Slot` đã trừ chồng cảnh. Khi tính thời gian cục bộ cho hiệu ứng, chỉ trừ đầu cảnh một lần.
- Nếu bật cắt lặng, lấy một bản đồ chung từ tổng giọng trước nhạc nền, kiểm tra tình huống mốc cắt đi qua chuyển cảnh. Đánh giá hình bằng thời gian gốc. Không cắt lặng từng clip sau khi đã đặt lên trục thời gian.

## 6. Công cụ kiểm tra và giới hạn

- **Xem trước A1.** Dùng `nzm preview story.json --at 4.2 --debug-rig --out check.png` hiển thị khung bao, neo chân, tâm mặt, tên tư thế, hướng và trạng thái miệng. Chỉ vẽ lên ảnh kiểm tra. Dùng `nzm check` cho lỗi timeline. Cân nhắc `inspect character` và `validate-animation` như giao diện dùng chung bộ kiểm tra khi cần tự động hóa.
- **Mở rộng A4–A7.** A4 đã hỗ trợ `look_at` theo neo chân trước khi lật. Dùng hướng dự phòng khi trùng hoành độ hoặc nhân vật đích vắng mặt. Tách tên động tác khỏi bộ ảnh. Khi lưu đệm, dùng nội dung ảnh, giọng, cấu hình và phiên bản thuật toán. Khi đổi một câu, chỉ dùng lại đoạn khác nếu vị trí thời gian, chuyển cảnh và bản đồ cắt còn hợp lệ.
- **Viền ảnh.** Khi đổi kích thước hoặc xoay, nhân RGB với alpha trước nội suy rồi trả về alpha thẳng ở biên quy định. Đường overlay GPU hiện dùng ảnh đã co trên CPU. Không áp trực tiếp `transform_bilinear.hlsl` cho PNG alpha thẳng. Đo chi phí sao chép vùng nền từng lớp trước khi đầu tư shader affine chỉ chạy trong khung bao.

- **A6 đã triển khai.** [Cây khớp và mốc chuyển động](crates/nz_animation/src/skeleton.rs) độc lập với thiết bị dựng. Xếp thứ tự cha trước con khi tính tư thế, sau đó xếp theo z khi vẽ. [Bộ ghép ảnh bộ phận](crates/nz_timeline/src/parts.rs) dùng phép biến đổi affine ngược và nội suy màu đã nhân alpha. Mọi vị trí và điểm tiếp đất được tính trực tiếp từ thời gian gốc để tua ngược ổn định. Mẫu thử gồm hai bộ ảnh với bề rộng vai, chiều dài tay khác nhau và cùng thư viện động tác.
- **A7 đã triển khai.** [Lịch khẩu hình](crates/nz_timeline/src/cache.rs) nằm trên trục thời gian gốc, chưa áp vị trí câu hay bản đồ cắt. Khóa theo PCM, khoảng phân tích, chế độ, phiên bản thuật toán, tệp mốc và khả năng hiển thị miệng khi có mốc. Mỗi tập [trong danh sách](crates/nz_timeline/src/batch.rs) trộn tiếng, tính cắt lặng và dựng lại toàn bộ hình. Việc đánh giá vùng đổi dùng dấu vân tay nội dung ảnh và thư viện động tác. Chưa dùng lại đoạn phim nén.
- **A8 đã triển khai.** [Lệnh film](crates/nz_timeline/src/film.rs) lưu đệm tại ranh giới do người dựng chỉ định. Đoạn có chuyển tiếp, chữ hoặc khẩu hình nằm trong một đơn vị dựng. [Phim Mai](examples/mai/A8.md) dùng bộ vẽ vector ngoại tuyến, giữ nền khi máy quay đứng yên và đưa tám tệp H.264 độc lập cho NZM ghép với âm thanh tổng.
- **A9 đã triển khai.** [Bộ đổi giọng](tools/voice_a9.py) tách người đọc, âm sắc của vai và đường cao độ, âm lượng theo câu. Đọc Việt cung cấp bản thu nếu bật `tts_voice`. Áp WORLD lên từng câu trước khi trộn nền và giữ mốc theo mẫu 48 kHz. [Giao diện](tools/studio_a9.py) và lệnh `voice` dùng cùng bộ xử lý. Dựng lại hình là bước riêng khi cần căn khẩu hình.
- **Hiệu năng.** Giới hạn bộ nhớ đệm theo tổng dung lượng ảnh, giải phóng texture khi đổi thiết bị. Theo dõi số ảnh giải mã, lượt tải GPU và kích thước lịch. Chi phí giữ ảnh phụ thuộc số tư thế khác nhau, không được tăng theo số khung xuất.
- **Tương thích.** Giữ khả năng xuất timeline đơn giản với overlay khi chỉ cần dịch và co ảnh. Trình gọi phải báo rõ tính năng thiếu nếu gặp bản NZM cũ. Không tự bỏ nhân vật trong phim xuất ra.
