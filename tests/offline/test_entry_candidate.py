"""Small adapter tests over accepted pricing and candidate contracts."""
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
from aiomql_engine.autonomous_plans import DecisionKey, PlanDisposition, PlanReason, StopRole, TradeAction
from aiomql_engine.strategy_signals import SmaCrossoverParameters
import test_entry_stop_pricing as pricing_fixtures

MODULE='aiomql_engine.entry_candidate'
D=Decimal


class EntryCandidateTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec(MODULE),'A75.3 adapter missing')
        self.api=importlib.import_module(MODULE)
        self.fixture=pricing_fixtures.EntryStopPricingTests();self.fixture.setUp()

    def pricing(self,sell=False):
        values=pricing_fixtures.eligibility_fixtures.SELL if sell else None
        return self.fixture.api.calculate_entry_stop(**self.fixture.args(values))

    def arguments(self,pricing=None):
        p=self.pricing() if pricing is None else pricing
        key=DecisionKey(run_scope='synthetic-adapter-run',symbol=p.research.symbol,
            timeframe=p.research.timeframe,research_basis=p.research.price_basis,
            parameters=p.research.parameters,latest_close_at=p.research.decision_at)
        return dict(pricing=p,key=key,portfolio_observed_at=p.portfolio.as_of,
                    portfolio_available_at=p.portfolio.as_of,provenance='caller-entry-candidate')

    def test_buy_preserves_exact_pricing_decision_reference_and_portfolio(self):
        args=self.arguments();p=args['pricing'];result=self.api.build_entry_candidate(**args)
        self.assertEqual((result.disposition,result.reason),(PlanDisposition.CANDIDATE,PlanReason.UNASSESSED_CANDIDATE))
        c=result.candidate
        self.assertEqual((c.action,c.stop_role),(TradeAction.OPEN_LONG,StopRole.OPEN_PROTECTIVE))
        self.assertIs(c.research,p.research);self.assertIs(c.trade.decision,p.research)
        self.assertIs(c.reference,p.reference);self.assertIs(c.trade.entry,p.entry)
        self.assertIs(c.trade.stop,p.protective_stop);self.assertIs(c.portfolio_before,p.portfolio)
        self.assertIs(c.key,args['key']);self.assertEqual(c.proposed_at,p.proposed_at)
        self.assertEqual((c.trade.entry.as_tuple(),c.trade.stop.as_tuple()),
                         (D('1.1011').as_tuple(),D('1.0911').as_tuple()))

    def test_sell_is_only_open_short_not_close_or_reversal(self):
        result=self.api.build_entry_candidate(**self.arguments(self.pricing(sell=True)))
        self.assertEqual(result.candidate.action,TradeAction.OPEN_SHORT)
        self.assertEqual((result.candidate.trade.entry,result.candidate.trade.stop),(D('1.0997'),D('1.1097')))
        self.assertIsNone(result.candidate.desired_close_volume)
        self.assertIsNone(result.candidate.portfolio_before.position)

    def test_mismatched_key_or_complete_research_fails_closed(self):
        args=self.arguments()
        for change in (dict(symbol='OTHER'),dict(latest_close_at=args['pricing'].decision_at-timedelta(minutes=1)),
                       dict(parameters=SmaCrossoverParameters(short_window=2,long_window=5))):
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.api.build_entry_candidate(**(args|{'key':replace(args['key'],**change)}))
        bad=copy(args['pricing'])
        object.__setattr__(bad,'research',replace(bad.research,current_short_sma=D('1.100400')))
        with self.assertRaises(ValueError):self.api.build_entry_candidate(**(args|{'pricing':bad}))

    def test_wrong_reference_or_stop_is_rejected_without_repairing_input(self):
        args=self.arguments()
        alternatives=(('protective_stop',D('1.0811')),('protective_stop',D('1.09110')),
            ('reference',replace(args['pricing'].reference,
                reference_bar=replace(args['pricing'].reference.reference_bar,provenance='another-source'))))
        for name,value in alternatives:
            bad=copy(args['pricing']);object.__setattr__(bad,name,value);before=repr(bad)
            with self.subTest(name=name,value=value),self.assertRaises(ValueError):
                self.api.build_entry_candidate(**(args|{'pricing':bad}))
            self.assertEqual(repr(bad),before)

    def test_wrong_portfolio_and_proposal_context_are_rejected(self):
        args=self.arguments();p=args['pricing']
        other=replace(p.portfolio,scope=replace(p.portfolio.scope,
            instrument=replace(p.portfolio.scope.instrument,symbol='OTHER')))
        for name,value in (('portfolio',other),('proposed_at',p.proposed_at+timedelta(microseconds=1))):
            bad=copy(p);object.__setattr__(bad,name,value)
            with self.subTest(name=name),self.assertRaises(ValueError):
                self.api.build_entry_candidate(**(args|{'pricing':bad}))

    def test_a68_support_floor_and_future_publication_are_preserved(self):
        # A real accepted OPEN/CLOSE ledger is flat again, but its closing horizon
        # remains a support floor; no caller-supplied flat/position stub is used.
        frame=timedelta(minutes=6)
        views=[]
        for v in (self.pricing().bid,self.pricing().ask):
            bars=tuple(replace(b,open_at=b.open_at+frame,close_at=b.close_at+frame,
                               available_at=b.available_at+frame) for b in v.bars)
            views.append(replace(v,bars=bars,as_of=v.as_of+frame))
        context=self.fixture.case.args(tuple(views))
        context['portfolio']=self.fixture.case.fixture.portfolio(closed=True,as_of=context['proposed_at'])
        p=self.fixture.api.calculate_entry_stop(**self.fixture.args(context=context))
        args=self.arguments(p);floor=p.portfolio.processed_fills[-1].outcome.window.end_at
        result=self.api.build_entry_candidate(**(args|{'portfolio_observed_at':floor}))
        self.assertEqual(result.candidate.portfolio_observed_at,floor)
        for change in (dict(portfolio_observed_at=floor-timedelta(microseconds=1)),
                       dict(portfolio_available_at=p.proposed_at+timedelta(microseconds=1)),
                       dict(portfolio_observed_at=p.proposed_at+timedelta(microseconds=1))):
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.api.build_entry_candidate(**(args|change))

    def test_outputs_are_frozen_deterministic_unsized_and_never_risk_approved(self):
        args=self.arguments()
        with patch('aiomql_engine.risk_evaluation.evaluate_risk',side_effect=AssertionError('risk evaluation')), \
             patch('aiomql_engine.simulated_intents.build_simulated_intent',side_effect=AssertionError('intent')), \
             patch('aiomql_engine.simulated_fills.simulate_fill',side_effect=AssertionError('fill')):
            one=self.api.build_entry_candidate(**args);two=self.api.build_entry_candidate(**args)
        self.assertEqual(one,two);self.assertEqual(hash(one),hash(two))
        for model in (one,one.candidate):
            self.assertFalse(model.broker_execution_authorized)
            self.assertTrue(model.simulation_only)
            self.assertFalse(hasattr(model,'__dict__'))
            for name in ('volume','risk_decision','intent','fill','pnl'):
                self.assertFalse(hasattr(model,name))
            with self.assertRaises(FrozenInstanceError):model.schema_version=2
        self.assertIsNone(one.candidate.desired_close_volume)

    def test_wrong_types_flags_and_missing_provenance_fail_closed(self):
        args=self.arguments()
        for change in (dict(pricing={}),dict(key={}),dict(provenance=''),dict(provenance=' padded '),
                       dict(portfolio_observed_at=args['pricing'].proposed_at.replace(tzinfo=None))):
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.api.build_entry_candidate(**(args|change))
        bad=copy(args['pricing']);object.__setattr__(bad,'broker_execution_authorized',True)
        with self.assertRaises(ValueError):self.api.build_entry_candidate(**(args|{'pricing':bad}))

    def test_fresh_child_adapter_has_no_native_or_resource_access(self):
        code=r'''
import importlib.abc,sys
from pathlib import Path
root=Path(sys.argv[1]);sys.path[:0]=[str(root/'src'),str(root/'tests/offline')]
class NoNative(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname.lower().startswith(('metatrader5','aiomql.')):raise AssertionError(fullname)
sys.meta_path.insert(0,NoNative())
from test_entry_candidate import EntryCandidateTests
case=EntryCandidateTests();case.setUp();args=case.arguments()
def audit(event,args):
 if event=='open' or event.startswith(('sqlite3.','socket.','subprocess.','os.system','os.listdir','os.scandir')):raise AssertionError(event)
sys.addaudithook(audit)
assert not case.api.build_entry_candidate(**args).broker_execution_authorized
assert not any(n.lower().startswith('metatrader5') for n in sys.modules)
print('PURE_ADAPTER_PASS')
'''
        with tempfile.TemporaryDirectory(prefix='a75-3-owned-') as cwd:
            run=subprocess.run([sys.executable,'-B','-c',code,str(ROOT)],cwd=cwd,text=True,capture_output=True)
            self.assertEqual(run.returncode,0,run.stdout+run.stderr)
            self.assertIn('PURE_ADAPTER_PASS',run.stdout)
            self.assertEqual(list(Path(cwd).iterdir()),[])


if __name__=='__main__':unittest.main()
