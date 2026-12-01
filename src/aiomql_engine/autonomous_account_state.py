"""Derive a decision-scoped A63 account snapshot from simulation evidence."""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, DecimalException

from .risk_evaluation import AccountRiskSnapshot, _context
from .simulated_portfolio import PortfolioScope, PortfolioSnapshot
from .simulation_exposure import ExposureAssessment, ExposureStatus

__all__ = ["SimulationRiskBudget", "AutonomousAccountState", "derive_account_state"]


@dataclass(frozen=True, slots=True, kw_only=True)
class SimulationRiskBudget:
    """Caller-supplied remaining budget in the A66 scope's account currency."""

    scope: PortfolioScope
    available_risk_budget: Decimal
    observed_at: datetime
    available_at: datetime
    valid_until: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class AutonomousAccountState:
    """A63 inputs and their simulation provenance for one decision cutoff."""

    account: AccountRiskSnapshot
    portfolio: PortfolioSnapshot
    exposure: ExposureAssessment
    budget: SimulationRiskBudget
    available_at: datetime
    simulation_only: bool = field(init=False, default=True)
    broker_execution_authorized: bool = field(init=False, default=False)


def derive_account_state(
    *,
    portfolio: PortfolioSnapshot,
    exposure: ExposureAssessment,
    budget: SimulationRiskBudget,
    decision_at: datetime,
    max_account_age: timedelta,
) -> AutonomousAccountState:
    """Require supported equity, exposure and a separately supplied risk budget.

    The caller's portfolio observation and publication come from A77.1b.
    The result is usable through the specified decision cutoff. Missing,
    inconsistent, stale or A63-unrepresentable evidence raises ValueError.
    """
    if (type(portfolio) is not PortfolioSnapshot or type(exposure) is not ExposureAssessment
            or type(budget) is not SimulationRiskBudget
            or type(portfolio.scope) is not PortfolioScope
            or type(budget.scope) is not PortfolioScope
            or budget.scope != portfolio.scope
            or exposure.snapshot is not portfolio):
        raise ValueError("Account evidence must bind to one simulation scope and portfolio.")

    timestamps = (
        decision_at, portfolio.as_of, exposure.assessed_at,
        exposure.portfolio_observed_at, exposure.portfolio_available_at,
        budget.observed_at, budget.available_at, budget.valid_until,
    )
    if (any(type(stamp) is not datetime or stamp.tzinfo is not timezone.utc for stamp in timestamps)
            or type(max_account_age) is not timedelta or max_account_age < timedelta(0)):
        raise ValueError("Account timestamps and freshness limit are invalid.")

    observed_at = exposure.portfolio_observed_at
    if (portfolio.as_of != decision_at or exposure.assessed_at != decision_at
            or not observed_at <= exposure.portfolio_available_at <= decision_at
            or decision_at - observed_at > max_account_age
            or not budget.observed_at <= budget.available_at <= decision_at <= budget.valid_until):
        raise ValueError("Account or budget evidence is stale or unavailable at the decision.")

    exposure_money = (exposure.entry_risk, exposure.marked_risk, exposure.existing_risk)
    if ((exposure.status is not ExposureStatus.FLAT and exposure.status is not ExposureStatus.DECLARED_MODEL)
            or exposure.pending_clear is not True
            or any(type(amount) is not Decimal or not amount.is_finite() for amount in exposure_money)):
        raise ValueError("Account exposure is unsupported or incomplete.")

    # Revalidate A77.1b's ledger, scope and A68.1 fill/mark support without
    # replaying A66 accounting, which would call A63 through A65 validation.
    if replace(exposure) != exposure:
        raise ValueError("Account exposure is inconsistent with the portfolio.")

    money = (portfolio.balance, portfolio.unrealized_pnl, portfolio.equity)
    if any(type(amount) is not Decimal or not amount.is_finite() for amount in money):
        raise ValueError("Account equity requires a supported portfolio valuation.")
    try:
        if _context().add(portfolio.balance, portfolio.unrealized_pnl) != portfolio.equity:
            raise ValueError("Account equity is inconsistent with the portfolio valuation.")
    except DecimalException:
        raise ValueError("Portfolio valuation arithmetic is unsupported.") from None

    account = AccountRiskSnapshot(
        symbol=portfolio.symbol,
        currency=portfolio.account_currency,
        equity=portfolio.equity,
        available_risk_budget=budget.available_risk_budget,
        existing_risk=exposure.existing_risk,
        pending_risk=Decimal(0),  # A77.1b's explicit pending_clear assertion.
        exposure_complete=True,
        observed_at=observed_at,
        valid_until=decision_at,
    )
    return AutonomousAccountState(
        account=account,
        portfolio=portfolio,
        exposure=exposure,
        budget=budget,
        available_at=max(exposure.portfolio_available_at, exposure.support_at, budget.available_at),
    )
