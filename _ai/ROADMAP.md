# Lộ trình theo bằng chứng

Đối chiếu mã tại `53f59a8`. Thứ tự dưới đây nhóm các mảng việc, không cấp quyền triển khai.
Trạng thái nghiệm thu từng việc ở [TASKS](TASKS.md), giới hạn ở [DECISIONS](DECISIONS.md).

## Đang phát triển offline

| Mảng | Đã có | Còn thiếu hoặc cần xác minh |
| --- | --- | --- |
| Mô phỏng | [A60](../docs/historical_bars.md), [A62](../docs/causal_replay.md), [đợt công bố](../src/aiomql_engine/dot_cong_bo.py) | Lịch khớp chưa chứng minh cùng nguồn giá hoặc cùng lần chạy. |
| Trạng thái và rủi ro | [Controller](../src/aiomql_engine/autonomous_state.py), [cổng nghiên cứu](../src/aiomql_engine/autonomous_research_gate.py), [rủi ro sau khớp](../src/aiomql_engine/post_fill_risk.py) | Chưa có quy tắc cấp lại KNOWN. OWE-27 chỉ đang rà soát phiên mới. |
| Vòng đời giao dịch giả lập | [Pending](../docs/autonomous_plans.md), [khớp](../docs/simulated_fills.md), [sổ mô phỏng](../docs/simulated_portfolio.md), [quyết toán](../src/aiomql_engine/quyet_toan_mo_phong.py) | NO_FILL chỉ có lối thủ công hẹp. Chưa tự xử lý chuỗi sau khi kết thúc. |
| Backtest và tích hợp | [A67](../docs/offline_backtest.md), [test vòng đời](../tests/offline/test_vong_doi_mo_phong.py), [test quyết toán](../tests/offline/test_quyet_toan_mo_phong.py) | Test chọn lọc không xác nhận toàn hệ thống. Giữ ranh giới dữ liệu tại mỗi mốc UTC. |

## Nền tảng và vận hành

| Mảng | Bằng chứng hiện có | Giới hạn |
| --- | --- | --- |
| Phục hồi | [Quản lý phục hồi](../src/aiomql/ledger/recovery_manager.py), [phục hồi theo yêu cầu](../src/aiomql_engine/recovery.py) | Chưa suy ra tự phục hồi khi khởi động hoặc phối hợp phân tán. |
| Nhật ký và giám sát | [Nhật ký](../docs/operational_journal.md), [giám sát](../docs/operational_monitoring.md), [rà soát A42](../docs/A42_MONITORING_REVIEW.md) | Quan sát không cấp quyền. Không tạo hệ thống log thứ hai. |
| Hiệu năng và bảo mật | [Chốt khởi động](../src/aiomql_engine/safety.py), [test an toàn](../tests/offline/test_engine_safety.py) | Đo theo dữ liệu và môi trường cụ thể. Không suy ra hiệu năng thực tế hoặc bỏ kiểm tra bắt buộc. |
| Đánh giá MT5 | [Bộ đọc](../src/aiomql_engine/mt5_readonly.py), [hồ sơ Windows Phase 2](../docs/windows_release_provenance.md#accepted-phase-2-release-record) | Có bằng chứng cũ cho cấu hình offline và chỉ đọc. Không cấp quyền nối MT5 cho phiên hiện tại. |
| MQL5 và EX5 | [Đóng gói Windows](../tools/windows/README.md) mô tả bản Python. Tại mốc đối chiếu không thấy tệp .mq5, .mqh hoặc .ex5 được Git theo dõi. | Chỉ phân tích khả thi khi có nguồn và phạm vi duyệt. Chưa xác nhận EA hay EX5. |
| Chuẩn bị vận hành | [Readiness v1](../src/aiomql_engine/readiness.py), [rà soát A47](../docs/A47_READINESS_REVIEW.md) | Không cấp READY hay quyền hành động. Chưa phê duyệt production. |
| Quản lý mở rộng | [Định hướng kiến trúc cũ](../OWEN.md) | Để sau, chưa chốt yêu cầu hoặc giao triển khai. |

## Tra cứu lịch sử

- [Bàn giao Codex cũ](../AIOMQL_CODEX_HANDOVER.md) và [bàn giao A18](../docs/A18_CLOUD_HANDOFF.md)
  mô tả các thời điểm trước. Đối chiếu [hướng dẫn engine](../docs/engine.md) và mã tại đúng SHA.
- [Lộ trình README](../README.md#roadmap--work-in-progress) cung cấp bối cảnh. Một số mô tả
  Windows có trước hồ sơ Phase 2. Dùng hồ sơ nghiệm thu đúng phiên bản khi đánh giá.
- [Bàn giao hiện hành](HANDOFF.md) là điểm vào cho công việc tiếp theo. Không di chuyển tài liệu gốc.
