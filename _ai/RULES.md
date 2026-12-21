# Quy tắc thực hiện

## Trách nhiệm và quyền tự chủ

- Chủ dự án quyết định nghiệp vụ, thay đổi chính sách, quyền truy cập và rủi ro ngoài phạm vi.
- Dots phân tích, ưu tiên, giao mã việc duy nhất, chốt commit cha, tệp, tiêu chí và quyền công bố.
  Dots đọc diff và log, yêu cầu sửa nếu cần, nghiệm thu và báo cáo.
- Codex lập trình, kiểm thử, ghi bằng chứng và báo giới hạn. Tự xử lý các bước kỹ thuật
  thông thường, có thể đảo ngược trong phạm vi được giao, kể cả khi chủ dự án vắng mặt.
- Trong phạm vi đã duyệt, chọn phương án kỹ thuật thận trọng nhất, không hỏi lại điều đã chốt.
  Chỉ báo kết quả quan trọng, điểm chặn thực tế hoặc việc cần quyết định. Áp dụng mục
  Checkpoint & Auto Resume bên dưới, giữ lịch 15 phút hiện có và HANDOFF tối đa 50 dòng.
- Ghi BLOCKED cho việc mới vượt phạm vi nghiệp vụ đã duyệt. Dừng phần phụ thuộc,
  nêu bằng chứng, tác động và lựa chọn.
  Tiếp tục phần độc lập an toàn nếu có. Không tự mở việc trùng để duy trì hoạt động.
- Dots phân công song song khi các tệp và phụ thuộc độc lập. Mỗi nhánh có commit cha rõ ràng.
  Dots điều phối một lượt cập nhật TASKS và HANDOFF cuối cùng, giữ cả việc đang chạy và điểm nghẽn.
- Duy trì lịch kiểm tra 15 phút và báo cáo sáng chỉ khi lịch đã thiết lập, nền tảng và hạn mức cho phép.
  Không tự tạo lịch trùng hoặc cam kết chạy liên tục.

## Trước khi sửa

1. Theo thứ tự trong [AGENTS](../AGENTS.md), đọc RULES rồi [HANDOFF](HANDOFF.md).
2. Kiểm tra `git status -sb`, `git rev-parse HEAD` và commit cha. Khi cần mốc công bố, dùng
   `git ls-remote origin refs/heads/development/owen-a78-offline`.
3. Đọc mục liên quan trong [DECISIONS](DECISIONS.md) rồi [TASKS](TASKS.md).
   Xác định điều kiện hoàn thành, tệp được sửa và việc cần giữ nguyên.
4. Kiểm tra nguồn và test tại đúng commit. Không suy từ báo cáo lịch sử hoặc đọc hết kho lưu trữ.
   Nếu nhánh lệch hoặc tệp chồng lấn, bảo toàn công việc đang có và báo Dots.

## Mã nguồn và an toàn

- Ưu tiên tên biến, hàm và module nghiệp vụ mới bằng tiếng Việt không dấu.
  Chú thích, docstring và tài liệu mới viết tiếng Việt có dấu. Giữ tên API và framework cũ.
- Viết hàm nhỏ, luồng xử lý trực quan để sinh viên có thể theo dõi. Tái sử dụng hợp đồng hiện có.
  Không rút ngắn bằng cách bỏ kiểm tra, làm yếu bảo mật hoặc giảm an toàn giao dịch.
- Chỉ dùng dữ liệu tổng hợp, thời gian UTC và chi phí mô phỏng tường minh. Phân biệt lúc xảy ra,
  quan sát và công bố. Khi thiếu bằng chứng, giữ chốt an toàn và trả lý do.
- A78.3c giữ nguyên quyết định gốc, kiểm tra liên kết và toàn bộ bằng chứng A64 trên intent đã cấp.
  Không dựng intent thay thế hoặc tin đối tượng chỉ vì bất biến.
- Không tự đổi chiến lược, ngưỡng rủi ro, Readiness v1, quyền giao dịch, kiến trúc lõi hoặc rào an toàn.
  Không tự cấp KNOWN, tự giải phóng pending hay tự tiến mốc nến.
- Không truy cập MT5 thật hoặc demo, SDK gốc, môi giới, tài khoản, DB dự án, dữ liệu thật hoặc production.
  Không gửi, sửa, đóng lệnh, chạy migration hay triển khai. Mở rộng phạm vi cần chủ dự án duyệt riêng.
- Không đọc, in hoặc lưu thông tin đăng nhập, khóa, token, dữ liệu cá nhân, tài khoản hay URL riêng tư.
  Chỉ đưa vào Git mã tham chiếu được phép, SHA, liên kết công khai và bằng chứng đã lọc.

## Kiểm thử và nghiệm thu

1. Với thay đổi mã, viết test tái hiện trước, ghi lỗi ban đầu, sửa hẹp rồi chạy lại và kiểm tra hồi quy.
   Python 3.13 với `-B -S`, chặn mạng bằng seccomp, chọn module trong `tests/offline` sau khi đọc fixture.
   Không chạy pytest toàn kho, fixture live, ví dụ giao dịch hoặc vòng chiến lược.
2. Bao phủ trường hợp đúng, dữ liệu sai, biên thời gian, bất biến và tác dụng phụ có thể xảy ra.
   Không bỏ hồi quy cần thiết để tiết kiệm hạn mức. Không báo đạt nếu chưa chạy.
3. Việc chỉ sửa tài liệu cần kiểm đường dẫn, neo, số dòng vật lý, tệp được phép và Git theo dõi.
   Ghi rõ nếu không chạy test chương trình. Luôn kiểm `git diff --check` và cả diff đã đưa vào vùng chờ.
4. Gửi Dots nhánh, SHA cha, commit cục bộ nếu có, diff, lệnh và log thực tế, số đạt, lỗi, bỏ qua,
   phần chưa kiểm và rủi ro. Không cộng chồng các nhóm test trùng nhau.
5. Dots rà soát diff và log. Sửa theo phản hồi, kiểm lại phần ảnh hưởng và gửi bằng chứng mới.
   Chỉ chuyển DONE sau nghiệm thu. Commit cục bộ để rà soát không đồng nghĩa được phép đẩy.

## Tài liệu và Git

- Sau nghiệm thu, cập nhật [TASKS](TASKS.md), sau đó ghi đè [HANDOFF](HANDOFF.md).
  HANDOFF tối đa 50 dòng vật lý, giữ mốc mã đã nghiệm thu, không tự ghi SHA của commit bàn giao.
  Chuyển chi tiết sang TASKS. Git giữ lịch sử, không sao lưu từng bản HANDOFF.
- AGENTS tối đa 30 dòng. Mục tiêu RULES và ROADMAP khoảng 100 dòng mỗi tệp, TASKS khoảng 150.
  Chỉ đổi RULES, DECISIONS và ROADMAP khi quy tắc, quyết định hoặc giai đoạn thực sự thay đổi.
- Giữ quyết định cũ và dẫn đến mã thay thế. Chuyển việc cũ theo [quy ước lưu trữ](archive/README.md).
  Theo dõi `_ai/` bằng Git. Dùng `docs/` cho kỹ thuật và hướng dẫn, giữ các đường dẫn lịch sử.
- [Kho công khai](https://github.com/dquooc/owen-aiomql) dùng nhánh `development/owen-a78-offline`.
  Sau cập nhật tài liệu, commit trên nhánh riêng. Trước khi đẩy, kiểm tra lại cây làm việc sạch,
  chuỗi commit, quyền và HEAD từ xa đúng mốc được giao. Chỉ fast-forward đến đúng SHA đã duyệt.
- Đọc lại ref GitHub và PR sau khi đẩy, báo kết quả rồi chuyển việc. Không merge main,
  force push, xóa nhánh, ghi đè lịch sử hoặc công bố thay đổi chưa được Dots duyệt.

## Checkpoint & Auto Resume

### Lưu tiến độ

- Sau mỗi bước có ý nghĩa và trước khi cạn ngữ cảnh, lượt xử lý, hạn mức hoặc thời gian,
  lưu mã, cập nhật [TASKS](TASKS.md) rồi ghi đè [HANDOFF](HANDOFF.md) trong 50 dòng.
- Ghi mã việc, trạng thái, phần đã xong và còn thiếu, nhánh, SHA mã hoặc checkpoint đã có,
  kết quả kiểm thử thực tế (kể cả chưa chạy), điểm chặn và bước kế tiếp. Chỉ ghi ID lượt
  Codex khi được phép công khai. Không ghi SHA của chính commit bàn giao.
- Commit cục bộ trước. Mặc định để REVIEW khi chờ duyệt, chỉ DONE sau nghiệm thu.
  Chỉ đẩy checkpoint đã được phép lên nhánh riêng theo fast-forward sau khi kiểm tra
  toàn bộ chuỗi commit. Giữ mọi thay đổi chưa được phép công bố ở máy Cloud.

### Khi hết hạn mức

- Nếu còn ghi được, đặt WAITING_QUOTA và ghi trạng thái trước khi chờ. Giữ nguyên nhiệm vụ,
  nhánh, thay đổi và bằng chứng. Không hủy, reset, xóa, giao trùng hoặc né giới hạn.
- Dots dùng lịch 15 phút đã có để kiểm tra khả dụng và trạng thái việc. Không tạo lịch khác.
  Khi nền tảng báo thiếu credit, chờ mốc cấp lại hoặc tín hiệu khả dụng, không thử dồn dập.
- Khi có hạn mức, Dots tự tiếp tục đúng việc còn dở, ưu tiên cùng phiên Codex.
  Nếu cần phiên mới, đọc [AGENTS](../AGENTS.md) → RULES → HANDOFF → kiểm tra Git HEAD,
  commit cha, checkpoint, phần chưa commit hoặc chưa duyệt → [quyết định](DECISIONS.md)
  liên quan → TASKS. Đối chiếu nhánh từ xa và cục bộ trước khi tiếp tục, không làm lại
  phần đã xác minh. Hoàn tất kiểm thử cần thiết, rà soát và nghiệm thu trước khi chuyển việc.

### Trách nhiệm của Dots

- Khi Codex chờ, Dots tiếp tục quản lý tài liệu, phân tích, chuẩn bị và rà soát phần độc lập.
  Nếu Dots cũng bị ngắt, lượt sau ưu tiên khôi phục tiến độ từ kho và checkpoint trên Cloud.
- Không phụ thuộc máy cá nhân. Chỉ hỏi Quốc khi cần quyền, xác thực, quyết định nghiệp vụ
  hoặc gặp giới hạn không thể tự khắc phục. Giữ nguyên phạm vi và mọi chốt an toàn.
