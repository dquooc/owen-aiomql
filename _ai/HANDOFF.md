# Bàn giao hiện hành

Cập nhật 2026-12-21 11:36 UTC · A78, thử nghiệm replay offline.
Nhánh phát triển `development/owen-a78-offline` · [PR 10](https://github.com/dquooc/owen-aiomql/pull/10) đang nháp.

## Mốc đã nghiệm thu

[OWE-31](TASKS.md#owe-31) · DONE · Tài liệu `348de3fa9e7dbe820856941be212e84a6ec8dceb`.
Dots duyệt diff và log ví dụ đọc cổng khi nến cũ đến trễ. Ca riêng đạt 1/1 trên Python 3.13.5
với seccomp, đã nằm trong nhóm 107 test. OWE-32 chỉ công bố tài liệu, không chạy lại test.

[OWE-29](TASKS.md#owe-29) · DONE · Mã `61e611a2f3c5404b618bbc2ee81b7240f2dca69c`.
Dots duyệt diff và log 107/107 test offline chọn lọc trên Python 3.13 với seccomp.
12 test phiên và 95 hồi quy có trùng các đợt trước. OWE-30 công bố, không chạy lại test.
Trong phiên mới phẳng đã có KNOWN, một nến cũ công bố trước khi kết thúc thủ công
có thể được ghi đúng thứ tự. Chỉ số tăng một, mốc đóng giữ nguyên.

## Giới hạn và bước tiếp

- Không bỏ bước, gộp đợt nhiều nến, nhảy khoảng, nhập lịch sử cũ hoặc nhận phiên có fill.
- Cổng chỉ đánh giá với danh mục tươi. ALLOW không tiêu thụ bước mới hay cho phép gửi lệnh.
- [OWE-33](TASKS.md#owe-33) · REVIEW · `work-owe33` từ `e6d177f`. Q09 cho phép xử lý HOLD thủ công.
- 55/55 ca offline chọn lọc đạt với Python 3.13 và seccomp. Chờ Dots duyệt diff và log.
  OWE-33b từ `fddecc2` dùng mốc HOLD chung trong phiên. Chỉ nhánh đã ghi được xét bước kế tiếp.
- Chưa xử lý non-HOLD hoặc cấp lại KNOWN. Giữ chốt UNKNOWN và BREACH.
