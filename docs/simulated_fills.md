# Deterministic retrospective open fills (A65)

`aiomql_engine.simulated_fills` models one hypothetical fill for one accepted A64
intent and one explicit A60 execution-price series. It is a research assumption,
not an MT5 execution emulator, executable decision, position or accounting engine.

## API and immutable records

`simulate_fill(intent, series, *, window, costs) -> FillOutcome`

- `FillWindow(start_at, end_at)`: canonical UTC bounded interval, start <= end.
- `FillCostPolicy(symbol, price_model, spread, adverse_slippage, commission,
  commission_currency, commission_convention, commission_volume_units)`: all fields
  required; missing numeric/currency data must explicitly be None and prevents a fill
  when required by the selected model. Zero costs must be supplied explicitly.
- `SimulatedFill`: schema v1 selected open/evidence timestamps, source open/provenance,
  execution basis, side-open/fill prices, added spread adjustment, slippage, commission
  fee/currency. No raw source bars/series/high/low/close or subsequent prices are retained.
- `FillOutcome`: schema v1 FILLED or NO_FILL, deterministic FillReason, original intent,
  window/cost assumptions, original source symbol/timeframe/basis, fill or None, mandatory
  limitations. Properties expose direction, unchanged volume/units, proposed entry and stop.

Enums: ExecutionPriceModel, CommissionConvention, FillStatus, FillReason, FillLimitation.
Models are frozen/slotted/keyword-only. Both output records enforce simulation_only=True,
broker_execution_authorized=False and post_fill_risk_validated=False, with exact bool types.
Intent and its immutable research/risk provenance are retained without modification.

## Timing, availability and single-candidate selection

The window must start exactly at `intent.proposed_at`; a different start yields
NO_FILL/WINDOW_MISMATCH. This prevents moving the start to bypass an inconvenient first bar.
The horizon end_at is inclusive; a point window is valid but cannot supply later evidence.

After full A60 validation, select **the first source bar with open_at > proposed_at**,
in existing source order, before filtering by availability. Bars opening before or at the
proposal are ineligible. There is at most one candidate and no retry/alternative selection.
An open beyond end_at yields BAR_OUTSIDE_HORIZON. A candidate whose available_at > end_at
yields EVIDENCE_UNAVAILABLE, even if a later bar is already available. No candidate yields
NO_ELIGIBLE_BAR. No sort, repair, interpolation or synthetic candle is performed.

FILLED records execution_at=selected.open_at separately from evidence_close_at and
**evidence_available_at**. The latter must be <= horizon. The open-price fill is a
**retrospective model assumption** based on an OHLC record available later. It does not
claim the system knew this open price when execution_at occurred. A horizon before the
evidence becomes available cannot produce FILLED. A60/A62/A64 causal semantics are unchanged.

Only selected.open enters pricing. High/low/close are used solely by accepted A60 structural
validation, never to choose favorable fills, triggers or timing. Valid later/future bars and
their provenance do not enter the output or pricing. Whole-source validity remains required.

## Explicit execution-side pricing

BUY execution basis is ASK; SELL is BID. Research/proposal basis remains unchanged in the
original intent and may differ from the separately supplied execution series.

| Model | BUY source/formula | SELL source/formula | spread field |
| --- | --- | --- | --- |
| EXECUTION_SIDE | ASK open | BID open | must be None |
| OPPOSITE_SIDE_SPREAD | BID open + S | ASK open - S | explicit nonnegative S |

MID/LAST and contradictory side/model combinations are unsupported. Opposite-side adjustment
is an explicit modeled spread assumption, never a verified historical quote or OHLC-derived
spread. Original source basis and the resulting execution basis are recorded separately.

For EXECUTION_SIDE, None means the supplied side quote already provides the execution-price
basis, with its quoted spread unmeasured. It does **not** assert a zero market spread. The
added spread_price_adjustment is zero; any additional spread field, including explicit zero,
is rejected as CONTRADICTORY_SPREAD to avoid double-charging/mixing models.

Then apply explicit nonnegative adverse price slippage A:

```
BUY:  fill_price = side_open + A
SELL: fill_price = side_open - A
```

Source, modeled side and final price must be positive. V1 conservatively rejects a net fill
better than the original proposal (BUY price < entry, SELL price > entry), with
PRICE_IMPROVEMENT_UNSUPPORTED. It neither clamps to entry nor tries another bar. Equality is
allowed. This fixed rule compares against prior intent information, not future outcomes.

## Separate commission arithmetic and currency assumptions

Commission is charged once for this entry fill, never implicitly round-trip:

```
PER_FILL:   commission_fee = explicit commission amount
PER_VOLUME: commission_fee = explicit account-money rate per volume unit * intent.volume
```

PER_FILL requires commission_volume_units=None. PER_VOLUME requires an explicit label exactly
matching intent.volume_units. Units/factor meanings remain caller assertions. No lot size,
contract size, pip value or asset-class conversion is guessed. This fee model does not need a
contract-size multiplier: its amount/rate is already defined in account money and explicit
volume units. Commission currency must equal intent.risk_decision.account_currency; foreign
fees yield UNSUPPORTED_FEE_CURRENCY, even if A63 contains a conversion for a different purpose.
No hidden/default FX rate or automatic reuse of loss conversion is applied.

Prices and monetary fees are separate: commission is never added to fill_price. Spread and
slippage are recorded as price effects and are **not monetized** or reported as a complete
cash cost. No total execution-cost/realized-loss claim is made. Spread/slippage/commission
inputs are exact finite nonnegative Decimal, <=34 coefficient digits, stored exponent
[-18,18]; float/int/bool coercion is rejected. Missing required values yield MISSING_COST_DATA.

Calculations use a fresh context: precision256, ROUND_DOWN, Emin=-999/Emax=999, Inexact/Rounded
and exceptional arithmetic trapped. No rounding to cents, ticks or another volume occurs.
A60 source prices retain their original valid domain; arithmetic unsupported at this precision
returns NO_FILL/UNSUPPORTED_ARITHMETIC instead of an approximate success. Ambient context
cannot change price/fee output. Structurally invalid inputs raise sanitized ValueError.

## Golden examples

An A64 intent proposed at 2026-01-01 00:06 UTC has explicit entry1.10, volume.09 and units
synthetic-contract-unit. The next eligible bar opens00:07, closes/is available00:08.

| Direction/model | Source open | Spread | Slippage | Fill price | Commission |
| --- | --- | --- | --- | --- | --- |
| BUY/ASK direct | 1.1010 | unmeasured/included | .0002 | 1.1012 | fixed1.25 USD |
| SELL/BID direct | 1.0990 | unmeasured/included | .0002 | 1.0988 | 3.50*.09=.3150 USD |
| BUY/BID modeled | 1.1008 | .0002 | .0001 | 1.1011 | fixed1.25 USD |
| SELL/ASK modeled | 1.0992 | .0002 | .0001 | 1.0989 | fixed1.25 USD |

A delayed candidate available00:16 remains assumed executed00:07, but only a horizon >=00:16
can produce the retrospective fill. A later already-available candle is never substituted.

~~~python
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from aiomql_engine.historical_bars import HistoricalBar, HistoricalSeries, PriceBasis
from aiomql_engine.strategy_signals import SmaCrossoverParameters, evaluate_sma_crossover
from aiomql_engine.risk_evaluation import (
    AccountRiskSnapshot, InstrumentRiskMetadata, LossModel, ProposedTradeRisk, RiskPolicy,
)
from aiomql_engine.simulated_intents import SimulationRiskEvidence, SimulatedIntentProposal, build_simulated_intent
from aiomql_engine.simulated_fills import (
    FillWindow, FillCostPolicy, ExecutionPriceModel, CommissionConvention, FillStatus, simulate_fill,
)
start=datetime(2026,1,1,tzinfo=timezone.utc)
frame=timedelta(minutes=1)
now=start+6*frame
bars=tuple(HistoricalBar(symbol="EURUSD",timeframe=frame,price_basis=PriceBasis.BID,
    open_at=start+i*frame,close_at=start+(i+1)*frame,available_at=start+(i+1)*frame,
    open=D(v),high=D(v),low=D(v),close=D(v),provenance="synthetic")
    for i,v in enumerate(("5","4","3","2","1","9")))
research=HistoricalSeries(symbol="EURUSD",timeframe=frame,price_basis=PriceBasis.BID,bars=bars)
signal=evaluate_sma_crossover(research.view(as_of=now),SmaCrossoverParameters(short_window=3,long_window=5))
trade=ProposedTradeRisk(decision=signal,entry=D("1.10"),stop=D("1.09"))
account=AccountRiskSnapshot(symbol="EURUSD",currency="USD",equity=D("10000"),available_risk_budget=D("95"),
    existing_risk=D("100"),pending_risk=D("50"),exposure_complete=True,observed_at=now,valid_until=now+frame)
metadata=InstrumentRiskMetadata(symbol="EURUSD",price_basis=PriceBasis.BID,loss_model=LossModel.LINEAR_PRICE_DISTANCE,
    loss_currency="USD",conversion_currency="USD",loss_per_price_unit_per_volume=D("100000"),conversion_to_account=D("1"),
    volume_min=D(".01"),volume_max=D("5"),volume_step=D(".01"),observed_at=now,valid_until=now+frame)
policy=RiskPolicy(max_trade_risk=D("100"),max_trade_fraction=D(".01"),max_total_risk=D("300"),max_signal_age=frame)
evidence=SimulationRiskEvidence(trade=trade,account=account,instrument=metadata,policy=policy,proposed_at=now,
    price_assumptions_at=now,volume_units="synthetic-contract-unit",research_provenance="synthetic",proposal_provenance="hypothesis")
proposal=SimulatedIntentProposal(trade=trade,volume=evidence.risk_decision.simulation_volume,
    volume_units=evidence.volume_units,proposed_at=now)
intent=build_simulated_intent(signal,evidence.risk_decision,proposal=proposal,evidence=evidence).intent
bar=HistoricalBar(symbol="EURUSD",timeframe=frame,price_basis=PriceBasis.ASK,
    open_at=now+frame,close_at=now+2*frame,available_at=now+2*frame,
    open=D("1.1010"),high=D("1.1010"),low=D("1.1010"),close=D("1.1010"),provenance="synthetic-ask")
execution=HistoricalSeries(symbol="EURUSD",timeframe=frame,price_basis=PriceBasis.ASK,bars=(bar,))
costs=FillCostPolicy(symbol="EURUSD",price_model=ExecutionPriceModel.EXECUTION_SIDE,spread=None,
    adverse_slippage=D(".0002"),commission=D("1.25"),commission_currency="USD",
    commission_convention=CommissionConvention.PER_FILL,commission_volume_units=None)
outcome=simulate_fill(intent,execution,window=FillWindow(start_at=now,end_at=now+2*frame),costs=costs)
assert outcome.status is FillStatus.FILLED
assert (outcome.fill.fill_price,outcome.fill.commission_fee)==(D("1.1012"),D("1.25"))
assert outcome.fill.execution_at==now+frame and outcome.fill.evidence_available_at==now+2*frame
assert not outcome.post_fill_risk_validated and not outcome.broker_execution_authorized
~~~

## Boundaries and safety

NO_FILL has fill=None, no fabricated execution timestamp/price or order ticket. Repeated equal
inputs give equal results without mutation, retries, persistent state or budget reservation.
No partial fills, order-book/liquidity matching, tick execution, stop/limit trigger ordering,
netting/hedging, positions, P&L, portfolio accounting or broker-like behavior is modeled.

Original entry/stop/volume/risk evidence stay unchanged. A changed fill may violate the original
A63 budget: BUY fill1.1012 against stop1.09 at factor100000/volume.09 implies distance risk100.8
before fees, above the original95 budget. A65 does not approve this exposure or recalculate size.
Post-fill risk is always explicitly unvalidated. Original A64 validation checks proposal scope
only; it is not new risk approval at execution_at. Costs/source provenance remain caller assertions,
not verified broker prices. Output constructors validate structure/arithmetic, not source authenticity.

Pure paths use only supplied immutable inputs, with no wall-clock/environment/filesystem/SQLite/
network/native SDK/runtime-worker access, recovery or polling. Readiness schema v1 remains unchanged:
READY unreachable, ready_supported=false, actions_authorized=false, operational_verification=null.
Full regression is deferred to the Phase4 integration checkpoint. No Demo/Live execution is authorized.
