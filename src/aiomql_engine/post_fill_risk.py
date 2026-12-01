"""Assess a simulated opening and current exposure under caller-declared limits."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, DecimalException
from enum import StrEnum

from .risk_evaluation import RiskDecision, RiskStatus, _context
from .simulated_portfolio import AccountingFill, PortfolioScope, PortfolioSnapshot
from .simulation_exposure import ExposureAssessment, ExposureStatus
from .stop_ownership import StopOwnershipStatus, reconstruct_open_stop
from .strategy_signals import Signal

__all__ = [
    "PostFillRiskStatus", "PostFillRiskCheck", "PostFillRiskLimits",
    "PostFillRiskAssessment", "assess_post_fill_risk",
]


class PostFillRiskStatus(StrEnum):
    WITHIN_DECLARED_MODEL = "WITHIN_DECLARED_MODEL"
    BREACH = "BREACH"
    UNKNOWN = "UNKNOWN"


class PostFillRiskCheck(StrEnum):
    TOTAL_EXPOSURE_LIMIT = "TOTAL_EXPOSURE_LIMIT"
    OPENING_RISK_LIMIT = "OPENING_RISK_LIMIT"
    OPENING_RISK_ALLOWANCE = "OPENING_RISK_ALLOWANCE"


@dataclass(frozen=True, slots=True, kw_only=True)
class PostFillRiskLimits:
    """Explicit account-currency caps bound to the complete A66 scope."""

    scope: PortfolioScope
    max_total_risk: Decimal | None
    max_opening_risk: Decimal | None
    observed_at: datetime
    available_at: datetime
    valid_until: datetime


def _utc(value: datetime) -> bool:
    return type(value) is datetime and value.tzinfo is timezone.utc


def _amount(value: Decimal | None) -> Decimal | None:
    if type(value) is Decimal and value.is_finite() and value >= 0:
        return value
    return None


def _bound_limits(value: "PostFillRiskAssessment") -> PostFillRiskLimits | None:
    limits = value.limits
    if (type(limits) is PostFillRiskLimits
            and type(value.snapshot) is PortfolioSnapshot
            and type(limits.scope) is PortfolioScope
            and limits.scope == value.snapshot.scope
            and all(_utc(time) for time in (limits.observed_at, limits.available_at, limits.valid_until))
            and limits.observed_at <= limits.available_at <= value.assessed_at <= limits.valid_until):
        return limits
    return None


def _existing_risk(value: "PostFillRiskAssessment") -> Decimal | None:
    exposure = value.exposure
    if (type(exposure) is ExposureAssessment
            and exposure.snapshot is value.snapshot
            and exposure.assessed_at == value.assessed_at
            and (exposure.status is ExposureStatus.FLAT or exposure.status is ExposureStatus.DECLARED_MODEL)):
        return _amount(exposure.existing_risk)
    return None


def _opening_risk(value: "PostFillRiskAssessment") -> tuple[AccountingFill | None, Decimal | None]:
    snapshot = value.snapshot
    if (type(snapshot) is not PortfolioSnapshot
            or not all(_utc(time) for time in (snapshot.as_of, value.portfolio_observed_at,
                                              value.portfolio_available_at))
            or snapshot.as_of > value.assessed_at
            or not value.portfolio_observed_at <= value.portfolio_available_at <= value.assessed_at):
        return None, None

    try:
        ownership = reconstruct_open_stop(snapshot)
        if ownership.status is not StopOwnershipStatus.OWNED:
            return None, None

        # The original fill and every subsequent fill used to establish its
        # ownership must be supported at observation. This calculation uses no mark.
        if any(max(item.outcome.window.end_at, item.outcome.fill.evidence_available_at)
               > value.portfolio_observed_at for item in snapshot.processed_fills):
            return None, None

        opening = ownership.opening
        outcome = opening.outcome
        price = outcome.fill.fill_price
        stop = ownership.protective_stop
        metadata = ownership.scope.instrument
        context = _context()
        if ownership.direction is Signal.BUY:
            if price < outcome.intent.entry:
                return None, None
            distance = context.subtract(price, stop)
        else:
            if price > outcome.intent.entry:
                return None, None
            distance = context.subtract(stop, price)
        risk = context.multiply(distance, outcome.volume)
        risk = context.multiply(risk, metadata.loss_per_price_unit_per_volume)
        return opening, context.multiply(risk, metadata.conversion_to_account)
    except (ValueError, DecimalException):
        return None, None


def _bound_allowance(opening: AccountingFill | None, allowance: RiskDecision | None) -> Decimal | None:
    if opening is None or type(allowance) is not RiskDecision:
        return None
    intent = opening.outcome.intent
    if allowance is not intent.risk_decision:
        return None
    try:
        RiskDecision.__post_init__(allowance)
    except (ValueError, TypeError, AttributeError, DecimalException):
        return None
    if (allowance.status is RiskStatus.APPROVED_FOR_SIMULATION
            and allowance.assessed_at == intent.proposed_at
            and allowance.symbol == intent.symbol
            and allowance.account_currency == opening.outcome.fill.commission_currency
            and allowance.research_signal is intent.direction
            and allowance.simulation_volume.as_tuple() == opening.outcome.volume.as_tuple()):
        return allowance.allowed_risk
    return None


@dataclass(frozen=True, slots=True, kw_only=True)
class PostFillRiskAssessment:
    """Current A77.1b exposure and original full-volume opening risk.

    The exposure includes the remaining position. Opening risk is a separate
    comparison against the opening cap and the explicitly supplied A63 decision
    carried by that opening. All money uses the scope's fixed conversion.
    """

    snapshot: PortfolioSnapshot
    assessed_at: datetime
    portfolio_observed_at: datetime
    portfolio_available_at: datetime
    exposure: ExposureAssessment | None
    limits: PostFillRiskLimits | None
    opening_allowance: RiskDecision | None
    status: PostFillRiskStatus = field(init=False)
    opening: AccountingFill | None = field(init=False)
    existing_risk: Decimal | None = field(init=False)
    opening_risk: Decimal | None = field(init=False)
    breaches: tuple[PostFillRiskCheck, ...] = field(init=False)
    unknown_checks: tuple[PostFillRiskCheck, ...] = field(init=False)
    simulation_only: bool = field(init=False, default=True)
    broker_execution_authorized: bool = field(init=False, default=False)

    def __post_init__(self) -> None:
        if not _utc(self.assessed_at):
            raise ValueError("Assessment time must be canonical UTC.")

        limits = _bound_limits(self)
        existing_risk = _existing_risk(self)
        opening, opening_risk = _opening_risk(self)
        allowance = _bound_allowance(opening, self.opening_allowance)
        comparisons = (
            (PostFillRiskCheck.TOTAL_EXPOSURE_LIMIT, existing_risk,
             None if limits is None else _amount(limits.max_total_risk)),
            (PostFillRiskCheck.OPENING_RISK_LIMIT, opening_risk,
             None if limits is None else _amount(limits.max_opening_risk)),
            (PostFillRiskCheck.OPENING_RISK_ALLOWANCE, opening_risk, allowance),
        )
        breaches = []
        unknown_checks = []
        for check, risk, cap in comparisons:
            if risk is None or cap is None:
                unknown_checks.append(check)
            elif risk > cap:
                breaches.append(check)

        if breaches:
            status = PostFillRiskStatus.BREACH
        elif unknown_checks:
            status = PostFillRiskStatus.UNKNOWN
        else:
            status = PostFillRiskStatus.WITHIN_DECLARED_MODEL

        object.__setattr__(self, "opening", opening)
        object.__setattr__(self, "existing_risk", existing_risk)
        object.__setattr__(self, "opening_risk", opening_risk)
        object.__setattr__(self, "breaches", tuple(breaches))
        object.__setattr__(self, "unknown_checks", tuple(unknown_checks))
        object.__setattr__(self, "status", status)


def assess_post_fill_risk(
    *,
    snapshot: PortfolioSnapshot,
    assessed_at: datetime,
    portfolio_observed_at: datetime,
    portfolio_available_at: datetime,
    exposure: ExposureAssessment | None,
    limits: PostFillRiskLimits | None,
    opening_allowance: RiskDecision | None,
) -> PostFillRiskAssessment:
    """Assess the opening recovered from the supplied portfolio snapshot."""
    return PostFillRiskAssessment(
        snapshot=snapshot,
        assessed_at=assessed_at,
        portfolio_observed_at=portfolio_observed_at,
        portfolio_available_at=portfolio_available_at,
        exposure=exposure,
        limits=limits,
        opening_allowance=opening_allowance,
    )
