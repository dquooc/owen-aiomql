"""A60 historical bars and causal visibility, entirely offline."""
from dataclasses import FrozenInstanceError, asdict, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, Inexact, localcontext
import importlib
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
MODULE = "aiomql_engine.historical_bars"


class HistoricalBarTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec(MODULE), "A60 historical bars module missing")
        self.api = importlib.import_module(MODULE)
        self.start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.frame = timedelta(minutes=1)
        self.microsecond = timedelta(microseconds=1)

    def bar(self, offset=0, **changes):
        opening = self.start + self.frame * offset
        values = dict(
            symbol="EURUSD", timeframe=self.frame, price_basis=self.api.PriceBasis.BID,
            open_at=opening, close_at=opening + self.frame, available_at=opening + self.frame,
            open=Decimal("1.10"), high=Decimal("1.30"), low=Decimal("1.00"),
            close=Decimal("1.20"), provenance="synthetic-a60-v1",
        )
        values.update(changes)
        return self.api.HistoricalBar(**values)

    def series(self, *bars, **changes):
        values = dict(symbol="EURUSD", timeframe=self.frame,
                      price_basis=self.api.PriceBasis.BID, bars=tuple(bars))
        values.update(changes)
        return self.api.HistoricalSeries(**values)

    def test_empty_series_keeps_explicit_header_and_cutoff(self):
        view = self.series().view(as_of=self.start)
        self.assertEqual(view.bars, ())
        self.assertEqual((view.symbol, view.timeframe, view.price_basis, view.as_of),
                         ("EURUSD", self.frame, self.api.PriceBasis.BID, self.start))

    def test_single_bar_is_visible_at_close_and_preserves_provenance(self):
        bar = self.bar()
        view = self.series(bar).view(as_of=self.start + self.frame)
        self.assertEqual(view.bars, (bar,))
        self.assertEqual(view.bars[0].provenance, "synthetic-a60-v1")

    def test_multiple_adjacent_bars_preserve_order(self):
        bars = (self.bar(), self.bar(1), self.bar(2))
        self.assertEqual(self.series(*bars).view(as_of=self.start + 3*self.frame).bars, bars)

    def test_models_are_immutable_and_have_no_mutable_attribute_dictionary(self):
        bar = self.bar()
        series = self.series(bar)
        view = series.view(as_of=bar.close_at)
        for value in (bar, series, view):
            with self.subTest(model=type(value).__name__):
                with self.assertRaises(FrozenInstanceError):
                    value.symbol = "OTHER"
                self.assertFalse(hasattr(value, "__dict__"))
        self.assertIs(type(series.bars), tuple)
        self.assertIs(type(view.bars), tuple)

    def test_prices_require_exact_finite_decimal_values(self):
        for field in ("open", "high", "low", "close"):
            for value in (1, 1.2, True, "1.2", None, Decimal("NaN"),
                          Decimal("sNaN"), Decimal("Infinity"), Decimal("-Infinity")):
                with self.subTest(field=field, value=repr(value)), self.assertRaises(ValueError):
                    self.bar(**{field: value})

    def test_decimal_precision_survives_restrictive_context_without_rounding(self):
        prices = dict(open=Decimal("123456789.123456789"), close=Decimal("123456789.123456790"),
                      low=Decimal("123456789.123456788"), high=Decimal("123456789.123456791"))
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            bar = self.bar(**prices)
            view = self.series(bar).view(as_of=bar.close_at)
        self.assertEqual(view.bars[0].open.as_tuple(), prices["open"].as_tuple())
        self.assertEqual(view.bars[0].close.as_tuple(), prices["close"].as_tuple())

    def test_finite_zero_and_negative_prices_are_preserved(self):
        bar = self.bar(open=Decimal("-1.00"), high=Decimal("0.00"),
                       low=Decimal("-2.00"), close=Decimal("0.00"))
        self.assertEqual(self.series(bar).view(as_of=bar.close_at).bars[0].open, Decimal("-1.00"))

    def test_contradictory_ohlc_is_rejected(self):
        for changes in (dict(low=Decimal("1.11")), dict(high=Decimal("1.19")),
                        dict(low=Decimal("2")), dict(close=Decimal("1.31"))):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.bar(**changes)

    def test_flat_bar_is_valid(self):
        bar = self.bar(open=Decimal("1"), high=Decimal("1"), low=Decimal("1"), close=Decimal("1"))
        self.assertEqual(self.series(bar).view(as_of=bar.close_at).bars, (bar,))

    def test_timestamps_require_exact_canonical_utc_datetime(self):
        values = (None, 1, "2026-01-01", self.start.replace(tzinfo=None),
                  self.start.astimezone(timezone(timedelta(hours=7))))
        for field in ("open_at", "close_at", "available_at"):
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    self.bar(**{field: value})

    def test_invalid_interval_and_early_availability_are_rejected(self):
        for changes in (dict(close_at=self.start), dict(close_at=self.start-self.frame),
                        dict(available_at=self.start+self.frame-self.microsecond),
                        dict(close_at=self.start+2*self.frame, available_at=self.start+2*self.frame)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.bar(**changes)

    def test_timeframe_requires_exact_positive_timedelta(self):
        for value in (60, 60.0, True, "M1", None, timedelta(0), -self.frame):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.bar(timeframe=value)
            with self.subTest(series_value=value), self.assertRaises(ValueError):
                self.series(timeframe=value)

    def test_microsecond_timeframe_uses_exact_duration(self):
        bar = self.bar(timeframe=self.microsecond, close_at=self.start+self.microsecond,
                       available_at=self.start+self.microsecond)
        series = self.series(bar, timeframe=self.microsecond)
        self.assertEqual(series.view(as_of=self.start+self.microsecond).bars, (bar,))

    def test_all_price_bases_are_explicit_and_raw_strings_are_rejected(self):
        for basis in self.api.PriceBasis:
            bar = self.bar(price_basis=basis)
            self.assertEqual(self.series(bar, price_basis=basis).price_basis, basis)
        for value in ("BID", "ASK", "MID", "LAST", None, 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.bar(price_basis=value)

    def test_symbol_and_provenance_are_explicit_nonblank_strings(self):
        for field in ("symbol", "provenance"):
            for value in ("", " ", " padded ", None, 1, True):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    self.bar(**{field: value})
        with self.assertRaises(TypeError):
            self.api.HistoricalBar(symbol="EURUSD")

    def test_duplicate_bars_and_duplicate_open_timestamps_are_rejected(self):
        bar = self.bar()
        for other in (bar, replace(bar, close=Decimal("1.21"))):
            with self.subTest(other=other), self.assertRaises(ValueError):
                self.series(bar, other)

    def test_out_of_order_bars_are_rejected_without_sorting(self):
        later, earlier = self.bar(1), self.bar()
        supplied = (later, earlier)
        with self.assertRaises(ValueError):
            self.series(*supplied)
        self.assertEqual(supplied, (later, earlier))

    def test_overlapping_intervals_are_rejected(self):
        overlapping = self.bar(open_at=self.start+timedelta(seconds=30),
                               close_at=self.start+timedelta(seconds=90),
                               available_at=self.start+timedelta(seconds=90))
        with self.assertRaises(ValueError):
            self.series(self.bar(), overlapping)

    def test_gaps_remain_visible_without_synthesized_bars(self):
        first, later = self.bar(), self.bar(4)
        view = self.series(first, later).view(as_of=later.close_at)
        self.assertEqual(view.bars, (first, later))
        self.assertEqual(len(view.bars), 2)
        self.assertEqual(view.bars[1].open_at, self.start+4*self.frame)

    def test_mixed_symbol_timeframe_and_basis_are_rejected(self):
        other_frame = self.bar(1, timeframe=2*self.frame, close_at=self.start+3*self.frame,
                               available_at=self.start+3*self.frame)
        for other in (self.bar(1, symbol="GBPUSD"),
                      self.bar(1, price_basis=self.api.PriceBasis.ASK), other_frame):
            with self.subTest(other=other), self.assertRaises(ValueError):
                self.series(self.bar(), other)

    def test_series_requires_tuple_of_exact_bar_objects(self):
        for value in ([self.bar()], iter((self.bar(),)), None, (object(),)):
            with self.subTest(value=type(value).__name__), self.assertRaises(ValueError):
                self.series(bars=value)

    def test_different_explicit_bar_provenance_is_preserved(self):
        first, second = self.bar(provenance="source-one"), self.bar(1, provenance="source-two")
        view = self.series(first, second).view(as_of=second.close_at)
        self.assertEqual(tuple(bar.provenance for bar in view.bars), ("source-one", "source-two"))

    def test_close_cutoff_exact_and_one_microsecond_each_side(self):
        bar = self.bar()
        series = self.series(bar)
        self.assertEqual(series.view(as_of=bar.close_at-self.microsecond).bars, ())
        self.assertEqual(series.view(as_of=bar.close_at).bars, (bar,))
        self.assertEqual(series.view(as_of=bar.close_at+self.microsecond).bars, (bar,))

    def test_delayed_availability_cutoff_exact_and_one_microsecond_each_side(self):
        available = self.start+3*self.frame
        bar = self.bar(available_at=available)
        series = self.series(bar)
        self.assertEqual(series.view(as_of=available-self.microsecond).bars, ())
        self.assertEqual(series.view(as_of=available).bars, (bar,))
        self.assertEqual(series.view(as_of=available+self.microsecond).bars, (bar,))

    def test_visibility_does_not_stop_at_first_unavailable_bar(self):
        delayed = self.bar(available_at=self.start+5*self.frame)
        second = self.bar(1)
        self.assertEqual(self.series(delayed, second).view(as_of=second.close_at).bars, (second,))

    def test_future_append_and_replacement_cannot_change_prior_view(self):
        first, second = self.bar(), self.bar(1)
        cutoff = first.close_at
        baseline = self.series(first).view(as_of=cutoff)
        extended = self.series(first, second, self.bar(2)).view(as_of=cutoff)
        replacement = self.bar(1, close=Decimal("1.25"), available_at=self.start+9*self.frame)
        changed = self.series(first, replacement, self.bar(5)).view(as_of=cutoff)
        self.assertEqual(extended, baseline)
        self.assertEqual(changed, baseline)

    def test_repeated_views_are_equal_and_caller_data_remains_unchanged(self):
        bars = (self.bar(), self.bar(1))
        series = self.series(*bars)
        before = asdict(series)
        first = series.view(as_of=bars[0].close_at)
        second = series.view(as_of=bars[0].close_at)
        self.assertEqual(first, second)
        self.assertEqual(asdict(series), before)

    def test_view_retains_no_future_data_in_exported_fields_or_repr(self):
        visible = self.bar()
        hidden = self.bar(1, provenance="future-private-source", close=Decimal("1.234567"))
        view = self.series(visible, hidden).view(as_of=visible.close_at)
        self.assertEqual(view.bars, (visible,))
        self.assertNotIn("future-private-source", repr(view))
        self.assertNotIn("future-private-source", repr(asdict(view)))
        self.assertNotIn("1.234567", repr(asdict(view)))

    def test_direct_view_construction_rejects_future_or_unavailable_bars(self):
        bar = self.bar(available_at=self.start+3*self.frame)
        with self.assertRaises(ValueError):
            self.api.HistoricalView(symbol="EURUSD", timeframe=self.frame,
                price_basis=self.api.PriceBasis.BID, bars=(bar,), as_of=bar.close_at)

    def test_invalid_cutoffs_are_rejected_even_for_empty_series(self):
        for value in (None, 0, True, "2026-01-01", self.start.replace(tzinfo=None),
                      self.start.astimezone(timezone(timedelta(hours=7)))):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.series().view(as_of=value)

    def test_extreme_utc_cutoffs_do_not_require_time_arithmetic(self):
        bar = self.bar()
        series = self.series(bar)
        self.assertEqual(series.view(as_of=datetime.min.replace(tzinfo=timezone.utc)).bars, ())
        self.assertEqual(series.view(as_of=datetime.max.replace(tzinfo=timezone.utc)).bars, (bar,))

    def test_errors_do_not_echo_private_values(self):
        secret = " credential C:/private/account.sqlite3 "
        for changes in (dict(symbol=secret), dict(provenance=secret), dict(open=secret)):
            with self.subTest(field=next(iter(changes))), self.assertRaises(ValueError) as caught:
                self.bar(**changes)
            self.assertNotIn(secret.strip(), str(caught.exception))

    def test_operations_are_resource_free_in_a_fresh_process(self):
        code = """
import builtins, os, sys, time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
sys.path.insert(0, SOURCE)
from aiomql_engine.historical_bars import HistoricalBar, HistoricalSeries, PriceBasis
assert 'MetaTrader5' not in sys.modules and 'aiomql' not in sys.modules
assert 'sqlite3' not in sys.modules
start = datetime(2026, 1, 1, tzinfo=timezone.utc)
frame = timedelta(minutes=1)
values = dict(symbol='EURUSD', timeframe=frame, price_basis=PriceBasis.BID,
    open_at=start, close_at=start+frame, available_at=start+frame,
    open=Decimal('1'), high=Decimal('2'), low=Decimal('0'), close=Decimal('1'),
    provenance='synthetic-a60')
banned_events = {'open', 'import', 'sqlite3.connect', 'socket.__new__', 'socket.connect',
    'subprocess.Popen', 'os.system', 'os.listdir', 'os.scandir', 'os.remove', 'os.rename',
    'os.mkdir', 'os.putenv', 'os.unsetenv'}
def audit(event, args):
    if event in banned_events:
        raise AssertionError('resource access ' + event)
environment_codes = {os.getenv.__code__, os._Environ.__getitem__.__code__,
    os._Environ.__iter__.__code__, os._Environ.__len__.__code__}
def profile(frame, event, value):
    if event == 'call' and frame.f_code in environment_codes:
        raise AssertionError('environment access')
    if event == 'c_call':
        name = getattr(value, '__name__', '')
        owner = getattr(value, '__self__', None)
        module = getattr(value, '__module__', '')
        if module in ('nt', 'posix', 'time') or (owner in (datetime,) and name in ('now', 'utcnow', 'today')):
            raise AssertionError('implicit clock or OS access')
sys.addaudithook(audit)
sys.setprofile(profile)
try:
    bar = HistoricalBar(**values)
    series = HistoricalSeries(symbol='EURUSD', timeframe=frame, price_basis=PriceBasis.BID, bars=(bar,))
    assert series.view(as_of=start).bars == ()
    assert series.view(as_of=start+frame).bars == (bar,)
    for changes in ({'open': float('nan')}, {'open_at': None}, {'timeframe': 60},
                    {'provenance': None}, {'price_basis': 'BID'}):
        try:
            HistoricalBar(**(values | changes))
        except ValueError:
            pass
        else:
            raise AssertionError('invalid bar accepted')
    try:
        series.view(as_of=None)
    except ValueError:
        pass
    else:
        raise AssertionError('invalid cutoff accepted')
    try:
        HistoricalSeries(symbol='EURUSD', timeframe=frame, price_basis=PriceBasis.BID, bars=(bar, bar))
    except ValueError:
        pass
    else:
        raise AssertionError('duplicate accepted')
finally:
    sys.setprofile(None)
assert 'MetaTrader5' not in sys.modules and 'sqlite3' not in sys.modules
"""
        code = code.replace("SOURCE", repr(str(ROOT / "src")))
        result = subprocess.run([sys.executable, "-S", "-B", "-c", code],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
