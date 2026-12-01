"""Pure entry eligibility over supplied visible evidence; generates no trade plan."""
from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, DecimalException
from enum import StrEnum

from .historical_bars import HistoricalView, PriceBasis
from .simulated_portfolio import PortfolioSnapshot, ValuationStatus
from .strategy_signals import Signal, StrategyDecision, evaluate_sma_crossover

__all__ = ['EntryEligibilityPolicy', 'EntryEligibilityReason',
           'EntryEligibilityResult', 'check_entry_eligibility']


class EntryEligibilityReason(StrEnum):
    ELIGIBLE = 'ELIGIBLE'
    UNSUPPORTED_TIMEFRAME = 'UNSUPPORTED_TIMEFRAME'
    UNSUPPORTED_BASIS = 'UNSUPPORTED_BASIS'
    INSUFFICIENT_HISTORY = 'INSUFFICIENT_HISTORY'
    HOLD_SIGNAL = 'HOLD_SIGNAL'
    UNVALUED_PORTFOLIO = 'UNVALUED_PORTFOLIO'
    POSITION_PRESENT = 'POSITION_PRESENT'
    NONPOSITIVE_EQUITY = 'NONPOSITIVE_EQUITY'
    STALE_PORTFOLIO = 'STALE_PORTFOLIO'
    STALE_SIGNAL = 'STALE_SIGNAL'
    INSUFFICIENT_CONTIGUOUS_HISTORY = 'INSUFFICIENT_CONTIGUOUS_HISTORY'
    GAPPED_HISTORY = 'GAPPED_HISTORY'
    MISSING_REFERENCE = 'MISSING_REFERENCE'
    REFERENCE_CLOSE_MISMATCH = 'REFERENCE_CLOSE_MISMATCH'
    DELAYED_BAR = 'DELAYED_BAR'
    STALE_REFERENCE = 'STALE_REFERENCE'
    NONPOSITIVE_REFERENCE = 'NONPOSITIVE_REFERENCE'
    CROSSED_REFERENCE = 'CROSSED_REFERENCE'


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError('Invalid entry eligibility data.')


def _utc(value: datetime) -> None:
    _require(type(value) is datetime and value.tzinfo is timezone.utc)


def _flags(value, cls) -> None:
    _require(type(value) is cls)
    _require(type(value.schema_version) is int and value.schema_version == 1)
    _require(type(value.simulation_only) is bool and value.simulation_only)
    _require(type(value.broker_execution_authorized) is bool and not value.broker_execution_authorized)


def _model(value, cls) -> None:
    _require(type(value) is cls)
    try:
        cls.__post_init__(value)
    except (ValueError, TypeError, AttributeError, DecimalException, OverflowError):
        raise ValueError('Invalid entry eligibility data.') from None


def _exact(value):
    if type(value) is Decimal:
        return (Decimal, value.as_tuple())
    if is_dataclass(value):
        return (type(value), tuple((f.name, _exact(getattr(value, f.name))) for f in fields(value)))
    return value


@dataclass(frozen=True, slots=True, kw_only=True)
class EntryEligibilityPolicy:
    max_signal_age: timedelta
    max_reference_age: timedelta
    max_bar_delay: timedelta
    continuity_bars: int | None = None
    schema_version: int = 1
    simulation_only: bool = True
    broker_execution_authorized: bool = False

    def __post_init__(self) -> None:
        _flags(self, EntryEligibilityPolicy)
        for age in (self.max_signal_age, self.max_reference_age, self.max_bar_delay):
            _require(type(age) is timedelta and age >= timedelta(0))
        if self.continuity_bars is not None:
            _require(type(self.continuity_bars) is int and self.continuity_bars > 0)


@dataclass(frozen=True, slots=True, kw_only=True)
class EntryEligibilityResult:
    eligible: bool
    reason: EntryEligibilityReason
    evaluated_at: datetime
    proposed_at: datetime
    schema_version: int = 1
    simulation_only: bool = True
    broker_execution_authorized: bool = False

    def __post_init__(self) -> None:
        _flags(self, EntryEligibilityResult)
        _require(type(self.eligible) is bool and type(self.reason) is EntryEligibilityReason)
        _require(self.eligible == (self.reason is EntryEligibilityReason.ELIGIBLE))
        _utc(self.evaluated_at)
        _utc(self.proposed_at)
        _require(self.evaluated_at <= self.proposed_at)


def check_entry_eligibility(*, bid: HistoricalView, ask: HistoricalView,
                            research: StrategyDecision, portfolio: PortfolioSnapshot,
                            policy: EntryEligibilityPolicy,
                            proposed_at: datetime) -> EntryEligibilityResult:
    """Validate input binding, then return the first documented eligibility reason.

    View cutoffs must equal the actual research evaluation time. This checks
    supplied observations only; it cannot discover missing/unpublished source data
    or authenticate flat history. No price assumption or candidate is constructed.
    """
    for value, cls in ((bid, HistoricalView), (ask, HistoricalView),
                       (research, StrategyDecision), (portfolio, PortfolioSnapshot),
                       (policy, EntryEligibilityPolicy)):
        _model(value, cls)
    _utc(proposed_at)
    _require(bid.symbol == ask.symbol == research.symbol == portfolio.scope.instrument.symbol)
    _require(portfolio.scope.instrument.price_basis is bid.price_basis)
    _require(bid.timeframe == ask.timeframe == research.timeframe)
    _require(bid.as_of == ask.as_of == research.as_of <= proposed_at)
    _require(portfolio.as_of <= proposed_at)
    # Public A61 evaluator owns SMA arithmetic. Equality must retain representation.
    _require(_exact(evaluate_sma_crossover(bid, research.parameters)) == _exact(research))
    required = research.parameters.long_window + 1
    _require(policy.continuity_bars is None or policy.continuity_bars >= required)
    count = required if policy.continuity_bars is None else policy.continuity_bars
    reason = _eligibility_reason(bid, ask, research, portfolio, policy, proposed_at, required, count)
    return EntryEligibilityResult(eligible=reason is EntryEligibilityReason.ELIGIBLE,
        reason=reason, evaluated_at=research.as_of, proposed_at=proposed_at)


def _eligibility_reason(bid, ask, research, portfolio, policy, proposed, required, count):
    R = EntryEligibilityReason
    if bid.timeframe != timedelta(minutes=1):
        return R.UNSUPPORTED_TIMEFRAME
    if bid.price_basis is not PriceBasis.BID or ask.price_basis is not PriceBasis.ASK:
        return R.UNSUPPORTED_BASIS
    if len(bid.bars) < required:
        return R.INSUFFICIENT_HISTORY
    if research.signal is Signal.HOLD:
        return R.HOLD_SIGNAL
    if portfolio.equity is None or portfolio.valuation_status is ValuationStatus.UNVALUED:
        return R.UNVALUED_PORTFOLIO
    if portfolio.position is not None:
        return R.POSITION_PRESENT
    _require(portfolio.valuation_status is ValuationStatus.FLAT)
    if portfolio.equity <= 0:
        return R.NONPOSITIVE_EQUITY
    # A75.1 never promotes an old calculation to current account knowledge.
    if portfolio.as_of != proposed:
        return R.STALE_PORTFOLIO
    if (proposed - research.as_of > policy.max_signal_age
            or proposed - research.decision_at > policy.max_signal_age):
        return R.STALE_SIGNAL
    if len(bid.bars) < count:
        return R.INSUFFICIENT_CONTIGUOUS_HISTORY
    recent = bid.bars[-count:]
    if any(left.close_at != right.open_at for left, right in zip(recent, recent[1:])):
        return R.GAPPED_HISTORY
    if not ask.bars:
        return R.MISSING_REFERENCE
    # Inspect latest visible closes for eligibility only; select no entry price.
    b, a = recent[-1], ask.bars[-1]
    if b.close_at != a.close_at:
        return R.REFERENCE_CLOSE_MISMATCH
    if any(bar.available_at - bar.close_at > policy.max_bar_delay for bar in (*recent, a)):
        return R.DELAYED_BAR
    if proposed - b.close_at > policy.max_reference_age or proposed - a.close_at > policy.max_reference_age:
        return R.STALE_REFERENCE
    if b.close <= 0 or a.close <= 0:
        return R.NONPOSITIVE_REFERENCE
    if b.close > a.close:
        return R.CROSSED_REFERENCE
    return R.ELIGIBLE
