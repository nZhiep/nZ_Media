---
ten: V0 - ASR tiếng Việt (hotwords glossary, gắn cờ câu yếu, re-decode & công cụ đo WER)
trang_thai: đang làm
uu_tien: 1
thuoc: @muc_tieu/chang-7-ai-viet-mcp-va-studio
---
Đã hoàn tất SDK `shared_code/nz_media_sdk/vietnamese_ai.py` (`build_asr_hotwords`, `flag_low_confidence_segments`, `redecode_flagged_segments`, `compute_wer`, `compare_asr_models`), CLI `tools/bench_asr_wer.py` (kèm `--self-test`) và unit test offline.
Còn chờ: bộ 5 clip có bản chép tay ngoài Git để đo bảng WER/RTF thật giữa `small-q5`, `large-v3-turbo-q5` và `legacy`.
