"""Pure opposite-crossover exit eligibility; no closing price, quantity or order.

Inputs use exact A60/A61/A66/A74 public contracts. M1/BID and header/key/UTC
contradictions raise ValueError; normal signal/state/age failures return reasons.
Signal age is explicit and inclusive at its limit. A fresh portfolio calculation
at proposal is required, with separate caller observation/publication assertions
covering all processed fill horizons and actual used mark availability (A68.1).
Known position/remaining quantity come from revalidated supplied A66 history.
Unknown valuation alone is not unknown position history and grants no risk approval.
No history authentication, implicit pending-state claim or broker verification.
"""
from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, DecimalException
from enum import StrEnum

from .autonomous_plans import DecisionKey
from .historical_bars import HistoricalView, PriceBasis
from .simulated_portfolio import PortfolioSnapshot
from .strategy_signals import Signal, StrategyDecision, evaluate_sma_crossover

__all__ = ['ExitEligibilityResult', 'ExitEligibilityReason', 'check_exit_eligibility']


class ExitEligibilityReason(StrEnum):
    ELIGIBLE = 'ELIGIBLE'
    INSUFFICIENT_HISTORY = 'INSUFFICIENT_HISTORY'
    HOLD_SIGNAL = 'HOLD_SIGNAL'
    FLAT_PORTFOLIO = 'FLAT_PORTFOLIO'
    SAME_DIRECTION = 'SAME_DIRECTION'
    STALE_PORTFOLIO = 'STALE_PORTFOLIO'
    STALE_SIGNAL = 'STALE_SIGNAL'
    SIGNAL_BEFORE_POSITION = 'SIGNAL_BEFORE_POSITION'


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError('Invalid exit eligibility data.')


def _utc(value: datetime) -> None:
    _require(type(value) is datetime and value.tzinfo is timezone.utc)


def _model(value, cls) -> None:
    _require(type(value) is cls)
    try:
        cls.__post_init__(value)
    except (ValueError, TypeError, AttributeError, DecimalException, OverflowError):
        raise ValueError('Invalid exit eligibility data.') from None


def _exact(value):
    if type(value) is Decimal:
        return (Decimal, value.as_tuple())
    if is_dataclass(value):
        return (type(value), tuple((f.name, _exact(getattr(value, f.name))) for f in fields(value)))
    return value


@dataclass(frozen=True, slots=True, kw_only=True)
class ExitEligibilityResult:
    eligible: bool
    reason: ExitEligibilityReason
    decision_at: datetime | None
    schema_version: int = 1
    simulation_only: bool = True
    broker_execution_authorized: bool = False

    def __post_init__(self) -> None:
        _require(type(self) is ExitEligibilityResult)
        _require(type(self.eligible) is bool and type(self.reason) is ExitEligibilityReason)
        _require(self.eligible == (self.reason is ExitEligibilityReason.ELIGIBLE))
        _require(type(self.schema_version) is int and self.schema_version == 1)
        _require(type(self.simulation_only) is bool and self.simulation_only)
        _require(type(self.broker_execution_authorized) is bool and not self.broker_execution_authorized)
        if self.decision_at is None:
            _require(self.reason is ExitEligibilityReason.INSUFFICIENT_HISTORY)
        else:
            _utc(self.decision_at)


def check_exit_eligibility(*, research: StrategyDecision, bid: HistoricalView,
                           portfolio: PortfolioSnapshot, key: DecisionKey,
                           proposed_at: datetime, portfolio_observed_at: datetime,
                           portfolio_available_at: datetime,
                           max_signal_age: timedelta) -> ExitEligibilityResult:
    """Return the first reason: history, HOLD, flat, stale state/signal, same side,
    then crossover at/before position opening. Reproduce research through A61;
    retain its existing available-observation/gap semantics without a new strategy.
    Malformed or contradictory evidence raises even for otherwise ineligible input.
    """
    for value, cls in ((research, StrategyDecision), (bid, HistoricalView),
                       (portfolio, PortfolioSnapshot), (key, DecisionKey)):
        _model(value, cls)
    for stamp in (proposed_at, portfolio_observed_at, portfolio_available_at):
        _utc(stamp)
    _require(type(max_signal_age) is timedelta and max_signal_age >= timedelta(0))
    _require(bid.symbol == research.symbol == key.symbol == portfolio.symbol)
    _require(bid.timeframe == research.timeframe == key.timeframe == timedelta(minutes=1))
    _require(bid.price_basis is research.price_basis is key.research_basis
             is portfolio.scope.instrument.price_basis is PriceBasis.BID)
    _require(bid.as_of == research.as_of <= proposed_at and portfolio.as_of <= proposed_at)
    _require(key.latest_close_at == research.decision_at and _exact(key.parameters) == _exact(research.parameters))
    _require(_exact(evaluate_sma_crossover(bid, research.parameters)) == _exact(research))
    _require(portfolio_observed_at <= portfolio_available_at <= proposed_at)
    support = [t for item in portfolio.processed_fills
               for t in (item.outcome.window.end_at, item.outcome.fill.evidence_available_at)]
    if portfolio.mark is not None:
        support.append(portfolio.mark.available_at)
    _require(not support or max(support) <= portfolio_observed_at)
    R = ExitEligibilityReason
    reason = R.ELIGIBLE
    if research.visible_bar_count < research.parameters.long_window + 1:
        reason = R.INSUFFICIENT_HISTORY
    elif research.signal is Signal.HOLD:
        reason = R.HOLD_SIGNAL
    elif portfolio.position is None:
        reason = R.FLAT_PORTFOLIO
    elif portfolio.as_of != proposed_at:
        reason = R.STALE_PORTFOLIO
    elif (proposed_at - research.as_of > max_signal_age
          or proposed_at - research.decision_at > max_signal_age):
        reason = R.STALE_SIGNAL
    elif research.signal is portfolio.position.direction:
        reason = R.SAME_DIRECTION
    elif research.decision_at <= portfolio.position.opened_at:
        reason = R.SIGNAL_BEFORE_POSITION
    return ExitEligibilityResult(eligible=reason is R.ELIGIBLE,
                                 reason=reason, decision_at=research.decision_at)
