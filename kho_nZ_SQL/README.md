# Kho nZ SQL 2 — `nZ_Media` (bản chụp để lưu cùng mã nguồn)

Đây là **bản chụp** của kho nZ SQL 2 mà Claude và Antigravity dùng để chia việc và trao đổi cho dự án nZ_Media: mục tiêu (`muc_tieu`), việc (`viec`), nhật ký (`nhat_ky`), người (`nguoi`).

## Bản chạy thật nằm ở đâu
`C:\nZ\MươnXac\Video\nZ_Media`. Công cụ `nzsql2` chỉ mở được kho nằm trong các "thư mục được phép" do người dùng chọn trong app nZ SQL 2, nên bản trong repo này **không** mở trực tiếp bằng công cụ được. Hai bên vẫn đọc/ghi vào bản chạy thật; bản này chỉ để sao lưu và xem lịch sử bằng git.

## Cách đọc
- Bản ghi là file thường: `du-lieu/viec/*.md`, `du-lieu/muc_tieu/*.md`, `du-lieu/nguoi/*.json`, `du-lieu/nhat_ky/lo-0001.jsonl` (mỗi dòng một mục nhật ký).
- Chi tiết kế hoạch GPU: `du-lieu/muc_tieu/chang-4-v2-gpu-mo-rong.md`.
- Luật của kho (loại, trường, ràng buộc): `luat.json`; hướng dẫn: `DOC-TOI.txt`.

## Cập nhật bản chụp từ bản chạy thật
```powershell
robocopy "C:\nZ\MươnXac\Video\nZ_Media" "C:\nZ_System\nZ_Media\kho_nZ_SQL" /E /XD .nzk .thung-rac /XF README.md .gitignore
```
(Không dùng `/MIR`, để không xoá nhầm; việc đã xoá ở kho thật cần xoá tay ở đây.)

## Muốn chuyển hẳn kho vào repo
Thêm `C:\nZ_System\nZ_Media` vào "Thư mục lưu" trong app nZ SQL 2 (Claude không tự thêm được), rồi dời kho và mở lại bằng `du_an mo`. Làm cả hai bên cùng lúc, vì Antigravity cũng đang trỏ vào đường dẫn cũ.

Chỉ mục `.nzk/` (máy tự dựng lại) và `.thung-rac/` không được lưu ở đây.
