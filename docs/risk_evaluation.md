# Pure risk evaluation and simulation sizing (A63)

`aiomql_engine.risk_evaluation` assesses one hypothetical trade for one instrument
in one explicit account snapshot. `APPROVED_FOR_SIMULATION` is an offline research
result. It never authorizes an order or supplies an execution adapter.

## API and models

`evaluate_risk(*, trade, account, instrument, policy, assessed_at) -> RiskDecision`
accepts exact immutable, slotted, keyword-only models:

- `RiskPolicy`: `max_trade_risk`, `max_trade_fraction`, `max_total_risk`,
  `max_signal_age`. Fraction is an equity fraction (0.01 means 1%), in (0, 1].
- `AccountRiskSnapshot`: `symbol`, `currency`, positive `equity`, nonnegative
  `available_risk_budget`, `existing_risk`, `pending_risk`, `exposure_complete`,
  `observed_at`, `valid_until`. Exposure fields may explicitly be `None` to represent
  unknown information, which always prevents approval. Zero must be supplied explicitly.
- `InstrumentRiskMetadata`: `symbol`, A60 `price_basis`, `loss_model`,
  `loss_currency`, `conversion_currency`, `loss_per_price_unit_per_volume`,
  `conversion_to_account`, positive `volume_min`, `volume_max`, `volume_step`,
  `observed_at`, `valid_until`. `volume_max >= volume_min`; max need not lie on the grid.
- `ProposedTradeRisk`: accepted A61 `decision`, positive Decimal `entry` and `stop`.
  The A61 decision is revalidated without recalculating or changing its strategy.
- `RiskDecision` schema v1: `status`, deterministic `reason`, `assessed_at`, `symbol`,
  `account_currency`, `research_signal`, `allowed_risk`, `loss_per_volume`,
  `simulation_volume`, `trade_risk`, `projected_total_risk`, `limitations`.

`RiskStatus`, `RiskReason`, `RiskLimitation` and `LossModel` are exact enums.
Approved output has BUY/SELL, reason `WITHIN_LIMITS` and positive, internally consistent
money/volume values. Rejected output has all five sizing/estimate fields `None`.
Neither status is an execution permission; no generic APPROVED or order IDs exist.

## Monetary assumptions and sizing

All money inputs/outputs except the unconverted instrument factor are in the explicit
account currency. Currency labels are three uppercase ASCII letters, asserted by the
caller; no currency registry, quotes or conversion service is consulted.

Only `LossModel.LINEAR_PRICE_DISTANCE` is supported. Its supplied factor F has units
**loss-currency money / price unit / volume unit**. The supplied fixed rate C has units
**account-currency money / loss-currency money**. `conversion_currency` must equal the
account currency. Same-currency conversion must explicitly be 1; no default is inferred.
Missing F/C prevents approval. `INVERSE_PRICE` is recognized but rejected as unsupported.
No contract-size, pip, tick-value or asset-class assumption is derived from symbol names.

Let E be equity, A available risk budget, X existing risk, P pending/projected risk,
T max trade risk, f max equity fraction, and M max total risk:

```
L = abs(entry - stop) * F * C             # account-money loss per volume unit
H = M - (X + P)                          # remaining total-risk headroom
B = min(A, T, E*f, H)                    # allowed hypothetical trade risk
Rmin = L * volume_min
k_budget = floor((B - Rmin) / (L * volume_step))
k_max = floor((volume_max - volume_min) / volume_step)
V = volume_min + min(k_budget, k_max) * volume_step
R = L * V
projected_total = X + P + R
```

H and A must be positive; if Rmin > B, reject rather than raise volume to minimum.
The grid starts at **volume_min**, matching the existing volume contract. Both integer
quotients use positive Decimal `divide_int` (floor), without first rounding a raw ratio.
This chooses the maximum affordable grid volume capped by the last valid grid point
at/below volume_max. An off-grid maximum is a valid bound, not repaired metadata.
R is recalculated after sizing; R <= B, projected_total <= M and volume bounds are
checked before approval. There is no nearest rounding, currency-cent rounding or
float arithmetic. Percentage caps constrain this supported estimate; they cannot
guarantee maximum realized loss across execution gaps/slippage.

Exposure is the complete nonnegative account/instrument loss estimate supplied by the
caller, with pending risk excluding the proposed trade. The available budget is an
independent remaining-budget constraint, not inferred from equity or open positions.
`exposure_complete=False`, unknown X/P, or mismatched scope prevents approval. No
position list is acquired; no missing positions, hedging offset or correlations are
assumed. One scalar sum is supported; multi-instrument/portfolio aggregation is not.

## Validation, freshness and arithmetic

Structural invalidity raises a sanitized `ValueError` before any sizing, including
for HOLD inputs. Supported numeric inputs are exact finite `Decimal` values with at
most 34 coefficient digits and stored exponent in [-18, 18]; no coercion/normalization
is performed. Floats, integers, booleans, strings, NaN/infinity, negative amounts,
nonpositive equity/prices/grid values and contradictory grid bounds are rejected.
Unsupported numeric precision/scale is rejected rather than approximated. Output
products may have more digits than individual inputs.

Money operations use a fresh explicit Decimal context: precision 256, ROUND_DOWN,
Emin -999, Emax 999; InvalidOperation, DivisionByZero, Overflow, Underflow, Inexact
and Rounded are trapped. Input bounds leave enough precision for exact differences,
products, exposure sums and integral quotients. Thus ambient precision, rounding,
flags/traps cannot change a result. Unexpected unsupported Decimal arithmetic returns
`REJECTED / UNSUPPORTED_ARITHMETIC`; it never returns partially calculated sizing.

All timestamps must be canonical UTC (`tzinfo is timezone.utc`). Caller supplies
`assessed_at`; both snapshot intervals must include it, with inclusive validity bounds.
A future snapshot is rejected. The signal must not be future-dated; both its `as_of`
and latest visible bar close must be within the explicit `max_signal_age` (inclusive).
No wall clock, inferred age or default TTL is used. HOLD is always rejected.

After structural validation, first-reason precedence is: HOLD, scope mismatch, account
freshness, instrument freshness, signal freshness, missing exposure, unsupported model,
missing/contradictory conversion, invalid stop, zero available budget, total exposure
limit, minimum-volume affordability, arithmetic support. BUY requires stop < entry;
SELL requires stop > entry. There are no retries or background operations.

## Golden arithmetic

For equity 10000 USD, available budget 95, T=100, f=0.01, M=300, X=100, P=50,
F=100000 USD/(price*volume), C=1, grid min/step=0.01 and max=5:

| Signal | Entry | Stop | L | B | Volume | Trade risk | Projected total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BUY | 1.10 | 1.09 | 1000 | 95 | 0.09 | 90 USD | 240 USD |
| SELL | 1.10 | 1.11 | 1000 | 95 | 0.09 | 90 USD | 240 USD |

With loss currency EUR and explicit EUR-to-USD rate 1.2, L=1200, V=0.07, R=84 USD,
projected total=234 USD. These are synthetic conversion assertions, not FX quotations.
For L=100 and offset grid min=0.1, step=0.2, max=1.25, B=200 gives V=1.1 and R=110.
B=29.999999999999999999 gives V=0.1/R=10; B=30 or 30.000000000000000001 gives
V=0.3/R=30. No tiny threshold excess can force an upward budget violation.

~~~python
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from aiomql_engine.historical_bars import HistoricalBar, HistoricalSeries, PriceBasis
from aiomql_engine.strategy_signals import SmaCrossoverParameters, evaluate_sma_crossover
from aiomql_engine.risk_evaluation import (
    RiskPolicy, AccountRiskSnapshot, InstrumentRiskMetadata, ProposedTradeRisk,
    LossModel, RiskStatus, evaluate_risk,
)

start = datetime(2026, 1, 1, tzinfo=timezone.utc)
frame = timedelta(minutes=1)
now = start + 6*frame
bars = tuple(HistoricalBar(symbol="EURUSD",timeframe=frame,price_basis=PriceBasis.BID,
    open_at=start+i*frame,close_at=start+(i+1)*frame,available_at=start+(i+1)*frame,
    open=D(value),high=D(value),low=D(value),close=D(value),provenance="synthetic")
    for i,value in enumerate(("5","4","3","2","1","9")))
series = HistoricalSeries(symbol="EURUSD",timeframe=frame,price_basis=PriceBasis.BID,bars=bars)
signal = evaluate_sma_crossover(series.view(as_of=now),SmaCrossoverParameters(short_window=3,long_window=5))
policy = RiskPolicy(max_trade_risk=D("100"),max_trade_fraction=D("0.01"),
    max_total_risk=D("300"),max_signal_age=timedelta(minutes=1))
account = AccountRiskSnapshot(symbol="EURUSD",currency="USD",equity=D("10000"),
    available_risk_budget=D("95"),existing_risk=D("100"),pending_risk=D("50"),
    exposure_complete=True,observed_at=now,valid_until=now+frame)
instrument = InstrumentRiskMetadata(symbol="EURUSD",price_basis=PriceBasis.BID,
    loss_model=LossModel.LINEAR_PRICE_DISTANCE,loss_currency="USD",conversion_currency="USD",
    loss_per_price_unit_per_volume=D("100000"),conversion_to_account=D("1"),
    volume_min=D("0.01"),volume_max=D("5"),volume_step=D("0.01"),observed_at=now,valid_until=now+frame)
result = evaluate_risk(trade=ProposedTradeRisk(decision=signal,entry=D("1.10"),stop=D("1.09")),
    account=account,instrument=instrument,policy=policy,assessed_at=now)
assert result.status is RiskStatus.APPROVED_FOR_SIMULATION
assert (result.simulation_volume,result.trade_risk,result.projected_total_risk) == (D("0.09"),D("90"),D("240"))
~~~

## Boundaries and compatibility

Every output records limitations: excludes spread/fees/slippage/gaps, uses a fixed
caller-supplied conversion, and supplies no margin or portfolio model. Dynamic/nonlinear
loss, conversion stress, actual fills, market acquisition, risk guarantees and execution
validation are unsupported. Metadata freshness/authenticity/completeness are caller
assertions checked for internal consistency, not broker-verified facts.

The new module imports only stdlib and pure A60/A61 contracts. RAM initializes Account
and Positions and refreshes broker state; ForexSymbol uses runtime Symbol behavior,
float sizing and a contract-size formula. Existing core volume helpers offer pure grid
logic but return floats and tolerate near-grid values. A63 shares their minimum-origin
grid convention while using exact Decimal arithmetic, without importing these runtime
components or changing them. Existing order and partial-exposure safety paths are
covered by offline fake-based compatibility tests; no real SDK is imported or called.

No files/SQLite, network, environment, wall clock, native MT5, threads, subprocesses,
sleeps, polling, recovery or mutable global state are used during evaluation. No trade,
order intent, live gateway, sizing transport, ledger write or checkpoint advancement
is created. Readiness schema v1 stays unchanged: READY unreachable,
ready_supported=false, actions_authorized=false, operational_verification=null.
A60/A61/A62, main and protected artifacts remain untouched. Full regression is deferred
to the controlled integration checkpoint.
