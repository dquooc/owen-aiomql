"""Pure SMA crossover contracts with hand-calculated fixtures."""
from dataclasses import FrozenInstanceError, asdict, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, Inexact, ROUND_DOWN, localcontext
import importlib
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from aiomql_engine.historical_bars import HistoricalBar, HistoricalSeries, PriceBasis

MODULE = "aiomql_engine.strategy_signals"


class SmaCrossoverTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec(MODULE), "A61 strategy signal module missing")
        self.api = importlib.import_module(MODULE)
        self.start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.frame = timedelta(minutes=1)
        self.params = self.api.SmaCrossoverParameters(short_window=3, long_window=5)

    def series(self, closes, *, offsets=None, available=None, basis=PriceBasis.BID):
        bars = []
        for index, value in enumerate(closes):
            price = value if type(value) is Decimal else Decimal(str(value))
            opening = self.start + self.frame * (index if offsets is None else offsets[index])
            closing = opening + self.frame
            bars.append(HistoricalBar(
                symbol="EURUSD", timeframe=self.frame, price_basis=basis,
                open_at=opening, close_at=closing,
                available_at=(available or {}).get(index, closing),
                open=price, high=price, low=price, close=price, provenance="synthetic-a61",
            ))
        return HistoricalSeries(symbol="EURUSD", timeframe=self.frame, price_basis=basis, bars=tuple(bars))

    def view(self, closes, **kwargs):
        series = self.series(closes, **kwargs)
        cutoff = series.bars[-1].close_at if series.bars else self.start
        return series.view(as_of=cutoff)

    def evaluate(self, closes, **kwargs):
        return self.api.evaluate_sma_crossover(self.view(closes, **kwargs), self.params)

    def smas(self, decision):
        return (decision.previous_short_sma, decision.previous_long_sma,
                decision.current_short_sma, decision.current_long_sma)

    def test_empty_view_is_hold_without_invented_timestamp_or_smas(self):
        result = self.evaluate([])
        self.assertEqual((result.signal, result.reason), ("HOLD", "INSUFFICIENT_HISTORY"))
        self.assertIsNone(result.decision_at)
        self.assertEqual(self.smas(result), (None, None, None, None))
        self.assertEqual((result.visible_bar_count, result.as_of), (0, self.start))

    def test_every_insufficient_prefix_is_hold_with_latest_visible_close(self):
        for count in range(1, 6):
            with self.subTest(count=count):
                view = self.view([5, 4, 3, 2, 1][:count])
                result = self.api.evaluate_sma_crossover(view, self.params)
                self.assertEqual((result.signal, result.reason), ("HOLD", "INSUFFICIENT_HISTORY"))
                self.assertEqual(result.decision_at, self.start + count*self.frame)
                self.assertEqual(self.smas(result), (None, None, None, None))

    def test_exact_warmup_boundary_computes_both_previous_and_current_smas(self):
        self.assertEqual(self.evaluate([5, 4, 3, 2, 1]).reason, "INSUFFICIENT_HISTORY")
        result = self.evaluate([5, 4, 3, 2, 1, 9])
        self.assertEqual(self.smas(result), (Decimal("2"), Decimal("3"), Decimal("4"), Decimal("3.8")))

    def test_buy_golden_fixture(self):
        result = self.evaluate([5, 4, 3, 2, 1, 9])
        self.assertEqual((result.signal, result.reason), ("BUY", "BUY_CROSSOVER"))
        self.assertEqual(self.smas(result), (Decimal("2"), Decimal("3"), Decimal("4"), Decimal("3.8")))

    def test_sell_golden_fixture(self):
        result = self.evaluate([5, 6, 7, 8, 9, 1])
        self.assertEqual((result.signal, result.reason), ("SELL", "SELL_CROSSOVER"))
        self.assertEqual(self.smas(result), (Decimal("8"), Decimal("7"), Decimal("6"), Decimal("6.2")))

    def test_previous_equality_can_start_buy_or_sell_crossover(self):
        for last, signal, reason, current in (
            (6, "BUY", "BUY_CROSSOVER", (Decimal("4"), Decimal("3.6"))),
            (0, "SELL", "SELL_CROSSOVER", (Decimal("2"), Decimal("2.4"))),
        ):
            with self.subTest(signal=signal):
                result = self.evaluate([3, 3, 3, 3, 3, last])
                self.assertEqual((result.signal, result.reason), (signal, reason))
                self.assertEqual(self.smas(result)[:2], (Decimal("3"), Decimal("3")))
                self.assertEqual(self.smas(result)[2:], current)

    def test_current_equality_does_not_emit_crossover(self):
        result = self.evaluate([5, 4, 3, 2, 1, Decimal("7.5")])
        self.assertEqual(self.smas(result), (Decimal("2"), Decimal("3"), Decimal("3.5"), Decimal("3.5")))
        self.assertEqual((result.signal, result.reason), ("HOLD", "NO_CROSSOVER"))

    def test_constant_prices_are_hold(self):
        for price in (Decimal("0"), Decimal("2.5000"), Decimal("-1.25")):
            with self.subTest(price=price):
                result = self.evaluate([price]*6)
                self.assertEqual(self.smas(result), (price, price, price, price))
                self.assertEqual((result.signal, result.reason), ("HOLD", "NO_CROSSOVER"))

    def test_rising_prices_without_new_cross_are_hold(self):
        result = self.evaluate([1, 2, 3, 4, 5, 6])
        self.assertEqual(self.smas(result), (Decimal("4"), Decimal("3"), Decimal("5"), Decimal("4")))
        self.assertEqual((result.signal, result.reason), ("HOLD", "NO_CROSSOVER"))

    def test_falling_prices_without_new_cross_are_hold(self):
        result = self.evaluate([6, 5, 4, 3, 2, 1])
        self.assertEqual(self.smas(result), (Decimal("3"), Decimal("4"), Decimal("2"), Decimal("3")))
        self.assertEqual((result.signal, result.reason), ("HOLD", "NO_CROSSOVER"))

    def test_smallest_windows_have_exact_independent_golden_values(self):
        params = self.api.SmaCrossoverParameters(short_window=1, long_window=2)
        result = self.api.evaluate_sma_crossover(self.view([3, 2, 4]), params)
        self.assertEqual(self.smas(result), (Decimal("2"), Decimal("2.5"), Decimal("4"), Decimal("3")))
        self.assertEqual(result.signal, "BUY")

    def test_only_last_two_window_positions_are_evaluated(self):
        result = self.evaluate([999, 888, 5, 4, 3, 2, 1, 9])
        self.assertEqual(self.smas(result), (Decimal("2"), Decimal("3"), Decimal("4"), Decimal("3.8")))
        self.assertEqual(result.signal, "BUY")

    def test_repeated_evaluation_is_equal_without_mutating_view_or_parameters(self):
        view = self.view([5, 4, 3, 2, 1, 9])
        before = asdict(view)
        first = self.api.evaluate_sma_crossover(view, self.params)
        second = self.api.evaluate_sma_crossover(view, self.params)
        self.assertEqual(first, second)
        self.assertEqual(asdict(view), before)
        self.assertEqual(self.params.short_window, 3)

    def test_future_append_does_not_change_prior_decision(self):
        series = self.series([5, 4, 3, 2, 1, 9])
        cutoff = self.start+6*self.frame
        before = self.api.evaluate_sma_crossover(series.view(as_of=cutoff), self.params)
        extended = self.series([5, 4, 3, 2, 1, 9, 1000, -1000])
        after = self.api.evaluate_sma_crossover(extended.view(as_of=cutoff), self.params)
        self.assertEqual(before, after)

    def test_replacing_unavailable_closed_bar_does_not_change_prior_decision(self):
        cutoff = self.start+7*self.frame
        availability = {2: self.start+100*self.frame}
        first = self.series([5, 4, 99, 3, 2, 1, 9], available=availability)
        second = self.series([5, 4, -999, 3, 2, 1, 9], available=availability)
        left = self.api.evaluate_sma_crossover(first.view(as_of=cutoff), self.params)
        right = self.api.evaluate_sma_crossover(second.view(as_of=cutoff), self.params)
        self.assertEqual(left, right)
        self.assertEqual(left.signal, "BUY")
        self.assertEqual(left.visible_bar_count, 6)

    def test_delayed_last_bar_requires_actual_availability(self):
        available = self.start+8*self.frame
        series = self.series([5, 4, 3, 2, 1, 9], available={5: available})
        before = self.api.evaluate_sma_crossover(series.view(as_of=available-timedelta(microseconds=1)), self.params)
        after = self.api.evaluate_sma_crossover(series.view(as_of=available), self.params)
        self.assertEqual((before.signal, before.reason, before.visible_bar_count),
                         ("HOLD", "INSUFFICIENT_HISTORY", 5))
        self.assertEqual(before.decision_at, self.start+5*self.frame)
        self.assertEqual((after.signal, after.decision_at), ("BUY", self.start+6*self.frame))

    def test_explicit_price_basis_is_preserved(self):
        for basis in PriceBasis:
            with self.subTest(basis=basis):
                result = self.evaluate([5, 4, 3, 2, 1, 9], basis=basis)
                self.assertIs(result.price_basis, basis)
                self.assertEqual(result.signal, "BUY")

    def test_gaps_use_consecutive_available_observations_without_interpolation(self):
        result = self.evaluate([5, 4, 3, 2, 1, 9], offsets=[0, 1, 4, 5, 9, 12])
        self.assertEqual(result.visible_bar_count, 6)
        self.assertEqual(result.decision_at, self.start+13*self.frame)
        self.assertEqual(self.smas(result), (Decimal("2"), Decimal("3"), Decimal("4"), Decimal("3.8")))
        self.assertEqual(result.signal, "BUY")

    def test_decision_time_comes_from_latest_bar_close_not_cutoff(self):
        series = self.series([5, 4, 3, 2, 1, 9])
        cutoff = self.start+100*self.frame
        result = self.api.evaluate_sma_crossover(series.view(as_of=cutoff), self.params)
        self.assertEqual(result.as_of, cutoff)
        self.assertEqual(result.decision_at, self.start+6*self.frame)

    def test_exact_sum_survives_cancellation_before_division_rounding(self):
        params = self.api.SmaCrossoverParameters(short_window=1, long_window=3)
        result = self.api.evaluate_sma_crossover(self.view([Decimal("0"), Decimal("1E+40"),
                                                          Decimal("1"), Decimal("-1E+40")]), params)
        self.assertEqual(result.current_long_sma, Decimal("0.3333333333333333333333333333333333"))

    def test_fixed_half_even_rounding_and_ambient_context_independence(self):
        params = self.api.SmaCrossoverParameters(short_window=1, long_window=2)
        view = self.view([Decimal("0"), Decimal("0"), Decimal("2.000000000000000000000000000000001")])
        ordinary = self.api.evaluate_sma_crossover(view, params)
        with localcontext() as context:
            context.prec = 2
            context.rounding = ROUND_DOWN
            context.traps[Inexact] = True
            restricted = self.api.evaluate_sma_crossover(view, params)
        self.assertEqual(ordinary, restricted)
        self.assertEqual(ordinary.current_long_sma, Decimal("1.000000000000000000000000000000000"))

    def test_invalid_window_types_and_values_are_rejected(self):
        for field in ("short_window", "long_window"):
            for value in (0, -1, True, False, 3.0, "3", Decimal("3"), None):
                arguments = dict(short_window=3, long_window=5)
                arguments[field] = value
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    self.api.SmaCrossoverParameters(**arguments)

    def test_window_order_is_strict(self):
        for short, long in ((3, 3), (5, 3), (1, 1)):
            with self.subTest(short=short, long=long), self.assertRaises(ValueError):
                self.api.SmaCrossoverParameters(short_window=short, long_window=long)

    def test_only_exact_view_and_parameter_models_are_supported(self):
        series = self.series([5, 4, 3, 2, 1, 9])
        for value in (None, series, series.bars, {}, "private"):
            with self.subTest(view=type(value).__name__), self.assertRaises(ValueError):
                self.api.evaluate_sma_crossover(value, self.params)
        for value in (None, {}, (3, 5), "private"):
            with self.subTest(parameters=type(value).__name__), self.assertRaises(ValueError):
                self.api.evaluate_sma_crossover(series.view(as_of=self.start), value)

    def test_view_is_revalidated_at_strategy_boundary(self):
        for field, value in (("as_of", self.start.replace(tzinfo=None)),
                             ("price_basis", "BID"), ("bars", []), ("symbol", "OTHER")):
            view = self.view([5, 4, 3, 2, 1, 9])
            object.__setattr__(view, field, value)
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.api.evaluate_sma_crossover(view, self.params)

    def test_invalid_decimal_in_existing_view_is_rejected_without_signal(self):
        view = self.view([5, 4, 3, 2, 1, 9])
        for value in (1.0, Decimal("NaN"), Decimal("Infinity")):
            original = view.bars[-1].close
            object.__setattr__(view.bars[-1], "close", value)
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.api.evaluate_sma_crossover(view, self.params)
            object.__setattr__(view.bars[-1], "close", original)

    def test_finite_inputs_with_unrepresentable_arithmetic_are_rejected(self):
        params = self.api.SmaCrossoverParameters(short_window=1, long_window=2)
        view = self.view([Decimal("9E+999999999999999999")]*3)
        with self.assertRaises(ValueError):
            self.api.evaluate_sma_crossover(view, params)

    def test_parameters_and_decision_are_immutable(self):
        result = self.evaluate([5, 4, 3, 2, 1, 9])
        with self.assertRaises(FrozenInstanceError):
            self.params.short_window = 1
        with self.assertRaises(FrozenInstanceError):
            result.signal = self.api.Signal.SELL
        self.assertFalse(hasattr(result, "__dict__"))
        self.assertEqual(result.parameters, self.params)

    def test_decision_schema_and_signal_reason_consistency_are_validated(self):
        result = self.evaluate([5, 4, 3, 2, 1, 9])
        self.assertEqual(result.schema_version, 1)
        for changes in (dict(schema_version=True), dict(schema_version=2), dict(signal="BUY"),
                        dict(reason="BUY_CROSSOVER"), dict(signal=self.api.Signal.SELL),
                        dict(reason=self.api.SignalReason.NO_CROSSOVER),
                        dict(current_short_sma=Decimal("NaN")), dict(visible_bar_count=True)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(result, **changes)

    def test_decision_retains_visible_scope_without_raw_series_or_execution_fields(self):
        result = self.evaluate([5, 4, 3, 2, 1, 9])
        fields = asdict(result)
        self.assertEqual((result.symbol, result.timeframe, result.visible_bar_count),
                         ("EURUSD", self.frame, 6))
        for field in ("bars", "series", "order", "volume", "sl", "tp", "actions_authorized"):
            self.assertNotIn(field, fields)

    def test_errors_do_not_disclose_caller_values(self):
        secret = "credential:C:/private/account.sqlite3"
        with self.assertRaises(ValueError) as caught:
            self.api.evaluate_sma_crossover(secret, self.params)
        self.assertNotIn(secret, str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            self.api.SmaCrossoverParameters(short_window=secret, long_window=5)
        self.assertNotIn(secret, str(caught.exception))

    def test_resource_isolation_success_and_rejection_in_fresh_process(self):
        code = """
import os, sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
sys.path.insert(0, SOURCE)
from aiomql_engine.historical_bars import HistoricalBar, HistoricalSeries, PriceBasis
from aiomql_engine.strategy_signals import SmaCrossoverParameters, evaluate_sma_crossover
assert 'MetaTrader5' not in sys.modules and 'aiomql' not in sys.modules and 'sqlite3' not in sys.modules
start = datetime(2026, 1, 1, tzinfo=timezone.utc)
frame = timedelta(minutes=1)
bars = tuple(HistoricalBar(symbol='EURUSD', timeframe=frame, price_basis=PriceBasis.BID,
    open_at=start+i*frame, close_at=start+(i+1)*frame, available_at=start+(i+1)*frame,
    open=Decimal(value), high=Decimal(value), low=Decimal(value), close=Decimal(value),
    provenance='synthetic') for i,value in enumerate(('5','4','3','2','1','9')))
view = HistoricalSeries(symbol='EURUSD',timeframe=frame,price_basis=PriceBasis.BID,bars=bars).view(as_of=start+6*frame)
def audit(event,args):
    if event in {'open','import','sqlite3.connect','socket.__new__','socket.connect','subprocess.Popen',
                 'os.system','os.listdir','os.scandir','os.mkdir','os.remove','os.rename','os.putenv','os.unsetenv'}:
        raise AssertionError('resource access '+event)
environment_codes = {os.getenv.__code__,os._Environ.__getitem__.__code__,
                     os._Environ.__iter__.__code__,os._Environ.__len__.__code__}
def profile(frame,event,value):
    if event == 'call':
        name = frame.f_globals.get('__name__','')
        if (frame.f_code in environment_codes or name in ('aiomql_engine.supervisor','aiomql_engine.execution')
                or name.startswith(('threading','asyncio','concurrent.futures'))):
            raise AssertionError('environment or runtime call')
    if event == 'c_call':
        name = getattr(value,'__name__','')
        owner = getattr(value,'__self__',None)
        module = getattr(value,'__module__','')
        if module in ('nt','posix','time','_thread') or (owner in (datetime,date) and name in ('now','utcnow','today')):
            raise AssertionError('implicit clock or OS call')
sys.addaudithook(audit)
sys.setprofile(profile)
try:
    params = SmaCrossoverParameters(short_window=3,long_window=5)
    result = evaluate_sma_crossover(view,params)
    assert result.signal == 'BUY' and result.current_short_sma == Decimal('4')
    for values in ({'short_window':True,'long_window':5},{'short_window':0,'long_window':5},
                   {'short_window':5,'long_window':3}):
        try:
            SmaCrossoverParameters(**values)
        except ValueError:
            pass
        else:
            raise AssertionError('bad parameters accepted')
    for bad_view,bad_params in ((None,params),(view,None)):
        try:
            evaluate_sma_crossover(bad_view,bad_params)
        except ValueError:
            pass
        else:
            raise AssertionError('bad inputs accepted')
finally:
    sys.setprofile(None)
assert 'MetaTrader5' not in sys.modules and 'sqlite3' not in sys.modules
"""
        code = code.replace("SOURCE", repr(str(ROOT / "src")))
        result = subprocess.run([sys.executable, "-S", "-B", "-c", code],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)


if __name__ == "__main__":
    unittest.main()
