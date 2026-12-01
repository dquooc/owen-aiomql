"""Causal closing assumptions over real accepted opposite-crossover positions."""
from copy import copy
from dataclasses import FrozenInstanceError, replace
from datetime import timedelta
from decimal import Decimal, Inexact, ROUND_UP, localcontext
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
from aiomql_engine.autonomous_plans import StopRole
from aiomql_engine.entry_stop_pricing import FixedStopPolicy
from aiomql_engine.exit_eligibility import check_exit_eligibility
from aiomql_engine.historical_bars import PriceBasis
from aiomql_engine.strategy_signals import Signal
import test_exit_eligibility as fixtures

D=Decimal
MODULE='aiomql_engine.exit_stop_pricing'
LONG_EXIT=('1.1005','1.1004','1.1003','1.1002','1.1001','1.1009','1.1000','1.1000','1.1000')
SHORT_EXIT=('1.1001','1.1002','1.1003','1.1004','1.1005','1.0997','1.1006','1.1006','1.1006')


class ExitStopPricingTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec(MODULE),'A76.2 pricing module missing')
        self.api=importlib.import_module(MODULE)
        self.case=fixtures.ExitEligibilityTests();self.case.setUp()
        self.policy=FixedStopPolicy(distance=D('.0100'),price_tick=D('.0001'),grid_origin=D('0'))

    def args(self,short=False,*,flat=False,proposed=None,offset=D('0')):
        values=tuple(D(v)+offset for v in (SHORT_EXIT if short else LONG_EXIT))
        context=self.case.args(short=short,bid=fixtures.view(values),flat=flat,proposed=proposed)
        bid=context['bid']
        ask=replace(bid,price_basis=PriceBasis.ASK,bars=tuple(replace(b,price_basis=PriceBasis.ASK,
            open=b.open+D('.0002'),high=b.high+D('.0002'),low=b.low+D('.0002'),close=b.close+D('.0002')) for b in bid.bars))
        eligibility=check_exit_eligibility(**context)
        return context|dict(ask=ask,reference_bar=ask.bars[-1] if short else bid.bars[-1],
            eligibility=eligibility,policy=self.policy,provenance='caller-close-assessment')

    def test_long_sell_uses_bid_close_and_preserves_original_opening_stop(self):
        args=self.args();before=repr(args['portfolio'])
        result=self.api.calculate_exit_assumption(**args)
        self.assertEqual((result.direction,result.entry,result.assessment_stop),
                         (Signal.SELL,D('1.1000'),D('1.1100')))
        self.assertIs(result.reference.reference_bar,args['bid'].bars[-1])
        self.assertIs(result.entry,args['bid'].bars[-1].close)
        self.assertEqual(result.stop_role,StopRole.CLOSE_ASSESSMENT)
        self.assertEqual(result.reference.price_basis,PriceBasis.BID)
        self.assertEqual(args['portfolio'].processed_fills[0].outcome.protective_stop,D('1.09'))
        self.assertEqual(repr(args['portfolio']),before)

    def test_short_buy_uses_ask_close_and_subtracts_distance(self):
        args=self.args(short=True);result=self.api.calculate_exit_assumption(**args)
        self.assertEqual((result.direction,result.entry,result.assessment_stop),
                         (Signal.BUY,D('1.1008'),D('1.0908')))
        self.assertIs(result.reference.reference_bar,args['ask'].bars[-1])
        self.assertEqual(args['portfolio'].processed_fills[0].outcome.protective_stop,D('1.11'))

    def test_flat_or_invalid_position_is_not_assumed_from_eligible_flag(self):
        valid=self.args()
        flat=self.args(flat=True)|{'eligibility':valid['eligibility']}
        with self.assertRaises(ValueError):self.api.calculate_exit_assumption(**flat)
        position=copy(valid['portfolio'].position);object.__setattr__(position,'volume',D('0'))
        book=copy(valid['portfolio']);object.__setattr__(book,'position',position)
        with self.assertRaises(ValueError):self.api.calculate_exit_assumption(**(valid|{'portfolio':book}))

    def test_ineligible_and_mismatched_complete_crossover_or_key_reject(self):
        args=self.args()
        for change in (dict(research=self.args(short=True)['research']),
                       dict(research=replace(args['research'],current_short_sma=D('1.10000'))),
                       dict(key=replace(args['key'],latest_close_at=fixtures.fixtures.at(8))),
                       dict(eligibility=replace(args['eligibility'],decision_at=fixtures.fixtures.at(8)))):
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.api.calculate_exit_assumption(**(args|change))
        stale=self.args(proposed=fixtures.fixtures.at(11))
        self.assertFalse(stale['eligibility'].eligible)
        with self.assertRaises(ValueError):self.api.calculate_exit_assumption(**stale)

    def test_wrong_side_older_or_different_source_reference_rejects(self):
        args=self.args();bar=args['reference_bar']
        for ref in (args['ask'].bars[-1],args['bid'].bars[-2],replace(bar,provenance='different'),
                    replace(bar,high=D('1.2'))):
            with self.subTest(ref=ref),self.assertRaises(ValueError):
                self.api.calculate_exit_assumption(**(args|{'reference_bar':ref}))
        ask=replace(args['ask'],price_basis=PriceBasis.BID,
                    bars=tuple(replace(b,price_basis=PriceBasis.BID) for b in args['ask'].bars))
        with self.assertRaises(ValueError):self.api.calculate_exit_assumption(**(args|{'ask':ask}))

    def test_wrong_side_nonpositive_and_off_grid_stops_are_not_rounded(self):
        for short in (False,True):
            args=self.args(short=short)
            for distance in ('.0001','.0002'):
                with self.subTest(short=short,distance=distance),self.assertRaises(ValueError):
                    self.api.calculate_exit_assumption(**(args|{'policy':replace(self.policy,distance=D(distance))}))
        with self.assertRaises(ValueError):
            self.api.calculate_exit_assumption(**(self.args(short=True)|{'policy':replace(self.policy,distance=D('1.1008'))}))
        with self.assertRaises(ValueError):self.api.calculate_exit_assumption(**self.args(offset=D('.00005')))
        with self.assertRaises(ValueError):replace(self.policy,distance=D('.01005'))
        result=self.api.calculate_exit_assumption(**(self.args(offset=D('.00005'))|
            {'policy':replace(self.policy,grid_origin=D('.00005'))}))
        self.assertEqual((result.entry,result.assessment_stop),(D('1.10005'),D('1.11005')))

    def test_future_stale_and_a68_temporal_evidence_reject_with_equality_allowed(self):
        args=self.args();at=fixtures.fixtures.at;micro=timedelta(microseconds=1)
        self.assertEqual(self.api.calculate_exit_assumption(**self.args(proposed=at(10))).entry,D('1.1000'))
        with self.assertRaises(ValueError):self.api.calculate_exit_assumption(**self.args(proposed=at(10)+micro))
        invalid=copy(args['ask'])
        object.__setattr__(invalid,'bars',invalid.bars[:-1]+(replace(invalid.bars[-1],available_at=at(9)+micro),))
        for change in (dict(ask=invalid),dict(proposed_at=at(9)-micro),dict(ask=replace(args['ask'],bars=args['ask'].bars[:-1]))):
            with self.subTest(change=change),self.assertRaises(ValueError):self.api.calculate_exit_assumption(**(args|change))
        floor=at(8)+timedelta(seconds=30)
        book=self.case.fixture.portfolio(positioned=True,mark_available=floor)
        self.api.calculate_exit_assumption(**(args|{'portfolio':book,'portfolio_observed_at':floor}))
        with self.assertRaises(ValueError):
            self.api.calculate_exit_assumption(**(args|{'portfolio':book,'portfolio_observed_at':floor-micro}))

    def test_exact_immutable_deterministic_outputs_and_hostile_decimal_context(self):
        args=self.args();result=self.api.calculate_exit_assumption(**args)
        with localcontext() as context:
            context.prec=2;context.rounding=ROUND_UP;context.traps[Inexact]=True;before=dict(context.flags)
            again=self.api.calculate_exit_assumption(**args)
            self.assertEqual(again.entry.as_tuple(),D('1.1000').as_tuple())
            self.assertEqual(again.assessment_stop.as_tuple(),D('1.1100').as_tuple())
            self.assertEqual(dict(context.flags),before)
        self.assertEqual(result,again);self.assertEqual(hash(result),hash(again))
        self.assertEqual(result.source_provenance,'synthetic-exit-research')
        self.assertFalse(hasattr(result,'__dict__'));self.assertTrue(result.simulation_only)
        self.assertFalse(result.broker_execution_authorized)
        self.assertEqual(result.reference.reference_available_at,args['research'].decision_at)
        with self.assertRaises(FrozenInstanceError):result.assessment_stop=D('0')
        with self.assertRaises(TypeError):replace(result,assessment_stop=D('1.11005'))
        with self.assertRaises(ValueError):replace(result,broker_execution_authorized=True)

    def test_no_candidate_intent_fill_mutation_native_import_or_io(self):
        args=self.args()
        with patch('aiomql_engine.autonomous_plans.TradeCandidate',side_effect=AssertionError('candidate')), \
             patch('aiomql_engine.simulated_intents.build_simulated_intent',side_effect=AssertionError('intent')), \
             patch('aiomql_engine.simulated_fills.simulate_fill',side_effect=AssertionError('fill')), \
             patch('aiomql_engine.simulated_portfolio.account_portfolio',side_effect=AssertionError('mutation')):
            result=self.api.calculate_exit_assumption(**args)
        for name in ('volume','risk_decision','intent','fill','candidate','pnl'):
            self.assertFalse(hasattr(result,name))
        code=r'''
import importlib.abc,sys
from pathlib import Path
root=Path(sys.argv[1]);sys.path[:0]=[str(root/'src'),str(root/'tests/offline')]
class NoNative(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname.lower().startswith(('metatrader5','aiomql.')):raise AssertionError(fullname)
sys.meta_path.insert(0,NoNative())
from test_exit_stop_pricing import ExitStopPricingTests
case=ExitStopPricingTests();case.setUp();args=case.args()
def audit(event,args):
 if event=='open' or event.startswith(('sqlite3.','socket.','subprocess.','os.system','os.listdir','os.scandir')):raise AssertionError(event)
sys.addaudithook(audit)
assert not case.api.calculate_exit_assumption(**args).broker_execution_authorized
assert not any(n.lower().startswith('metatrader5') for n in sys.modules)
print('EXIT_PRICE_PURE_PASS')
'''
        with tempfile.TemporaryDirectory(prefix='a76-2-owned-') as cwd:
            run=subprocess.run([sys.executable,'-B','-c',code,str(ROOT)],cwd=cwd,text=True,capture_output=True)
            self.assertEqual(run.returncode,0,run.stdout+run.stderr)
            self.assertIn('EXIT_PRICE_PURE_PASS',run.stdout)
            self.assertEqual(list(Path(cwd).iterdir()),[])


if __name__=='__main__':unittest.main()
