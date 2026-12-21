# Bàn giao hiện hành

Cập nhật 2026-12-21 11:17 UTC · Giai đoạn A78, mô phỏng offline và kiểm chứng replay.
Nhánh phát triển `development/owen-a78-offline`.
Mã đã nghiệm thu và công bố `53f59a876926647f98d68f4f8a4914308de22799`.
[PR 10](https://github.com/dquooc/owen-aiomql/pull/10) đang nháp, chưa hợp nhất.

## Mốc đã xác minh

OWE-25 đối chiếu lịch công bố A62. OWE-26 đã xác minh ref và PR.
Dots duyệt 75/75 test chọn lọc trên Python 3.13, dữ liệu tổng hợp, chặn mạng.
[Bằng chứng và phạm vi](TASKS.md#owe-25). Lịch khớp không chứng minh cùng giá, cùng lần chạy hay đủ dữ liệu.

## Đang bàn giao

- [OWE-27](TASKS.md#owe-27) · REVIEW · Codex `01a2984a-7344-70b6-9f4f-d3e06aa85434`.
  Nhánh riêng `work-owe27`, cha `53f59a8`, commit cục bộ `5772dbd4757dfaea6c55cfaf9b0b5ab64d528362`.
  Codex báo 105/105 test chọn lọc, chưa nghiệm thu, chưa đẩy.
- [OWE-DOC-01](TASKS.md#owe-doc-01) · REVIEW · ID Codex `OWE-DOC-01`.
  Nhánh `docs/owe-doc-01`, cùng cha `53f59a8`. Chỉ kiểm tài liệu, không chạy chương trình.

## Điểm nghẽn và bước tiếp

- Dots rà soát hai nhánh riêng. Nếu một nhánh đã công bố, kiểm tra lại cha trước khi tích hợp nhánh kia.
  Không đẩy đè hoặc đánh mất OWE-27. Sau nghiệm thu cập nhật TASKS rồi ghi đè tệp này.
- Xác minh cách ghi dấu tuần tự sau NO_FILL cho phiên mới. Mã đã công bố chưa tiến mốc.
  Chưa có căn cứ khôi phục phiên cũ. Thiếu tiền nhiệm vẫn có thể chặn luồng.
- Chưa có quy tắc cấp lại KNOWN. Giữ chốt UNKNOWN và BREACH. Không nối MT5 hoặc chạy thật.
