"""Conservative original-stop exposure in a declared closed simulation universe.

Uses A77.1a ownership, actual opening fill E, original stop S, current mark M,
remaining Q and explicit fixed F/C. LONG distances are max(E-S,0),max(M-S,0);
SHORT distances max(S-E,0),max(S-M,0). Multiply each by Q*F*C, retain the maximum.
This is not post-fill approval or a bound on gap/fee/slippage losses. No broker
stop installation, source authentication, account valuation or risk replay occurs.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import (
    Context, Decimal, DecimalException, DivisionByZero, Inexact,
    InvalidOperation, Overflow, ROUND_DOWN, Rounded, Underflow,
)
from enum import StrEnum

from .historical_bars import PriceBasis
from .risk_evaluation import InstrumentRiskMetadata, LossModel
from .simulated_portfolio import PortfolioSnapshot, ValuationMark, ValuationStatus, ValuationReason
from .stop_ownership import StopOwnershipResult, StopOwnershipStatus, reconstruct_open_stop
from .strategy_signals import Signal

__all__ = ['ExposureStatus', 'ExposureReason', 'ExposureAssessment', 'derive_exposure']


class ExposureStatus(StrEnum):
    FLAT = 'FLAT'
    DECLARED_MODEL = 'DECLARED_MODEL'
    UNKNOWN = 'UNKNOWN'


class ExposureReason(StrEnum):
    FLAT_COMPLETE_LEDGER = 'FLAT_COMPLETE_LEDGER'
    ORIGINAL_STOP_MODEL = 'ORIGINAL_STOP_MODEL'
    OWNERSHIP_UNKNOWN = 'OWNERSHIP_UNKNOWN'
    PENDING_UNCERTAINTY = 'PENDING_UNCERTAINTY'
    MISSING_CONVERSION = 'MISSING_CONVERSION'
    STALE_INSTRUMENT = 'STALE_INSTRUMENT'
    STALE_STATE = 'STALE_STATE'
    MISSING_MARK = 'MISSING_MARK'
    STALE_MARK = 'STALE_MARK'
    UNVALUED_STATE = 'UNVALUED_STATE'
    UNSUPPORTED_ARITHMETIC = 'UNSUPPORTED_ARITHMETIC'


def _require(condition):
    if not condition:
        raise ValueError('Invalid simulation exposure data.')


def _utc(value):
    _require(type(value) is datetime and value.tzinfo is timezone.utc)


def _unknown(reason, support=None):
    return ExposureStatus.UNKNOWN, reason, None, None, None, support


def _estimates(value):
    snapshot, metadata, ownership = value.snapshot, value.instrument, value.ownership
    scope = ownership.scope
    fixed = scope.instrument
    names = ('symbol', 'price_basis', 'loss_model', 'loss_currency', 'conversion_currency',
             'volume_min', 'volume_max', 'volume_step')
    _require(metadata.loss_model is LossModel.LINEAR_PRICE_DISTANCE)
    _require(all(getattr(metadata, name) == getattr(fixed, name) for name in names))
    _require(metadata.conversion_currency == scope.account_currency)
    for name in ('loss_per_price_unit_per_volume', 'conversion_to_account'):
        actual = getattr(metadata, name)
        _require(actual is None or actual == getattr(fixed, name))
    _require(metadata.observed_at <= value.instrument_available_at <= value.assessed_at)
    _require(value.portfolio_observed_at <= value.portfolio_available_at <= value.assessed_at)
    _require(snapshot.as_of <= value.assessed_at)
    _require(type(snapshot.valuation_status) is ValuationStatus and type(snapshot.valuation_reason) is ValuationReason)
    mark = snapshot.mark
    if mark is not None:
        _require(type(mark) is ValuationMark)
        ValuationMark.__post_init__(mark)
        _require(mark.symbol == scope.instrument.symbol and mark.available_at <= snapshot.as_of)
    R = ExposureReason
    if ownership.status is StopOwnershipStatus.UNKNOWN:
        return _unknown(R.OWNERSHIP_UNKNOWN)
    state_times = [t for item in snapshot.processed_fills
                   for t in (item.outcome.window.end_at, item.outcome.fill.evidence_available_at)]
    if mark is not None:
        state_times.append(mark.available_at)
    # A68.1: observation, not merely later publication, covers actual state support.
    _require(not state_times or max(state_times) <= value.portfolio_observed_at)
    support = max([value.instrument_available_at, *state_times])
    if snapshot.as_of != value.assessed_at:
        return _unknown(R.STALE_STATE, support)
    if value.pending_clear is not True:
        return _unknown(R.PENDING_UNCERTAINTY, support)
    if value.factor is None or value.conversion is None:
        return _unknown(R.MISSING_CONVERSION, support)
    if value.assessed_at > metadata.valid_until:
        return _unknown(R.STALE_INSTRUMENT, support)
    if ownership.status is StopOwnershipStatus.FLAT:
        _require(snapshot.position is None and mark is None and snapshot.valuation_status is ValuationStatus.FLAT
                 and snapshot.valuation_reason is ValuationReason.NO_OPEN_POSITION)
        return ExposureStatus.FLAT, R.FLAT_COMPLETE_LEDGER, Decimal(0), Decimal(0), Decimal(0), support
    if mark is None:
        return _unknown(R.MISSING_MARK, support)
    required = PriceBasis.BID if ownership.direction is Signal.BUY else PriceBasis.ASK
    _require(mark.price_basis is required)
    if snapshot.valuation_status is not ValuationStatus.VALUED or snapshot.valuation_reason is not ValuationReason.LIQUIDATION_MARK:
        return _unknown(R.UNVALUED_STATE, support)
    if (value.assessed_at - mark.observed_at > value.max_mark_age
            or mark.observed_at < snapshot.processed_fills[-1].outcome.fill.execution_at):
        return _unknown(R.STALE_MARK, support)
    context = Context(prec=256, rounding=ROUND_DOWN, Emin=-999, Emax=999, capitals=1,
        clamp=0, flags=[], traps=[InvalidOperation, DivisionByZero, Overflow, Underflow, Inexact, Rounded])
    try:
        if ownership.direction is Signal.BUY:
            entry_distance = context.subtract(value.entry_price, value.protective_stop)
            marked_distance = context.subtract(mark.price, value.protective_stop)
        else:
            entry_distance = context.subtract(value.protective_stop, value.entry_price)
            marked_distance = context.subtract(value.protective_stop, mark.price)
        entry_risk, marked_risk = max(entry_distance, Decimal(0)), max(marked_distance, Decimal(0))
        for multiplier in (value.remaining_quantity, value.factor, value.conversion):
            entry_risk = context.multiply(entry_risk, multiplier)
            marked_risk = context.multiply(marked_risk, multiplier)
        _require(entry_risk.is_finite() and marked_risk.is_finite() and entry_risk >= 0 and marked_risk >= 0)
    except DecimalException:
        return _unknown(R.UNSUPPORTED_ARITHMETIC, support)
    return ExposureStatus.DECLARED_MODEL, R.ORIGINAL_STOP_MODEL, entry_risk, marked_risk, max(entry_risk, marked_risk), support


@dataclass(frozen=True, slots=True, kw_only=True)
class ExposureAssessment:
    """Inputs/provenance retained exactly; UNKNOWN has no monetary estimates.

    Freshness uses mark observation age, not delayed publication age. State must
    be calculated at assessed_at. pending_clear is an explicit caller assertion;
    None/False is uncertainty, never zero. Scope history completeness is conditional
    on supplied evidence. Support includes metadata availability; account observation
    floor includes only processed fill/used mark support, preserving the independent
    initial-flat exception. No financial fields or prior approvals are revalidated.
    """

    snapshot: PortfolioSnapshot
    instrument: InstrumentRiskMetadata
    instrument_available_at: datetime
    assessed_at: datetime
    portfolio_observed_at: datetime
    portfolio_available_at: datetime
    max_mark_age: timedelta
    pending_clear: bool | None
    provenance: str
    ownership: StopOwnershipResult = field(init=False)
    status: ExposureStatus = field(init=False)
    reason: ExposureReason = field(init=False)
    entry_risk: Decimal | None = field(init=False)
    marked_risk: Decimal | None = field(init=False)
    existing_risk: Decimal | None = field(init=False)
    support_at: datetime | None = field(init=False)
    schema_version: int = 1
    simulation_only: bool = True
    broker_execution_authorized: bool = False
    post_fill_risk_validated: bool = False

    def __post_init__(self):
        _require(type(self) is ExposureAssessment and type(self.instrument) is InstrumentRiskMetadata)
        _require(type(self.schema_version) is int and self.schema_version == 1)
        _require(type(self.simulation_only) is bool and self.simulation_only)
        _require(type(self.broker_execution_authorized) is bool and not self.broker_execution_authorized)
        _require(type(self.post_fill_risk_validated) is bool and not self.post_fill_risk_validated)
        _require(self.pending_clear is None or type(self.pending_clear) is bool)
        _require(type(self.max_mark_age) is timedelta and self.max_mark_age >= timedelta(0))
        _require(type(self.provenance) is str and bool(self.provenance) and self.provenance == self.provenance.strip())
        for stamp in (self.instrument_available_at, self.assessed_at, self.portfolio_observed_at, self.portfolio_available_at):
            _utc(stamp)
        InstrumentRiskMetadata.__post_init__(self.instrument)
        object.__setattr__(self, 'ownership', reconstruct_open_stop(self.snapshot))
        names = ('status', 'reason', 'entry_risk', 'marked_risk', 'existing_risk', 'support_at')
        for name, value in zip(names, _estimates(self)):
            object.__setattr__(self, name, value)

    @property
    def entry_price(self):
        return None if self.ownership.opening is None else self.ownership.opening.outcome.fill.fill_price

    @property
    def protective_stop(self):
        return self.ownership.protective_stop

    @property
    def remaining_quantity(self):
        return self.ownership.remaining_quantity

    @property
    def mark_price(self):
        return None if self.snapshot.mark is None else self.snapshot.mark.price

    @property
    def factor(self):
        return self.instrument.loss_per_price_unit_per_volume

    @property
    def conversion(self):
        return self.instrument.conversion_to_account

    @property
    def account_currency(self):
        return self.snapshot.scope.account_currency

    @property
    def volume_units(self):
        return self.snapshot.scope.volume_units


def derive_exposure(snapshot: PortfolioSnapshot, *, instrument: InstrumentRiskMetadata,
                    instrument_available_at: datetime, assessed_at: datetime,
                    portfolio_observed_at: datetime, portfolio_available_at: datetime,
                    max_mark_age: timedelta, pending_clear: bool | None,
                    provenance: str) -> ExposureAssessment:
    """Compute exact conservative model exposure, not risk approval or total risk."""
    try:
        return ExposureAssessment(snapshot=snapshot, instrument=instrument,
            instrument_available_at=instrument_available_at, assessed_at=assessed_at,
            portfolio_observed_at=portfolio_observed_at, portfolio_available_at=portfolio_available_at,
            max_mark_age=max_mark_age, pending_clear=pending_clear, provenance=provenance)
    except (ValueError, TypeError, AttributeError, DecimalException, OverflowError):
        raise ValueError('Invalid simulation exposure data.') from None
