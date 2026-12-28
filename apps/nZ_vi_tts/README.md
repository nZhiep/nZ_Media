# nZ VN Speker – app đọc văn bản tiếng Việt (local, miễn phí)

![logo](assets/logo.png)

## Cài đặt nhanh (Windows 10/11)

Tải **`nZ-VN-Speker-Setup-1.0.0.exe`** ở mục [Releases](https://github.com/nZhiep/nZ_vi_tts/releases), bấm đúp để cài (không cần quyền admin, không cần cài Python). Dữ liệu người dùng (cài đặt, từ điển, cache, mp3 đã xuất) nằm ở `%APPDATA%\nZ VN Speker` và **được giữ lại khi gỡ app**. Cần Microsoft Edge WebView2 Runtime (Windows 11 có sẵn; Windows 10 thường có cùng Edge).

Tự đóng gói: `build_installer.bat` (cần Python và Inno Setup 6: `winget install JRSoftware.InnoSetup`).

---

*Phần dưới là cách chạy từ mã nguồn.*

Dùng giọng edge-tts (Microsoft Neural: Hoài My – nữ, Nam Minh – nam). **Cần internet** khi tạo giọng mới (đoạn đã có trong `cache/` thì đọc lại không cần mạng).

## Chạy trên máy mới

1. Cài Python 3.10+ từ https://www.python.org/downloads/ (tick **Add python.exe to PATH**).
2. Giải nén thư mục `vi-tts` ở bất kỳ đâu.
3. (Tuỳ chọn, dùng với Claude) bấm đúp `install.bat`: tự cài thư viện thiếu, cài skill `doc-viet` và đăng ký MCP server cho Claude Desktop. Sau đó **thoát hẳn Claude Desktop rồi mở lại**.
4. Bấm đúp **`Doc Viet.lnk`** (tạo bằng `powershell -ExecutionPolicy Bypass -File make_shortcut.ps1`, thêm `-Desktop` để tạo ra Desktop; có icon, không hiện console) hoặc `start.bat` → mở **cửa sổ app Đọc Việt** (pywebview; lần đầu tự cài). Nếu máy không có WebView2 thì tự mở bằng trình duyệt tại http://127.0.0.1:8765. Mở lại app khi bản cũ đang chạy thì bản mới tự thay bản cũ.
   - Dùng trình duyệt thay cửa sổ: `py app.py --browser`. Chạy thẳng server: `py server.py`.

Thư viện thiếu (edge-tts, miniaudio, lameenc, pywebview, mcp) **tự được cài** ở lần chạy đầu (`deps.py`); nếu thất bại sẽ in lệnh pip để chạy tay: `py -m pip install -r requirements.txt`.

Đổi thư mục dự án thì chạy lại `py setup_claude.py`.

## Dùng app

Dán/mở văn bản, chọn giọng + sắc thái, chỉnh tốc độ, bấm Đọc. Nền xanh = đoạn đã tải. Lưu mp3 ở ô "Lưu file" (chọn tốc độ riêng).

Tiền tố giọng: `(nam)`, `(nữ)`, `(chung)` hoặc tiền tố tự tạo; đặt ở đầu dòng hoặc giữa dòng, có hiệu lực đến tiền tố kế tiếp/hết dòng và không bị đọc ra.

Từ điển đọc (khối bên phải): luật thay thế của bạn (vd `500/500` → `500 trên 500`), bộ chuẩn hóa dựng sẵn bật/tắt từng nhóm, và bỏ qua các câu chỉ có ký hiệu như `+-\\\`. Cấu trúc file: `docs/DINH-DANG-TU-DIEN.md`. File tiền tố: `docs/DINH-DANG-TIEN-TO.md`.

## CLI

```
py cli.py read file.txt -o out.mp3 --speed 1.3 --voice nu --tone goc
py cli.py say "Xin chào" --play
py cli.py app
py cli.py voices
```

CLI/MCP chưa hỗ trợ tiền tố giọng (chỉ app), nhưng dùng chung **từ điển đọc** (`data/rules.json`).

## Hậu kỳ âm thanh: luồng hiện tại hoặc nzm (mới)

Sau khi tạo giọng (đã chỉnh pitch/tốc độ/vang), mỗi đoạn đi qua một trong hai luồng hậu kỳ:

| `post_engine` | Làm gì |
|---|---|
| `classic` (mặc định) | Luồng cũ thuần Python: chuẩn hóa đỉnh 0.92, cắt lặng theo khối. |
| `nzm` | Luồng mới bằng `nzm` (nZ_Media, Rust): cắt lặng (rút quãng nghỉ dài còn ≤350 ms, giữ đệm 80 ms) → EQ giọng → nén → chuẩn hóa **-16 LUFS** → limiter -1,5 dB. Độ lớn đều giữa các đoạn (độ lệch giữa các đoạn ~0,3 dB, luồng cũ ~1,6 dB), đổi lại chậm hơn ~100 ms/đoạn. |

Chọn ở ô **Hậu kỳ** trên thanh đầu của app (lưu vào `data/settings.json`, khóa `post_engine`), hoặc `py cli.py read bai.txt --post nzm`, hoặc biến môi trường `NZ_TTS_POST=nzm` (thắng cài đặt đã lưu). MCP `doc-viet` theo cài đặt đã lưu. Đoạn tạo theo luồng nzm được cache riêng (khóa `+nzm`), nên đổi qua lại không lẫn và cache cũ vẫn dùng được.

nzm là thư viện dùng chung `nz-media` của nZ System (ở `shared\nz_media`): cài app này với thành phần **Hậu kỳ âm thanh nzm** (mặc định bật) là nzm tự được cài kèm; hoặc cài riêng `nz runtime install nz-media`; hoặc đặt `NZM_EXE` trỏ tới nzm.exe. Chưa cài thì ô chọn nzm bị khóa; nzm lỗi giữa chừng thì đoạn đó tự dùng luồng hiện tại, không làm hỏng việc xuất. Mức to nhỏ chỉnh bằng `NZ_TTS_LUFS` (mặc định -16; vd `-14` to hơn). Test: `py -m unittest tests.test_nzm_post -v`.

## Thư mục

- `app.py` cửa sổ app; `server.py` server + TTS + export; `textnorm.py` từ điển/chuẩn hóa; `nzm_post.py` hậu kỳ bằng nzm (luồng mới, có công tắc); `static/index.html` giao diện; `cli.py`; `mcp_server.py`; `deps.py`; `setup_claude.py`
- `data/` cài đặt (`settings.json`, `rules.json`) — đi theo thư mục, chép sang máy khác được
- `cache/` âm thanh đã tạo (giữ để khỏi tạo lại), `output/` file mp3 đã xuất, `samples/` mẫu sắc thái giọng
- `skill/doc-viet/SKILL.md` mẫu skill (`{{VITTS}}` được thay bằng đường dẫn thật)

## Lưu ý

- Cài đặt trong app (tiền tố tự tạo, giọng, tốc độ) giờ lưu ở `data/settings.json`, đi theo thư mục. Bản trước lưu trong trình duyệt: muốn mang sang thì bấm ⬇ Xuất ở khối tiền tố trên bản cũ rồi ⬆ Nhập trong app mới.
- Văn bản được gửi tới dịch vụ TTS của Microsoft.
- Quá nhiều luồng song song có thể bị giới hạn (lỗi 1006): hạ `--workers` / ô luồng trong app.
