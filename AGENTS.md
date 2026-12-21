# Làm việc với Owen-AIOMQL

Dots quản lý, giao việc, rà soát và nghiệm thu. Codex thực hiện, kiểm thử và báo cáo.
Quyết định ngoài phạm vi đã duyệt thuộc chủ dự án.

## Trước khi làm

1. Đọc [quy tắc](_ai/RULES.md) rồi [bàn giao](_ai/HANDOFF.md).
2. Xác minh nhánh, HEAD, trạng thái Git và commit cha được giao.
3. Đọc [quyết định liên quan](_ai/DECISIONS.md) rồi [công việc](_ai/TASKS.md).
4. Chốt phạm vi tệp, phụ thuộc và tiêu chí. Chỉ mở nguồn, test và tài liệu cần thiết.
5. Xem [lộ trình](_ai/ROADMAP.md) khi cần định hướng. Tài liệu kỹ thuật ở `docs/`.

## Rào an toàn và quy trình

- Giữ A78.3c tại `c9310731dafa0e0647021e1a3fd1d28cc621e85d`.
  Giữ quyết định gốc, kiểm tra đủ bằng chứng A64 trên intent đã có, không dựng lại intent.
- Chỉ mô phỏng offline với thời gian và chi phí tường minh. Không kết nối MT5, SDK gốc,
  môi giới, tài khoản thật hoặc demo, DB dự án hay production. Không gửi lệnh hoặc chạy migration.
- Giữ API cũ, chiến lược, Readiness v1 và hợp đồng đã nghiệm thu. Viết mã đơn giản.
  Ưu tiên tên nghiệp vụ mới tiếng Việt không dấu, chú thích và docstring có dấu.
- Viết test tái hiện trước khi sửa. Dùng Python 3.13, dữ liệu tổng hợp, chặn mạng,
  chọn test và hồi quy trong `tests/offline`. Không quét pytest toàn repo hoặc chạy fixture live.
- Kiểm tra `git diff --check`. Gửi diff, lệnh, log, kết quả và giới hạn cho Dots.
- Sau nghiệm thu, cập nhật TASKS rồi ghi đè HANDOFF theo điều phối của Dots.
  Chỉ đẩy đúng thay đổi đã duyệt lên nhánh riêng. Không merge main hoặc force push.
