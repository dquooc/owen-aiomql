# Bàn giao hiện hành

Cập nhật 2026-12-21 18:05 UTC · A78, replay offline.
Nhánh `development/owen-a78-offline` · [PR 10](https://github.com/dquooc/owen-aiomql/pull/10) đang nháp.

## Mốc đã nghiệm thu

[OWE-47](TASKS.md#owe-47) · DONE · `a29bb1db68829f521f3843e079e77345371445a1`.
Dots duyệt 1/1 ca chọn lọc trên Python 3.13 với seccomp. BID và ASK công bố đợt liền kề
sau Q05, cả nhánh chính và nhánh cũ vẫn khóa. Không chạy lại test khi công bố.
Mã sản phẩm giữ nguyên tại `4be2db2`.

## Giới hạn và bước tiếp

- Quốc duyệt Q11. [OWE-49](TASKS.md#owe-49) · REVIEW · `work-owe49` từ `ca905ca`.
  OWE-49b từ `2d2f5cc` đối chiếu chính xác danh mục Q05. Đạt 84/84 ca chọn lọc.
  Chờ Dots duyệt, chưa công bố.
- Cấp một lần trong bộ nhớ, chỉ kiểm tra cổng bước liền kề với danh mục tươi.
  Đợt trước lúc kết thúc hoặc thiếu chứng cứ vẫn bị chặn. Không mở khóa nhánh cũ,
  cấp lại KNOWN, tiến mốc, xử lý HOLD/OPEN tiếp theo hay lưu bền.
