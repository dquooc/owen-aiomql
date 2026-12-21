# Công việc gần nhất

Mã OWE là mã giao việc Codex để Dots đối chiếu. Ghi thêm ID lượt khi đã có.
Ưu tiên dưới đây theo thứ tự xử lý hiện tại. Đường dẫn tính từ gốc kho.

| Trạng thái | Ý nghĩa |
| --- | --- |
| TODO | Chưa sẵn sàng giao |
| READY | Đã rõ phạm vi, phụ thuộc và tiêu chí |
| IN_PROGRESS | Đang thực hiện |
| WAITING_QUOTA | Chờ hạn mức, giữ việc và trạng thái trước khi chờ |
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

## OWE-56

- DONE · `e012cdf` · Sau OWE-55 · `docs/owe56` từ `67bb3e3229234de6ef26c3db30408157fcb43a0c`.
- `docs/autonomous_plans.md` và `_ai/{TASKS,HANDOFF}.md`. Ví dụ Q11/Q12 phân biệt kiểm cổng
  và ghi một HOLD. Đối chiếu API, ca đã chạy, liên kết và diff. Không chạy lại test.

## OWE-54

- DONE · `1c4c979` · Ưu tiên 1 · Q12 gỡ chặn HOLD trên Q11. Nhánh `work-owe54`
  từ `95c94e485c4cce70e5a32466f505ee6667835447`.
- `src/aiomql_engine/phien_replay.py`, `tests/offline/test_phien_replay.py` và
  `_ai/{RULES,DECISIONS,TASKS,HANDOFF}.md`. Chỉ ghi một HOLD theo Q09 sau đối chiếu Q11.
  Giữ khóa cũ và từ chối mọi bước khác. Đạt 87/87 ca chọn lọc (4 mới) với seccomp. Dots đã duyệt.

## OWE-DOC-03

- DONE · `2c2f512` · Ưu tiên 1 · Sau OWE-53 · `docs/owe-doc-03` từ `90645dda329305161ad6e84678cd40d33fb28330`.
- Theo yêu cầu ngày 21/12/2026 lúc 18:07 UTC. Cập nhật `_ai/{RULES,TASKS,HANDOFF}.md`.
  Giữ việc khi hết hạn mức và tiếp tục từ checkpoint theo đúng quyền. Chỉ kiểm tra tài liệu,
  không chạy test chương trình. Dots đã duyệt diff và log.

## OWE-51

- DONE · `b6f8821` · Ưu tiên 1 · `work-owe51` từ `9b99dd9934e7b41f98bd6d53fee140762b820ce7`.
- `tests/offline/test_offline_backtest.py` và `_ai/{TASKS,HANDOFF}.md`. A67 đạt 57/57 (1 mới).
  Hai OPEN khai báo trước, chỉ lần khớp thứ hai ghi sổ và tính phí.

## OWE-52

- DONE · `c250974` · Ưu tiên 1 · `work-owe52` từ `b6f882147a1d2fd0390c9393152793e61ffa38ec`.
- `tests/offline/test_phien_replay.py` và `_ai/{TASKS,HANDOFF}.md`. Phiên replay đạt 64/64 (1 mới).
  Hai cách tạo phiên từ chối trạng thái Q05 và FILLED trước khi chạy replay.

## OWE-49

- DONE · Ưu tiên 1 · Q11 sau OWE-48 · `work-owe49` từ `ca905ca045e6d47107ac9329af2bb8728453e0a6`.
- `src/aiomql_engine/phien_replay.py`, `tests/offline/test_phien_replay.py`,
  `_ai/{DECISIONS,TASKS,HANDOFF}.md`. Cấp một nhánh chỉ kiểm tra cổng sau Q05 của OPEN mới.
  Giữ khóa cũ, mốc, sổ và rủi ro. Không tự xét, không nhảy bước hoặc dùng nguồn thay thế.
- Đạt 83/83 ca chọn lọc (6 mới) với Python 3.13 và seccomp. Dots duyệt tại `d4810a0`.
- OWE-49b · DONE từ `2d2f5cc`. Đối chiếu toàn bộ danh mục Q05, kể cả biểu diễn Decimal.
  Đạt 84/84 ca chọn lọc (gồm 83 ca trên). Chỉ đổi phạm vi đã xác thực và thời điểm.

## OWE-47

- DONE · `a29bb1d` · Ưu tiên 1 · Sau OWE-46 · `work-owe47` từ `f4758692aa2e013d72526d22c8c45adc4640f4fb`.
- `tests/offline/test_phien_replay.py` và `_ai/{TASKS,HANDOFF}.md`. Đạt 1/1 ca chọn lọc
  `test_dot_lien_ke_cong_bo_sau_q05_van_bi_khoa`. BID và ASK có đợt kế tiếp sau Q05,
  cả hai nhánh vẫn bị khóa. Chỉ kiểm tra lịch công bố và phản hồi công khai.

## OWE-45

- DONE · `eb27a76` · Ưu tiên 1 · Sau OWE-44 · `work-owe45` từ `14d6b96a800bc7a3763aaf2b67bea5094d204332`.
- `tests/offline/test_phien_replay.py` và `_ai/{TASKS,HANDOFF}.md`. Đạt 1/1 ca tích hợp.
  Với mỗi kết quả FILLED và NO_FILL, so đầu ra công khai của hai phiên cùng dữ liệu
  và một phiên đổi giá nến sau hạn. Chạy riêng với unittest, Python 3.13, seccomp,
  `test_phien_replay.KiemTraPhien.test_chay_lai_tu_replay_den_ket_thuc_khong_phu_thuoc_nen_sau_han`.

## OWE-43

- DONE · Ưu tiên 1 · Q05 sau OWE-42 · `work-owe43` từ `40b43ca1fb0658e0ca6cfcd56009a17a2c15b57c`.
- Kết thúc đúng OPEN không khớp một lần từ nguồn riêng. Giữ sổ, mốc và lịch sử, khóa phiên.
- `src/aiomql_engine/phien_replay.py`, `tests/offline/test_phien_replay.py`, `docs/autonomous_plans.md`,
  `_ai/{TASKS,HANDOFF}.md`. OWE-43 đạt 77/77 (5 mới).
- OWE-43b · DONE từ `23c17a3`. Ghi dấu Q05 cùng trạng thái sau khi đọc lý do.
  Đạt 79/79 (2 mới), giữ pending khi đọc lỗi và phân biệt FILLED sau NO_FILL cũ. Dots duyệt `4be2db2`.

## OWE-41

- DONE · Ưu tiên 1 · Sau OWE-40, Q02–Q04 · `work-owe41` từ `96ff27361f591d267a38e40d90115050b973097e`.
- Tính lại từ nguồn của phiên, chỉ ghi FILLED một lần rồi khóa phiên. Giữ pending khi chưa đủ căn cứ.
- `src/aiomql_engine/phien_replay.py`, `tests/offline/test_phien_replay.py`, `docs/autonomous_plans.md`,
  `_ai/{TASKS,HANDOFF}.md`. Đạt 73/73 ca chọn lọc (7 mới). Dots đã duyệt diff và log của `76003126143278aed6d24d07bc0851f9a0a4b24e`.

## OWE-39

- DONE · Ưu tiên 1 · Sau OWE-38 · `work-owe39` từ `d942a383a3864e392e860f60527798c9f7bbcbb3`.
- Gắn nguồn một lần và xem trước A65 đúng hạn cho OPEN trong phiên, không đổi sổ hoặc pending.
- `src/aiomql_engine/phien_replay.py`, `tests/offline/test_phien_replay.py`, `docs/autonomous_plans.md`,
  `_ai/{TASKS,HANDOFF}.md`. Đạt 80/80 ca chọn lọc (5 mới). Dots duyệt diff và log của `9e83279cecb5296902d5fe439db9a44227af4f6f`.

## OWE-37

- DONE · Ưu tiên 1 · Q10 sau OWE-36 · `work-owe37` từ `d1c3e39faa10adb16b702a66907c3dd1f3fae155`.
- Gắn một pending OPEN và tiến mốc cùng lúc. Lỗi giữ nguyên phiên, không khớp hoặc gửi lệnh.
- `src/aiomql_engine/phien_replay.py`, `tests/offline/test_phien_replay.py`, `docs/autonomous_plans.md`,
  `_ai/{DECISIONS,TASKS,HANDOFF}.md`.
- OWE-37b từ `98d4a99` giữ đúng RiskPolicy chung cho các nhánh. Kiểm tra lại bản sao pending.
  Đạt 96/96 ca chọn lọc với seccomp (11 mới, không cộng lại 92 ca).
  Dots đã duyệt cả hai diff và log tại `986e6856b1b3104cd0a03b081a904a6b848dd4e2`.

## OWE-35

- DONE · Ưu tiên 1 · Sau OWE-34 · `work-owe35` từ `4ff68512844def038aa0941d2f061eebbeb19336`.
- Báo lý do trên cùng ảnh chụp, không trả kế hoạch, không tiêu thụ bước hay gọi đánh giá rủi ro.
- `src/aiomql_engine/phien_replay.py`, `tests/offline/test_phien_replay.py`, `docs/autonomous_plans.md`,
  `_ai/{TASKS,HANDOFF}.md`. Đạt 58/58 ca chọn lọc (3 mới, 55 trùng đợt trước).
  Dots duyệt diff và log của `2a8ea23ada64de323f8952122fa80b75db3a8cd6`.

## OWE-33

- DONE · Ưu tiên 1 · Q09 sau OWE-32 · `work-owe33` từ `e6d177fecfb53cadaad341600498731a18b3fa36`.
- OWE-33b cập nhật mốc phiên đúng một lần cho từng HOLD đã xác minh. Giữ mốc nếu sai bằng chứng, thiếu bước hoặc bị chặn.
- `src/aiomql_engine/phien_replay.py`, `tests/offline/test_phien_replay.py`, `docs/autonomous_plans.md`,
  `_ai/{DECISIONS,TASKS,HANDOFF}.md`.
- Đạt 55/55 ca chọn lọc với seccomp, gồm 21 ca phiên (9 mới), 10 adapter, 9 cổng và 15 pipeline.
  Dots đã duyệt diff và log `fddecc2` → `5f8633330b4fb1f2441a92839096145cfc02cf39`. Không cộng lại 52 ca trước.

## OWE-31

- DONE · Ưu tiên 1 · Phụ thuộc OWE-29 đã công bố qua OWE-30.
- Parent `df02cb149ce1a97f669efbc285989f3b597ead25` · Nhánh `work-owe31`.
- Phạm vi [ví dụ đọc cổng](../docs/autonomous_plans.md#chạy-ví-dụ-nến-cũ-đến-trễ), _ai/TASKS.md và _ai/HANDOFF.md.
- Tiêu chí: chạy riêng ca nến cũ, giải thích thiếu bước và ALLOW không tiêu thụ bước.
- Đạt 1/1 trên Python 3.13.5 với seccomp. Dots đã duyệt diff và log của `348de3fa9e7dbe820856941be212e84a6ec8dceb`.

## OWE-29

- ID Codex `OWE-29` · DONE · Đã nghiệm thu. Phụ thuộc OWE-27b và Q06.
- Cha `354fbd0bdd0ec96a8dcc75cc4ca2ee15dd3ef12f`, nhánh `work-owe29`.
- Tệp `src/aiomql_engine/phien_replay.py`, `tests/offline/test_phien_replay.py`, `docs/autonomous_plans.md`.
- Ghi đúng một đợt kế tiếp có một nến cũ công bố trước lúc kết thúc, tiến chỉ số và giữ mốc đóng.
  Không bỏ bước, gộp nến hay nhảy khoảng. Chỉ thử cổng phút 9 với danh mục tươi và KNOWN đã có.
- Dots duyệt diff và log của `61e611a2f3c5404b618bbc2ee81b7240f2dca69c` tại OWE-30.
  107/107 test offline đạt, gồm 12 test phiên và 95 hồi quy. Có trùng đợt trước, không cộng dồn.
  Đã kiểm tra thứ tự, trùng, phạm vi, thời gian, sổ và rủi ro bất biến, không gọi nghiệp vụ khi ghi.

## OWE-27

- ID Codex `OWE-27` và `OWE-27b`, lượt gốc `01a2984a-7344-70b6-9f4f-d3e06aa85434` · DONE.
- Đã nghiệm thu thử nghiệm phiên phẳng mới có KNOWN theo Q06, phụ thuộc OWE-25 và Q05.
- Bản gốc `5772dbd` từ `53f59a8`. Trên nhánh `work-owe27b`, từ `c7e5f0a` áp dụng lại thành
  `fcd5aa3`, sau đó sửa kiểm tra chỉ số tại `42ef1cbdce84ec4b68614f34b1cb308ec88d798f`.
- Tệp `src/aiomql_engine/phien_replay.py`, `tests/offline/test_phien_replay.py`, `docs/autonomous_plans.md`.
- Gắn đúng pending, ghi 7 rồi 8 từ mốc 6, thử cổng 9/10. Không bỏ qua chỉ số khi mốc đóng trùng.
  Cổng không tiêu thụ bước mới. OWE-29 bổ sung ghi nến cũ giữ nguyên mốc. Phiên có fill và lịch sử cũ vẫn ngoài phạm vi.
- Dots duyệt diff và log 106/106 test offline chọn lọc, gồm 11 test phiên. Không cộng lại 105 test gốc.

## OWE-25

- ID Codex `OWE-25` · DONE · Ưu tiên đã xử lý. Phụ thuộc đối chứng OWE-24.
- Cha `beaedcd2497698a6a46d9ca23575ab19a47b4f9b`. [Kết quả 53f59a8](https://github.com/dquooc/owen-aiomql/commit/53f59a876926647f98d68f4f8a4914308de22799).
- Tệp `src/aiomql_engine/dot_cong_bo.py`, `tests/offline/test_dot_cong_bo.py`, `docs/causal_replay.md`.
- Mục tiêu và tiêu chí là đối chiếu lịch công bố với nguồn A60, phát hiện bỏ hoặc gộp sai bước,
  không tính lại tín hiệu, không tiến mốc và không suy ra nguồn đầy đủ.
- Dots đã duyệt 75/75 test offline gồm 6 lịch công bố, 3 đối chứng, 33 A62 và 33 A60.
- OWE-26 đã xác minh công bố đúng SHA trên [PR 10](https://github.com/dquooc/owen-aiomql/pull/10), không chạy lại test. Dots duyệt thử thiết kế ở OWE-27.

## Phục hồi xuyên tiến trình

- BLOCKED · Cần Quốc phê duyệt kiến trúc lưu bền, xác minh lịch sử và chống xử lý trùng.
  Chưa giao triển khai, chưa có commit hay kiểm thử phục hồi. Kiểm tra từ chối nhập
  trạng thái phiên cũ không chứng minh khả năng phục hồi.

## Xử lý bước sau HOLD của Q12

- BLOCKED · Q12 chỉ cho ghi một HOLD. Cần Quốc duyệt phạm vi xử lý bước sau,
  kể cả quyền gắn OPEN mới. Chưa triển khai.
