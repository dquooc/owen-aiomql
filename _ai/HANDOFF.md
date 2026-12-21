# Bàn giao hiện hành

Cập nhật 2026-12-21 11:42 UTC · A78, replay offline.
Nhánh `development/owen-a78-offline` · [PR 10](https://github.com/dquooc/owen-aiomql/pull/10) đang nháp.

## Mốc đã nghiệm thu

[OWE-35](TASKS.md#owe-35) · DONE · Mã `2a8ea23ada64de323f8952122fa80b75db3a8cd6`.
Dots duyệt diff và log 58/58 ca chọn lọc trên Python 3.13 với seccomp.
Có 3 ca mới và 55 ca trùng đợt trước. OWE-36 chỉ công bố, không chạy lại test.

Báo cáo chỉ đọc trả trạng thái và lý do. NON_HOLD chỉ cho biết có đề xuất chưa xét
rủi ro. Đọc không tiến mốc, ghi lịch sử, tạo pending, intent hay fill.

## Giới hạn và bước tiếp

- Phiên mới phẳng sau NO_FILL thủ công. HOLD phải tự xác minh khi ghi, mỗi bước một lần.
  Khóa chỉ có hiệu lực trong phiên, không lưu bền.
- OPEN chưa được duyệt. Giữ mốc khi thiếu bằng chứng hoặc bị từ chối.
- Giữ chốt UNKNOWN và BREACH, không cấp lại KNOWN. Chờ quyết định trước khi nối OPEN.
