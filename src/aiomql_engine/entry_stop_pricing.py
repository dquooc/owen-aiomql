"""Causal close-reference pricing and exact fixed stops; no order/candidate generation."""
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import datetime
from decimal import (
    Context, Decimal, DecimalException, DivisionByZero, Inexact,
    InvalidOperation, Overflow, ROUND_DOWN, Rounded, Underflow,
)

from .autonomous_plans import CausalPriceAssumption, PriceRole
from .entry_eligibility import EntryEligibilityPolicy, EntryEligibilityResult, check_entry_eligibility
from .historical_bars import HistoricalBar, HistoricalView, PriceBasis
from .simulated_portfolio import PortfolioSnapshot
from .strategy_signals import Signal, StrategyDecision

__all__ = ['FixedStopPolicy', 'EntryStopResult', 'calculate_entry_stop']


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError('Invalid entry stop pricing data.')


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
        raise ValueError('Invalid entry stop pricing data.') from None


def _decimal(value: Decimal, *, positive: bool) -> None:
    _require(type(value) is Decimal and value.is_finite())
    parts = value.as_tuple()
    _require(len(parts.digits) <= 34 and -18 <= parts.exponent <= 18)
    _require(value > 0 if positive else value >= 0)


def _context() -> Context:
    return Context(prec=256, rounding=ROUND_DOWN, Emin=-999, Emax=999, capitals=1,
                   clamp=0, flags=[], traps=[InvalidOperation, DivisionByZero, Overflow,
                                            Underflow, Inexact, Rounded])


def _exact(value):
    if type(value) is Decimal:
        return (Decimal, value.as_tuple())
    if type(value) is tuple:
        return tuple(_exact(v) for v in value)
    if is_dataclass(value):
        return (type(value), tuple((f.name, _exact(getattr(value, f.name))) for f in fields(value)))
    return value


@dataclass(frozen=True, slots=True, kw_only=True)
class FixedStopPolicy:
    distance: Decimal
    price_tick: Decimal
    grid_origin: Decimal
    schema_version: int = 1
    simulation_only: bool = True
    broker_execution_authorized: bool = False

    def __post_init__(self) -> None:
        _flags(self, FixedStopPolicy)
        _decimal(self.distance, positive=True)
        _decimal(self.price_tick, positive=True)
        _decimal(self.grid_origin, positive=False)
        _require(self.grid_origin < self.price_tick)
        try:
            # Distances are increments from zero, not origin-offset prices.
            _require(_context().remainder(self.distance, self.price_tick) == 0)
        except DecimalException:
            raise ValueError('Invalid entry stop pricing data.') from None


@dataclass(frozen=True, slots=True, kw_only=True)
class EntryStopResult:
    """Derived values plus the complete explicit, visible eligibility context.

    The bare A75.1 result is not an authenticated context token. Construction
    reruns its accepted public gate and binds both supplied latest source bars.
    """

    research: StrategyDecision
    eligibility: EntryEligibilityResult
    bid: HistoricalView
    ask: HistoricalView
    bid_reference: HistoricalBar
    ask_reference: HistoricalBar
    portfolio: PortfolioSnapshot
    eligibility_policy: EntryEligibilityPolicy
    policy: FixedStopPolicy
    proposed_at: datetime
    provenance: str
    reference: CausalPriceAssumption = field(init=False)
    protective_stop: Decimal = field(init=False)
    schema_version: int = 1
    simulation_only: bool = True
    broker_execution_authorized: bool = False

    def __post_init__(self) -> None:
        _flags(self, EntryStopResult)
        _model(self.policy, FixedStopPolicy)
        _model(self.eligibility, EntryEligibilityResult)
        _require(type(self.provenance) is str and bool(self.provenance)
                 and self.provenance == self.provenance.strip())
        current = check_entry_eligibility(bid=self.bid, ask=self.ask, research=self.research,
            portfolio=self.portfolio, policy=self.eligibility_policy, proposed_at=self.proposed_at)
        _require(current.eligible and _exact(current) == _exact(self.eligibility))
        _model(self.bid_reference, HistoricalBar)
        _model(self.ask_reference, HistoricalBar)
        _require(_exact(self.bid_reference) == _exact(self.bid.bars[-1]))
        _require(_exact(self.ask_reference) == _exact(self.ask.bars[-1]))
        selected = self.ask_reference if self.research.signal is Signal.BUY else self.bid_reference
        entry = selected.close
        _decimal(entry, positive=True)
        context = _context()
        try:
            _require(context.remainder(context.subtract(entry, self.policy.grid_origin),
                                       self.policy.price_tick) == 0)
            stop = (context.subtract(entry, self.policy.distance) if self.research.signal is Signal.BUY
                    else context.add(entry, self.policy.distance))
            _decimal(stop, positive=True)
            _require(context.remainder(context.subtract(stop, self.policy.grid_origin),
                                       self.policy.price_tick) == 0)
        except DecimalException:
            raise ValueError('Invalid entry stop pricing data.') from None
        if self.research.signal is Signal.BUY:
            _require(stop < entry and stop < self.bid_reference.close)
        else:
            _require(stop > entry and stop > self.ask_reference.close)
        reference = CausalPriceAssumption(reference_bar=selected, as_of=self.research.as_of,
            price=entry, role=PriceRole.REFERENCE_CLOSE, provenance=self.provenance)
        object.__setattr__(self, 'reference', reference)
        object.__setattr__(self, 'protective_stop', stop)

    @property
    def direction(self) -> Signal:
        return self.research.signal

    @property
    def entry(self) -> Decimal:
        return self.reference.price

    @property
    def distance(self) -> Decimal:
        return self.policy.distance

    @property
    def price_tick(self) -> Decimal:
        return self.policy.price_tick

    @property
    def grid_origin(self) -> Decimal:
        return self.policy.grid_origin

    @property
    def reference_basis(self) -> PriceBasis:
        return self.reference.price_basis

    @property
    def evaluated_at(self) -> datetime:
        return self.research.as_of

    @property
    def decision_at(self) -> datetime:
        return self.research.decision_at

    @property
    def source_provenance(self) -> str:
        return self.reference.reference_bar.provenance


def calculate_entry_stop(*, research: StrategyDecision, eligibility: EntryEligibilityResult,
                         bid: HistoricalView, ask: HistoricalView,
                         bid_reference: HistoricalBar, ask_reference: HistoricalBar,
                         portfolio: PortfolioSnapshot, eligibility_policy: EntryEligibilityPolicy,
                         policy: FixedStopPolicy, proposed_at: datetime,
                         provenance: str) -> EntryStopResult:
    """Recheck complete eligibility context and calculate one hypothetical stop."""
    return EntryStopResult(research=research, eligibility=eligibility, bid=bid, ask=ask,
        bid_reference=bid_reference, ask_reference=ask_reference, portfolio=portfolio,
        eligibility_policy=eligibility_policy, policy=policy, proposed_at=proposed_at,
        provenance=provenance)
