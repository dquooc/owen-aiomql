"""Single-candidate retrospective open fills, never broker executions."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import (
    Context, Decimal, DecimalException, DivisionByZero, Inexact,
    InvalidOperation, Overflow, ROUND_DOWN, Rounded, Underflow,
)
from enum import StrEnum

from .historical_bars import HistoricalSeries, PriceBasis
from .simulated_intents import SimulatedOrderIntent
from .strategy_signals import Signal


__all__ = [
    "FillWindow", "FillCostPolicy", "SimulatedFill", "FillOutcome", "FillStatus",
    "FillReason", "FillLimitation", "ExecutionPriceModel", "CommissionConvention", "simulate_fill",
]


class ExecutionPriceModel(StrEnum):
    EXECUTION_SIDE = "EXECUTION_SIDE"
    OPPOSITE_SIDE_SPREAD = "OPPOSITE_SIDE_SPREAD"


class CommissionConvention(StrEnum):
    PER_FILL = "PER_FILL"
    PER_VOLUME = "PER_VOLUME"


class FillStatus(StrEnum):
    FILLED = "FILLED"
    NO_FILL = "NO_FILL"


class FillReason(StrEnum):
    NEXT_ELIGIBLE_OPEN = "NEXT_ELIGIBLE_OPEN"
    WINDOW_MISMATCH = "WINDOW_MISMATCH"
    SCOPE_MISMATCH = "SCOPE_MISMATCH"
    UNSUPPORTED_PRICE_BASIS = "UNSUPPORTED_PRICE_BASIS"
    CONTRADICTORY_SPREAD = "CONTRADICTORY_SPREAD"
    MISSING_COST_DATA = "MISSING_COST_DATA"
    UNSUPPORTED_FEE_CURRENCY = "UNSUPPORTED_FEE_CURRENCY"
    FEE_UNITS_MISMATCH = "FEE_UNITS_MISMATCH"
    NO_ELIGIBLE_BAR = "NO_ELIGIBLE_BAR"
    BAR_OUTSIDE_HORIZON = "BAR_OUTSIDE_HORIZON"
    EVIDENCE_UNAVAILABLE = "EVIDENCE_UNAVAILABLE"
    NON_POSITIVE_PRICE = "NON_POSITIVE_PRICE"
    PRICE_IMPROVEMENT_UNSUPPORTED = "PRICE_IMPROVEMENT_UNSUPPORTED"
    UNSUPPORTED_ARITHMETIC = "UNSUPPORTED_ARITHMETIC"


class FillLimitation(StrEnum):
    RETROSPECTIVE_OPEN_ASSUMPTION = "RETROSPECTIVE_OPEN_ASSUMPTION"
    CALLER_ASSERTED_SOURCE_AND_COSTS = "CALLER_ASSERTED_SOURCE_AND_COSTS"
    NO_LIQUIDITY_OR_ORDER_BOOK_MODEL = "NO_LIQUIDITY_OR_ORDER_BOOK_MODEL"
    PRICE_EFFECTS_NOT_MONETIZED = "PRICE_EFFECTS_NOT_MONETIZED"
    POST_FILL_RISK_UNVALIDATED = "POST_FILL_RISK_UNVALIDATED"


_LIMITATIONS = tuple(FillLimitation)


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError("Invalid simulated fill data.")


def _utc(value: datetime) -> None:
    _require(type(value) is datetime and value.tzinfo is timezone.utc)


def _text(value: str) -> None:
    _require(type(value) is str and bool(value) and value == value.strip())


def _currency(value: str) -> None:
    _require(type(value) is str and len(value) == 3 and all("A" <= char <= "Z" for char in value))


def _amount(value: Decimal, *, positive: bool = False) -> None:
    _require(type(value) is Decimal and value.is_finite())
    _require(value > 0 if positive else value >= 0)


def _flags(schema_version, simulation_only, broker_execution_authorized, post_fill_risk_validated):
    _require(type(schema_version) is int and schema_version == 1)
    _require(type(simulation_only) is bool and simulation_only)
    _require(type(broker_execution_authorized) is bool and not broker_execution_authorized)
    _require(type(post_fill_risk_validated) is bool and not post_fill_risk_validated)


@dataclass(frozen=True, slots=True, kw_only=True)
class FillWindow:
    start_at: datetime
    end_at: datetime

    def __post_init__(self) -> None:
        _require(type(self) is FillWindow)
        _utc(self.start_at)
        _utc(self.end_at)
        _require(self.start_at <= self.end_at)


@dataclass(frozen=True, slots=True, kw_only=True)
class FillCostPolicy:
    """Entry commission only; spread/slippage are explicit price assumptions."""

    symbol: str
    price_model: ExecutionPriceModel
    spread: Decimal | None
    adverse_slippage: Decimal | None
    commission: Decimal | None
    commission_currency: str | None
    commission_convention: CommissionConvention
    commission_volume_units: str | None

    def __post_init__(self) -> None:
        _require(type(self) is FillCostPolicy)
        _text(self.symbol)
        _require(type(self.price_model) is ExecutionPriceModel)
        _require(type(self.commission_convention) is CommissionConvention)
        for value in (self.spread, self.adverse_slippage, self.commission):
            if value is not None:
                _amount(value)
                parts = value.as_tuple()
                _require(len(parts.digits) <= 34 and -18 <= parts.exponent <= 18)
        if self.commission_currency is not None:
            _currency(self.commission_currency)
        if self.commission_volume_units is not None:
            _text(self.commission_volume_units)


def _execution_basis(intent) -> PriceBasis:
    return PriceBasis.ASK if intent.direction is Signal.BUY else PriceBasis.BID


def _policy_reason(intent, symbol, basis, window, costs) -> FillReason | None:
    if window.start_at != intent.proposed_at:
        return FillReason.WINDOW_MISMATCH
    if symbol != intent.symbol or costs.symbol != intent.symbol:
        return FillReason.SCOPE_MISMATCH
    side = _execution_basis(intent)
    source = side if costs.price_model is ExecutionPriceModel.EXECUTION_SIDE else (
        PriceBasis.BID if side is PriceBasis.ASK else PriceBasis.ASK)
    if basis is not source:
        return FillReason.UNSUPPORTED_PRICE_BASIS
    if costs.price_model is ExecutionPriceModel.EXECUTION_SIDE and costs.spread is not None:
        return FillReason.CONTRADICTORY_SPREAD
    if (costs.adverse_slippage is None or costs.commission is None or costs.commission_currency is None
            or (costs.price_model is ExecutionPriceModel.OPPOSITE_SIDE_SPREAD and costs.spread is None)
            or (costs.commission_convention is CommissionConvention.PER_VOLUME and costs.commission_volume_units is None)):
        return FillReason.MISSING_COST_DATA
    if costs.commission_currency != intent.risk_decision.account_currency:
        return FillReason.UNSUPPORTED_FEE_CURRENCY
    if ((costs.commission_convention is CommissionConvention.PER_VOLUME
         and costs.commission_volume_units != intent.volume_units)
            or (costs.commission_convention is CommissionConvention.PER_FILL and costs.commission_volume_units is not None)):
        return FillReason.FEE_UNITS_MISMATCH
    return None


def _prices_and_fee(intent, costs, source_open):
    # Inexact/Rounded traps reject unsupported source precision instead of approximating.
    context = Context(prec=256, rounding=ROUND_DOWN, Emin=-999, Emax=999, capitals=1,
                      clamp=0, flags=[], traps=[InvalidOperation, DivisionByZero, Overflow,
                                               Underflow, Inexact, Rounded])
    adjustment = costs.spread if costs.price_model is ExecutionPriceModel.OPPOSITE_SIDE_SPREAD else Decimal(0)
    operation = context.add if intent.direction is Signal.BUY else context.subtract
    side_open = operation(source_open, adjustment)
    price = operation(side_open, costs.adverse_slippage)
    fee = (costs.commission if costs.commission_convention is CommissionConvention.PER_FILL
           else context.multiply(costs.commission, intent.volume))
    return side_open, price, adjustment, fee


def _price_reason(intent, source_open, side_open, price) -> FillReason | None:
    if source_open <= 0 or side_open <= 0 or price <= 0:
        return FillReason.NON_POSITIVE_PRICE
    if ((intent.direction is Signal.BUY and price < intent.entry)
            or (intent.direction is Signal.SELL and price > intent.entry)):
        return FillReason.PRICE_IMPROVEMENT_UNSUPPORTED
    return None


@dataclass(frozen=True, slots=True, kw_only=True)
class SimulatedFill:
    """Selected open evidence and modeled price/commission; no position is created."""

    execution_at: datetime
    evidence_close_at: datetime
    evidence_available_at: datetime
    source_open_price: Decimal
    source_provenance: str
    execution_price_basis: PriceBasis
    side_open_price: Decimal
    fill_price: Decimal
    spread_price_adjustment: Decimal
    slippage: Decimal
    commission_fee: Decimal
    commission_currency: str
    schema_version: int = 1
    simulation_only: bool = True
    broker_execution_authorized: bool = False
    post_fill_risk_validated: bool = False

    def __post_init__(self) -> None:
        _require(type(self) is SimulatedFill)
        _flags(self.schema_version, self.simulation_only, self.broker_execution_authorized, self.post_fill_risk_validated)
        for value in (self.execution_at, self.evidence_close_at, self.evidence_available_at):
            _utc(value)
        _require(self.execution_at < self.evidence_close_at <= self.evidence_available_at)
        _require(type(self.execution_price_basis) is PriceBasis
                 and self.execution_price_basis in (PriceBasis.BID, PriceBasis.ASK))
        _text(self.source_provenance)
        _currency(self.commission_currency)
        for value in (self.source_open_price, self.side_open_price, self.fill_price):
            _amount(value, positive=True)
        for value in (self.spread_price_adjustment, self.slippage, self.commission_fee):
            _amount(value)


@dataclass(frozen=True, slots=True, kw_only=True)
class FillOutcome:
    status: FillStatus
    reason: FillReason
    intent: SimulatedOrderIntent
    window: FillWindow
    costs: FillCostPolicy
    source_symbol: str
    source_timeframe: timedelta
    source_price_basis: PriceBasis
    fill: SimulatedFill | None
    limitations: tuple[FillLimitation, ...] = _LIMITATIONS
    schema_version: int = 1
    simulation_only: bool = True
    broker_execution_authorized: bool = False
    post_fill_risk_validated: bool = False

    def __post_init__(self) -> None:
        _require(type(self) is FillOutcome)
        _flags(self.schema_version, self.simulation_only, self.broker_execution_authorized, self.post_fill_risk_validated)
        _require(type(self.status) is FillStatus and type(self.reason) is FillReason)
        _require(type(self.intent) is SimulatedOrderIntent and type(self.window) is FillWindow
                 and type(self.costs) is FillCostPolicy)
        SimulatedOrderIntent.__post_init__(self.intent)
        FillWindow.__post_init__(self.window)
        FillCostPolicy.__post_init__(self.costs)
        HistoricalSeries(symbol=self.source_symbol, timeframe=self.source_timeframe,
                         price_basis=self.source_price_basis, bars=())
        _require(type(self.limitations) is tuple and self.limitations == _LIMITATIONS
                 and all(type(value) is FillLimitation for value in self.limitations))
        if self.status is FillStatus.NO_FILL:
            _require(self.reason is not FillReason.NEXT_ELIGIBLE_OPEN and self.fill is None)
            return
        _require(self.reason is FillReason.NEXT_ELIGIBLE_OPEN and type(self.fill) is SimulatedFill)
        SimulatedFill.__post_init__(self.fill)
        _require(_policy_reason(self.intent, self.source_symbol, self.source_price_basis, self.window, self.costs) is None)
        selected = self.fill
        _require(self.intent.proposed_at < selected.execution_at <= self.window.end_at)
        _require(selected.evidence_available_at <= self.window.end_at)
        _require(selected.evidence_close_at - selected.execution_at == self.source_timeframe)
        try:
            side, price, adjustment, fee = _prices_and_fee(self.intent, self.costs, selected.source_open_price)
        except DecimalException:
            raise ValueError("Invalid simulated fill data.") from None
        _require(_price_reason(self.intent, selected.source_open_price, side, price) is None)
        for actual, expected in ((selected.side_open_price, side), (selected.fill_price, price),
                                 (selected.spread_price_adjustment, adjustment), (selected.commission_fee, fee),
                                 (selected.slippage, self.costs.adverse_slippage)):
            _require(actual.as_tuple() == expected.as_tuple())
        _require(selected.execution_price_basis is _execution_basis(self.intent))
        _require(selected.commission_currency == self.costs.commission_currency)

    @property
    def direction(self) -> Signal:
        return self.intent.direction

    @property
    def volume(self) -> Decimal:
        return self.intent.volume

    @property
    def volume_units(self) -> str:
        return self.intent.volume_units

    @property
    def proposed_entry(self) -> Decimal:
        return self.intent.entry

    @property
    def protective_stop(self) -> Decimal:
        return self.intent.protective_stop


def simulate_fill(intent: SimulatedOrderIntent, series: HistoricalSeries, *,
                  window: FillWindow, costs: FillCostPolicy) -> FillOutcome:
    """Consider only the first source open strictly after the explicit proposal.

    Price evidence must be available by the inclusive horizon. The open execution
    timestamp is a retrospective model assumption, not a contemporaneous decision.
    """
    _require(type(intent) is SimulatedOrderIntent and type(series) is HistoricalSeries
             and type(window) is FillWindow and type(costs) is FillCostPolicy)
    try:
        SimulatedOrderIntent.__post_init__(intent)
        HistoricalSeries.__post_init__(series)
        FillWindow.__post_init__(window)
        FillCostPolicy.__post_init__(costs)
    except (ValueError, TypeError, AttributeError, DecimalException):
        raise ValueError("Invalid simulated fill data.") from None
    common = dict(intent=intent, window=window, costs=costs, source_symbol=series.symbol,
                  source_timeframe=series.timeframe, source_price_basis=series.price_basis)

    def no_fill(reason):
        return FillOutcome(status=FillStatus.NO_FILL, reason=reason, fill=None, **common)

    reason = _policy_reason(intent, series.symbol, series.price_basis, window, costs)
    if reason is not None:
        return no_fill(reason)
    # Select before availability filtering: an unavailable first bar must never be skipped.
    selected = next((bar for bar in series.bars if bar.open_at > intent.proposed_at), None)
    if selected is None:
        return no_fill(FillReason.NO_ELIGIBLE_BAR)
    if selected.open_at > window.end_at:
        return no_fill(FillReason.BAR_OUTSIDE_HORIZON)
    if selected.available_at > window.end_at:
        return no_fill(FillReason.EVIDENCE_UNAVAILABLE)
    try:
        side, price, adjustment, fee = _prices_and_fee(intent, costs, selected.open)
    except DecimalException:
        return no_fill(FillReason.UNSUPPORTED_ARITHMETIC)
    reason = _price_reason(intent, selected.open, side, price)
    if reason is not None:
        return no_fill(reason)
    fill = SimulatedFill(
        execution_at=selected.open_at, evidence_close_at=selected.close_at,
        evidence_available_at=selected.available_at, source_open_price=selected.open,
        source_provenance=selected.provenance, execution_price_basis=_execution_basis(intent),
        side_open_price=side, fill_price=price, spread_price_adjustment=adjustment,
        slippage=costs.adverse_slippage, commission_fee=fee, commission_currency=costs.commission_currency,
    )
    return FillOutcome(status=FillStatus.FILLED, reason=FillReason.NEXT_ELIGIBLE_OPEN, fill=fill, **common)
