"""Revalidate an A78.3a candidate and produce an offline A64 intent."""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from decimal import DecimalException
from enum import StrEnum

from .autonomous_account_state import SimulationRiskBudget, derive_account_state
from .autonomous_candidate_adapter import CandidateAdapterReason, CandidateAdapterResult, adapt_research_event
from .autonomous_intent_bridge import AutonomousIntentResult, CapturedRiskAssessment, build_autonomous_intent
from .autonomous_plans import PlanDecision, PlanDisposition, TradeAction, TradeCandidate, _exact
from .autonomous_research_gate import ResearchEvent, ResearchGateResult, ResearchGateStatus, check_research_event
from .autonomous_risk_bridge import RiskBridgeReason
from .autonomous_state import AutonomousState, PendingScenario, RiskHealth
from .entry_eligibility import EntryEligibilityPolicy
from .entry_stop_pricing import FixedStopPolicy
from .historical_bars import HistoricalView
from .risk_evaluation import InstrumentRiskMetadata, RiskDecision, RiskPolicy, RiskStatus
from .simulated_fills import FillCostPolicy, FillWindow
from .simulated_portfolio import AccountingAction
from .simulated_intents import SimulatedOrderIntent
from .simulation_exposure import ExposureAssessment

__all__ = ["DecisionPipelineReason", "DecisionPipelineResult", "run_decision_pipeline", "tao_kich_ban_cho", "gan_kich_ban_cho"]


class DecisionPipelineReason(StrEnum):
    INTENT_CREATED = "INTENT_CREATED"
    CONTROLLER_BLOCKED = "CONTROLLER_BLOCKED"
    NO_CANDIDATE = "NO_CANDIDATE"
    CANDIDATE_MISMATCH = "CANDIDATE_MISMATCH"
    INVALID_ACCOUNT_EVIDENCE = "INVALID_ACCOUNT_EVIDENCE"
    INVALID_RISK_EVIDENCE = "INVALID_RISK_EVIDENCE"
    INTENT_REJECTED = "INTENT_REJECTED"


@dataclass(frozen=True, slots=True, kw_only=True)
class DecisionPipelineResult:
    reason: DecisionPipelineReason | RiskBridgeReason
    capture: CapturedRiskAssessment | None = None
    intent_result: AutonomousIntentResult | None = None
    simulation_only: bool = field(init=False, default=True)
    broker_execution_authorized: bool = field(init=False, default=False)

    @property
    def intent(self) -> SimulatedOrderIntent | None:
        return None if self.intent_result is None else self.intent_result.intent

    @property
    def risk_decision(self) -> RiskDecision | None:
        return None if self.capture is None else self.capture.assessment.risk_decision


def run_decision_pipeline(
    state: AutonomousState,
    candidate_result: CandidateAdapterResult,
    *,
    event: ResearchEvent,
    bid: HistoricalView,
    ask: HistoricalView,
    entry_policy: EntryEligibilityPolicy,
    stop_policy: FixedStopPolicy,
    max_exit_signal_age: timedelta,
    exposure: ExposureAssessment,
    budget: SimulationRiskBudget,
    instrument: InstrumentRiskMetadata,
    risk_policy: RiskPolicy,
    decision_at: datetime,
    max_account_age: timedelta,
) -> DecisionPipelineResult:
    """Use the state's A66 valuation and explicit A77 evidence at one cutoff."""
    reason = DecisionPipelineReason
    if (type(state) is not AutonomousState or state.pending is not None
            or state.risk_health is not RiskHealth.KNOWN):
        return DecisionPipelineResult(reason=reason.CONTROLLER_BLOCKED)
    if (type(candidate_result) is not CandidateAdapterResult
            or type(candidate_result.gate) is not ResearchGateResult
            or candidate_result.gate.status is not ResearchGateStatus.ALLOW
            or candidate_result.reason is not CandidateAdapterReason.CANDIDATE
            or type(candidate_result.plan) is not PlanDecision
            or candidate_result.plan.disposition is not PlanDisposition.CANDIDATE
            or type(candidate_result.plan.candidate) is not TradeCandidate):
        return DecisionPipelineResult(reason=reason.NO_CANDIDATE)

    plan = candidate_result.plan
    candidate = plan.candidate
    if (type(decision_at) is not datetime or decision_at.tzinfo is not timezone.utc
            or decision_at != candidate.proposed_at or candidate.portfolio_before is not state.portfolio
            or candidate_result.simulation_only is not True
            or candidate_result.broker_execution_authorized is not False):
        return DecisionPipelineResult(reason=reason.CANDIDATE_MISMATCH)

    try:
        reproduced = adapt_research_event(
            state, event, bid=bid, ask=ask, entry_policy=entry_policy, stop_policy=stop_policy,
            max_exit_signal_age=max_exit_signal_age, provenance=candidate_result.provenance,
        )
        if reproduced.reason is not CandidateAdapterReason.CANDIDATE or _exact(reproduced) != _exact(candidate_result):
            return DecisionPipelineResult(reason=reason.CANDIDATE_MISMATCH)
        PlanDecision.__post_init__(plan)
        research_provenance = bid.bars[-1].provenance
        if research_provenance not in event.replay.provenance:
            return DecisionPipelineResult(reason=reason.CANDIDATE_MISMATCH)
    except (ValueError, TypeError, AttributeError, IndexError, DecimalException, OverflowError):
        return DecisionPipelineResult(reason=reason.CANDIDATE_MISMATCH)

    try:
        account_state = derive_account_state(
            portfolio=state.portfolio, exposure=exposure, budget=budget,
            decision_at=decision_at, max_account_age=max_account_age,
        )
    except (ValueError, TypeError, AttributeError, DecimalException, OverflowError):
        return DecisionPipelineResult(reason=reason.INVALID_ACCOUNT_EVIDENCE)

    try:
        # The capture runs A77.2b and retains its original A63 decision.
        capture = CapturedRiskAssessment(
            candidate=candidate, account_state=account_state, instrument=instrument, policy=risk_policy,
            max_account_age=max_account_age, research_provenance=research_provenance,
        )
    except (ValueError, TypeError, AttributeError, DecimalException, OverflowError):
        return DecisionPipelineResult(reason=reason.INVALID_RISK_EVIDENCE)

    assessment = capture.assessment
    if assessment.status is not RiskStatus.APPROVED_FOR_SIMULATION:
        return DecisionPipelineResult(reason=assessment.reason, capture=capture)

    intent_result = build_autonomous_intent(capture)
    if intent_result is None:
        return DecisionPipelineResult(reason=reason.INTENT_REJECTED, capture=capture)
    return DecisionPipelineResult(reason=reason.INTENT_CREATED, capture=capture, intent_result=intent_result)


def tao_kich_ban_cho(
    state: AutonomousState, result: DecisionPipelineResult, *, window: FillWindow, costs: FillCostPolicy,
) -> PendingScenario | None:
    """Tạo kịch bản chờ tại thời điểm quyết định, giữ nguyên trạng thái trước quyết định."""
    if (type(state) is not AutonomousState or state.pending is not None
            or state.risk_health is not RiskHealth.KNOWN
            or state.simulation_only is not True or state.broker_execution_authorized is not False
            or type(result) is not DecisionPipelineResult or result.reason is not DecisionPipelineReason.INTENT_CREATED
            or result.simulation_only is not True or result.broker_execution_authorized is not False
            or type(result.capture) is not CapturedRiskAssessment
            or type(result.intent_result) is not AutonomousIntentResult
            or type(window) is not FillWindow or type(costs) is not FillCostPolicy):
        return None

    try:
        AutonomousState.__post_init__(state)
        candidate = result.capture.candidate
        if (type(candidate) is not TradeCandidate or candidate.portfolio_before is not state.portfolio
                or candidate.key.run_scope != state.run_scope or candidate.proposed_at != state.as_of
                or candidate.portfolio_observed_at != state.portfolio_observed_at
                or candidate.portfolio_available_at != state.portfolio_available_at
                or (state.latest_considered_close_at is not None
                    and candidate.key.latest_close_at <= state.latest_considered_close_at)):
            return None
        if candidate.action is TradeAction.CLOSE_FULL:
            action = AccountingAction.CLOSE
        elif candidate.action is TradeAction.OPEN_LONG or candidate.action is TradeAction.OPEN_SHORT:
            action = AccountingAction.OPEN
        else:
            return None

        # PendingScenario kiểm tra liên kết A64, cửa sổ và chi phí mô phỏng.
        return PendingScenario(
            capture=result.capture, intent_result=result.intent_result, window=window, costs=costs,
            accounting_action=action, proposed_at=candidate.proposed_at, settlement_horizon=window.end_at,
        )
    except (ValueError, TypeError, AttributeError, DecimalException, OverflowError):
        return None


def gan_kich_ban_cho(
    state: AutonomousState, pending: PendingScenario | None, *, event: ResearchEvent,
) -> AutonomousState:
    """Gắn kịch bản đã tạo và ghi nhận nến cùng lúc nếu sự kiện vẫn hợp lệ."""
    if type(state) is not AutonomousState or state.pending is not None or type(pending) is not PendingScenario:
        return state
    try:
        if check_research_event(state, event).status is not ResearchGateStatus.ALLOW:
            return state
        candidate = pending.candidate
        step = event.replay.steps[event.step_index]
        if (candidate.key is not event.key or candidate.research is not step.decision
                or pending.proposed_at != event.considered_at):
            return state

        # Hàm khởi tạo trạng thái xác minh lại pending và bằng chứng A64.
        return replace(state, pending=pending, latest_considered_close_at=event.key.latest_close_at)
    except (ValueError, TypeError, AttributeError, DecimalException, OverflowError):
        return state
