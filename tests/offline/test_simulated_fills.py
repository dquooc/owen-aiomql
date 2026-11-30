"""Single-candidate retrospective fill contracts with exact price/fee goldens."""
from dataclasses import FrozenInstanceError, asdict, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, Inexact, ROUND_UP, localcontext
import importlib
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src"))
from aiomql_engine.historical_bars import HistoricalBar, HistoricalSeries, PriceBasis
from aiomql_engine.strategy_signals import Signal
import test_simulated_intents as intent_fixtures
from test_risk_evaluation import research_decision

MODULE="aiomql_engine.simulated_fills"
D=Decimal


def make_intent(*,sell=False):
    case=intent_fixtures.SimulatedIntentTests()
    case.setUp()
    if not sell:
        return case.build().intent
    signal=research_decision((5,6,7,8,9,1))
    trade=replace(case.trade,decision=signal,stop=D("1.11"))
    evidence=case.make_evidence(trade=trade)
    proposal=case.make_proposal(trade=trade,volume=evidence.risk_decision.simulation_volume)
    return case.build(signal=signal,risk=evidence.risk_decision,proposal=proposal,evidence=evidence).intent


class SimulatedFillTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec(MODULE),"A65 fill module missing")
        self.api=importlib.import_module(MODULE)
        self.intent=make_intent()
        self.now=self.intent.proposed_at
        self.frame=timedelta(minutes=1)
        self.window=self.api.FillWindow(start_at=self.now,end_at=self.at(4))
        self.costs=self.api.FillCostPolicy(symbol="EURUSD",price_model=self.api.ExecutionPriceModel.EXECUTION_SIDE,
            spread=None,adverse_slippage=D("0.0002"),commission=D("1.25"),commission_currency="USD",
            commission_convention=self.api.CommissionConvention.PER_FILL,commission_volume_units=None)

    def at(self,minute):
        return self.now+minute*self.frame

    def series(self,prices=("1.1000","1.1010","1.1020"),*,offsets=None,available=None,basis=PriceBasis.ASK,symbol="EURUSD",labels=None):
        bars=[]
        for index,value in enumerate(prices):
            price=D(value)
            opening=self.at(index if offsets is None else offsets[index])
            closing=opening+self.frame
            bars.append(HistoricalBar(symbol=symbol,timeframe=self.frame,price_basis=basis,
                open_at=opening,close_at=closing,available_at=(available or {}).get(index,closing),
                open=price,high=price,low=price,close=price,provenance="synthetic-a65" if labels is None else labels[index]))
        return HistoricalSeries(symbol=symbol,timeframe=self.frame,price_basis=basis,bars=tuple(bars))

    def simulate(self,series=None,**changes):
        arguments=dict(window=self.window,costs=self.costs)
        arguments.update(changes)
        intent=arguments.pop("intent",self.intent)
        return self.api.simulate_fill(intent,self.series() if series is None else series,**arguments)

    def no_fill(self,outcome,reason):
        self.assertEqual((outcome.status,outcome.reason),("NO_FILL",reason))
        self.assertIsNone(outcome.fill)
        self.assertFalse(outcome.broker_execution_authorized)
        self.assertFalse(outcome.post_fill_risk_validated)

    def test_buy_next_open_exact_nonzero_slippage_and_flat_commission(self):
        outcome=self.simulate()
        self.assertEqual((outcome.status,outcome.reason),("FILLED","NEXT_ELIGIBLE_OPEN"))
        fill=outcome.fill
        self.assertEqual((fill.execution_at,fill.evidence_close_at,fill.evidence_available_at),
                         (self.at(1),self.at(2),self.at(2)))
        self.assertEqual((fill.source_open_price,fill.side_open_price,fill.fill_price),
                         (D("1.1010"),D("1.1010"),D("1.1012")))
        self.assertEqual((fill.spread_price_adjustment,fill.slippage,fill.commission_fee,fill.commission_currency),
                         (D("0"),D("0.0002"),D("1.25"),"USD"))
        self.assertEqual((outcome.direction,outcome.volume,outcome.volume_units,outcome.proposed_entry,outcome.protective_stop),
                         (Signal.BUY,D("0.09"),"synthetic-contract-unit",D("1.10"),D("1.09")))
        self.assertEqual((outcome.source_price_basis,fill.execution_price_basis),(PriceBasis.ASK,PriceBasis.ASK))
        self.assertEqual(fill.source_provenance,"synthetic-a65")

    def test_sell_next_open_and_exact_per_volume_commission(self):
        intent=make_intent(sell=True)
        costs=replace(self.costs,commission=D("3.50"),commission_convention=self.api.CommissionConvention.PER_VOLUME,
                      commission_volume_units=intent.volume_units)
        result=self.simulate(self.series(("1.1000","1.0990"),basis=PriceBasis.BID),intent=intent,costs=costs)
        self.assertEqual((result.fill.side_open_price,result.fill.fill_price,result.fill.commission_fee),
                         (D("1.0990"),D("1.0988"),D("0.3150")))
        self.assertEqual(result.fill.execution_price_basis,PriceBasis.BID)

    def test_explicit_bid_to_ask_spread_model_buy_golden(self):
        costs=replace(self.costs,price_model=self.api.ExecutionPriceModel.OPPOSITE_SIDE_SPREAD,
                      spread=D("0.0002"),adverse_slippage=D("0.0001"))
        result=self.simulate(self.series(("1.10","1.1008"),basis=PriceBasis.BID),costs=costs)
        self.assertEqual((result.fill.side_open_price,result.fill.fill_price,result.fill.spread_price_adjustment),
                         (D("1.1010"),D("1.1011"),D("0.0002")))
        self.assertEqual((result.source_price_basis,result.fill.execution_price_basis),(PriceBasis.BID,PriceBasis.ASK))

    def test_explicit_ask_to_bid_spread_model_sell_golden(self):
        intent=make_intent(sell=True)
        costs=replace(self.costs,price_model=self.api.ExecutionPriceModel.OPPOSITE_SIDE_SPREAD,
                      spread=D("0.0002"),adverse_slippage=D("0.0001"))
        result=self.simulate(self.series(("1.10","1.0992"),basis=PriceBasis.ASK),intent=intent,costs=costs)
        self.assertEqual((result.fill.side_open_price,result.fill.fill_price),(D("1.0990"),D("1.0989")))
        self.assertEqual((result.source_price_basis,result.fill.execution_price_basis),(PriceBasis.ASK,PriceBasis.BID))

    def test_execution_side_quotes_do_not_assume_or_double_charge_spread(self):
        result=self.simulate()
        self.assertIsNone(result.costs.spread)
        self.assertEqual(result.fill.spread_price_adjustment,D("0"))
        for value in (D("0"),D("0.0002")):
            with self.subTest(value=value):
                self.no_fill(self.simulate(costs=replace(self.costs,spread=value)),"CONTRADICTORY_SPREAD")

    def test_explicit_zero_costs_are_supported_without_hidden_defaults(self):
        costs=replace(self.costs,commission=D("0"),adverse_slippage=D("0"))
        result=self.simulate(costs=costs)
        self.assertEqual((result.fill.fill_price,result.fill.commission_fee),(D("1.1010"),D("0")))
        modeled=replace(costs,price_model=self.api.ExecutionPriceModel.OPPOSITE_SIDE_SPREAD,spread=D("0"))
        result=self.simulate(self.series(basis=PriceBasis.BID),costs=modeled)
        self.assertEqual(result.fill.fill_price,D("1.1010"))

    def test_missing_required_commission_slippage_or_currency_never_defaults_to_zero(self):
        for field in ("commission","commission_currency","adverse_slippage"):
            with self.subTest(field=field):
                self.no_fill(self.simulate(costs=replace(self.costs,**{field:None})),"MISSING_COST_DATA")
        costs=replace(self.costs,price_model=self.api.ExecutionPriceModel.OPPOSITE_SIDE_SPREAD)
        self.no_fill(self.simulate(self.series(basis=PriceBasis.BID),costs=costs),"MISSING_COST_DATA")

    def test_foreign_commission_currency_requires_unsupported_conversion(self):
        self.no_fill(self.simulate(costs=replace(self.costs,commission_currency="EUR")),"UNSUPPORTED_FEE_CURRENCY")

    def test_per_volume_fees_require_matching_explicit_units(self):
        costs=replace(self.costs,commission_convention=self.api.CommissionConvention.PER_VOLUME)
        self.no_fill(self.simulate(costs=costs),"MISSING_COST_DATA")
        self.no_fill(self.simulate(costs=replace(costs,commission_volume_units="other-unit")),"FEE_UNITS_MISMATCH")
        self.no_fill(self.simulate(costs=replace(self.costs,commission_volume_units=self.intent.volume_units)),"FEE_UNITS_MISMATCH")

    def test_unsupported_or_wrong_execution_basis_never_becomes_a_fill(self):
        for basis in (PriceBasis.BID,PriceBasis.MID,PriceBasis.LAST):
            with self.subTest(basis=basis):
                self.no_fill(self.simulate(self.series(basis=basis)),"UNSUPPORTED_PRICE_BASIS")
        modeled=replace(self.costs,price_model=self.api.ExecutionPriceModel.OPPOSITE_SIDE_SPREAD,spread=D("0.0002"))
        self.no_fill(self.simulate(costs=modeled),"UNSUPPORTED_PRICE_BASIS")

    def test_empty_and_only_preproposal_series_have_no_eligible_bar(self):
        for series in (self.series(()),self.series(("5","6"),offsets=[-1,0])):
            self.no_fill(self.simulate(series),"NO_ELIGIBLE_BAR")

    def test_first_open_strictly_after_proposal_is_used_never_same_or_older_open(self):
        series=self.series(("9","8","1.1010"),offsets=[-1,0,1])
        result=self.simulate(series)
        self.assertEqual((result.fill.execution_at,result.fill.source_open_price),(self.at(1),D("1.1010")))
        same=self.simulate(self.series(("5",),offsets=[0]))
        self.no_fill(same,"NO_ELIGIBLE_BAR")

    def test_first_candidate_open_outside_horizon_is_not_filled(self):
        self.no_fill(self.simulate(self.series(("1.1010",),offsets=[5])),"BAR_OUTSIDE_HORIZON")

    def test_open_at_horizon_cannot_use_future_close_evidence(self):
        self.no_fill(self.simulate(self.series(("1.1010",),offsets=[4])),"EVIDENCE_UNAVAILABLE")

    def test_delayed_evidence_blocks_first_bar_instead_of_selecting_later_available_bar(self):
        series=self.series(("1.1000","1.1010","1.1020"),available={1:self.at(10)})
        self.no_fill(self.simulate(series),"EVIDENCE_UNAVAILABLE")
        later=self.simulate(series,window=replace(self.window,end_at=self.at(10)))
        self.assertEqual((later.fill.execution_at,later.fill.evidence_available_at,later.fill.fill_price),
                         (self.at(1),self.at(10),D("1.1012")))

    def test_exact_availability_horizon_is_inclusive_with_microsecond_boundary(self):
        horizon=self.at(2)
        result=self.simulate(window=replace(self.window,end_at=horizon))
        self.assertEqual(result.status,"FILLED")
        self.no_fill(self.simulate(window=replace(self.window,end_at=horizon-timedelta(microseconds=1))),"EVIDENCE_UNAVAILABLE")

    def test_window_start_must_equal_proposal_not_skip_an_unfavorable_first_bar(self):
        window=replace(self.window,start_at=self.at(2))
        self.no_fill(self.simulate(window=window),"WINDOW_MISMATCH")
        point=self.api.FillWindow(start_at=self.now,end_at=self.now)
        self.no_fill(self.simulate(window=point),"BAR_OUTSIDE_HORIZON")

    def test_window_bounds_and_canonical_utc_are_validated(self):
        for value in (None,True,"2026-01-01",self.now.replace(tzinfo=None),
                      self.now.astimezone(timezone(timedelta(hours=7)))):
            for name in ("start_at","end_at"):
                with self.subTest(name=name,value=value),self.assertRaises(ValueError):
                    replace(self.window,**{name:value})
        with self.assertRaises(ValueError):
            replace(self.window,end_at=self.now-timedelta(microseconds=1))

    def test_future_append_and_changes_do_not_affect_first_fill_or_provenance(self):
        base=self.simulate(self.series(("1.1000","1.1010")))
        extended=self.simulate(self.series(("1.1000","1.1010","99","0.01"),labels=["synthetic-a65"]*2+["future-secret"]*2))
        self.assertEqual(base,extended)
        self.assertNotIn("future-secret",repr(asdict(extended)))

    def test_intrabar_high_low_close_outcomes_do_not_change_open_fill(self):
        series=self.series()
        expected=self.simulate(series)
        bar=replace(series.bars[1],high=D("100"),low=D("0.0001"),close=D("50"))
        changed=replace(series,bars=(series.bars[0],bar,series.bars[2]))
        self.assertEqual(self.simulate(changed),expected)

    def test_first_candidate_is_used_even_when_later_price_would_be_more_favorable(self):
        series=self.series(("1.1000","1.1050","1.1010"))
        self.assertEqual(self.simulate(series).fill.fill_price,D("1.1052"))

    def test_price_improvement_is_rejected_without_clamping_or_later_retry(self):
        series=self.series(("1.1000","1.0990","1.1050"))
        self.no_fill(self.simulate(series),"PRICE_IMPROVEMENT_UNSUPPORTED")
        sell=make_intent(sell=True)
        self.no_fill(self.simulate(self.series(("1.1000","1.1010","1.0950"),basis=PriceBasis.BID),intent=sell),
                     "PRICE_IMPROVEMENT_UNSUPPORTED")
        self.assertEqual(self.simulate(self.series(("1.1000","1.0999"))).fill.fill_price,D("1.1001"))

    def test_nonpositive_prices_or_adverse_adjustment_crossing_zero_do_not_fill(self):
        self.no_fill(self.simulate(self.series(("1.10","0"))),"NON_POSITIVE_PRICE")
        sell=make_intent(sell=True)
        costs=replace(self.costs,adverse_slippage=D("2"))
        self.no_fill(self.simulate(self.series(("1.10","1.09"),basis=PriceBasis.BID),intent=sell,costs=costs),"NON_POSITIVE_PRICE")

    def test_invalid_cost_numeric_types_nan_infinity_and_negatives_reject(self):
        for field in ("spread","adverse_slippage","commission"):
            for value in (True,False,1,0.1,"0.1",D("NaN"),D("sNaN"),D("Infinity"),D("-1")):
                with self.subTest(field=field,value=value),self.assertRaises(ValueError):
                    replace(self.costs,**{field:value})

    def test_cost_precision_and_exact_enum_currency_units_are_validated(self):
        for changes in (dict(commission=D("1E-19")),dict(commission=D("1E+19")),
                        dict(commission_currency="usd"),dict(commission_currency=True),
                        dict(price_model="EXECUTION_SIDE"),dict(commission_convention="PER_FILL"),
                        dict(commission_volume_units=" ")):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                replace(self.costs,**changes)

    def test_unrepresentable_exact_arithmetic_is_no_fill_instead_of_rounded_success(self):
        self.no_fill(self.simulate(self.series(("1.10","1E+1000"))),"UNSUPPORTED_ARITHMETIC")

    def test_scope_symbol_mismatch_is_no_fill(self):
        self.no_fill(self.simulate(self.series(symbol="GBPUSD")),"SCOPE_MISMATCH")
        self.no_fill(self.simulate(costs=replace(self.costs,symbol="GBPUSD")),"SCOPE_MISMATCH")

    def test_invalid_source_is_revalidated_without_repair_or_sort(self):
        for mutation in ("order","overlap","nonfinite"):
            series=self.series()
            if mutation=="order":
                object.__setattr__(series,"bars",tuple(reversed(series.bars)))
            elif mutation=="overlap":
                object.__setattr__(series,"bars",(series.bars[0],series.bars[0]))
            else:
                object.__setattr__(series.bars[1],"open",D("NaN"))
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):
                self.simulate(series)

    def test_only_exact_accepted_models_are_supported_and_errors_are_sanitized(self):
        secret="credential:C:/private/account.sqlite3"
        for value in (None,{},secret):
            with self.subTest(value=value),self.assertRaises(ValueError) as caught:
                self.api.simulate_fill(value,self.series(),window=self.window,costs=self.costs)
            self.assertNotIn(secret,str(caught.exception))
        for field in ("window","costs"):
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.simulate(**{field:secret})
        with self.assertRaises(ValueError):
            self.api.simulate_fill(self.intent,self.series().view(as_of=self.at(4)),window=self.window,costs=self.costs)

    def test_repetition_and_context_independence_without_mutating_intent_or_account(self):
        series=self.series()
        before=asdict(self.intent),asdict(series),asdict(self.costs)
        expected=self.simulate(series)
        self.assertEqual(self.simulate(series),expected)
        with localcontext() as context:
            context.prec=2
            context.rounding=ROUND_UP
            context.traps[Inexact]=True
            self.assertEqual(self.simulate(series),expected)
        self.assertEqual(before,(asdict(self.intent),asdict(series),asdict(self.costs)))

    def test_fill_price_change_does_not_reapprove_risk_or_change_size_stop_and_original_entry(self):
        result=self.simulate()
        self.assertEqual(result.fill.fill_price,D("1.1012"))  # 100.8 USD distance risk exceeds original 95 budget.
        self.assertEqual((result.proposed_entry,result.protective_stop,result.volume), (D("1.10"),D("1.09"),D("0.09")))
        self.assertEqual(result.intent.risk_decision.allowed_risk,D("95"))
        self.assertFalse(result.post_fill_risk_validated)
        self.assertTrue(result.limitations)
        self.assertFalse(result.fill.post_fill_risk_validated)
        self.assertFalse(result.broker_execution_authorized)
        self.assertTrue(result.simulation_only)

    def test_all_new_models_and_fill_records_are_immutable(self):
        result=self.simulate()
        for model,name,value in ((self.window,"end_at",self.now),(self.costs,"commission",D("0")),
                                (result,"fill",None),(result.fill,"fill_price",D("9"))):
            with self.assertRaises(FrozenInstanceError):
                setattr(model,name,value)
            self.assertFalse(hasattr(model,"__dict__"))
        self.assertEqual(result.fill.schema_version,1)
        self.assertEqual(result.schema_version,1)

    def test_output_cannot_claim_execution_postfill_risk_or_inconsistent_price_fee(self):
        result=self.simulate()
        for changes in (dict(schema_version=True),dict(schema_version=2),dict(broker_execution_authorized=True),
                        dict(broker_execution_authorized=0),dict(post_fill_risk_validated=True),dict(simulation_only=False),
                        dict(fill=replace(result.fill,fill_price=D("1.1013"))),dict(fill=replace(result.fill,commission_fee=D("0"))),
                        dict(fill=None),dict(limitations=())):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                replace(result,**changes)
        for changes in (dict(broker_execution_authorized=True),dict(post_fill_risk_validated=True),dict(simulation_only=False)):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                replace(result.fill,**changes)

    def test_no_fill_contains_no_fabricated_price_time_or_order_identifiers(self):
        result=self.simulate(self.series(()))
        self.no_fill(result,"NO_ELIGIBLE_BAR")
        data=asdict(result)
        self.assertIsNone(data["fill"])
        for name in ("ticket","order_id","deal_id","position","execution_at","fill_price","pnl"):
            self.assertNotIn(name,data)
        with self.assertRaises(ValueError):
            replace(result,fill=self.simulate().fill)

    def test_fill_record_does_not_retain_source_series_or_future_ohlc(self):
        data=asdict(self.simulate().fill)
        for name in ("bars","series","high","low","close","ticket","order_id","deal_id"):
            self.assertNotIn(name,data)

    def test_resource_isolation_on_success_no_fill_and_invalid_input(self):
        code="""
import os,sys
from datetime import date,datetime
from dataclasses import replace
sys.path[:0]=[SOURCE,TESTS]
from test_simulated_fills import SimulatedFillTests
case=SimulatedFillTests()
case.setUp()
series=case.series()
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
    costs=replace(case.costs)
    result=case.simulate(series,costs=costs)
    assert result.status=='FILLED' and not result.broker_execution_authorized
    assert case.simulate(series,costs=replace(costs,commission=None)).reason=='MISSING_COST_DATA'
    try:
        case.api.simulate_fill(None,series,window=case.window,costs=costs)
    except ValueError:
        pass
    else:
        raise AssertionError('invalid intent accepted')
finally:
    sys.setprofile(None)
assert 'MetaTrader5' not in sys.modules and 'sqlite3' not in sys.modules
"""
        code=code.replace("SOURCE",repr(str(ROOT/"src"))).replace("TESTS",repr(str(ROOT/"tests/offline")))
        result=subprocess.run([sys.executable,"-S","-B","-c",code],capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)


if __name__=="__main__":
    unittest.main()
