"""Immutable hypothetical intents with reproduced A63 risk input evidence."""

from dataclasses import dataclass, field, fields, is_dataclass
from datetime import datetime, timezone
from decimal import Decimal, DecimalException
from enum import StrEnum

from .historical_bars import PriceBasis
from .risk_evaluation import (
    AccountRiskSnapshot, InstrumentRiskMetadata, ProposedTradeRisk,
    RiskDecision, RiskPolicy, RiskReason, RiskStatus, evaluate_risk,
)
from .strategy_signals import Signal, StrategyDecision


__all__ = [
    "SimulationRiskEvidence", "SimulatedIntentProposal", "SimulatedOrderIntent",
    "IntentOutcome", "IntentStatus", "IntentReason", "build_simulated_intent",
]


class IntentStatus(StrEnum):
    CREATED = "CREATED"
    NO_INTENT = "NO_INTENT"


class IntentReason(StrEnum):
    ELIGIBLE = "ELIGIBLE"
    RISK_REJECTED = "RISK_REJECTED"
    HOLD_SIGNAL = "HOLD_SIGNAL"
    MISSING_EVIDENCE = "MISSING_EVIDENCE"
    EVIDENCE_MISMATCH = "EVIDENCE_MISMATCH"
    SIGNAL_MISMATCH = "SIGNAL_MISMATCH"
    RISK_MISMATCH = "RISK_MISMATCH"
    TRADE_MISMATCH = "TRADE_MISMATCH"
    VOLUME_MISMATCH = "VOLUME_MISMATCH"
    UNITS_MISMATCH = "UNITS_MISMATCH"
    PROPOSAL_TIME_MISMATCH = "PROPOSAL_TIME_MISMATCH"


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError("Invalid simulated intent data.")


def _utc(value: datetime) -> None:
    _require(type(value) is datetime and value.tzinfo is timezone.utc)


def _text(value: str) -> None:
    _require(type(value) is str and bool(value) and value == value.strip())


def _snapshot(value):
    """Capture validated immutable values, including exact Decimal representation.

    This is an internal value tuple, not a fingerprint, authenticated record or ID.
    """
    if type(value) is Decimal:
        return ("Decimal", value.as_tuple())
    if type(value) is tuple:
        return tuple(_snapshot(item) for item in value)
    if is_dataclass(value):
        return (type(value).__name__, tuple((item.name, _snapshot(getattr(value, item.name)))
                                           for item in fields(value)))
    return value


def _evidence_inputs(evidence):
    return _snapshot((evidence.trade, evidence.account, evidence.instrument, evidence.policy,
                      evidence.proposed_at, evidence.price_assumptions_at, evidence.volume_units,
                      evidence.research_provenance, evidence.proposal_provenance))


def _assess(evidence) -> RiskDecision:
    _require(type(evidence) is SimulationRiskEvidence)
    _utc(evidence.proposed_at)
    _utc(evidence.price_assumptions_at)
    _require(evidence.price_assumptions_at <= evidence.proposed_at)
    for value in (evidence.volume_units, evidence.research_provenance, evidence.proposal_provenance):
        _text(value)
    # Use the accepted evaluator. A64 adds no risk arithmetic or alternative approval.
    risk = evaluate_risk(trade=evidence.trade, account=evidence.account,
                         instrument=evidence.instrument, policy=evidence.policy,
                         assessed_at=evidence.proposed_at)
    _require(type(risk) is RiskDecision)
    RiskDecision.__post_init__(risk)
    return risk


@dataclass(frozen=True, slots=True, kw_only=True)
class SimulationRiskEvidence:
    """Explicit scope whose risk decision is produced by A63 at construction.

    Labels, units and price-availability scope are caller assertions. Reproduction
    verifies consistency for these inputs, not the origin of an older bare approval.
    """

    trade: ProposedTradeRisk
    account: AccountRiskSnapshot
    instrument: InstrumentRiskMetadata
    policy: RiskPolicy
    proposed_at: datetime
    price_assumptions_at: datetime
    volume_units: str
    research_provenance: str
    proposal_provenance: str
    risk_decision: RiskDecision = field(init=False)
    _input_snapshot: tuple = field(init=False, repr=False)

    def __post_init__(self) -> None:
        try:
            risk = _assess(self)
            captured = _evidence_inputs(self)
        except (ValueError, TypeError, AttributeError, DecimalException):
            raise ValueError("Invalid simulated intent data.") from None
        object.__setattr__(self, "risk_decision", risk)
        object.__setattr__(self, "_input_snapshot", captured)


@dataclass(frozen=True, slots=True, kw_only=True)
class SimulatedIntentProposal:
    """Explicit hypothetical prices/quantity/time to match against risk evidence."""

    trade: ProposedTradeRisk
    volume: Decimal
    volume_units: str
    proposed_at: datetime

    def __post_init__(self) -> None:
        _require(type(self) is SimulatedIntentProposal and type(self.trade) is ProposedTradeRisk)
        ProposedTradeRisk.__post_init__(self.trade)
        _require(type(self.volume) is Decimal and self.volume.is_finite() and self.volume > 0)
        _text(self.volume_units)
        _utc(self.proposed_at)


def _reason(signal: StrategyDecision, risk: RiskDecision, proposal: SimulatedIntentProposal,
            evidence: SimulationRiskEvidence | None) -> IntentReason | None:
    if risk.status is RiskStatus.REJECTED:
        return IntentReason.RISK_REJECTED
    if signal.signal is Signal.HOLD:
        return IntentReason.HOLD_SIGNAL
    if _snapshot(signal) != _snapshot(proposal.trade.decision):
        return IntentReason.SIGNAL_MISMATCH
    if evidence is None:
        return IntentReason.MISSING_EVIDENCE
    expected = _assess(evidence)
    _require(type(evidence.risk_decision) is RiskDecision and type(evidence._input_snapshot) is tuple)
    RiskDecision.__post_init__(evidence.risk_decision)
    if (_evidence_inputs(evidence) != evidence._input_snapshot
            or _snapshot(evidence.risk_decision) != _snapshot(expected)):
        return IntentReason.EVIDENCE_MISMATCH
    if _snapshot(risk) != _snapshot(evidence.risk_decision):
        return IntentReason.RISK_MISMATCH
    if _snapshot(signal) != _snapshot(evidence.trade.decision):
        return IntentReason.SIGNAL_MISMATCH
    if _snapshot(proposal.trade) != _snapshot(evidence.trade):
        return IntentReason.TRADE_MISMATCH
    if proposal.volume.as_tuple() != risk.simulation_volume.as_tuple():
        return IntentReason.VOLUME_MISMATCH
    if proposal.volume_units != evidence.volume_units:
        return IntentReason.UNITS_MISMATCH
    if proposal.proposed_at != evidence.proposed_at:
        return IntentReason.PROPOSAL_TIME_MISMATCH
    return None


@dataclass(frozen=True, slots=True, kw_only=True)
class SimulatedOrderIntent:
    """Hypothetical plan only: no fill, budget reservation or executable payload."""

    proposal: SimulatedIntentProposal
    evidence: SimulationRiskEvidence
    broker_execution_authorized: bool = False
    schema_version: int = 1

    def __post_init__(self) -> None:
        _require(type(self) is SimulatedOrderIntent)
        _require(type(self.schema_version) is int and self.schema_version == 1)
        _require(type(self.broker_execution_authorized) is bool and not self.broker_execution_authorized)
        _require(type(self.proposal) is SimulatedIntentProposal and type(self.evidence) is SimulationRiskEvidence)
        SimulatedIntentProposal.__post_init__(self.proposal)
        _require(type(self.evidence.risk_decision) is RiskDecision)
        RiskDecision.__post_init__(self.evidence.risk_decision)
        _require(_reason(self.proposal.trade.decision, self.evidence.risk_decision,
                         self.proposal, self.evidence) is None)

    @property
    def symbol(self) -> str:
        return self.proposal.trade.decision.symbol

    @property
    def direction(self) -> Signal:
        return self.proposal.trade.decision.signal

    @property
    def price_basis(self) -> PriceBasis:
        return self.proposal.trade.decision.price_basis

    @property
    def entry(self) -> Decimal:
        return self.proposal.trade.entry

    @property
    def protective_stop(self) -> Decimal:
        return self.proposal.trade.stop

    @property
    def volume(self) -> Decimal:
        return self.proposal.volume

    @property
    def volume_units(self) -> str:
        return self.proposal.volume_units

    @property
    def proposed_at(self) -> datetime:
        return self.proposal.proposed_at

    @property
    def price_assumptions_at(self) -> datetime:
        return self.evidence.price_assumptions_at

    @property
    def research_at(self) -> datetime:
        return self.proposal.trade.decision.as_of

    @property
    def latest_visible_bar_at(self) -> datetime | None:
        return self.proposal.trade.decision.decision_at

    @property
    def research_decision(self) -> StrategyDecision:
        return self.proposal.trade.decision

    @property
    def risk_decision(self) -> RiskDecision:
        return self.evidence.risk_decision

    @property
    def research_provenance(self) -> str:
        return self.evidence.research_provenance

    @property
    def risk_provenance(self) -> str:
        return "A63_EVALUATE_RISK_WITH_CAPTURED_INPUTS"


@dataclass(frozen=True, slots=True, kw_only=True)
class IntentOutcome:
    status: IntentStatus
    reason: IntentReason
    risk_decision: RiskDecision
    intent: SimulatedOrderIntent | None
    schema_version: int = 1

    def __post_init__(self) -> None:
        _require(type(self) is IntentOutcome)
        _require(type(self.schema_version) is int and self.schema_version == 1)
        _require(type(self.status) is IntentStatus and type(self.reason) is IntentReason)
        _require(type(self.risk_decision) is RiskDecision)
        RiskDecision.__post_init__(self.risk_decision)
        if self.status is IntentStatus.NO_INTENT:
            _require(self.intent is None and self.reason is not IntentReason.ELIGIBLE)
            _require((self.reason is IntentReason.RISK_REJECTED)
                     == (self.risk_decision.status is RiskStatus.REJECTED))
        else:
            _require(self.reason is IntentReason.ELIGIBLE and type(self.intent) is SimulatedOrderIntent)
            SimulatedOrderIntent.__post_init__(self.intent)
            _require(_snapshot(self.risk_decision) == _snapshot(self.intent.risk_decision))

    @property
    def risk_reason(self) -> RiskReason:
        return self.risk_decision.reason


def build_simulated_intent(signal: StrategyDecision, risk: RiskDecision, *,
                           proposal: SimulatedIntentProposal,
                           evidence: SimulationRiskEvidence | None) -> IntentOutcome:
    """Match explicit immutable scope, preserving A63 rejection classification.

    No time, price, quantity, volume unit or provenance is inferred. Invalid models
    raise sanitized ValueError; valid ineligible input returns NO_INTENT without a plan.
    """
    _require(type(signal) is StrategyDecision and type(risk) is RiskDecision
             and type(proposal) is SimulatedIntentProposal
             and (evidence is None or type(evidence) is SimulationRiskEvidence))
    try:
        StrategyDecision.__post_init__(signal)
        RiskDecision.__post_init__(risk)
        SimulatedIntentProposal.__post_init__(proposal)
        reason = _reason(signal, risk, proposal, evidence)
        if reason is not None:
            return IntentOutcome(status=IntentStatus.NO_INTENT, reason=reason,
                                 risk_decision=risk, intent=None)
        intent = SimulatedOrderIntent(proposal=proposal, evidence=evidence)
        return IntentOutcome(status=IntentStatus.CREATED, reason=IntentReason.ELIGIBLE,
                             risk_decision=risk, intent=intent)
    except (ValueError, TypeError, AttributeError, DecimalException):
        raise ValueError("Invalid simulated intent data.") from None
