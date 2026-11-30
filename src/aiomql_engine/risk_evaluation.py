"""Pure single-instrument loss estimates and simulation-only volume sizing."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import (
    Context, Decimal, DecimalException, DivisionByZero, Inexact,
    InvalidOperation, Overflow, ROUND_DOWN, Rounded, Underflow,
)
from enum import StrEnum

from .historical_bars import PriceBasis
from .strategy_signals import Signal, StrategyDecision


__all__ = [
    "RiskPolicy", "AccountRiskSnapshot", "InstrumentRiskMetadata", "ProposedTradeRisk",
    "RiskDecision", "RiskStatus", "RiskReason", "RiskLimitation", "LossModel", "evaluate_risk",
]


class RiskStatus(StrEnum):
    APPROVED_FOR_SIMULATION = "APPROVED_FOR_SIMULATION"
    REJECTED = "REJECTED"


class RiskReason(StrEnum):
    WITHIN_LIMITS = "WITHIN_LIMITS"
    HOLD_SIGNAL = "HOLD_SIGNAL"
    SCOPE_MISMATCH = "SCOPE_MISMATCH"
    STALE_ACCOUNT = "STALE_ACCOUNT"
    STALE_INSTRUMENT = "STALE_INSTRUMENT"
    STALE_SIGNAL = "STALE_SIGNAL"
    MISSING_EXPOSURE = "MISSING_EXPOSURE"
    UNSUPPORTED_LOSS_MODEL = "UNSUPPORTED_LOSS_MODEL"
    MISSING_CONVERSION = "MISSING_CONVERSION"
    CONTRADICTORY_CONVERSION = "CONTRADICTORY_CONVERSION"
    INVALID_STOP = "INVALID_STOP"
    NO_RISK_BUDGET = "NO_RISK_BUDGET"
    TOTAL_RISK_LIMIT = "TOTAL_RISK_LIMIT"
    VOLUME_BELOW_MINIMUM = "VOLUME_BELOW_MINIMUM"
    UNSUPPORTED_ARITHMETIC = "UNSUPPORTED_ARITHMETIC"


class LossModel(StrEnum):
    LINEAR_PRICE_DISTANCE = "LINEAR_PRICE_DISTANCE"
    INVERSE_PRICE = "INVERSE_PRICE"  # Recognized, conservatively unsupported in v1.


class RiskLimitation(StrEnum):
    EXCLUDES_SPREAD_FEES_SLIPPAGE_GAPS = "EXCLUDES_SPREAD_FEES_SLIPPAGE_GAPS"
    FIXED_CALLER_CONVERSION = "FIXED_CALLER_CONVERSION"
    NO_MARGIN_OR_PORTFOLIO_MODEL = "NO_MARGIN_OR_PORTFOLIO_MODEL"


_LIMITATIONS = tuple(RiskLimitation)


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError("Invalid risk evaluation data.")


def _text(value: str) -> None:
    _require(type(value) is str and bool(value) and value == value.strip())


def _currency(value: str) -> None:
    _require(type(value) is str and len(value) == 3 and all("A" <= char <= "Z" for char in value))


def _utc(value: datetime) -> None:
    _require(type(value) is datetime and value.tzinfo is timezone.utc)


def _validity(observed_at: datetime, valid_until: datetime) -> None:
    _utc(observed_at)
    _utc(valid_until)
    _require(observed_at <= valid_until)


def _finite(value: Decimal) -> None:
    _require(type(value) is Decimal and value.is_finite())


def _input_decimal(value: Decimal, *, positive: bool = False) -> None:
    _finite(value)
    parts = value.as_tuple()
    # An explicit finite domain makes every money operation exact at precision 256.
    _require(len(parts.digits) <= 34 and -18 <= parts.exponent <= 18)
    _require(value > 0 if positive else value >= 0)


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskPolicy:
    max_trade_risk: Decimal
    max_trade_fraction: Decimal
    max_total_risk: Decimal
    max_signal_age: timedelta

    def __post_init__(self) -> None:
        _require(type(self) is RiskPolicy)
        for value in (self.max_trade_risk, self.max_trade_fraction, self.max_total_risk):
            _input_decimal(value, positive=True)
        _require(self.max_trade_fraction <= Decimal(1))
        _require(type(self.max_signal_age) is timedelta and self.max_signal_age >= timedelta(0))


@dataclass(frozen=True, slots=True, kw_only=True)
class AccountRiskSnapshot:
    """Complete caller-asserted risk totals for one account/instrument scope."""

    symbol: str
    currency: str
    equity: Decimal
    available_risk_budget: Decimal
    existing_risk: Decimal | None
    pending_risk: Decimal | None
    exposure_complete: bool
    observed_at: datetime
    valid_until: datetime

    def __post_init__(self) -> None:
        _require(type(self) is AccountRiskSnapshot)
        _text(self.symbol)
        _currency(self.currency)
        _input_decimal(self.equity, positive=True)
        _input_decimal(self.available_risk_budget)
        for value in (self.existing_risk, self.pending_risk):
            if value is not None:
                _input_decimal(value)
        _require(type(self.exposure_complete) is bool)
        _validity(self.observed_at, self.valid_until)


@dataclass(frozen=True, slots=True, kw_only=True)
class InstrumentRiskMetadata:
    """Explicit linear loss conversion and minimum-origin volume grid."""

    symbol: str
    price_basis: PriceBasis
    loss_model: LossModel
    loss_currency: str
    conversion_currency: str
    loss_per_price_unit_per_volume: Decimal | None
    conversion_to_account: Decimal | None
    volume_min: Decimal
    volume_max: Decimal
    volume_step: Decimal
    observed_at: datetime
    valid_until: datetime

    def __post_init__(self) -> None:
        _require(type(self) is InstrumentRiskMetadata)
        _text(self.symbol)
        _require(type(self.price_basis) is PriceBasis and type(self.loss_model) is LossModel)
        _currency(self.loss_currency)
        _currency(self.conversion_currency)
        for value in (self.loss_per_price_unit_per_volume, self.conversion_to_account):
            if value is not None:
                _input_decimal(value, positive=True)
        for value in (self.volume_min, self.volume_max, self.volume_step):
            _input_decimal(value, positive=True)
        _require(self.volume_max >= self.volume_min)
        _validity(self.observed_at, self.valid_until)


@dataclass(frozen=True, slots=True, kw_only=True)
class ProposedTradeRisk:
    """Research proposal only, with no order or execution representation."""

    decision: StrategyDecision
    entry: Decimal
    stop: Decimal

    def __post_init__(self) -> None:
        _require(type(self) is ProposedTradeRisk and type(self.decision) is StrategyDecision)
        StrategyDecision.__post_init__(self.decision)
        _input_decimal(self.entry, positive=True)
        _input_decimal(self.stop, positive=True)


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskDecision:
    """Offline estimate, never an execution permission; rejections carry no sizing."""

    status: RiskStatus
    reason: RiskReason
    assessed_at: datetime
    symbol: str
    account_currency: str
    research_signal: Signal
    allowed_risk: Decimal | None
    loss_per_volume: Decimal | None
    simulation_volume: Decimal | None
    trade_risk: Decimal | None
    projected_total_risk: Decimal | None
    limitations: tuple[RiskLimitation, ...] = _LIMITATIONS
    schema_version: int = 1

    def __post_init__(self) -> None:
        _require(type(self) is RiskDecision)
        _require(type(self.schema_version) is int and self.schema_version == 1)
        _require(type(self.status) is RiskStatus and type(self.reason) is RiskReason)
        _utc(self.assessed_at)
        _text(self.symbol)
        _currency(self.account_currency)
        _require(type(self.research_signal) is Signal)
        _require(type(self.limitations) is tuple and self.limitations == _LIMITATIONS
                 and all(type(value) is RiskLimitation for value in self.limitations))
        values = (self.allowed_risk, self.loss_per_volume, self.simulation_volume,
                  self.trade_risk, self.projected_total_risk)
        if self.status is RiskStatus.REJECTED:
            _require(self.reason is not RiskReason.WITHIN_LIMITS)
            _require(all(value is None for value in values))
        else:
            _require(self.reason is RiskReason.WITHIN_LIMITS and self.research_signal in (Signal.BUY, Signal.SELL))
            for value in values:
                _finite(value)
                _require(value > 0)
            _require(self.trade_risk <= self.allowed_risk and self.projected_total_risk >= self.trade_risk)
            try:
                product = _context().multiply(self.loss_per_volume, self.simulation_volume)
            except DecimalException:
                raise ValueError("Invalid risk evaluation data.") from None
            _require(self.trade_risk == product)


def _context() -> Context:
    # Input bounds cover all intermediate sums/products and integral quotients.
    # No inexact result (even a discarded zero digit) is accepted silently.
    return Context(prec=256, rounding=ROUND_DOWN, Emin=-999, Emax=999, capitals=1,
                   clamp=0, flags=[], traps=[InvalidOperation, DivisionByZero, Overflow,
                                            Underflow, Inexact, Rounded])


def evaluate_risk(*, trade: ProposedTradeRisk, account: AccountRiskSnapshot,
                  instrument: InstrumentRiskMetadata, policy: RiskPolicy,
                  assessed_at: datetime) -> RiskDecision:
    """Return a deterministic loss estimate and maximum affordable grid volume.

    Structural invalidity raises ValueError before calculation. Valid but unsafe,
    incomplete, stale or unsupported proposals receive REJECTED without sizing data.
    """
    _require(type(trade) is ProposedTradeRisk and type(account) is AccountRiskSnapshot
             and type(instrument) is InstrumentRiskMetadata and type(policy) is RiskPolicy)
    try:
        _utc(assessed_at)
        ProposedTradeRisk.__post_init__(trade)
        AccountRiskSnapshot.__post_init__(account)
        InstrumentRiskMetadata.__post_init__(instrument)
        RiskPolicy.__post_init__(policy)
    except (ValueError, TypeError, AttributeError, DecimalException):
        raise ValueError("Invalid risk evaluation data.") from None

    common = dict(assessed_at=assessed_at, symbol=trade.decision.symbol,
                  account_currency=account.currency, research_signal=trade.decision.signal)

    def reject(reason: RiskReason) -> RiskDecision:
        return RiskDecision(status=RiskStatus.REJECTED, reason=reason,
                            allowed_risk=None, loss_per_volume=None, simulation_volume=None,
                            trade_risk=None, projected_total_risk=None, **common)

    if trade.decision.signal is Signal.HOLD:
        return reject(RiskReason.HOLD_SIGNAL)
    if (trade.decision.symbol != account.symbol or trade.decision.symbol != instrument.symbol
            or trade.decision.price_basis is not instrument.price_basis
            or instrument.conversion_currency != account.currency):
        return reject(RiskReason.SCOPE_MISMATCH)
    if not account.observed_at <= assessed_at <= account.valid_until:
        return reject(RiskReason.STALE_ACCOUNT)
    if not instrument.observed_at <= assessed_at <= instrument.valid_until:
        return reject(RiskReason.STALE_INSTRUMENT)
    if (trade.decision.as_of > assessed_at
            or assessed_at - trade.decision.as_of > policy.max_signal_age
            or assessed_at - trade.decision.decision_at > policy.max_signal_age):
        return reject(RiskReason.STALE_SIGNAL)
    if not account.exposure_complete or account.existing_risk is None or account.pending_risk is None:
        return reject(RiskReason.MISSING_EXPOSURE)
    if instrument.loss_model is not LossModel.LINEAR_PRICE_DISTANCE:
        return reject(RiskReason.UNSUPPORTED_LOSS_MODEL)
    if instrument.loss_per_price_unit_per_volume is None or instrument.conversion_to_account is None:
        return reject(RiskReason.MISSING_CONVERSION)
    if instrument.loss_currency == account.currency and instrument.conversion_to_account != Decimal(1):
        return reject(RiskReason.CONTRADICTORY_CONVERSION)
    if ((trade.decision.signal is Signal.BUY and trade.stop >= trade.entry)
            or (trade.decision.signal is Signal.SELL and trade.stop <= trade.entry)):
        return reject(RiskReason.INVALID_STOP)
    if account.available_risk_budget == 0:
        return reject(RiskReason.NO_RISK_BUDGET)

    try:
        context = _context()
        existing = context.add(account.existing_risk, account.pending_risk)
        headroom = context.subtract(policy.max_total_risk, existing)
        if headroom <= 0:
            return reject(RiskReason.TOTAL_RISK_LIMIT)
        allowed = min(account.available_risk_budget, policy.max_trade_risk,
                      context.multiply(account.equity, policy.max_trade_fraction), headroom)
        distance = context.subtract(trade.entry, trade.stop).copy_abs()
        loss = context.multiply(context.multiply(distance, instrument.loss_per_price_unit_per_volume),
                                instrument.conversion_to_account)
        minimum_risk = context.multiply(loss, instrument.volume_min)
        if minimum_risk > allowed:
            return reject(RiskReason.VOLUME_BELOW_MINIMUM)
        # Positive divide_int is floor division, without first rounding a ratio.
        budget_steps = context.divide_int(context.subtract(allowed, minimum_risk),
                                          context.multiply(loss, instrument.volume_step))
        maximum_steps = context.divide_int(context.subtract(instrument.volume_max, instrument.volume_min),
                                           instrument.volume_step)
        volume = context.add(instrument.volume_min,
                             context.multiply(min(budget_steps, maximum_steps), instrument.volume_step))
        risk = context.multiply(loss, volume)
        projected = context.add(existing, risk)
        if (not instrument.volume_min <= volume <= instrument.volume_max
                or risk > allowed or projected > policy.max_total_risk):
            return reject(RiskReason.UNSUPPORTED_ARITHMETIC)
        return RiskDecision(status=RiskStatus.APPROVED_FOR_SIMULATION, reason=RiskReason.WITHIN_LIMITS,
                            allowed_risk=allowed, loss_per_volume=loss, simulation_volume=volume,
                            trade_risk=risk, projected_total_risk=projected, **common)
    except DecimalException:
        return reject(RiskReason.UNSUPPORTED_ARITHMETIC)
