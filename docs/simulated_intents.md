# Immutable simulated order intents (A64)

`aiomql_engine.simulated_intents` converts matching A61/A63 research evidence into
an immutable hypothetical plan. The object has no broker transport, request payload,
fill, budget reservation or execution capability.

## API and typed records

- `SimulationRiskEvidence(*, trade, account, instrument, policy, proposed_at,
  price_assumptions_at, volume_units, research_provenance, proposal_provenance)`
  captures the exact A63 input models and explicit assertion labels. Its
  `risk_decision` is **init=False**, produced by the accepted A63 `evaluate_risk`
  at construction. A caller cannot supply a preexisting risk decision to this constructor.
- `SimulatedIntentProposal(*, trade, volume, volume_units, proposed_at)` uses the
  accepted A63 `ProposedTradeRisk`, including its full A61 decision and entry/stop.
- `build_simulated_intent(signal, risk, *, proposal, evidence) -> IntentOutcome`
  accepts exact A61 `StrategyDecision`, A63 `RiskDecision`, a proposal and matching
  evidence (or explicit `None`, which prevents creation for an approval).
- `IntentOutcome` schema v1: exact `IntentStatus`, `IntentReason`, unchanged supplied
  `risk_decision`, and either a complete `SimulatedOrderIntent` or `None`.
  `risk_reason` exposes the original A63 reason, without reclassification.

All models are frozen, slotted and keyword-only. `SimulatedOrderIntent` schema v1
contains the proposal and full immutable assessment evidence. Derived properties expose
symbol, BUY/SELL direction, A60 price basis, entry, protective_stop, volume, volume_units,
proposed_at, price_assumptions_at, research_at, latest_visible_bar_at, research_decision,
risk_decision, research_provenance and risk_provenance. The stored
`broker_execution_authorized` must be exactly `False`; even integer zero is rejected.
Nested account data contains risk amounts/currency/scope, not broker account identity.
No credentials, environment configuration, market series or execution adapter is acquired.

## Exact signal-to-risk binding

A63 RiskDecision does not retain entry, stop, the complete strategy decision or its
account/instrument/policy inputs. Two different entry/stop pairs with the same distance
can yield identical A63 decisions. **Equality of bare risk summaries does not prove
that an older approval was originally calculated for this trade.**

A64 therefore requires an explicit full assessment record:

1. Evidence construction calls accepted A63 with the supplied trade, account, instrument,
   policy and `assessed_at=proposed_at`. No alternative risk formulas are introduced.
2. An internal immutable value tuple captures every input field, including nested A61
   fields, all metadata/policy/exposure fields, times, units and provenance assertions.
   Decimal values retain sign, coefficient digits and exponent. This capture detects
   changed assumptions even if they would produce the same aggregate risk result.
3. Conversion revalidates inputs and reproduces A63, checking the result and captured
   scope. The supplied risk must match that result in all fields and Decimal representations.
4. The full supplied A61 signal must match both the proposal and evidence. Entry/stop,
   approved volume, volume units and proposal time must match the captured scope.
   A proposal cannot increase, decrease or reformat the approved quantity or prices.
5. Direct construction of an intent also enforces the binding and false authorization.

This verifies the current assessment relationship for explicit inputs; it does not
retroactively authenticate the origin of a bare A63 result. A new scope requires new
evidence and a new A63 assessment. Equal summaries across independently assessed scopes
remain possible. The caller's provenance labels, unit meaning, price availability,
metadata authenticity and exposure completeness remain **assertions**, not cryptographic
attestations. The verified part is structural consistency plus reproduction of A63 for
that scope. Deliberate replacement of an entire record is a new caller-supplied scope;
this module is not a trust boundary against hostile Python code.

No fingerprint, random ID, generated timestamp or canonical byte encoding is introduced.
The private value tuple is validation evidence, not a persistent identity or dedup key.
Value-equal repeated inputs produce equal outcomes, including newly constructed equivalent
evidence. Repetition does not imply distinct authorized orders, reserve budget, or provide
transactional/once-only submission. Durable execution protocols are outside A64.

## No-intent and invalid input

Valid A63 REJECTED returns `NO_INTENT / RISK_REJECTED`, retaining the exact risk object
and reason (including HOLD_SIGNAL). A HOLD paired with an approval still returns no plan.
Missing evidence, signal/trade/risk/volume/unit/time mismatches or altered evidence produce
explicit no-intent reason codes. A no-intent outcome contains `intent=None`, never a
partial order-looking payload. `CREATED / ELIGIBLE` means only a research plan was built.

Structurally invalid models raise sanitized `ValueError` before creating an intent.
No caller values are embedded in errors. Unexpected evaluator failures/interrupts
propagate; no fallback, retry or partial-success plan is returned. Standard dataclass
construction/replacement rules reject supplying init=False assessment fields.

## Numbers and causal scope

A64 performs no monetary arithmetic, currency conversion, sizing or re-rounding. A63's
Decimal domain, risk policy, precision 256 and conservative volume rules remain unchanged.
Prices and volume must match **exact Decimal representations**, not merely approximate
or numerically equivalent reformattings. Output directly preserves those approved values.
Volume units are mandatory caller labels for the supplied factor/grid's unit; no lot,
contract-size or asset-class default is inferred, and no unit conversion occurs.

All times are explicit canonical UTC. `price_assumptions_at <= proposed_at` is required.
A63 validates account/instrument freshness and the research cutoff/latest visible close
at proposed_at. Data assumptions later than the research cutoff are represented at the
explicitly later proposal time. Price-source availability is caller asserted; this module
does not fetch or verify a historical executable quote. A60/A62 views/causality are unchanged.
No historical close is substituted for entry, and no entry is claimed to have filled.
Future timing/pricing/fill modeling is deferred to a separately authorized A65.

## Golden example

For the A61 BUY fixture closes 5,4,3,2,1,9 (windows 3/5), research_at is
2026-01-01 00:06 UTC. Hypothetical entry/stop are explicitly 1.10/1.09, independent
of historical close 9. With equity 10000 USD, budget95, existing100/pending50,
trade cap100, equity fraction .01, total cap300, F=100000 USD/(price*volume), C=1,
volume min/step .01 and max5, A63 yields volume .09, risk90, projected total240.
The SELL fixture 5,6,7,8,9,1 with entry/stop1.10/1.11 yields the same size/risk.
Changing the BUY proposal to entry/stop1.20/1.19 produces the same bare A63 numbers
but is rejected against the original evidence as TRADE_MISMATCH.

~~~python
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from aiomql_engine.historical_bars import HistoricalBar, HistoricalSeries, PriceBasis
from aiomql_engine.strategy_signals import SmaCrossoverParameters, evaluate_sma_crossover
from aiomql_engine.risk_evaluation import (
    AccountRiskSnapshot, InstrumentRiskMetadata, LossModel, ProposedTradeRisk, RiskPolicy,
)
from aiomql_engine.simulated_intents import (
    SimulationRiskEvidence, SimulatedIntentProposal, IntentStatus, build_simulated_intent,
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
trade = ProposedTradeRisk(decision=signal,entry=D("1.10"),stop=D("1.09"))
account = AccountRiskSnapshot(symbol="EURUSD",currency="USD",equity=D("10000"),
    available_risk_budget=D("95"),existing_risk=D("100"),pending_risk=D("50"),
    exposure_complete=True,observed_at=now,valid_until=now+frame)
instrument = InstrumentRiskMetadata(symbol="EURUSD",price_basis=PriceBasis.BID,
    loss_model=LossModel.LINEAR_PRICE_DISTANCE,loss_currency="USD",conversion_currency="USD",
    loss_per_price_unit_per_volume=D("100000"),conversion_to_account=D("1"),
    volume_min=D("0.01"),volume_max=D("5"),volume_step=D("0.01"),observed_at=now,valid_until=now+frame)
policy = RiskPolicy(max_trade_risk=D("100"),max_trade_fraction=D("0.01"),
    max_total_risk=D("300"),max_signal_age=frame)
evidence = SimulationRiskEvidence(trade=trade,account=account,instrument=instrument,policy=policy,
    proposed_at=now,price_assumptions_at=now,volume_units="synthetic-contract-unit",
    research_provenance="synthetic-bars",proposal_provenance="caller-hypothesis")
proposal = SimulatedIntentProposal(trade=trade,volume=evidence.risk_decision.simulation_volume,
    volume_units=evidence.volume_units,proposed_at=now)
outcome = build_simulated_intent(signal,evidence.risk_decision,proposal=proposal,evidence=evidence)
assert outcome.status is IntentStatus.CREATED
assert (outcome.intent.entry,outcome.intent.protective_stop,outcome.intent.volume) == (D("1.10"),D("1.09"),D("0.09"))
assert not outcome.intent.broker_execution_authorized
~~~

The module imports only stdlib and accepted A60/A61/A63 contracts. Focused resource
guards cover evidence construction, conversion, rejection and invalid input: no filesystem,
SQLite, environment, clock, native SDK, network or runtime-worker operations. No mutable
global state, cache, broker payload, fill/P&L/portfolio model, recovery or polling exists.
Existing readiness schema v1 is unchanged: READY unreachable, ready_supported=false,
actions_authorized=false, operational_verification=null. Full regression remains deferred
to the Phase 4 integration checkpoint; A64 does not authorize Demo/Live execution.
