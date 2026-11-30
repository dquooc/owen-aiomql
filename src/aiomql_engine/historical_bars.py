"""Immutable caller-supplied historical bars and causal, offline views."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from enum import StrEnum


__all__ = ["PriceBasis", "HistoricalBar", "HistoricalSeries", "HistoricalView"]


class PriceBasis(StrEnum):
    BID = "BID"
    ASK = "ASK"
    MID = "MID"
    LAST = "LAST"


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError("Invalid historical bar data.")


def _utc(value: datetime) -> None:
    _require(type(value) is datetime and value.tzinfo is timezone.utc)


def _header(symbol: str, timeframe: timedelta, price_basis: PriceBasis) -> None:
    _require(type(symbol) is str and bool(symbol) and symbol == symbol.strip())
    _require(type(timeframe) is timedelta and timeframe > timedelta(0))
    _require(type(price_basis) is PriceBasis)


@dataclass(frozen=True, slots=True, kw_only=True)
class HistoricalBar:
    """One fixed-duration OHLC observation with caller-asserted provenance."""

    symbol: str
    timeframe: timedelta
    price_basis: PriceBasis
    open_at: datetime
    close_at: datetime
    available_at: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    provenance: str

    def __post_init__(self) -> None:
        _require(type(self) is HistoricalBar)
        _header(self.symbol, self.timeframe, self.price_basis)
        _utc(self.open_at)
        _utc(self.close_at)
        _utc(self.available_at)
        _require(self.open_at < self.close_at)
        _require(self.close_at - self.open_at == self.timeframe)
        _require(self.available_at >= self.close_at)
        prices = (self.open, self.high, self.low, self.close)
        _require(all(type(price) is Decimal and price.is_finite() for price in prices))
        _require(self.low <= self.open <= self.high and self.low <= self.close <= self.high)
        _require(type(self.provenance) is str and bool(self.provenance)
                 and self.provenance == self.provenance.strip())


def _bars(symbol: str, timeframe: timedelta, price_basis: PriceBasis,
          bars: tuple[HistoricalBar, ...]) -> None:
    _header(symbol, timeframe, price_basis)
    _require(type(bars) is tuple)
    previous_close = None
    for bar in bars:
        _require(type(bar) is HistoricalBar)
        HistoricalBar.__post_init__(bar)
        _require(bar.symbol == symbol and bar.timeframe == timeframe and bar.price_basis is price_basis)
        _require(previous_close is None or previous_close <= bar.open_at)
        previous_close = bar.close_at


@dataclass(frozen=True, slots=True, kw_only=True)
class HistoricalSeries:
    """Ordered non-overlapping bars. Gaps remain explicit absent intervals."""

    symbol: str
    timeframe: timedelta
    price_basis: PriceBasis
    bars: tuple[HistoricalBar, ...]

    def __post_init__(self) -> None:
        _require(type(self) is HistoricalSeries)
        _bars(self.symbol, self.timeframe, self.price_basis, self.bars)

    def view(self, *, as_of: datetime) -> "HistoricalView":
        """Return only bars closed and available by the explicit UTC cutoff."""
        HistoricalSeries.__post_init__(self)
        _utc(as_of)
        visible = tuple(bar for bar in self.bars
                        if bar.close_at <= as_of and bar.available_at <= as_of)
        return HistoricalView(
            symbol=self.symbol,
            timeframe=self.timeframe,
            price_basis=self.price_basis,
            as_of=as_of,
            bars=visible,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class HistoricalView:
    """A standalone visible dataset with no reference to the source series."""

    symbol: str
    timeframe: timedelta
    price_basis: PriceBasis
    as_of: datetime
    bars: tuple[HistoricalBar, ...]

    def __post_init__(self) -> None:
        _require(type(self) is HistoricalView)
        _utc(self.as_of)
        _bars(self.symbol, self.timeframe, self.price_basis, self.bars)
        _require(all(bar.close_at <= self.as_of and bar.available_at <= self.as_of
                     for bar in self.bars))
