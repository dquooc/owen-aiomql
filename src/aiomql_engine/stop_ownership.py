"""Original OPEN stop ownership only; never exposure, valuation or risk approval.

Validate public ledger bindings without replaying A63 approvals, fills, cash/P&L
or marks. COMPLETE_LEDGER_FLAT is conditional on the supplied initially-flat,
complete-history A66 scope; neither labels nor records are authenticated. CLOSE
stops never become active protection. A recovered modeled stop is not a broker
order or a guaranteed loss bound. UNKNOWN carries no active stop or quantity.
"""
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import datetime, timedelta, timezone
from decimal import (
    Context, Decimal, DecimalException, DivisionByZero, Inexact,
    InvalidOperation, Overflow, ROUND_DOWN, Rounded, Underflow,
)
from enum import StrEnum

from .risk_evaluation import AccountRiskSnapshot, InstrumentRiskMetadata, ProposedTradeRisk
from .simulated_intents import SimulatedIntentProposal, SimulatedOrderIntent, SimulationRiskEvidence
from .simulated_fills import FillOutcome, FillStatus, FillReason, FillWindow, SimulatedFill
from .simulated_portfolio import AccountingAction, AccountingFill, PortfolioScope, PortfolioSnapshot, SimulatedPosition
from .historical_bars import PriceBasis
from .strategy_signals import Signal, StrategyDecision

__all__ = ['StopOwnershipStatus', 'StopOwnershipReason', 'StopOwnershipResult', 'reconstruct_open_stop']


class StopOwnershipStatus(StrEnum):
    FLAT = 'FLAT'
    OWNED = 'OWNED'
    UNKNOWN = 'UNKNOWN'


class StopOwnershipReason(StrEnum):
    COMPLETE_LEDGER_FLAT = 'COMPLETE_LEDGER_FLAT'
    ORIGINAL_OPEN_BOUND = 'ORIGINAL_OPEN_BOUND'
    MISSING_OPEN_EVIDENCE = 'MISSING_OPEN_EVIDENCE'
    AMBIGUOUS_OPEN_EVIDENCE = 'AMBIGUOUS_OPEN_EVIDENCE'
    MISSING_PROTECTIVE_STOP = 'MISSING_PROTECTIVE_STOP'
    INCOMPLETE_LEDGER_EVIDENCE = 'INCOMPLETE_LEDGER_EVIDENCE'


def _require(condition):
    if not condition:
        raise ValueError('Invalid stop ownership data.')


def _utc(value):
    _require(type(value) is datetime and value.tzinfo is timezone.utc)


def _text(value):
    _require(type(value) is str and bool(value) and value == value.strip())


def _positive(value):
    _require(type(value) is Decimal and value.is_finite() and value > 0)


def _schema(value):
    _require(type(value.schema_version) is int and value.schema_version == 1)
    _require(type(value.broker_execution_authorized) is bool and not value.broker_execution_authorized)


def _model(value, cls):
    _require(type(value) is cls)
    cls.__post_init__(value)


def _exact(value):
    if type(value) is Decimal:
        return (Decimal, value.as_tuple())
    if is_dataclass(value):
        return (type(value), tuple((f.name, _exact(getattr(value, f.name))) for f in fields(value)))
    return value


def _bound_record(item, scope, as_of):
    """Ownership-relevant public bindings, deliberately not prior-risk reproduction."""
    _require(type(item) is AccountingFill and type(item.action) is AccountingAction)
    _require(item.account_scope == scope.account_scope)
    outcome = item.outcome
    _require(type(outcome) is FillOutcome and outcome.status is FillStatus.FILLED
             and outcome.reason is FillReason.NEXT_ELIGIBLE_OPEN)
    _schema(outcome)
    _require(type(outcome.simulation_only) is bool and outcome.simulation_only)
    _require(type(outcome.post_fill_risk_validated) is bool and not outcome.post_fill_risk_validated)
    if outcome.intent is None or outcome.fill is None:
        return False
    intent, selected = outcome.intent, outcome.fill
    _require(type(intent) is SimulatedOrderIntent)
    _schema(intent)
    _model(selected, SimulatedFill)
    _model(outcome.window, FillWindow)
    proposal, evidence = intent.proposal, intent.evidence
    if proposal is None or evidence is None:
        return False
    _require(type(proposal) is SimulatedIntentProposal and type(proposal.trade) is ProposedTradeRisk)
    _require(type(evidence) is SimulationRiskEvidence)
    if proposal.trade.stop is None:
        # Missing active stop will become UNKNOWN, not a fabricated stop/zero risk.
        _model(proposal.trade.decision, StrategyDecision)
        _positive(proposal.trade.entry); _positive(proposal.volume)
        _text(proposal.volume_units); _utc(proposal.proposed_at)
    else:
        _model(proposal, SimulatedIntentProposal)  # Value validation only, no A63 evaluation.
    _require(_exact(proposal.trade) == _exact(evidence.trade))
    _require(evidence.proposed_at == proposal.proposed_at)
    _utc(evidence.price_assumptions_at)
    _require(evidence.price_assumptions_at <= proposal.proposed_at)
    _text(evidence.research_provenance); _text(evidence.proposal_provenance)
    _require(proposal.volume_units == evidence.volume_units == scope.volume_units)
    _model(evidence.account, AccountRiskSnapshot)
    _model(evidence.instrument, InstrumentRiskMetadata)
    for dated in (evidence.account, evidence.instrument):
        _require(dated.observed_at <= proposal.proposed_at <= dated.valid_until)
    _require(evidence.account.symbol == intent.symbol == outcome.source_symbol == scope.instrument.symbol)
    _require(evidence.account.currency == selected.commission_currency == scope.account_currency)
    names = ('symbol', 'price_basis', 'loss_model', 'loss_currency', 'conversion_currency',
             'loss_per_price_unit_per_volume', 'conversion_to_account', 'volume_min', 'volume_max', 'volume_step')
    _require(all(getattr(evidence.instrument, name) == getattr(scope.instrument, name) for name in names))
    _require(intent.direction in (Signal.BUY, Signal.SELL))
    _require(selected.execution_price_basis is (PriceBasis.ASK if intent.direction is Signal.BUY else PriceBasis.BID))
    _require(type(outcome.source_price_basis) is PriceBasis and outcome.source_price_basis in (PriceBasis.BID, PriceBasis.ASK))
    _require(type(outcome.source_timeframe) is timedelta and outcome.source_timeframe > timedelta(0))
    _require(selected.evidence_close_at - selected.execution_at == outcome.source_timeframe)
    _require(scope.initial_at <= intent.proposed_at < selected.execution_at <= outcome.window.end_at <= as_of)
    _require(outcome.window.start_at == intent.proposed_at and selected.evidence_available_at <= outcome.window.end_at)
    _require(intent.research_at <= intent.proposed_at)
    return True


def _resolve(snapshot):
    _require(type(snapshot) is PortfolioSnapshot)
    _schema(snapshot)
    _require(type(snapshot.simulation_only) is bool and snapshot.simulation_only)
    _require(type(snapshot.post_fill_risk_validated) is bool and not snapshot.post_fill_risk_validated)
    _model(snapshot.scope, PortfolioScope)
    _utc(snapshot.as_of)
    scope = snapshot.scope
    _require(scope.initial_at <= snapshot.as_of <= scope.history_complete_through
             and snapshot.as_of <= scope.instrument.valid_until)
    if snapshot.position is not None:
        _model(snapshot.position, SimulatedPosition)
    _require(type(snapshot.processed_fills) is tuple)
    complete, previous_execution, previous_proposal = True, None, None
    for item in snapshot.processed_fills:
        if not _bound_record(item, scope, snapshot.as_of):
            complete = False
            continue
        execution, proposal = item.outcome.fill.execution_at, item.outcome.intent.proposed_at
        _require(previous_execution is None or previous_execution < execution)
        _require(previous_proposal is None or previous_proposal < proposal)
        previous_execution, previous_proposal = execution, proposal
    S, R = StopOwnershipStatus, StopOwnershipReason
    if not complete:
        return S.UNKNOWN, R.INCOMPLETE_LEDGER_EVIDENCE, None
    owner, remaining = None, None
    context = Context(prec=256, rounding=ROUND_DOWN, Emin=-999, Emax=999, capitals=1,
        clamp=0, flags=[], traps=[InvalidOperation, DivisionByZero, Overflow, Underflow, Inexact, Rounded])
    for item in snapshot.processed_fills:
        if item.action is AccountingAction.OPEN:
            if owner is not None:
                return S.UNKNOWN, R.AMBIGUOUS_OPEN_EVIDENCE, None
            owner, remaining = item, item.outcome.volume
        else:
            if owner is None:
                return S.UNKNOWN, R.MISSING_OPEN_EVIDENCE, None
            _require(item.outcome.direction is not owner.outcome.direction and item.outcome.volume <= remaining)
            remaining = context.subtract(remaining, item.outcome.volume)  # Quantity only, never money.
            if remaining == 0:
                owner, remaining = None, None
    position = snapshot.position
    if owner is None:
        if position is not None:
            return S.UNKNOWN, R.MISSING_OPEN_EVIDENCE, None
        return S.FLAT, R.COMPLETE_LEDGER_FLAT, None
    _require(position is not None and position.direction is owner.outcome.direction)
    _require(position.volume == remaining and position.entry_price == owner.outcome.fill.fill_price)
    _require(position.opened_at == owner.outcome.fill.execution_at
             and position.entry_evidence_available_at == owner.outcome.fill.evidence_available_at)
    stop = owner.outcome.intent.protective_stop
    if stop is None:
        return S.UNKNOWN, R.MISSING_PROTECTIVE_STOP, None
    _positive(stop)
    _require(stop < owner.outcome.intent.entry if position.direction is Signal.BUY else stop > owner.outcome.intent.entry)
    return S.OWNED, R.ORIGINAL_OPEN_BOUND, owner


@dataclass(frozen=True, slots=True, kw_only=True)
class StopOwnershipResult:
    snapshot: PortfolioSnapshot
    status: StopOwnershipStatus = field(init=False)
    reason: StopOwnershipReason = field(init=False)
    opening: AccountingFill | None = field(init=False)
    schema_version: int = 1
    simulation_only: bool = True
    broker_execution_authorized: bool = False

    def __post_init__(self):
        _require(type(self) is StopOwnershipResult)
        _schema(self)
        _require(type(self.simulation_only) is bool and self.simulation_only)
        status, reason, opening = _resolve(self.snapshot)
        object.__setattr__(self, 'status', status)
        object.__setattr__(self, 'reason', reason)
        object.__setattr__(self, 'opening', opening)

    @property
    def protective_stop(self):
        return None if self.opening is None else self.opening.outcome.intent.protective_stop

    @property
    def remaining_quantity(self):
        return self.snapshot.position.volume if self.status is StopOwnershipStatus.OWNED else None

    @property
    def direction(self):
        return self.snapshot.position.direction if self.status is StopOwnershipStatus.OWNED else None

    @property
    def scope(self):
        return self.snapshot.scope

    @property
    def as_of(self):
        return self.snapshot.as_of


def reconstruct_open_stop(snapshot: PortfolioSnapshot) -> StopOwnershipResult:
    """Return ownership/flat/unknown; contradictory values raise, never certify risk.

    This does not revalidate snapshot monetary fields or prior risk approvals.
    Labels/history completeness are supplied premises, not authenticated evidence.
    """
    try:
        return StopOwnershipResult(snapshot=snapshot)
    except (ValueError, TypeError, AttributeError, DecimalException, OverflowError):
        raise ValueError('Invalid stop ownership data.') from None
