# Bàn giao hiện hành

Cập nhật 2026-12-21 13:12 UTC · A78, replay offline.
Nhánh `development/owen-a78-offline` · [PR 10](https://github.com/dquooc/owen-aiomql/pull/10) đang nháp.

## Mốc đã nghiệm thu

[OWE-37](TASKS.md#owe-37) và OWE-37b · DONE · Q10 tại `986e6856b1b3104cd0a03b081a904a6b848dd4e2`.
Dots duyệt cả hai diff và log. Đạt 96/96 ca chọn lọc với Python 3.13 và seccomp,
gồm 11 ca mới. Không cộng lại 92 ca trước. OWE-38 công bố, không chạy lại test.

Trong phiên phẳng sau NO_FILL thủ công, có thể gắn một pending OPEN cùng mốc mới
sau khi xác minh đầy đủ. Giữ RiskPolicy gốc trên mọi nhánh. Từ chối thì giữ mốc.

## Giới hạn và bước tiếp

- Chỉ trong bộ nhớ phiên. Không khớp, quyết toán, ghi phí, gửi lệnh hay cấp lại KNOWN.
- [OWE-39](TASKS.md#owe-39) · REVIEW · `work-owe39` từ `d942a38`. Gắn nguồn tổng hợp một lần,
  chỉ xem trước A65. Đạt 80/80 ca chọn lọc (5 mới). Chờ Dots duyệt diff và log.
  Chưa công bố. Nếu quyết toán sau này phải tính lại độc lập.
