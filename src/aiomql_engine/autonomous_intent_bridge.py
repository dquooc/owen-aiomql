"""Convert a captured A77.2b assessment into an A64 simulation intent."""

from dataclasses import dataclass, field
from datetime import timedelta
from decimal import DecimalException

from .autonomous_account_state import AutonomousAccountState
from .autonomous_plans import TradeCandidate, _exact
from .autonomous_risk_bridge import RiskBridgeResult, assess_candidate_risk
from .risk_evaluation import InstrumentRiskMetadata, RiskDecision, RiskPolicy, RiskStatus
from .simulated_intents import (
    IntentStatus,
    SimulatedIntentProposal,
    SimulatedOrderIntent,
    SimulationRiskEvidence,
    build_simulated_intent,
)

__all__ = ["CapturedRiskAssessment", "AutonomousIntentResult", "build_autonomous_intent"]


@dataclass(frozen=True, slots=True, kw_only=True)
class CapturedRiskAssessment:
    """Run A77.2b once and retain the inputs alongside its original result.

    A77.2b results on their own do not identify the original instrument or
    policy. This record must be constructed at assessment time.
    """

    candidate: TradeCandidate
    account_state: AutonomousAccountState
    instrument: InstrumentRiskMetadata
    policy: RiskPolicy
    max_account_age: timedelta
    research_provenance: str
    assessment: RiskBridgeResult = field(init=False)
    _input_snapshot: tuple = field(init=False, repr=False)

    def __post_init__(self) -> None:
        label = self.research_provenance
        if type(label) is not str or not label or label != label.strip():
            raise ValueError("Explicit research provenance is required.")
        assessment = assess_candidate_risk(
            candidate=self.candidate,
            account_state=self.account_state,
            instrument=self.instrument,
            policy=self.policy,
            max_account_age=self.max_account_age,
        )
        object.__setattr__(self, "assessment", assessment)
        object.__setattr__(
            self, "_input_snapshot",
            _binding(self) if assessment.status is RiskStatus.APPROVED_FOR_SIMULATION else (),
        )


def _binding(capture: CapturedRiskAssessment) -> tuple:
    assessment = capture.assessment
    return _exact((
        capture.candidate, capture.account_state, capture.instrument, capture.policy,
        capture.max_account_age, capture.research_provenance, assessment.status,
        assessment.reason, assessment.risk_decision, assessment.effective_account,
        assessment.close_allocation_cap,
    ))


@dataclass(frozen=True, slots=True, kw_only=True)
class AutonomousIntentResult:
    """A64 intent with the A74 transaction role and original A63 decision."""

    candidate: TradeCandidate
    intent: SimulatedOrderIntent
    risk_decision: RiskDecision
    simulation_only: bool = field(init=False, default=True)
    broker_execution_authorized: bool = field(init=False, default=False)


def _hop_le(capture: CapturedRiskAssessment) -> bool:
    """Kiểm tra phê duyệt và đối chiếu dữ liệu gốc trước khi dùng."""
    if type(capture) is not CapturedRiskAssessment:
        return False
    assessment = capture.assessment
    candidate = capture.candidate
    if (type(assessment) is not RiskBridgeResult
            or assessment.status is not RiskStatus.APPROVED_FOR_SIMULATION
            or assessment.approved_candidate is not candidate
            or assessment.simulation_only is not True
            or assessment.broker_execution_authorized is not False):
        return False

    return type(capture._input_snapshot) is tuple and _binding(capture) == capture._input_snapshot


def _khop_intent(capture: CapturedRiskAssessment, result: AutonomousIntentResult) -> bool:
    """Đối chiếu intent đã qua A64 với đầu vào và quyết định gốc."""
    if not _hop_le(capture):
        return False
    candidate = capture.candidate
    assessment = capture.assessment
    risk = assessment.risk_decision
    evidence = result.intent.evidence
    if (type(candidate) is not TradeCandidate or type(risk) is not RiskDecision
            or result.candidate is not candidate or result.risk_decision is not risk
            or result.simulation_only is not True or result.broker_execution_authorized is not False):
        return False

    # A64 đã ràng buộc đề xuất với bằng chứng, kể cả khối lượng và thời điểm.
    return _exact((
        evidence.trade, evidence.account, evidence.instrument, evidence.policy,
        evidence.proposed_at, evidence.price_assumptions_at, evidence.volume_units,
        evidence.research_provenance, evidence.proposal_provenance, evidence.risk_decision,
        evidence.trade.decision,
    )) == _exact((
        candidate.trade, assessment.effective_account, capture.instrument, capture.policy,
        risk.assessed_at, candidate.proposed_at, candidate.portfolio_before.scope.volume_units,
        capture.research_provenance, candidate.provenance, risk, candidate.research,
    ))


def build_autonomous_intent(capture: CapturedRiskAssessment) -> AutonomousIntentResult | None:
    """Return an intent only for an intact, approved assessment capture."""
    try:
        if not _hop_le(capture):
            return None
        assessment = capture.assessment
        candidate = capture.candidate
        risk = assessment.risk_decision
        volume_units = candidate.portfolio_before.scope.volume_units
        evidence = SimulationRiskEvidence(
            trade=candidate.trade,
            account=assessment.effective_account,
            instrument=capture.instrument,
            policy=capture.policy,
            proposed_at=risk.assessed_at,
            # A74 supplies the complete entry/stop assumptions at proposal time.
            price_assumptions_at=candidate.proposed_at,
            volume_units=volume_units,
            research_provenance=capture.research_provenance,
            proposal_provenance=candidate.provenance,
        )
        proposal = SimulatedIntentProposal(
            trade=candidate.trade,
            volume=risk.simulation_volume,
            volume_units=volume_units,
            proposed_at=candidate.proposed_at,
        )
        outcome = build_simulated_intent(candidate.research, risk, proposal=proposal, evidence=evidence)
    except (ValueError, TypeError, AttributeError, DecimalException, OverflowError):
        return None

    if outcome.status is not IntentStatus.CREATED or outcome.intent is None:
        return None
    return AutonomousIntentResult(
        candidate=candidate,
        intent=outcome.intent,
        risk_decision=outcome.risk_decision,
    )
