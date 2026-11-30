"""Pure single-position cash/P&L accounting for explicit A65 filled evidence."""

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import (
    Context, Decimal, DecimalException, DivisionByZero, Inexact,
    InvalidOperation, Overflow, ROUND_DOWN, Rounded, Underflow,
)
from enum import StrEnum

from .historical_bars import PriceBasis
from .risk_evaluation import InstrumentRiskMetadata, LossModel
from .simulated_fills import FillOutcome, FillStatus
from .strategy_signals import Signal


__all__ = [
    "PortfolioScope", "AccountingFill", "ValuationMark", "SimulatedPosition", "PortfolioSnapshot",
    "AccountingAction", "ValuationStatus", "ValuationReason", "PortfolioLimitation", "account_portfolio",
]


class AccountingAction(StrEnum):
    OPEN = "OPEN"
    CLOSE = "CLOSE"


class ValuationStatus(StrEnum):
    FLAT = "FLAT"
    VALUED = "VALUED"
    UNVALUED = "UNVALUED"


class ValuationReason(StrEnum):
    NO_OPEN_POSITION = "NO_OPEN_POSITION"
    LIQUIDATION_MARK = "LIQUIDATION_MARK"
    MISSING_MARK = "MISSING_MARK"
    UNAVAILABLE_MARK = "UNAVAILABLE_MARK"
    WRONG_BASIS = "WRONG_BASIS"
    MARK_BEFORE_LATEST_FILL = "MARK_BEFORE_LATEST_FILL"


class PortfolioLimitation(StrEnum):
    POST_FILL_RISK_UNVALIDATED = "POST_FILL_RISK_UNVALIDATED"
    CALLER_ASSERTED_ACCOUNT_AND_HISTORY = "CALLER_ASSERTED_ACCOUNT_AND_HISTORY"
    NO_AUTHENTICATED_FILL_IDENTITY = "NO_AUTHENTICATED_FILL_IDENTITY"
    FIXED_LINEAR_CONVERSION = "FIXED_LINEAR_CONVERSION"
    NO_FINANCING_SWAP_TAX_CORPORATE_ACTIONS = "NO_FINANCING_SWAP_TAX_CORPORATE_ACTIONS"
    GROSS_MARK_EXCLUDES_FUTURE_FEES = "GROSS_MARK_EXCLUDES_FUTURE_FEES"


_LIMITATIONS = tuple(PortfolioLimitation)
_UNVALUED_REASONS = (
    ValuationReason.MISSING_MARK, ValuationReason.UNAVAILABLE_MARK,
    ValuationReason.WRONG_BASIS, ValuationReason.MARK_BEFORE_LATEST_FILL,
)


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError("Invalid simulated portfolio data.")


def _utc(value: datetime) -> None:
    _require(type(value) is datetime and value.tzinfo is timezone.utc)


def _text(value: str) -> None:
    _require(type(value) is str and bool(value) and value == value.strip())


def _currency(value: str) -> None:
    _require(type(value) is str and len(value) == 3 and all("A" <= char <= "Z" for char in value))


def _finite(value: Decimal) -> None:
    _require(type(value) is Decimal and value.is_finite())


def _context() -> Context:
    return Context(prec=256, rounding=ROUND_DOWN, Emin=-999, Emax=999, capitals=1,
                   clamp=0, flags=[], traps=[InvalidOperation, DivisionByZero, Overflow,
                                            Underflow, Inexact, Rounded])


@dataclass(frozen=True, slots=True, kw_only=True)
class PortfolioScope:
    """Caller-declared flat start, complete-history boundary and fixed money units."""

    account_scope: str
    account_currency: str
    initial_balance: Decimal
    initial_at: datetime
    initially_flat: bool
    history_complete_through: datetime
    instrument: InstrumentRiskMetadata
    volume_units: str
    provenance: str

    def __post_init__(self) -> None:
        _require(type(self) is PortfolioScope)
        for value in (self.account_scope, self.volume_units, self.provenance):
            _text(value)
        _currency(self.account_currency)
        _finite(self.initial_balance)
        parts = self.initial_balance.as_tuple()
        _require(self.initial_balance >= 0 and len(parts.digits) <= 34 and -18 <= parts.exponent <= 18)
        _utc(self.initial_at)
        _utc(self.history_complete_through)
        _require(self.initial_at <= self.history_complete_through)
        _require(type(self.initially_flat) is bool and self.initially_flat)
        _require(type(self.instrument) is InstrumentRiskMetadata)
        InstrumentRiskMetadata.__post_init__(self.instrument)
        metadata = self.instrument
        _require(metadata.loss_model is LossModel.LINEAR_PRICE_DISTANCE)
        _require(metadata.loss_per_price_unit_per_volume is not None and metadata.conversion_to_account is not None)
        _require(metadata.conversion_currency == self.account_currency)
        _require(metadata.loss_currency != self.account_currency or metadata.conversion_to_account == Decimal(1))
        _require(metadata.observed_at <= self.initial_at <= metadata.valid_until)


@dataclass(frozen=True, slots=True, kw_only=True)
class AccountingFill:
    """Explicit accounting role for a fully validated A65 FILLED outcome."""

    outcome: FillOutcome
    action: AccountingAction
    account_scope: str

    def __post_init__(self) -> None:
        _require(type(self) is AccountingFill and type(self.outcome) is FillOutcome)
        FillOutcome.__post_init__(self.outcome)
        _require(self.outcome.status is FillStatus.FILLED)
        _require(type(self.action) is AccountingAction)
        _text(self.account_scope)


@dataclass(frozen=True, slots=True, kw_only=True)
class ValuationMark:
    """Caller-supplied dated liquidation-side price assertion, not a broker quote."""

    symbol: str
    price_basis: PriceBasis
    price: Decimal
    observed_at: datetime
    available_at: datetime
    provenance: str

    def __post_init__(self) -> None:
        _require(type(self) is ValuationMark)
        _text(self.symbol)
        _text(self.provenance)
        _require(type(self.price_basis) is PriceBasis)
        _finite(self.price)
        _require(self.price > 0)
        _utc(self.observed_at)
        _utc(self.available_at)
        _require(self.observed_at <= self.available_at)


@dataclass(frozen=True, slots=True, kw_only=True)
class SimulatedPosition:
    direction: Signal
    volume: Decimal
    entry_price: Decimal
    opened_at: datetime
    entry_evidence_available_at: datetime

    def __post_init__(self) -> None:
        _require(type(self) is SimulatedPosition and type(self.direction) is Signal)
        _require(self.direction in (Signal.BUY, Signal.SELL))
        for value in (self.volume, self.entry_price):
            _finite(value)
            _require(value > 0)
        _utc(self.opened_at)
        _utc(self.entry_evidence_available_at)
        _require(self.opened_at <= self.entry_evidence_available_at)


def _money_key(metadata):
    return (metadata.symbol, metadata.price_basis, metadata.loss_model, metadata.loss_currency,
            metadata.conversion_currency, metadata.loss_per_price_unit_per_volume,
            metadata.conversion_to_account, metadata.volume_min, metadata.volume_max, metadata.volume_step)


def _known_fills(scope, fills, as_of):
    _require(type(fills) is tuple)
    _utc(as_of)
    _require(scope.initial_at <= as_of <= scope.history_complete_through)
    _require(as_of <= scope.instrument.valid_until)
    known = []
    previous_execution = previous_proposal = None
    for item in fills:
        _require(type(item) is AccountingFill)
        AccountingFill.__post_init__(item)
        outcome = item.outcome
        selected = outcome.fill
        _require(item.account_scope == scope.account_scope)
        _require(outcome.intent.risk_decision.account_currency == scope.account_currency
                 and selected.commission_currency == scope.account_currency)
        _require(outcome.volume_units == scope.volume_units)
        _require(_money_key(outcome.intent.evidence.instrument) == _money_key(scope.instrument))
        _require(outcome.intent.proposed_at >= scope.initial_at)
        # Reject ties and non-increasing proposals, including a reused intent's proposal time.
        _require(previous_execution is None or previous_execution < selected.execution_at)
        _require(previous_proposal is None or previous_proposal < outcome.intent.proposed_at)
        previous_execution, previous_proposal = selected.execution_at, outcome.intent.proposed_at
        if selected.execution_at <= as_of:
            # A known past execution with incomplete evidence cannot be inferred flat.
            _require(selected.evidence_available_at <= as_of and outcome.window.end_at <= as_of)
            known.append(item)
    return tuple(known)


def _pnl(scope, context, direction, entry, exit_price, volume):
    difference = (context.subtract(exit_price, entry) if direction is Signal.BUY
                  else context.subtract(entry, exit_price))
    amount = context.multiply(context.multiply(difference, volume), scope.instrument.loss_per_price_unit_per_volume)
    return context.multiply(amount, scope.instrument.conversion_to_account)


def _replay(scope, fills):
    context = _context()
    position = None
    gross = fees = Decimal(0)
    for item in fills:
        outcome, fill = item.outcome, item.outcome.fill
        if item.action is AccountingAction.OPEN:
            _require(position is None)  # No scaling, simultaneous hedge or implicit reversal.
            position = SimulatedPosition(direction=outcome.direction, volume=outcome.volume,
                entry_price=fill.fill_price, opened_at=fill.execution_at,
                entry_evidence_available_at=fill.evidence_available_at)
        else:
            _require(position is not None and outcome.direction is not position.direction)
            _require(outcome.volume <= position.volume)
            gross = context.add(gross, _pnl(scope, context, position.direction,
                                           position.entry_price, fill.fill_price, outcome.volume))
            remaining = context.subtract(position.volume, outcome.volume)
            position = None if remaining == 0 else replace(position, volume=remaining)
        fees = context.add(fees, fill.commission_fee)
    net = context.subtract(gross, fees)
    balance = context.add(scope.initial_balance, net)
    return position, gross, fees, net, balance


def _valuation(scope, position, as_of, last_execution, mark):
    if mark is not None:
        _require(type(mark) is ValuationMark)
        ValuationMark.__post_init__(mark)
        _require(mark.symbol == scope.instrument.symbol)
    if position is None:
        return ValuationStatus.FLAT, ValuationReason.NO_OPEN_POSITION, None, Decimal(0)
    if mark is None:
        return ValuationStatus.UNVALUED, ValuationReason.MISSING_MARK, None, None
    if mark.observed_at > as_of or mark.available_at > as_of:
        return ValuationStatus.UNVALUED, ValuationReason.UNAVAILABLE_MARK, None, None
    if mark.observed_at < last_execution:
        return ValuationStatus.UNVALUED, ValuationReason.MARK_BEFORE_LATEST_FILL, None, None
    required = PriceBasis.BID if position.direction is Signal.BUY else PriceBasis.ASK
    if mark.price_basis is not required:
        return ValuationStatus.UNVALUED, ValuationReason.WRONG_BASIS, None, None
    unrealized = _pnl(scope, _context(), position.direction, position.entry_price, mark.price, position.volume)
    return ValuationStatus.VALUED, ValuationReason.LIQUIDATION_MARK, mark, unrealized


@dataclass(frozen=True, slots=True, kw_only=True)
class PortfolioSnapshot:
    scope: PortfolioScope
    as_of: datetime
    processed_fills: tuple[AccountingFill, ...]
    balance: Decimal
    realized_gross_pnl: Decimal
    charged_fees: Decimal
    realized_net_pnl: Decimal
    position: SimulatedPosition | None
    unrealized_pnl: Decimal | None
    equity: Decimal | None
    valuation_status: ValuationStatus
    valuation_reason: ValuationReason
    mark: ValuationMark | None
    limitations: tuple[PortfolioLimitation, ...] = _LIMITATIONS
    schema_version: int = 1
    simulation_only: bool = True
    broker_execution_authorized: bool = False
    post_fill_risk_validated: bool = False

    def __post_init__(self) -> None:
        _require(type(self) is PortfolioSnapshot and type(self.scope) is PortfolioScope)
        _require(type(self.schema_version) is int and self.schema_version == 1)
        _require(type(self.simulation_only) is bool and self.simulation_only)
        _require(type(self.broker_execution_authorized) is bool and not self.broker_execution_authorized)
        _require(type(self.post_fill_risk_validated) is bool and not self.post_fill_risk_validated)
        _require(type(self.valuation_status) is ValuationStatus and type(self.valuation_reason) is ValuationReason)
        _require(type(self.limitations) is tuple and self.limitations == _LIMITATIONS
                 and all(type(value) is PortfolioLimitation for value in self.limitations))
        PortfolioScope.__post_init__(self.scope)
        known = _known_fills(self.scope, self.processed_fills, self.as_of)
        _require(len(known) == len(self.processed_fills))
        for value in (self.balance, self.realized_gross_pnl, self.charged_fees, self.realized_net_pnl):
            _finite(value)
        _require(self.charged_fees >= 0)
        if self.position is not None:
            _require(type(self.position) is SimulatedPosition)
            SimulatedPosition.__post_init__(self.position)
        try:
            position, gross, fees, net, balance = _replay(self.scope, known)
            _require((self.position, self.realized_gross_pnl, self.charged_fees, self.realized_net_pnl, self.balance)
                     == (position, gross, fees, net, balance))
            if self.valuation_status is ValuationStatus.UNVALUED:
                _require(position is not None and self.valuation_reason in _UNVALUED_REASONS)
                _require(self.mark is None and self.unrealized_pnl is None and self.equity is None)
            else:
                last = known[-1].outcome.fill.execution_at if known else self.scope.initial_at
                status, reason, mark, unrealized = _valuation(self.scope, position, self.as_of, last, self.mark)
                _require((self.valuation_status, self.valuation_reason, self.mark) == (status, reason, mark))
                _finite(self.unrealized_pnl)
                _finite(self.equity)
                _require(self.unrealized_pnl == unrealized and self.equity == _context().add(balance, unrealized))
        except DecimalException:
            raise ValueError("Invalid simulated portfolio data.") from None

    @property
    def processed_fill_count(self) -> int:
        return len(self.processed_fills)

    @property
    def initial_balance(self) -> Decimal:
        return self.scope.initial_balance

    @property
    def account_scope(self) -> str:
        return self.scope.account_scope

    @property
    def account_currency(self) -> str:
        return self.scope.account_currency

    @property
    def symbol(self) -> str:
        return self.scope.instrument.symbol

    @property
    def valuation_at(self) -> datetime | None:
        return self.mark.observed_at if self.mark is not None else None

    @property
    def valuation_basis(self) -> PriceBasis | None:
        return self.mark.price_basis if self.mark is not None else None


def account_portfolio(scope: PortfolioScope, fills: tuple[AccountingFill, ...], *,
                      as_of: datetime, mark: ValuationMark | None) -> PortfolioSnapshot:
    """Replay supplied fills through an explicit knowledge cutoff; never infer fills.

    Invalid/ambiguous history or unsupported arithmetic rejects without a snapshot.
    An open position lacking a usable liquidation mark has unknown unrealized/equity.
    """
    _require(type(scope) is PortfolioScope and type(fills) is tuple
             and (mark is None or type(mark) is ValuationMark))
    try:
        PortfolioScope.__post_init__(scope)
        known = _known_fills(scope, fills, as_of)
        position, gross, fees, net, balance = _replay(scope, known)
        last = known[-1].outcome.fill.execution_at if known else scope.initial_at
        status, reason, usable, unrealized = _valuation(scope, position, as_of, last, mark)
        equity = None if unrealized is None else _context().add(balance, unrealized)
        return PortfolioSnapshot(scope=scope, as_of=as_of, processed_fills=known, balance=balance,
            realized_gross_pnl=gross, charged_fees=fees, realized_net_pnl=net, position=position,
            unrealized_pnl=unrealized, equity=equity, valuation_status=status, valuation_reason=reason, mark=usable)
    except (ValueError, TypeError, AttributeError, DecimalException):
        raise ValueError("Invalid simulated portfolio data.") from None
