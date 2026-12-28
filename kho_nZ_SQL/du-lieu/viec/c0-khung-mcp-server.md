---
ten: C0 - Khung MCP Server hợp nhất (nzm-mcp.bat, AI Control, khóa đường dẫn)
trang_thai: xong
uu_tien: 2
thuoc: @muc_tieu/chang-7-ai-viet-mcp-va-studio
---
Xây dựng `manager/media_manager/mcp_server.py` (stdio, `MCPServer`) và shim tương đối `bin/nzm-mcp.bat`.
Tích hợp công tắc `data/_system/ai_control.json`, khóa đường dẫn `_guard_path()` chống path traversal và kết nối `ResourceGovernor` + `ProductionQueue`.
