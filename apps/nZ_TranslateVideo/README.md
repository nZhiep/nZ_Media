# nZ TranslateVideo

Dịch video tiếng Trung → tiếng Việt: **phụ đề Việt + giọng đọc Việt + che chữ Trung thừa**.
Ghép 3 app có sẵn của nZ System, không tự chứa model:

| Bước | Lệnh | Dùng |
|---|---|---|
| 1. Nhận dạng tiếng Trung | `nztv transcribe video.mp4` | nZ CaptionVideo (faster-whisper) |
| 2. Dịch Trung→Việt | `nztv translate video.mp4 [--glossary g.json]` | nZ VisionAI (Qwen3-VL-4B local) |
| 3. Giọng đọc Việt | `nztv speak video.mp4 --voice ngoc_huyen` | nZ VN Speker (vieneu) |
| 4. Quét chữ Trung cứng | `nztv covers detect video.mp4` | RapidOCR trong Python dùng chung |
| 5. Dựng video | `nztv render video.mp4 [--engine nzm]` | ffmpeg (NVENC) hoặc nzm (GPU một lượt) |
| Trọn gói | `nztv run video.mp4` | tất cả các bước trên |

### Bộ dựng video (`--engine` / `NZ_TV_ENGINE`)
- `classic` (mặc định): FFmpeg + ASS — hỗ trợ đầy đủ vùng che chữ Trung (`solid`/`blur`/`delogo`), xem thử 10 giây và mọi codec.
- `nzm`: dựng khung + phụ đề Việt + trộn/ducking giọng trên GPU một lượt bằng `nzm` (`nz runtime install nz-media` hoặc đặt `NZM_EXE`) — dùng cho video MP4 H.264 không có vùng che chữ. Ngoài phạm vi này app tự động lùi sang `classic` có ghi chú.

## Mới (v0.3)
- **Che chữ thông minh:** mặc định chỉ che dải phụ đề phía dưới (bỏ logo/tiêu đề ở góc; `--cover-scope all` để che hết),
  ô che bám sát thời điểm chữ hiện; thêm kiểu `delogo` (vá nền từ viền, hợp logo nhỏ).
- **Nguồn câu:** OCR chọn bản đúng theo đa số khung (đỡ đọc nhầm 1 khung); nhận dạng giọng nói có cảnh báo khi ít lời/kém tin cậy.
- **Dịch:** `--scene` cho AI xem vài khung hình để hiểu cảnh; tự kiểm tra bản dịch (còn chữ Hán, quá dài…) và dịch lại 1 lần.
- **Giọng:** câu đọc không kịp khung được AI rút gọn rồi đọc lại (trừ câu bạn tự viết); đổi giọng thì mới đọc lại, không đổi thì dùng lại.
- **Điều khiển:** nút Dừng (kết thúc cả tiến trình con), tiến độ %, hoàn tác/làm lại (Ctrl+Z / Ctrl+Y), xem thử 10 giây và trình phát trong app.
- **Phát / dừng video ngay trong khung xem:** nút **▶ Phát / ⏸ Dừng** cạnh thanh kéo, hoặc phím **Space** (đang đứng trên một nút thì Space vẫn là bấm nút). Hình + tiếng gốc chạy thật, vùng che chữ và phụ đề Việt chạy theo thời gian; kéo thanh để tua khi đang phát. Dừng lại thì khung xem hiện đúng hình tại vị trí dừng để vẽ/dời vùng che. Tự dừng khi bắt đầu một bước xử lý hoặc nghe thử giọng đọc, để không chồng tiếng.
- **Chỉnh cỡ chữ phụ đề ngay trên khung xem:** ô **Cỡ chữ** cạnh thanh kéo (cùng giá trị với ô “Cỡ chữ” ở tab ④, nên video dựng ra đúng như đang thấy); phông cũng theo ô “Phông” ở tab ④. Ngắt dòng dùng cùng công thức với lúc dựng.
- **Nghe giọng Việt khi phát:** ô **🔊 Giọng Việt** (bật mặc định). Giọng đọc của từng câu phát đúng lúc câu bắt đầu, theo hệ số tăng tốc của câu; tiếng gốc nhỏ lại theo chế độ chọn ở tab ④ (nhỏ khi có giọng / nhỏ cố định / tắt hẳn; chế độ “giữ nhạc nền” cần tách AI nên khi xem trước thì tắt tiếng gốc). Đây là bản nghe gần đúng (lệch vài chục mili giây); muốn nghe đúng bản dựng thì dùng “Xem thử 10 giây”.
- **Hàng đợi:** `nztv batch a.mp4 b.mp4 ...` hoặc nút “Hàng đợi…”; một video lỗi không dừng cả lô. `nztv export-srt --bilingual`.

## Giao diện
`python app.py [video]` (hoặc mở từ nZ System): xem khung hình + phụ đề xem trước, 4 tab — ① câu thoại & dịch, ② giọng đọc,
③ vùng che chữ, ④ dựng video. Việc nặng chạy nền, nhật ký hiện ở khung dưới.
- **Lời thoại tự viết:** sửa ô “Tiếng Việt” hoặc bấm “Nhập lời thoại của tôi…” (mỗi dòng một câu, dòng thừa tạo câu mới).
  Câu bạn sửa được **khóa** (chữ xanh) — dịch lại hay lấy lại câu nguồn không đè lên; “Cho phép dịch lại câu chọn” để mở khóa.
- **Vùng che:** kéo chuột trên hình để vẽ, kéo ô đỏ để dời, sửa số/thời gian/kiểu ở bảng.
- **Nghe thử:** chọn một câu → “Nghe câu đang chọn” sau khi đã tạo giọng.

Mọi dữ liệu nằm trong `video.nztv/project.json` (câu gốc, bản dịch, vùng che) — **sửa tay được** rồi chạy lại bước sau;
chạy lại không dịch/đọc lại những gì không đổi.

## Che chữ Trung
- Tự động: `nztv covers detect` (OCR mỗi `--interval` giây, gom thành vùng có thời gian bắt đầu/kết thúc, lấy màu nền quanh vùng).
- Thủ công: `nztv covers add video.mp4 --box x,y,w,h --start 3 --end 9 [--mode blur] [--color #112233]`; `covers list|clear`.
- Phụ đề Việt tự đặt vào đúng hàng chữ Trung đã che ở nửa dưới (`--sub-position auto|bottom|cover|manual`). Vị trí được tính bằng MỘT hàm chung (`nztv/sublayout.py`) nên khung xem trước, luồng classic (ASS) và luồng nzm đặt phụ đề giống hệt nhau. Chế độ **Tự chỉnh**: kéo hộp phụ đề trên khung xem (hoặc nhập % ngang/dọc/rộng, hoặc nút "Dán vào chữ Trung") — vị trí lưu trong dự án (`settings.sub_manual`) và áp cho cả hai luồng. Luồng nzm cần `nzm.exe` có `captions.x`/`captions.anchor` (bản mới); bản cũ tự dùng vị trí gần đúng.
- **Che bằng logo kênh (vùng che kiểu `logo`):** thay vì tô ô màu/làm mờ, dán huy hiệu logo của kênh (nền bo góc + logo ở giữa) đè hẳn lên vật cần che. Chọn cột "kiểu" của vùng là `logo` (hoặc `cli add-cover --mode logo`). Logo mặc định là logo hệ thống nZ (`assets/logo.png`); dùng logo riêng bằng `settings.cover_logo` = đường dẫn PNG, màu nền huy hiệu = màu của vùng (hoặc `settings.cover_logo_plate`). Vật chuyển động khắp màn hình: vùng có `path = [[t,x,y,w,h], ...]` thì huy hiệu chạy theo đường đi (nzm; luồng FFmpeg chỉ dán ở vị trí tĩnh). Bước tự dò đường đi bằng theo dõi chuyển động sẽ làm sau.
- **Chạy trọn gói (giao diện):** bấm ▶ hiện hộp chỉnh tuỳ chọn bước 1–4 (nguồn câu, dịch, giọng, che chữ); “Xác nhận và bắt đầu” mới chạy. Làm xong bước 4 app DỪNG và hiện hộp không chặn cửa sổ chính để bạn kiểm tra câu dịch, vùng che, vị trí phụ đề; chỉ khi bấm “Tiếp tục dựng” mới dựng (bước 5). Dòng lệnh `run` và hàng đợi `batch` vẫn chạy một mạch.
- **OCR chạy trên GPU (mặc định):** nếu có `shared/ort_dml` (gói `onnxruntime-directml`, không cần CUDA; cài: `python -m pip install --target shared/ort_dml --no-deps onnxruntime-directml` bằng Python dùng chung) thì OCR tự chạy trên GPU qua DirectML — đo trên RTX 5060: khung đầy đủ 2,2 s → 0,1 s, dải cắt 0,33 s → 0,06 s, quét cả khung video 61 s: 297 s → 18 s, kết quả chữ đọc ra giống hệt CPU. GPU lỗi/thiếu thì tự chạy lại bằng CPU. Giữ tùy chọn cũ: ô “OCR chỉ dùng CPU” trong giao diện, `--ocr-device cpu|gpu|auto` (đặt trước tên lệnh), hoặc biến `NZTV_OCR_DEVICE`; `cli.py info` cho biết đang dùng thiết bị nào.
- **Không để chữ Hán lẫn trong lời Việt:** sau khi dịch (và lại trước khi tạo giọng, nên dự án cũ cũng được sửa) app tìm các câu Việt còn chữ Hán (từ khó/tên riêng không dịch được), nhờ AI viết lại cả câu bằng tiếng Việt thuần (từ thường dịch nghĩa, tên riêng phiên âm Hán-Việt), rồi dịch riêng cụm còn sót; cùng lắm bỏ chữ Hán còn lại và báo “nên sửa tay”. Câu khóa/bỏ qua không bị đụng.\n- **Phụ đề cứng:** chỉ lấy dòng căn giữa khung, bỏ chữ chạy ngang ở mép; câu liền nhau trùng/bị cụt thì gộp để giọng không đọc lặp.\n- **Nới thời gian che + luôn hiện:** mặc định MỌI vùng che được nới 0,1 giây sớm hơn lúc chữ hiện và muộn hơn lúc chữ tắt (ô “Nới thời gian che” ở tab Che chữ, 0–2 s; ranh giới đổi câu liền nhau vẫn dùng mốc đo chính xác, chỉ mép ngoài được nới). Cột “Nới” bỏ tích (hoặc chọn nhiều vùng bằng Ctrl/Shift rồi “Bỏ nới ✗”) cho vùng nào không cần; CLI `covers pad --pad-before/--pad-after`, `covers set --id 1,2|all --no-pad|--pad`. Cột “Luôn hiện” (hoặc “Luôn hiện ✓” hàng loạt, CLI `covers set --always`, `covers add --always`): vùng xóa liên tục từ Từ đến Đến, không dò thời gian hiện/ẩn, mặt nạ gộp từ mọi lần OCR thấy chữ — dùng cho watermark/tên kênh/tiêu đề cố định; nếu chữ ở đó thay đổi theo câu thì mặt nạ thành khối đặc xóa cả hình thật. Vùng tập trung có ô “LUÔN hiện” (CLI `covers detect --scope roi --roi ... --always`): quét thưa (≥1 s) rồi gộp thành một vùng xóa suốt video (hoặc đoạn `--roi-time`).
- **Quét chữ — 4 chế độ** (`--cover-scope` / `covers detect --scope`): `bottom` dải phụ đề phía dưới (mặc định); `all` mọi chữ CHỒNG lên video (phụ đề, tiêu đề, logo chữ) và **bỏ chữ nằm trong cảnh** (biển hiệu, in trên áo, màn hình chat) — nhận biết bằng thân chữ trắng/vàng/rực kèm viền tối; `every` cả chữ trong cảnh; `roi` chỉ trong **vùng tập trung** tự chọn. Câu ngắn chỉ thấy một mẫu OCR vẫn được che nếu chắc chắn là chữ chồng.
- **Tự kiểm tra sau khi xuất** (mặc định bật; `--no-verify` để tắt, hoặc `render --verify`): lấy khung mẫu thưa (mỗi 2 s, thu về 540 px rộng) của video kết quả, OCR tìm chữ Hán còn sót, chỉ tính chữ thuộc phạm vi đã chọn (chế độ `all`/`bottom` bỏ qua biển hiệu trong cảnh, `bottom` chỉ xét dải dưới), tự thêm vùng che rồi dựng lại, tối đa 2 vòng. Tốn ~11 s cho mỗi phút video mỗi lần kiểm; chữ sót ngắn hơn ~2 s có thể lọt lưới.
- **Quét nhanh (mặc định cho `bottom` và `all`):** thay vì OCR cả khung ở mỗi mốc, app (1) tìm "hạt giống" chữ chồng bằng điểm ảnh (thân trắng/vàng/rực sát viền tối, còn nguyên ở khung kề bên) rồi chỉ cắt các dải ngang quanh đó (~7–15% khung); (2) khung nào có cùng nét chữ với khung trước thì dùng lại kết quả, một câu dài vài giây chỉ đọc một lần dù nền chuyển động; (3) chia dải cho 4 tiến trình OCR chạy song song, mỗi tiến trình 4 luồng. Đo trên 2 video thật (phủ đủ 118/118 và 454/454 hộp chữ chồng so với OCR cả khung): 304 s → 33 s (60 s, 122 khung), ~450 s → ~130 s (66 s, 331 khung). Chữ KHÔNG có viền tối (biển hiệu...) không thành hạt giống nên chế độ `every` và vùng tập trung vẫn OCR đầy đủ; thêm `--full-scan` (CLI `covers detect`) hoặc `full_scan` trong cấu hình để ép OCR đầy đủ cho video có kiểu chữ lạ (chữ trắng không viền...).
- **Vùng tập trung quét:** vẽ hộp lên nơi có chữ (cột Từ–Đến = lúc chữ xuất hiện), chọn hộp, bấm “Dùng vùng đang chọn làm vùng tập trung”, rồi quét với “Chỉ trong vùng tập trung”; hoặc CLI `covers detect --scope roi --roi x,y,w,h --roi-time từ,đến`. Chỉ cắt đúng vùng và đoạn đó để OCR (đo thực tế: 7 s so với ~7 phút khi quét cả khung 1080×1920 có 420 hộp chữ trong cảnh). Hiện hỗ trợ MỘT vùng cho mỗi lần quét.
- **Theo dõi vật chuyển động (logo kênh che theo):** đặt hộp vùng che lên vật ở khung đang xem (thanh kéo đứng đúng lúc đó), bấm “Theo dõi vật chuyển động” hoặc CLI `covers track --id N --at giây`. App dò vật hai phía thời gian (so khớp mẫu OpenCV, giữ qua che khuất ngắn, dừng khi mất >1 s), làm mượt, rút gọn thành vài mốc `path`, đặt vùng sang kiểu `logo`. Ghi chú vùng nêu số khung mất dấu để bạn kiểm tra.
- **Xóa chữ Trung (nzm):** các câu cùng hàng dùng chung MỘT hình chữ nhật chuẩn (hợp hộp mọi câu trong hàng) nên không để sót hai đầu chữ dài khi đổi sang câu ngắn; thời điểm đổi câu được đo chính xác tới từng khung hình (giải mã riêng vùng chữ bằng ffmpeg quanh mỗi ranh giới) và quanh đó dùng mặt nạ hợp của hai câu.

## Âm thanh
`--keep-original duck` (mặc định: tiếng gốc nhỏ lại khi có giọng Việt) | `low` | `none` (tắt hẳn, thay hoàn toàn bằng giọng Việt) | `music` (bỏ giọng gốc, **giữ nhạc nền**, tách bằng Demucs; lần đầu tải model htdemucs ~80 MB, kết quả được lưu lại để dựng lần sau không tách lại). `--no-voice` chỉ gắn phụ đề + che chữ.
Giọng đọc dài hơn khung thời gian được tăng tốc tối đa 1.3x, rồi mượn tối đa 1 giây khoảng trống sau câu; câu còn tràn sẽ được báo để bạn rút gọn bản dịch.

## Yêu cầu
Cần cài trong nZ System: CaptionVideo (có faster-whisper), VN Speker (có vieneu), VisionAI (model Qwen3-VL).
`nztv info` kiểm tra ffmpeg, Python dùng chung và vị trí các app. Chạy test: `python -m unittest discover -s tests`.

## Hiệu năng (đo trên máy dev, chỉ mang tính tham khảo)
OCR (RapidOCR, chạy CPU) là bước chậm nhất: video dọc 2 phút quét mỗi 0,5 giây (250 khung) mất khoảng 8–10 phút. Khi chỉ cần dải phụ đề
(mặc định), app chỉ quét nửa dưới khung (nhanh hơn khoảng 20%) và dùng lại kết quả cho cả bước lấy câu lẫn bước che chữ.
Chi phí chủ yếu theo số khung hình, nên muốn nhanh hơn hãy tăng `--interval` (vd 1.0).

## Giới hạn (nên biết)
- Chất lượng dịch do Qwen3-VL 4B quyết định: có thể dịch sai từ chuyên ngành (vd 酱油 thành “nước mắm” thay vì “nước tương”) hoặc tiếng lóng;
  hãy dùng `--glossary`, `--context`, hoặc sửa tay (câu sửa được khóa).
- Mô tả cảnh của model nhỏ đôi khi sai chi tiết; nó chỉ là gợi ý ngữ cảnh.
- Che chữ là **vẽ đè** (ô màu/làm mờ), không phục hồi nền; trên nền nhiều chi tiết sẽ thấy khung. Pixel bị che không lấy lại được.
- OCR chỉ nhận chữ Trung ở khung hình lấy mẫu; chữ hiện < 1 giây có thể sót (giảm `--interval`).
- Chất lượng nhận dạng/dịch/giọng đọc phụ thuộc model, nên xem lại `project.json` trước khi dựng.
- Tác vụ đang chạy chưa có nút dừng giữa chừng (đóng cửa sổ bị chặn cho tới khi xong).
