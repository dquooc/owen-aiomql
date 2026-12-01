"""Eligibility relationships against real A60/A61/A66 values, without trade plans."""
from dataclasses import FrozenInstanceError, fields, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, Inexact, localcontext
import importlib
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'src'))
from aiomql_engine.historical_bars import HistoricalBar, HistoricalView, PriceBasis
from aiomql_engine.strategy_signals import SmaCrossoverParameters, evaluate_sma_crossover
import test_autonomous_plans as plan_fixtures

D = Decimal
FRAME = timedelta(minutes=1)
START = datetime(2026, 1, 1, tzinfo=timezone.utc)
MODULE = 'aiomql_engine.entry_eligibility'
BUY = ('1.1005','1.1004','1.1003','1.1002','1.1001','1.1009')
SELL = ('1.1001','1.1002','1.1003','1.1004','1.1005','1.0997')


def at(minutes):
    return START + minutes*FRAME


def market(values=BUY, *, cutoff=None, offsets=None, frame=FRAME):
    cutoff = at(6) if cutoff is None else cutoff
    views = []
    for basis in (PriceBasis.BID, PriceBasis.ASK):
        bars = []
        for i, raw in enumerate(values):
            p = D(raw) + (D('.0002') if basis is PriceBasis.ASK else D('0'))
            opening = START+(i if offsets is None else offsets[i])*frame
            bars.append(HistoricalBar(symbol='EURUSD', timeframe=frame, price_basis=basis,
                open_at=opening, close_at=opening+frame, available_at=opening+frame,
                open=p, high=p, low=p, close=p, provenance='synthetic-visible'))
        views.append(HistoricalView(symbol='EURUSD', timeframe=frame, price_basis=basis,
                                    as_of=cutoff, bars=tuple(bars)))
    return tuple(views)


class EntryEligibilityTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec(MODULE), 'A75.1 eligibility contract missing')
        self.api = importlib.import_module(MODULE)
        self.fixture = plan_fixtures.AutonomousPlanTests(); self.fixture.setUp()
        self.policy = self.api.EntryEligibilityPolicy(max_signal_age=FRAME,
            max_reference_age=FRAME, max_bar_delay=timedelta(0))

    def args(self, views=None, *, proposed_at=None):
        bid, ask = market() if views is None else views
        proposed = bid.as_of if proposed_at is None else proposed_at
        return dict(bid=bid, ask=ask,
            research=evaluate_sma_crossover(bid, SmaCrossoverParameters(short_window=3,long_window=5)),
            portfolio=self.fixture.portfolio(as_of=proposed), policy=self.policy, proposed_at=proposed)

    def reason(self, expected, arguments):
        result = self.api.check_entry_eligibility(**arguments)
        self.assertEqual(result.reason, getattr(self.api.EntryEligibilityReason, expected))
        self.assertEqual(result.eligible, expected=='ELIGIBLE')
        return result

    def test_buy_and_sell_are_eligible_without_any_trade_fields(self):
        for prices in (BUY,SELL):
            result = self.reason('ELIGIBLE', self.args(market(prices)))
            self.assertTrue(result.simulation_only)
            self.assertFalse(result.broker_execution_authorized)
            for name in ('entry','price','stop','volume','candidate','intent','fill','portfolio'):
                self.assertFalse(hasattr(result,name))

    def test_hold_and_insufficient_history_are_distinct_normal_reasons(self):
        self.reason('HOLD_SIGNAL',self.args(market(('1.1',)*6)))
        self.reason('INSUFFICIENT_HISTORY',self.args(market(BUY[:5])))
        self.reason('INSUFFICIENT_HISTORY',self.args(market(())))

    def test_forged_complete_decision_or_decimal_representation_raises(self):
        args = self.args()
        for change in (dict(visible_bar_count=7),dict(current_short_sma=D('1.100400')),
                       dict(parameters=SmaCrossoverParameters(short_window=2,long_window=5))):
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.api.check_entry_eligibility(**(args|{'research':replace(args['research'],**change)}))

    def test_header_contradictions_raise_even_for_hold(self):
        for prices in (BUY,('1.1',)*6):
            args = self.args(market(prices))
            for side in ('bid','ask'):
                view=args[side]
                other=replace(view,symbol='OTHER',bars=tuple(replace(b,symbol='OTHER') for b in view.bars))
                with self.subTest(side=side),self.assertRaises(ValueError):
                    self.api.check_entry_eligibility(**(args|{side:other}))

    def test_valid_m5_and_unsupported_side_basis_return_precise_reasons(self):
        self.reason('UNSUPPORTED_TIMEFRAME',self.args(market(frame=5*FRAME,cutoff=at(30))))
        args=self.args()
        ask=replace(args['ask'],price_basis=PriceBasis.MID,
                    bars=tuple(replace(b,price_basis=PriceBasis.MID) for b in args['ask'].bars))
        self.reason('UNSUPPORTED_BASIS',args|{'ask':ask})
        with self.assertRaises(ValueError):
            self.api.check_entry_eligibility(**(args|{'research':replace(args['research'],price_basis=PriceBasis.ASK)}))

    def test_portfolio_basis_contradiction_is_not_hidden_by_unsupported_timeframe(self):
        args=self.args(market(frame=5*FRAME,cutoff=at(30)))
        book=args['portfolio']
        other=replace(book,scope=replace(book.scope,
                      instrument=replace(book.scope.instrument,price_basis=PriceBasis.ASK)))
        with self.assertRaises(ValueError):
            self.api.check_entry_eligibility(**(args|{'portfolio':other}))

    def test_missing_and_misaligned_latest_ask_have_distinct_reasons(self):
        args=self.args()
        self.reason('MISSING_REFERENCE',args|{'ask':replace(args['ask'],bars=())})
        self.reason('REFERENCE_CLOSE_MISMATCH',args|{'ask':replace(args['ask'],bars=args['ask'].bars[:-1])})

    def test_delayed_reference_requires_explicit_delay_allowance(self):
        cutoff=at(6)+timedelta(seconds=1)
        bid,ask=market(cutoff=cutoff)
        ask=replace(ask,bars=ask.bars[:-1]+(replace(ask.bars[-1],available_at=cutoff),))
        args=self.args((bid,ask))
        self.reason('DELAYED_BAR',args)
        self.reason('ELIGIBLE',args|{'policy':replace(self.policy,max_bar_delay=timedelta(seconds=1))})

    def test_delayed_recent_bid_bar_is_not_hidden_by_fresh_latest_reference(self):
        bid,ask=market()
        bars=list(bid.bars);bars[3]=replace(bars[3],available_at=bars[3].close_at+timedelta(seconds=1))
        self.reason('DELAYED_BAR',self.args((replace(bid,bars=tuple(bars)),ask)))

    def test_stale_reference_and_signal_bounds_are_inclusive(self):
        args=self.args(proposed_at=at(7))
        self.reason('ELIGIBLE',args)
        self.reason('STALE_SIGNAL',self.args(proposed_at=at(7)+timedelta(microseconds=1)))
        policy=replace(self.policy,max_signal_age=2*FRAME,max_reference_age=timedelta(seconds=30))
        self.reason('STALE_REFERENCE',args|{'policy':policy})
        self.reason('ELIGIBLE',self.args(proposed_at=at(6)+timedelta(seconds=30))|{'policy':policy})

    def test_signal_close_age_is_checked_separately_from_evaluation_age(self):
        args=self.args(market(cutoff=at(7)),proposed_at=at(7)+timedelta(microseconds=1))
        self.reason('STALE_SIGNAL',args)

    def test_gapped_recent_bid_window_is_ineligible_without_interpolation(self):
        args=self.args(market(offsets=(0,1,2,4,5,6),cutoff=at(7)))
        self.reason('GAPPED_HISTORY',args)
        self.assertEqual(len(args['bid'].bars),6)

    def test_configurable_continuity_window_cannot_relax_sma_requirement(self):
        values=(BUY[0],)+BUY
        args=self.args(market(values,offsets=(0,2,3,4,5,6,7),cutoff=at(8)))
        self.reason('ELIGIBLE',args)
        self.reason('GAPPED_HISTORY',args|{'policy':replace(self.policy,continuity_bars=7)})
        self.reason('INSUFFICIENT_CONTIGUOUS_HISTORY',self.args()|{'policy':replace(self.policy,continuity_bars=7)})
        with self.assertRaises(ValueError):
            self.api.check_entry_eligibility(**(self.args()|{'policy':replace(self.policy,continuity_bars=5)}))

    def test_crossed_nonpositive_and_equal_bid_ask_are_explicit(self):
        args=self.args();ask=args['ask'];last=ask.bars[-1]
        for value,reason in ((D('1.1008'),'CROSSED_REFERENCE'),(D('0'),'NONPOSITIVE_REFERENCE'),
                             (D('-1'),'NONPOSITIVE_REFERENCE'),(D('1.1009'),'ELIGIBLE')):
            changed=replace(last,open=value,high=value,low=value,close=value)
            self.reason(reason,args|{'ask':replace(ask,bars=ask.bars[:-1]+(changed,))})

    def test_existing_valued_position_and_unvalued_state_block_entry(self):
        args=self.args(market(cutoff=at(9)))
        self.reason('POSITION_PRESENT',args|{'portfolio':self.fixture.portfolio(positioned=True)})
        book=self.fixture.portfolio(positioned=True,mark_available=at(10))
        self.assertIsNone(book.equity)
        self.reason('UNVALUED_PORTFOLIO',args|{'portfolio':book})

    def test_nonpositive_flat_equity_and_stale_portfolio_block_entry(self):
        args=self.args();book=args['portfolio']
        zero=replace(book,scope=replace(book.scope,initial_balance=D('0')),
                     balance=D('0'),equity=D('0'))
        self.reason('NONPOSITIVE_EQUITY',args|{'portfolio':zero})
        later=self.args(proposed_at=at(6)+timedelta(microseconds=1))
        self.reason('STALE_PORTFOLIO',later|{'portfolio':book})

    def test_future_or_misaligned_cutoffs_raise_instead_of_filtering(self):
        args=self.args()
        for change in (dict(proposed_at=at(6)-timedelta(microseconds=1)),
                       dict(ask=replace(args['ask'],as_of=at(7))),
                       dict(portfolio=replace(args['portfolio'],as_of=at(7)))):
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.api.check_entry_eligibility(**(args|change))
        invalid=replace(args['ask'])
        object.__setattr__(invalid,'bars',invalid.bars[:-1]+(replace(invalid.bars[-1],available_at=at(7)),))
        with self.assertRaises(ValueError):
            self.api.check_entry_eligibility(**(args|{'ask':invalid}))

    def test_canonical_utc_exact_types_and_tampered_nested_models_reject(self):
        args=self.args()
        for name,value in (('proposed_at',at(6).replace(tzinfo=None)),('proposed_at',at(6).astimezone(timezone(timedelta(hours=7)))),
                           ('bid',{}),('ask',[]),('research',{}),('policy',{}),('portfolio',{})):
            with self.subTest(name=name),self.assertRaises(ValueError):
                self.api.check_entry_eligibility(**(args|{name:value}))
        invalid=replace(args['research']);object.__setattr__(invalid,'visible_bar_count',True)
        with self.assertRaises(ValueError):
            self.api.check_entry_eligibility(**(args|{'research':invalid}))

    def test_policy_rejects_negative_ages_bool_windows_and_enabled_execution(self):
        for change in (dict(max_signal_age=-FRAME),dict(max_reference_age=True),dict(max_bar_delay=-FRAME),
                       dict(continuity_bars=True),dict(continuity_bars=0),dict(schema_version=True),
                       dict(simulation_only=False),dict(broker_execution_authorized=True)):
            with self.subTest(change=change),self.assertRaises(ValueError):
                replace(self.policy,**change)

    def test_result_is_immutable_typed_deterministic_and_has_no_mutable_payload(self):
        args=self.args();result=self.reason('ELIGIBLE',args)
        self.assertEqual(result,self.api.check_entry_eligibility(**args))
        self.assertEqual(hash(result),hash(replace(result)))
        self.assertFalse(hasattr(result,'__dict__'))
        for model in (result,self.policy):
            with self.assertRaises(FrozenInstanceError):
                setattr(model,fields(model)[0].name,None)
            with self.assertRaises(TypeError):
                type(model)(None)
        for change in (dict(eligible=1),dict(eligible=False),dict(reason='ELIGIBLE'),
                       dict(schema_version=True),dict(broker_execution_authorized=True)):
            with self.subTest(change=change),self.assertRaises(ValueError):
                replace(result,**change)

    def test_hostile_decimal_context_does_not_change_eligibility(self):
        args=self.args();expected=self.reason('ELIGIBLE',args)
        with localcontext() as context:
            context.prec=2;context.traps[Inexact]=True
            self.assertEqual(self.api.check_entry_eligibility(**args),expected)

    def test_no_candidate_price_stop_volume_or_portfolio_generation(self):
        args=self.args()
        with patch('aiomql_engine.autonomous_plans.TradeCandidate',side_effect=AssertionError('candidate')), \
             patch('aiomql_engine.autonomous_plans.CausalPriceAssumption',side_effect=AssertionError('price')), \
             patch('aiomql_engine.simulated_portfolio.account_portfolio',side_effect=AssertionError('book')):
            self.reason('ELIGIBLE',args)

    def test_fresh_child_blocks_native_io_and_leaks_no_fixture(self):
        script=r'''
import importlib.abc,sys
from pathlib import Path
root=Path(sys.argv[1]);sys.path[:0]=[str(root/'src'),str(root/'tests/offline')]
class NoNative(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname.lower().startswith(('metatrader5','aiomql.')):raise AssertionError(fullname)
sys.meta_path.insert(0,NoNative())
from test_entry_eligibility import EntryEligibilityTests
case=EntryEligibilityTests();case.setUp();args=case.args()
def audit(event,args):
 if event=='open' or event.startswith(('socket.','sqlite3.','subprocess.','os.system','os.listdir','os.scandir')):raise AssertionError(event)
sys.addaudithook(audit)
case.reason('ELIGIBLE',args)
assert not any(n.lower().startswith('metatrader5') for n in sys.modules)
print('A75_1_PURE_NO_IO_PASS')
'''
        with tempfile.TemporaryDirectory(prefix='a75-1-owned-') as folder:
            run=subprocess.run([sys.executable,'-B','-c',script,str(ROOT)],cwd=folder,text=True,capture_output=True)
            self.assertEqual(run.returncode,0,run.stdout+run.stderr)
            self.assertIn('A75_1_PURE_NO_IO_PASS',run.stdout)
            self.assertEqual(list(Path(folder).iterdir()),[])


if __name__=='__main__':
    unittest.main()
