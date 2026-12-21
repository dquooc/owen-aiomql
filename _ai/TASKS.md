# Công việc gần nhất

Mã OWE là mã giao việc Codex để Dots đối chiếu. Ghi thêm ID lượt khi đã có.
Ưu tiên dưới đây theo thứ tự xử lý hiện tại. Đường dẫn tính từ gốc kho.

| Trạng thái | Ý nghĩa |
| --- | --- |
| TODO | Chưa sẵn sàng giao |
| READY | Đã rõ phạm vi, phụ thuộc và tiêu chí |
| IN_PROGRESS | Đang thực hiện |
| REVIEW | Chờ Dots rà soát hoặc nghiệm thu |
| DONE | Dots đã nghiệm thu |
| BLOCKED | Cần gỡ phụ thuộc hoặc quyết định vượt quyền |

Tra mã trước khi giao. Không tạo việc khác cho cùng mục tiêu. Khi cần, chuyển việc cũ
theo [quy ước lưu trữ](archive/README.md) và để lại liên kết. Không cộng các nhóm test trùng.

## OWE-DOC-01

- ID Codex `OWE-DOC-01` · DONE · Đã nghiệm thu trước khi bàn giao phiên tiếp theo.
- Mục tiêu là thống nhất điểm vào, quy tắc, trạng thái và bằng chứng. Phụ thuộc Q07–Q08.
- Cha `53f59a876926647f98d68f4f8a4914308de22799`, nhánh `docs/owe-doc-01`.
- Tệp `AGENTS.md`, `_ai/{RULES,HANDOFF,DECISIONS,TASKS,ROADMAP}.md`, `_ai/archive/README.md`.
- Tiêu chí gồm đúng bảy tệp, liên kết và neo hợp lệ, không bỏ qua Git, giữ lịch sử và nhánh OWE-27.
  Giới hạn AGENTS 30 dòng, HANDOFF 50 dòng. Không chỉnh nguồn, test, cấu hình hoặc tài liệu cũ.
- Dots đã nghiệm thu `06b918d2c197dd21a56f323b62eaa2aa220888e8`. Đúng 7 tệp, AGENTS 26 dòng,
  HANDOFF 28/50 dòng, 53 liên kết tương đối và 5 neo hợp lệ. Git theo dõi đủ, không bỏ qua tệp.
  Kiểm tra diff đạt. Không chạy test chương trình vì chỉ đổi tài liệu.

## OWE-27

- ID Codex `OWE-27`, lượt `01a2984a-7344-70b6-9f4f-d3e06aa85434` · REVIEW · Ưu tiên tiếp theo.
- Mục tiêu là thử ghi dấu nến cũ tuần tự cho phiên mới theo Q06. Phụ thuộc OWE-25 và Q05.
- Cha `53f59a876926647f98d68f4f8a4914308de22799`, nhánh cục bộ `work-owe27`.
- Tệp `src/aiomql_engine/phien_replay.py`, `tests/offline/test_phien_replay.py`, `docs/autonomous_plans.md`.
- Tiêu chí gồm gắn đúng pending trong phiên, ghi 7 rồi 8 từ mốc 6, thử cổng 9/10 sau kết thúc
  thủ công, chặn trùng, thiếu nến và ghép phiên. Không gọi nghiệp vụ khi ghi, không tự nâng rủi ro.
- Commit đề nghị `5772dbd4757dfaea6c55cfaf9b0b5ab64d528362`. Codex báo 105/105 test
  offline chọn lọc, gồm 10 mới. Chưa nghiệm thu, chưa đẩy. Dots cần đối chiếu diff và log.
- Chỉ thử phiên phẳng mới đã có KNOWN. Kiểm tra cổng không tiêu thụ bước mới.
  Chưa giao mở rộng sang phiên đã có fill, lịch sử cũ hoặc tự chạy.

## OWE-25

- ID Codex `OWE-25` · DONE · Ưu tiên đã xử lý. Phụ thuộc đối chứng OWE-24.
- Cha `beaedcd2497698a6a46d9ca23575ab19a47b4f9b`. [Kết quả 53f59a8](https://github.com/dquooc/owen-aiomql/commit/53f59a876926647f98d68f4f8a4914308de22799).
- Tệp `src/aiomql_engine/dot_cong_bo.py`, `tests/offline/test_dot_cong_bo.py`, `docs/causal_replay.md`.
- Mục tiêu và tiêu chí là đối chiếu lịch công bố với nguồn A60, phát hiện bỏ hoặc gộp sai bước,
  không tính lại tín hiệu, không tiến mốc và không suy ra nguồn đầy đủ.
- Dots đã duyệt 75/75 test offline gồm 6 lịch công bố, 3 đối chứng, 33 A62 và 33 A60.
- OWE-26 đã xác minh công bố đúng SHA trên [PR 10](https://github.com/dquooc/owen-aiomql/pull/10), không chạy lại test. Dots duyệt thử thiết kế ở OWE-27.
