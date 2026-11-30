"""Pure ledger arithmetic with real accepted A65 fills and independent goldens."""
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
from aiomql_engine.risk_evaluation import LossModel
from aiomql_engine.strategy_signals import Signal
from aiomql_engine.simulated_fills import (
    FillWindow, FillCostPolicy, ExecutionPriceModel, CommissionConvention, simulate_fill,
)
import test_simulated_intents as intent_fixtures
from test_risk_evaluation import research_decision

MODULE="aiomql_engine.simulated_portfolio"
D=Decimal


def accepted_fill(*,sell=False,offset=0,entry="1.10",stop=None,source=None,budget="90",fee="1.25",
                  metadata=None,proposed_at=None,open_at=None,label="synthetic-fill"):
    case=intent_fixtures.SimulatedIntentTests()
    case.setUp()
    frame=timedelta(minutes=1)
    proposed=case.now+offset*frame if proposed_at is None else proposed_at
    opening=proposed+frame if open_at is None else open_at
    signal=research_decision((5,6,7,8,9,1)) if sell else research_decision()
    trade=replace(case.trade,decision=signal,entry=D(entry),stop=D(stop if stop is not None else ("1.11" if sell else "1.09")))
    account=replace(case.account,available_risk_budget=D(budget),existing_risk=D("0"),pending_risk=D("0"),
                    observed_at=proposed,valid_until=proposed+timedelta(days=1))
    instrument=replace(case.instrument,observed_at=proposed,valid_until=proposed+timedelta(days=1),**(metadata or {}))
    policy=replace(case.policy,max_signal_age=timedelta(days=1))
    evidence=case.make_evidence(trade=trade,account=account,instrument=instrument,policy=policy,
                               proposed_at=proposed,price_assumptions_at=proposed,proposal_provenance=label)
    proposal=case.make_proposal(trade=trade,volume=evidence.risk_decision.simulation_volume,proposed_at=proposed)
    intent=case.build(signal=signal,risk=evidence.risk_decision,proposal=proposal,evidence=evidence).intent
    price=D(source if source is not None else ("1.0990" if sell else "1.1010"))
    basis=PriceBasis.BID if sell else PriceBasis.ASK
    bar=HistoricalBar(symbol="EURUSD",timeframe=frame,price_basis=basis,open_at=opening,close_at=opening+frame,
        available_at=opening+frame,open=price,high=price,low=price,close=price,provenance=label)
    series=HistoricalSeries(symbol="EURUSD",timeframe=frame,price_basis=basis,bars=(bar,))
    costs=FillCostPolicy(symbol="EURUSD",price_model=ExecutionPriceModel.EXECUTION_SIDE,spread=None,
        adverse_slippage=D(".0002"),commission=D(fee),commission_currency="USD",
        commission_convention=CommissionConvention.PER_FILL,commission_volume_units=None)
    outcome=simulate_fill(intent,series,window=FillWindow(start_at=proposed,end_at=opening+frame),costs=costs)
    if outcome.fill is None:
        raise AssertionError("Invalid synthetic accounting fixture: "+str(outcome.reason))
    return outcome


class PortfolioAccountingTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec(MODULE),"A66 portfolio module missing")
        self.api=importlib.import_module(MODULE)
        self.now=datetime(2026,1,1,0,6,tzinfo=timezone.utc)
        self.frame=timedelta(minutes=1)
        self.opening=self.adapt(accepted_fill())
        self.scope=self.api.PortfolioScope(account_scope="synthetic-account",account_currency="USD",
            initial_balance=D("10000"),initial_at=self.now,initially_flat=True,history_complete_through=self.at(60),
            instrument=replace(self.opening.outcome.intent.evidence.instrument,valid_until=self.at(100)),
            volume_units="synthetic-contract-unit",provenance="caller-complete-synthetic-ledger")

    def at(self,minute):
        return self.now+minute*self.frame

    def adapt(self,outcome,*,close=False,account_scope="synthetic-account"):
        return self.api.AccountingFill(outcome=outcome,action=self.api.AccountingAction.CLOSE if close else self.api.AccountingAction.OPEN,
                                       account_scope=account_scope)

    def close_long(self,*,partial=False,loss=False,offset=3):
        return self.adapt(accepted_fill(sell=True,offset=offset,entry="1.1000" if loss else "1.1040",
            stop="1.1100" if loss else "1.1140",source="1.0994" if loss else "1.1034",
            budget="40" if partial else "90",fee=".75" if partial else "1.25",label="explicit-long-close"),close=True)

    def mark(self,price="1.1032",*,basis=PriceBasis.BID,observed_at=None,available_at=None,symbol="EURUSD"):
        observed=self.at(6) if observed_at is None else observed_at
        return self.api.ValuationMark(symbol=symbol,price_basis=basis,price=D(price),observed_at=observed,
            available_at=observed if available_at is None else available_at,provenance="caller-liquidation-mark")

    def account(self,fills=(),*,scope=None,as_of=None,mark=None):
        return self.api.account_portfolio(self.scope if scope is None else scope,fills,
            as_of=self.at(6) if as_of is None else as_of,mark=mark)

    def test_flat_account_has_exact_balance_equity_and_no_invented_position(self):
        result=self.account()
        self.assertEqual((result.balance,result.realized_gross_pnl,result.charged_fees,result.realized_net_pnl,
                          result.unrealized_pnl,result.equity), (D("10000"),D("0"),D("0"),D("0"),D("0"),D("10000")))
        self.assertIsNone(result.position)
        self.assertIsNone(result.mark)
        self.assertEqual((result.valuation_status,result.valuation_reason,result.processed_fill_count), ("FLAT","NO_OPEN_POSITION",0))

    def test_open_long_charges_commission_once_without_full_notional_debit(self):
        result=self.account((self.opening,))
        self.assertEqual((result.balance,result.realized_gross_pnl,result.charged_fees,result.realized_net_pnl),
                         (D("9998.75"),D("0"),D("1.25"),D("-1.25")))
        self.assertEqual((result.position.direction,result.position.volume,result.position.entry_price),
                         (Signal.BUY,D(".09"),D("1.1012")))
        self.assertEqual(result.processed_fill_count,1)
        self.assertIsNone(result.unrealized_pnl)
        self.assertIsNone(result.equity)

    def test_open_short_uses_bid_fill_without_inventing_cash_proceeds(self):
        opening=self.adapt(accepted_fill(sell=True))
        result=self.account((opening,))
        self.assertEqual((result.balance,result.position.direction,result.position.volume,result.position.entry_price),
                         (D("9998.75"),Signal.SELL,D(".09"),D("1.0988")))

    def test_full_long_gain_gross_net_balance_and_equity(self):
        result=self.account((self.opening,self.close_long()))
        self.assertEqual((result.realized_gross_pnl,result.charged_fees,result.realized_net_pnl,result.balance,result.equity),
                         (D("18"),D("2.50"),D("15.50"),D("10015.50"),D("10015.50")))
        self.assertIsNone(result.position)
        self.assertEqual(result.processed_fill_count,2)

    def test_full_long_loss(self):
        result=self.account((self.opening,self.close_long(loss=True)))
        self.assertEqual((result.realized_gross_pnl,result.realized_net_pnl,result.balance),
                         (D("-18"),D("-20.50"),D("9979.50")))

    def test_full_short_gain_and_loss_have_correct_signs(self):
        opening=self.adapt(accepted_fill(sell=True))
        for loss,source,entry,stop,gross,balance in (
                (False,"1.0966","1.0960","1.0860","18","10015.50"),
                (True,"1.1006","1.1000","1.0900","-18","9979.50")):
            closing=self.adapt(accepted_fill(offset=3,entry=entry,stop=stop,source=source,label="short-close"),close=True)
            with self.subTest(loss=loss):
                result=self.account((opening,closing))
                self.assertEqual((result.realized_gross_pnl,result.balance),(D(gross),D(balance)))
                self.assertIsNone(result.position)

    def test_partial_long_close_preserves_entry_basis_and_values_remaining_quantity(self):
        result=self.account((self.opening,self.close_long(partial=True)),mark=self.mark("1.1022"))
        self.assertEqual((result.realized_gross_pnl,result.charged_fees,result.balance,result.unrealized_pnl,result.equity),
                         (D("8"),D("2.00"),D("10006"),D("5"),D("10011")))
        self.assertEqual((result.position.volume,result.position.entry_price),(D(".05"),D("1.1012")))

    def test_partial_short_close_preserves_entry_basis(self):
        opening=self.adapt(accepted_fill(sell=True))
        closing=self.adapt(accepted_fill(offset=3,entry="1.0960",stop="1.0860",source="1.0966",budget="40",fee=".75"),close=True)
        result=self.account((opening,closing),mark=self.mark("1.0978",basis=PriceBasis.ASK))
        self.assertEqual((result.realized_gross_pnl,result.balance,result.unrealized_pnl,result.equity),
                         (D("8"),D("10006"),D("5"),D("10011")))
        self.assertEqual((result.position.direction,result.position.volume,result.position.entry_price),
                         (Signal.SELL,D(".05"),D("1.0988")))

    def test_partial_then_exact_remainder_close_returns_flat_without_rounding_residue(self):
        final=self.adapt(accepted_fill(sell=True,offset=6,entry="1.1050",stop="1.1150",source="1.1044",budget="50",fee=".50"),close=True)
        result=self.account((self.opening,self.close_long(partial=True),final),as_of=self.at(9))
        self.assertEqual((result.realized_gross_pnl,result.charged_fees,result.balance), (D("23"),D("2.50"),D("10020.50")))
        self.assertIsNone(result.position)
        self.assertEqual(result.unrealized_pnl,D("0"))

    def test_overclose_and_reversal_are_rejected_instead_of_splitting_fill(self):
        too_large=self.adapt(accepted_fill(sell=True,offset=3,entry="1.1040",stop="1.1140",source="1.1034",budget="100"),close=True)
        with self.assertRaises(ValueError):
            self.account((self.opening,too_large))
        with self.assertRaises(ValueError):
            self.account((self.opening,replace(too_large,action=self.api.AccountingAction.OPEN)))

    def test_scale_in_and_simultaneous_hedging_are_unsupported(self):
        for sell in (False,True):
            additional=self.adapt(accepted_fill(sell=sell,offset=3))
            with self.subTest(sell=sell),self.assertRaises(ValueError):
                self.account((self.opening,additional))

    def test_close_requires_an_existing_position_and_opposite_direction(self):
        with self.assertRaises(ValueError):
            self.account((replace(self.opening,action=self.api.AccountingAction.CLOSE),))
        same_side=self.adapt(accepted_fill(offset=3),close=True)
        with self.assertRaises(ValueError):
            self.account((self.opening,same_side))

    def test_new_position_after_full_close_is_explicit_and_supported(self):
        reopening=self.adapt(accepted_fill(sell=True,offset=6,label="explicit-new-short"))
        result=self.account((self.opening,self.close_long(),reopening),as_of=self.at(9))
        self.assertEqual((result.realized_gross_pnl,result.charged_fees,result.balance), (D("18"),D("3.75"),D("10014.25")))
        self.assertEqual(result.position.direction,Signal.SELL)

    def test_long_mark_uses_bid_and_short_mark_uses_ask(self):
        long=self.account((self.opening,),mark=self.mark())
        short=self.account((self.adapt(accepted_fill(sell=True)),),mark=self.mark("1.0968",basis=PriceBasis.ASK))
        for result in (long,short):
            self.assertEqual((result.unrealized_pnl,result.equity),(D("18"),D("10016.75")))
            self.assertEqual(result.valuation_status,"VALUED")
        self.assertEqual((long.valuation_basis,short.valuation_basis),(PriceBasis.BID,PriceBasis.ASK))
        self.assertEqual(long.valuation_at,self.at(6))

    def test_negative_unrealized_pnl_is_not_clamped(self):
        result=self.account((self.opening,),mark=self.mark("1.1002"))
        self.assertEqual((result.unrealized_pnl,result.equity),(D("-9"),D("9989.75")))

    def test_missing_mark_is_explicitly_unvalued_not_zero(self):
        result=self.account((self.opening,))
        self.assertEqual((result.valuation_status,result.valuation_reason),("UNVALUED","MISSING_MARK"))
        self.assertIsNone(result.unrealized_pnl)
        self.assertIsNone(result.equity)
        self.assertIsNone(result.mark)

    def test_wrong_liquidation_side_does_not_choose_a_favorable_mark(self):
        for basis in (PriceBasis.ASK,PriceBasis.MID,PriceBasis.LAST):
            result=self.account((self.opening,),mark=self.mark("9",basis=basis))
            self.assertEqual((result.valuation_status,result.valuation_reason),("UNVALUED","WRONG_BASIS"))
            self.assertIsNone(result.equity)
            self.assertIsNone(result.mark)

    def test_future_or_unavailable_marks_do_not_leak_prices_into_snapshot(self):
        first=self.account((self.opening,),mark=self.mark("9",observed_at=self.at(7)))
        second=self.account((self.opening,),mark=self.mark("999",observed_at=self.at(7)))
        self.assertEqual(first,second)
        self.assertEqual(first.valuation_reason,"UNAVAILABLE_MARK")
        delayed=self.account((self.opening,),mark=self.mark(available_at=self.at(7)))
        self.assertEqual(delayed.valuation_reason,"UNAVAILABLE_MARK")
        self.assertIsNone(delayed.unrealized_pnl)

    def test_mark_must_not_predate_latest_processed_fill(self):
        result=self.account((self.opening,self.close_long(partial=True)),mark=self.mark(observed_at=self.at(3)))
        self.assertEqual((result.valuation_status,result.valuation_reason),("UNVALUED","MARK_BEFORE_LATEST_FILL"))
        self.assertIsNone(result.equity)

    def test_older_explicit_mark_with_later_known_availability_is_retrospective(self):
        mark=self.mark(observed_at=self.at(5),available_at=self.at(6))
        result=self.account((self.opening,),mark=mark)
        self.assertEqual((result.valuation_at,result.mark.available_at),(self.at(5),self.at(6)))
        self.assertEqual(result.unrealized_pnl,D("18"))

    def test_missing_or_unsupported_conversion_is_rejected(self):
        for changes in (dict(loss_per_price_unit_per_volume=None),dict(conversion_to_account=None),
                        dict(loss_model=LossModel.INVERSE_PRICE),dict(conversion_to_account=D("2"))):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                replace(self.scope,instrument=replace(self.scope.instrument,**changes))

    def test_explicit_foreign_linear_conversion_golden(self):
        outcome=accepted_fill(metadata=dict(loss_currency="EUR",conversion_to_account=D("1.2")))
        opening=self.adapt(outcome)
        scope=replace(self.scope,instrument=replace(outcome.intent.evidence.instrument,valid_until=self.at(100)))
        result=self.account((opening,),scope=scope,mark=self.mark())
        self.assertEqual((result.position.volume,result.unrealized_pnl,result.balance,result.equity),
                         (D(".07"),D("16.8"),D("9998.75"),D("10015.55")))

    def test_account_scope_currency_units_or_instrument_assumptions_cannot_be_mixed(self):
        bad_scope=replace(self.scope,account_currency="EUR",instrument=replace(self.scope.instrument,
                          loss_currency="EUR",conversion_currency="EUR"))
        for scope,fills in ((bad_scope,(self.opening,)),
                            (replace(self.scope,volume_units="other-unit"),(self.opening,)),
                            (replace(self.scope,instrument=replace(self.scope.instrument,loss_per_price_unit_per_volume=D("200000"))),(self.opening,)),
                            (self.scope,(replace(self.opening,account_scope="different-account"),))):
            with self.subTest(scope=scope),self.assertRaises(ValueError):
                self.account(fills,scope=scope)
        with self.assertRaises(ValueError):
            self.account((self.opening,),mark=self.mark(symbol="GBPUSD"))

    def test_conversion_validity_must_cover_accounting_cutoff(self):
        scope=replace(self.scope,instrument=replace(self.scope.instrument,valid_until=self.at(4)))
        with self.assertRaises(ValueError):
            self.account((self.opening,),scope=scope)

    def test_initial_flat_state_and_complete_history_are_required_assertions(self):
        for value in (False,1,None):
            with self.subTest(value=value),self.assertRaises(ValueError):
                replace(self.scope,initially_flat=value)
        with self.assertRaises(ValueError):
            self.account(scope=replace(self.scope,history_complete_through=self.at(4)))
        with self.assertRaises(ValueError):
            self.account((self.opening,),scope=replace(self.scope,initial_at=self.at(1)))

    def test_known_past_execution_with_unavailable_evidence_cannot_be_inferred_flat(self):
        with self.assertRaises(ValueError):
            self.account((self.opening,),as_of=self.at(1))
        extended=replace(self.opening.outcome,window=replace(self.opening.outcome.window,end_at=self.at(4)))
        with self.assertRaises(ValueError):
            self.account((self.adapt(extended),),as_of=self.at(3))

    def test_duplicate_fill_and_reused_intent_are_rejected(self):
        with self.assertRaises(ValueError):
            self.account((self.opening,self.opening))
        outcome=self.opening.outcome
        bar=HistoricalBar(symbol="EURUSD",timeframe=self.frame,price_basis=PriceBasis.ASK,
            open_at=self.at(7),close_at=self.at(8),available_at=self.at(8),
            open=D("1.1010"),high=D("1.1010"),low=D("1.1010"),close=D("1.1010"),provenance="retimed-same-intent")
        series=HistoricalSeries(symbol="EURUSD",timeframe=self.frame,price_basis=PriceBasis.ASK,bars=(bar,))
        reused=simulate_fill(outcome.intent,series,window=replace(outcome.window,end_at=self.at(8)),costs=outcome.costs)
        with self.assertRaises(ValueError):
            self.account((self.opening,self.close_long(),self.adapt(reused)),as_of=self.at(9))

    def test_equal_execution_time_is_ambiguous_even_with_different_proposals(self):
        closing=accepted_fill(sell=True,entry="1.1040",stop="1.1140",source="1.1034",
            proposed_at=self.now+timedelta(seconds=30),open_at=self.at(1),label="same-time-close")
        with self.assertRaises(ValueError):
            self.account((self.opening,self.adapt(closing,close=True)))

    def test_chronological_order_is_never_silently_sorted(self):
        with self.assertRaises(ValueError):
            self.account((self.close_long(),self.opening))

    def test_no_fill_cannot_become_an_accounting_transaction(self):
        source=HistoricalSeries(symbol="EURUSD",timeframe=self.frame,price_basis=PriceBasis.ASK,bars=())
        outcome=simulate_fill(self.opening.outcome.intent,source,window=self.opening.outcome.window,costs=self.opening.outcome.costs)
        with self.assertRaises(ValueError):
            self.adapt(outcome)

    def test_invalid_fill_price_or_quantity_rejects_before_accounting(self):
        for field,value in (("volume",D("0")),("volume",D("-1")),("volume",D("NaN"))):
            outcome=accepted_fill()
            object.__setattr__(outcome.intent.proposal,field,value)
            with self.subTest(field=field,value=value),self.assertRaises(ValueError):
                self.adapt(outcome)
        outcome=accepted_fill()
        object.__setattr__(outcome.fill,"fill_price",D("Infinity"))
        with self.assertRaises(ValueError):
            self.adapt(outcome)

    def test_exact_numeric_types_and_nonfinite_initial_balance_or_marks_reject(self):
        for value in (True,1,1.0,"1",D("-1"),D("NaN"),D("Infinity")):
            with self.subTest(value=value),self.assertRaises(ValueError):
                replace(self.scope,initial_balance=value)
            with self.subTest(mark=value),self.assertRaises(ValueError):
                replace(self.mark(),price=value)
        with self.assertRaises(ValueError):
            replace(self.mark(),price=D("0"))

    def test_large_and_small_decimal_boundaries_have_exact_cash_and_unrealized_values(self):
        scope=replace(self.scope,initial_balance=D("1E+18"))
        result=self.account((self.opening,),scope=scope,mark=self.mark("1.101200000000000001"))
        self.assertEqual((result.balance,result.unrealized_pnl,result.equity),
                         (D("999999999999999998.75"),D("0.000000000000009"),D("999999999999999998.750000000000009")))
        for value in (D("1E+19"),D("1E-19"),D("1"*35)):
            with self.subTest(value=value),self.assertRaises(ValueError):
                replace(self.scope,initial_balance=value)
        with self.assertRaises(ValueError):
            self.account((self.opening,),mark=self.mark("1E+1000"))

    def test_context_independence_and_repeatability_without_input_mutation(self):
        fills=(self.opening,self.close_long(partial=True))
        mark=self.mark("1.1022")
        before=asdict(self.scope),tuple(map(asdict,fills)),asdict(mark)
        expected=self.account(fills,mark=mark)
        with localcontext() as context:
            context.prec=2
            context.rounding=ROUND_UP
            context.traps[Inexact]=True
            self.assertEqual(self.account(fills,mark=mark),expected)
        self.assertEqual(self.account(fills,mark=mark),expected)
        self.assertEqual(before,(asdict(self.scope),tuple(map(asdict,fills)),asdict(mark)))

    def test_future_append_does_not_change_earlier_snapshot_count_or_provenance(self):
        fills=(self.opening,self.close_long(partial=True))
        mark=self.mark("1.1022")
        earlier=self.account(fills,mark=mark)
        future=self.adapt(accepted_fill(sell=True,offset=6,entry="1.1050",stop="1.1150",source="1.1044",
                                       budget="50",fee=".50",label="future-secret"),close=True)
        after=self.account(fills+(future,),mark=mark)
        self.assertEqual(earlier,after)
        self.assertEqual(after.processed_fill_count,2)
        self.assertNotIn("future-secret",repr(asdict(after)))

    def test_explicit_zero_initial_balance_does_not_trigger_an_implicit_default(self):
        result=self.account(scope=replace(self.scope,initial_balance=D("0")))
        self.assertEqual((result.balance,result.equity),(D("0"),D("0")))

    def test_models_are_frozen_and_output_preserves_risk_and_simulation_boundaries(self):
        mark=self.mark()
        result=self.account((self.opening,),mark=mark)
        for model,name,value in ((self.scope,"initial_balance",D("0")),(self.opening,"action",self.api.AccountingAction.CLOSE),
            (mark,"price",D("9")),(result,"balance",D("9")),(result.position,"volume",D("9"))):
            with self.assertRaises(FrozenInstanceError):
                setattr(model,name,value)
            self.assertFalse(hasattr(model,"__dict__"))
        self.assertTrue(result.simulation_only)
        self.assertFalse(result.broker_execution_authorized)
        self.assertFalse(result.post_fill_risk_validated)
        self.assertEqual(result.schema_version,1)
        self.assertTrue(result.limitations)

    def test_snapshot_arithmetic_schema_and_authorization_cannot_be_forged_by_replace(self):
        result=self.account((self.opening,),mark=self.mark())
        for changes in (dict(balance=D("10000")),dict(charged_fees=D("0")),dict(unrealized_pnl=D("0")),
                        dict(equity=D("0")),dict(position=replace(result.position,volume=D(".1"))),
                        dict(schema_version=True),dict(schema_version=2),dict(broker_execution_authorized=True),
                        dict(post_fill_risk_validated=True),dict(simulation_only=False),dict(limitations=())):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                replace(result,**changes)

    def test_exact_models_tuple_input_and_canonical_times_are_required(self):
        secret="credential:C:/private/account.sqlite3"
        for value in (None,{},secret):
            with self.subTest(value=value),self.assertRaises(ValueError) as caught:
                self.api.account_portfolio(value,(),as_of=self.at(6),mark=None)
            self.assertNotIn(secret,str(caught.exception))
        with self.assertRaises(ValueError):
            self.account([self.opening])
        for value in (None,self.now.replace(tzinfo=None),self.now.astimezone(timezone(timedelta(hours=7)))):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.api.account_portfolio(self.scope,(),as_of=value,mark=None)
        with self.assertRaises(ValueError):
            self.api.AccountingFill(outcome=self.opening.outcome,action="OPEN",account_scope="synthetic-account")

    def test_resource_isolation_on_valued_unvalued_and_invalid_paths(self):
        code="""
import os,sys
from datetime import date,datetime
from dataclasses import replace
from decimal import Decimal
sys.path[:0]=[SOURCE,TESTS]
from test_simulated_portfolio import PortfolioAccountingTests
case=PortfolioAccountingTests()
case.setUp()
mark=case.mark()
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
    scope=replace(case.scope)
    opening=replace(case.opening)
    result=case.account((opening,),scope=scope,mark=mark)
    assert result.equity==Decimal('10016.75') and not result.broker_execution_authorized
    assert case.account((opening,)).equity is None
    try:
        case.api.account_portfolio(None,(),as_of=case.at(6),mark=None)
    except ValueError:
        pass
    else:
        raise AssertionError('invalid scope accepted')
finally:
    sys.setprofile(None)
assert 'MetaTrader5' not in sys.modules and 'sqlite3' not in sys.modules
"""
        code=code.replace("SOURCE",repr(str(ROOT/"src"))).replace("TESTS",repr(str(ROOT/"tests/offline")))
        result=subprocess.run([sys.executable,"-S","-B","-c",code],capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)


if __name__=="__main__":
    unittest.main()
