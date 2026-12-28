<p align="center"><img src="assets/logo_256.png" width="160" alt="nZ_CaptionVideo"></p>

# nZ_CaptionVideo

Tự động nhận dạng lời nói trong video (tiếng Việt) → tạo phụ đề → lồng vào video.
Âm thanh luôn được **chép nguyên bản gốc** (không nén lại).

> Phiên bản **1.0.0**. Xem `DESIGN.md`, `PROGRESS.md`.

## Cài đặt (người dùng)
Tải **nZ_CaptionVideo-x.y.z-Setup.exe** ở trang [Releases](https://github.com/nZhiep/nZ_CaptionVideo/releases) và chạy —
không cần cài Python hay thư viện gì thêm. Máy có card NVIDIA: app sẽ đề nghị tải **gói GPU** (~1,2 GB, một lần).
Log của app: `%LOCALAPPDATA%\nZ_CaptionVideo\logs\app.log`.

## Chạy từ mã nguồn (lập trình)
Chạy `setup.bat` (tự cài thêm thư viện GPU nếu máy có card NVIDIA), sau đó:
```
nzcap info
```
Trên máy RTX 4060/5060, dòng "CUDA cho nhận dạng" phải báo có thiết bị, và các dòng NVENC phải báo `OK`.

## Mở app
Bấm đúp **nZ_CaptionVideo** trên Desktop (hoặc `nZ_CaptionVideo.bat`). Lối tắt Desktop tạo bằng `make_shortcut.ps1`.

1. **Mở video** (hoặc kéo thả video vào khung hình).
2. **Tự động tạo phụ đề** — chạy nền, có thanh tiến độ, bấm Hủy được.
3. Xem thử: phím Space phát/dừng. Chữ trong khung xem trước vẽ bằng đúng bộ máy lúc xuất.
4. Chỉnh **Kiểu chữ** (tab bên phải). **Kéo chuột trên khung hình** để đặt vị trí chữ.
5. Sửa phụ đề ở danh sách dưới: chọn câu → sửa chữ / thời gian / loại → Ctrl+Enter.
   Tách tại con trỏ, gộp với câu sau, xóa, tìm & thay tất cả.
6. **Xuất video** (Ctrl+E) — khắc chữ hoặc phụ đề rời; âm thanh giữ nguyên.

Mọi thứ tự lưu vào `<tên video>.nzcap.json`; mở lại video là có lại phụ đề đã sửa và kiểu chữ.

## Dùng bằng dòng lệnh
```
nzcap run video.mp4                                  tự động A→Z, xuất video_caption.mp4 + .srt + .ass
nzcap run video.mp4 --mode karaoke --preset karaoke  chữ tô màu theo lời đọc
nzcap render video.mp4 --mode word --preset tiktok   đổi kiểu và xuất lại (không nhận dạng lại)
nzcap run video.mp4 --soft -o out.mkv                phụ đề rời, không mã hóa lại hình
nzcap render video.mp4 --engine nzm                  khắc chữ bằng nzm (GPU D3D11 + H.264 phần cứng, MP4)
nzcap run video.mp4 --hotwords "Hà Nội, PhoWhisper, YouTube"   giúp nghe đúng tên riêng
```

### Bộ dựng video (`--engine` / `NZ_CAPTION_ENGINE`)
- `classic` (mặc định): khắc phụ đề ASS qua FFmpeg/libass — đủ cả 5 cách hiện chữ, mọi hiệu ứng ASS, HEVC/AV1/MKV và `--copy-audio`.
- `nzm`: dựng khung + khắc chữ trên GPU bằng `nzm` (`nZ_Media`, cài qua `nz runtime install nz-media` hoặc đặt `NZM_EXE`) — hỗ trợ MP4 H.264 (chuẩn YouTube), chữ căn giữa, cách hiện `line`/`karaoke`/`single`. Ngoài phạm vi này app tự động lùi sang `classic` kèm ghi chú.

### Cách hiện chữ (`--mode`)
`line` hiện cả câu · `word` hiện dần từng từ · `karaoke` tô màu theo lời · `char` gõ từng chữ · `single` từng từ một, chữ to

### Kiểu chữ
- Mẫu có sẵn (`--preset`): `classic`, `movie`, `tiktok`, `news`, `karaoke`
- Chỉnh lẻ: `--font "Arial" --size 60 --color "#FFFFFF" --highlight "#FFD400" --upper --box --anim fade|pop`
- Vị trí tự do: `--pos 50,85` (theo % chiều ngang, chiều dọc)
- File kiểu riêng: `--style mystyle.json`; font riêng: `--fonts-dir fonts`

### Nhạc nền và lời bài hát (M2)
App tự phân biệt **lời nói / lời bài hát / đoạn chỉ có nhạc** và tự tách giọng khỏi nhạc nền khi nhạc nhiều.
```
--lyrics skip|keep|mark     lời bài hát: bỏ qua (mặc định) | giữ | giữ + chữ nghiêng + ♪
--music-text drop|keep      chữ nằm trên đoạn chỉ có nhạc (thường là chữ bịa): bỏ (mặc định) | giữ
--separate auto|on|off      tách giọng (Demucs) trước khi nhận dạng; auto = khi nhạc nền >= 30%
--classify auto|on|off      nhận diện lời hát / nhạc
```
`--lyrics` và `--music-text` áp dụng lúc xuất, nên đổi qua lại không phải nhận dạng lại.
Trên CPU, `auto` chỉ tự tách giọng cho video <= 10 phút (tách giọng bằng CPU rất chậm).

### Mô hình
Mặc định: GPU → `large-v3`, CPU → `small`. Đổi bằng `--model medium`, `--model large-v3-turbo`, …
Kết quả nhận dạng được lưu ở `<tên video>.nzcap.json`, nên đổi kiểu chữ không phải nhận dạng lại.

## Tạo video thử
```
.venv\Scripts\python.exe tools\make_sample.py samples
nzcap run samples\test_vi.mp4
```

## Đóng gói & phát hành
- Đóng gói: `python -m PyInstaller packaging/nZ_CaptionVideo.spec --noconfirm --distpath dist --workpath build/pyi`
- File cài: Inno Setup 6 — `iscc /DAppVersion=1.0.0 packaging\installer.iss` → `release/`
- Tự động: đổi `APP_VERSION` trong `nzcap/config.py`, sửa `packaging/RELEASE_NOTES.md`, rồi gắn tag `vX.Y.Z` và push —
  GitHub Actions (`.github/workflows/release.yml`) đóng gói, tự kiểm tra, tạo file cài và đăng lên Releases.
- Kiểm tra bản đóng gói: `nZ_CaptionVideo.exe --selftest video.mp4 out.mp4 --model tiny --log test.log`
