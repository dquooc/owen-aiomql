"""Opposite-crossover exit gates with accepted A66 position/ledger fixtures."""
from copy import copy
from dataclasses import FrozenInstanceError, replace
from datetime import timedelta
from decimal import Decimal
import importlib
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from aiomql_engine.historical_bars import HistoricalBar, HistoricalView, PriceBasis
from aiomql_engine.strategy_signals import Signal, SmaCrossoverParameters, evaluate_sma_crossover
import test_autonomous_plans as fixtures

D=Decimal
MODULE='aiomql_engine.exit_eligibility'
LONG_EXIT=(5,4,3,2,1,9,0,0,0)
SHORT_EXIT=(5,6,7,8,9,1,10,10,10)


def view(values=LONG_EXIT,cutoff=None,frame=fixtures.FRAME):
    bars=tuple(HistoricalBar(symbol='EURUSD',timeframe=frame,price_basis=PriceBasis.BID,
        open_at=fixtures.START+i*frame,close_at=fixtures.START+(i+1)*frame,
        available_at=fixtures.START+(i+1)*frame,open=D(v),high=D(v),low=D(v),close=D(v),
        provenance='synthetic-exit-research') for i,v in enumerate(values))
    return HistoricalView(symbol='EURUSD',timeframe=frame,price_basis=PriceBasis.BID,
        as_of=fixtures.at(9) if cutoff is None else cutoff,bars=bars)


class ExitEligibilityTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec(MODULE),'A76.1 exit gate missing')
        self.api=importlib.import_module(MODULE)
        self.fixture=fixtures.AutonomousPlanTests();self.fixture.setUp()

    def args(self,*,short=False,values=None,bid=None,proposed=None,flat=False,unvalued=False):
        bid=view(SHORT_EXIT if short else LONG_EXIT) if bid is None and values is None else view(values) if bid is None else bid
        proposed=bid.as_of if proposed is None else proposed
        research=evaluate_sma_crossover(bid,SmaCrossoverParameters(short_window=3,long_window=5))
        book=self.fixture.portfolio(positioned=not flat,short=short,as_of=proposed,
            mark_available=proposed+timedelta(minutes=1) if unvalued else None)
        return dict(bid=bid,research=research,key=self.fixture.key(research),portfolio=book,
            proposed_at=proposed,portfolio_observed_at=proposed,portfolio_available_at=proposed,
            max_signal_age=timedelta(minutes=1))

    def reason(self,want,args):
        result=self.api.check_exit_eligibility(**args)
        self.assertEqual(result.reason,getattr(self.api.ExitEligibilityReason,want))
        self.assertEqual(result.eligible,want=='ELIGIBLE')
        self.assertEqual(result.decision_at,args['research'].decision_at)
        return result

    def test_long_sell_is_eligible_even_if_only_valuation_is_unknown(self):
        for unvalued in (False,True):
            args=self.args(unvalued=unvalued)
            self.assertEqual((args['portfolio'].position.direction,args['research'].signal),(Signal.BUY,Signal.SELL))
            self.reason('ELIGIBLE',args)
            if unvalued:self.assertIsNone(args['portfolio'].equity)

    def test_short_buy_is_eligible(self):
        args=self.args(short=True)
        self.assertEqual((args['portfolio'].position.direction,args['research'].signal),(Signal.SELL,Signal.BUY))
        self.reason('ELIGIBLE',args)

    def test_same_direction_hold_insufficient_and_flat_have_distinct_reasons(self):
        for short,values,want in ((False,SHORT_EXIT,'SAME_DIRECTION'),(True,LONG_EXIT,'SAME_DIRECTION'),
                                  (False,(5,)*9,'HOLD_SIGNAL'),(False,(5,4),'INSUFFICIENT_HISTORY')):
            self.reason(want,self.args(short=short,values=values))
        self.reason('FLAT_PORTFOLIO',self.args(flat=True))

    def test_complete_research_key_header_and_m1_binding_are_required(self):
        args=self.args()
        for change in (dict(research=replace(args['research'],current_short_sma=D('0.0'))),
                       dict(key=replace(args['key'],symbol='OTHER')),
                       dict(key=replace(args['key'],latest_close_at=fixtures.at(8))),
                       dict(key=replace(args['key'],parameters=SmaCrossoverParameters(short_window=2,long_window=5))),
                       dict(bid=replace(args['bid'],price_basis=PriceBasis.ASK,
                            bars=tuple(replace(b,price_basis=PriceBasis.ASK) for b in args['bid'].bars)))):
            with self.subTest(change=change),self.assertRaises(ValueError):self.api.check_exit_eligibility(**(args|change))
        m5=view(cutoff=fixtures.at(45),frame=timedelta(minutes=5))
        with self.assertRaises(ValueError):self.api.check_exit_eligibility(**self.args(bid=m5))

    def test_stale_and_future_evidence_and_invalid_time_types_fail_closed(self):
        at=fixtures.at;micro=timedelta(microseconds=1)
        self.reason('ELIGIBLE',self.args(proposed=at(10)))
        self.reason('STALE_SIGNAL',self.args(proposed=at(10)+micro))
        args=self.args();self.reason('STALE_PORTFOLIO',self.args(proposed=at(10))|{'portfolio':args['portfolio']})
        for change in (dict(proposed_at=at(9)-micro),dict(portfolio_observed_at=at(9).replace(tzinfo=None)),
                       dict(max_signal_age=True),dict(bid={}),dict(portfolio={})):
            with self.subTest(change=change),self.assertRaises(ValueError):self.api.check_exit_eligibility(**(args|change))
        invalid=copy(args['bid'])
        object.__setattr__(invalid,'bars',invalid.bars[:-1]+(replace(invalid.bars[-1],available_at=at(9)+micro),))
        with self.assertRaises(ValueError):self.api.check_exit_eligibility(**(args|{'bid':invalid}))

    def test_invalid_position_quantity_direction_or_missing_history_is_not_assumed(self):
        args=self.args()
        for name,value in (('volume',D('0')),('volume',True),('direction',Signal.HOLD)):
            position=copy(args['portfolio'].position);object.__setattr__(position,name,value)
            book=copy(args['portfolio']);object.__setattr__(book,'position',position)
            with self.subTest(name=name,value=value),self.assertRaises(ValueError):
                self.api.check_exit_eligibility(**(args|{'portfolio':book}))
        book=copy(args['portfolio']);object.__setattr__(book,'processed_fills',())
        with self.assertRaises(ValueError):self.api.check_exit_eligibility(**(args|{'portfolio':book}))

    def test_a68_fill_and_delayed_mark_support_must_precede_observation(self):
        args=self.args();floor=fixtures.at(8)+timedelta(seconds=30)
        args['portfolio']=self.fixture.portfolio(positioned=True,mark_available=floor)
        self.reason('ELIGIBLE',args|{'portfolio_observed_at':floor})
        for change in (dict(portfolio_observed_at=floor-timedelta(microseconds=1)),
                       dict(portfolio_observed_at=fixtures.at(7)),
                       dict(portfolio_available_at=fixtures.at(9)+timedelta(microseconds=1)),
                       dict(portfolio_observed_at=fixtures.at(9),portfolio_available_at=fixtures.at(8))):
            with self.subTest(change=change),self.assertRaises(ValueError):self.api.check_exit_eligibility(**(args|change))

    def test_crossover_from_before_position_open_is_not_reused_as_exit(self):
        args=self.args(short=True,values=(5,4,3,2,1,9))
        self.reason('SIGNAL_BEFORE_POSITION',args|{'max_signal_age':timedelta(minutes=10)})

    def test_frozen_deterministic_result_has_no_price_stop_volume_or_authorization(self):
        args=self.args()
        with patch('aiomql_engine.autonomous_plans.TradeCandidate',side_effect=AssertionError('candidate')), \
             patch('aiomql_engine.simulated_fills.simulate_fill',side_effect=AssertionError('fill')), \
             patch('aiomql_engine.simulated_portfolio.account_portfolio',side_effect=AssertionError('mutation')):
            result=self.reason('ELIGIBLE',args)
        self.assertEqual(result,self.api.check_exit_eligibility(**args))
        self.assertEqual(hash(result),hash(replace(result)))
        self.assertFalse(hasattr(result,'__dict__'));self.assertTrue(result.simulation_only)
        self.assertFalse(result.broker_execution_authorized)
        for name in ('entry','stop','volume','risk_decision','intent','fill','candidate','pnl'):
            self.assertFalse(hasattr(result,name))
        with self.assertRaises(FrozenInstanceError):result.eligible=False
        for change in (dict(eligible=1),dict(eligible=False),dict(schema_version=True),dict(broker_execution_authorized=True)):
            with self.assertRaises(ValueError):replace(result,**change)

    def test_fresh_child_has_no_native_import_or_resource_side_effect(self):
        code=r'''
import importlib.abc,sys
from pathlib import Path
root=Path(sys.argv[1]);sys.path[:0]=[str(root/'src'),str(root/'tests/offline')]
class NoNative(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname.lower().startswith(('metatrader5','aiomql.')):raise AssertionError(fullname)
sys.meta_path.insert(0,NoNative())
from test_exit_eligibility import ExitEligibilityTests
case=ExitEligibilityTests();case.setUp();args=case.args()
def audit(event,args):
 if event=='open' or event.startswith(('sqlite3.','socket.','subprocess.','os.system','os.listdir','os.scandir')):raise AssertionError(event)
sys.addaudithook(audit)
assert case.api.check_exit_eligibility(**args).eligible
assert not any(n.lower().startswith('metatrader5') for n in sys.modules)
print('EXIT_GATE_PURE_PASS')
'''
        with tempfile.TemporaryDirectory(prefix='a76-1-owned-') as cwd:
            run=subprocess.run([sys.executable,'-B','-c',code,str(ROOT)],cwd=cwd,text=True,capture_output=True)
            self.assertEqual(run.returncode,0,run.stdout+run.stderr)
            self.assertIn('EXIT_GATE_PURE_PASS',run.stdout)
            self.assertEqual(list(Path(cwd).iterdir()),[])


if __name__=='__main__':unittest.main()
