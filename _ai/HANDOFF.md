# Bàn giao hiện hành

Cập nhật 2026-12-21 13:43 UTC · A78, replay offline.
Nhánh `development/owen-a78-offline` · [PR 10](https://github.com/dquooc/owen-aiomql/pull/10) đang nháp.

## Mốc đã nghiệm thu

[OWE-45](TASKS.md#owe-45) · DONE · `eb27a76b3177151508524bdeb6118f46deeb190b`.
Dots duyệt 1/1 ca tích hợp, sáu phiên độc lập trong cùng tiến trình (Python 3.13, seccomp).
Đầu ra công khai của từng nhánh FILLED và NO_FILL nhất quán khi chạy lại và khi đổi giá
nến công bố sau hạn. Không chạy lại khi công bố. Mã sản phẩm vẫn ở `4be2db2`.

## Giới hạn và bước tiếp

- Nguồn tổng hợp không chứng minh tính đầy đủ. Xem trước không cấp quyền.
- Sau khi kết thúc OPEN mới, phiên vẫn khóa. Không tự cấp KNOWN hoặc lưu bền.
- Dots xem xét phạm vi tiếp theo sau NO_FILL. Chưa duyệt mở lại phiên.
- [OWE-47](TASKS.md#owe-47) · REVIEW · `work-owe47` từ `f475869`. Đạt 1/1 ca chọn lọc.
  Đợt liền kề công bố sau Q05 vẫn bị khóa trên cả hai nhánh. Chưa công bố thay đổi.
