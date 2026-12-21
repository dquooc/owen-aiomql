# Deterministic offline backtest (A67, schema v1)

`aiomql_engine.offline_backtest` composes the accepted A60–A66 public APIs.
It is a finite, pure research calculation. It neither schedules a running bot nor
reads accounts, clocks, files, configuration or broker services.

## Public contract

- `BacktestConfig`: closed UTC replay interval, SMA parameters, fixed A63 policy,
  its availability/provenance, and an A66 `PortfolioScope` declaring a flat start,
  fixed linear conversion and complete history through the run end.
- `ScenarioRiskInputs`: dated A63 account/instrument assertions, their explicit
  availability times, the exact expected A66 position, optional known state mark,
  and an exposure provenance label.
- `ScenarioPlan`: an explicit A64 proposal (decision, entry, stop, quantity, units,
  time), OPEN/CLOSE action, risk inputs, price assumptions time, research/proposal
  provenance, A60 execution evidence, A65 window/cost policy and its availability/
  provenance, and an optional settlement mark.
- `ScenarioOutcome`: actual replay decision and visible historical provenance,
  reproduced risk evidence, intent/no-intent, optional fill/no-fill, before/after
  A66 snapshots and the evaluated policy/availability assertions. Raw historical
  series, unevaluated plans and unusable/future marks are not retained.
- `BacktestResult`: config, A62 replay, ordered outcomes, final A66 snapshot,
  limitations, schema version and simulation flags. Derived counts distinguish
  signals, unplanned decisions, risk approvals/rejections, intents/no-intents and
  FILLED/NO_FILL. An uninvoked stage contributes no fabricated outcome.
- `run_offline_backtest(research, plans, *, config, final_mark) -> BacktestResult`:
  `plans` must be a tuple. All models are frozen, slotted, keyword-only dataclasses.
  No native/package-root export or production entrypoint is added.

## Explicit planning and causal ownership

A62 owns the evaluation clock; A61 receives only the A60 view at each availability
batch. A plan must match the **entire actual BUY/SELL decision**, including exact
Decimal representation and evaluation time. Its research label must occur in that
visible view. Pre-start observations can warm up the SMA; tied arrivals are one
batch. HOLD or absent plans never create a hypothetical order.

The caller chooses entries, stops, quantities, closing actions, execution evidence,
quote model, costs and marks. No opposite-signal close, stop trigger, fallback quote,
automatic volume resize or zero-cost assumption is invented. Labels, availability,
complete history and monetary exposure remain caller assertions, not authenticated
market/broker evidence. The result makes no claim about unbiased scenario selection.

Proposal time cannot precede its decision. Account, instrument, entry/stop assumptions
and cost policies must be available by proposal time; the global risk policy is fixed
and available by run start. Plans are not sorted or repaired: decision times increase,
and each next proposal is **strictly after the previous fill window ends**, even when
that scenario was rejected or unfilled. All windows finish within the replay interval.

Before risk assessment, A66 accounts only prior accepted fills as of the proposal,
using the explicit state mark. Supplied equity and expected position must match this
known state. Exposure must be complete, pending risk explicitly zero, existing risk
zero when flat and a positive explicit caller estimate when open. A67 does not derive
or reserve exposure, release closing risk, or reapprove an earlier fill. An unvalued
open position cannot support a subsequent risk assessment. A later supplied usable
mark can establish state at a later proposal; a prior settlement mark is never reused
implicitly. Currency, units and fixed monetary metadata must agree with the scope.
Missing conversion/loss data reaches the accepted A63 rejection without substitution.

For account state supported by prior accepted fills, `account.observed_at` is a
conservative knowledge cutoff for that derived state. It must be at/after every
processed fill's declared A65 window end (which bounds execution and evidence
availability), including fills that left the account flat. If equity needs a usable
mark, observation must also be at/after that mark's `available_at`, not just its
`observed_at`. The lower bound is the latest of these actual supporting timestamps.
An older observation with a later publication still cannot claim that derived state.

`account.observed_at <= account_available_at <= proposed_at` remains required, so
account publication cannot precede supporting evidence either. Equality at the
knowledge boundary is valid; `valid_until` never moves that boundary backward.
Mark observation, mark availability, account observation and account publication
remain distinct timestamps and are preserved unchanged. Unavailable/future marks
still yield unvalued state and cannot substantiate an earlier risk assessment.

An independently supplied initial account with no processed fills needs no invented
run-start/first-trade observation floor; its existing A63 validity and A67 equity/
exposure checks still apply. Unused marks on a flat initial account add no support
requirement. This correction checks internal timing assertions only. There is no
separate account-assembly timestamp or authenticated receipt evidence in A63, so A67
conservatively uses account observation as the derived-state knowledge cutoff; it
does not support backdated retrospective composite account snapshots. Initial-state
provenance, scalar exposure accuracy and source authenticity remain caller assertions.
No timestamp is shifted, no account is rebuilt and no risk arithmetic is changed.

Fresh `SimulationRiskEvidence` invokes A63 for the exact trade/account/instrument/
policy; A64 binds that evidence, proposal and actual replay decision. Evidence is
reproduced even for rejected outcomes. Only a created intent reaches A65. A65 selects
the first source open **strictly after** the proposal before availability filtering,
and requires evidence by the explicit window end. Its execution timestamp is a
retrospective model assumption, not information known at proposal time. Later prices
never revise an earlier decision, risk result or intent.

Only FILLED becomes an A66 `AccountingFill`; explicit OPEN/CLOSE roles preserve the
accepted single-position lifecycle, partial closes and entry basis. No-fill/no-intent
adds neither a ledger transaction nor commission. Snapshots occur at proposal time,
window end and run end. Only a known, correctly sided A66 mark values an open position;
missing/unusable valuation leaves unrealized P&L and equity `None`, never zero.

## Failure policy and limits

| Condition | Result |
| --- | --- |
| Empty data, HOLD, or missing plan | Complete run; explicit no trade/unplanned count |
| A63 rejection (including invalid stop or missing conversion) | REJECTED, NO_INTENT; no simulator call |
| Expected quantity differs from A63 size | A64 VOLUME_MISMATCH; no resizing or fill |
| Missing quote/cost, unsupported quote basis, unavailable/out-of-window first quote | A65 NO_FILL; no transaction/fee |
| Missing/wrong/future liquidation mark | A66 UNVALUED, unknown equity/unrealized P&L |
| Unknown exposure/equity, mismatched plan/state, unsupported transition, duplicate/overlapping schedule, malformed Decimal/UTC | Whole-run `ValueError`, no partial result |
| Unexpected component failure or caller interruption | Propagates; no retry/recovery |

Scope is one instrument/currency, fixed linear conversion, initially flat,
non-overlapping sequential scenarios and one A66 position. OPEN while positioned,
CLOSE while flat, scale-in, reversal, hedging and over-close are invalid. Explicit
opposite-side full/partial closes are supported only when A63 and A64 also accept the
proposal; there is no special risk bypass for a risk-reducing close. No pending order,
reservation system, portfolio-wide risk engine, intrabar stop/target execution,
financing/swap/tax/corporate action or exact-once persistence exists. Marks are gross
of future closing fees; inherited limitations remain in the nested stage records.
Future append invariance assumes fixed valid config/plans: valid observations after
the relevant cutoff cannot change earlier results. Whole-source structural validation
still rejects malformed appended evidence.

Every result is `simulation_only=True`, `broker_execution_authorized=False` and
`post_fill_risk_validated=False`. Readiness schema v1 is unchanged: READY unreachable,
`ready_supported=False`, `actions_authorized=False`, `operational_verification=None`.
Hypothetical profitability grants no execution authorization.

## Executable synthetic BUY example

All prices, units, conversion, costs and provenance below are caller-supplied synthetic
assumptions. Research values demonstrate the SMA crossover, not an economic price feed.

Ở phút thứ 6, báo cáo chỉ tính các nến nghiên cứu đã công bố đến mốc đó.
Khoảng trống không đủ để kết luận thiếu dữ liệu. Hàm giữ nguyên đầu vào.

~~~python
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from aiomql_engine.historical_bars import HistoricalBar, HistoricalSeries, PriceBasis
from aiomql_engine.kiem_tra_lich_su import kiem_tra_lich_su
from aiomql_engine.strategy_signals import SmaCrossoverParameters, evaluate_sma_crossover
from aiomql_engine.risk_evaluation import (
    AccountRiskSnapshot, InstrumentRiskMetadata, LossModel, ProposedTradeRisk, RiskPolicy,
)
from aiomql_engine.simulated_intents import SimulatedIntentProposal
from aiomql_engine.simulated_fills import (
    FillWindow, FillCostPolicy, ExecutionPriceModel, CommissionConvention,
)
from aiomql_engine.simulated_portfolio import PortfolioScope, AccountingAction, ValuationMark
from aiomql_engine.offline_backtest import (
    BacktestConfig, ScenarioRiskInputs, ScenarioPlan, run_offline_backtest,
)
start = datetime(2026, 1, 1, tzinfo=timezone.utc)
frame = timedelta(minutes=1)
def at(n):
    return start + n * frame

def bar(n, value, basis):
    return HistoricalBar(symbol="EURUSD", timeframe=frame, price_basis=basis,
        open_at=at(n), close_at=at(n+1), available_at=at(n+1),
        open=D(value), high=D(value), low=D(value), close=D(value), provenance="synthetic")

research = HistoricalSeries(symbol="EURUSD", timeframe=frame, price_basis=PriceBasis.BID,
    bars=tuple(bar(n, str(v), PriceBasis.BID) for n, v in enumerate((5,4,3,2,1,9))))
bao_cao = kiem_tra_lich_su(research, as_of=at(6))
assert bao_cao.so_nen == 6
assert bao_cao.khoang_trong == ()
parameters = SmaCrossoverParameters(short_window=3, long_window=5)
decision = evaluate_sma_crossover(research.view(as_of=at(6)), parameters)
instrument = InstrumentRiskMetadata(symbol="EURUSD", price_basis=PriceBasis.BID,
    loss_model=LossModel.LINEAR_PRICE_DISTANCE, loss_currency="USD", conversion_currency="USD",
    loss_per_price_unit_per_volume=D("100000"), conversion_to_account=D("1"),
    volume_min=D(".01"), volume_max=D("5"), volume_step=D(".01"), observed_at=at(0), valid_until=at(20))
scope = PortfolioScope(account_scope="synthetic-account", account_currency="USD",
    initial_balance=D("10000"), initial_at=at(0), initially_flat=True, history_complete_through=at(20),
    instrument=instrument, volume_units="synthetic-unit", provenance="caller-complete-history")
policy = RiskPolicy(max_trade_risk=D("100"), max_trade_fraction=D(".01"),
    max_total_risk=D("300"), max_signal_age=timedelta(minutes=10))
config = BacktestConfig(start_at=at(0), end_at=at(12), parameters=parameters, risk_policy=policy,
    risk_policy_available_at=at(0), risk_policy_provenance="caller-fixed-policy", portfolio_scope=scope)
account = AccountRiskSnapshot(symbol="EURUSD", currency="USD", equity=D("10000"),
    available_risk_budget=D("90"), existing_risk=D("0"), pending_risk=D("0"),
    exposure_complete=True, observed_at=at(6), valid_until=at(20))
inputs = ScenarioRiskInputs(account=account, instrument=instrument,
    account_available_at=at(6), instrument_available_at=at(0), expected_position=None,
    state_mark=None, exposure_provenance="caller-flat-exposure")
trade = ProposedTradeRisk(decision=decision, entry=D("1.10"), stop=D("1.09"))
proposal = SimulatedIntentProposal(trade=trade, volume=D(".09"), volume_units="synthetic-unit", proposed_at=at(6))
quotes = HistoricalSeries(symbol="EURUSD", timeframe=frame, price_basis=PriceBasis.ASK,
    bars=(bar(7, "1.1010", PriceBasis.ASK),))
costs = FillCostPolicy(symbol="EURUSD", price_model=ExecutionPriceModel.EXECUTION_SIDE,
    spread=None, adverse_slippage=D(".0002"), commission=D("1.25"), commission_currency="USD",
    commission_convention=CommissionConvention.PER_FILL, commission_volume_units=None)
plan = ScenarioPlan(proposal=proposal, action=AccountingAction.OPEN, risk_inputs=inputs,
    price_assumptions_at=at(6), research_provenance="synthetic", proposal_provenance="caller-entry-stop",
    execution_series=quotes, fill_window=FillWindow(start_at=at(6), end_at=at(8)), fill_costs=costs,
    fill_costs_available_at=at(6), fill_policy_provenance="caller-explicit-costs", settlement_mark=None)
mark = ValuationMark(symbol="EURUSD", price_basis=PriceBasis.BID, price=D("1.1032"),
    observed_at=at(12), available_at=at(12), provenance="caller-liquidation-mark")
result = run_offline_backtest(research, (plan,), config=config, final_mark=mark)
assert result.scenarios[0].risk_decision.simulation_volume == D(".09")
assert result.scenarios[0].fill_outcome.fill.fill_price == D("1.1012")
assert result.final_portfolio.balance == D("9998.75")
assert result.final_portfolio.unrealized_pnl == D("18")
assert result.final_portfolio.equity == D("10016.75")
assert not result.broker_execution_authorized and not result.post_fill_risk_validated
~~~

## Hand-calculated integration fixtures

The focused tests additionally replay `[5,4,3,2,1,9,0,0,0]`: BUY at minute 6,
SELL at minute 9. The opening proposal at 6 fills at 7; its quote is available at 8.
A new proposal at 9 uses a **known minute-9** BID mark 1.1022: cash 9998.75 plus
unrealized 9 = equity 10007.75. Existing risk 100.8 is a separate caller assertion.
The explicit SELL CLOSE fills at 10 with quote evidence available at 11.

| Fixture | Exact result (USD; multiplier 100000, conversion 1) |
| --- | --- |
| BUY .09 at 1.1012, mark BID 1.1032 | Fee 1.25, cash 9998.75, unrealized 18, equity 10016.75 |
| SELL .09 at 1.0988, mark ASK 1.0968 | Same fee/cash/unrealized/equity |
| Long full close .09 at 1.1032 | Gross 18, total fees 2.50, net 15.50, cash/equity 10015.50, flat |
| Short full close .09 at 1.0968 | Same gross/fees/net/cash/equity, flat |
| Long partial close .04 at 1.1032, close fee .75 | Gross 8, total fees 2, cash 10006; .05 remains at 1.1012; BID 1.1022 gives unrealized 5/equity 10011 |

A67 verifies the focused parent contracts and compatibility scope. Full repository
offline regression remains scheduled for A69; no live execution is enabled.
