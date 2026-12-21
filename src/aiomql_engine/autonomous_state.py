"""Immutable controller state over accepted offline simulation records."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum

from .autonomous_intent_bridge import (
    AutonomousIntentResult,
    CapturedRiskAssessment,
    _khop_intent,
)
from .autonomous_plans import TradeAction, TradeCandidate
from .historical_bars import HistoricalSeries, PriceBasis
from .simulated_fills import ExecutionPriceModel, FillCostPolicy, FillWindow, _policy_reason
from . import simulated_fills as a65
from .simulated_intents import SimulatedOrderIntent
from .simulated_portfolio import AccountingAction, AccountingFill, PortfolioSnapshot, ValuationStatus

__all__ = ["AutonomousState", "PendingScenario", "ControllerPhase", "RiskHealth"]


class ControllerPhase(StrEnum):
    SETTLED = "SETTLED"
    PENDING = "PENDING"


class RiskHealth(StrEnum):
    KNOWN = "KNOWN"
    BREACH = "BREACH"
    UNKNOWN = "UNKNOWN"


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError("Invalid autonomous controller state.")


def _utc(value: datetime) -> None:
    _require(type(value) is datetime and value.tzinfo is timezone.utc)


@dataclass(frozen=True, slots=True, kw_only=True)
class PendingScenario:
    """Original approved simulation records and an unresolved A65 window."""

    capture: CapturedRiskAssessment
    intent_result: AutonomousIntentResult
    window: FillWindow
    costs: FillCostPolicy
    accounting_action: AccountingAction
    proposed_at: datetime
    settlement_horizon: datetime
    schema_version: int = field(init=False, default=1)
    simulation_only: bool = field(init=False, default=True)
    broker_execution_authorized: bool = field(init=False, default=False)

    def __post_init__(self) -> None:
        _require(type(self) is PendingScenario and type(self.schema_version) is int and self.schema_version == 1)
        _require(self.simulation_only is True and self.broker_execution_authorized is False)
        _require(type(self.capture) is CapturedRiskAssessment and type(self.intent_result) is AutonomousIntentResult)
        _require(type(self.window) is FillWindow and type(self.costs) is FillCostPolicy)
        FillWindow.__post_init__(self.window)
        FillCostPolicy.__post_init__(self.costs)
        _utc(self.proposed_at)
        _utc(self.settlement_horizon)

        # Xác minh trực tiếp intent đã lưu, không tạo lại đề xuất.
        _require(type(self.intent) is SimulatedOrderIntent)
        try:
            SimulatedOrderIntent.__post_init__(self.intent)
            _require(_khop_intent(self.capture, self.intent_result))
        except (AttributeError, TypeError, ArithmeticError) as exc:
            raise ValueError("Dữ liệu kịch bản không hợp lệ.") from exc
        _utc(self.candidate.portfolio_observed_at)
        _utc(self.candidate.portfolio_available_at)

        _require(self.proposed_at == self.candidate.proposed_at == self.intent.proposed_at == self.window.start_at)
        _require(self.proposed_at < self.settlement_horizon == self.window.end_at)
        if self.candidate.action is TradeAction.CLOSE_FULL:
            _require(self.accounting_action is AccountingAction.CLOSE)
            _require(self.intent.volume == self.candidate.desired_close_volume)
        else:
            _require(self.accounting_action is AccountingAction.OPEN)

        # Validate A65's cost and scope requirements without selecting a source bar.
        basis = self.candidate.reference.price_basis
        if self.costs.price_model is ExecutionPriceModel.OPPOSITE_SIDE_SPREAD:
            basis = PriceBasis.BID if basis is PriceBasis.ASK else PriceBasis.ASK
        _require(_policy_reason(self.intent, self.candidate.key.symbol, basis, self.window, self.costs) is None)

    @property
    def candidate(self) -> TradeCandidate:
        return self.intent_result.candidate

    @property
    def intent(self) -> SimulatedOrderIntent:
        return self.intent_result.intent


@dataclass(frozen=True, slots=True, kw_only=True)
class DauVetKhongKhop:
    """Hai nến chứng minh nến đầu sau đề xuất và kết quả tại hạn gốc."""

    cho: PendingScenario
    luc: datetime
    ly_do: str
    bang_chung: HistoricalSeries
    ly_do_a65: a65.FillReason = field(init=False)

    def __post_init__(self) -> None:
        _utc(self.luc)
        _require(type(self.ly_do) is str and bool(self.ly_do.strip()))
        _require(type(self.cho) is PendingScenario and type(self.bang_chung) is HistoricalSeries)
        cho = self.cho
        _require(self.luc >= cho.settlement_horizon)
        ket_qua = a65.simulate_fill(cho.intent, self.bang_chung, window=cho.window, costs=cho.costs)
        _require(ket_qua.status is a65.FillStatus.NO_FILL
                 and ket_qua.reason is a65.FillReason.PRICE_IMPROVEMENT_UNSUPPORTED)
        truoc, sau = self.bang_chung.bars
        _require(truoc.open_at <= cho.proposed_at < sau.open_at == truoc.close_at)
        _require(truoc.available_at <= cho.settlement_horizon)
        object.__setattr__(self, "ly_do_a65", ket_qua.reason)


@dataclass(frozen=True, slots=True, kw_only=True)
class AutonomousState:
    """One logical controller snapshot. A66 owns the authoritative fill ledger."""

    run_scope: str
    symbol: str
    account_scope: str
    portfolio: PortfolioSnapshot
    portfolio_observed_at: datetime
    portfolio_available_at: datetime
    latest_considered_close_at: datetime | None
    last_settled_horizon: datetime | None
    risk_health: RiskHealth
    as_of: datetime
    provenance: str
    pending: PendingScenario | None = None
    lich_su_khong_khop: tuple[DauVetKhongKhop, ...] = ()
    schema_version: int = field(init=False, default=1)
    simulation_only: bool = field(init=False, default=True)
    broker_execution_authorized: bool = field(init=False, default=False)

    def __post_init__(self) -> None:
        _require(type(self) is AutonomousState and type(self.portfolio) is PortfolioSnapshot)
        _require(type(self.risk_health) is RiskHealth)
        for label in (self.run_scope, self.symbol, self.account_scope, self.provenance):
            _require(type(label) is str and bool(label) and label == label.strip())
        for stamp in (self.as_of, self.portfolio_observed_at, self.portfolio_available_at):
            _utc(stamp)

        portfolio = self.portfolio
        PortfolioSnapshot.__post_init__(portfolio)
        _require((self.symbol, self.account_scope) == (portfolio.symbol, portfolio.account_scope))
        _require(portfolio.as_of <= self.as_of)
        _require(self.portfolio_observed_at <= self.portfolio_available_at <= self.as_of)
        _require(portfolio.valuation_status is not ValuationStatus.UNVALUED or self.risk_health is not RiskHealth.KNOWN)

        latest = self.latest_considered_close_at
        settled = self.last_settled_horizon
        if latest is not None:
            _utc(latest)
            _require(latest <= self.as_of)
        if settled is not None:
            _utc(settled)
            _require(portfolio.scope.initial_at <= settled <= portfolio.as_of)

        for item in self.processed_fills:
            outcome = item.outcome
            research_close = outcome.intent.latest_visible_bar_at
            _require(latest is not None and research_close is not None and research_close <= latest)
            _require(settled is not None and outcome.window.end_at <= settled)
            _require(max(outcome.window.end_at, outcome.fill.evidence_available_at) <= self.portfolio_observed_at)
        if portfolio.mark is not None:
            _require(portfolio.mark.available_at <= self.portfolio_observed_at)

        _require(type(self.lich_su_khong_khop) is tuple)
        lan_truoc = None
        for dau in self.lich_su_khong_khop:
            _require(type(dau) is DauVetKhongKhop and dau.luc <= self.as_of)
            ung_vien = dau.cho.candidate
            _require(ung_vien.key.run_scope == self.run_scope and ung_vien.key.symbol == self.symbol
                     and ung_vien.portfolio_before.scope == portfolio.scope)
            _require(latest is not None and ung_vien.key.latest_close_at <= latest)
            if lan_truoc is not None:
                _require(lan_truoc.luc <= dau.cho.proposed_at
                         and lan_truoc.cho.candidate.key.latest_close_at < ung_vien.key.latest_close_at)
            lan_truoc = dau

        if self.pending is not None:
            _require(type(self.pending) is PendingScenario)
            PendingScenario.__post_init__(self.pending)
            candidate = self.pending.candidate
            if lan_truoc is not None:
                _require(lan_truoc.luc <= self.pending.proposed_at
                         and lan_truoc.cho.candidate.key.latest_close_at < candidate.key.latest_close_at)
            _require(candidate.key.run_scope == self.run_scope and candidate.portfolio_before is portfolio)
            _require(candidate.portfolio_observed_at == self.portfolio_observed_at
                     and candidate.portfolio_available_at == self.portfolio_available_at)
            _require(latest is not None and candidate.key.latest_close_at <= latest)
            _require(settled is None or settled <= self.pending.proposed_at)
            _require(self.pending.proposed_at <= self.as_of <= self.pending.settlement_horizon)

    @property
    def processed_fills(self) -> tuple[AccountingFill, ...]:
        return self.portfolio.processed_fills

    @property
    def phase(self) -> ControllerPhase:
        return ControllerPhase.SETTLED if self.pending is None else ControllerPhase.PENDING

    @property
    def verified_flat(self) -> bool:
        return (self.pending is None and self.risk_health is RiskHealth.KNOWN
                and self.portfolio.as_of == self.as_of and self.portfolio.valuation_status is ValuationStatus.FLAT)
