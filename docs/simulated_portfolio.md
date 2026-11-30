# Pure simulated portfolio accounting (A66)

`aiomql_engine.simulated_portfolio` replays explicitly supplied, validated A65 fills.
It is a deterministic single-account/single-instrument cash and P&L model, with one
position at a time. It creates no signals, intents, fills, stop executions or broker activity.

## API and immutable models

`account_portfolio(scope, fills, *, as_of, mark) -> PortfolioSnapshot`

- `PortfolioScope(account_scope, account_currency, initial_balance, initial_at,
  initially_flat, history_complete_through, instrument, volume_units, provenance)`.
  The caller must explicitly assert initially_flat=True and complete supplied history
  through the cutoff. Unknown starting positions/history are rejected, not assumed zero.
- `AccountingFill(outcome, action, account_scope)` wraps an exact validated A65
  FillOutcome with status FILLED and explicit AccountingAction.OPEN or CLOSE.
  NO_FILL and raw research decisions cannot become transactions. No quantity/price
  override or fabricated closing fill is accepted.
- `ValuationMark(symbol, price_basis, price, observed_at, available_at, provenance)`
  is an explicit dated positive price assertion, not an executable broker quote.
- `SimulatedPosition(direction, volume, entry_price, opened_at,
  entry_evidence_available_at)` is the remaining hypothetical position.
- `PortfolioSnapshot` schema v1 stores scope, as_of, only processed fills, balance,
  realized_gross_pnl, charged_fees, realized_net_pnl, position, unrealized_pnl/equity,
  ValuationStatus/ValuationReason, usable mark, mandatory limitations and simulation flags.
  Properties expose initial balance, account/instrument scope, processed_fill_count,
  valuation_at and valuation_basis. Position contains the preserved entry cost basis.

All records are frozen, slotted and keyword-only. Snapshot enforces simulation_only=True,
broker_execution_authorized=False and post_fill_risk_validated=False. No generated ID,
broker account credentials, actual ticket, production ledger ID or persistent state exists.

## Scope, conversion and completeness

`account_scope` is a required research-account label on scope and each adapter. A60-A65 do
not provide authenticated account/fill identity. Label consistency is checked, not authenticated.
Fill account currency, fee currency, symbol, units and instrument financial assumptions must
match the accounting scope. Risk-snapshot equity/budgets remain historical research provenance;
they are not acquired balances or substitutes for the explicit accounting initial balance.
Accounting does not assert that those risk snapshots track the replayed book's cash/exposure.

Instrument metadata reuses accepted A63 InstrumentRiskMetadata. Only LINEAR_PRICE_DISTANCE
is supported. Caller supplies F in loss-currency money/(price unit*volume unit), and fixed
C in account-currency money/loss-currency money. Target currency must match the account;
same-currency C must explicitly be 1. Missing/unsupported conversion is rejected, even
for an empty ledger. No symbol-derived pip value, lot size, multiplier or FX rate is guessed.

Every fill's symbol, research price basis, loss model/currencies/F/C and volume grid must
agree with scope metadata; observation/validity timestamps may differ. Scope metadata must
cover initial_at through as_of. F/C are an explicit constant conversion assumption for this
replay, not dynamic historical FX. Different conversion regimes require a separately defined
contract. Commissions already in account currency are not converted a second time.

All timestamps are canonical UTC. `initial_at <= as_of <= history_complete_through` is
required. Fill proposal times must be >= initial_at. Execution and proposal timestamps must
both strictly increase in the supplied ledger; no sorting or repair occurs. A past execution
is processable only when both its evidence_available_at and its A65 simulation horizon are
<= as_of. Otherwise reject incomplete history rather than infer flat state or omit a trade.

Structurally valid later executions are excluded from calculations and output. Only the known
prefix is retained and counted; later fills do not change an earlier snapshot. The entire
input tuple is validated for adapter types, ordering and monetary scope; lifecycle rules apply
to processed fills. Completeness and initial-flat assertions remain caller responsibilities.

## Lifecycle and accounting formulas

OPEN is allowed only while flat, creating either a BUY/long or SELL/short position at the
accepted modeled fill price. Same-direction scaling, simultaneous hedging and implicit netting
of a new OPEN are unsupported. CLOSE requires an existing position, the opposite fill direction,
and quantity <= open quantity. Over-close/reversal and closing a flat account reject.

The cost-basis convention is **one opening fill with unchanged entry basis**: partial closes
realize only their supplied quantity; remaining quantity is subtracted exactly and retains entry
price/open provenance. A close leaving exactly zero returns flat; a later explicit OPEN may
start a new position. No rounding to a volume minimum/step is performed on the remainder.

```
Long closed gross  = (exit - entry) * closed_volume * F * C
Short closed gross = (entry - exit) * closed_volume * F * C
Realized gross     = sum(closed gross)
Charged fees       = sum(each processed A65 commission exactly once)
Realized net       = realized gross - charged fees
Balance            = initial balance + realized net
Unrealized gross   = same directional price formula at the explicit mark, using remaining volume
Equity             = balance + unrealized gross
```

Opening fees are charged immediately, even when no quantity has closed. Realized net is the
account-level gross-minus-all-charged-fees figure, not a closed-lot fee allocation. Fees are
not capitalized into entry or prorated again on partial closes. No full notional debit/credit
is applied to long/short opening, and no margin/funding model is implied. A computed negative
balance/equity remains negative; the component neither clamps losses nor grants solvency/risk
approval. Initial balance itself must be explicitly nonnegative.

Spread/slippage/gap assumptions already embedded in A65 fill prices affect P&L naturally;
no extra spread/slippage cash deduction is added. Financing, swaps, taxes, corporate actions,
unspecified costs and future liquidation commissions are outside the supported model, not
assumed to be zero. Mark P&L is gross of future fees; equity is this declared model's estimate.

Exact Decimal arithmetic uses a fresh precision256/ROUND_DOWN context, Emin=-999/Emax999,
trapping Inexact/Rounded and exceptional arithmetic. No cent, tick or quantity rounding or
float coercion occurs. Initial balance supports <=34 coefficient digits and stored exponent
[-18,18]; fills retain A65 restrictions and mark prices are exact finite positive Decimal.
Unsupported exact arithmetic rejects with sanitized ValueError rather than approximate output.

## Liquidation-side valuation

An open long requires a BID mark (SELL-side); an open short requires ASK (BUY-side).
There is no automatic BID/ASK/spread conversion, zero-spread assumption or favorable price
selection. The one supplied mark must be available by as_of, observed no later than as_of,
and observed at/after the latest processed fill. An older explicitly dated mark can be used
when state has not changed since that mark; its observation and availability times remain
separate. It is retrospective price evidence, not a broker-executable liquidation quote.

No mark, wrong basis, unavailable/future mark or a mark before the latest fill yields
UNVALUED with a deterministic reason and unrealized_pnl=None/equity=None. No unusable mark
or future price is retained in the snapshot. Contradictory symbol scope and malformed marks
reject. A flat account has unrealized0/equity=balance without inventing a price; unused marks
are not retained. Usable marks produce VALUED/LIQUIDATION_MARK with explicit timestamp/basis.

## Identity and repeated application

A65 has no authenticated execution IDs. V1 rejects duplicate/equal proposal timestamps,
duplicate/equal execution timestamps, a proposal reused with retimed execution, and non-increasing
ordering. Thus identical fills cannot be applied twice within a supplied ledger, and ambiguous
simultaneous events are rejected instead of assigned an invented ordering. Distinct caller
records with altered provenance/timing cannot be authenticated as distinct economic events.
No exactly-once guarantee across separate calls, account-history authentication, durable store,
fingerprint, random UUID or broker idempotency mechanism is claimed. Equal input gives equal
output without changing prior snapshots, cash inputs, fills, fees or caller objects.

## Hand-calculated goldens

Synthetic scope: initial10000 USD, F=100000 USD/(price*volume), C=1.

| Scenario | Gross realized | Fees | Balance | Remaining | Unrealized / equity |
| --- | --- | --- | --- | --- | --- |
| Flat, no fills | 0 | 0 | 10000 | none | 0 / 10000 |
| Long .09 @1.1012, BID mark1.1032 | 0 | 1.25 | 9998.75 | .09 @1.1012 | 18 / 10016.75 |
| Short .09 @1.0988, ASK mark1.0968 | 0 | 1.25 | 9998.75 | .09 @1.0988 | 18 / 10016.75 |
| Long full close @1.1032 | 18 | 2.50 | 10015.50 | none | 0 / 10015.50 |
| Long full close @1.0992 | -18 | 2.50 | 9979.50 | none | 0 / 9979.50 |
| Long close .04 @1.1032, BID mark1.1022 | 8 | 2.00 | 10006 | .05 @1.1012 | 5 / 10011 |
| Short close .04 @1.0968, ASK mark1.0978 | 8 | 2.00 | 10006 | .05 @1.0988 | 5 / 10011 |

Closing the remaining long .05 @1.1042 realizes another15; cumulative gross23/fees2.50 gives
balance10020.50 and flat. Explicit EUR loss factor100000 with C=1.2 and .07 volume produces
unrealized16.8 USD for a .002 favorable price move; fees stay1.25 USD, equity10015.55.

~~~python
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from aiomql_engine.historical_bars import PriceBasis
from aiomql_engine.risk_evaluation import InstrumentRiskMetadata, LossModel
from aiomql_engine.simulated_portfolio import PortfolioScope, account_portfolio, ValuationStatus

start=datetime(2026,1,1,tzinfo=timezone.utc)
metadata=InstrumentRiskMetadata(symbol="EURUSD",price_basis=PriceBasis.BID,
    loss_model=LossModel.LINEAR_PRICE_DISTANCE,loss_currency="USD",conversion_currency="USD",
    loss_per_price_unit_per_volume=D("100000"),conversion_to_account=D("1"),
    volume_min=D(".01"),volume_max=D("5"),volume_step=D(".01"),
    observed_at=start,valid_until=start+timedelta(days=1))
scope=PortfolioScope(account_scope="synthetic-account",account_currency="USD",initial_balance=D("10000"),
    initial_at=start,initially_flat=True,history_complete_through=start+timedelta(hours=1),instrument=metadata,
    volume_units="synthetic-contract-unit",provenance="caller-complete-flat-history")
snapshot=account_portfolio(scope,(),as_of=start+timedelta(minutes=1),mark=None)
assert snapshot.valuation_status is ValuationStatus.FLAT
assert snapshot.balance==D("10000") and snapshot.equity==D("10000")
assert snapshot.processed_fill_count==0 and not snapshot.broker_execution_authorized
~~~

For nonempty ledgers, wrap actual accepted A65 FILLED outcomes as AccountingFill with explicit
OPEN/CLOSE actions and the same account label; supply a ValuationMark for an open position.
The exact nonempty arithmetic fixtures above are exercised through A60-A65 in focused tests.

Post-fill risk remains unvalidated; A63 approval is never reinterpreted as risk clearance or
trading permission. No stops/fills are invented from OHLC extrema. Simulated profit does not
establish live profitability. Pure paths use no wall clock, files/SQLite, network/environment,
native SDK, workers, polling, retry/recovery or production writes. Readiness v1 remains unchanged:
READY unreachable, ready_supported=false, actions_authorized=false, operational_verification=null.
Full regression remains deferred to the controlled Phase4 integration checkpoint.
