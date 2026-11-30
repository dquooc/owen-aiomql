"""Pure risk contracts with hand-calculated sizing and conservative rejection."""
from dataclasses import FrozenInstanceError, asdict, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, Inexact, ROUND_UP, localcontext
import importlib
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from aiomql_engine.historical_bars import HistoricalBar, HistoricalSeries, PriceBasis
from aiomql_engine.strategy_signals import SmaCrossoverParameters, Signal, evaluate_sma_crossover

MODULE = "aiomql_engine.risk_evaluation"
D = Decimal


def research_decision(prices=(5, 4, 3, 2, 1, 9)):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    frame = timedelta(minutes=1)
    bars = tuple(HistoricalBar(symbol="EURUSD", timeframe=frame, price_basis=PriceBasis.BID,
        open_at=start+i*frame, close_at=start+(i+1)*frame, available_at=start+(i+1)*frame,
        open=D(value), high=D(value), low=D(value), close=D(value), provenance="synthetic-a63")
        for i, value in enumerate(prices))
    series = HistoricalSeries(symbol="EURUSD",timeframe=frame,price_basis=PriceBasis.BID,bars=bars)
    return evaluate_sma_crossover(series.view(as_of=start+6*frame),
                                  SmaCrossoverParameters(short_window=3,long_window=5))


class RiskEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec(MODULE), "A63 risk module missing")
        self.api = importlib.import_module(MODULE)
        self.now = datetime(2026, 1, 1, 0, 6, tzinfo=timezone.utc)
        self.policy = self.api.RiskPolicy(max_trade_risk=D("100"), max_trade_fraction=D("0.01"),
            max_total_risk=D("300"), max_signal_age=timedelta(minutes=10))
        self.account = self.api.AccountRiskSnapshot(symbol="EURUSD", currency="USD", equity=D("10000"),
            available_risk_budget=D("95"), existing_risk=D("100"), pending_risk=D("50"),
            exposure_complete=True, observed_at=self.now, valid_until=self.now+timedelta(minutes=1))
        self.instrument = self.api.InstrumentRiskMetadata(symbol="EURUSD", price_basis=PriceBasis.BID,
            loss_model=self.api.LossModel.LINEAR_PRICE_DISTANCE, loss_currency="USD", conversion_currency="USD",
            loss_per_price_unit_per_volume=D("100000"), conversion_to_account=D("1"),
            volume_min=D("0.01"), volume_max=D("5"), volume_step=D("0.01"),
            observed_at=self.now, valid_until=self.now+timedelta(minutes=1))
        self.trade = self.api.ProposedTradeRisk(decision=research_decision(), entry=D("1.10"), stop=D("1.09"))

    def evaluate(self, **changes):
        arguments = dict(trade=self.trade, account=self.account, instrument=self.instrument,
                         policy=self.policy, assessed_at=self.now)
        arguments.update(changes)
        return self.api.evaluate_risk(**arguments)

    def rejected(self, result, reason):
        self.assertEqual(result.status, "REJECTED")
        self.assertEqual(result.reason, reason)
        self.assertEqual((result.simulation_volume, result.trade_risk, result.projected_total_risk,
                          result.allowed_risk, result.loss_per_volume), (None,)*5)

    def test_buy_golden_loss_sizing_and_projected_exposure(self):
        result = self.evaluate()
        self.assertEqual((result.status, result.reason), ("APPROVED_FOR_SIMULATION", "WITHIN_LIMITS"))
        self.assertEqual((result.loss_per_volume, result.allowed_risk, result.simulation_volume,
                          result.trade_risk, result.projected_total_risk),
                         (D("1000"), D("95"), D("0.09"), D("90"), D("240")))
        self.assertEqual((result.symbol,result.account_currency,result.research_signal,result.assessed_at),
                         ("EURUSD","USD",Signal.BUY,self.now))

    def test_sell_golden_uses_loss_side_stop_and_identical_money_units(self):
        trade = replace(self.trade, decision=research_decision((5, 6, 7, 8, 9, 1)), stop=D("1.11"))
        result = self.evaluate(trade=trade)
        self.assertEqual((result.research_signal,result.simulation_volume,result.trade_risk,
                          result.projected_total_risk), (Signal.SELL,D("0.09"),D("90"),D("240")))

    def test_hold_never_approves_a_trade(self):
        trade = replace(self.trade,decision=research_decision((3,)*6))
        self.rejected(self.evaluate(trade=trade), "HOLD_SIGNAL")

    def test_each_independent_budget_cap_limits_sizing(self):
        cases = (
            (dict(account=replace(self.account,available_risk_budget=D("85"))), D("85"),D("0.08"),D("80")),
            (dict(policy=replace(self.policy,max_trade_risk=D("75"))), D("75"),D("0.07"),D("70")),
            (dict(policy=replace(self.policy,max_trade_fraction=D("0.0065"))), D("65"),D("0.06"),D("60")),
            (dict(policy=replace(self.policy,max_total_risk=D("205"))), D("55"),D("0.05"),D("50")),
        )
        for arguments,budget,volume,risk in cases:
            with self.subTest(arguments=arguments):
                result = self.evaluate(**arguments)
                self.assertEqual((result.allowed_risk,result.simulation_volume,result.trade_risk),
                                 (budget,volume,risk))

    def test_zero_budget_rejects_without_using_equity_as_available_money(self):
        self.rejected(self.evaluate(account=replace(self.account,available_risk_budget=D("0"))), "NO_RISK_BUDGET")

    def test_zero_or_negative_equity_is_invalid_input(self):
        for value in (D("0"),D("-1")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                replace(self.account,equity=value)

    def test_missing_loss_factor_or_conversion_rejects(self):
        for name in ("loss_per_price_unit_per_volume","conversion_to_account"):
            with self.subTest(name=name):
                self.rejected(self.evaluate(instrument=replace(self.instrument,**{name:None})), "MISSING_CONVERSION")

    def test_explicit_foreign_currency_conversion_golden(self):
        metadata = replace(self.instrument,loss_currency="EUR",conversion_to_account=D("1.2"))
        result = self.evaluate(instrument=metadata)
        self.assertEqual((result.loss_per_volume,result.simulation_volume,result.trade_risk,
                          result.projected_total_risk), (D("1200"),D("0.07"),D("84"),D("234")))

    def test_same_currency_conversion_must_explicitly_equal_one(self):
        self.rejected(self.evaluate(instrument=replace(self.instrument,conversion_to_account=D("1.2"))),
                      "CONTRADICTORY_CONVERSION")

    def test_conversion_rate_cannot_be_reused_for_another_account_currency(self):
        self.rejected(self.evaluate(account=replace(self.account,currency="EUR")), "SCOPE_MISMATCH")

    def test_decision_rejects_inconsistent_risk_product(self):
        with self.assertRaises(ValueError):
            replace(self.evaluate(),trade_risk=D("89"))

    def test_inverse_or_other_unsupported_loss_model_rejects(self):
        self.rejected(self.evaluate(instrument=replace(self.instrument,loss_model=self.api.LossModel.INVERSE_PRICE)),
                      "UNSUPPORTED_LOSS_MODEL")

    def test_wrong_side_and_zero_distance_stops_reject_for_both_directions(self):
        for decision,stops in ((self.trade.decision,("1.10","1.11")),
                               (research_decision((5,6,7,8,9,1)),("1.10","1.09"))):
            for stop in stops:
                with self.subTest(signal=decision.signal,stop=stop):
                    self.rejected(self.evaluate(trade=replace(self.trade,decision=decision,stop=D(stop))), "INVALID_STOP")

    def test_below_minimum_rejects_instead_of_increasing_risk(self):
        result = self.evaluate(account=replace(self.account,available_risk_budget=D("9.999999999999999999")))
        self.rejected(result,"VOLUME_BELOW_MINIMUM")

    def test_budget_above_maximum_selects_largest_valid_offset_grid_volume(self):
        metadata = replace(self.instrument,loss_per_price_unit_per_volume=D("10000"),
                           volume_min=D("0.1"),volume_max=D("1.25"),volume_step=D("0.2"))
        account = replace(self.account,available_risk_budget=D("200"))
        policy = replace(self.policy,max_trade_risk=D("200"),max_trade_fraction=D("0.02"),max_total_risk=D("400"))
        result = self.evaluate(instrument=metadata,account=account,policy=policy)
        self.assertEqual((result.simulation_volume,result.trade_risk,result.projected_total_risk),
                         (D("1.1"),D("110"),D("260")))

    def test_threshold_equality_and_one_minimal_decimal_increment(self):
        metadata = replace(self.instrument,loss_per_price_unit_per_volume=D("10000"),
                           volume_min=D("0.1"),volume_step=D("0.2"))
        for budget,volume,risk in (("29.999999999999999999","0.1","10"),
                                   ("30","0.3","30"),("30.000000000000000001","0.3","30")):
            with self.subTest(budget=budget):
                result = self.evaluate(instrument=metadata,account=replace(self.account,available_risk_budget=D(budget)))
                self.assertEqual((result.simulation_volume,result.trade_risk), (D(volume),D(risk)))

    def test_minimum_exactly_affordable_is_valid(self):
        result = self.evaluate(account=replace(self.account,available_risk_budget=D("10")))
        self.assertEqual((result.simulation_volume,result.trade_risk), (D("0.01"),D("10")))

    def test_repeating_ratio_division_never_rounds_volume_up(self):
        metadata = replace(self.instrument,loss_per_price_unit_per_volume=D("300"),
                           volume_min=D("0.1"),volume_step=D("0.1"))
        result = self.evaluate(instrument=metadata,account=replace(self.account,available_risk_budget=D("1")))
        self.assertEqual((result.loss_per_volume,result.simulation_volume,result.trade_risk),
                         (D("3"),D("0.3"),D("0.9")))

    def test_small_decimal_budget_does_not_suffer_binary_float_error(self):
        metadata = replace(self.instrument,loss_per_price_unit_per_volume=D("100"),
                           volume_min=D("0.1"),volume_step=D("0.1"))
        result = self.evaluate(instrument=metadata,account=replace(self.account,available_risk_budget=D("0.3")))
        self.assertEqual((result.simulation_volume,result.trade_risk), (D("0.3"),D("0.3")))

    def test_existing_plus_pending_risk_are_both_included_at_total_cap(self):
        result = self.evaluate(policy=replace(self.policy,max_total_risk=D("240")))
        self.assertEqual((result.simulation_volume,result.projected_total_risk), (D("0.09"),D("240")))
        lower = self.evaluate(policy=replace(self.policy,max_total_risk=D("239.999999999999999999")))
        self.assertEqual((lower.simulation_volume,lower.projected_total_risk), (D("0.08"),D("230")))
        higher = self.evaluate(policy=replace(self.policy,max_total_risk=D("240.000000000000000001")))
        self.assertEqual((higher.simulation_volume,higher.projected_total_risk), (D("0.09"),D("240")))

    def test_existing_exposure_at_or_over_cap_cannot_be_reduced_by_new_trade(self):
        for cap in (D("150"),D("149")):
            with self.subTest(cap=cap):
                self.rejected(self.evaluate(policy=replace(self.policy,max_total_risk=cap)), "TOTAL_RISK_LIMIT")

    def test_missing_or_incomplete_exposure_is_not_assumed_zero(self):
        for changes in (dict(existing_risk=None),dict(pending_risk=None),dict(exposure_complete=False)):
            with self.subTest(changes=changes):
                self.rejected(self.evaluate(account=replace(self.account,**changes)), "MISSING_EXPOSURE")
        result = self.evaluate(account=replace(self.account,existing_risk=D("0"),pending_risk=D("0")))
        self.assertEqual(result.projected_total_risk,D("90"))

    def test_stale_or_future_account_and_metadata_are_rejected(self):
        for key,model,reason in (("account",self.account,"STALE_ACCOUNT"),
                                  ("instrument",self.instrument,"STALE_INSTRUMENT")):
            for changes in (dict(valid_until=self.now-timedelta(microseconds=1),observed_at=self.now-timedelta(minutes=2)),
                            dict(observed_at=self.now+timedelta(microseconds=1))):
                with self.subTest(key=key,changes=changes):
                    self.rejected(self.evaluate(**{key:replace(model,**changes)}),reason)

    def test_signal_clock_and_latest_visible_close_must_both_be_fresh(self):
        old = replace(self.trade.decision,as_of=self.now-timedelta(minutes=1),
                      decision_at=self.now-timedelta(minutes=1))
        future = replace(self.trade.decision,as_of=self.now+timedelta(microseconds=1))
        old_close = replace(self.trade.decision,decision_at=self.now-timedelta(minutes=1))
        policy = replace(self.policy,max_signal_age=timedelta(0))
        for decision in (old,future,old_close):
            with self.subTest(decision=decision):
                self.rejected(self.evaluate(trade=replace(self.trade,decision=decision),policy=policy), "STALE_SIGNAL")
        self.assertEqual(self.evaluate(policy=policy).status,"APPROVED_FOR_SIMULATION")

    def test_explicit_freshness_boundaries_are_inclusive(self):
        policy = replace(self.policy,max_signal_age=timedelta(minutes=1))
        result = self.evaluate(assessed_at=self.now+timedelta(minutes=1),policy=policy)
        self.assertEqual(result.status,"APPROVED_FOR_SIMULATION")
        self.rejected(self.evaluate(assessed_at=self.now+timedelta(minutes=1,microseconds=1),policy=policy),"STALE_ACCOUNT")

    def test_scope_mismatch_for_symbol_or_price_basis_rejects(self):
        for arguments in (dict(account=replace(self.account,symbol="GBPUSD")),
                          dict(instrument=replace(self.instrument,symbol="GBPUSD")),
                          dict(instrument=replace(self.instrument,price_basis=PriceBasis.ASK))):
            with self.subTest(arguments=arguments):
                self.rejected(self.evaluate(**arguments),"SCOPE_MISMATCH")

    def test_exact_finite_decimal_types_are_required(self):
        for model,fields in ((self.account,("equity","available_risk_budget","existing_risk","pending_risk")),
                             (self.instrument,("loss_per_price_unit_per_volume","conversion_to_account","volume_min","volume_max","volume_step")),
                             (self.trade,("entry","stop")),
                             (self.policy,("max_trade_risk","max_trade_fraction","max_total_risk"))):
            for name in fields:
                for value in (True,False,1,1.0,"1",D("NaN"),D("sNaN"),D("Infinity"),D("-Infinity"),D("-1")):
                    with self.subTest(model=type(model).__name__,name=name,value=value), self.assertRaises(ValueError):
                        replace(model,**{name:value})

    def test_supported_decimal_precision_and_scale_are_explicit(self):
        for value in (D("1E-19"),D("1E+19"),D("1.0000000000000000000000000000000001")):
            with self.subTest(value=value),self.assertRaises(ValueError):
                replace(self.trade,entry=value)
        result = self.evaluate(account=replace(self.account,equity=D("9"*34+"E+18")))
        self.assertEqual(result.simulation_volume,D("0.09"))

    def test_invalid_volume_metadata_is_not_clamped(self):
        for changes in (dict(volume_min=D("0")),dict(volume_max=D("0")),dict(volume_step=D("0")),
                        dict(volume_max=D("0.001"))):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(self.instrument,**changes)

    def test_policy_limits_and_prices_are_structurally_validated(self):
        for changes in (dict(max_trade_risk=D("0")),dict(max_total_risk=D("0")),
                        dict(max_trade_fraction=D("0")),dict(max_trade_fraction=D("1.01")),
                        dict(max_signal_age=timedelta(microseconds=-1)),dict(max_signal_age=True)):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                replace(self.policy,**changes)
        for field in ("entry","stop"):
            with self.subTest(field=field),self.assertRaises(ValueError):
                replace(self.trade,**{field:D("0")})

    def test_currency_enum_and_exposure_completeness_types_are_exact(self):
        for currency in (None,"","usd","USDT"," USD",123):
            with self.subTest(currency=currency),self.assertRaises(ValueError):
                replace(self.account,currency=currency)
        for changes in (dict(price_basis="BID"),dict(loss_model="LINEAR_PRICE_DISTANCE")):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                replace(self.instrument,**changes)
        with self.assertRaises(ValueError):
            replace(self.account,exposure_complete=1)

    def test_utc_boundaries_and_model_intervals_reject_invalid_values(self):
        for value in (None,True,"2026-01-01",self.now.replace(tzinfo=None),
                      self.now.astimezone(timezone(timedelta(hours=7)))):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.evaluate(assessed_at=value)
        for model in (self.account,self.instrument):
            with self.assertRaises(ValueError):
                replace(model,valid_until=self.now-timedelta(microseconds=1))

    def test_api_requires_exact_models_and_revalidates_nested_input(self):
        for name in ("trade","account","instrument","policy"):
            for value in (None,{},"private"):
                with self.subTest(name=name,value=value),self.assertRaises(ValueError):
                    self.evaluate(**{name:value})
        object.__setattr__(self.trade.decision,"signal","BUY")
        with self.assertRaises(ValueError):
            self.evaluate()

    def test_mutated_metadata_rejects_before_any_calculation_or_approval(self):
        object.__setattr__(self.instrument,"volume_step",D("0"))
        with self.assertRaises(ValueError):
            self.evaluate()

    def test_precision_is_independent_of_ambient_context_and_traps(self):
        expected = self.evaluate()
        with localcontext() as context:
            context.prec=2
            context.rounding=ROUND_UP
            context.traps[Inexact]=True
            self.assertEqual(self.evaluate(),expected)

    def test_exact_subtraction_survives_cancellation_at_large_price(self):
        trade = replace(self.trade,entry=D("9999999999999999.99"),stop=D("9999999999999999.98"))
        result = self.evaluate(trade=trade)
        self.assertEqual((result.loss_per_volume,result.trade_risk), (D("1000"),D("90")))

    def test_repeated_evaluation_is_equal_without_mutating_any_input(self):
        models = self.trade,self.account,self.instrument,self.policy
        before = tuple(map(asdict,models))
        self.assertEqual(self.evaluate(),self.evaluate())
        self.assertEqual(tuple(map(asdict,models)),before)

    def test_models_and_output_are_immutable_without_execution_authority(self):
        result=self.evaluate()
        for model,name in ((self.policy,"max_trade_risk"),(self.account,"equity"),
                           (self.instrument,"volume_step"),(self.trade,"entry"),(result,"simulation_volume")):
            with self.assertRaises(FrozenInstanceError):
                setattr(model,name,D("0"))
            self.assertFalse(hasattr(model,"__dict__"))
        self.assertTrue(result.limitations)
        for field in ("order","order_id","order_send","execution_adapter","actions_authorized","ready"):
            self.assertNotIn(field,asdict(result))

    def test_decision_schema_cannot_mix_rejection_with_approval_data(self):
        result=self.evaluate()
        for changes in (dict(schema_version=True),dict(schema_version=2),dict(status="APPROVED_FOR_SIMULATION"),
                        dict(reason="WITHIN_LIMITS"),dict(simulation_volume=D("0")),dict(trade_risk=D("96")),
                        dict(projected_total_risk=D("89")),dict(limitations=()),
                        dict(status=self.api.RiskStatus.REJECTED)):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                replace(result,**changes)

    def test_errors_do_not_disclose_caller_secrets(self):
        secret="credential:C:/private/account.sqlite3"
        with self.assertRaises(ValueError) as caught:
            self.evaluate(account=secret)
        self.assertNotIn(secret,str(caught.exception))

    def test_resource_isolation_on_success_and_rejection(self):
        code = """
import os,sys
from datetime import date,datetime,timedelta,timezone
from decimal import Decimal
sys.path[:0]=[SOURCE,TESTS]
from test_risk_evaluation import RiskEvaluationTests
case=RiskEvaluationTests()
case.setUp()
assert 'MetaTrader5' not in sys.modules and 'aiomql' not in sys.modules and 'sqlite3' not in sys.modules
def audit(event,args):
    if event in {'open','import','sqlite3.connect','socket.__new__','socket.connect','subprocess.Popen',
                 'os.system','os.listdir','os.scandir','os.mkdir','os.remove','os.rename','os.putenv','os.unsetenv'}:
        raise AssertionError('resource access '+event)
environment_codes={os.getenv.__code__,os._Environ.__getitem__.__code__,os._Environ.__iter__.__code__,os._Environ.__len__.__code__}
def profile(frame,event,value):
    if event=='call':
        name=frame.f_globals.get('__name__','')
        if (frame.f_code in environment_codes or name in ('aiomql_engine.supervisor','aiomql_engine.execution')
                or name.startswith(('threading','asyncio','concurrent.futures','aiomql.'))):
            raise AssertionError('environment or runtime call')
    if event=='c_call':
        name=getattr(value,'__name__','')
        owner=getattr(value,'__self__',None)
        module=getattr(value,'__module__','')
        if module in ('nt','posix','time','_thread') or (owner in (datetime,date) and name in ('now','utcnow','today')):
            raise AssertionError('implicit clock or OS call')
sys.addaudithook(audit)
sys.setprofile(profile)
try:
    result=case.evaluate()
    assert result.status=='APPROVED_FOR_SIMULATION' and result.trade_risk==Decimal('90')
    from dataclasses import replace
    result=case.evaluate(account=replace(case.account,pending_risk=None))
    assert result.status=='REJECTED' and result.reason=='MISSING_EXPOSURE'
    try:
        case.evaluate(account=None)
    except ValueError:
        pass
    else:
        raise AssertionError('invalid account accepted')
finally:
    sys.setprofile(None)
assert 'MetaTrader5' not in sys.modules and 'sqlite3' not in sys.modules
"""
        code=code.replace("SOURCE",repr(str(ROOT/"src"))).replace("TESTS",repr(str(ROOT/"tests/offline")))
        result=subprocess.run([sys.executable,"-S","-B","-c",code],capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)


if __name__=="__main__":
    unittest.main()
