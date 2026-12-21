# Bàn giao hiện hành

Cập nhật 2026-12-21 11:27 UTC · A78, thử nghiệm replay offline.
Nhánh phát triển `development/owen-a78-offline` · [PR 10](https://github.com/dquooc/owen-aiomql/pull/10) đang nháp.

## Mốc đã nghiệm thu

[OWE-29](TASKS.md#owe-29) · DONE · Mã `61e611a2f3c5404b618bbc2ee81b7240f2dca69c`.
Dots duyệt diff và log 107/107 test offline chọn lọc trên Python 3.13 với seccomp.
12 test phiên và 95 hồi quy có trùng các đợt trước. OWE-30 công bố, không chạy lại test.
Trong phiên mới phẳng đã có KNOWN, một nến cũ công bố trước khi kết thúc thủ công
có thể được ghi đúng thứ tự. Chỉ số tăng một, mốc đóng giữ nguyên.

## Giới hạn và bước tiếp

- Không bỏ bước, gộp đợt nhiều nến, nhảy khoảng, nhập lịch sử cũ hoặc nhận phiên có fill.
- Cổng chỉ đánh giá với danh mục tươi. ALLOW không tiêu thụ bước mới hay cho phép gửi lệnh.
- Chưa có quyết định tích hợp xử lý bước tiếp theo hoặc cấp lại KNOWN. Giữ chốt UNKNOWN và BREACH.

## Đang rà soát

[OWE-31](TASKS.md#owe-31) · REVIEW · `work-owe31` từ `df02cb149ce1a97f669efbc285989f3b597ead25`.
Ví dụ chỉ đọc cổng khi nến cũ đến trễ, chạy riêng 1/1 ca đạt với seccomp.
Dots đối chiếu diff và log trước khi công bố. Giữ nguyên Readiness v1 và không kết nối MT5.
