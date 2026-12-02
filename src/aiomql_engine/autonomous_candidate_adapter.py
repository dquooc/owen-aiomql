"""Adapt one allowed replay event into an unsized A74 plan."""

from dataclasses import dataclass, field
from datetime import timedelta
from decimal import DecimalException
from enum import StrEnum

from .autonomous_plans import PlanDecision, PlanDisposition, PlanReason
from .autonomous_research_gate import (
    ResearchEvent,
    ResearchGateResult,
    ResearchGateStatus,
    check_research_event,
)
from .autonomous_state import AutonomousState
from .entry_candidate import build_entry_candidate
from .entry_eligibility import EntryEligibilityPolicy, EntryEligibilityReason, check_entry_eligibility
from .entry_stop_pricing import FixedStopPolicy, calculate_entry_stop
from .exit_candidate import build_exit_candidate
from .exit_eligibility import ExitEligibilityReason, check_exit_eligibility
from .exit_stop_pricing import calculate_exit_assumption
from .historical_bars import HistoricalView
from .strategy_signals import Signal

__all__ = ["CandidateAdapterReason", "CandidateAdapterResult", "adapt_research_event"]


class CandidateAdapterReason(StrEnum):
    CANDIDATE = "CANDIDATE"
    GATE_BLOCKED = "GATE_BLOCKED"
    INVALID_EVIDENCE = "INVALID_EVIDENCE"


@dataclass(frozen=True, slots=True, kw_only=True)
class CandidateAdapterResult:
    gate: ResearchGateResult
    plan: PlanDecision | None
    reason: CandidateAdapterReason | EntryEligibilityReason | ExitEligibilityReason
    provenance: str | None
    simulation_only: bool = field(init=False, default=True)
    broker_execution_authorized: bool = field(init=False, default=False)


def adapt_research_event(
    state: AutonomousState,
    event: ResearchEvent,
    *,
    bid: HistoricalView,
    ask: HistoricalView,
    entry_policy: EntryEligibilityPolicy,
    stop_policy: FixedStopPolicy,
    max_exit_signal_age: timedelta,
    provenance: str,
) -> CandidateAdapterResult:
    """Validate caller-supplied market views using the accepted candidate pipeline."""
    gate = check_research_event(state, event)
    label = provenance if type(provenance) is str and provenance and provenance == provenance.strip() else None
    if gate.status is not ResearchGateStatus.ALLOW:
        return CandidateAdapterResult(
            gate=gate, plan=None, reason=CandidateAdapterReason.GATE_BLOCKED, provenance=label,
        )
    invalid = CandidateAdapterResult(
        gate=gate, plan=None, reason=CandidateAdapterReason.INVALID_EVIDENCE, provenance=label,
    )
    if label is None or type(bid) is not HistoricalView or type(ask) is not HistoricalView:
        return invalid

    step = event.replay.steps[event.step_index]
    research = step.decision
    key = event.key
    context = dict(research=research, bid=bid, portfolio=state.portfolio, proposed_at=event.considered_at)
    timing = dict(portfolio_observed_at=state.portfolio_observed_at,
                  portfolio_available_at=state.portfolio_available_at)

    try:
        if state.verified_flat:
            eligibility = check_entry_eligibility(**context, ask=ask, policy=entry_policy)
            if eligibility.eligible:
                pricing = calculate_entry_stop(
                    **context, ask=ask, eligibility=eligibility,
                    bid_reference=bid.bars[-1], ask_reference=ask.bars[-1],
                    eligibility_policy=entry_policy, policy=stop_policy, provenance=label,
                )
                plan = build_entry_candidate(pricing, key=key, **timing, provenance=label)
        else:
            exit_context = dict(**context, **timing, key=key, max_signal_age=max_exit_signal_age)
            eligibility = check_exit_eligibility(**exit_context)
            if eligibility.eligible:
                side = ask if research.signal is Signal.BUY else bid
                pricing = calculate_exit_assumption(
                    **exit_context, ask=ask, eligibility=eligibility,
                    reference_bar=side.bars[-1], policy=stop_policy, provenance=label,
                )
                plan = build_exit_candidate(pricing, key=key, provenance=label)

        if not eligibility.eligible:
            hold = (eligibility.reason is EntryEligibilityReason.HOLD_SIGNAL
                    or eligibility.reason is ExitEligibilityReason.HOLD_SIGNAL
                    or eligibility.reason is ExitEligibilityReason.SAME_DIRECTION)
            plan = PlanDecision(
                disposition=PlanDisposition.HOLD if hold else PlanDisposition.REJECTED,
                reason=PlanReason.NO_ACTION if hold else PlanReason.UNSUPPORTED_CONDITION,
                research=research, key=key, candidate=None,
            )
            return CandidateAdapterResult(gate=gate, plan=plan, reason=eligibility.reason, provenance=label)
    except (ValueError, TypeError, AttributeError, IndexError, DecimalException, OverflowError):
        return invalid
    return CandidateAdapterResult(gate=gate, plan=plan, reason=CandidateAdapterReason.CANDIDATE, provenance=label)
