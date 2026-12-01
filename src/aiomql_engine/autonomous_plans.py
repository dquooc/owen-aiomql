"""Immutable, unsized simulation candidates bound to supplied offline evidence.

Construction validates value relationships only. It generates no research signal,
price/stop policy, risk approval, intent, fill, account state or execution request.
"""
from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, DecimalException
from enum import StrEnum

from .historical_bars import HistoricalBar, PriceBasis
from .risk_evaluation import ProposedTradeRisk
from .simulated_portfolio import PortfolioSnapshot
from .strategy_signals import Signal, SmaCrossoverParameters, StrategyDecision

__all__ = [
    'DecisionKey', 'CausalPriceAssumption', 'TradeCandidate', 'PlanDecision',
    'PriceRole', 'TradeAction', 'StopRole', 'PlanDisposition', 'PlanReason',
]


class PriceRole(StrEnum):
    REFERENCE_CLOSE = 'REFERENCE_CLOSE'


class TradeAction(StrEnum):
    OPEN_LONG = 'OPEN_LONG'
    OPEN_SHORT = 'OPEN_SHORT'
    CLOSE_FULL = 'CLOSE_FULL'


class StopRole(StrEnum):
    OPEN_PROTECTIVE = 'OPEN_PROTECTIVE'
    CLOSE_ASSESSMENT = 'CLOSE_ASSESSMENT'


class PlanDisposition(StrEnum):
    CANDIDATE = 'CANDIDATE'
    HOLD = 'HOLD'
    REJECTED = 'REJECTED'


class PlanReason(StrEnum):
    UNASSESSED_CANDIDATE = 'UNASSESSED_CANDIDATE'
    NO_ACTION = 'NO_ACTION'
    UNSUPPORTED_CONDITION = 'UNSUPPORTED_CONDITION'


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError('Invalid autonomous proposal data.')


def _text(value: str) -> None:
    _require(type(value) is str and bool(value) and value == value.strip())


def _utc(value: datetime) -> None:
    _require(type(value) is datetime and value.tzinfo is timezone.utc)


def _positive(value: Decimal) -> None:
    _require(type(value) is Decimal and value.is_finite())
    _require(value > 0)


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
        raise ValueError('Invalid autonomous proposal data.') from None


def _exact(value):
    """Representation-sensitive binding, not authentication or a market ID."""
    if type(value) is Decimal:
        return (Decimal, value.as_tuple())
    if type(value) is tuple:
        return tuple(_exact(item) for item in value)
    if is_dataclass(value):
        return (type(value), tuple((item.name, _exact(getattr(value, item.name))) for item in fields(value)))
    return value


def _bind_decision(key, decision) -> None:
    _model(key, DecisionKey)
    _model(decision, StrategyDecision)
    _require((key.symbol, key.timeframe, key.research_basis, key.latest_close_at)
             == (decision.symbol, decision.timeframe, decision.price_basis, decision.decision_at))
    _require(_exact(key.parameters) == _exact(decision.parameters))


@dataclass(frozen=True, slots=True, kw_only=True)
class DecisionKey:
    """Caller-run identity; controller-level duplicate suppression is separate."""

    run_scope: str
    symbol: str
    timeframe: timedelta
    research_basis: PriceBasis
    parameters: SmaCrossoverParameters
    latest_close_at: datetime | None
    schema_version: int = 1
    simulation_only: bool = True
    broker_execution_authorized: bool = False

    def __post_init__(self) -> None:
        _flags(self, DecisionKey)
        _text(self.run_scope)
        _text(self.symbol)
        _require(type(self.timeframe) is timedelta and self.timeframe > timedelta(0))
        _require(type(self.research_basis) is PriceBasis)
        _model(self.parameters, SmaCrossoverParameters)
        if self.latest_close_at is not None:
            _utc(self.latest_close_at)


@dataclass(frozen=True, slots=True, kw_only=True)
class CausalPriceAssumption:
    """A supplied side-bar close; no claim of quote executability or actual fill."""

    reference_bar: HistoricalBar
    as_of: datetime
    price: Decimal
    role: PriceRole
    provenance: str
    schema_version: int = 1
    simulation_only: bool = True
    broker_execution_authorized: bool = False

    def __post_init__(self) -> None:
        _flags(self, CausalPriceAssumption)
        _model(self.reference_bar, HistoricalBar)
        _utc(self.as_of)
        _positive(self.price)
        _text(self.provenance)
        _require(type(self.role) is PriceRole and self.role is PriceRole.REFERENCE_CLOSE)
        bar = self.reference_bar
        _require(bar.price_basis in (PriceBasis.BID, PriceBasis.ASK))
        _require(bar.close_at <= self.as_of and bar.available_at <= self.as_of)
        _require(self.price.as_tuple() == bar.close.as_tuple())

    @property
    def symbol(self) -> str:
        return self.reference_bar.symbol

    @property
    def timeframe(self) -> timedelta:
        return self.reference_bar.timeframe

    @property
    def price_basis(self) -> PriceBasis:
        return self.reference_bar.price_basis

    @property
    def reference_close_at(self) -> datetime:
        return self.reference_bar.close_at

    @property
    def reference_available_at(self) -> datetime:
        return self.reference_bar.available_at


@dataclass(frozen=True, slots=True, kw_only=True)
class TradeCandidate:
    """Unsized OPEN or full CLOSE, not a risk approval or execution payload.

    Portfolio observation/publication are explicit caller assertions. They are
    distinct from the snapshot calculation cutoff and never authenticate history.
    """

    research: StrategyDecision
    key: DecisionKey
    action: TradeAction
    trade: ProposedTradeRisk
    reference: CausalPriceAssumption
    stop_role: StopRole
    desired_close_volume: Decimal | None
    portfolio_before: PortfolioSnapshot
    portfolio_observed_at: datetime
    portfolio_available_at: datetime
    proposed_at: datetime
    provenance: str
    schema_version: int = 1
    simulation_only: bool = True
    broker_execution_authorized: bool = False

    def __post_init__(self) -> None:
        _flags(self, TradeCandidate)
        _bind_decision(self.key, self.research)
        _model(self.trade, ProposedTradeRisk)
        _model(self.reference, CausalPriceAssumption)
        # Revalidate accepted historical evidence, without generating a new book.
        _model(self.portfolio_before, PortfolioSnapshot)
        _require(type(self.action) is TradeAction and type(self.stop_role) is StopRole)
        _text(self.provenance)
        for stamp in (self.proposed_at, self.portfolio_observed_at, self.portfolio_available_at):
            _utc(stamp)
        decision, ref, book = self.research, self.reference, self.portfolio_before
        _require(decision.signal in (Signal.BUY, Signal.SELL))
        _require(_exact(decision) == _exact(self.trade.decision))
        _require(decision.as_of <= self.proposed_at and ref.as_of <= self.proposed_at)
        _require((ref.symbol, ref.timeframe, ref.reference_close_at)
                 == (decision.symbol, decision.timeframe, decision.decision_at))
        _require(self.trade.entry.as_tuple() == ref.price.as_tuple())
        _require(ref.price_basis is (PriceBasis.ASK if decision.signal is Signal.BUY else PriceBasis.BID))
        _require((book.scope.instrument.symbol, book.scope.instrument.price_basis)
                 == (decision.symbol, decision.price_basis))
        _require(book.as_of <= self.proposed_at)
        _require(self.portfolio_observed_at <= self.portfolio_available_at <= self.proposed_at)
        # A68.1: a later publication cannot repair a backdated observation.
        support = []
        for item in book.processed_fills:
            support.extend((item.outcome.window.end_at, item.outcome.fill.evidence_available_at))
        if book.mark is not None:
            support.append(book.mark.available_at)
        _require(not support or max(support) <= self.portfolio_observed_at)
        if decision.signal is Signal.BUY:
            _require(self.trade.stop < self.trade.entry)
        else:
            _require(self.trade.stop > self.trade.entry)
        if self.action is TradeAction.CLOSE_FULL:
            _require(book.position is not None and decision.signal is not book.position.direction)
            _require(self.stop_role is StopRole.CLOSE_ASSESSMENT)
            _positive(self.desired_close_volume)
            _require(self.desired_close_volume.as_tuple() == book.position.volume.as_tuple())
        else:
            _require(book.position is None and self.desired_close_volume is None)
            _require(self.stop_role is StopRole.OPEN_PROTECTIVE)
            _require(decision.signal is (Signal.BUY if self.action is TradeAction.OPEN_LONG else Signal.SELL))


@dataclass(frozen=True, slots=True, kw_only=True)
class PlanDecision:
    """A validated unsized candidate, normal HOLD, or typed no-payload rejection."""

    disposition: PlanDisposition
    reason: PlanReason
    research: StrategyDecision
    key: DecisionKey
    candidate: TradeCandidate | None
    schema_version: int = 1
    simulation_only: bool = True
    broker_execution_authorized: bool = False

    def __post_init__(self) -> None:
        _flags(self, PlanDecision)
        _require(type(self.disposition) is PlanDisposition and type(self.reason) is PlanReason)
        _bind_decision(self.key, self.research)
        expected = {
            PlanDisposition.CANDIDATE: PlanReason.UNASSESSED_CANDIDATE,
            PlanDisposition.HOLD: PlanReason.NO_ACTION,
            PlanDisposition.REJECTED: PlanReason.UNSUPPORTED_CONDITION,
        }
        _require(self.reason is expected[self.disposition])
        if self.disposition is PlanDisposition.CANDIDATE:
            _model(self.candidate, TradeCandidate)
            _require(_exact(self.candidate.research) == _exact(self.research))
            _require(_exact(self.candidate.key) == _exact(self.key))
        else:
            _require(self.candidate is None)
