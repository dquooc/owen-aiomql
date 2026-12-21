# Bàn giao hiện hành

Cập nhật 2026-12-21 11:21 UTC · A78, thử nghiệm replay offline.
Nhánh phát triển `development/owen-a78-offline` · [PR 10](https://github.com/dquooc/owen-aiomql/pull/10) đang nháp.

## Mốc đã nghiệm thu

[OWE-27/27b](TASKS.md#owe-27) · DONE · Mã `42ef1cbdce84ec4b68614f34b1cb308ec88d798f`.
Dots đã duyệt diff và log 106/106 test chọn lọc trên Python 3.13 với seccomp.
Chỉ thử phiên mới phẳng có KNOWN. Cổng kiểm tra đúng bước kế tiếp theo chỉ số,
không tự xử lý bước mới. Một đợt nến cũ không tăng mốc đóng vẫn chặn luồng.

## Bước tiếp

[OWE-29](TASKS.md#owe-29) · READY · ID Codex `OWE-29`.
Tạo nhánh riêng từ HEAD tài liệu OWE-28 sau khi xác minh GitHub.
Ghi dấu một nến cũ công bố trước khi kết thúc thủ công, giữ mốc và tiến chỉ số.
Không gộp, bỏ bước, nhảy mốc hoặc thay đổi chính sách rủi ro.

## Giới hạn

Chưa hỗ trợ nhập lịch sử cũ hoặc phiên đã có fill. Không tự cấp lại KNOWN.
Giữ nguyên Readiness v1. Không kết nối MT5 hay triển khai hệ thống thật.
