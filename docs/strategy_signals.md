# Pure SMA crossover research signals

A61 adds aiomql_engine.strategy_signals above the A60 historical-bar contract.
Call evaluate_sma_crossover(view, parameters) with an exact HistoricalView and
explicit SmaCrossoverParameters. The function returns an immutable StrategyDecision.

## Public models

Signal contains BUY, SELL and HOLD. SignalReason contains INSUFFICIENT_HISTORY,
BUY_CROSSOVER, SELL_CROSSOVER and NO_CROSSOVER.

SmaCrossoverParameters is a frozen, slotted, keyword-only dataclass with exact
integer short_window and long_window fields. It requires 0 < short_window <
long_window. Bool, floats, strings, Decimal and subclasses are rejected as windows.

StrategyDecision is also frozen, slotted and keyword-only. Its schema_version is
integer 1. It carries signal, reason, parameters, symbol, timeframe, price_basis,
as_of, visible_bar_count, decision_at, previous_short_sma, previous_long_sma,
current_short_sma and current_long_sma.

The visible scope is identified by the supplied view's header, as_of cutoff and
visible_bar_count. decision_at is the latest visible bar's close_at. Empty input
has decision_at=None. The decision contains no original view, bar collection,
future series reference, execution identity or broker request fields.
Its scope is a caller assertion without independent dataset authentication.

## Calculation contract

The reference uses only visible closed-bar CLOSE prices in their original order.
It calculates two short/long pairs, one ending at the previous visible bar and one
ending at the current visible bar. This requires long_window + 1 observations.
Before that boundary it returns HOLD with INSUFFICIENT_HISTORY and all four SMA
values set to None. A nonempty insufficient view still supplies its latest close
timestamp.

Each sum uses enough Decimal precision to align the input coefficients and
retain carry digits exactly. Division occurs once per SMA in an explicit local
Context with 34 significant digits and ROUND_HALF_EVEN. Exponent limits are
decimal.MIN_EMIN and decimal.MAX_EMAX. Caller Decimal settings and flags are not
read or modified. No float arithmetic or input-price rounding occurs.

Crossover comparisons use the four returned 34-digit SMA values. Differences
rounded to equality follow the equality rules below. This numeric policy applies
to indicator calculation; A60 prices retain their original exact representation.
Unrepresentable arithmetic, overflow, underflow or invalid calculations raise a
sanitized ValueError and produce no decision.

| Previous pair | Current pair | Signal and reason |
| --- | --- | --- |
| short <= long | short > long | BUY, BUY_CROSSOVER |
| short >= long | short < long | SELL, SELL_CROSSOVER |
| Any other valid combination | Any other valid combination | HOLD, NO_CROSSOVER |

Previous equality can begin a crossover. Current equality produces HOLD.
A continuing rising or falling trend alone does not create another crossover.
Repeated identical inputs return equivalent decisions without persistent state.

## Hand-calculated golden fixtures

Both rows use short_window=3 and long_window=5.

| Visible closes | Previous short | Previous long | Current short | Current long | Result |
| --- | --- | --- | --- | --- | --- |
| 5, 4, 3, 2, 1, 9 | 2 | 3 | 4 | 3.8 | BUY |
| 5, 6, 7, 8, 9, 1 | 8 | 7 | 6 | 6.2 | SELL |

Five visible observations remain INSUFFICIENT_HISTORY. The sixth supplies the
first pair of previous/current comparisons.

## Gaps and causal visibility

The policy uses consecutive available observations, including across time gaps.
A gap is retained as an absent interval. There is no interpolation, synthesized
bar or implicit reset of the window. Callers requiring continuous expected time
intervals need a separately defined strategy contract.

The function revalidates the exact A60 view, its immutable bars, closed/available
semantics and homogeneous symbol/timeframe/basis. It never asks HistoricalSeries
for another bar. Delayed observations absent from the supplied view do not enter
the window. Adding future bars or replacing still-unavailable bars leaves the
prior decision unchanged.

as_of records the supplied cutoff. decision_at records the source bar close,
including when availability was delayed. Neither field asserts the actual time
of terminal delivery, computation or trade execution.

## Example

~~~python
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from aiomql_engine.historical_bars import HistoricalBar, HistoricalSeries, PriceBasis
from aiomql_engine.strategy_signals import SmaCrossoverParameters, evaluate_sma_crossover

start = datetime(2026, 1, 1, tzinfo=timezone.utc)
frame = timedelta(minutes=1)
bars = tuple(
    HistoricalBar(
        symbol="EURUSD", timeframe=frame, price_basis=PriceBasis.BID,
        open_at=start + index * frame,
        close_at=start + (index + 1) * frame,
        available_at=start + (index + 1) * frame,
        open=Decimal(value), high=Decimal(value),
        low=Decimal(value), close=Decimal(value),
        provenance="synthetic-sma-example",
    )
    for index, value in enumerate(("5", "4", "3", "2", "1", "9"))
)
view = HistoricalSeries(
    symbol="EURUSD", timeframe=frame, price_basis=PriceBasis.BID, bars=bars,
).view(as_of=start + 6 * frame)
decision = evaluate_sma_crossover(
    view, SmaCrossoverParameters(short_window=3, long_window=5),
)
assert decision.signal == "BUY"
assert decision.current_short_sma == Decimal("4")
assert decision.current_long_sma == Decimal("3.8")
~~~

## Errors, isolation and verification

Invalid supported input and arithmetic failures raise a fixed ValueError without
echoing caller data. Missing or unsupported call arguments retain Python's
standard TypeError. Decision construction validates schema, types, finite SMA
values, warm-up state, timestamp scope and signal/reason consistency.

Evaluation performs no clock, timezone, filesystem, SQLite, environment, network,
native MT5, broker or background operations. The module's dependencies are the
standard library and A60 historical_bars. It imports no live strategy or execution
classes and creates no runtime. Existing package initialization remains intact.
BUY and SELL are research results. They grant no trade or risk permission.
There is no custom JSON serialization API in this version.

tests/offline/test_strategy_signals.py covers golden mathematics, warm-up,
equality, trends, gaps, Decimal context isolation, exact summation cancellation,
delayed availability, future invariance, result validation, immutability and
resource traps in a fresh process. Use Python 3.13+ with -S -B and src plus
tests/offline on PYTHONPATH, from a fresh test working directory.
