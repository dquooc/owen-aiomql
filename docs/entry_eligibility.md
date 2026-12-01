# Causal entry eligibility (A75.1, schema v1)

`aiomql_engine.entry_eligibility` answers only whether supplied evidence meets a
bounded entry gate. It returns no entry/reference price, stop, quantity, candidate,
risk approval or intent. ELIGIBLE is a simulation classification, never permission
to trade or a guarantee that later risk/planning stages will approve.

## Public API

- `EntryEligibilityPolicy(*, max_signal_age, max_reference_age, max_bar_delay,
  continuity_bars=None)`: exact nonnegative `timedelta` age/delay limits. Optional
  continuity count is an exact positive int; when bound to a decision it must be
  at least `long_window+1`. None checks exactly that required window. A larger
  count requires additional contiguous history; configuration cannot relax gaps
  in the required SMA window. No interpolation or session-gap exception exists.
- `EntryEligibilityReason`: the reason codes in the ordered table below.
- `EntryEligibilityResult(*, eligible, reason, evaluated_at, proposed_at)`: exact
  bool and typed reason, with evaluation/proposal times. eligible is true only for
  reason ELIGIBLE. No market data/portfolio or generated trade payload is returned.
- `check_entry_eligibility(*, bid: HistoricalView, ask: HistoricalView,
  research: StrategyDecision, portfolio: PortfolioSnapshot,
  policy: EntryEligibilityPolicy, proposed_at: datetime) -> EntryEligibilityResult`.

Both dataclasses are frozen/slotted/keyword-only, schema_version=1,
simulation_only=True, broker_execution_authorized=False. Wrong types, subclasses,
string enums, bool-as-int, mutable substitutes and invalid flags reject. Constructor
unknown/positional arguments raise TypeError; invalid values/bindings raise ValueError.

## Input validation precedes normal ineligibility

All inputs are revalidated through the relevant accepted public validators. Require
one common symbol, matching BID/ASK/research timeframes, and portfolio instrument
research basis matching the BID input's basis. Both view cutoffs must equal
`research.as_of <= proposed_at`; portfolio.as_of must not be in the future. All
explicit timestamps require exact datetime with tzinfo=timezone.utc.

The accepted A61 evaluator is called on the supplied BID view and full parameters.
Every returned decision field must match research, including Decimal representation
of all SMA values, visible count, cutoff and latest close. A forged decision is
malformed even if its signal alone matches. A61 retains its own arithmetic/context;
A75.1 adds no SMA formula, rounding, normalization or monetary arithmetic.

Contradictory symbols/timeframes/bases, impossible/future availability, invalid types,
forged decisions and future/misaligned cutoffs raise ValueError. They are not hidden
by HOLD or another normal reason. A60 views must already contain only observations
closed/available by their cutoff; A75.1 does not filter future bars into validity.
It accepts no full HistoricalSeries or hidden future reference.

## Ordered eligibility rules

After structural validation, the first applicable reason wins:

| Reason | Condition |
| --- | --- |
| UNSUPPORTED_TIMEFRAME | Consistent timeframe is not exactly M1. |
| UNSUPPORTED_BASIS | BID input is not BID or ASK input is not ASK. |
| INSUFFICIENT_HISTORY | Fewer than long_window+1 BID observations. |
| HOLD_SIGNAL | The reproduced, sufficiently warmed-up signal is HOLD. |
| UNVALUED_PORTFOLIO | A66 has unknown equity/UNVALUED state. |
| POSITION_PRESENT | A supported existing position blocks entry. |
| NONPOSITIVE_EQUITY | Flat account equity is zero or negative. |
| STALE_PORTFOLIO | Snapshot calculation cutoff differs from proposal. V1 requires a fresh, known flat snapshot at proposal; it does not relabel old equity as fresh. |
| STALE_SIGNAL | Proposal minus research evaluation OR latest research close exceeds max_signal_age. |
| INSUFFICIENT_CONTIGUOUS_HISTORY | Configured continuity window exceeds available history. |
| GAPPED_HISTORY | Any checked recent BID bar does not begin at the preceding close. |
| MISSING_REFERENCE | No visible ASK observation. Empty BID has already failed sufficient history. |
| REFERENCE_CLOSE_MISMATCH | Latest visible ASK and BID closes differ. No older ASK fallback is selected. |
| DELAYED_BAR | Available-minus-close exceeds max_bar_delay for any checked BID bar or latest ASK bar. |
| STALE_REFERENCE | Proposal-minus-latest close exceeds max_reference_age for either side. |
| NONPOSITIVE_REFERENCE | Latest visible BID or ASK close is not positive. |
| CROSSED_REFERENCE | Latest BID close exceeds ASK close. Equality is allowed. |
| ELIGIBLE | All checks pass for BUY or SELL. |

Age/delay equality is accepted; one microsecond beyond a configured boundary is not.
A max_bar_delay of zero requires on-close availability. Positive limits explicitly
permit bounded publication delay; no delay is accepted silently. Older delayed BID
bars inside the checked window are checked too. Historical gaps outside that window
remain outside this gate's claim.

Only latest *supplied visible* closes are inspected for alignment, positivity and
quote crossing; no execution-side entry assumption is selected or returned. A missing
ASK may represent delay, absence or another source problem; the function cannot know
unpublished evidence and reports only the observable missing/misaligned condition.

## Scope and state guarantees

Flatness, cash/equity and ledger integrity are conditional on the supplied A66 history.
Fresh snapshot cutoff does not authenticate broker receipts or prove absence of pending
work/external positions. No account observation/publication time, exposure or pending
risk is fabricated. A66 validates processed fill horizons/evidence/used marks against
its cutoff; this gate cannot replace the later A74/A77 account temporal/risk binding.
Nested accepted validators may reproduce historical evidence but A75.1 calls no new
risk/intent/fill/account-generation entrypoint.

No entry selection, stop/tick calculation, TradeCandidate, sizing, intent/fill engine,
exit, duplicate controller, scheduler, worker, polling/recovery, source acquisition,
MT5 connection or production write is added. Readiness v1 is unchanged: READY
unreachable, ready_supported=false, actions_authorized=false, operational_verification=null.

```powershell
python -B -m unittest discover -s tests/offline -p test_entry_eligibility.py -v
```

A75.2 requires separate authorization; no later subtask starts automatically.
