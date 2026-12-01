"""Hand-calculated conservative exposure with real accepted ownership evidence."""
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
from aiomql_engine.historical_bars import PriceBasis
import test_simulated_portfolio as fixtures

D=Decimal
MODULE='aiomql_engine.simulation_exposure'


class SimulationExposureTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec(MODULE),'A77.1b exposure module missing')
        self.api=importlib.import_module(MODULE)
        self.case=fixtures.PortfolioAccountingTests();self.case.setUp()

    def book(self,*,short=False,partial=False,mark='1.1032'):
        opening=self.case.adapt(fixtures.accepted_fill(sell=True)) if short else self.case.opening
        fills=(opening,)+(self.case.close_long(partial=True),) if partial else (opening,)
        price=None if mark is None else self.case.mark(mark,basis=PriceBasis.ASK if short else PriceBasis.BID)
        return self.case.account(fills,mark=price)

    def args(self,book=None):
        book=self.book() if book is None else book
        return dict(snapshot=book,instrument=book.scope.instrument,
            instrument_available_at=book.scope.instrument.observed_at,assessed_at=book.as_of,
            portfolio_observed_at=book.as_of,portfolio_available_at=book.as_of,
            max_mark_age=timedelta(minutes=1),pending_clear=True,provenance='caller-closed-simulation')

    def unknown(self,args,reason):
        result=self.api.derive_exposure(**args)
        self.assertEqual(result.status,self.api.ExposureStatus.UNKNOWN)
        self.assertEqual(result.reason,getattr(self.api.ExposureReason,reason))
        self.assertEqual((result.entry_risk,result.marked_risk,result.existing_risk),(None,None,None))
        return result

    def test_flat_complete_zero_requires_explicit_no_pending_uncertainty(self):
        for book in (self.case.account(),self.case.account((self.case.opening,self.case.close_long()))):
            args=self.args(book);result=self.api.derive_exposure(**args)
            self.assertEqual(result.status,self.api.ExposureStatus.FLAT)
            self.assertEqual((result.entry_risk,result.marked_risk,result.existing_risk),(D('0'),)*3)
            for pending in (False,None):self.unknown(args|{'pending_clear':pending},'PENDING_UNCERTAINTY')

    def test_long_actual_fill_risk_and_conservative_max_are_hand_calculated(self):
        for mark,marked,total in (('1.1032','118.8','118.8'),('1.0992','82.8','100.8'),('1.0800','0','100.8')):
            out=self.api.derive_exposure(**self.args(self.book(mark=mark)))
            self.assertEqual(out.status,self.api.ExposureStatus.DECLARED_MODEL)
            self.assertEqual((out.entry_price,out.protective_stop,out.remaining_quantity),(D('1.1012'),D('1.09'),D('.09')))
            self.assertEqual((out.entry_risk,out.marked_risk,out.existing_risk),(D('100.8'),D(marked),D(total)))

    def test_short_uses_ask_mark_with_correct_sign(self):
        out=self.api.derive_exposure(**self.args(self.book(short=True,mark='1.0968')))
        self.assertEqual((out.entry_price,out.protective_stop,out.mark_price),(D('1.0988'),D('1.11'),D('1.0968')))
        self.assertEqual((out.entry_risk,out.marked_risk,out.existing_risk),(D('100.8'),D('118.8'),D('118.8')))
        wrong=self.book();object.__setattr__(wrong,'mark',replace(wrong.mark,price_basis=PriceBasis.ASK))
        with self.assertRaises(ValueError):self.api.derive_exposure(**self.args(wrong))

    def test_partial_close_keeps_original_stop_and_remaining_quantity(self):
        book=self.book(partial=True,mark='1.1022');before=repr(book)
        out=self.api.derive_exposure(**self.args(book))
        self.assertIs(out.ownership.opening,book.processed_fills[0])
        self.assertIs(out.protective_stop,book.processed_fills[0].outcome.intent.protective_stop)
        self.assertIs(out.remaining_quantity,book.position.volume)
        self.assertEqual((out.entry_risk,out.marked_risk,out.existing_risk),(D('56'),D('61'),D('61')))
        self.assertNotEqual(out.protective_stop,book.processed_fills[1].outcome.intent.protective_stop)
        self.assertEqual(repr(book),before)

    def test_missing_mark_or_ownership_is_unknown_never_zero(self):
        self.unknown(self.args(self.book(mark=None)),'MISSING_MARK')
        book=self.book();object.__setattr__(book,'processed_fills',())
        self.unknown(self.args(book),'OWNERSHIP_UNKNOWN')
        args=self.args();later=args['assessed_at']+timedelta(microseconds=1)
        self.unknown(args|{'assessed_at':later},'STALE_STATE')

    def test_currency_factor_units_or_missing_conversion_fail_closed(self):
        args=self.args();metadata=args['instrument']
        for change in (dict(conversion_currency='EUR'),dict(symbol='OTHER'),
                       dict(loss_per_price_unit_per_volume=D('200000')),dict(conversion_to_account=D('1.2'))):
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.api.derive_exposure(**(args|{'instrument':replace(metadata,**change)}))
        for name in ('loss_per_price_unit_per_volume','conversion_to_account'):
            self.unknown(args|{'instrument':replace(metadata,**{name:None})},'MISSING_CONVERSION')
        book=copy(args['snapshot']);object.__setattr__(book,'scope',replace(book.scope,volume_units='different-unit'))
        with self.assertRaises(ValueError):self.api.derive_exposure(**(args|{'snapshot':book}))

    def test_explicit_cross_currency_conversion_is_applied_exactly(self):
        opening=self.case.adapt(fixtures.accepted_fill(metadata={'loss_currency':'EUR','conversion_to_account':D('1.2')}))
        scope=replace(self.case.scope,instrument=replace(opening.outcome.intent.evidence.instrument,
                      valid_until=self.case.scope.instrument.valid_until))
        book=self.case.account((opening,),scope=scope,mark=self.case.mark('1.1032'))
        out=self.api.derive_exposure(**self.args(book))
        self.assertEqual((out.factor,out.conversion,out.remaining_quantity),(D('100000'),D('1.2'),D('.07')))
        self.assertEqual((out.entry_risk,out.marked_risk,out.existing_risk),(D('94.08'),D('110.88'),D('110.88')))
        self.assertEqual((out.account_currency,out.volume_units),('USD',scope.volume_units))

    def test_future_stale_and_exact_age_boundary_mark_metadata(self):
        book=self.book();now=book.as_of;micro=timedelta(microseconds=1)
        for stamp,valid in ((now-timedelta(minutes=1),True),(now-timedelta(minutes=1)-micro,False)):
            mark=replace(book.mark,observed_at=stamp,available_at=stamp)
            aged=replace(book,mark=mark)
            if valid:self.assertEqual(self.api.derive_exposure(**self.args(aged)).existing_risk,D('118.8'))
            else:self.unknown(self.args(aged),'STALE_MARK')
        future=copy(book);object.__setattr__(future,'mark',replace(book.mark,available_at=now+micro))
        with self.assertRaises(ValueError):self.api.derive_exposure(**self.args(future))
        args=self.args(book)
        with self.assertRaises(ValueError):self.api.derive_exposure(**(args|{'instrument_available_at':now+micro}))
        self.unknown(args|{'instrument':replace(args['instrument'],valid_until=now-micro)},'STALE_INSTRUMENT')

    def test_a68_support_floor_and_initial_flat_exception_are_preserved(self):
        book=self.book();now=book.as_of;floor=now-timedelta(seconds=30)
        mark=replace(book.mark,observed_at=now-timedelta(minutes=1),available_at=floor)
        book=replace(book,mark=mark);args=self.args(book)
        out=self.api.derive_exposure(**(args|{'portfolio_observed_at':floor}))
        self.assertEqual(out.support_at,floor)
        with self.assertRaises(ValueError):self.api.derive_exposure(**(args|{'portfolio_observed_at':floor-timedelta(microseconds=1)}))
        closed=self.case.account((self.case.opening,self.case.close_long()))
        close_floor=closed.processed_fills[-1].outcome.window.end_at
        with self.assertRaises(ValueError):self.api.derive_exposure(**(self.args(closed)|{'portfolio_observed_at':close_floor-timedelta(microseconds=1)}))
        flat=self.case.account();args=self.args(flat)
        out=self.api.derive_exposure(**(args|{'portfolio_observed_at':flat.scope.initial_at-timedelta(minutes=1),
                                             'portfolio_available_at':flat.scope.initial_at}))
        self.assertEqual(out.existing_risk,D('0'))

    def test_exact_immutable_no_approval_no_risk_replay_or_io(self):
        args=self.args(self.book(partial=True,mark='1.1022'))
        with patch('aiomql_engine.risk_evaluation.evaluate_risk',side_effect=AssertionError('A63')), \
             patch('aiomql_engine.simulated_intents.evaluate_risk',side_effect=AssertionError('A64 risk alias')), \
             patch('aiomql_engine.simulated_intents.build_simulated_intent',side_effect=AssertionError('intent')), \
             patch('aiomql_engine.simulated_portfolio.PortfolioSnapshot.__post_init__',side_effect=AssertionError('financial replay')):
            out=self.api.derive_exposure(**args)
        with localcontext() as context:
            context.prec=2;context.rounding=ROUND_UP;context.traps[Inexact]=True;before=dict(context.flags)
            again=self.api.derive_exposure(**args)
            self.assertEqual(again,out);self.assertEqual(dict(context.flags),before)
        self.assertEqual(hash(out),hash(again));self.assertFalse(hasattr(out,'__dict__'))
        self.assertFalse(out.broker_execution_authorized);self.assertFalse(out.post_fill_risk_validated)
        with self.assertRaises(FrozenInstanceError):out.existing_risk=D('0')
        with self.assertRaises(TypeError):replace(out,existing_risk=D('0'))
        with self.assertRaises(ValueError):replace(out,broker_execution_authorized=True)
        code=r'''
import importlib.abc,sys
from pathlib import Path
root=Path(sys.argv[1]);sys.path[:0]=[str(root/'src'),str(root/'tests/offline')]
class NoNative(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname.lower().startswith(('metatrader5','aiomql.')):raise AssertionError(fullname)
sys.meta_path.insert(0,NoNative())
from test_simulation_exposure import SimulationExposureTests
case=SimulationExposureTests();case.setUp();args=case.args()
def audit(event,args):
 if event=='open' or event.startswith(('sqlite3.','socket.','subprocess.','os.system','os.listdir','os.scandir')):raise AssertionError(event)
sys.addaudithook(audit)
assert not case.api.derive_exposure(**args).broker_execution_authorized
assert not any(n.lower().startswith('metatrader5') for n in sys.modules)
print('EXPOSURE_PURE_PASS')
'''
        with tempfile.TemporaryDirectory(prefix='a77-1b-owned-') as cwd:
            run=subprocess.run([sys.executable,'-B','-c',code,str(ROOT)],cwd=cwd,text=True,capture_output=True)
            self.assertEqual(run.returncode,0,run.stdout+run.stderr)
            self.assertIn('EXPOSURE_PURE_PASS',run.stdout);self.assertEqual(list(Path(cwd).iterdir()),[])


if __name__=='__main__':unittest.main()
