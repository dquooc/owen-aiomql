"""Causal replay contracts, including independently calculated timelines."""
from dataclasses import FrozenInstanceError, asdict, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, Inexact, ROUND_DOWN, localcontext
import importlib
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from aiomql_engine.historical_bars import HistoricalBar, HistoricalSeries, HistoricalView, PriceBasis
from aiomql_engine.strategy_signals import SmaCrossoverParameters, Signal, evaluate_sma_crossover

MODULE = "aiomql_engine.causal_replay"


class CausalReplayTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec(MODULE), "A62 replay module missing")
        self.api = importlib.import_module(MODULE)
        self.start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.frame = timedelta(minutes=1)
        self.params = SmaCrossoverParameters(short_window=3, long_window=5)

    def at(self, minute):
        return self.start + minute*self.frame

    def series(self, prices, *, offsets=None, available=None, basis=PriceBasis.BID, labels=None):
        bars = []
        for index, value in enumerate(prices):
            price = value if type(value) is Decimal else Decimal(str(value))
            opening = self.at(index if offsets is None else offsets[index])
            closing = opening + self.frame
            bars.append(HistoricalBar(
                symbol="EURUSD", timeframe=self.frame, price_basis=basis,
                open_at=opening, close_at=closing,
                available_at=(available or {}).get(index, closing),
                open=price, high=price, low=price, close=price,
                provenance="synthetic-a62" if labels is None else labels[index],
            ))
        return HistoricalSeries(symbol="EURUSD", timeframe=self.frame, price_basis=basis, bars=tuple(bars))

    def run_replay(self, series, *, start=None, end=None, parameters=None):
        return self.api.run_sma_replay(
            series, self.params if parameters is None else parameters,
            start_at=self.start if start is None else start,
            end_at=self.at(6) if end is None else end,
        )

    def test_empty_source_has_no_manufactured_hold(self):
        result = self.run_replay(self.series([]))
        self.assertEqual((result.steps, result.provenance), ((), ()))
        self.assertEqual((result.source_bar_count, result.evaluated_step_count,
                          result.buy_count, result.sell_count, result.hold_count), (0, 0, 0, 0, 0))
        self.assertEqual((result.schema_version, result.symbol, result.timeframe, result.price_basis),
                         (1, "EURUSD", self.frame, PriceBasis.BID))
        self.assertEqual((result.start_at, result.end_at, result.parameters),
                         (self.start, self.at(6), self.params))

    def test_one_bar_emits_one_warmup_hold_at_availability(self):
        result = self.run_replay(self.series([7], available={0: self.at(4)}))
        self.assertEqual(result.evaluated_step_count, 1)
        step = result.steps[0]
        self.assertEqual((step.evaluated_at, step.latest_visible_bar_at), (self.at(4), self.at(1)))
        self.assertEqual((step.visible_bar_count, step.newly_available_bar_count), (1, 1))
        self.assertEqual((step.decision.signal, step.decision.reason), ("HOLD", "INSUFFICIENT_HISTORY"))

    def test_every_insufficient_prefix_is_hold(self):
        result = self.run_replay(self.series([5, 4, 3, 2, 1]))
        self.assertEqual(result.evaluated_step_count, 5)
        for index, step in enumerate(result.steps, 1):
            self.assertEqual((step.evaluated_at, step.visible_bar_count), (self.at(index), index))
            self.assertEqual(step.decision.reason, "INSUFFICIENT_HISTORY")
            self.assertIsNone(step.decision.current_short_sma)
        self.assertEqual(result.hold_count, 5)

    def test_golden_buy_timeline_and_exact_smas(self):
        result = self.run_replay(self.series([5, 4, 3, 2, 1, 9]))
        self.assertEqual([step.evaluated_at for step in result.steps], [self.at(i) for i in range(1, 7)])
        self.assertEqual([step.decision.signal for step in result.steps], [Signal.HOLD]*5+[Signal.BUY])
        decision = result.steps[-1].decision
        self.assertEqual((decision.previous_short_sma, decision.previous_long_sma,
                          decision.current_short_sma, decision.current_long_sma),
                         (Decimal("2"), Decimal("3"), Decimal("4"), Decimal("3.8")))
        self.assertEqual((result.buy_count, result.sell_count, result.hold_count), (1, 0, 5))

    def test_golden_sell_timeline_and_exact_smas(self):
        result = self.run_replay(self.series([5, 6, 7, 8, 9, 1]))
        self.assertEqual([step.decision.signal for step in result.steps], [Signal.HOLD]*5+[Signal.SELL])
        decision = result.steps[-1].decision
        self.assertEqual((decision.previous_short_sma, decision.previous_long_sma,
                          decision.current_short_sma, decision.current_long_sma),
                         (Decimal("8"), Decimal("7"), Decimal("6"), Decimal("6.2")))
        self.assertEqual((result.buy_count, result.sell_count, result.hold_count), (0, 1, 5))

    def test_constant_and_trend_without_new_cross_remain_hold(self):
        for prices in ([3]*7, [1, 2, 3, 4, 5, 6, 7], [7, 6, 5, 4, 3, 2, 1]):
            with self.subTest(prices=prices):
                result = self.run_replay(self.series(prices), end=self.at(7))
                self.assertEqual((result.buy_count, result.sell_count, result.hold_count), (0, 0, 7))
                self.assertEqual(result.steps[-1].decision.reason, "NO_CROSSOVER")

    def test_repetition_is_equal_and_does_not_mutate_caller_inputs(self):
        series = self.series([5, 4, 3, 2, 1, 9])
        before = asdict(series), asdict(self.params)
        first = self.run_replay(series)
        self.assertEqual(first, self.run_replay(series))
        self.assertEqual(before, (asdict(series), asdict(self.params)))

    def test_future_append_leaves_entire_result_unchanged(self):
        before = self.run_replay(self.series([5, 4, 3, 2, 1, 9]))
        after = self.run_replay(self.series([5, 4, 3, 2, 1, 9, 1000, -1000],
                                           labels=["synthetic-a62"]*6+["future-secret"]*2))
        self.assertEqual(before, after)
        self.assertEqual(after.source_bar_count, 6)
        self.assertNotIn("future-secret", repr(asdict(after)))

    def test_replacing_unavailable_older_bar_leaves_result_unchanged(self):
        availability = {2: self.at(100)}
        labels = ["synthetic-a62"]*7
        labels[2] = "unavailable-secret"
        first = self.series([5, 4, 99, 3, 2, 1, 9], available=availability, labels=labels)
        labels[2] = "different-secret"
        second = self.series([5, 4, -999, 3, 2, 1, 9], available=availability, labels=labels)
        left = self.run_replay(first, end=self.at(7))
        self.assertEqual(left, self.run_replay(second, end=self.at(7)))
        self.assertEqual(left.steps[-1].decision.signal, "BUY")
        self.assertEqual(left.source_bar_count, 6)
        self.assertEqual(left.provenance, ("synthetic-a62",))

    def test_delayed_bar_does_not_generate_evaluation_at_close(self):
        series = self.series([5, 4, 3, 2, 1, 9], available={5: self.at(8)})
        before = self.run_replay(series, end=self.at(8)-timedelta(microseconds=1))
        after = self.run_replay(series, end=self.at(8))
        self.assertEqual([step.evaluated_at for step in before.steps], [self.at(i) for i in range(1, 6)])
        self.assertEqual(before.source_bar_count, 5)
        self.assertEqual((after.steps[-1].evaluated_at, after.steps[-1].latest_visible_bar_at),
                         (self.at(8), self.at(6)))
        self.assertEqual(after.steps[-1].decision.signal, "BUY")

    def test_nonmonotonic_availability_preserves_source_order_in_visible_subset(self):
        series = self.series([3, 2, 4], available={0: self.at(5)})
        params = SmaCrossoverParameters(short_window=1, long_window=2)
        views = []
        def evaluate(view, parameters):
            views.append(view)
            return evaluate_sma_crossover(view, parameters)
        with patch.object(self.api, "evaluate_sma_crossover", side_effect=evaluate):
            result = self.run_replay(series, parameters=params)
        self.assertEqual([step.evaluated_at for step in result.steps], [self.at(2), self.at(3), self.at(5)])
        self.assertEqual([view.bars for view in views],
                         [(series.bars[1],), series.bars[1:], series.bars])
        self.assertEqual([step.visible_bar_count for step in result.steps], [1, 2, 3])
        self.assertEqual((result.steps[-1].latest_visible_bar_at, result.steps[-1].decision.signal),
                         (self.at(3), "BUY"))

    def test_both_boundaries_are_inclusive_and_microsecond_exact(self):
        series = self.series([5, 4, 3, 2, 1, 9])
        result = self.run_replay(series, start=self.at(2), end=self.at(4))
        self.assertEqual([step.evaluated_at for step in result.steps], [self.at(2), self.at(3), self.at(4)])
        inner = self.run_replay(series, start=self.at(2)+timedelta(microseconds=1),
                                end=self.at(4)-timedelta(microseconds=1))
        self.assertEqual([step.evaluated_at for step in inner.steps], [self.at(3)])
        self.assertEqual(inner.source_bar_count, 3)

    def test_point_interval_includes_exact_event_only(self):
        series = self.series([5, 4, 3, 2, 1, 9])
        point = self.run_replay(series, start=self.at(6), end=self.at(6))
        self.assertEqual(point.evaluated_step_count, 1)
        self.assertEqual(point.steps[0].decision.signal, "BUY")
        empty = self.run_replay(series, start=self.at(6)+timedelta(microseconds=1),
                                end=self.at(6)+timedelta(microseconds=1))
        self.assertEqual((empty.steps, empty.source_bar_count), ((), 6))

    def test_no_event_in_interval_does_not_manufacture_endpoint_evaluation(self):
        result = self.run_replay(self.series([1, 2]), start=self.at(3), end=self.at(6))
        self.assertEqual((result.steps, result.source_bar_count), ((), 2))
        self.assertEqual((result.buy_count, result.sell_count, result.hold_count), (0, 0, 0))

    def test_prestart_history_warms_up_first_step_without_earlier_steps(self):
        result = self.run_replay(self.series([5, 4, 3, 2, 1, 9]), start=self.at(6))
        self.assertEqual(result.evaluated_step_count, 1)
        self.assertEqual((result.steps[0].visible_bar_count, result.steps[0].newly_available_bar_count), (6, 1))
        self.assertEqual(result.steps[0].decision.signal, "BUY")

    def test_all_simultaneous_bars_are_visible_in_one_evaluation(self):
        series = self.series([5, 4, 3, 2, 1, 9], available={i: self.at(6) for i in range(6)})
        with patch.object(self.api, "evaluate_sma_crossover", wraps=evaluate_sma_crossover) as evaluator:
            result = self.run_replay(series)
        evaluator.assert_called_once()
        self.assertEqual((result.evaluated_step_count, result.steps[0].newly_available_bar_count), (1, 6))
        self.assertEqual(result.steps[0].decision.signal, "BUY")

    def test_gaps_generate_no_synthetic_bars_or_ticks(self):
        params = SmaCrossoverParameters(short_window=1, long_window=2)
        result = self.run_replay(self.series([3, 2, 4], offsets=[0, 4, 10]),
                                 end=self.at(11), parameters=params)
        self.assertEqual([step.evaluated_at for step in result.steps], [self.at(1), self.at(5), self.at(11)])
        self.assertEqual(result.steps[-1].decision.signal, "BUY")
        self.assertEqual(result.source_bar_count, 3)

    def test_evaluator_receives_only_exact_a60_views_with_causal_bars(self):
        series = self.series([5, 4, 3, 2, 1, 9, 999], available={0: self.at(4)})
        with patch.object(self.api, "evaluate_sma_crossover", wraps=evaluate_sma_crossover) as evaluator:
            result = self.run_replay(series)
        self.assertEqual(evaluator.call_count, result.evaluated_step_count)
        for call, step in zip(evaluator.call_args_list, result.steps):
            view, params = call.args
            self.assertIs(type(view), HistoricalView)
            self.assertEqual(view, series.view(as_of=step.evaluated_at))
            self.assertIs(params, self.params)
            self.assertTrue(all(bar.close_at <= step.evaluated_at and bar.available_at <= step.evaluated_at
                                for bar in view.bars))
            self.assertNotIn(series.bars[-1], view.bars)

    def test_price_basis_and_known_provenance_assertions_are_preserved(self):
        for basis in PriceBasis:
            result = self.run_replay(self.series([3, 2, 4], basis=basis, labels=["B", "A", "B"]))
            self.assertIs(result.price_basis, basis)
            self.assertEqual(result.provenance, ("B", "A"))
            self.assertTrue(all(step.decision.price_basis is basis for step in result.steps))

    def test_ambient_decimal_context_does_not_change_replay(self):
        series = self.series([5, 4, 3, 2, 1, Decimal("9.00000000000000000001")])
        expected = self.run_replay(series)
        with localcontext() as context:
            context.prec = 2
            context.rounding = ROUND_DOWN
            context.traps[Inexact] = True
            self.assertEqual(self.run_replay(series), expected)

    def test_invalid_bounds_reject_before_strategy_evaluation(self):
        series = self.series([1])
        bad = (None, True, "2026-01-01", self.start.replace(tzinfo=None),
               self.start.astimezone(timezone(timedelta(hours=7))))
        with patch.object(self.api, "evaluate_sma_crossover") as evaluator:
            for value in bad:
                for name in ("start_at", "end_at"):
                    arguments = dict(start_at=self.start, end_at=self.at(6))
                    arguments[name] = value
                    with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                        self.api.run_sma_replay(series, self.params, **arguments)
            with self.assertRaises(ValueError):
                self.run_replay(series, start=self.at(7))
        evaluator.assert_not_called()

    def test_exact_source_and_parameter_models_are_required(self):
        series = self.series([1])
        with patch.object(self.api, "evaluate_sma_crossover") as evaluator:
            for bad in (None, {}, series.bars, series.view(as_of=self.at(6)), "private"):
                with self.subTest(source=type(bad).__name__), self.assertRaises(ValueError):
                    self.run_replay(bad)
            for bad in (None, {}, (3, 5), "private"):
                with self.subTest(parameters=type(bad).__name__), self.assertRaises(ValueError):
                    self.api.run_sma_replay(series, bad, start_at=self.start, end_at=self.at(6))
        evaluator.assert_not_called()

    def test_invalid_source_is_revalidated_without_sorting_or_repair(self):
        for mutation in ("order", "overlap", "nonfinite", "header", "tuple"):
            series = self.series([1, 2, 3])
            if mutation == "order":
                object.__setattr__(series, "bars", tuple(reversed(series.bars)))
            elif mutation == "overlap":
                object.__setattr__(series, "bars", (series.bars[0], series.bars[0]))
            elif mutation == "nonfinite":
                object.__setattr__(series.bars[-1], "close", Decimal("NaN"))
            elif mutation == "header":
                object.__setattr__(series, "symbol", "OTHER")
            else:
                object.__setattr__(series, "bars", list(series.bars))
            with self.subTest(mutation=mutation), patch.object(self.api, "evaluate_sma_crossover") as evaluator:
                with self.assertRaises(ValueError):
                    self.run_replay(series)
                evaluator.assert_not_called()

    def test_mutated_parameters_reject_even_with_empty_series(self):
        object.__setattr__(self.params, "short_window", True)
        with self.assertRaises(ValueError):
            self.run_replay(self.series([]))

    def test_replay_models_are_frozen_and_contain_only_immutable_scope(self):
        result = self.run_replay(self.series([5, 4, 3, 2, 1, 9]))
        for model, name, value in ((result, "source_bar_count", 0),
                                    (result.steps[0], "evaluated_at", self.start)):
            with self.assertRaises(FrozenInstanceError):
                setattr(model, name, value)
            self.assertFalse(hasattr(model, "__dict__"))
        self.assertIs(type(result.steps), tuple)
        self.assertIs(type(result.provenance), tuple)
        for field in ("series", "view", "bars", "order", "volume", "fills", "actions_authorized"):
            self.assertNotIn(field, asdict(result))
            self.assertNotIn(field, asdict(result.steps[0]))

    def test_invalid_result_schema_metadata_and_counts_reject(self):
        result = self.run_replay(self.series([1, 2]))
        for changes in (dict(schema_version=True), dict(schema_version=2), dict(symbol="OTHER"),
                        dict(price_basis="BID"), dict(timeframe=timedelta(0)), dict(source_bar_count=True),
                        dict(source_bar_count=-1), dict(source_bar_count=3), dict(steps=list(result.steps)),
                        dict(steps=tuple(reversed(result.steps))), dict(start_at=self.at(2)),
                        dict(provenance=[]), dict(provenance=()), dict(provenance=("x", "x")),
                        dict(provenance=(" ",)), dict(parameters=SmaCrossoverParameters(short_window=1,long_window=2))):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(result, **changes)

    def test_step_scope_is_validated_including_nested_decision(self):
        result = self.run_replay(self.series([1, 2]))
        step = result.steps[-1]
        for changes in (dict(evaluated_at=self.at(3)), dict(evaluated_at=self.start.replace(tzinfo=None)),
                        dict(newly_available_bar_count=0), dict(newly_available_bar_count=True),
                        dict(newly_available_bar_count=3), dict(decision=None)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(step, **changes)
        bad = replace(step, newly_available_bar_count=2)
        with self.assertRaises(ValueError):
            replace(result, steps=(result.steps[0], bad))
        object.__setattr__(step.decision, "signal", "HOLD")
        with self.assertRaises(ValueError):
            replace(step)

    def test_empty_schema_rejects_invented_provenance_or_steps(self):
        result = self.run_replay(self.series([]))
        with self.assertRaises(ValueError):
            replace(result, provenance=("invented",))
        with self.assertRaises(ValueError):
            replace(result, steps=self.run_replay(self.series([1])).steps)

    def test_evaluator_failure_propagates_unchanged_without_retry(self):
        failure = RuntimeError("injected evaluation failure")
        with patch.object(self.api, "evaluate_sma_crossover", side_effect=failure) as evaluator:
            with self.assertRaises(RuntimeError) as caught:
                self.run_replay(self.series([1, 2, 3]))
        self.assertIs(caught.exception, failure)
        evaluator.assert_called_once()

    def test_failure_after_success_does_not_return_partial_result_or_retry(self):
        series = self.series([1, 2, 3])
        first = evaluate_sma_crossover(series.view(as_of=self.at(1)), self.params)
        failure = ValueError("injected evaluator ValueError")
        with patch.object(self.api, "evaluate_sma_crossover", side_effect=[first, failure]) as evaluator:
            with self.assertRaises(ValueError) as caught:
                self.run_replay(series)
        self.assertIs(caught.exception, failure)
        self.assertEqual(evaluator.call_count, 2)

    def test_caller_interrupt_propagates_without_background_work(self):
        interrupt = KeyboardInterrupt()
        with patch.object(self.api, "evaluate_sma_crossover", side_effect=interrupt) as evaluator:
            with self.assertRaises(KeyboardInterrupt) as caught:
                self.run_replay(self.series([1, 2]))
        self.assertIs(caught.exception, interrupt)
        evaluator.assert_called_once()

    def test_invalid_input_errors_do_not_disclose_caller_values(self):
        secret = "credential:C:/private/account.sqlite3"
        with self.assertRaises(ValueError) as caught:
            self.run_replay(secret)
        self.assertNotIn(secret, str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            self.run_replay(self.series([]), end=secret)
        self.assertNotIn(secret, str(caught.exception))

    def test_resource_isolation_success_and_rejection_in_fresh_process(self):
        code = """
import os, sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
sys.path.insert(0, SOURCE)
from aiomql_engine.historical_bars import HistoricalBar, HistoricalSeries, PriceBasis
from aiomql_engine.strategy_signals import SmaCrossoverParameters
from aiomql_engine.causal_replay import run_sma_replay
assert 'MetaTrader5' not in sys.modules and 'aiomql' not in sys.modules and 'sqlite3' not in sys.modules
start = datetime(2026, 1, 1, tzinfo=timezone.utc)
frame = timedelta(minutes=1)
bars = tuple(HistoricalBar(symbol='EURUSD',timeframe=frame,price_basis=PriceBasis.BID,
    open_at=start+i*frame,close_at=start+(i+1)*frame,available_at=start+(i+1)*frame,
    open=Decimal(value),high=Decimal(value),low=Decimal(value),close=Decimal(value),
    provenance='synthetic') for i,value in enumerate(('5','4','3','2','1','9')))
series = HistoricalSeries(symbol='EURUSD',timeframe=frame,price_basis=PriceBasis.BID,bars=bars)
end = start+6*frame
params = SmaCrossoverParameters(short_window=3,long_window=5)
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
    result = run_sma_replay(series,params,start_at=start,end_at=end)
    assert result.steps[-1].decision.signal == 'BUY' and result.evaluated_step_count == 6
    for source,parameters,left,right in ((None,params,start,end),(series,None,start,end),
            (series,params,end,start),(series,params,start.replace(tzinfo=None),end)):
        try:
            run_sma_replay(source,parameters,start_at=left,end_at=right)
        except ValueError:
            pass
        else:
            raise AssertionError('bad input accepted')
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
