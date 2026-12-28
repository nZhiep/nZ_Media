---
ten: nz_videoio_mf: tinh chỉnh chất lượng H.264 (rate control chất lượng, High Profile, B-frames, GOP) cho cả CPU và phần cứng
trang_thai: chờ
uu_tien: 4
nguoi_lam: @nguoi/antigravity
thuoc: @muc_tieu/chang-4-v2-gpu-mo-rong
thu_muc: crates/nz_videoio_mf
---
Mục 4 của ROADMAP_V2: thử `AVEncCommonRateControlMode_Quality`/`AVEncCommonQuality`, `AVEncH264CABACEnable`, `AVEncMPVDefaultBPictureCount`, `AVEncMPVGOPSize`, profile High; đo PSNR/SSIM trên cùng bitrate với cấu hình hiện tại, cho cả MFT phần mềm và phần cứng (NVENC/AMF/QuickSync khác nhau, chỉ đặt thuộc tính mà MFT hỗ trợ, có kiểm tra). Mặc định chỉ đổi khi cải thiện đo được; ghi số vào `nhat_ky`.
