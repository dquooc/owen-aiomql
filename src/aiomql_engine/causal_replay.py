"""Finite research replay over explicit A60 availability and A61 decisions."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .historical_bars import HistoricalSeries, PriceBasis
from .strategy_signals import (
    Signal, SmaCrossoverParameters, StrategyDecision, evaluate_sma_crossover,
)


__all__ = ["ReplayStep", "ReplayResult", "run_sma_replay"]


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError("Invalid causal replay data.")


def _utc(value: datetime) -> None:
    _require(type(value) is datetime and value.tzinfo is timezone.utc)


def _interval(start_at: datetime, end_at: datetime) -> None:
    _utc(start_at)
    _utc(end_at)
    _require(start_at <= end_at)


@dataclass(frozen=True, slots=True, kw_only=True)
class ReplayStep:
    """One availability batch; the decision contains only its causal scope."""

    evaluated_at: datetime
    newly_available_bar_count: int
    decision: StrategyDecision

    def __post_init__(self) -> None:
        _require(type(self) is ReplayStep)
        _utc(self.evaluated_at)
        _require(type(self.decision) is StrategyDecision)
        StrategyDecision.__post_init__(self.decision)
        _require(self.decision.as_of == self.evaluated_at)
        _require(type(self.newly_available_bar_count) is int
                 and 0 < self.newly_available_bar_count <= self.decision.visible_bar_count)

    @property
    def latest_visible_bar_at(self) -> datetime:
        """Latest visible close, which may precede the evaluation timestamp."""
        return self.decision.decision_at

    @property
    def visible_bar_count(self) -> int:
        return self.decision.visible_bar_count


@dataclass(frozen=True, slots=True, kw_only=True)
class ReplayResult:
    """Immutable research record; source count/provenance stop at end_at."""

    symbol: str
    timeframe: timedelta
    price_basis: PriceBasis
    start_at: datetime
    end_at: datetime
    parameters: SmaCrossoverParameters
    source_bar_count: int
    provenance: tuple[str, ...]
    steps: tuple[ReplayStep, ...]
    schema_version: int = 1

    def __post_init__(self) -> None:
        _require(type(self) is ReplayResult)
        _require(type(self.schema_version) is int and self.schema_version == 1)
        _interval(self.start_at, self.end_at)
        # Reuse the accepted header contract without retaining source data.
        HistoricalSeries(symbol=self.symbol, timeframe=self.timeframe,
                         price_basis=self.price_basis, bars=())
        _require(type(self.parameters) is SmaCrossoverParameters)
        SmaCrossoverParameters.__post_init__(self.parameters)
        _require(type(self.source_bar_count) is int and self.source_bar_count >= 0)
        _require(type(self.provenance) is tuple)
        _require(all(type(label) is str and bool(label) and label == label.strip()
                     for label in self.provenance))
        _require(len(set(self.provenance)) == len(self.provenance) <= self.source_bar_count)
        _require(bool(self.provenance) == (self.source_bar_count > 0))
        _require(type(self.steps) is tuple)
        previous = None
        for step in self.steps:
            _require(type(step) is ReplayStep)
            ReplayStep.__post_init__(step)
            _require(self.start_at <= step.evaluated_at <= self.end_at)
            decision = step.decision
            _require((decision.symbol, decision.timeframe, decision.price_basis, decision.parameters)
                     == (self.symbol, self.timeframe, self.price_basis, self.parameters))
            _require(step.visible_bar_count <= self.source_bar_count)
            if previous is not None:
                _require(previous.evaluated_at < step.evaluated_at)
                _require(step.visible_bar_count == previous.visible_bar_count
                         + step.newly_available_bar_count)
                _require(previous.latest_visible_bar_at <= step.latest_visible_bar_at)
            previous = step
        if previous is not None:
            _require(previous.visible_bar_count == self.source_bar_count)

    @property
    def evaluated_step_count(self) -> int:
        return len(self.steps)

    @property
    def buy_count(self) -> int:
        return sum(step.decision.signal is Signal.BUY for step in self.steps)

    @property
    def sell_count(self) -> int:
        return sum(step.decision.signal is Signal.SELL for step in self.steps)

    @property
    def hold_count(self) -> int:
        return sum(step.decision.signal is Signal.HOLD for step in self.steps)


def run_sma_replay(series: HistoricalSeries, parameters: SmaCrossoverParameters,
                   *, start_at: datetime, end_at: datetime) -> ReplayResult:
    """Evaluate each distinct availability in the closed UTC interval once.

    Pre-start bars warm up A61. Simultaneous arrivals enter one A60 view together.
    Source bar order is never changed. Invalid input is rejected before evaluation;
    evaluator failures and caller interrupts propagate without retries or partial results.
    """
    _require(type(series) is HistoricalSeries and type(parameters) is SmaCrossoverParameters)
    try:
        _interval(start_at, end_at)
        HistoricalSeries.__post_init__(series)
        SmaCrossoverParameters.__post_init__(parameters)
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Invalid causal replay data.") from None

    known = tuple(bar for bar in series.bars if bar.available_at <= end_at)
    arrivals = {}
    for bar in known:
        if bar.available_at >= start_at:
            arrivals[bar.available_at] = arrivals.get(bar.available_at, 0) + 1
    steps = []
    # Only the availability clock is sorted, after A60 has validated source order.
    for evaluated_at in sorted(arrivals):
        view = series.view(as_of=evaluated_at)
        decision = evaluate_sma_crossover(view, parameters)
        steps.append(ReplayStep(
            evaluated_at=evaluated_at,
            newly_available_bar_count=arrivals[evaluated_at],
            decision=decision,
        ))
    return ReplayResult(
        symbol=series.symbol, timeframe=series.timeframe, price_basis=series.price_basis,
        start_at=start_at, end_at=end_at, parameters=parameters,
        source_bar_count=len(known),
        provenance=tuple(dict.fromkeys(bar.provenance for bar in known)),
        steps=tuple(steps),
    )
