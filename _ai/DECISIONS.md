# Sổ quyết định

Ngày dùng UTC. Khi thiếu giờ duyệt, ghi ngày đối chiếu Git thay vì đoán giờ.
Mã Sentinel dùng để đối chiếu phê duyệt, không chứa đường dẫn truy cập riêng.
Khi thay đổi, giữ mục cũ, ghi trạng thái và mã thay thế ở cả hai mục.

## Q01 — Kiểm chứng intent đã cấp

- Ngày đối chiếu 2026-12-21. Hiệu lực. A78.3c, commit `c931073`.
- Vấn đề là dựng lại intent và đánh giá rủi ro thừa khi kiểm tra pending.
- Giữ quyết định gốc, so liên kết nguồn, phạm vi, thời gian, khối lượng và biểu diễn Decimal.
  Luôn kiểm A64 trên intent đã cấp để không nhận bằng chứng sửa đổi. Áp dụng cho pending và controller.
- Bằng chứng nghiệm thu của Dots trong OWE-03 và [mốc A78.3c](https://github.com/dquooc/owen-aiomql/commit/c9310731dafa0e0647021e1a3fd1d28cc621e85d).

## Q02 — Quyết toán khớp mô phỏng

- Ngày đối chiếu 2026-12-21. Hiệu lực. OWE-15/16, `a6b24a4`, `b8f7ebf`.
- Cần ghi nhận FILLED mà không nhân đôi giao dịch hoặc dùng bằng chứng đến muộn cho quyết định cũ.
- Dùng phép chiếu A66 tại hạn gốc, ghi một lần trên trạng thái hiện hành, bỏ pending, giữ mốc nến.
  Tách hạn, lúc quan sát, công bố và lúc gọi. Không tự suy thời điểm hay cho phép giao dịch.
- Chủ dự án duyệt qua `Sentinel_23a8db6753248191ad17cb7f308b7582`.

## Q03 — Giữ pending khi chưa khớp

- Ngày đối chiếu 2026-12-21. Hiệu lực cho `quyet_toan`. Q05 bổ sung thao tác thủ công riêng.
- NO_FILL không đủ chứng minh đã có giao dịch. Giữ pending và lý do A65 trên đường quyết toán.
  Dữ liệu sai không thay trạng thái. Không tự thử lại, hủy, đổi cửa sổ hoặc tính phí.
- OWE-15, `a6b24a4`, `b8f7ebf`. Chủ dự án duyệt qua `Sentinel_23a8db6753248191ad17cb7f308b7582`.

## Q04 — Rủi ro sau khớp

- Ngày đối chiếu 2026-12-21. Hiệu lực. OWE-11/15, `6ea9935`, `a6b24a4`.
- Danh mục phẳng hoặc thiếu giá không chứng minh an toàn. Giữ sự kiện kế toán đã có.
  UNKNOWN và BREACH chặn quyết định mới. Không tự cấp KNOWN từ kết quả A77.1c.
- Áp dụng trong mô phỏng, không đổi Readiness v1. Chưa có chính sách cấp lại KNOWN.
- Chủ dự án duyệt qua `Sentinel_23a8db6753248191ad17cb7f308b7582`.

## Q05 — Kết thúc thủ công NO_FILL

- Ngày đối chiếu 2026-12-21. Hiệu lực, bổ sung Q03. OWE-19/21, `301bd2f`, `5ee7bcd`.
- Cần kết thúc đúng pending khi có đủ chứng cứ. Từ hạn gốc, yêu cầu lý do và thời điểm UTC.
  A65 phải xác nhận PRICE_IMPROVEMENT_UNSUPPORTED bằng hai nến liền nhau đã công bố tại hạn.
- Giữ dấu vết, phí, sổ, vị thế, rủi ro, mốc quyết toán và mốc nến. Thiếu bằng chứng vẫn chờ.
  Không bảo đảm xử lý đúng một lần giữa các tiến trình. Xem [hợp đồng](../docs/autonomous_plans.md).
- Chủ dự án duyệt qua `Sentinel_e1790e5f8f188191998ad52789a3790c`.

## Q06 — Ghi dấu replay tuần tự

- Ngày 2026-12-21, 11:02 UTC. Hiệu lực về nguyên tắc. Chưa nghiệm thu triển khai OWE-27.
- Bước trung gian trước khi kết thúc thủ công khiến bước mới thiếu tiền nhiệm. Cho phép ghi dấu
  từng bước cũ đã kiểm chứng từ đúng lần chạy, đúng luồng, thời điểm công bố và tiền nhiệm.
- Không nhảy mốc, không tính tín hiệu, rủi ro, tạo intent hoặc fill khi ghi dấu. Bước mới phải qua
  đầy đủ cổng, danh mục tươi và rủi ro. Không nhập lại dữ liệu cũ thiếu căn cứ.
- Chủ dự án duyệt qua `Sentinel_c104db9c63fc8191ad20a4c93814aeea`.
  OWE-24/25 tại `beaedcd`, `53f59a8` chỉ kiểm chứng giới hạn và lịch công bố. OWE-27 xem [TASKS](TASKS.md).

## Q07 — Điều phối và quyền tự chủ

- Ngày 2026-12-21, 11:11 UTC. Hiệu lực. OWE-DOC-01, nền `53f59a8`.
- Tránh giao trùng và ghi đè khi làm song song. Dots điều phối, rà soát và nghiệm thu.
  Codex tự xử lý kỹ thuật trong phạm vi, báo điểm vượt quyền, tiếp tục phần độc lập an toàn.
- Giữ giới hạn Git, bảo mật, kiểm thử và quyền vận hành trong [RULES](RULES.md).
  Chủ dự án duyệt qua `Sentinel_fc131ce1de248191b3b3af3b7e2f4489`.

## Q08 — Ngôn ngữ và tính tương thích

- Ngày 2026-12-21, 11:11 UTC. Hiệu lực. OWE-DOC-01, nền `53f59a8`.
- Để dễ học và bảo trì, ưu tiên tên nghiệp vụ mới bằng tiếng Việt không dấu, chú thích,
  docstring và tài liệu tiếng Việt có dấu. Giữ API, tên framework và các kiểm tra an toàn.
- Chủ dự án duyệt qua `Sentinel_fc131ce1de248191b3b3af3b7e2f4489`.

## Q09 — Xử lý thủ công bước mới offline

- Ngày 2026-12-21. Chủ dự án duyệt qua `Sentinel_109a21675d3481918f7a7dbf0647361c`.
- ALLOW chỉ đánh giá cổng. Cho phép chủ động xử lý bước liền kề sau Q06 để ghi nhận
  HOLD thực sự đúng một lần trong phiên mới. Phải giữ bằng chứng đúng thời điểm,
  đúng phiên, danh mục tươi và KNOWN có sẵn. Thiếu căn cứ hoặc bị chặn thì giữ mốc.
- Có hiệu lực. [OWE-33](TASKS.md#owe-33) và OWE-33b đã nghiệm thu tại `5f8633330b4fb1f2441a92839096145cfc02cf39`.
  Mỗi HOLD tiến mốc một lần dưới khóa chung trong bộ nhớ phiên, không lưu bền.
  Không cấp lại KNOWN, không tự xử lý bước khác hoặc mở giao dịch.

## Q10 — Gắn pending OPEN thủ công trong phiên offline

- Ngày 2026-12-21 lúc 13:01 UTC. Chủ dự án duyệt qua `Sentinel_4d6b3b12a5d08191802bbc6cfda0f589`.
- Sau Q09, báo cáo chưa chứng minh rủi ro đã được duyệt. Cho phép xét riêng bước mới liền kề
  trong phiên phẳng sau NO_FILL thủ công, kể cả sau HOLD. Chỉ gắn một pending và tiến mốc
  cùng lúc khi đúng nguồn, danh mục, thời điểm, bằng chứng rủi ro, cửa sổ và phí tường minh.
- Từ chối thì giữ mốc, chỉ nộp lại thủ công. Không cấp KNOWN, khớp, quyết toán hay gửi lệnh.
- Hiệu lực trong bộ nhớ phiên. [OWE-37](TASKS.md#owe-37) và OWE-37b đã nghiệm thu tại
  `986e6856b1b3104cd0a03b081a904a6b848dd4e2`. Đạt 96/96 ca chọn lọc, giữ nguyên RiskPolicy.

## Q11 — Tiếp nối thủ công một lần sau Q05 của OPEN mới

- Quốc duyệt ngày 21/12/2026 lúc 22:21 ICT, `Sentinel_30f6bd95706c819194acae50cc7fface`.
  Hiệu lực trong mô phỏng offline. OWE-49 từ `ca905ca`, sau kiểm chứng OWE-47.
- Để kiểm tra bước liền kề khi nhánh cũ đã khóa, chỉ cấp một nhánh mới từ trạng thái
  Q05 đã xác minh và chỉ số, mốc OPEN đã lưu. Giữ khóa mọi nhánh cũ. Không phát lại OPEN.
- Chỉ dùng nguồn đã gắn và bằng chứng liên tục đã công bố tại lúc thao tác UTC.
  Thiếu dữ liệu thì giữ khóa, cho yêu cầu lại thủ công. Không tự thử lại, nhảy bước hay nối nguồn.
- Giữ danh mục, sổ, phí, lịch sử, chính sách và rủi ro. Cấm tiếp nối sau FILLED, UNKNOWN
  hoặc BREACH. Không cấp KNOWN. Cấp nhánh không xét bước hay chạy pipeline.
  Kiểm tra bước tiếp phải qua cổng với dữ liệu tươi. Không lưu bền hay tự động giao dịch.
- OWE-49/49b · DONE · Dots nghiệm thu tại `d4810a0`, 84/84 ca chọn lọc.
  Nhánh chỉ kiểm tra cổng, giữ chính xác nội dung danh mục Q05.

## Q12 — Một HOLD thủ công trên nhánh Q11

- Quốc duyệt ngày 22/12/2026 lúc 01:16 ICT, `Sentinel_491620aac8cc8191b252c1f095ee8fd4`.
  Bổ sung Q11 để ghi nhận bước liền kề khi Q09 xác nhận HOLD. OWE-54 từ `95c94e4`.
- Chỉ nhánh tiếp nối được ghi một lần trong bộ nhớ, dưới khóa phiên. Phải kiểm tra lại
  danh mục Q05, thời điểm UTC, nguồn đã công bố, cổng, tín hiệu và kế hoạch NO_ACTION.
  Giữ nguyên mốc nếu bị chặn, thiếu căn cứ hay không phải HOLD.
- Giữ lịch sử, sổ, phí, chính sách và rủi ro. Không mở khóa nhánh cũ, cấp lại KNOWN,
  tạo OPEN, intent hay giao dịch. Không tự xử lý bước sau HOLD hoặc lưu bền.
- OWE-54 · DONE · Dots nghiệm thu tại `1c4c979`, 87/87 ca chọn lọc với seccomp.
