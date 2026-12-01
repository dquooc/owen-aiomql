"""Causal closing reference and CLOSE_ASSESSMENT envelope, never a stop order.

Recheck complete context with A76.1; its scalar eligibility result authenticates
neither a source nor a previous invocation. Paired latest BID/ASK closes must be
positive, noncrossed, aligned and visible at the research cutoff. max_signal_age
also bounds their shared reference age through the accepted gate. No interpolation
or older quote fallback. FixedStopPolicy retains A75.2's explicit numeric/grid
convention; exact local arithmetic traps rounding. Opening intent/stop stays intact.
"""
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import datetime, timedelta
from decimal import (
    Context, Decimal, DecimalException, DivisionByZero, Inexact,
    InvalidOperation, Overflow, ROUND_DOWN, Rounded, Underflow,
)

from .autonomous_plans import CausalPriceAssumption, DecisionKey, PriceRole, StopRole
from .entry_stop_pricing import FixedStopPolicy
from .exit_eligibility import ExitEligibilityResult, check_exit_eligibility
from .historical_bars import HistoricalBar, HistoricalView, PriceBasis
from .simulated_portfolio import PortfolioSnapshot
from .strategy_signals import Signal, StrategyDecision

__all__ = ['ExitStopResult', 'calculate_exit_assumption']


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError('Invalid exit stop pricing data.')


def _model(value, cls) -> None:
    _require(type(value) is cls)
    try:
        cls.__post_init__(value)
    except (ValueError, TypeError, AttributeError, DecimalException, OverflowError):
        raise ValueError('Invalid exit stop pricing data.') from None


def _exact(value):
    if type(value) is Decimal:
        return (Decimal, value.as_tuple())
    if is_dataclass(value):
        return (type(value), tuple((f.name, _exact(getattr(value, f.name))) for f in fields(value)))
    return value


def _price(value: Decimal) -> None:
    _require(type(value) is Decimal and value.is_finite())
    parts = value.as_tuple()
    _require(value > 0 and len(parts.digits) <= 34 and -18 <= parts.exponent <= 18)


@dataclass(frozen=True, slots=True, kw_only=True)
class ExitStopResult:
    """Derived assumption plus supplied, visible decision/portfolio evidence.

    Reference and assessment_stop cannot be caller-overridden. No quantity,
    new approval, intent, fill, accounting update or protective-stop mutation.
    """

    research: StrategyDecision
    eligibility: ExitEligibilityResult
    bid: HistoricalView
    ask: HistoricalView
    reference_bar: HistoricalBar
    portfolio: PortfolioSnapshot
    key: DecisionKey
    proposed_at: datetime
    portfolio_observed_at: datetime
    portfolio_available_at: datetime
    max_signal_age: timedelta
    policy: FixedStopPolicy
    provenance: str
    reference: CausalPriceAssumption = field(init=False)
    assessment_stop: Decimal = field(init=False)
    schema_version: int = 1
    simulation_only: bool = True
    broker_execution_authorized: bool = False

    def __post_init__(self) -> None:
        _require(type(self) is ExitStopResult)
        _require(type(self.schema_version) is int and self.schema_version == 1)
        _require(type(self.simulation_only) is bool and self.simulation_only)
        _require(type(self.broker_execution_authorized) is bool and not self.broker_execution_authorized)
        _model(self.policy, FixedStopPolicy)
        _model(self.eligibility, ExitEligibilityResult)
        _model(self.ask, HistoricalView)
        _model(self.reference_bar, HistoricalBar)
        _require(type(self.provenance) is str and bool(self.provenance)
                 and self.provenance == self.provenance.strip())
        current = check_exit_eligibility(research=self.research, bid=self.bid,
            portfolio=self.portfolio, key=self.key, proposed_at=self.proposed_at,
            portfolio_observed_at=self.portfolio_observed_at,
            portfolio_available_at=self.portfolio_available_at, max_signal_age=self.max_signal_age)
        _require(current.eligible and _exact(current) == _exact(self.eligibility))
        _require(self.ask.symbol == self.bid.symbol and self.ask.timeframe == self.bid.timeframe)
        _require(self.ask.price_basis is PriceBasis.ASK and self.ask.as_of == self.research.as_of)
        _require(bool(self.ask.bars))
        bid_bar, ask_bar = self.bid.bars[-1], self.ask.bars[-1]
        _require(bid_bar.close_at == ask_bar.close_at == self.research.decision_at)
        _require(0 < bid_bar.close <= ask_bar.close)
        selected = ask_bar if self.research.signal is Signal.BUY else bid_bar
        _require(_exact(selected) == _exact(self.reference_bar))
        entry = self.reference_bar.close
        _price(entry)
        context = Context(prec=256, rounding=ROUND_DOWN, Emin=-999, Emax=999, capitals=1,
            clamp=0, flags=[], traps=[InvalidOperation, DivisionByZero, Overflow,
                                     Underflow, Inexact, Rounded])
        try:
            _require(context.remainder(context.subtract(entry, self.policy.grid_origin),
                                       self.policy.price_tick) == 0)
            stop = (context.subtract(entry, self.policy.distance) if self.research.signal is Signal.BUY
                    else context.add(entry, self.policy.distance))
            _price(stop)
            _require(context.remainder(context.subtract(stop, self.policy.grid_origin),
                                       self.policy.price_tick) == 0)
        except DecimalException:
            raise ValueError('Invalid exit stop pricing data.') from None
        # Same transaction-side envelope convention as A75.2, not a broker minimum.
        if self.research.signal is Signal.BUY:
            _require(stop < entry and stop < bid_bar.close)
        else:
            _require(stop > entry and stop > ask_bar.close)
        reference = CausalPriceAssumption(reference_bar=self.reference_bar,
            as_of=self.research.as_of, price=entry, role=PriceRole.REFERENCE_CLOSE,
            provenance=self.provenance)
        object.__setattr__(self, 'reference', reference)
        object.__setattr__(self, 'assessment_stop', stop)

    @property
    def direction(self) -> Signal:
        return self.research.signal

    @property
    def entry(self) -> Decimal:
        return self.reference.price

    @property
    def stop_role(self) -> StopRole:
        return StopRole.CLOSE_ASSESSMENT

    @property
    def evaluated_at(self) -> datetime:
        return self.research.as_of

    @property
    def decision_at(self) -> datetime:
        return self.research.decision_at

    @property
    def source_provenance(self) -> str:
        return self.reference.reference_bar.provenance


def calculate_exit_assumption(*, research: StrategyDecision, eligibility: ExitEligibilityResult,
                              bid: HistoricalView, ask: HistoricalView, reference_bar: HistoricalBar,
                              portfolio: PortfolioSnapshot, key: DecisionKey, proposed_at: datetime,
                              portfolio_observed_at: datetime, portfolio_available_at: datetime,
                              max_signal_age: timedelta, policy: FixedStopPolicy,
                              provenance: str) -> ExitStopResult:
    """Calculate only the closing close-reference and separate assessment stop."""
    return ExitStopResult(research=research, eligibility=eligibility, bid=bid, ask=ask,
        reference_bar=reference_bar, portfolio=portfolio, key=key, proposed_at=proposed_at,
        portfolio_observed_at=portfolio_observed_at, portfolio_available_at=portfolio_available_at,
        max_signal_age=max_signal_age, policy=policy, provenance=provenance)
