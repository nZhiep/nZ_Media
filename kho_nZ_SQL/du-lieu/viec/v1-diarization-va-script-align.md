---
ten: V1 - Diarization nhẹ không-PyTorch & căn chỉnh lời thoại theo kịch bản gốc
trang_thai: xong
uu_tien: 1
thuoc: @muc_tieu/chang-7-ai-viet-mcp-va-studio
---
Đã hoàn tất `diarize_segments_lightweight` (thuần `wave` + `numpy`, phân cụm cosine xác định `SPK_0`, `SPK_1`...) và `align_transcript_to_script` (DP đơn điệu giữ nguyên mốc thời gian, sửa lỗi tên riêng/dấu tiếng Việt).
