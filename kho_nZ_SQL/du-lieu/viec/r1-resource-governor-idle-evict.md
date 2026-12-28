---
ten: R1 - Resource Governor, giải phóng model rảnh, auto-fallback CPU & watchdog tiến trình treo
trang_thai: cần làm
uu_tien: 1
thuoc: @muc_tieu/chang-5-tai-nguyen-va-tai-dai
phu_thuoc: [@viec/r0-resource-monitor]
thu_muc: manager/media_manager, shared_code/nZ_VisionAI, tools
---
Cài đặt cấp phát slot (`gpu_heavy=1`, `gpu_light<=2`, `cpu_worker`), tổng quát hóa cơ chế xả model khi rảnh (`idle_unload_s`) sang `nZ_VisionAI` & ONNX workers, tự lùi CPU chỉ khi `backend=auto` (giữ lỗi rõ khi ép `--backend gpu`), và watchdog dọn cây tiến trình treo.
