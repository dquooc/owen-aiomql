# Bàn giao hiện hành

Cập nhật 2026-12-21 13:44 UTC · A78, replay offline.
Nhánh `development/owen-a78-offline` · [PR 10](https://github.com/dquooc/owen-aiomql/pull/10) đang nháp.

## Mốc đã nghiệm thu

[OWE-47](TASKS.md#owe-47) · DONE · `a29bb1db68829f521f3843e079e77345371445a1`.
Dots duyệt 1/1 ca chọn lọc trên Python 3.13 với seccomp. BID và ASK công bố đợt liền kề
sau Q05, cả nhánh chính và nhánh cũ vẫn khóa. Không chạy lại test khi công bố.
Mã sản phẩm giữ nguyên tại `4be2db2`.

## Giới hạn và bước tiếp

- Đang chờ Quốc duyệt việc tiếp nối thủ công sau NO_FILL của OPEN mới.
- Giữ khóa phiên, không tự cấp KNOWN hoặc lưu bền. Xem trước không cấp quyền.
