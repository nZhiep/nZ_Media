---
ten: GA - Dây chuyền sản xuất tự động 1.0 & tài liệu vận hành/khôi phục
trang_thai: đang làm
uu_tien: 2
thuoc: @muc_tieu/chang-7-ai-viet-mcp-va-studio
---
Đã hoàn thành CLI dây chuyền sản xuất tự động `tools/run_production_pipeline.py`, tài liệu vận hành & khôi phục sự cố [OPERATIONS_GUIDE.md](../../../OPERATIONS_GUIDE.md) (đã gắn vào tab Tài liệu của `manager/` qua `/api/docs/ops_guide`), và kiểm thử tự động đầu-cuối (E2E self-test).

Còn chờ nghiệm thu thực tế ngoài môi trường test:
- Chạy lô sản xuất nhiều giờ qua đêm trên RTX 5060 (theo ngưỡng tải dài của `NZM 0.2`).
- Kiểm chứng cài đặt mới và chạy dây chuyền trên máy Windows trắng hoàn toàn.
