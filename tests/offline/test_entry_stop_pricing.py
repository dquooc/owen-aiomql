"""Hand-calculated causal close references and exact fixed stops, entirely offline."""
from dataclasses import FrozenInstanceError, fields, replace
from datetime import timedelta, timezone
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
from aiomql_engine.historical_bars import PriceBasis
from aiomql_engine.strategy_signals import Signal
from aiomql_engine.entry_eligibility import check_entry_eligibility
import test_entry_eligibility as eligibility_fixtures

D=Decimal
MODULE='aiomql_engine.entry_stop_pricing'


class EntryStopPricingTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec(MODULE),'A75.2 pricing module missing')
        self.api=importlib.import_module(MODULE)
        self.case=eligibility_fixtures.EntryEligibilityTests();self.case.setUp()
        self.policy=self.api.FixedStopPolicy(distance=D('.0100'),price_tick=D('.0001'),grid_origin=D('0'))

    def args(self,values=None,*,context=None):
        if context is None:
            views=eligibility_fixtures.market(eligibility_fixtures.BUY if values is None else values)
            context=self.case.args(views)
        result=check_entry_eligibility(**context)
        data=dict(context)
        data['eligibility_policy']=data.pop('policy')
        return data|dict(eligibility=result,policy=self.policy,
            bid_reference=data['bid'].bars[-1] if data['bid'].bars else None,
            ask_reference=data['ask'].bars[-1] if data['ask'].bars else None,
            provenance='caller-fixed-stop-assumption')

    def calc(self,**changes):
        return self.api.calculate_entry_stop(**(self.args()|changes))

    def test_buy_uses_exact_ask_close_and_subtracts_distance(self):
        args=self.args();result=self.api.calculate_entry_stop(**args)
        self.assertEqual((result.direction,result.entry,result.protective_stop,result.distance),
                         (Signal.BUY,D('1.1011'),D('1.0911'),D('.0100')))
        self.assertIs(result.entry,args['ask_reference'].close)
        self.assertIs(result.reference.reference_bar,args['ask_reference'])
        self.assertEqual(result.reference_basis,PriceBasis.ASK)
        self.assertEqual(result.source_provenance,'synthetic-visible')
        self.assertEqual((result.reference.reference_close_at,result.reference.reference_available_at),
                         (eligibility_fixtures.at(6),eligibility_fixtures.at(6)))

    def test_sell_uses_exact_bid_close_and_adds_distance(self):
        result=self.api.calculate_entry_stop(**self.args(eligibility_fixtures.SELL))
        self.assertEqual((result.direction,result.entry,result.protective_stop,result.reference_basis),
                         (Signal.SELL,D('1.0997'),D('1.1097'),PriceBasis.BID))

    def test_hold_and_real_ineligible_result_are_rejected(self):
        for args in (self.args(('1.1',)*6),self.args(context=self.case.args(proposed_at=eligibility_fixtures.at(8)))):
            self.assertFalse(args['eligibility'].eligible)
            with self.assertRaises(ValueError):self.api.calculate_entry_stop(**args)

    def test_eligible_flag_does_not_bypass_recomputed_missing_or_stale_context(self):
        args=self.args()
        empty=replace(args['ask'],bars=())
        with self.assertRaises(ValueError):self.api.calculate_entry_stop(**(args|{'ask':empty}))
        stale=replace(args['eligibility_policy'],max_reference_age=timedelta(0))
        later=self.case.args(proposed_at=eligibility_fixtures.at(6)+timedelta(microseconds=1))
        data=self.args(context=later)
        with self.assertRaises(ValueError):self.api.calculate_entry_stop(**(data|{'eligibility_policy':stale}))

    def test_different_complete_decision_or_eligibility_times_reject(self):
        args=self.args()
        different=self.args(eligibility_fixtures.SELL)['research']
        for change in (dict(research=different),
                       dict(research=replace(args['research'],current_short_sma=D('1.100400'))),
                       dict(eligibility=replace(args['eligibility'],proposed_at=args['proposed_at']+timedelta(microseconds=1)))):
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.api.calculate_entry_stop(**(args|change))

    def test_reference_must_match_entire_latest_visible_bar_including_representation(self):
        args=self.args();bar=args['ask_reference']
        for altered in (replace(bar,provenance='different-source'),replace(bar,close=D('1.10110')),
                        replace(bar,high=D('1.2')),replace(bar,price_basis=PriceBasis.BID)):
            with self.subTest(altered=altered),self.assertRaises(ValueError):
                self.api.calculate_entry_stop(**(args|{'ask_reference':altered}))
        with self.assertRaises(ValueError):self.api.calculate_entry_stop(**(args|{'bid_reference':args['ask_reference']}))

    def test_reference_older_than_latest_is_not_a_favorable_fallback(self):
        args=self.args()
        with self.assertRaises(ValueError):
            self.api.calculate_entry_stop(**(args|{'ask_reference':args['ask'].bars[-2]}))

    def test_open_high_low_are_not_used_to_select_entry(self):
        args=self.args();bar=replace(args['ask_reference'],open=D('1.09'),high=D('1.20'),low=D('1.08'))
        ask=replace(args['ask'],bars=args['ask'].bars[:-1]+(bar,))
        result=self.api.calculate_entry_stop(**(args|{'ask':ask,'ask_reference':bar}))
        self.assertEqual(result.entry,D('1.1011'))
        self.assertEqual(result.protective_stop,D('1.0911'))

    def test_policy_distance_tick_origin_types_and_domain_are_strict(self):
        for name,values in (('distance',(D('0'),D('-1'),D('NaN'),D('Infinity'),D('1e-19'),D('1.'+'1'*34),.01,True)),
                            ('price_tick',(D('0'),D('-1'),D('NaN'),D('1e-19'),.0001)),
                            ('grid_origin',(D('-1'),D('.0001'),D('NaN'),D('1e-19'),0,True))):
            for value in values:
                with self.subTest(name=name,value=str(value)),self.assertRaises(ValueError):
                    replace(self.policy,**{name:value})

    def test_nonpositive_buy_stop_is_not_rounded_or_replaced(self):
        for distance in ('1.1011','1.1012'):
            with self.subTest(distance=distance),self.assertRaises(ValueError):
                self.calc(policy=replace(self.policy,distance=D(distance)))

    def test_protective_stop_must_be_strictly_beyond_liquidation_side(self):
        for values in (eligibility_fixtures.BUY,eligibility_fixtures.SELL):
            args=self.args(values)
            for distance in ('.0001','.0002'):
                with self.subTest(values=values,distance=distance),self.assertRaises(ValueError):
                    self.api.calculate_entry_stop(**(args|{'policy':replace(self.policy,distance=D(distance))}))

    def test_distance_is_tick_multiple_without_grid_origin_offset(self):
        with self.assertRaises(ValueError):replace(self.policy,distance=D('.01005'))
        args=self.args()
        for side in ('bid','ask'):
            view=args[side]
            bars=tuple(replace(b,open=b.open+D('.00005'),high=b.high+D('.00005'),
                               low=b.low+D('.00005'),close=b.close+D('.00005')) for b in view.bars)
            args[side]=replace(view,bars=bars)
        context=dict(bid=args['bid'],ask=args['ask'],portfolio=args['portfolio'],policy=args['eligibility_policy'],proposed_at=args['proposed_at'])
        from aiomql_engine.strategy_signals import evaluate_sma_crossover
        context['research']=evaluate_sma_crossover(context['bid'],args['research'].parameters)
        data=self.args(context=context)|{'policy':replace(self.policy,grid_origin=D('.00005'))}
        result=self.api.calculate_entry_stop(**data)
        self.assertEqual((result.entry,result.protective_stop),(D('1.10115'),D('1.09115')))
        self.assertEqual(result.grid_origin,D('.00005'))

    def test_off_grid_entry_and_distance_reject_without_normalization(self):
        args=self.args();bar=replace(args['ask_reference'],open=D('1.10115'),high=D('1.10115'),low=D('1.10115'),close=D('1.10115'))
        ask=replace(args['ask'],bars=args['ask'].bars[:-1]+(bar,))
        with self.assertRaises(ValueError):self.api.calculate_entry_stop(**(args|{'ask':ask,'ask_reference':bar}))
        with self.assertRaises(ValueError):self.calc(policy=replace(self.policy,price_tick=D('.0003')))

    def test_unsupported_entry_representation_and_stop_precision_reject(self):
        for value,policy in ((D('1.1011000000000000000'),self.policy),
                             (D('1e18'),self.api.FixedStopPolicy(distance=D('1e-18'),price_tick=D('1e-18'),grid_origin=D('0')))):
            args=self.args();bar=replace(args['ask_reference'],open=value,high=value,low=value,close=value)
            ask=replace(args['ask'],bars=args['ask'].bars[:-1]+(bar,))
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.api.calculate_entry_stop(**(args|{'ask':ask,'ask_reference':bar,'policy':policy}))

    def test_future_delayed_or_missing_reference_reject(self):
        args=self.args();bar=args['ask_reference']
        for ref in (None,replace(bar,available_at=args['proposed_at']+timedelta(microseconds=1))):
            with self.subTest(ref=ref),self.assertRaises(ValueError):
                self.api.calculate_entry_stop(**(args|{'ask_reference':ref}))
        cutoff=args['proposed_at']+timedelta(seconds=1)
        bid,ask=eligibility_fixtures.market(cutoff=cutoff)
        delayed=replace(ask.bars[-1],available_at=cutoff)
        context=self.case.args((bid,replace(ask,bars=ask.bars[:-1]+(delayed,))))
        with self.assertRaises(ValueError):self.api.calculate_entry_stop(**self.args(context=context))

    def test_exact_time_boundary_and_bounded_later_proposal(self):
        args=self.args();result=self.api.calculate_entry_stop(**args)
        self.assertEqual(result.proposed_at,result.reference.reference_available_at)
        later=self.case.args(proposed_at=args['proposed_at']+timedelta(microseconds=1))
        priced=self.api.calculate_entry_stop(**self.args(context=later))
        self.assertEqual(priced.entry,result.entry)
        self.assertEqual(priced.evaluated_at,result.evaluated_at)
        with self.assertRaises(ValueError):self.calc(proposed_at=args['proposed_at']-timedelta(microseconds=1))

    def test_noncanonical_timestamps_exact_types_and_flags_reject(self):
        args=self.args()
        for change in (dict(proposed_at=args['proposed_at'].replace(tzinfo=None)),
                       dict(proposed_at=args['proposed_at'].astimezone(timezone(timedelta(hours=7)))),
                       dict(eligibility={}),dict(policy={}),dict(bid_reference={}),dict(provenance='')):
            with self.subTest(change=change),self.assertRaises(ValueError):self.api.calculate_entry_stop(**(args|change))
        for change in (dict(schema_version=True),dict(simulation_only=False),dict(broker_execution_authorized=True)):
            with self.assertRaises(ValueError):replace(self.policy,**change)

    def test_hostile_decimal_context_changes_neither_price_nor_caller_flags(self):
        args=self.args();expected=self.api.calculate_entry_stop(**args)
        with localcontext() as context:
            context.prec=2;context.rounding=ROUND_UP;context.traps[Inexact]=True
            before=dict(context.flags)
            actual=self.api.calculate_entry_stop(**args)
            self.assertEqual((actual.entry.as_tuple(),actual.protective_stop.as_tuple()),
                             (expected.entry.as_tuple(),expected.protective_stop.as_tuple()))
            self.assertEqual(dict(context.flags),before)

    def test_output_is_frozen_slotted_deterministic_and_unsized(self):
        result=self.calc()
        self.assertEqual(result,self.calc());self.assertEqual(hash(result),hash(self.calc()))
        self.assertFalse(hasattr(result,'__dict__'))
        for name in ('volume','risk_decision','intent','fill_price','candidate','pnl'):
            self.assertFalse(hasattr(result,name))
        with self.assertRaises(FrozenInstanceError):result.protective_stop=D('1')
        with self.assertRaises(TypeError):replace(result,protective_stop=D('1.09115'))
        with self.assertRaises(ValueError):replace(result,broker_execution_authorized=True)
        with self.assertRaises(TypeError):self.api.EntryStopResult(None)

    def test_pricing_constructs_no_candidate_intent_fill_or_portfolio(self):
        args=self.args()
        with patch('aiomql_engine.autonomous_plans.TradeCandidate',side_effect=AssertionError('candidate')), \
             patch('aiomql_engine.autonomous_plans.PlanDecision',side_effect=AssertionError('decision')), \
             patch('aiomql_engine.simulated_intents.build_simulated_intent',side_effect=AssertionError('intent')), \
             patch('aiomql_engine.simulated_fills.simulate_fill',side_effect=AssertionError('fill')), \
             patch('aiomql_engine.simulated_portfolio.account_portfolio',side_effect=AssertionError('portfolio')):
            self.assertEqual(self.api.calculate_entry_stop(**args).protective_stop,D('1.0911'))

    def test_fresh_child_has_no_native_import_or_resource_side_effect(self):
        script=r'''
import importlib.abc,sys
from pathlib import Path
root=Path(sys.argv[1]);sys.path[:0]=[str(root/'src'),str(root/'tests/offline')]
class NoNative(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname.lower().startswith(('metatrader5','aiomql.')):raise AssertionError(fullname)
sys.meta_path.insert(0,NoNative())
from test_entry_stop_pricing import EntryStopPricingTests
case=EntryStopPricingTests();case.setUp();args=case.args()
def audit(event,args):
 if event=='open' or event.startswith(('socket.','sqlite3.','subprocess.','os.system','os.listdir','os.scandir')):raise AssertionError(event)
sys.addaudithook(audit)
result=case.api.calculate_entry_stop(**args)
assert not result.broker_execution_authorized
assert not any(n.lower().startswith('metatrader5') for n in sys.modules)
print('A75_2_NO_IO_PASS')
'''
        with tempfile.TemporaryDirectory(prefix='a75-2-owned-') as folder:
            result=subprocess.run([sys.executable,'-B','-c',script,str(ROOT)],cwd=folder,text=True,capture_output=True)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn('A75_2_NO_IO_PASS',result.stdout)
            self.assertEqual(list(Path(folder).iterdir()),[])


if __name__=='__main__':unittest.main()
