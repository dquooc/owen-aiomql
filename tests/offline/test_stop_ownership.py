"""Stop provenance only, over real accepted A64-A66 synthetic ledgers."""
from copy import copy
from dataclasses import FrozenInstanceError, replace
from decimal import Decimal, Inexact, localcontext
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
from aiomql_engine.strategy_signals import Signal
import test_simulated_portfolio as fixtures

D=Decimal
MODULE='aiomql_engine.stop_ownership'


class StopOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec(MODULE),'A77.1a ownership module missing')
        self.api=importlib.import_module(MODULE)
        self.case=fixtures.PortfolioAccountingTests();self.case.setUp()

    def result(self,book,status,reason):
        out=self.api.reconstruct_open_stop(book)
        self.assertEqual(out.status,getattr(self.api.StopOwnershipStatus,status))
        self.assertEqual(out.reason,getattr(self.api.StopOwnershipReason,reason))
        self.assertIs(out.snapshot,book);self.assertIs(out.scope,book.scope)
        self.assertEqual(out.as_of,book.as_of)
        return out

    def test_empty_complete_flat_ledger_has_no_active_stop_or_assumed_quantity(self):
        out=self.result(self.case.account(),'FLAT','COMPLETE_LEDGER_FLAT')
        self.assertIsNone(out.opening);self.assertIsNone(out.protective_stop)
        self.assertIsNone(out.remaining_quantity);self.assertIsNone(out.direction)

    def test_long_recovers_exact_original_buy_stop_and_fill_identity(self):
        opening=self.case.adapt(fixtures.accepted_fill(stop='1.0900'))
        book=self.case.account((opening,))
        out=self.result(book,'OWNED','ORIGINAL_OPEN_BOUND')
        self.assertIs(out.opening,opening);self.assertIs(out.protective_stop,opening.outcome.intent.protective_stop)
        self.assertEqual(out.protective_stop.as_tuple(),D('1.0900').as_tuple())
        self.assertIs(out.remaining_quantity,book.position.volume)
        self.assertEqual(out.direction,Signal.BUY)
        self.assertEqual(out.opening.outcome.fill.execution_at,book.position.opened_at)
        self.assertEqual(out.opening.outcome.fill.evidence_available_at,book.position.entry_evidence_available_at)

    def test_short_recovers_original_sell_stop_without_mark_or_equity_requirement(self):
        opening=self.case.adapt(fixtures.accepted_fill(sell=True))
        book=self.case.account((opening,));self.assertIsNone(book.equity)
        out=self.result(book,'OWNED','ORIGINAL_OPEN_BOUND')
        self.assertEqual((out.direction,out.protective_stop,out.remaining_quantity),(Signal.SELL,D('1.11'),D('.09')))

    def test_partial_close_keeps_open_stop_and_ignores_close_assessment_stop(self):
        close=self.case.close_long(partial=True)
        book=self.case.account((self.case.opening,close))
        out=self.result(book,'OWNED','ORIGINAL_OPEN_BOUND')
        self.assertIs(out.opening,self.case.opening)
        self.assertEqual((out.protective_stop,out.remaining_quantity),(D('1.09'),D('.05')))
        self.assertNotEqual(out.protective_stop,close.outcome.intent.protective_stop)
        self.assertEqual(out.remaining_quantity.as_tuple(),book.position.volume.as_tuple())

    def test_full_close_removes_active_stop(self):
        book=self.case.account((self.case.opening,self.case.close_long()))
        out=self.result(book,'FLAT','COMPLETE_LEDGER_FLAT')
        self.assertIsNone(out.opening);self.assertIsNone(out.protective_stop)
        self.assertIsNone(out.remaining_quantity)

    def test_missing_ambiguous_or_missing_stop_evidence_is_unknown_not_zero(self):
        book=self.case.account((self.case.opening,))
        missing=copy(book);object.__setattr__(missing,'processed_fills',())
        out=self.result(missing,'UNKNOWN','MISSING_OPEN_EVIDENCE')
        self.assertIsNone(out.protective_stop);self.assertIsNone(out.remaining_quantity)
        extra=self.case.adapt(fixtures.accepted_fill(offset=3,label='another-open'))
        ambiguous=copy(book);object.__setattr__(ambiguous,'processed_fills',(self.case.opening,extra))
        self.result(ambiguous,'UNKNOWN','AMBIGUOUS_OPEN_EVIDENCE')
        trade=copy(self.case.opening.outcome.intent.proposal.trade);object.__setattr__(trade,'stop',None)
        proposal=copy(self.case.opening.outcome.intent.proposal);object.__setattr__(proposal,'trade',trade)
        evidence=copy(self.case.opening.outcome.intent.evidence);object.__setattr__(evidence,'trade',trade)
        intent=copy(self.case.opening.outcome.intent);object.__setattr__(intent,'proposal',proposal);object.__setattr__(intent,'evidence',evidence)
        outcome=copy(self.case.opening.outcome);object.__setattr__(outcome,'intent',intent)
        item=copy(self.case.opening);object.__setattr__(item,'outcome',outcome)
        missing_stop=copy(book);object.__setattr__(missing_stop,'processed_fills',(item,))
        self.result(missing_stop,'UNKNOWN','MISSING_PROTECTIVE_STOP')

    def test_contradictory_position_quantities_direction_chronology_or_scope_reject(self):
        book=self.case.account((self.case.opening,))
        for name,value in (('volume',D('.1')),('direction',Signal.SELL),('opened_at',self.case.at(2))):
            bad=copy(book);position=replace(book.position,**{name:value});object.__setattr__(bad,'position',position)
            with self.subTest(name=name),self.assertRaises(ValueError):self.api.reconstruct_open_stop(bad)
        for ledger in ((self.case.opening,self.case.opening),
                       (replace(self.case.opening,account_scope='other-account'),)):
            bad=copy(book);object.__setattr__(bad,'processed_fills',ledger)
            with self.assertRaises(ValueError):self.api.reconstruct_open_stop(bad)
        fill=copy(self.case.opening.outcome.fill);object.__setattr__(fill,'source_provenance',' padded ')
        outcome=copy(self.case.opening.outcome);object.__setattr__(outcome,'fill',fill)
        item=copy(self.case.opening);object.__setattr__(item,'outcome',outcome)
        bad=copy(book);object.__setattr__(bad,'processed_fills',(item,))
        with self.assertRaises(ValueError):self.api.reconstruct_open_stop(bad)

        for field in ('account','instrument'):
            intent=copy(self.case.opening.outcome.intent);evidence=copy(intent.evidence)
            observed=intent.proposed_at+self.case.frame
            object.__setattr__(evidence,field,replace(getattr(evidence,field),observed_at=observed))
            object.__setattr__(intent,'evidence',evidence)
            outcome=copy(self.case.opening.outcome);object.__setattr__(outcome,'intent',intent)
            item=copy(self.case.opening);object.__setattr__(item,'outcome',outcome)
            bad=copy(book);object.__setattr__(bad,'processed_fills',(item,))
            with self.subTest(field=field),self.assertRaises(ValueError):self.api.reconstruct_open_stop(bad)

    def test_reopen_binds_latest_surviving_open_not_first_historical_open(self):
        opening=self.case.adapt(fixtures.accepted_fill(sell=True,offset=6,label='reopened-short'))
        book=self.case.account((self.case.opening,self.case.close_long(),opening),as_of=self.case.at(10))
        out=self.result(book,'OWNED','ORIGINAL_OPEN_BOUND')
        self.assertIs(out.opening,opening);self.assertEqual(out.direction,Signal.SELL)
        self.assertEqual(out.protective_stop,D('1.11'))

    def test_immutable_deterministic_output_preserves_inputs_and_has_no_exposure(self):
        book=self.case.account((self.case.opening,self.case.close_long(partial=True)))
        before=repr(book);out=self.api.reconstruct_open_stop(book)
        with localcontext() as context:
            context.prec=2;context.traps[Inexact]=True
            self.assertEqual(self.api.reconstruct_open_stop(book),out)
        self.assertEqual(hash(out),hash(self.api.reconstruct_open_stop(book)))
        self.assertEqual(repr(book),before);self.assertFalse(hasattr(out,'__dict__'))
        self.assertTrue(out.simulation_only);self.assertFalse(out.broker_execution_authorized)
        for name in ('exposure','existing_risk','risk_decision','pnl','intent','fill'):
            self.assertFalse(hasattr(out,name))
        with self.assertRaises(FrozenInstanceError):out.schema_version=2
        with self.assertRaises(TypeError):replace(out,status=self.api.StopOwnershipStatus.FLAT)
        with self.assertRaises(ValueError):replace(out,broker_execution_authorized=True)
        with self.assertRaises(ValueError):self.api.reconstruct_open_stop({})

    def test_no_risk_evaluation_accounting_replay_or_io_broker_operations(self):
        book=self.case.account((self.case.opening,self.case.close_long(partial=True)))
        with patch('aiomql_engine.risk_evaluation.evaluate_risk',side_effect=AssertionError('A63')), \
             patch('aiomql_engine.simulated_intents.evaluate_risk',side_effect=AssertionError('A64 risk alias')), \
             patch('aiomql_engine.simulated_intents.build_simulated_intent',side_effect=AssertionError('intent')), \
             patch('aiomql_engine.simulated_fills.simulate_fill',side_effect=AssertionError('fill')), \
             patch('aiomql_engine.simulated_portfolio.account_portfolio',side_effect=AssertionError('accounting')), \
             patch('aiomql_engine.simulated_portfolio.PortfolioSnapshot.__post_init__',side_effect=AssertionError('financial replay')):
            self.result(book,'OWNED','ORIGINAL_OPEN_BOUND')
        code=r'''
import importlib.abc,sys
from pathlib import Path
root=Path(sys.argv[1]);sys.path[:0]=[str(root/'src'),str(root/'tests/offline')]
class NoNative(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname.lower().startswith(('metatrader5','aiomql.')):raise AssertionError(fullname)
sys.meta_path.insert(0,NoNative())
from test_stop_ownership import StopOwnershipTests
case=StopOwnershipTests();case.setUp();book=case.case.account((case.case.opening,))
def audit(event,args):
 if event=='open' or event.startswith(('sqlite3.','socket.','subprocess.','os.system','os.listdir','os.scandir')):raise AssertionError(event)
sys.addaudithook(audit)
assert not case.api.reconstruct_open_stop(book).broker_execution_authorized
assert not any(n.lower().startswith('metatrader5') for n in sys.modules)
print('OWNERSHIP_PURE_PASS')
'''
        with tempfile.TemporaryDirectory(prefix='a77-1a-owned-') as cwd:
            run=subprocess.run([sys.executable,'-B','-c',code,str(ROOT)],cwd=cwd,text=True,capture_output=True)
            self.assertEqual(run.returncode,0,run.stdout+run.stderr)
            self.assertIn('OWNERSHIP_PURE_PASS',run.stdout);self.assertEqual(list(Path(cwd).iterdir()),[])


if __name__=='__main__':unittest.main()
