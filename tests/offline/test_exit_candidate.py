"""Small CLOSE_FULL adapter tests using accepted pricing and real simulated ledgers."""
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
from aiomql_engine.autonomous_plans import PlanDisposition, PlanReason, StopRole, TradeAction
from aiomql_engine.exit_eligibility import check_exit_eligibility
from aiomql_engine.strategy_signals import evaluate_sma_crossover
import test_exit_stop_pricing as pricing_fixtures
import test_simulated_portfolio as portfolio_fixtures

D=Decimal
MODULE='aiomql_engine.exit_candidate'


class ExitCandidateTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec(MODULE),'A76.3 adapter missing')
        self.api=importlib.import_module(MODULE)
        self.fixture=pricing_fixtures.ExitStopPricingTests();self.fixture.setUp()

    def pricing(self,short=False):
        return self.fixture.api.calculate_exit_assumption(**self.fixture.args(short=short))

    def args(self,p=None):
        p=self.pricing() if p is None else p
        return dict(pricing=p,key=p.key,provenance='caller-full-close-candidate')

    def test_long_sell_preserves_exact_close_assumptions_and_full_evidence(self):
        args=self.args();p=args['pricing'];before=repr(p)
        out=self.api.build_exit_candidate(**args);c=out.candidate
        self.assertEqual((out.disposition,out.reason),(PlanDisposition.CANDIDATE,PlanReason.UNASSESSED_CANDIDATE))
        self.assertEqual((c.action,c.stop_role),(TradeAction.CLOSE_FULL,StopRole.CLOSE_ASSESSMENT))
        self.assertIs(c.research,p.research);self.assertIs(c.trade.decision,p.research)
        self.assertIs(c.reference,p.reference);self.assertIs(c.trade.entry,p.entry)
        self.assertIs(c.trade.stop,p.assessment_stop);self.assertIs(c.portfolio_before,p.portfolio)
        self.assertIs(c.portfolio_before.processed_fills,p.portfolio.processed_fills)
        self.assertIs(c.key,p.key)
        self.assertEqual((c.proposed_at,c.portfolio_observed_at,c.portfolio_available_at),
                         (p.proposed_at,p.portfolio_observed_at,p.portfolio_available_at))
        self.assertEqual((c.trade.entry,c.trade.stop),(D('1.1000'),D('1.1100')))
        self.assertEqual(repr(p),before)

    def test_short_buy_builds_only_full_close_not_reversal(self):
        p=self.pricing(short=True);c=self.api.build_exit_candidate(**self.args(p)).candidate
        self.assertEqual((c.action,c.trade.entry,c.trade.stop),(TradeAction.CLOSE_FULL,D('1.1008'),D('1.0908')))
        self.assertIs(c.desired_close_volume,p.portfolio.position.volume)
        self.assertEqual(c.desired_close_volume.as_tuple(),D('0.09').as_tuple())

    def test_exact_remaining_quantity_after_partial_historical_close_is_preserved(self):
        data=self.fixture.args();shift=timedelta(minutes=3)
        for name in ('bid','ask'):
            v=data[name];data[name]=replace(v,as_of=v.as_of+shift,bars=tuple(replace(b,
                open_at=b.open_at+shift,close_at=b.close_at+shift,available_at=b.available_at+shift) for b in v.bars))
        research=evaluate_sma_crossover(data['bid'],data['research'].parameters)
        now=data['proposed_at']+shift
        ledger=portfolio_fixtures.PortfolioAccountingTests();ledger.setUp()
        book=ledger.account((ledger.opening,ledger.close_long(partial=True)),as_of=now,
                            mark=ledger.mark('1.1000',observed_at=now))
        data.update(research=research,key=replace(data['key'],latest_close_at=research.decision_at),
            portfolio=book,proposed_at=now,portfolio_observed_at=now,portfolio_available_at=now,
            reference_bar=data['bid'].bars[-1])
        context={k:data[k] for k in ('research','bid','portfolio','key','proposed_at',
                 'portfolio_observed_at','portfolio_available_at','max_signal_age')}
        data['eligibility']=check_exit_eligibility(**context)
        p=self.fixture.api.calculate_exit_assumption(**data)
        c=self.api.build_exit_candidate(**self.args(p)).candidate
        self.assertEqual(c.desired_close_volume,D('.05'))
        self.assertIs(c.desired_close_volume,p.portfolio.position.volume)
        self.assertEqual(c.desired_close_volume.as_tuple(),p.portfolio.position.volume.as_tuple())
        with self.assertRaises(ValueError):replace(c,desired_close_volume=D('.050'))

    def test_mismatched_key_research_or_pricing_evidence_fails_closed(self):
        args=self.args();p=args['pricing']
        for change in (dict(run_scope='different-run'),dict(symbol='OTHER'),
                       dict(latest_close_at=p.decision_at-timedelta(minutes=1))):
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.api.build_exit_candidate(**(args|{'key':replace(p.key,**change)}))
        for name,value in (('assessment_stop',D('1.11000')),
                           ('research',replace(p.research,current_short_sma=D('1.10000'))),
                           ('reference',replace(p.reference,reference_bar=replace(p.reference.reference_bar,provenance='different')))):
            bad=copy(p);object.__setattr__(bad,name,value)
            with self.subTest(name=name),self.assertRaises(ValueError):self.api.build_exit_candidate(**(args|{'pricing':bad}))

    def test_flat_or_same_side_portfolio_cannot_be_closed(self):
        args=self.args();p=args['pricing']
        for book in (self.fixture.case.fixture.portfolio(as_of=p.proposed_at),
                     self.fixture.case.fixture.portfolio(positioned=True,short=True,as_of=p.proposed_at)):
            bad=copy(p);object.__setattr__(bad,'portfolio',book)
            with self.subTest(position=book.position),self.assertRaises(ValueError):
                self.api.build_exit_candidate(**(args|{'pricing':bad}))

    def test_assessment_role_cannot_replace_original_open_stop(self):
        args=self.args();p=args['pricing'];original=p.portfolio.processed_fills[0].outcome.protective_stop
        out=self.api.build_exit_candidate(**args)
        self.assertEqual(original,D('1.09'));self.assertEqual(out.candidate.trade.stop,D('1.1100'))
        self.assertEqual(p.portfolio.processed_fills[0].outcome.protective_stop,original)
        with self.assertRaises(ValueError):replace(out.candidate,stop_role=StopRole.OPEN_PROTECTIVE)
        with self.assertRaises(TypeError):self.api.build_exit_candidate(**args,stop_role=StopRole.OPEN_PROTECTIVE)
        bad=copy(p);object.__setattr__(bad,'assessment_stop',original);before=repr(bad)
        with self.assertRaises(ValueError):self.api.build_exit_candidate(**(args|{'pricing':bad}))
        self.assertEqual(repr(bad),before)

    def test_future_stale_and_a68_observation_contradictions_are_rejected(self):
        args=self.args();p=args['pricing'];floor=max(f.outcome.window.end_at for f in p.portfolio.processed_fills)
        boundary=replace(p,portfolio_observed_at=floor)
        c=self.api.build_exit_candidate(**self.args(boundary)).candidate
        self.assertEqual(c.portfolio_observed_at,floor)
        for name,value in (('portfolio_observed_at',floor-timedelta(microseconds=1)),
                           ('portfolio_available_at',p.proposed_at+timedelta(microseconds=1)),
                           ('portfolio',replace(p.portfolio,as_of=floor)),
                           ('proposed_at',p.proposed_at+timedelta(microseconds=1))):
            bad=copy(p);object.__setattr__(bad,name,value)
            with self.subTest(name=name),self.assertRaises(ValueError):self.api.build_exit_candidate(**(args|{'pricing':bad}))

    def test_frozen_deterministic_unsized_outputs_and_invalid_types(self):
        args=self.args();one=self.api.build_exit_candidate(**args);two=self.api.build_exit_candidate(**args)
        self.assertEqual(one,two);self.assertEqual(hash(one),hash(two))
        for model in (one,one.candidate):
            self.assertTrue(model.simulation_only);self.assertFalse(model.broker_execution_authorized)
            self.assertFalse(hasattr(model,'__dict__'))
            for name in ('volume','risk_decision','intent','fill','pnl'):self.assertFalse(hasattr(model,name))
            with self.assertRaises(FrozenInstanceError):model.schema_version=2
        for change in (dict(pricing={}),dict(key={}),dict(provenance=''),dict(provenance=' padded ')):
            with self.assertRaises(ValueError):self.api.build_exit_candidate(**(args|change))
        bad=copy(args['pricing']);object.__setattr__(bad,'broker_execution_authorized',True)
        with self.assertRaises(ValueError):self.api.build_exit_candidate(**(args|{'pricing':bad}))

    def test_no_intent_fill_mutation_native_import_or_resource_access(self):
        args=self.args()
        with patch('aiomql_engine.simulated_intents.build_simulated_intent',side_effect=AssertionError('intent')), \
             patch('aiomql_engine.simulated_fills.simulate_fill',side_effect=AssertionError('fill')), \
             patch('aiomql_engine.simulated_portfolio.account_portfolio',side_effect=AssertionError('mutation')):
            self.assertEqual(self.api.build_exit_candidate(**args).candidate.action,TradeAction.CLOSE_FULL)
        code=r'''
import importlib.abc,sys
from pathlib import Path
root=Path(sys.argv[1]);sys.path[:0]=[str(root/'src'),str(root/'tests/offline')]
class NoNative(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname.lower().startswith(('metatrader5','aiomql.')):raise AssertionError(fullname)
sys.meta_path.insert(0,NoNative())
from test_exit_candidate import ExitCandidateTests
case=ExitCandidateTests();case.setUp();args=case.args()
def audit(event,args):
 if event=='open' or event.startswith(('sqlite3.','socket.','subprocess.','os.system','os.listdir','os.scandir')):raise AssertionError(event)
sys.addaudithook(audit)
assert not case.api.build_exit_candidate(**args).broker_execution_authorized
assert not any(n.lower().startswith('metatrader5') for n in sys.modules)
print('CLOSE_ADAPTER_PURE_PASS')
'''
        with tempfile.TemporaryDirectory(prefix='a76-3-owned-') as cwd:
            run=subprocess.run([sys.executable,'-B','-c',code,str(ROOT)],cwd=cwd,text=True,capture_output=True)
            self.assertEqual(run.returncode,0,run.stdout+run.stderr)
            self.assertIn('CLOSE_ADAPTER_PURE_PASS',run.stdout)
            self.assertEqual(list(Path(cwd).iterdir()),[])


if __name__=='__main__':unittest.main()
