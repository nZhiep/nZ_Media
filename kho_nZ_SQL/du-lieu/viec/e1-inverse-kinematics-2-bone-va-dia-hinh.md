---
ten: E1 - Inverse Kinematics 2-bone, thích ứng địa hình & khóa đồng thời 2 chân trụ
trang_thai: xong
uu_tien: 2
thuoc: @muc_tieu/chang-7-ai-viet-mcp-va-studio
---
Đã triển khai bộ giải 2-bone analytical IK trong `crates/nz_animation/src/skeleton.rs` (`IkChain`, `Terrain`, `IkTarget`, `bend=±1`, kẹp quá tầm/gần 0, giới hạn góc khớp, lan truyền xương con/cháu), cho phép khóa đồng thời 2 chân trụ (`locks: Vec<Lock>`, kiểm tra chồng lấn theo từng xương) và hòa trộn neo chân mượt trong `crates/nz_timeline/src/actors.rs`.
Đã biên dịch lại `dist/nzm.exe` (SHA-256: `A8EBAC1F39D2143BB8E42E95004DE253ED5A13F6E7419FDE6279B518F462A8F9`) và kiểm thử **325/325 passed** (1 ignored).
