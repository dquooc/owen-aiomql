# Immutable autonomous proposal values (A74, schema v1)

`aiomql_engine.autonomous_plans` contains value contracts only. A candidate is an
**unsized hypothetical proposal**; it is neither A63 approval, an A64 intent, a
fill nor a broker order. No policy, strategy evaluation, data selection, stop
calculation, sizing, exposure derivation or orchestration is implemented.

## Public API

All four dataclasses are frozen, slotted and keyword-only. Every instance requires
schema version1, `simulation_only=True`, `broker_execution_authorized=False`.
Wrong types/subclasses, string enums, bool-as-int, noncanonical UTC, mutable model
substitutes and contradictory bindings raise `ValueError`; unknown constructor
fields/positional arguments raise `TypeError`. No coercion, rounding, wall clock,
configuration loading, generated identity or I/O occurs.

| Model | Required fields and semantics |
| --- | --- |
| `DecisionKey` | `run_scope`, `symbol`, `timeframe`, `research_basis`, `parameters: SmaCrossoverParameters`, `latest_close_at`. Identity includes full windows and latest visible close, not evaluation time. `None` is allowed only when a bound decision has no visible bars. It does not provide durable exactly-once processing or authenticate run scope. |
| `CausalPriceAssumption` | `reference_bar: HistoricalBar`, `as_of`, `price: Decimal`, `role: PriceRole`, `provenance`. V1 supports only `PriceRole.REFERENCE_CLOSE`: positive finite price must match the supplied bar close **including Decimal representation**. Only BID/ASK bars closed and available by cutoff are accepted. Source headers/timestamps are retained in the bar rather than duplicated as conflicting assertions. Read-only properties expose `symbol`, `timeframe`, `price_basis`, `reference_close_at`, `reference_available_at`. |
| `TradeCandidate` | `research: StrategyDecision`, `key`, `action: TradeAction`, `trade: ProposedTradeRisk`, `reference`, `stop_role: StopRole`, `desired_close_volume`, `portfolio_before: PortfolioSnapshot`, `portfolio_observed_at`, `portfolio_available_at`, `proposed_at`, `provenance`. Full unsized trade, side reference and supplied portfolio are internally bound. Explicit observation/publication fields preserve A68.1 without inventing a verified account. |
| `PlanDecision` | `disposition: PlanDisposition`, `reason: PlanReason`, `research`, `key`, `candidate`. CANDIDATE requires one validated candidate matching the entire research/key. HOLD/REJECTED require `None`; there is no field for an approval, new intent, fill or P&L. |

`PlanDisposition.CANDIDATE` pairs with `PlanReason.UNASSESSED_CANDIDATE`; HOLD
with NO_ACTION; REJECTED with UNSUPPORTED_CONDITION. These are classification
codes, not an implemented policy choosing when to hold or reject. A normal HOLD
may wrap BUY/SELL research when a later policy chooses no action. Invalid object
construction raises; it is not silently converted to a valid fallback order.

## Binding and action rules

- Key symbol/timeframe/research basis/full parameters/latest close must match the
  supplied research record. A candidate's A63 trade decision and a CANDIDATE
  outcome's research must match **every field**, including all SMA Decimal tuples,
  schema and evaluation time. Numeric dataclass equality alone is insufficient.
- Entry must match reference price representation. Reference symbol/timeframe and
  close must match research identity/latest close. Research `as_of`, reference
  cutoff and reference availability must not follow proposal. Equality is valid;
  a future value by one microsecond rejects. This verifies supplied evidence;
  without a historical view it cannot prove that the bar actually was the latest
  or reproduce the research calculation. A75 owns those policy checks.
- Research basis matches `portfolio_before.scope.instrument.price_basis`; it is
  distinct from execution-side reference basis. BUY always uses ASK, SELL BID.
  A66 has no portfolio timeframe field, so none is fabricated. Run scope is a
  caller run label, separate from the portfolio's explicit account scope.
- OPEN_LONG requires BUY, flat portfolio, no close target, OPEN_PROTECTIVE stop
  strictly below entry. OPEN_SHORT requires SELL, flat portfolio, no close target,
  OPEN_PROTECTIVE stop strictly above entry.
- CLOSE_FULL requires an existing position, opposite transaction signal, target
  exactly equal to its full remaining Decimal quantity/representation, and
  CLOSE_ASSESSMENT stop on the closing trade's risk-valid side. It cannot represent
  partial close, reversal, scale-in or hedge. The closing assessment stop does not
  replace or mutate the original OPEN intent/stop in historical evidence.
- REDUCE/REVERSE/scale-in actions are absent from the enum and rejected. No trade
  volume, risk budget or approval is invented. A later A63/A64 stage can reject an
  otherwise valid candidate, including a risk-reducing CLOSE. There is no bypass.

A74 does not enforce a trading timeframe, reference freshness, tick grid, a fixed
stop distance, bid/ask spread consistency or warmup/gap policy. Those are A75+
objectives. It only validates the explicitly supplied value relationships. It
uses accepted public model validators, never accepted private helpers. Nested
A66/A65/A64 validation may reproduce *historical* risk/accounting evidence through
accepted validators; A74 introduces no sizing algorithm, new risk decision, new
intent, simulator call or portfolio-generation call.

## Temporal state boundary (A68.1)

The portfolio snapshot's `as_of` calculation cutoff must not follow proposal.
Observation and publication are distinct caller assertions:

```
portfolio_observed_at <= portfolio_available_at <= proposed_at
max(processed fill horizons, supporting fill evidence availability,
    actual used mark availability) <= portfolio_observed_at
```

The support condition applies only when such supporting evidence exists, including
closing fills that left the account flat. A later publication does not repair an
observation preceding a required mark or fill horizon. Accepted A66 validation also
requires all processed fills/used mark to be known by the snapshot cutoff.
Observation is not inferred from execution time or a mark's earlier observation.

An independently supplied initial state without processed fills/used mark retains
its older observation/publication; no run-start/first-trade floor is invented.
The new fields do not authenticate account assembly, complete history or receipts.
An A66 UNVALUED snapshot can describe an existing position but supplies no equity
for approval; unknown exposure remains unknown. A74 cannot prove absence of pending
work, external positions or duplicate processing. Fresh account/equity/exposure and
run-level sequencing are separate A77/A78 prerequisites.

## Example: explicit unsized OPEN, no automatic policy

```python
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from aiomql_engine.historical_bars import HistoricalBar, HistoricalSeries, PriceBasis
from aiomql_engine.strategy_signals import SmaCrossoverParameters, evaluate_sma_crossover
from aiomql_engine.risk_evaluation import InstrumentRiskMetadata, LossModel, ProposedTradeRisk
from aiomql_engine.simulated_portfolio import PortfolioScope, account_portfolio
from aiomql_engine.autonomous_plans import (
    DecisionKey, CausalPriceAssumption, TradeCandidate, PlanDecision,
    PriceRole, TradeAction, StopRole, PlanDisposition, PlanReason,
)

start = datetime(2026, 1, 1, tzinfo=timezone.utc)
frame = timedelta(minutes=1)
now = start + 6 * frame
bars = tuple(HistoricalBar(symbol='EURUSD', timeframe=frame, price_basis=PriceBasis.BID,
    open_at=start+i*frame, close_at=start+(i+1)*frame, available_at=start+(i+1)*frame,
    open=D(p), high=D(p), low=D(p), close=D(p), provenance='synthetic-research')
    for i, p in enumerate((5, 4, 3, 2, 1, 9)))
series = HistoricalSeries(symbol='EURUSD', timeframe=frame, price_basis=PriceBasis.BID, bars=bars)
decision = evaluate_sma_crossover(series.view(as_of=now),
    SmaCrossoverParameters(short_window=3, long_window=5))
metadata = InstrumentRiskMetadata(symbol='EURUSD', price_basis=PriceBasis.BID,
    loss_model=LossModel.LINEAR_PRICE_DISTANCE, loss_currency='USD', conversion_currency='USD',
    loss_per_price_unit_per_volume=D('100000'), conversion_to_account=D('1'),
    volume_min=D('.01'), volume_max=D('5'), volume_step=D('.01'),
    observed_at=start, valid_until=now+frame)
scope = PortfolioScope(account_scope='synthetic-account', account_currency='USD',
    initial_balance=D('10000'), initial_at=start, initially_flat=True,
    history_complete_through=now+frame, instrument=metadata,
    volume_units='synthetic-unit', provenance='caller-flat-history')
book = account_portfolio(scope, (), as_of=now, mark=None)
side = HistoricalBar(symbol='EURUSD', timeframe=frame, price_basis=PriceBasis.ASK,
    open_at=now-frame, close_at=now, available_at=now,
    open=D('1.1000'), high=D('1.1000'), low=D('1.1000'), close=D('1.1000'),
    provenance='synthetic-side')
reference = CausalPriceAssumption(reference_bar=side, as_of=now, price=side.close,
    role=PriceRole.REFERENCE_CLOSE, provenance='caller-close-assumption')
key = DecisionKey(run_scope='synthetic-run', symbol=decision.symbol,
    timeframe=decision.timeframe, research_basis=decision.price_basis,
    parameters=decision.parameters, latest_close_at=decision.decision_at)
candidate = TradeCandidate(research=decision, key=key, action=TradeAction.OPEN_LONG,
    trade=ProposedTradeRisk(decision=decision, entry=reference.price, stop=D('1.0900')),
    reference=reference, stop_role=StopRole.OPEN_PROTECTIVE, desired_close_volume=None,
    portfolio_before=book, portfolio_observed_at=now, portfolio_available_at=now,
    proposed_at=now, provenance='caller-unsized-example')
result = PlanDecision(disposition=PlanDisposition.CANDIDATE,
    reason=PlanReason.UNASSESSED_CANDIDATE, research=decision, key=key, candidate=candidate)
assert result.candidate is candidate and not result.broker_execution_authorized
```

The prices/metadata are deliberately synthetic, not broker specifications or a
profitable strategy. The caller supplies this example; no autonomous plan generator
exists in A74. Run focused tests with the standard-library offline runner:

```powershell
python -B -m unittest discover -s tests/offline -p test_autonomous_plans.py -v
```

No package-root export/CLI change, MT5 SDK import, I/O, worker, polling/recovery,
production write or broker authorization is added. Readiness v1 remains unchanged:
READY unreachable, ready_supported=false, actions_authorized=false,
operational_verification=null. Stops are sizing assumptions, not installed orders;
post-fill risk is not validated. A75 requires its own authorization.

## OWE-05 — Đọc kết quả khớp mô phỏng

Sau khi tạo và gắn kịch bản chờ, gọi
`mo_phong_khop(cho, chuoi, luc=...)` trong `aiomql_engine.khop_kich_ban_cho`.
Từ lúc đề xuất đến trước hạn, kết quả là `None`. Từ đúng hạn, A65 nhận
cửa sổ và chi phí gốc cùng chuỗi đầy đủ, kể cả nến có bằng chứng đến trễ.
Giữ nguyên `FillOutcome.reason` để phân biệt thiếu bằng chứng với sai phạm vi.
Hàm không xóa pending hoặc cập nhật danh mục. Xem `tests/offline/test_khop_kich_ban_cho.py`.

## OWE-06 — Kiểm thử tích hợp kế toán offline

Các mốc đã kiểm tra theo từng nhóm test chọn lọc trên Python 3.13 gồm
OWE-03 `4f50eb6` (121/121), OWE-04 `8eb3fb8` (132/132) và OWE-05
`b4d5213` (172/172). OWE-06 đạt 215/215 khi thêm 40 test A66 và
3 test trong `tests/offline/test_vong_doi_mo_phong.py`.

Kịch bản OPEN giả lập chiếu lại từ danh mục gốc tại hạn ban đầu.
Mỗi lần chiếu có một giao dịch và một khoản phí nếu khớp. Khi chưa có
giá định giá, equity chưa xác định. Đây chỉ là phép chiếu trong test,
chưa xóa pending, cập nhật controller hay đánh giá rủi ro sau khớp.
Không dùng cho giao dịch thật hoặc demo.

## OWE-07 — Chiếu CLOSE_FULL từ vị thế BUY giả lập

Từ OWE-06 (`bca3a5b`), chạy lại 215 test cùng 3 ca đóng vị thế, đạt
218/218 trên Python 3.13 offline. Giá mở 1,1012, BID 1,0994 và trượt giá
0,0002 cho giá đóng 1,0992. Đóng đủ 0,09 giữ giao dịch mở, thêm đúng
một giao dịch đóng và đưa số dư về 9.979,50 sau tổng phí 2,50.
Chiếu lại từ cùng đầu vào cho cùng kết quả. Bằng chứng trễ hoặc giá
SELL tốt hơn đề xuất dẫn đến NO_FILL trong hai ca còn lại.
Test không quyết định thời điểm xóa pending, chuyển mốc hay đánh giá
rủi ro sau khớp. Không dùng cho giao dịch thật hoặc demo.

## OWE-09 — Chiếu danh mục chỉ đọc

`khop_kich_ban_cho.chieu_danh_muc(cho, chuoi, luc=..., gia_dinh_gia=...)`
trả cặp kết quả A65 và danh mục A66. Trước hạn cả hai đều là `None`.
Với `NO_FILL`, hàm giữ nguyên lý do và không tạo danh mục mới. Với
`FILLED`, hàm dùng danh mục gốc của candidate và hạn của pending,
kể cả khi gọi muộn. Bên gọi phải truyền giá định giá hoặc `None`.
Vị thế mở thiếu giá hoặc nhận giá sau hạn vẫn chưa có equity tại hạn.

Các ca OPEN và CLOSE_FULL từ OWE-07 (`bee0184`) đã chuyển sang gọi hàm này.
Nhóm 11 module offline đạt 221/221 trên Python 3.13. Phép chiếu không
quyết toán, xóa pending, đổi mốc controller hoặc đánh giá rủi ro sau khớp.

## OWE-11 — Bằng chứng sau khớp trên bản chiếu OWE-09

Trong dữ liệu giả lập, khi thiếu giá định giá và quyết định cấp hạn mức mở,
A77.1c trả `UNKNOWN`. Với quyết định gốc, rủi ro mở 202 vượt hạn mức 200
nên kết quả là `BREACH` dù chưa biết tổng mức phơi nhiễm.
Sau CLOSE_FULL, ngay cả khi giả định bản chiếu không còn pending và mức
phơi nhiễm bằng 0, hai kiểm tra rủi ro mở vẫn thiếu căn cứ nên kết quả là
`UNKNOWN`. Các giả định này chỉ dùng trong test, không đổi trạng thái
controller hay quy định cách quyết toán.

## Đọc kết quả mô phỏng offline

Chỉ đọc trạng thái và mã lý do của bước đã chạy. Không ghi log toàn bộ
đối tượng, thông tin tài khoản, nguồn dữ liệu (`provenance`), giá hoặc số dư.

| Bước và ca giả lập | Cách đọc |
| --- | --- |
| [Gate hoãn sự kiện](../tests/offline/test_autonomous_research_gate.py#L102-L107) | `status=DEFER` và `reason=PENDING_SCENARIO` cho biết còn kịch bản chờ, kể cả khi danh mục đang phẳng. |
| [Pipeline từ chối](../tests/offline/test_autonomous_decision_pipeline.py#L101-L107) | `result.reason` là `RiskBridgeReason.A63_REJECTED`. Đọc `result.risk_decision.reason` để biết lý do cụ thể, trong ca này là `NO_RISK_BUDGET`. |
| [Trước hạn](../tests/offline/test_vong_doi_mo_phong.py#L129-L132) | `chieu_danh_muc` trả `(None, None)`. A65 chưa chạy. |
| [Bằng chứng đến trễ](../tests/offline/test_vong_doi_mo_phong.py#L133-L144) | A65 đã chạy. `status=NO_FILL` với `reason=EVIDENCE_UNAVAILABLE` nghĩa là bằng chứng của nến đầu đủ điều kiện chưa có tại hạn. |
| [Khớp nhưng thiếu giá định giá](../tests/offline/test_vong_doi_mo_phong.py#L145-L164) | A65 trả `FILLED`. A66 trả `valuation_status=UNVALUED` với `valuation_reason=MISSING_MARK` nếu thiếu giá, hoặc [`UNAVAILABLE_MARK`](../tests/offline/test_vong_doi_mo_phong.py#L84-L103) nếu giá đến sau hạn. |
| [Rủi ro sau khớp](../tests/offline/test_vong_doi_mo_phong.py#L63-L83) | A77.1c trả `UNKNOWN` khi còn kiểm tra thiếu căn cứ và chưa xác định vi phạm. Nếu đã có vi phạm, `BREACH` được ưu tiên. Đọc `breaches` và `unknown_checks` để phân biệt hai nhóm. |

[Đóng hết vị thế](../tests/offline/test_vong_doi_mo_phong.py#L237) vẫn có thể
cho kết quả `UNKNOWN` vì thiếu căn cứ đánh giá rủi ro mở.

## OWE-15 — Quyết toán một lần trong mô phỏng offline

`quyet_toan_mo_phong.quyet_toan` trả trạng thái, lý do và đánh giá A77.1c
nếu đã ghi khớp. Bên gọi cung cấp chuỗi lịch sử, giá định giá (có thể
`None`), mốc UTC và bằng chứng rủi ro. `xac_nhan_het_cho` là xác nhận
của bên gọi cho bản chiếu, không được suy ra từ việc danh mục đã phẳng.

Với FILLED hợp lệ, danh mục và `last_settled_horizon` dùng hạn gốc.
Thứ tự bắt buộc là hạn ≤ quan sát ≤ công bố ≤ thời điểm gọi.
Controller dùng thời điểm gọi, giữ mốc nến đã xét và bỏ pending trong
cùng lần tạo trạng thái mới. Gọi lại trên trạng thái này trả
`KHONG_CO_CHO`. Danh mục cũ không được dùng cho quyết định mới.

`SETTLED` chỉ cho biết không còn pending. Vi phạm đã biết vẫn khóa
quyết định. Chưa có quy tắc cấp lại `KNOWN`, kể cả khi A77.1c trả
`WITHIN_DECLARED_MODEL`. Kết quả đánh giá chi tiết được giữ riêng.

Trước hạn, hàm trả `CHUA_DEN_HAN`. Với NO_FILL, hàm giữ mã A65.
Thời điểm sai hoặc dữ liệu không hợp lệ không thay đổi trạng thái gốc.
Hàm không tự thử lại, hủy hoặc gia hạn. Xem [test quyết toán](../tests/offline/test_quyet_toan_mo_phong.py).

## OWE-19 — Kết thúc thủ công khi không khớp

Từ hạn gốc trở đi, gọi riêng `khop_kich_ban_cho.ket_thuc_khong_khop` với
đúng pending của trạng thái hiện hành, lý do và thời điểm UTC. Hai nến
liên tiếp phải liền nhau và đã công bố tại hạn gốc. Nến trước bao phủ
thời điểm đề xuất, nến sau là nến đầu mở sau đề xuất. Chỉ kết thúc khi
A65 xác minh `PRICE_IMPROVEMENT_UNSUPPORTED`. Với `NO_ELIGIBLE_BAR`,
`BAR_OUTSIDE_HORIZON`, `EVIDENCE_UNAVAILABLE` hoặc dữ liệu sai, yêu cầu
bị từ chối và pending vẫn còn.

Thao tác lưu dấu vết, giữ mốc nến và `last_settled_horizon`, không tạo
giao dịch, phí hoặc lần thử lại. Bên gọi phải giữ trạng thái mới nhất.
Hàm thuần không lưu bền và không bảo đảm xử lý đúng một lần giữa nhiều
tiến trình hoặc khi dùng lại bản trạng thái cũ.

Cổng bỏ qua bước có `evaluated_at` trước lúc kết thúc thủ công dù
`considered_at` muộn hơn. Từ đúng mốc này, vẫn cần danh mục tươi,
`KNOWN` đã có và bước liền trước khớp mốc nến đã xét. Nếu thiếu bước
tiền nhiệm phù hợp, cổng trả `MISSING_PREDECESSOR`, không tự nhảy mốc.
Xem [test kết thúc thủ công](../tests/offline/test_ket_thuc_khong_khop.py).

## OWE-24 — Giới hạn xác minh bước replay trước lúc kết thúc thủ công

Khi mốc nến là phút 6 và kết thúc thủ công ở phút 9, các bước phút 7–8
bị chặn. Bước phút 9–10 thiếu tiền nhiệm khớp mốc ngay cả với danh mục
tươi và `KNOWN`. Chưa cho phép tiến mốc dựa trên mã chặn của cổng.

[Đối chứng A62](../tests/offline/test_bang_chung_replay.py) cho thấy có thể
bỏ bước phút 7 và khai hai nến cùng đến phút 8 mà cấu trúc replay vẫn hợp lệ.
A62 không giữ nến nguồn. Hai nến thực thi trong dấu vết NO_FILL có thể thuộc
phía giá khác. Cần căn cứ độc lập gắn từng đợt công bố với chuỗi nghiên cứu
gốc và lần chạy trước khi có thể ghi dấu tuần tự mà không tính lại tín hiệu.

## OWE-27 — Phiên thử nghiệm offline cho lần chạy mới

`phien_replay.tao_phien(goc, nguon, parameters=..., as_of=...)` chỉ nhận
trạng thái đầu phẳng, đã có `KNOWN`, chưa có giao dịch, pending, lịch sử
hoặc mốc nến. Phiên chụp nến BID đã công bố đến cutoff UTC và chạy A62
một lần từ `goc.as_of`. Bước đầu phải đóng và công bố đúng mốc này.

1. Dùng `phien.bid` và `phien.su_kien` cho pipeline hiện có ở bước đầu.
   Gọi `dang = phien.gan_cho(cho)` với pending được tạo từ chính bước đó.
2. Gọi `sau = dang.ket_thuc(cho, chuoi_khop, luc=..., ly_do=...)` theo OWE-19.
3. Với mốc 6 và kết thúc ở phút 9, gọi riêng `bay = sau.ghi_dau(1)`
   rồi `tam = bay.ghi_dau(2)`. Chỉ số bắt đầu từ 0. Mỗi lần chỉ nhận một nến
   công bố trước lúc kết thúc. Nến mới phải liền kề. Đọc dấu vết tại `tam.lich_su`.
4. Dùng A66 với đúng `tam.pham_vi`, sổ trống và mốc mới để cung cấp danh mục
   cho `tam.kiem_tra(3, danh_muc=..., quan_sat=..., cong_bo=..., considered_at=...)`.
   Cần mốc quan sát từ khi kết thúc, công bố không sau lúc xét và danh mục
   tại đúng lúc xét. Kết quả chỉ là đánh giá cổng, không tiêu thụ bước 3.
   Bước 4 vẫn thiếu tiền nhiệm nếu chưa xử lý bước 3.

Phiên không nhập lịch sử cũ, không hỗ trợ vượt khoảng trống hoặc gộp nến
để tiến mốc. Các nhánh bất biến chỉ có hiệu lực trong bộ nhớ. Bên gọi
giữ phiên mới nhất và chịu trách nhiệm về nguồn ban đầu, độ đầy đủ và
các mốc quan sát thực tế. Không có lưu bền hay bảo đảm chống lặp giữa
các nhánh. Không xuất trạng thái đã tiến mốc, không nối bộ chạy tự động.

OWE-27b chỉ cho phép xét bước đầu tiên chưa ghi theo chỉ số replay.
Nếu nến cũ công bố giữa phút 8 và 9, hai đợt có thể cùng mốc đóng phút 8.
Bước phút 9 vẫn nhận `DEFER / MISSING_PREDECESSOR` khi bỏ qua đợt đó.

OWE-29 cho phép ghi chính đợt đó nếu phiên đã ghi nhận một nến duy nhất
đóng trước mốc hiện tại và công bố trước lúc kết thúc thủ công. Dấu vết
giữ riêng `moc_dong_nen` và lúc công bố. Chỉ số tăng một, mốc đóng giữ nguyên.

### Chạy ví dụ nến cũ đến trễ

Từ gốc kho trong môi trường Linux đã chặn mạng bằng seccomp, chạy riêng
[ca mô phỏng](../tests/offline/test_phien_replay.py#L200-L240) với dữ liệu giả.

```bash
PYTHONPATH=src:tests/offline python3.13 -B -S -m unittest -v test_phien_replay.KiemTraPhien.test_khong_bo_qua_dot_cong_bo_giu_nguyen_moc_dong
```

Khi đạt, unittest in `OK`. Để đọc các kiểm tra, theo dõi mốc đóng mới nhất
từ phút 6 → 7 → 8 → 8 (nến đóng phút 0 vừa công bố) → 9.
Sau khi kết thúc thủ công NO_FILL ở phút 9, so sánh hai ảnh chụp độc lập
của phiên phẳng có sẵn `KNOWN`, mỗi lần dùng danh mục tươi cùng phiên.

- Đã ghi bước 1 và 2. Thử bước 4 (phút 9) lúc phút 10 cho `DEFER / MISSING_PREDECESSOR`.
- Ghi thêm bước 3 cho nến cũ, giữ mốc phút 8. Thử bước 4 lúc phút 9 cho
  `ALLOW / ELIGIBLE`. Cổng chỉ trả kết quả, không tiêu thụ bước 4, mở giao dịch hay cấp lại `KNOWN`.

### Ghi thủ công từng HOLD trong phiên mới (OWE-33)

Dùng `tao_phien_hold` với nguồn BID, ASK và chính sách tường minh ngay khi tạo phiên.
Giá ASK tại lúc gắn phải khớp tham chiếu của đề xuất mở. Sau NO_FILL thủ công và
ghi đủ các bước cũ, gọi `ghi_hold` với chỉ số kế tiếp và cùng bộ dữ liệu như `kiem_tra`.
Phiên lấy hai phía giá tại lúc đánh giá, kiểm tra độ tươi tới lúc xét và yêu cầu
adapter xác nhận `HOLD_SIGNAL`, `HOLD`, `NO_ACTION` trên đúng quyết định của bước đó.
A75.1 trả HOLD sớm nên phiên kiểm riêng sự liên tục của BID và giá tham chiếu.
`NO_CANDIDATE` của pipeline không đủ chứng minh HOLD.

Mỗi lần thành công, phiên lưu chỉ số, khóa, mốc cũ và mới, thời điểm xét, lý do
và lịch sử ghi dấu. `lich_su_hold()` trả bản sao. Biên nhận cuối trong phiên xác định
mốc chính thức cho cổng và lần ghi tiếp theo. Bước đã dùng trả `DUPLICATE_OR_OLDER_CLOSE`.
Chỉ nhánh ghi HOLD đầu tiên được tiếp tục, từng bước liền kề, với danh mục tươi
đúng phạm vi và quan sát không trước lần xét vừa ghi. Adapter kiểm cổng một lần khi ghi.

Các nhánh cùng phiên dùng chung khóa trong bộ nhớ. Ghi trùng, sai dữ liệu, bị chặn
hoặc non-HOLD đều bị từ chối và giữ mốc. Không xuất trạng thái controller, không
tự chạy bước mới, cấp lại KNOWN hay tạo giao dịch. Không lưu bền hoặc chống trùng
giữa các phiên hay tiến trình.

### Đọc lý do của bước mới

Sau khi kết thúc thủ công trong `tao_phien_hold`, gọi `bao_cao` với cùng chỉ số và
dữ liệu như `kiem_tra`. Kết quả chỉ gồm `trang_thai` và `ly_do`.

- `BI_CHAN` giữ mã của cổng hoặc lý do thiếu tiền nhiệm, trùng bước.
- `TU_CHOI` kèm lý do eligibility hoặc `INVALID_EVIDENCE` khi không xác minh được đầu vào.
- `HOLD / NO_ACTION` đã qua kiểm tra giá và thời điểm của phiên.
- `NON_HOLD / UNASSESSED_CANDIDATE` chỉ cho biết adapter dựng được đề xuất chưa đánh giá rủi ro.

Đọc không đổi mốc, không ghi lịch sử và không cấp quyền. `ghi_hold` luôn tự xác minh lại.

### Gắn OPEN thủ công sau NO_FILL (OWE-37)

Trong phiên tạo bằng `tao_phien_hold`, sau khi kết thúc thủ công và ghi đủ bước cũ,
gọi `mo_cho(i, ...)` cho bước mới liền kề, kể cả sau HOLD. Cung cấp cùng bộ
`danh_muc`, `quan_sat`, `cong_bo`, `considered_at` như khi đọc cổng, kèm
`exposure`, `budget`, `instrument`, `risk_policy`, `max_account_age`, `window` và `costs`.
Exposure phải gắn đúng đối tượng danh mục, ngân sách dùng đúng phạm vi của nhánh.
Phiên lấy BID và ASK tại lúc đánh giá. Cửa sổ bắt đầu tại lúc xét. Không nhận giá
thay thế, báo cáo, quyết định, intent hay pending bên ngoài làm căn cứ cấp OPEN.

Phiên chạy lại adapter và pipeline với cùng sự kiện. Sau khi A63 và A64 chấp nhận,
thao tác gắn còn phải xác minh cửa sổ, chi phí, danh mục và quyết định gốc.
Chỉ `da_gan=True` xác nhận vừa gắn thành công. Phiên lưu riêng chỉ số và trạng thái
có pending cùng mốc đóng. Nếu đã có pending, yêu cầu sau trả `PENDING_SCENARIO`
cùng chỉ số và mốc đang giữ. Mọi nhánh đều bị chặn ghi thêm HOLD hoặc OPEN.

Nếu chưa gắn được, xem `ly_do`. Không tiến mốc hay tự thử lại. Có thể nộp lại thủ công
khi có đủ căn cứ và bước chưa bị tiêu thụ. Khóa chỉ bảo vệ trong một phiên bộ nhớ.
Chưa nối khớp hoặc quyết toán cho pending mới. Không gửi lệnh hay ghi phí.

Trong phiên hỗ trợ OPEN, lần gắn pending đầu tiên thành công xác định cấu hình
`RiskPolicy` chung cho mọi nhánh. Vẫn phải truyền `risk_policy` khi gọi `mo_cho`.
Bản sao đúng kiểu và cùng cấu hình được chấp nhận. Đổi giới hạn hoặc biểu diễn
Decimal trả `SAI_CHINH_SACH` và giữ mốc. Ngân sách, exposure và thông số công cụ
vẫn phải được cung cấp và kiểm tra theo thời điểm của từng quyết định.

### Xem trước khớp OPEN trong phiên

Trên đúng nhánh vừa gắn OPEN, gọi `gan_nguon_khop(chuoi)` một lần với
`HistoricalSeries` thực thi tổng hợp độc lập. Phiên kiểm tra và sao chép toàn bộ
chuỗi theo thứ tự, đúng mã và phía giá của mô hình phí. Khung thực thi có thể
khác khung nghiên cứu. Chuỗi là dữ liệu lưu trữ do bên gọi cung cấp, không xác
thực được nguồn gốc hay sự đầy đủ. Không thể thay nguồn đã gắn, kể cả chuỗi rỗng.

Gọi `xem_khop(luc=...)` với UTC từ lúc đề xuất. Kết quả bất biến chỉ có
`trang_thai`, `ly_do` và `han`. Trước hạn trả `CHUA_DEN_HAN` mà không gọi A65.
Từ đúng hạn, nếu chưa gắn nguồn thì trả `THIEU_NGUON`. Hai trạng thái này không
có lý do A65. Khi đã có nguồn, xem lại vẫn dùng cửa sổ và chi phí gốc.
A65 chọn lần mở nến đầu tiên sau đề xuất trước khi xét thời điểm công bố.
`NO_FILL / EVIDENCE_UNAVAILABLE` giữ nguyên dù nến sau đã công bố trước hạn.

Xem trước không đổi mốc, ghi phí, cập nhật danh mục hay giải phóng pending.
Kết quả không cấp quyền quyết toán. Nếu sau này được duyệt, phải tính lại độc lập.

### Quyết toán OPEN thủ công trong phiên

Gọi `chot_khop` trên nhánh đã gắn OPEN và nguồn thực thi. Không cần xem trước.
Thao tác không nhận kết quả xem trước, pending, chuỗi giá hoặc tín hiệu thay thế.
Trên chính khung thực thi, nến phủ lúc đề xuất phải đã công bố tại hạn và đóng
đúng lúc nến đầu tiên sau đề xuất mở. Thiếu cặp này trả `THIEU_BAO_PHU`, kể cả
khi xem trước cho FILLED. Đây chỉ là kiểm tra cục bộ trên nguồn đã gắn.

Truyền rõ `luc`, `quan_sat`, `cong_bo` theo UTC với hạn gốc ≤ quan sát ≤ công bố ≤ lúc gọi.
Truyền `gia_dinh_gia` có sẵn tại hạn hoặc `None`, cùng các đầu vào của `quyet_toan` gồm
`cong_bo_cong_cu`, `tuoi_gia_toi_da`, `gioi_han` (đúng phạm vi nhánh hoặc `None`),
`xac_nhan_het_cho` và `nguon_phoi_nhiem`. Không tự suy giá, hạn mức hay thời điểm.

Trước hạn không gọi A65. Từ hạn gốc, tính lại theo A65, A66 và A77 khi đủ điều kiện.
Nến đầu công bố muộn vẫn được A65 xét trước nến sau. NO_FILL, thiếu nguồn hoặc lỗi
giữ pending và mốc, không tự thử lại. Chỉ `DA_GHI_NHAN` kết thúc phiên với một
giao dịch và phí theo A66 tại hạn gốc. Mốc nến giữ nguyên. Biên nhận phân biệt
kết quả A77 với sức khỏe controller. UNKNOWN hoặc BREACH vẫn giữ kế toán.
Không cấp lại KNOWN kể cả khi nằm trong giới hạn. Không xử lý bước mới sau khi ghi.
Khóa chỉ chống ghi trùng trong cùng phiên bộ nhớ.

### Kết thúc thủ công OPEN không khớp trong phiên

Trên nhánh đã gắn OPEN và nguồn riêng, gọi `ket_thuc_mo(luc=..., ly_do=...)`
từ hạn gốc, với thời điểm UTC và lý do không để trống. Không truyền pending,
nguồn thay thế hoặc kết quả xem trước. Q05 kiểm lại hai nến liền kề phủ lúc đề xuất
và lần mở đầu tiên sau đề xuất. Cả hai phải đã công bố tại hạn gốc.

Chỉ `PRICE_IMPROVEMENT_UNSUPPORTED` được trả về khi đã thêm một dấu kết thúc.
FILLED, lý do khác, thiếu căn cứ hoặc thao tác lặp bị từ chối bằng `ValueError`.
Không tự thử lại. Thao tác dùng chung khóa với `chot_khop`, giữ danh mục, phí,
lịch sử, mốc nến, mốc quyết toán và rủi ro hiện có. Không ghi giao dịch.

Trên nhánh cũ, `bao_cao` và `mo_cho` báo `DA_KET_THUC_KHONG_KHOP`.
`kiem_tra` từ chối bằng `ValueError` vì cổng lõi không có mã kết thúc phiên này.
Nhánh cũ không xét bước mới. Khóa chỉ có hiệu lực trong bộ nhớ phiên.

### Q11 và Q12 — Ghi một HOLD sau NO_FILL đã xác minh

Trong [dữ liệu giả của ca Q12](../tests/offline/test_phien_replay.py#L1313-L1339),
`self.cho_tiep_noi()` đã gọi `ket_thuc_mo` thành công ở phút 10. Đợt BID và ASK
liền kề được công bố một nhịp sau đó. Ví dụ dưới đây dùng các hàm của lớp kiểm thử.

```python
from aiomql_engine.autonomous_research_gate import ResearchGateStatus

tam, _ = self.cho_tiep_noi()
luc = gia.at(10) + mau.TICK
moi = tam.tiep_noi(luc=luc)  # Chỉ cấp một lần, không xét tín hiệu.
dau = self.tuoi(moi, luc + mau.TICK)
assert moi.kiem_tra(4, **dau).status is ResearchGateStatus.ALLOW
assert moi.con_tro == (3, gia.at(9))

# Thao tác thủ công riêng, chỉ thành công khi Q09 xác nhận HOLD.
dau_ghi = moi.ghi_hold(4, **dau)
assert moi.hold_da_ghi() == dau_ghi
assert moi.con_tro == (4, gia.at(10))
```

`kiem_tra` chỉ đọc. Ngay cả BUY cũng có thể qua cổng. `ghi_hold` kiểm lại danh mục
Q05, thời điểm và bằng chứng. Khi thành công, biên nhận ghi `NO_ACTION` và
`HOLD_SIGNAL`. Gọi ghi lần hai bị từ chối. Không có OPEN kế tiếp hay phục hồi
xuyên tiến trình. Nhánh cũ vẫn khóa.

Để tái hiện [ca ghi HOLD](../tests/offline/test_phien_replay.py#L1530-L1572),
chạy từ gốc kho trong môi trường offline đã chặn mạng bằng seccomp.

```sh
PYTHONPATH=src:tests/offline python3.13 -B -S -m unittest -v test_phien_replay.KiemTraPhien.test_q12_ghi_mot_hold_dung_moc_va_ly_do
```
