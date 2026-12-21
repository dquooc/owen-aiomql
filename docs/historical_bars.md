# Historical bars and time-bounded views

A60 adds a standalone offline data contract in
aiomql_engine.historical_bars. Inputs are supplied explicitly in memory.
The module validates data and produces immutable visible datasets.

## Public API

- PriceBasis contains BID, ASK, MID and LAST.
- HistoricalBar represents one fixed-duration OHLC observation.
- HistoricalSeries owns a tuple of ordered, non-overlapping HistoricalBar values.
- HistoricalSeries.view(as_of=...) returns a standalone HistoricalView.
- HistoricalView contains its header, cutoff and visible bars only.

All three models are frozen, slotted, keyword-only dataclasses. Models require
their exact established types. There is no conversion from dicts, pandas objects,
raw enum strings or mutable collections. Import from the dedicated module.

## Numeric and time contracts

OHLC fields require exact finite Decimal values. Values retain their supplied
precision and exponent. Construction and visibility use comparisons without
price arithmetic, quantization or rounding, including under a restrictive Decimal
context. Zero and negative prices are supported when OHLC relationships hold.
Integers, floats, strings, bool, NaN and infinities are rejected as prices.

Timeframes require exact positive timedelta values and represent elapsed fixed
durations, down to one microsecond. The close-minus-open duration must equal the
timeframe. Integer seconds, library TimeFrame enums, calendar month labels and
other representations are rejected.

All timestamps and cutoffs require exact datetime values whose tzinfo is
timezone.utc. The caller converts source timestamps explicitly. Open precedes
close, and availability is at or after close. There are no current-time defaults
or host-timezone lookups.

## Series and provenance

Series metadata includes one symbol, timeframe and explicit price basis.
Every bar must match that header. Adjacent intervals may touch. Duplicate,
out-of-order and overlapping intervals are rejected. Gaps are accepted and
preserved as absent intervals. The API does not infer trading sessions or
calendar completeness and does not synthesize missing bars.

Symbol and provenance require nonempty exact strings with no surrounding
whitespace. Each bar carries its own caller-supplied provenance label, preserved
unchanged. Different labels in one series remain distinct. Labels describe source
assertions and provide no authentication or MT5 verification. Use dataset
identifiers appropriate for the consumer's access permissions.

Volume and spread are omitted from this version. There is no inferred zero,
implicit unit conversion, market-data acquisition, strategy or execution API.
The module supplies no custom serialization contract.

## Visibility

A bar is included exactly when close_at <= as_of and available_at <= as_of.
The result preserves source ordering. Availability need not increase with bar
time, so a delayed older bar can be absent while a later available bar is visible.

A view stores no source-series reference, future bar count or hidden bar data.
Pass the view to downstream consumers. The caller retaining the original series
remains responsible for keeping it outside the consumer's inputs.

Adding or replacing valid bars unavailable at a previous cutoff preserves that
cutoff's view. This is source-data visibility under caller assertions. It does
not establish when a terminal, broker or execution subsystem actually received
the data. Historical revisions require separately identified datasets with
truthful availability timestamps.

## Example

~~~python
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from aiomql_engine.historical_bars import (
    HistoricalBar, HistoricalSeries, PriceBasis,
)

bar = HistoricalBar(
    symbol="EURUSD",
    timeframe=timedelta(minutes=1),
    price_basis=PriceBasis.BID,
    open_at=datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc),
    close_at=datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc),
    available_at=datetime(2026, 1, 1, 0, 2, tzinfo=timezone.utc),
    open=Decimal("1.1000"),
    high=Decimal("1.1020"),
    low=Decimal("1.0990"),
    close=Decimal("1.1010"),
    provenance="synthetic-example-v1",
)
series = HistoricalSeries(
    symbol="EURUSD",
    timeframe=timedelta(minutes=1),
    price_basis=PriceBasis.BID,
    bars=(bar,),
)
assert series.view(
    as_of=datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc),
).bars == ()
assert series.view(
    as_of=datetime(2026, 1, 1, 0, 2, tzinfo=timezone.utc),
).bars == (bar,)
~~~

## Failure and resource boundary

Invalid field values raise a fixed ValueError without echoing caller values.
Missing or unsupported constructor arguments retain Python's standard TypeError.
The API does not coerce, sort, interpolate, deduplicate or repair input.

Validation and view operations perform no filesystem, SQLite, network,
environment or wall-clock access and create no background resources. The module
does not import native MetaTrader5 or live library components. Existing engine,
journal, monitoring, readiness and legacy market-data APIs retain their contracts.

## Offline verification

tests/offline/test_historical_bars.py covers numeric/time validation, homogeneous
series, gaps and overlaps, exact visibility boundaries, delayed availability,
causal invariance, immutability, provenance, future-data containment and resource
isolation in a fresh interpreter. Run with the repository's Python 3.13+
interpreter using -S -B, src and tests/offline on PYTHONPATH, and a fresh working
directory. Existing retained database fixtures are outside the test inputs.

## Kiểm tra khoảng trống trước khi backtest offline

Gọi `kiem_tra_lich_su(chuoi, as_of=moc_utc)` trong `aiomql_engine.kiem_tra_lich_su`.
Báo cáo đếm các nến đã đóng và đã công bố đến hết mốc UTC theo
`HistoricalSeries.view`. Mỗi phần tử của `khoang_trong` ghi mốc đóng nến trước
và mốc mở nến sau nếu hai nến khả dụng liên tiếp cách nhau một khoảng dương.
`tong_thoi_luong` cộng các khoảng này, không tính phần ngoài hai nến biên.

Khoảng trống có thể do nghỉ giao dịch, nến chưa công bố hoặc dữ liệu thiếu.
Hàm không suy đoán lịch, tạo lưới nến hay nội suy. Ví dụ, một khoảng trống
có thể biến mất đúng lúc nến ở giữa được công bố. `do_tre_lon_nhat` là giá trị
lớn nhất của `available_at - close_at` trên các nến khả dụng. Giá trị này bằng
`None` khi chưa có nến và bằng 0 khi mọi nến đều công bố ngay lúc đóng.
