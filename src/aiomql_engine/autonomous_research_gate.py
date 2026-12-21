"""Gate caller-supplied A62 research events against immutable controller state."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, DecimalException
from enum import StrEnum

from .autonomous_plans import DecisionKey
from .autonomous_state import AutonomousState, PendingScenario, RiskHealth
from .causal_replay import ReplayResult, ReplayStep
from .simulated_portfolio import PortfolioSnapshot, SimulatedPosition, ValuationMark, ValuationStatus
from .strategy_signals import StrategyDecision

__all__ = [
    "ResearchEvent", "ResearchGateResult", "ResearchGateStatus", "ResearchGateReason",
    "check_research_event",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class ResearchEvent:
    """A selected A62 batch with caller-declared scope and consideration time."""

    key: DecisionKey
    account_scope: str
    replay: ReplayResult
    step_index: int
    considered_at: datetime


class ResearchGateStatus(StrEnum):
    ALLOW = "ALLOW"
    SKIP = "SKIP"
    DEFER = "DEFER"


class ResearchGateReason(StrEnum):
    ELIGIBLE = "ELIGIBLE"
    INVALID_EVENT = "INVALID_EVENT"
    INVALID_STATE = "INVALID_STATE"
    SCOPE_MISMATCH = "SCOPE_MISMATCH"
    NOT_AVAILABLE = "NOT_AVAILABLE"
    DUPLICATE_OR_OLDER_CLOSE = "DUPLICATE_OR_OLDER_CLOSE"
    BEFORE_SETTLEMENT = "BEFORE_SETTLEMENT"
    BEFORE_MANUAL_RELEASE = "BEFORE_MANUAL_RELEASE"
    MISSING_PREDECESSOR = "MISSING_PREDECESSOR"
    PENDING_SCENARIO = "PENDING_SCENARIO"
    RISK_UNKNOWN = "RISK_UNKNOWN"
    RISK_BREACH = "RISK_BREACH"
    PORTFOLIO_UNAVAILABLE = "PORTFOLIO_UNAVAILABLE"


@dataclass(frozen=True, slots=True)
class ResearchGateResult:
    status: ResearchGateStatus
    reason: ResearchGateReason
    simulation_only: bool = field(init=False, default=True)
    broker_execution_authorized: bool = field(init=False, default=False)


def _utc(value: datetime) -> bool:
    return type(value) is datetime and value.tzinfo is timezone.utc


def _stream(value: ReplayResult | StrategyDecision) -> tuple:
    return value.symbol, value.timeframe, value.price_basis, value.parameters


def _portfolio_ready(state: AutonomousState, considered_at: datetime) -> bool:
    portfolio = state.portfolio
    # A fresh cutoff and A68.1 observation are separate requirements.
    if (not all(_utc(stamp) for stamp in (portfolio.as_of, state.portfolio_observed_at,
                                          state.portfolio_available_at))
            or portfolio.as_of != state.as_of or state.as_of != considered_at
            or not state.portfolio_observed_at <= state.portfolio_available_at <= considered_at
            or type(portfolio.equity) is not Decimal or not portfolio.equity.is_finite()):
        return False

    for item in portfolio.processed_fills:
        for support in (item.outcome.window.end_at, item.outcome.fill.evidence_available_at):
            if not _utc(support) or support > min(state.portfolio_observed_at, portfolio.as_of):
                return False

    if portfolio.valuation_status is ValuationStatus.FLAT:
        return state.verified_flat and portfolio.position is None and portfolio.mark is None
    mark = portfolio.mark
    return (portfolio.valuation_status is ValuationStatus.VALUED
            and type(portfolio.position) is SimulatedPosition and type(mark) is ValuationMark
            and _utc(mark.available_at) and mark.available_at <= min(state.portfolio_observed_at, portfolio.as_of))


def check_research_event(state: AutonomousState, event: ResearchEvent) -> ResearchGateResult:
    """Classify one replay batch without consuming it or updating the state.

    A62 order is batch order, including late arrivals and gaps in close times.
    A retained watermark must appear immediately before the next new close in
    the supplied replay. The run key supplies the declared stream when the
    state has no pending candidate or recorded fill to anchor it.
    """
    skip, defer = ResearchGateStatus.SKIP, ResearchGateStatus.DEFER
    reason = ResearchGateReason
    if (type(state) is not AutonomousState or type(state.portfolio) is not PortfolioSnapshot
            or not _utc(state.as_of) or state.simulation_only is not True
            or state.broker_execution_authorized is not False
            or (state.pending is not None and type(state.pending) is not PendingScenario)):
        return ResearchGateResult(skip, reason.INVALID_STATE)

    if (type(event) is not ResearchEvent or type(event.key) is not DecisionKey
            or type(event.replay) is not ReplayResult or type(event.replay.steps) is not tuple
            or not _utc(event.considered_at)
            or type(event.step_index) is not int or not 0 <= event.step_index < len(event.replay.steps)):
        return ResearchGateResult(skip, reason.INVALID_EVENT)

    key, replay = event.key, event.replay
    step = replay.steps[event.step_index]
    previous = replay.steps[event.step_index - 1] if event.step_index else None
    try:
        DecisionKey.__post_init__(key)
        ReplayStep.__post_init__(step)
        if previous is not None:
            ReplayStep.__post_init__(previous)
    except (ValueError, TypeError, AttributeError, DecimalException):
        return ResearchGateResult(skip, reason.INVALID_EVENT)

    stream = _stream(replay)
    if (type(event.account_scope) is not str
            or (key.run_scope, key.symbol, event.account_scope) != (state.run_scope, state.symbol, state.account_scope)
            or (state.symbol, state.account_scope) != (state.portfolio.symbol, state.portfolio.account_scope)
            or key.research_basis is not state.portfolio.scope.instrument.price_basis
            or (key.symbol, key.timeframe, key.research_basis, key.parameters) != stream
            or stream != _stream(step.decision) or key.latest_close_at != step.latest_visible_bar_at
            or (previous is not None and stream != _stream(previous.decision))):
        return ResearchGateResult(skip, reason.SCOPE_MISMATCH)

    if state.pending is not None:
        anchor = state.pending.candidate.research
    elif state.lich_su_khong_khop and not state.processed_fills:
        anchor = state.lich_su_khong_khop[-1].cho.candidate.research
    elif state.processed_fills:
        anchor = state.processed_fills[-1].outcome.intent.research_decision
    else:
        anchor = None
    if anchor is not None and _stream(anchor) != stream:
        return ResearchGateResult(skip, reason.SCOPE_MISMATCH)

    if step.evaluated_at > event.considered_at:
        return ResearchGateResult(skip, reason.NOT_AVAILABLE)
    if (not _utc(replay.start_at) or not _utc(replay.end_at)
            or not replay.start_at <= step.evaluated_at <= replay.end_at
            or (previous is not None and (
                not replay.start_at <= previous.evaluated_at < step.evaluated_at
                or previous.latest_visible_bar_at > step.latest_visible_bar_at
                or previous.visible_bar_count + step.newly_available_bar_count != step.visible_bar_count
            ))):
        return ResearchGateResult(skip, reason.INVALID_EVENT)

    watermark = state.latest_considered_close_at
    settled = state.last_settled_horizon
    if ((watermark is not None and (not _utc(watermark) or watermark > state.as_of))
            or (settled is not None and (not _utc(settled) or settled > state.as_of))):
        return ResearchGateResult(skip, reason.INVALID_STATE)
    if watermark is not None and step.latest_visible_bar_at <= watermark:
        return ResearchGateResult(skip, reason.DUPLICATE_OR_OLDER_CLOSE)
    if settled is not None and step.evaluated_at < settled:
        return ResearchGateResult(skip, reason.BEFORE_SETTLEMENT)
    # Xét muộn không làm bước replay trước lúc kết thúc thủ công trở thành hợp lệ.
    if state.lich_su_khong_khop and step.evaluated_at < state.lich_su_khong_khop[-1].luc:
        return ResearchGateResult(skip, reason.BEFORE_MANUAL_RELEASE)
    if state.pending is not None:
        return ResearchGateResult(defer, reason.PENDING_SCENARIO)

    previous_close = None if previous is None else previous.latest_visible_bar_at
    if previous_close != watermark:
        return ResearchGateResult(defer, reason.MISSING_PREDECESSOR)
    if state.risk_health is RiskHealth.BREACH:
        return ResearchGateResult(defer, reason.RISK_BREACH)
    if state.risk_health is not RiskHealth.KNOWN:
        return ResearchGateResult(defer, reason.RISK_UNKNOWN)
    if not _portfolio_ready(state, event.considered_at):
        return ResearchGateResult(defer, reason.PORTFOLIO_UNAVAILABLE)
    return ResearchGateResult(ResearchGateStatus.ALLOW, reason.ELIGIBLE)
