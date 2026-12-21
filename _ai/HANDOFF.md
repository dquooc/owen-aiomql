# Bàn giao hiện hành

Cập nhật 2026-12-21 13:38 UTC · A78, replay offline.
Nhánh `development/owen-a78-offline` · [PR 10](https://github.com/dquooc/owen-aiomql/pull/10) đang nháp.

## Mốc đã nghiệm thu

[OWE-43 và 43b](TASKS.md#owe-43) · DONE · `23c17a3` → `4be2db22bd54a9861460b55636265a2b19b34ab9`.
Dots duyệt 79/79 ca chọn lọc Python 3.13 với seccomp, gồm 2 ca mới so với 77.
Công bố không chạy lại test. Q05 chỉ kết thúc thủ công PRICE_IMPROVEMENT_UNSUPPORTED
khi đủ hai nến tại hạn gốc. Ghi dấu sau khi đọc lý do, giữ sổ và mốc, khóa phiên.

## Giới hạn và bước tiếp

- Nguồn tổng hợp không chứng minh tính đầy đủ. Xem trước không cấp quyền.
- Không mở lại phiên, cấp lại KNOWN hoặc bảo đảm chống trùng xuyên tiến trình.
- [OWE-45](TASKS.md#owe-45) · REVIEW · `work-owe45` từ `14d6b96`. Đạt 1/1 ca tích hợp
  qua API công khai cho cả FILLED và NO_FILL. Chờ Dots duyệt, chưa công bố.
