# Deterministic causal SMA replay (A62)

`aiomql_engine.causal_replay` is a finite, caller-invoked research layer over
A60 `HistoricalSeries`/`HistoricalView` and A61 `evaluate_sma_crossover`.
It preserves their validation, observation-based gap policy and Decimal rounding.

## Public API

- `run_sma_replay(series, parameters, *, start_at, end_at) -> ReplayResult`
- `ReplayStep(evaluated_at, newly_available_bar_count, decision)`
- `ReplayResult(symbol, timeframe, price_basis, start_at, end_at, parameters,
  source_bar_count, provenance, steps, schema_version=1)`

Models are frozen, slotted, keyword-only dataclasses with validated exact types.
`ReplayStep.decision` is the accepted immutable A61 `StrategyDecision`.
`latest_visible_bar_at` and `visible_bar_count` are properties of its causal scope.
`ReplayResult.evaluated_step_count`, `buy_count`, `sell_count` and `hold_count`
are derived properties; counts include only evaluations inside the interval.
No raw bars, views or source-series references are retained in either output model.

## Clock and interval

Bounds must be explicit canonical UTC datetimes (`tzinfo is timezone.utc`).
The interval is closed: **[start_at, end_at]**, with `start_at <= end_at`.
Naive, local-zone, wrong-type and reversed bounds are rejected before evaluation.
Equal bounds select a single point: one evaluation if an arrival exists there,
otherwise none. An interval without arrivals returns empty steps and zero decision
counts, without manufacturing a HOLD or an evaluation at either endpoint.

The clock consists of the sorted **distinct availability timestamps** inside the
interval. At each timestamp the runner constructs `series.view(as_of=timestamp)`
and calls A61 once. All bars sharing that timestamp become visible together.
A60 requires both `close_at <= as_of` and `available_at <= as_of`; close time is
never substituted for delayed availability. Pre-start available bars remain in
views for warm-up, without producing pre-start evaluations.

Source bars are fully revalidated before clock construction, including bars beyond
the cutoff. Invalid order, overlap or values are rejected without sorting or repair.
Only clock timestamps are sorted. If later bars arrive before older delayed bars,
the visible subset remains in source order. A late insertion can change the strategy
history while the latest visible close stays unchanged. It can also leave a crossover
unchanged; the record captures each evaluation, without deduplicating signals into
trading actions. Gaps remain absent observations, with no interpolation or reset.

Each step records `evaluated_at`, the batch's `newly_available_bar_count`, and its
A61 decision. `latest_visible_bar_at` is the latest visible **close** and can be
earlier than evaluation time. `visible_bar_count` includes pre-start history.

`source_bar_count` means all source bars **available by end_at**, including
pre-start bars. It deliberately excludes unavailable bars rather than disclosing the
length of the full future-bearing input. `provenance` is the distinct labels of those
known bars in first source-occurrence order. These are caller assertions, not verified
market-data authenticity. No provenance from unavailable bars appears in the result.
Thus appending or changing valid unavailable bars leaves the entire earlier result
equal, including counts/provenance. Whole-source validity is still required.

## Hand-calculated timelines

For one-minute bars beginning at `2026-01-01T00:00:00Z`, each available at close,
short window 3 and long window 5:

| Availability (UTC) | BUY fixture close | SELL fixture close | Decision |
| --- | ---: | ---: | --- |
| 00:01 | 5 | 5 | HOLD / INSUFFICIENT_HISTORY |
| 00:02 | 4 | 6 | HOLD / INSUFFICIENT_HISTORY |
| 00:03 | 3 | 7 | HOLD / INSUFFICIENT_HISTORY |
| 00:04 | 2 | 8 | HOLD / INSUFFICIENT_HISTORY |
| 00:05 | 1 | 9 | HOLD / INSUFFICIENT_HISTORY |
| 00:06 | 9 | 1 | BUY / BUY_CROSSOVER or SELL / SELL_CROSSOVER |

At 00:06 the BUY fixture has previous SMAs `(2, 3)` and current `(4, 3.8)`;
the SELL fixture has previous `(8, 7)` and current `(6, 6.2)`.
Each result has five HOLDs and one crossover. If the sixth bar is available only
at 00:08, its crossover occurs at 00:08 with latest visible close 00:06. If all six
bars first arrive at 00:06, there is one evaluation using all six, with no earlier HOLDs.

~~~python
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from aiomql_engine.historical_bars import HistoricalBar, HistoricalSeries, PriceBasis
from aiomql_engine.strategy_signals import SmaCrossoverParameters, Signal
from aiomql_engine.causal_replay import run_sma_replay

start = datetime(2026, 1, 1, tzinfo=timezone.utc)
frame = timedelta(minutes=1)
bars = tuple(
    HistoricalBar(
        symbol="EURUSD", timeframe=frame, price_basis=PriceBasis.BID,
        open_at=start + i*frame, close_at=start + (i+1)*frame,
        available_at=start + (i+1)*frame,
        open=Decimal(value), high=Decimal(value), low=Decimal(value), close=Decimal(value),
        provenance="synthetic-example",
    )
    for i, value in enumerate(("5", "4", "3", "2", "1", "9"))
)
series = HistoricalSeries(symbol="EURUSD", timeframe=frame, price_basis=PriceBasis.BID, bars=bars)
result = run_sma_replay(
    series, SmaCrossoverParameters(short_window=3, long_window=5),
    start_at=start, end_at=start + 6*frame,
)
assert result.evaluated_step_count == 6
assert (result.buy_count, result.sell_count, result.hold_count) == (1, 0, 5)
assert result.steps[-1].decision.signal is Signal.BUY
assert result.steps[-1].decision.current_long_sma == Decimal("3.8")
~~~

## Execution, failures and boundaries

Identical valid inputs yield equal output without mutation, wall clock, timezone
configuration, randomness, UUIDs, environment reads, caching or I/O. The module
imports only dataclasses/datetime and accepted A60/A61 modules. It invokes no
filesystem, SQLite, network, native MetaTrader5, execution or supervisor operation.
The existing package initializer is unchanged; replay never invokes its runtime APIs.

Execution is synchronous and finite: at most one step per source bar, fewer when
arrivals coincide or fall outside the interval. No step limit or silent truncation
is applied. With n source bars and m steps, clock construction takes O(n + m log m),
and A60 view validation/filtering takes O(m*n), plus A61 calculations; callers own
finite input size. Memory includes the finite clock, current view and result steps.
There are no background workers, retries, sleeps, polling or recovery. No cancellation
API is introduced; a caller interrupt or evaluator exception propagates immediately,
without retry or a returned partial-success result. Invalid runner input raises a
sanitized `ValueError`; evaluator errors retain their original failure semantics.

Research signals do not authorize execution or establish profitability. A62 introduces
no orders/intents, sizing, risk approval, simulated execution, fills, P&L, portfolio,
trading transport, data acquisition, scheduling or persistence. Existing readiness
schema v1 and false authorization flags are unchanged; READY remains unreachable.
Main, A60/A61 and production behavior remain untouched. Full regression is deferred
to the controlled integration checkpoint.

## OWE-25 — Đối chiếu lịch công bố offline

Khi còn giữ chuỗi nghiên cứu gốc của lần chạy, dùng
`dot_cong_bo.ghi_dot_cong_bo(nguon, start_at=..., as_of=...)` để đọc các
đợt công bố trong khoảng UTC gồm cả hai đầu. Nến đã có trước khoảng
được tính vào tổng. Nến đến trễ thuộc đợt công bố thực tế của nó.

`khop_lich_cong_bo(nguon, replay, parameters=..., start_at=..., as_of=...)`
so lịch với toàn bộ replay của đúng khoảng và tham số do bên tạo cung cấp.
Kết quả khớp chỉ xác nhận các mốc, số lượng và phạm vi mà A62 biểu diễn.
Không thể dùng nó để chứng minh giá, tín hiệu, nguồn đầy đủ hay cùng lần
chạy. A67 không giữ chuỗi gốc trong kết quả. Hàm chưa nối vào controller
và không cho phép tiến mốc nến từ replay cũ.
