"""Pure research signals over explicit A60 historical views."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import (
    Context, Decimal, DecimalException, DivisionByZero, Inexact,
    InvalidOperation, MAX_EMAX, MIN_EMIN, Overflow, ROUND_HALF_EVEN, Underflow,
)
from enum import StrEnum

from .historical_bars import HistoricalView, PriceBasis


__all__ = [
    "Signal", "SignalReason", "SmaCrossoverParameters",
    "StrategyDecision", "evaluate_sma_crossover",
]
_SMA_PRECISION = 34


class Signal(StrEnum):
    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"


class SignalReason(StrEnum):
    INSUFFICIENT_HISTORY = "INSUFFICIENT_HISTORY"
    BUY_CROSSOVER = "BUY_CROSSOVER"
    SELL_CROSSOVER = "SELL_CROSSOVER"
    NO_CROSSOVER = "NO_CROSSOVER"


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError("Invalid strategy signal data.")


def _utc(value: datetime) -> None:
    _require(type(value) is datetime and value.tzinfo is timezone.utc)


@dataclass(frozen=True, slots=True, kw_only=True)
class SmaCrossoverParameters:
    short_window: int
    long_window: int

    def __post_init__(self) -> None:
        _require(type(self) is SmaCrossoverParameters)
        _require(type(self.short_window) is int and type(self.long_window) is int)
        _require(0 < self.short_window < self.long_window)


def _crossover(previous_short: Decimal, previous_long: Decimal,
               current_short: Decimal, current_long: Decimal) -> tuple[Signal, SignalReason]:
    if previous_short <= previous_long and current_short > current_long:
        return Signal.BUY, SignalReason.BUY_CROSSOVER
    if previous_short >= previous_long and current_short < current_long:
        return Signal.SELL, SignalReason.SELL_CROSSOVER
    return Signal.HOLD, SignalReason.NO_CROSSOVER


@dataclass(frozen=True, slots=True, kw_only=True)
class StrategyDecision:
    """A deterministic research decision, with no execution capability."""

    signal: Signal
    reason: SignalReason
    parameters: SmaCrossoverParameters
    symbol: str
    timeframe: timedelta
    price_basis: PriceBasis
    as_of: datetime
    visible_bar_count: int
    decision_at: datetime | None
    previous_short_sma: Decimal | None
    previous_long_sma: Decimal | None
    current_short_sma: Decimal | None
    current_long_sma: Decimal | None
    schema_version: int = 1

    def __post_init__(self) -> None:
        _require(type(self) is StrategyDecision)
        _require(type(self.schema_version) is int and self.schema_version == 1)
        _require(type(self.signal) is Signal and type(self.reason) is SignalReason)
        _require(type(self.parameters) is SmaCrossoverParameters)
        SmaCrossoverParameters.__post_init__(self.parameters)
        _require(type(self.symbol) is str and bool(self.symbol) and self.symbol == self.symbol.strip())
        _require(type(self.timeframe) is timedelta and self.timeframe > timedelta(0))
        _require(type(self.price_basis) is PriceBasis)
        _utc(self.as_of)
        _require(type(self.visible_bar_count) is int and self.visible_bar_count >= 0)
        if self.visible_bar_count == 0:
            _require(self.decision_at is None)
        else:
            _utc(self.decision_at)
            _require(self.decision_at <= self.as_of)
        values = (self.previous_short_sma, self.previous_long_sma,
                  self.current_short_sma, self.current_long_sma)
        if self.visible_bar_count < self.parameters.long_window + 1:
            _require(self.signal is Signal.HOLD and self.reason is SignalReason.INSUFFICIENT_HISTORY)
            _require(all(value is None for value in values))
        else:
            _require(all(type(value) is Decimal and value.is_finite() for value in values))
            _require((self.signal, self.reason) == _crossover(*values))


def _context(precision: int) -> Context:
    return Context(
        prec=precision, rounding=ROUND_HALF_EVEN,
        Emin=MIN_EMIN, Emax=MAX_EMAX, capitals=1, clamp=0, flags=[],
        traps=[InvalidOperation, DivisionByZero, Overflow, Underflow],
    )


def _sma(values: tuple[Decimal, ...]) -> Decimal:
    # Align every coefficient exactly and reserve decimal carry digits for the sum.
    largest_adjusted = max(value.adjusted() for value in values)
    smallest_exponent = min(value.as_tuple().exponent for value in values)
    precision = max(1, largest_adjusted - smallest_exponent + 1) + len(str(len(values)))
    context = _context(precision)
    context.traps[Inexact] = True
    total = Decimal(0)
    for value in values:
        total = context.add(total, value)
    result = _context(_SMA_PRECISION).divide(total, Decimal(len(values)))
    _require(result.is_finite())
    return result


def evaluate_sma_crossover(view: HistoricalView,
                           parameters: SmaCrossoverParameters) -> StrategyDecision:
    """Evaluate consecutive available closes once, preserving gaps and explicit time."""
    _require(type(view) is HistoricalView and type(parameters) is SmaCrossoverParameters)
    try:
        HistoricalView.__post_init__(view)
        SmaCrossoverParameters.__post_init__(parameters)
        count = len(view.bars)
        common = dict(
            parameters=parameters, symbol=view.symbol, timeframe=view.timeframe,
            price_basis=view.price_basis, as_of=view.as_of, visible_bar_count=count,
            decision_at=view.bars[-1].close_at if count else None,
        )
        if count < parameters.long_window + 1:
            return StrategyDecision(
                signal=Signal.HOLD, reason=SignalReason.INSUFFICIENT_HISTORY,
                previous_short_sma=None, previous_long_sma=None,
                current_short_sma=None, current_long_sma=None, **common,
            )
        closes = tuple(bar.close for bar in view.bars[-(parameters.long_window + 1):])
        previous, current = closes[:-1], closes[1:]
        previous_short = _sma(previous[-parameters.short_window:])
        previous_long = _sma(previous)
        current_short = _sma(current[-parameters.short_window:])
        current_long = _sma(current)
        signal, reason = _crossover(previous_short, previous_long, current_short, current_long)
        return StrategyDecision(
            signal=signal, reason=reason,
            previous_short_sma=previous_short, previous_long_sma=previous_long,
            current_short_sma=current_short, current_long_sma=current_long, **common,
        )
    except (ValueError, TypeError, AttributeError, DecimalException, OverflowError):
        raise ValueError("Invalid strategy signal data.") from None
