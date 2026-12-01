# Causal entry close and fixed stop (A75.2, schema v1)

`aiomql_engine.entry_stop_pricing` calculates mathematical research assumptions for
an eligible BUY/SELL. It creates no TradeCandidate/PlanDecision, volume, risk approval,
intent, fill, position change or P&L. A protective stop here is not an installed order.

## Public contract and binding

- `FixedStopPolicy(*, distance: Decimal, price_tick: Decimal, grid_origin: Decimal)`.
- `calculate_entry_stop(*, research, eligibility, bid, ask, bid_reference,
  ask_reference, portfolio, eligibility_policy, policy, proposed_at, provenance)
  -> EntryStopResult`.
- `EntryStopResult` retains these explicit inputs and derives `reference` (accepted
  A74 CausalPriceAssumption) and `protective_stop` as init=False fields. Its constructor
  executes the same checks as the function; neither derived output can be supplied
  or overridden. Both models are frozen/slotted/keyword-only with exact schema1,
  simulation_only=True and broker_execution_authorized=False.

The complete accepted eligibility context is mandatory: exact A61 decision, both
A60 HistoricalViews, A66 snapshot, A75.1 policy and proposal timestamp. A75.2 reruns
**check_entry_eligibility**, requires eligible=True, and compares its full output
with the supplied exact EntryEligibilityResult. No SMA/eligibility algorithm is
copied. Each explicit reference must match the entire latest bar in its respective
view, including headers, original OHLC Decimal representation, timing and provenance.
Wrong side, different/older source evidence and forged research are rejected.

A75.1's result contains only status/reason/timestamps/flags. It does **not** authenticate
an old decision or view; two eligible contexts at the same times may yield equal
scalar results. Recalculation establishes eligibility of the supplied complete
context, not historical authorship of the bare flag. Consistently replacing an entire
valid context can legitimately produce another valid result. No cryptographic token,
source authentication or trading permission is claimed. The output retains the
actual checked context and original selected bar for transparent downstream binding.

## Formula, grid and numeric domain

BUY selects latest eligible ASK CLOSE; stop=entry-D. SELL selects latest eligible
BID CLOSE; stop=entry+D. Entry is the original Decimal object/representation, not a
rounded or normalized quote. Stop must be positive, strictly on the risk-valid side
of entry, and strictly below latest BID for BUY / above latest ASK for SELL.
No broker minimum distance, next-open selection or favorable-price fallback exists.

Explicit grid convention:

```
price = grid_origin + n * price_tick       (integer n)
0 <= grid_origin < price_tick
D = k * price_tick                        (positive integer k; zero-origin increment)
```

Entry and computed stop must lie on that price grid; distance must be a tick multiple
without applying the price origin. A nonzero origin is supported. Reject off-grid
values without rounding. Latest liquidation-side close is used for a side comparison,
not as an executable quote or alternative entry.

Distance/tick/origin/selected entry/computed stop require exact finite Decimal,
at most34 coefficient digits and stored exponent[-18,18]. Distance/tick/entry/stop
are positive; origin is nonnegative and less than tick. This explicit representation
domain is compatible with accepted A63 price inputs; A75.2 does not invoke A63.
All grid/stop arithmetic uses fresh precision256 Context with independent rounding,
exponent bounds[-999,999] and traps for Inexact/Rounded/invalid/division/overflow/
underflow. Unsupported precision/scale rejects, never normalizes or rounds. No float
coercion or dependence on caller Decimal settings/flags.

## Output and causal boundary

Access `direction`, `entry`, `protective_stop`, `distance`, `price_tick`, `grid_origin`,
`reference_basis`, `evaluated_at` (A61 as_of), `decision_at` (latest research close),
`proposed_at`, `source_provenance` (original bar label), and `provenance` (caller pricing
assumption label). `reference.reference_bar` keeps original close/availability/OHLC;
reference cutoff is the research evaluation time. Full checked visible views, portfolio
and eligibility policies are retained without a future series reference.

Accepted A75.1 enforces M1/BID research, consistent BID/ASK context, complete research
binding, contiguous history, bounded delay/freshness and a known flat snapshot at
proposal. Its canonical UTC, future-data and account-state guards are not bypassed.
Stale/missing/delayed evidence, HOLD and every other ineligible result raise ValueError
in this pricing API. Wrong types/flags/numeric/side/grid/bindings also raise ValueError;
unknown/positional/derived constructor arguments raise TypeError. Source labels and
complete flat history remain caller assertions. An entry close is neither a live
quote, actual fill, broker-order price nor guaranteed execution price.

## Executable synthetic BUY example

```python
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from aiomql_engine.historical_bars import HistoricalBar, HistoricalView, PriceBasis
from aiomql_engine.strategy_signals import SmaCrossoverParameters, evaluate_sma_crossover
from aiomql_engine.risk_evaluation import InstrumentRiskMetadata, LossModel
from aiomql_engine.simulated_portfolio import PortfolioScope, account_portfolio
from aiomql_engine.entry_eligibility import EntryEligibilityPolicy, check_entry_eligibility
from aiomql_engine.entry_stop_pricing import FixedStopPolicy, calculate_entry_stop

start = datetime(2026, 1, 1, tzinfo=timezone.utc)
frame = timedelta(minutes=1)
now = start + 6*frame
closes = tuple(D(p) for p in ('1.1005','1.1004','1.1003','1.1002','1.1001','1.1009'))

def view(basis, spread):
    bars = tuple(HistoricalBar(symbol='EURUSD', timeframe=frame, price_basis=basis,
        open_at=start+i*frame, close_at=start+(i+1)*frame, available_at=start+(i+1)*frame,
        open=p+spread, high=p+spread, low=p+spread, close=p+spread,
        provenance='synthetic-visible') for i,p in enumerate(closes))
    return HistoricalView(symbol='EURUSD', timeframe=frame, price_basis=basis,
                          as_of=now, bars=bars)

bid, ask = view(PriceBasis.BID,D('0')), view(PriceBasis.ASK,D('.0002'))
research = evaluate_sma_crossover(bid,SmaCrossoverParameters(short_window=3,long_window=5))
metadata = InstrumentRiskMetadata(symbol='EURUSD',price_basis=PriceBasis.BID,
    loss_model=LossModel.LINEAR_PRICE_DISTANCE,loss_currency='USD',conversion_currency='USD',
    loss_per_price_unit_per_volume=D('100000'),conversion_to_account=D('1'),
    volume_min=D('.01'),volume_max=D('5'),volume_step=D('.01'),
    observed_at=start,valid_until=now+frame)
scope = PortfolioScope(account_scope='synthetic-account',account_currency='USD',
    initial_balance=D('10000'),initial_at=start,initially_flat=True,
    history_complete_through=now+frame,instrument=metadata,
    volume_units='synthetic-unit',provenance='caller-flat-history')
portfolio = account_portfolio(scope,(),as_of=now,mark=None)
eligibility_policy = EntryEligibilityPolicy(max_signal_age=frame,
    max_reference_age=frame,max_bar_delay=timedelta(0))
eligibility = check_entry_eligibility(bid=bid,ask=ask,research=research,
    portfolio=portfolio,policy=eligibility_policy,proposed_at=now)
result = calculate_entry_stop(research=research,eligibility=eligibility,bid=bid,ask=ask,
    bid_reference=bid.bars[-1],ask_reference=ask.bars[-1],portfolio=portfolio,
    eligibility_policy=eligibility_policy,
    policy=FixedStopPolicy(distance=D('.0100'),price_tick=D('.0001'),grid_origin=D('0')),
    proposed_at=now,provenance='caller-fixed-stop-assumption')
assert result.entry == D('1.1011') and result.protective_stop == D('1.0911')
assert result.reference.reference_bar is ask.bars[-1]
assert not result.broker_execution_authorized
```

Metadata/prices are synthetic fixture assumptions, not broker specifications or a
profitability claim. A mirrored SELL fixture gives BID1.0997 +D0.0100 =stop1.1097.
No native SDK, I/O, worker, polling/recovery or operational adapter is added. Readiness
v1 unchanged: READY unreachable,ready_supported=false,actions_authorized=false,
operational_verification=null. A75.3 requires separate authorization and has not begun.
