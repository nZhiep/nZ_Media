---
ten: nz_recipe: JSON Schema, parser, dry-run, preview frame N
trang_thai: xong
uu_tien: 2
nguoi_lam: @nguoi/claude
thuoc: @muc_tieu/chang-2-am-thanh
phu_thuoc: [@viec/a-core]
thu_muc: nZ_Media/crates/nz_recipe
---
# Việc
Đọc recipe.json, kiểm bằng JSON Schema, báo lỗi rõ theo đường dẫn trường.

# Gồm
- Đăng ký op theo tên (crop, color, caption_karaoke, audio_voice_polish, audio_bgm_ducking...) để hai nửa cắm op vào.
- dry-run: in báo cáo (độ dài, LUFS trước/sau, số đoạn cắt) không ghi file.
- preview frame N: xuất một khung PNG để AI tự kiểm bố cục.

# Xong khi
Recipe mẫu trong CONTRACT.md chạy được dry-run.
