# Bàn giao hiện hành

Cập nhật 2026-12-21 13:08 UTC · A78, replay offline.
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
- [OWE-37](TASKS.md#owe-37) · REVIEW · Q10 từ `d1c3e39`. Giữ chốt UNKNOWN và BREACH.
  Nhánh `work-owe37`, gắn OPEN thủ công trong bộ nhớ. OWE-37b từ `98d4a99` giữ nguyên chính sách.
  96/96 ca chọn lọc đạt (4 thêm sau 92 ca).
  Chờ Dots duyệt diff và log. Chưa công bố, chưa nối khớp hoặc quyết toán pending mới.
