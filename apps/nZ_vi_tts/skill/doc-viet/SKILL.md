---
name: doc-viet
description: >-
  Chuyển văn bản tiếng Việt thành giọng nói (TTS) 100% offline/local ra MP3 bằng VieNeu-TTS (read aloud,
  text to speech, voiceover, 19+ giọng miền Bắc, clone giọng). Dùng khi muốn NGHE/ĐỌC TO văn bản hoặc mở app Đọc Việt.
  KHÔNG dùng khi người dùng bảo "đọc file" để xem/phân tích code hay tài liệu trong chat.
---

# Đọc Việt — TTS tiếng Việt 100% Offline/Local (Giọng miền Bắc)

Chạy **hoàn toàn cục bộ (100% offline)** bằng **VieNeu-TTS v3 Turbo**, không gửi dữ liệu ra ngoài. Công cụ nằm tại `{{VITTS}}` (hoặc lệnh `nz-tts` nếu `bin/` đã có trong PATH).

## 1. Ưu tiên gọi qua MCP `doc-viet`
Nếu MCP `doc-viet` đang bật, ưu tiên gọi trực tiếp:
- **`doc_van_ban(text, speed=1.0, voice="mai_anh", tone="goc", play=True)`** — tạo MP3 chạy nền và tự phát nếu `play=True`.
- **`mo_app_doc()`** — mở giao diện app Đọc Việt để chọn giọng, nghe thử hoặc clone giọng mẫu.

## 2. Xuất file MP3 bằng CLI (khi không dùng MCP)
```powershell
nz-tts read <file.txt|-> -o <out.mp3> --speed 1.1 --voice mai_anh --tone goc --play
nz-tts say "Xin chào các bạn" --voice nam_tram_ma_mi --play
nz-tts voices
```
*(Nếu chưa thêm `bin/` vào PATH, chạy `{{VITTS}}\cli.py` bằng Python dùng chung của nZ System hoặc `.venv` cục bộ.)*

- **`--voice`**: 19 giọng Bắc có sẵn + giọng custom do người dùng tạo:
  - Nổi bật/Custom: `mai_anh` (alias `nu`), `truc_ly_nhanh`, `thien_minh_nhanh`, `nam_tram_ma_mi` (alias `mami`).
  - Nữ Bắc: `truc_ly`, `ngoc_huyen`, `ngoc_linh`, `doan_trang`, `quynh_anh`, `nu_tre_trung`.
  - Nam Bắc: `thien_minh` (alias `nam`), `hai_dang`, `thien_tam_duc`, `minh_duc`, `pham_tuyen`, `thanh_binh`, `quoc_tuan`, `xuan_vinh`, `adam_bua`.
- **`--tone`**: `goc`, `tram`, `ratram`, `cao`, `ratcao`, `am`, `mami`.
- **`--speed`**: `0.5–2.0` (mặc định `1.0`).
- **`-o`**: đường dẫn MP3; **`--play`**: tự phát khi tạo xong.

## 3. Mở app giao diện
Chạy `nz-tts app` hoặc mở **nZ VN Speker** từ nZ System (`{{VITTS}}\app.py`) để nghe thử từng giọng, tạo giọng tùy chỉnh / clone giọng từ mẫu âm thanh 3–10 giây (`data/custom_voices.json`), phân biệt vai nhân vật (`(nam)`, `(nữ)`, `(hệ thống)`...) và xuất MP3.
