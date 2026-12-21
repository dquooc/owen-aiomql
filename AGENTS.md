# Quy ước làm việc với Owen-AIOMQL

## Mốc đối chiếu

A78.3c đã được nghiệm thu tại `c9310731dafa0e0647021e1a3fd1d28cc621e85d`.
Khi xác minh kịch bản chờ, giữ quyết định gốc và kiểm tra bằng chứng A64
trên intent đã cung cấp. Không dựng lại intent hoặc bỏ qua xác minh.

## Phạm vi offline

- Chỉ dùng dữ liệu tổng hợp và kiểm thử chọn lọc trong `tests/offline` bằng
  Python 3.13 với mạng bị chặn. Không chạy pytest toàn repo hoặc fixture live.
- Không kết nối MT5, SDK gốc, broker, tài khoản thật hay demo, cơ sở dữ liệu
  dự án hoặc hệ thống sản xuất. Không gửi lệnh hoặc chạy migration.
- Giữ nguyên chiến lược, Readiness v1 và các hợp đồng đã nghiệm thu trong
  phạm vi này. Dùng tham số tường minh cho thời gian và chi phí mô phỏng.
- Làm việc trên nhánh riêng. Chỉ đẩy thay đổi đã được duyệt đúng phạm vi.

## Mã nguồn và kiểm thử

Giữ API cũ. Viết mã đơn giản, dùng tên nghiệp vụ mới bằng tiếng Việt không
dấu khi phù hợp. Viết chú thích và docstring bằng tiếng Việt có dấu.
Viết test tái hiện trước khi sửa, chạy lại các module liên quan và kiểm tra
`git diff --check`. Báo rõ lệnh đã chạy, kết quả và giới hạn còn lại.
