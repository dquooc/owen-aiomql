# Bàn giao hiện hành

Cập nhật 2026-12-21 13:35 UTC · A78, replay offline.
Nhánh `development/owen-a78-offline` · [PR 10](https://github.com/dquooc/owen-aiomql/pull/10) đang nháp.

## Mốc đã nghiệm thu

[OWE-41](TASKS.md#owe-41) · DONE · Mã `76003126143278aed6d24d07bc0851f9a0a4b24e`.
Dots duyệt diff và log 73/73 ca chọn lọc trên Python 3.13 với seccomp, gồm 7 ca mới.
Công bố không chạy lại test. Phiên kiểm tra độ phủ của hai nến và tính lại từ nguồn riêng.
FILLED ghi sổ một lần tại hạn gốc, giữ mốc nến và khóa phiên kể cả các nhánh cũ.

## Giới hạn và bước tiếp

- Nguồn tổng hợp không chứng minh tính đầy đủ. Xem trước không cấp quyền.
- Không cấp lại KNOWN, gửi lệnh hoặc bảo đảm chống trùng xuyên tiến trình.
- [OWE-43](TASKS.md#owe-43) · REVIEW · `work-owe43` từ `40b43ca`. Kết thúc thủ công theo Q05,
  riêng PRICE_IMPROVEMENT_UNSUPPORTED có đủ hai nến. Không mở lại phiên.
  OWE-43b từ `23c17a3` ghi dấu Q05 tường minh sau khi đọc lý do thành công.
  Đạt 79/79 ca chọn lọc (2 mới so với 77). Chờ Dots duyệt, chưa công bố.
