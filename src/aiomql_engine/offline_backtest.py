"""Pure, finite scenario composition over the accepted A60-A66 contracts."""

from dataclasses import dataclass, fields, is_dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal, DecimalException
from enum import StrEnum

from .historical_bars import HistoricalSeries
from .strategy_signals import Signal, SmaCrossoverParameters, StrategyDecision
from .causal_replay import ReplayResult, run_sma_replay
from .risk_evaluation import AccountRiskSnapshot, InstrumentRiskMetadata, RiskPolicy, RiskStatus
from .simulated_intents import (
    SimulationRiskEvidence, SimulatedIntentProposal, IntentOutcome, IntentReason,
    IntentStatus, build_simulated_intent,
)
from .simulated_fills import FillWindow, FillCostPolicy, FillOutcome, FillStatus, simulate_fill
from .simulated_portfolio import (
    AccountingAction, AccountingFill, PortfolioScope, PortfolioSnapshot,
    SimulatedPosition, ValuationMark, account_portfolio,
)

__all__ = [
    "BacktestConfig", "ScenarioRiskInputs", "ScenarioPlan", "ScenarioOutcome",
    "BacktestResult", "BacktestLimitation", "run_offline_backtest",
]


class BacktestLimitation(StrEnum):
    CALLER_SELECTED_SCENARIOS = "CALLER_SELECTED_SCENARIOS"
    CALLER_ASSERTED_PROVENANCE_AND_AVAILABILITY = "CALLER_ASSERTED_PROVENANCE_AND_AVAILABILITY"
    CALLER_ASSERTED_EXPOSURE_NO_RESERVATION = "CALLER_ASSERTED_EXPOSURE_NO_RESERVATION"
    RETROSPECTIVE_FILL_ASSUMPTIONS = "RETROSPECTIVE_FILL_ASSUMPTIONS"
    POST_FILL_RISK_UNVALIDATED = "POST_FILL_RISK_UNVALIDATED"
    SINGLE_POSITION_FIXED_LINEAR_CONVERSION = "SINGLE_POSITION_FIXED_LINEAR_CONVERSION"
    NO_AUTOMATIC_STOPS_REVERSAL_OR_RECOVERY = "NO_AUTOMATIC_STOPS_REVERSAL_OR_RECOVERY"
    NO_AUTHENTICATED_IDENTITY_OR_CROSS_RUN_EXACTLY_ONCE = "NO_AUTHENTICATED_IDENTITY_OR_CROSS_RUN_EXACTLY_ONCE"
    GROSS_MARK_EXCLUDES_FUTURE_FEES_AND_FINANCING = "GROSS_MARK_EXCLUDES_FUTURE_FEES_AND_FINANCING"


_LIMITATIONS = tuple(BacktestLimitation)


def _require(condition):
    if not condition:
        raise ValueError("Invalid offline backtest data.")


def _utc(value):
    _require(type(value) is datetime and value.tzinfo is timezone.utc)


def _text(value):
    _require(type(value) is str and bool(value) and value == value.strip())


def _model(value, cls):
    _require(type(value) is cls)
    cls.__post_init__(value)


def _optional(value, cls):
    if value is not None:
        _model(value, cls)


def _exact(value):
    """Representation-sensitive equality for binding, never a market identity."""
    if type(value) is Decimal:
        return (Decimal, value.as_tuple())
    if type(value) is tuple:
        return tuple(_exact(item) for item in value)
    if is_dataclass(value):
        return (type(value), tuple((item.name, _exact(getattr(value, item.name))) for item in fields(value)))
    return value


@dataclass(frozen=True, slots=True, kw_only=True)
class BacktestConfig:
    start_at: datetime
    end_at: datetime
    parameters: SmaCrossoverParameters
    risk_policy: RiskPolicy
    risk_policy_available_at: datetime
    risk_policy_provenance: str
    portfolio_scope: PortfolioScope

    def __post_init__(self):
        _require(type(self) is BacktestConfig)
        for stamp in (self.start_at, self.end_at, self.risk_policy_available_at):
            _utc(stamp)
        _require(self.risk_policy_available_at <= self.start_at <= self.end_at)
        _text(self.risk_policy_provenance)
        _model(self.parameters, SmaCrossoverParameters)
        _model(self.risk_policy, RiskPolicy)
        _model(self.portfolio_scope, PortfolioScope)
        scope = self.portfolio_scope
        _require(scope.initial_at == self.start_at)
        _require(self.end_at <= scope.history_complete_through and self.end_at <= scope.instrument.valid_until)


@dataclass(frozen=True, slots=True, kw_only=True)
class ScenarioRiskInputs:
    account: AccountRiskSnapshot
    instrument: InstrumentRiskMetadata
    account_available_at: datetime
    instrument_available_at: datetime
    expected_position: SimulatedPosition | None
    state_mark: ValuationMark | None
    exposure_provenance: str

    def __post_init__(self):
        _require(type(self) is ScenarioRiskInputs)
        _model(self.account, AccountRiskSnapshot)
        _model(self.instrument, InstrumentRiskMetadata)
        _optional(self.expected_position, SimulatedPosition)
        _optional(self.state_mark, ValuationMark)
        _text(self.exposure_provenance)
        for available, observed in ((self.account_available_at, self.account.observed_at),
                                    (self.instrument_available_at, self.instrument.observed_at)):
            _utc(available)
            _require(observed <= available)


@dataclass(frozen=True, slots=True, kw_only=True)
class ScenarioPlan:
    """Explicit hypothetical prices, quantity, action and dated caller assertions."""

    proposal: SimulatedIntentProposal
    action: AccountingAction
    risk_inputs: ScenarioRiskInputs
    price_assumptions_at: datetime
    research_provenance: str
    proposal_provenance: str
    execution_series: HistoricalSeries
    fill_window: FillWindow
    fill_costs: FillCostPolicy
    fill_costs_available_at: datetime
    fill_policy_provenance: str
    settlement_mark: ValuationMark | None

    def __post_init__(self):
        _require(type(self) is ScenarioPlan and type(self.action) is AccountingAction)
        for value, cls in ((self.proposal, SimulatedIntentProposal), (self.risk_inputs, ScenarioRiskInputs),
                           (self.execution_series, HistoricalSeries), (self.fill_window, FillWindow),
                           (self.fill_costs, FillCostPolicy)):
            _model(value, cls)
        _optional(self.settlement_mark, ValuationMark)
        for label in (self.research_provenance, self.proposal_provenance, self.fill_policy_provenance):
            _text(label)
        proposed = self.proposal.proposed_at
        for stamp in (self.price_assumptions_at, self.fill_costs_available_at,
                      self.risk_inputs.account_available_at, self.risk_inputs.instrument_available_at):
            _utc(stamp)
            _require(stamp <= proposed)
        _require(self.proposal.trade.decision.as_of <= proposed == self.fill_window.start_at)
        symbol = self.proposal.trade.decision.symbol
        _require(self.execution_series.symbol == self.fill_costs.symbol == symbol)


def _state_consistency(before, proposal, action, account, instrument, expected_position):
    """Bind A63 caller exposure to an A66 known state; do not compute new risk."""
    scope = before.scope
    _require(before.as_of == proposal.proposed_at and before.equity is not None)
    # A derived account observation is a knowledge cutoff, not a backdated fill time.
    # A66 requires the declared horizon as well as fill evidence to be available;
    # a validated FILLED horizon already bounds its execution/evidence timestamps.
    supporting_times = [item.outcome.window.end_at for item in before.processed_fills]
    if before.mark is not None:
        supporting_times.append(before.mark.available_at)
    # With no derived state, the independently supplied initial account may be older.
    _require(not supporting_times or max(supporting_times) <= account.observed_at)
    _require(account.equity == before.equity and _exact(expected_position) == _exact(before.position))
    _require(account.symbol == instrument.symbol == scope.instrument.symbol == proposal.trade.decision.symbol)
    _require(account.currency == scope.account_currency and proposal.volume_units == scope.volume_units)
    _require(account.exposure_complete and account.pending_risk == Decimal(0) and account.existing_risk is not None)
    if before.position is None:
        _require(account.existing_risk == Decimal(0) and action is AccountingAction.OPEN)
    else:
        _require(account.existing_risk > 0 and action is AccountingAction.CLOSE)
        _require(proposal.trade.decision.signal is not before.position.direction
                 and proposal.volume <= before.position.volume)
    fixed = scope.instrument
    for name in ("symbol", "price_basis", "loss_model", "loss_currency", "conversion_currency",
                 "volume_min", "volume_max", "volume_step"):
        _require(getattr(instrument, name) == getattr(fixed, name))
    # Missing monetary inputs must reach A63's explicit rejection, never be repaired.
    for name in ("loss_per_price_unit_per_volume", "conversion_to_account"):
        actual = getattr(instrument, name)
        _require(actual is None or actual == getattr(fixed, name))


@dataclass(frozen=True, slots=True, kw_only=True)
class ScenarioOutcome:
    """Only evaluated stage records; no raw future series or unused marks retained."""

    decision: StrategyDecision
    proposal: SimulatedIntentProposal
    action: AccountingAction
    historical_provenance: tuple[str, ...]
    risk_evidence: SimulationRiskEvidence
    intent_outcome: IntentOutcome
    fill_outcome: FillOutcome | None
    portfolio_before: PortfolioSnapshot
    portfolio_after: PortfolioSnapshot
    fill_window: FillWindow
    fill_costs: FillCostPolicy
    account_available_at: datetime
    instrument_available_at: datetime
    fill_costs_available_at: datetime
    exposure_provenance: str
    fill_policy_provenance: str

    def __post_init__(self):
        _require(type(self) is ScenarioOutcome and type(self.action) is AccountingAction)
        for value, cls in ((self.decision, StrategyDecision), (self.proposal, SimulatedIntentProposal),
                           (self.intent_outcome, IntentOutcome), (self.portfolio_before, PortfolioSnapshot),
                           (self.portfolio_after, PortfolioSnapshot), (self.fill_window, FillWindow),
                           (self.fill_costs, FillCostPolicy)):
            _model(value, cls)
        _require(self.decision.signal in (Signal.BUY, Signal.SELL))
        _require(_exact(self.decision) == _exact(self.proposal.trade.decision))
        _require(type(self.historical_provenance) is tuple and bool(self.historical_provenance))
        for label in (*self.historical_provenance, self.exposure_provenance, self.fill_policy_provenance):
            _text(label)
        _require(len(set(self.historical_provenance)) == len(self.historical_provenance))
        evidence = self.risk_evidence
        # A64 reproduces and checks captured inputs; never reset an existing evidence object.
        _require(type(evidence) is SimulationRiskEvidence)
        _require(_exact(evidence) == _exact(replace(evidence)))
        bound = build_simulated_intent(self.decision, evidence.risk_decision,
                                      proposal=self.proposal, evidence=evidence)
        _require(bound.reason in (IntentReason.ELIGIBLE, IntentReason.RISK_REJECTED, IntentReason.VOLUME_MISMATCH))
        _require(_exact(bound) == _exact(self.intent_outcome))
        _require(_exact(evidence.trade) == _exact(self.proposal.trade)
                 and evidence.proposed_at == self.proposal.proposed_at)
        _require(evidence.research_provenance in self.historical_provenance)
        _require(self.decision.as_of <= self.proposal.proposed_at == self.fill_window.start_at)
        for available, observed in ((self.account_available_at, evidence.account.observed_at),
                                    (self.instrument_available_at, evidence.instrument.observed_at),
                                    (self.fill_costs_available_at, None)):
            _utc(available)
            _require(available <= self.proposal.proposed_at and (observed is None or observed <= available))
        before, after = self.portfolio_before, self.portfolio_after
        _require(before.scope == after.scope and after.as_of == self.fill_window.end_at)
        _state_consistency(before, self.proposal, self.action, evidence.account, evidence.instrument, before.position)
        ledger = before.processed_fills
        if bound.intent is None:
            _require(self.fill_outcome is None)
        else:
            _model(self.fill_outcome, FillOutcome)
            _require(_exact(self.fill_outcome.intent) == _exact(bound.intent))
            _require(self.fill_outcome.window == self.fill_window and self.fill_outcome.costs == self.fill_costs)
            if self.fill_outcome.status is FillStatus.FILLED:
                ledger += (AccountingFill(outcome=self.fill_outcome, action=self.action, account_scope=before.account_scope),)
        _require(after.processed_fills == ledger)

    @property
    def risk_decision(self):
        return self.risk_evidence.risk_decision

    @property
    def settled_at(self):
        return self.portfolio_after.as_of


@dataclass(frozen=True, slots=True, kw_only=True)
class BacktestResult:
    config: BacktestConfig
    replay: ReplayResult
    scenarios: tuple[ScenarioOutcome, ...]
    final_portfolio: PortfolioSnapshot
    limitations: tuple[BacktestLimitation, ...] = _LIMITATIONS
    schema_version: int = 1
    simulation_only: bool = True
    broker_execution_authorized: bool = False
    post_fill_risk_validated: bool = False

    def __post_init__(self):
        _require(type(self) is BacktestResult)
        _require(type(self.schema_version) is int and self.schema_version == 1)
        _require(self.simulation_only is True and self.broker_execution_authorized is False
                 and self.post_fill_risk_validated is False)
        _require(type(self.limitations) is tuple and self.limitations == _LIMITATIONS
                 and all(type(item) is BacktestLimitation for item in self.limitations))
        _model(self.config, BacktestConfig)
        _model(self.replay, ReplayResult)
        _model(self.final_portfolio, PortfolioSnapshot)
        config, replay, scope = self.config, self.replay, self.config.portfolio_scope
        _require((replay.start_at, replay.end_at, replay.parameters) == (config.start_at, config.end_at, config.parameters))
        _require((replay.symbol, replay.price_basis) == (scope.instrument.symbol, scope.instrument.price_basis))
        _require(type(self.scenarios) is tuple)
        ledger, previous = (), None
        for scenario in self.scenarios:
            _model(scenario, ScenarioOutcome)
            _require(any(_exact(step.decision) == _exact(scenario.decision) for step in replay.steps))
            _require(scenario.portfolio_before.scope == scope and scenario.portfolio_before.processed_fills == ledger)
            _require(_exact(scenario.risk_evidence.policy) == _exact(config.risk_policy))
            _require(config.start_at <= scenario.decision.as_of <= scenario.proposal.proposed_at
                     <= scenario.settled_at <= config.end_at)
            _require(all(label in replay.provenance for label in scenario.historical_provenance))
            if previous is not None:
                _require(previous.decision.as_of < scenario.decision.as_of
                         and previous.settled_at < scenario.proposal.proposed_at)
            ledger, previous = scenario.portfolio_after.processed_fills, scenario
        _require(self.final_portfolio.scope == scope and self.final_portfolio.as_of == config.end_at
                 and self.final_portfolio.processed_fills == ledger)

    @property
    def buy_count(self):
        return self.replay.buy_count

    @property
    def sell_count(self):
        return self.replay.sell_count

    @property
    def hold_count(self):
        return self.replay.hold_count

    @property
    def scenario_count(self):
        return len(self.scenarios)

    @property
    def unplanned_decisions(self):
        planned = tuple(item.decision.as_of for item in self.scenarios)
        return tuple(step.decision for step in self.replay.steps
                     if step.decision.signal in (Signal.BUY, Signal.SELL) and step.evaluated_at not in planned)

    @property
    def no_plan_count(self):
        return len(self.unplanned_decisions)

    @property
    def risk_approval_count(self):
        return sum(item.risk_decision.status is RiskStatus.APPROVED_FOR_SIMULATION for item in self.scenarios)

    @property
    def risk_rejection_count(self):
        return sum(item.risk_decision.status is RiskStatus.REJECTED for item in self.scenarios)

    @property
    def intent_count(self):
        return sum(item.intent_outcome.status is IntentStatus.CREATED for item in self.scenarios)

    @property
    def no_intent_count(self):
        return sum(item.intent_outcome.status is IntentStatus.NO_INTENT for item in self.scenarios)

    @property
    def filled_count(self):
        return sum(item.fill_outcome is not None and item.fill_outcome.status is FillStatus.FILLED for item in self.scenarios)

    @property
    def no_fill_count(self):
        return sum(item.fill_outcome is not None and item.fill_outcome.status is FillStatus.NO_FILL for item in self.scenarios)


def run_offline_backtest(research: HistoricalSeries, plans: tuple[ScenarioPlan, ...], *,
                         config: BacktestConfig, final_mark: ValuationMark | None) -> BacktestResult:
    """Run finite caller-selected scenarios, failing the whole run on invalid input.

    Missing plans are explicit no-trade decisions. A63 rejection, A64 quantity
    mismatch and A65 NO_FILL remain successful, separately classified outcomes.
    No policy, trade, fill, mark, risk reservation or closing action is inferred.
    """
    try:
        _model(research, HistoricalSeries)
        _model(config, BacktestConfig)
        _optional(final_mark, ValuationMark)
        _require(type(plans) is tuple)
        scope = config.portfolio_scope
        _require((research.symbol, research.price_basis) == (scope.instrument.symbol, scope.instrument.price_basis))
        replay = run_sma_replay(research, config.parameters, start_at=config.start_at, end_at=config.end_at)
        # Validate the entire explicit schedule before producing any stage outcomes.
        scheduled, previous = [], None
        for plan in plans:
            _model(plan, ScenarioPlan)
            decision = next((step.decision for step in replay.steps
                             if _exact(step.decision) == _exact(plan.proposal.trade.decision)), None)
            _require(decision is not None and decision.signal in (Signal.BUY, Signal.SELL))
            _require(config.start_at <= decision.as_of <= plan.proposal.proposed_at
                     <= plan.fill_window.end_at <= config.end_at)
            if previous is not None:
                _require(previous.proposal.trade.decision.as_of < decision.as_of
                         and previous.fill_window.end_at < plan.proposal.proposed_at)
            visible = research.view(as_of=decision.as_of)
            provenance = tuple(dict.fromkeys(bar.provenance for bar in visible.bars))
            _require(plan.research_provenance in provenance)
            scheduled.append((plan, decision, provenance))
            previous = plan
        ledger, outcomes = (), []
        for plan, decision, provenance in scheduled:
            inputs, proposal = plan.risk_inputs, plan.proposal
            before = account_portfolio(scope, ledger, as_of=proposal.proposed_at, mark=inputs.state_mark)
            _state_consistency(before, proposal, plan.action, inputs.account, inputs.instrument, inputs.expected_position)
            evidence = SimulationRiskEvidence(trade=proposal.trade, account=inputs.account, instrument=inputs.instrument,
                policy=config.risk_policy, proposed_at=proposal.proposed_at, price_assumptions_at=plan.price_assumptions_at,
                volume_units=proposal.volume_units, research_provenance=plan.research_provenance,
                proposal_provenance=plan.proposal_provenance)
            intent = build_simulated_intent(decision, evidence.risk_decision, proposal=proposal, evidence=evidence)
            fill = None
            if intent.intent is not None:
                fill = simulate_fill(intent.intent, plan.execution_series, window=plan.fill_window, costs=plan.fill_costs)
                if fill.status is FillStatus.FILLED:
                    ledger += (AccountingFill(outcome=fill, action=plan.action, account_scope=scope.account_scope),)
            after = account_portfolio(scope, ledger, as_of=plan.fill_window.end_at, mark=plan.settlement_mark)
            outcomes.append(ScenarioOutcome(decision=decision, proposal=proposal, action=plan.action,
                historical_provenance=provenance, risk_evidence=evidence, intent_outcome=intent, fill_outcome=fill,
                portfolio_before=before, portfolio_after=after, fill_window=plan.fill_window, fill_costs=plan.fill_costs,
                account_available_at=inputs.account_available_at, instrument_available_at=inputs.instrument_available_at,
                fill_costs_available_at=plan.fill_costs_available_at, exposure_provenance=inputs.exposure_provenance,
                fill_policy_provenance=plan.fill_policy_provenance))
        final = account_portfolio(scope, ledger, as_of=config.end_at, mark=final_mark)
        return BacktestResult(config=config, replay=replay, scenarios=tuple(outcomes), final_portfolio=final)
    except (ValueError, TypeError, AttributeError, DecimalException):
        raise ValueError("Invalid offline backtest data.") from None
