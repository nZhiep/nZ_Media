---
ten: V2 - TTS thư viện giọng nhân vật, phát âm tên riêng, cảm xúc & căn thời lượng
trang_thai: xong
uu_tien: 1
thuoc: @muc_tieu/chang-7-ai-viet-mcp-va-studio
---
Đã hoàn tất `CharacterVoiceLibrary`, `apply_pronunciation_dict`, `format_tts_utterance` (ánh xạ cảm xúc → sắc thái A9), `fit_speech_duration` (`0.90×–1.18×` + cảnh báo tràn khung), và nối `--pronunciation-json` + `pronunciations` (`--serve-stdio`) vào `tools/tts_dml.py`.
