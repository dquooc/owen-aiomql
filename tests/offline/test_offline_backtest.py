"""End-to-end scenario integration through accepted A60-A66 contracts."""
from dataclasses import FrozenInstanceError, asdict, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, Inexact, ROUND_UP, localcontext
import importlib
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src"))
from aiomql_engine.historical_bars import HistoricalBar, HistoricalSeries, PriceBasis
from aiomql_engine.strategy_signals import SmaCrossoverParameters, Signal, evaluate_sma_crossover
from aiomql_engine.risk_evaluation import AccountRiskSnapshot, InstrumentRiskMetadata, LossModel, ProposedTradeRisk, RiskPolicy
from aiomql_engine.simulated_intents import SimulatedIntentProposal
from aiomql_engine.simulated_fills import FillWindow, FillCostPolicy, ExecutionPriceModel, CommissionConvention
from aiomql_engine.simulated_portfolio import PortfolioScope, SimulatedPosition, ValuationMark, AccountingAction, AccountingFill
MODULE="aiomql_engine.offline_backtest"
D=Decimal


class OfflineBacktestTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec(MODULE),"A67 backtest module missing")
        self.api=importlib.import_module(MODULE)
        self.start=datetime(2026,1,1,tzinfo=timezone.utc)
        self.frame=timedelta(minutes=1)
        self.params=SmaCrossoverParameters(short_window=3,long_window=5)
        self.metadata=InstrumentRiskMetadata(symbol="EURUSD",price_basis=PriceBasis.BID,loss_model=LossModel.LINEAR_PRICE_DISTANCE,
            loss_currency="USD",conversion_currency="USD",loss_per_price_unit_per_volume=D("100000"),conversion_to_account=D("1"),
            volume_min=D(".01"),volume_max=D("5"),volume_step=D(".01"),observed_at=self.start,valid_until=self.at(100))
        scope=PortfolioScope(account_scope="synthetic-account",account_currency="USD",initial_balance=D("10000"),initial_at=self.start,
            initially_flat=True,history_complete_through=self.at(100),instrument=self.metadata,volume_units="synthetic-contract-unit",
            provenance="caller-complete-scenario-ledger")
        policy=RiskPolicy(max_trade_risk=D("100"),max_trade_fraction=D(".01"),max_total_risk=D("300"),max_signal_age=timedelta(minutes=10))
        self.config=self.api.BacktestConfig(start_at=self.start,end_at=self.at(12),parameters=self.params,risk_policy=policy,
            risk_policy_available_at=self.start,risk_policy_provenance="caller-fixed-risk-policy",portfolio_scope=scope)

    def at(self,minute):
        return self.start+minute*self.frame

    def research(self,prices=(5,4,3,2,1,9,0,0,0),*,available=None):
        bars=tuple(HistoricalBar(symbol="EURUSD",timeframe=self.frame,price_basis=PriceBasis.BID,
            open_at=self.at(i),close_at=self.at(i+1),available_at=(available or {}).get(i,self.at(i+1)),
            open=D(v),high=D(v),low=D(v),close=D(v),provenance="synthetic-research") for i,v in enumerate(prices))
        return HistoricalSeries(symbol="EURUSD",timeframe=self.frame,price_basis=PriceBasis.BID,bars=bars)

    def mark(self,price="1.1032",*,minute=12,basis=PriceBasis.BID):
        return ValuationMark(symbol="EURUSD",price_basis=basis,price=D(price),observed_at=self.at(minute),
            available_at=self.at(minute),provenance="caller-liquidation-mark")

    def expected_position(self,*,sell=False):
        return SimulatedPosition(direction=Signal.SELL if sell else Signal.BUY,volume=D(".09"),
            entry_price=D("1.0988" if sell else "1.1012"),opened_at=self.at(7),entry_evidence_available_at=self.at(8))

    def plan(self,series,*,decision_minute=6,proposal_minute=None,close=False,budget="90",volume=".09",
             entry="1.10",stop=None,source=None,fee="1.25",equity="10000",existing="0",expected_position=None,
             state_mark=None,settlement_mark=None):
        signal=evaluate_sma_crossover(series.view(as_of=self.at(decision_minute)),self.params)
        proposed=self.at(decision_minute if proposal_minute is None else proposal_minute)
        sell=signal.signal is Signal.SELL
        trade=ProposedTradeRisk(decision=signal,entry=D(entry),stop=D(stop if stop is not None else ("1.11" if sell else "1.09")))
        proposal=SimulatedIntentProposal(trade=trade,volume=D(volume),volume_units="synthetic-contract-unit",proposed_at=proposed)
        account=AccountRiskSnapshot(symbol="EURUSD",currency="USD",equity=D(equity),available_risk_budget=D(budget),
            existing_risk=D(existing),pending_risk=D("0"),exposure_complete=True,observed_at=proposed,valid_until=self.at(100))
        inputs=self.api.ScenarioRiskInputs(account=account,instrument=replace(self.metadata,observed_at=proposed),
            account_available_at=proposed,instrument_available_at=proposed,expected_position=expected_position,state_mark=state_mark,
            exposure_provenance="caller-explicit-position-exposure")
        price=D(source if source is not None else ("1.0990" if sell else "1.1010"))
        basis=PriceBasis.BID if sell else PriceBasis.ASK
        bar=HistoricalBar(symbol="EURUSD",timeframe=self.frame,price_basis=basis,open_at=proposed+self.frame,
            close_at=proposed+2*self.frame,available_at=proposed+2*self.frame,
            open=price,high=price,low=price,close=price,provenance="synthetic-execution")
        execution=HistoricalSeries(symbol="EURUSD",timeframe=self.frame,price_basis=basis,bars=(bar,))
        costs=FillCostPolicy(symbol="EURUSD",price_model=ExecutionPriceModel.EXECUTION_SIDE,spread=None,
            adverse_slippage=D(".0002"),commission=D(fee),commission_currency="USD",
            commission_convention=CommissionConvention.PER_FILL,commission_volume_units=None)
        return self.api.ScenarioPlan(proposal=proposal,action=AccountingAction.CLOSE if close else AccountingAction.OPEN,
            risk_inputs=inputs,price_assumptions_at=proposed,research_provenance="synthetic-research",
            proposal_provenance="caller-hypothetical-prices",execution_series=execution,
            fill_window=FillWindow(start_at=proposed,end_at=proposed+2*self.frame),fill_costs=costs,
            fill_costs_available_at=proposed,fill_policy_provenance="caller-fixed-fill-policy",settlement_mark=settlement_mark)

    def closing_plan(self,series,*,sell_open=False,partial=False):
        return self.plan(series,decision_minute=9,close=True,budget="40" if partial else "90",volume=".04" if partial else ".09",
            entry="1.0960" if sell_open else "1.1040",stop="1.0860" if sell_open else "1.1140",
            source="1.0966" if sell_open else "1.1034",fee=".75" if partial else "1.25",
            equity="10007.75",existing="100.8",expected_position=self.expected_position(sell=sell_open),
            state_mark=self.mark("1.0978" if sell_open else "1.1022",minute=9,basis=PriceBasis.ASK if sell_open else PriceBasis.BID))

    def run_backtest(self,series=None,plans=(),*,config=None,final_mark=None):
        return self.api.run_offline_backtest(self.research() if series is None else series,plans,
            config=self.config if config is None else config,final_mark=final_mark)

    def test_empty_input_is_complete_flat_no_trade_run(self):
        result=self.run_backtest(self.research(()))
        self.assertEqual((result.buy_count,result.sell_count,result.hold_count,result.scenario_count,result.no_plan_count),(0,0,0,0,0))
        self.assertEqual((result.final_portfolio.balance,result.final_portfolio.equity),(D("10000"),D("10000")))
        self.assertEqual(result.replay.steps,())

    def test_hold_only_replay_creates_no_risk_intent_or_fill(self):
        result=self.run_backtest(self.research((3,)*6))
        self.assertEqual((result.hold_count,result.risk_approval_count,result.risk_rejection_count,result.intent_count,result.filled_count),(6,0,0,0,0))
        self.assertEqual(result.final_portfolio.charged_fees,D("0"))

    def test_missing_explicit_proposal_is_reported_without_automatic_trade(self):
        series=self.research((5,4,3,2,1,9))
        result=self.run_backtest(series)
        self.assertEqual((result.buy_count,result.no_plan_count,result.scenario_count),(1,1,0))
        self.assertEqual(result.unplanned_decisions[0].signal,Signal.BUY)
        self.assertIsNone(result.final_portfolio.position)

    def test_complete_golden_buy_chain_has_exact_signal_binding_fill_fees_and_equity(self):
        series=self.research()
        result=self.run_backtest(series,(self.plan(series),),final_mark=self.mark())
        scenario=result.scenarios[0]
        self.assertEqual((result.buy_count,result.sell_count,result.hold_count),(1,1,7))
        self.assertEqual((scenario.decision.current_short_sma,scenario.decision.current_long_sma),(D("4"),D("3.8")))
        self.assertEqual((scenario.risk_decision.status,scenario.risk_decision.simulation_volume),("APPROVED_FOR_SIMULATION",D(".09")))
        self.assertEqual(scenario.intent_outcome.status,"CREATED")
        self.assertEqual((scenario.fill_outcome.fill.execution_at,scenario.fill_outcome.fill.evidence_available_at),(self.at(7),self.at(8)))
        self.assertEqual((scenario.fill_outcome.fill.fill_price,scenario.fill_outcome.fill.commission_fee),(D("1.1012"),D("1.25")))
        self.assertEqual((result.final_portfolio.balance,result.final_portfolio.unrealized_pnl,result.final_portfolio.equity),
            (D("9998.75"),D("18"),D("10016.75")))
        self.assertEqual((result.risk_approval_count,result.intent_count,result.filled_count,result.no_fill_count),(1,1,1,0))

    def test_golden_sell_chain_has_correct_side_slippage_and_liquidation_mark(self):
        series=self.research((5,6,7,8,9,1,10,10,10))
        result=self.run_backtest(series,(self.plan(series),),final_mark=self.mark("1.0968",basis=PriceBasis.ASK))
        self.assertEqual(result.scenarios[0].decision.signal,Signal.SELL)
        self.assertEqual(result.scenarios[0].fill_outcome.fill.fill_price,D("1.0988"))
        self.assertEqual((result.final_portfolio.balance,result.final_portfolio.unrealized_pnl,result.final_portfolio.equity),
            (D("9998.75"),D("18"),D("10016.75")))

    def test_full_long_open_close_round_trip_via_actual_opposite_replay_signal(self):
        series=self.research()
        result=self.run_backtest(series,(self.plan(series),self.closing_plan(series)))
        self.assertEqual([item.decision.signal for item in result.scenarios],[Signal.BUY,Signal.SELL])
        self.assertEqual(result.scenarios[1].portfolio_before.equity,D("10007.75"))
        final=result.final_portfolio
        self.assertEqual((final.realized_gross_pnl,final.charged_fees,final.realized_net_pnl,final.balance,final.equity),
            (D("18"),D("2.50"),D("15.50"),D("10015.50"),D("10015.50")))
        self.assertIsNone(final.position)
        self.assertEqual((result.filled_count,final.processed_fill_count,result.no_plan_count),(2,2,0))

    def test_full_short_open_close_round_trip(self):
        series=self.research((5,6,7,8,9,1,10,10,10))
        result=self.run_backtest(series,(self.plan(series),self.closing_plan(series,sell_open=True)))
        self.assertEqual((result.final_portfolio.realized_gross_pnl,result.final_portfolio.balance),(D("18"),D("10015.50")))
        self.assertIsNone(result.final_portfolio.position)

    def test_partial_close_is_explicit_and_preserves_a66_cost_basis(self):
        series=self.research()
        result=self.run_backtest(series,(self.plan(series),self.closing_plan(series,partial=True)),final_mark=self.mark("1.1022"))
        final=result.final_portfolio
        self.assertEqual((final.realized_gross_pnl,final.charged_fees,final.balance,final.unrealized_pnl,final.equity),
            (D("8"),D("2.00"),D("10006"),D("5"),D("10011")))
        self.assertEqual((final.position.volume,final.position.entry_price),(D(".05"),D("1.1012")))
        self.assertEqual(result.scenarios[1].intent_outcome.intent.volume,D(".04"))

    def test_risk_rejection_retains_accepted_reason_and_never_creates_intent(self):
        series=self.research()
        result=self.run_backtest(series,(self.plan(series,budget="0"),))
        scenario=result.scenarios[0]
        self.assertEqual((scenario.risk_decision.status,scenario.risk_decision.reason),("REJECTED","NO_RISK_BUDGET"))
        self.assertEqual(scenario.intent_outcome.reason,"RISK_REJECTED")
        self.assertIsNone(scenario.fill_outcome)
        self.assertEqual((result.risk_rejection_count,result.no_intent_count,result.intent_count,result.filled_count),(1,1,0,0))
        self.assertEqual(result.final_portfolio.balance,D("10000"))

    def test_missing_conversion_remains_explicit_a63_rejection(self):
        series=self.research()
        plan=self.plan(series)
        inputs=replace(plan.risk_inputs,instrument=replace(plan.risk_inputs.instrument,conversion_to_account=None))
        result=self.run_backtest(series,(replace(plan,risk_inputs=inputs),))
        self.assertEqual(result.scenarios[0].risk_decision.reason,"MISSING_CONVERSION")
        self.assertEqual(result.no_intent_count,1)

    def test_wrong_stop_side_is_risk_rejected_not_fabricated_into_safe_trade(self):
        series=self.research()
        result=self.run_backtest(series,(self.plan(series,stop="1.11"),))
        self.assertEqual(result.scenarios[0].risk_decision.reason,"INVALID_STOP")
        self.assertEqual(result.final_portfolio.balance,D("10000"))

    def test_mismatched_expected_volume_is_no_intent_without_resizing(self):
        series=self.research()
        result=self.run_backtest(series,(self.plan(series,volume=".10"),))
        self.assertEqual(result.scenarios[0].risk_decision.simulation_volume,D(".09"))
        self.assertEqual(result.scenarios[0].intent_outcome.reason,"VOLUME_MISMATCH")
        self.assertEqual((result.risk_approval_count,result.no_intent_count,result.filled_count),(1,1,0))

    def test_no_execution_quote_is_no_fill_with_unchanged_ledger(self):
        series=self.research()
        plan=self.plan(series)
        result=self.run_backtest(series,(replace(plan,execution_series=replace(plan.execution_series,bars=())),))
        self.assertEqual(result.scenarios[0].fill_outcome.reason,"NO_ELIGIBLE_BAR")
        self.assertEqual((result.intent_count,result.no_fill_count,result.filled_count),(1,1,0))
        self.assertEqual((result.final_portfolio.balance,result.final_portfolio.charged_fees),(D("10000"),D("0")))
        self.assertIsNone(result.final_portfolio.position)

    def test_hai_open_doc_lap_chi_thu_phi_lan_khop(self):
        # Cả hai kế hoạch đã có trước khi chạy, với hai cửa sổ riêng.
        nguon = self.research()
        dau = self.plan(nguon, decision_minute=6, fee="3.50")
        dau = replace(dau, execution_series=replace(dau.execution_series, bars=()))
        sau = self.plan(nguon, decision_minute=9, fee="1.25")
        kq = self.run_backtest(nguon, (dau, sau))
        mot, hai = kq.scenarios
        self.assertEqual((mot.action, hai.action), (AccountingAction.OPEN, AccountingAction.OPEN))
        self.assertEqual((mot.decision.signal, hai.decision.signal), (Signal.BUY, Signal.SELL))
        self.assertEqual((kq.intent_count, kq.no_fill_count, kq.filled_count), (2, 1, 1))
        self.assertEqual(mot.fill_outcome.reason, "NO_ELIGIBLE_BAR")
        self.assertEqual(mot.portfolio_after.as_of, self.at(8))
        self.assertEqual(hai.portfolio_before.as_of, self.at(9))
        for so in (mot.portfolio_after, hai.portfolio_before):
            self.assertEqual((so.processed_fills, so.charged_fees, so.balance), ((), D("0"), D("10000")))
            self.assertIsNone(so.position)
        self.assertEqual(hai.fill_outcome.status, "FILLED")
        self.assertEqual(hai.fill_outcome.fill.execution_at, self.at(10))
        self.assertEqual(hai.portfolio_after.as_of, self.at(11))
        for so in (hai.portfolio_after, kq.final_portfolio):
            giao_dich, = so.processed_fills
            self.assertEqual(giao_dich.outcome, hai.fill_outcome)
            self.assertEqual((so.charged_fees, so.balance), (D("1.25"), D("9998.75")))

    def test_quote_outside_horizon_does_not_fall_back_or_change_cash(self):
        series=self.research()
        plan=self.plan(series)
        bar=replace(plan.execution_series.bars[0],open_at=self.at(10),close_at=self.at(11),available_at=self.at(11))
        result=self.run_backtest(series,(replace(plan,execution_series=replace(plan.execution_series,bars=(bar,))),))
        self.assertEqual(result.scenarios[0].fill_outcome.reason,"BAR_OUTSIDE_HORIZON")
        self.assertEqual(result.final_portfolio.balance,D("10000"))

    def test_missing_fill_costs_and_wrong_execution_basis_remain_no_fill(self):
        series=self.research()
        plan=self.plan(series)
        missing=replace(plan,fill_costs=replace(plan.fill_costs,commission=None))
        bar=replace(plan.execution_series.bars[0],price_basis=PriceBasis.BID)
        wrong=replace(plan,execution_series=replace(plan.execution_series,price_basis=PriceBasis.BID,bars=(bar,)))
        for candidate,reason in ((missing,"MISSING_COST_DATA"),(wrong,"UNSUPPORTED_PRICE_BASIS")):
            with self.subTest(reason=reason):
                result=self.run_backtest(series,(candidate,))
                self.assertEqual(result.scenarios[0].fill_outcome.reason,reason)
                self.assertEqual(result.final_portfolio.charged_fees,D("0"))

    def test_open_position_without_final_mark_remains_unvalued(self):
        series=self.research()
        result=self.run_backtest(series,(self.plan(series),))
        self.assertEqual(result.final_portfolio.valuation_status,"UNVALUED")
        self.assertIsNone(result.final_portfolio.equity)
        self.assertIsNone(result.final_portfolio.unrealized_pnl)

    def test_opposite_signal_without_explicit_close_plan_does_not_close_position(self):
        series=self.research()
        result=self.run_backtest(series,(self.plan(series),),final_mark=self.mark())
        self.assertEqual((result.sell_count,result.no_plan_count,result.final_portfolio.processed_fill_count),(1,1,1))
        self.assertEqual(result.final_portfolio.position.volume,D(".09"))

    def test_delayed_research_availability_controls_decision_and_proposal_time(self):
        series=self.research((5,4,3,2,1,9),available={5:self.at(8)})
        plan=self.plan(series,decision_minute=8)
        scenario=self.run_backtest(series,(plan,)).scenarios[0]
        self.assertEqual((scenario.decision.as_of,scenario.decision.decision_at),(self.at(8),self.at(6)))
        self.assertEqual(scenario.fill_outcome.fill.execution_at,self.at(9))
        fake=replace(plan.proposal.trade.decision,as_of=self.at(6))
        proposal=replace(plan.proposal,trade=replace(plan.proposal.trade,decision=fake))
        with self.assertRaises(ValueError):
            self.run_backtest(series,(replace(plan,proposal=proposal),))

    def test_same_bar_quote_is_not_used(self):
        series=self.research()
        plan=self.plan(series)
        original=plan.execution_series.bars[0]
        same=replace(original,open_at=self.at(6),close_at=self.at(7),available_at=self.at(7),open=D("9"),high=D("9"),low=D("9"),close=D("9"))
        plan=replace(plan,execution_series=replace(plan.execution_series,bars=(same,original)))
        fill=self.run_backtest(series,(plan,)).scenarios[0].fill_outcome.fill
        self.assertEqual((fill.execution_at,fill.fill_price),(self.at(7),D("1.1012")))

    def test_future_research_and_execution_append_do_not_change_earlier_complete_result(self):
        series=self.research()
        plan=self.plan(series)
        before=self.run_backtest(series,(plan,))
        bar=replace(series.bars[-1],open_at=self.at(13),close_at=self.at(14),available_at=self.at(14),
            open=D("999"),high=D("999"),low=D("999"),close=D("999"),provenance="future-secret")
        quote=replace(plan.execution_series.bars[0],open_at=self.at(14),close_at=self.at(15),available_at=self.at(15),provenance="future-secret")
        after=self.run_backtest(replace(series,bars=series.bars+(bar,)),
            (replace(plan,execution_series=replace(plan.execution_series,bars=plan.execution_series.bars+(quote,))),))
        self.assertEqual(before,after)
        self.assertNotIn("future-secret",repr(asdict(after)))

    def test_later_fill_price_never_revises_original_signal_risk_or_intent(self):
        series=self.research()
        plan=self.plan(series)
        first=self.run_backtest(series,(plan,)).scenarios[0]
        bar=replace(plan.execution_series.bars[0],open=D("1.1050"),high=D("1.1050"),low=D("1.1050"),close=D("1.1050"))
        later=self.run_backtest(series,(replace(plan,execution_series=replace(plan.execution_series,bars=(bar,))),)).scenarios[0]
        self.assertEqual((first.decision,first.risk_decision,first.intent_outcome,first.portfolio_before),
                         (later.decision,later.risk_decision,later.intent_outcome,later.portfolio_before))
        self.assertNotEqual(first.fill_outcome.fill.fill_price,later.fill_outcome.fill.fill_price)
        self.assertFalse(later.portfolio_after.post_fill_risk_validated)

    def test_intrabar_stop_cross_does_not_invent_protective_stop_execution(self):
        series=self.research()
        plan=self.plan(series)
        bar=replace(plan.execution_series.bars[0],low=D(".0001"),high=D("100"))
        result=self.run_backtest(series,(replace(plan,execution_series=replace(plan.execution_series,bars=(bar,))),))
        self.assertEqual(result.final_portfolio.processed_fill_count,1)
        self.assertEqual(result.final_portfolio.position.volume,D(".09"))

    def test_plan_must_match_actual_full_replay_decision(self):
        series=self.research()
        plan=self.plan(series)
        fake=replace(plan.proposal.trade.decision,visible_bar_count=7)
        plan=replace(plan,proposal=replace(plan.proposal,trade=replace(plan.proposal.trade,decision=fake)))
        with self.assertRaises(ValueError):
            self.run_backtest(series,(plan,))

    def test_hold_plan_and_unknown_research_provenance_are_invalid(self):
        hold=self.research((3,)*6)
        with self.assertRaises(ValueError):
            self.run_backtest(hold,(self.plan(hold),))
        series=self.research()
        with self.assertRaises(ValueError):
            self.run_backtest(series,(replace(self.plan(series),research_provenance="unrelated-label"),))

    def test_duplicate_reversed_or_overlapping_plans_reject_without_sorting(self):
        series=self.research()
        opening=self.plan(series)
        closing=self.closing_plan(series)
        for plans in ((opening,opening),(closing,opening),
                      (replace(opening,fill_window=replace(opening.fill_window,end_at=self.at(10))),closing)):
            with self.subTest(plans=plans),self.assertRaises(ValueError):
                self.run_backtest(series,plans)

    def test_proposal_must_not_precede_research_decision_or_escape_run_horizon(self):
        series=self.research()
        with self.assertRaises(ValueError):
            self.plan(series,proposal_minute=5)
        plan=self.plan(series)
        with self.assertRaises(ValueError):
            self.run_backtest(series,(replace(plan,fill_window=replace(plan.fill_window,end_at=self.at(13))),))

    def test_account_equity_and_expected_position_must_match_a66_before_state(self):
        series=self.research()
        opening=self.plan(series)
        closing=self.closing_plan(series)
        for inputs in (replace(closing.risk_inputs,account=replace(closing.risk_inputs.account,equity=D("10000"))),
                       replace(closing.risk_inputs,expected_position=None)):
            with self.subTest(inputs=inputs),self.assertRaises(ValueError):
                self.run_backtest(series,(opening,replace(closing,risk_inputs=inputs)))

    def test_unknown_exposure_pending_risk_and_implicit_flat_are_not_accepted(self):
        series=self.research()
        plan=self.plan(series)
        for changes in (dict(existing_risk=None),dict(existing_risk=D("1")),dict(pending_risk=None),
                        dict(pending_risk=D("1")),dict(exposure_complete=False)):
            inputs=replace(plan.risk_inputs,account=replace(plan.risk_inputs.account,**changes))
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                self.run_backtest(series,(replace(plan,risk_inputs=inputs),))

    def test_open_position_without_known_state_mark_cannot_pass_next_risk_assessment(self):
        series=self.research()
        closing=self.closing_plan(series)
        closing=replace(closing,risk_inputs=replace(closing.risk_inputs,state_mark=None))
        with self.assertRaises(ValueError):
            self.run_backtest(series,(self.plan(series),closing))

    def test_explicit_open_hedge_close_flat_and_overclose_are_invalid_transitions(self):
        series=self.research()
        opening=self.plan(series)
        closing=self.closing_plan(series)
        with self.assertRaises(ValueError):
            self.run_backtest(series,(opening,replace(closing,action=AccountingAction.OPEN)))
        with self.assertRaises(ValueError):
            self.run_backtest(series,(replace(opening,action=AccountingAction.CLOSE),))
        with self.assertRaises(ValueError):
            self.run_backtest(series,(opening,replace(closing,proposal=replace(closing.proposal,volume=D(".10")))))

    def test_risk_metadata_cannot_change_supported_accounting_multiplier(self):
        series=self.research()
        plan=self.plan(series)
        inputs=replace(plan.risk_inputs,instrument=replace(plan.risk_inputs.instrument,loss_per_price_unit_per_volume=D("200000")))
        with self.assertRaises(ValueError):
            self.run_backtest(series,(replace(plan,risk_inputs=inputs),))

    def test_availability_and_policy_provenance_are_explicit_and_causal(self):
        series=self.research()
        plan=self.plan(series)
        for field in ("account_available_at","instrument_available_at"):
            with self.subTest(field=field),self.assertRaises(ValueError):
                replace(plan,risk_inputs=replace(plan.risk_inputs,**{field:self.at(7)}))
        for field in ("price_assumptions_at","fill_costs_available_at"):
            with self.subTest(field=field),self.assertRaises(ValueError):
                replace(plan,**{field:self.at(7)})
        with self.assertRaises(ValueError):
            replace(self.config,risk_policy_available_at=self.at(1))
        for field in ("research_provenance","proposal_provenance","fill_policy_provenance"):
            with self.subTest(field=field),self.assertRaises(ValueError):
                replace(plan,**{field:""})

    def test_future_unavailable_settlement_marks_do_not_leak_price_values(self):
        series=self.research()
        plan=self.plan(series)
        one=replace(plan,settlement_mark=self.mark("9",minute=11))
        two=replace(plan,settlement_mark=self.mark("999",minute=11))
        self.assertEqual(self.run_backtest(series,(one,)),self.run_backtest(series,(two,)))

    def test_structurally_invalid_decimal_utc_and_exact_model_inputs_reject(self):
        series=self.research()
        plan=self.plan(series)
        for value in (None,True,D("NaN"),D("-1")):
            with self.subTest(value=value),self.assertRaises(ValueError):
                replace(plan.proposal.trade,entry=value)
        with self.assertRaises(ValueError):
            replace(self.config,start_at=self.start.replace(tzinfo=None))
        with self.assertRaises(ValueError):
            self.run_backtest(series,[plan])
        secret="credential:C:/private/account.sqlite3"
        with self.assertRaises(ValueError) as caught:
            self.api.run_offline_backtest(secret,(),config=self.config,final_mark=None)
        self.assertNotIn(secret,str(caught.exception))

    def test_repeated_run_and_context_independence_preserve_all_inputs(self):
        series=self.research()
        plans=(self.plan(series),self.closing_plan(series))
        before=asdict(series),tuple(map(asdict,plans)),asdict(self.config)
        expected=self.run_backtest(series,plans)
        self.assertEqual(self.run_backtest(series,plans),expected)
        with localcontext() as context:
            context.prec=2
            context.rounding=ROUND_UP
            context.traps[Inexact]=True
            self.assertEqual(self.run_backtest(series,plans),expected)
        self.assertEqual(before,(asdict(series),tuple(map(asdict,plans)),asdict(self.config)))

    def test_output_models_are_immutable_and_never_authorize_execution_or_risk(self):
        series=self.research()
        plan=self.plan(series)
        result=self.run_backtest(series,(plan,))
        for model,name,value in ((self.config,"end_at",self.start),(plan,"action",AccountingAction.CLOSE),
                (plan.risk_inputs,"expected_position",self.expected_position()),(result,"scenarios",()),
                (result.scenarios[0],"action",AccountingAction.CLOSE)):
            with self.assertRaises(FrozenInstanceError):
                setattr(model,name,value)
            self.assertFalse(hasattr(model,"__dict__"))
        self.assertTrue(result.simulation_only)
        self.assertFalse(result.broker_execution_authorized)
        self.assertFalse(result.post_fill_risk_validated)
        for changes in (dict(schema_version=True),dict(schema_version=2),dict(broker_execution_authorized=True),
                        dict(post_fill_risk_validated=True),dict(simulation_only=False),dict(limitations=())):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                replace(result,**changes)

    def test_unexpected_integration_failure_propagates_without_retry_or_partial_success(self):
        series=self.research()
        failure=RuntimeError("injected simulator failure")
        with patch.object(self.api,"simulate_fill",side_effect=failure) as simulator:
            with self.assertRaises(RuntimeError) as caught:
                self.run_backtest(series,(self.plan(series),))
        self.assertIs(caught.exception,failure)
        simulator.assert_called_once()

    def test_rejected_evidence_still_requires_reproduction_of_captured_inputs(self):
        series=self.research()
        result=self.run_backtest(series,(self.plan(series,budget="0"),))
        scenario=result.scenarios[0]
        evidence=replace(scenario.risk_evidence)
        object.__setattr__(evidence,"account",replace(evidence.account,available_risk_budget=D("90")))
        with self.assertRaises(ValueError):
            replace(scenario,risk_evidence=evidence)

    def test_result_constructor_rejects_inconsistent_policy_schedule_and_ledger(self):
        series=self.research()
        result=self.run_backtest(series,(self.plan(series),self.closing_plan(series)))
        changed=replace(self.config,risk_policy=replace(self.config.risk_policy,max_trade_risk=D("99")))
        for changes in (dict(config=changed),dict(scenarios=tuple(reversed(result.scenarios))),
                        dict(scenarios=result.scenarios[:1]),dict(scenarios=result.scenarios*2)):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                replace(result,**changes)
        with self.assertRaises(ValueError):
            replace(result.scenarios[0],portfolio_after=result.final_portfolio)

    def test_tied_availability_batches_and_prestart_warmup_use_actual_a62_clock(self):
        series=self.research((5,4,3,2,1,9),available={4:self.at(6)})
        plan=self.plan(series)
        result=self.run_backtest(series,(plan,))
        self.assertEqual(result.replay.steps[-1].newly_available_bar_count,2)
        self.assertEqual(result.buy_count,1)
        later=replace(self.config,start_at=self.at(6),portfolio_scope=replace(self.config.portfolio_scope,initial_at=self.at(6)))
        warmed=self.run_backtest(series,(plan,),config=later)
        self.assertEqual(warmed.replay.evaluated_step_count,1)
        self.assertEqual(warmed.scenarios[0].decision,result.scenarios[0].decision)
        self.assertEqual(warmed.final_portfolio.position,result.final_portfolio.position)

    def temporal_close(self,series,*,observed_at,available_at,mark=None):
        plan=self.closing_plan(series)
        inputs=replace(plan.risk_inputs,account=replace(plan.risk_inputs.account,observed_at=observed_at),
            account_available_at=available_at,state_mark=plan.risk_inputs.state_mark if mark is None else mark)
        return replace(plan,risk_inputs=inputs)

    def test_a68_01_exact_pre_position_account_snapshot_rejects(self):
        series=self.research()
        closing=self.temporal_close(series,observed_at=self.at(0),available_at=self.at(0))
        self.assertEqual(closing.risk_inputs.account.equity,D("10007.75"))
        self.assertEqual(closing.risk_inputs.account.valid_until,self.at(100))
        with self.assertRaises(ValueError):
            self.run_backtest(series,(self.plan(series),closing))

    def test_account_observation_cannot_precede_state_changing_fill(self):
        series=self.research()
        closing=self.temporal_close(series,observed_at=self.at(7)-timedelta(microseconds=1),available_at=self.at(9),
            mark=self.mark("1.1022",minute=7))
        with self.assertRaises(ValueError):
            self.run_backtest(series,(self.plan(series),closing))

    def test_account_observation_cannot_predate_fill_evidence_despite_later_publication(self):
        series=self.research()
        closing=self.temporal_close(series,observed_at=self.at(8)-timedelta(microseconds=1),available_at=self.at(9),
            mark=self.mark("1.1022",minute=7))
        with self.assertRaises(ValueError):
            self.run_backtest(series,(self.plan(series),closing))

    def test_account_observation_cannot_precede_required_equity_mark(self):
        series=self.research()
        closing=self.temporal_close(series,observed_at=self.at(9)-timedelta(microseconds=1),available_at=self.at(9))
        with self.assertRaises(ValueError):
            self.run_backtest(series,(self.plan(series),closing))

    def test_account_availability_cannot_precede_supporting_fill_evidence(self):
        series=self.research()
        closing=self.temporal_close(series,observed_at=self.at(7),available_at=self.at(8)-timedelta(microseconds=1),
            mark=self.mark("1.1022",minute=7))
        with self.assertRaises(ValueError):
            self.run_backtest(series,(self.plan(series),closing))
        with self.assertRaises(ValueError):
            self.temporal_close(series,observed_at=self.at(8),available_at=self.at(8)-timedelta(microseconds=1))

    def test_distant_validity_cannot_backdate_a_flat_state_after_full_close(self):
        series=self.research((5,4,3,2,1,9,0,0,0,0,0,9))
        reopening=self.plan(series,decision_minute=12,equity="10015.50")
        account=replace(reopening.risk_inputs.account,observed_at=self.at(0),valid_until=self.at(100))
        reopening=replace(reopening,risk_inputs=replace(reopening.risk_inputs,account=account,account_available_at=self.at(0)))
        with self.assertRaises(ValueError):
            self.run_backtest(series,(self.plan(series),self.closing_plan(series),reopening),config=replace(self.config,end_at=self.at(15)))

    def test_account_observation_at_fill_knowledge_boundary_and_later_publication_passes(self):
        series=self.research()
        closing=self.temporal_close(series,observed_at=self.at(8),available_at=self.at(9),mark=self.mark("1.1022",minute=7))
        scenario=self.run_backtest(series,(self.plan(series),closing)).scenarios[1]
        self.assertEqual(scenario.risk_evidence.account.observed_at,self.at(8))
        self.assertEqual(scenario.account_available_at,self.at(9))
        self.assertEqual(scenario.portfolio_before.equity,D("10007.75"))

    def test_initial_snapshot_can_predate_run_start_and_first_simulated_trade(self):
        series=self.research()
        opening=self.plan(series)
        account=replace(opening.risk_inputs.account,observed_at=self.at(-1))
        opening=replace(opening,risk_inputs=replace(opening.risk_inputs,account=account,account_available_at=self.at(0),
            state_mark=self.mark("999",minute=12)))
        result=self.run_backtest(series,(opening,))
        self.assertEqual(result.scenarios[0].risk_decision.simulation_volume,D(".09"))
        self.assertEqual(result.final_portfolio.balance,D("9998.75"))

    def test_fill_knowledge_equality_and_one_microsecond_boundaries(self):
        series=self.research()
        for shift,accepted in ((-1,False),(0,True),(1,True)):
            stamp=self.at(8)+timedelta(microseconds=shift)
            closing=self.temporal_close(series,observed_at=stamp,available_at=stamp,mark=self.mark("1.1022",minute=7))
            with self.subTest(microseconds=shift):
                if accepted:
                    self.assertEqual(self.run_backtest(series,(self.plan(series),closing)).final_portfolio.balance,D("10015.50"))
                else:
                    with self.assertRaises(ValueError):
                        self.run_backtest(series,(self.plan(series),closing))

    def test_declared_fill_horizon_is_part_of_account_state_knowledge(self):
        series=self.research()
        boundary=self.at(8)+timedelta(seconds=30)
        opening=self.plan(series)
        opening=replace(opening,fill_window=replace(opening.fill_window,end_at=boundary))
        for stamp,accepted in ((boundary-timedelta(microseconds=1),False),(boundary,True)):
            closing=self.temporal_close(series,observed_at=stamp,available_at=stamp,mark=self.mark("1.1022",minute=7))
            with self.subTest(stamp=stamp):
                if accepted:
                    self.assertEqual(self.run_backtest(series,(opening,closing)).final_portfolio.balance,D("10015.50"))
                else:
                    with self.assertRaises(ValueError):
                        self.run_backtest(series,(opening,closing))

    def test_delayed_mark_knowledge_and_observation_are_not_conflated(self):
        series=self.research()
        boundary=self.at(8)+timedelta(seconds=30)
        mark=replace(self.mark("1.1022",minute=8),available_at=boundary)
        for shift,accepted in ((-1,False),(0,True),(1,True)):
            stamp=boundary+timedelta(microseconds=shift)
            closing=self.temporal_close(series,observed_at=stamp,available_at=self.at(9),mark=mark)
            with self.subTest(microseconds=shift):
                if accepted:
                    scenario=self.run_backtest(series,(self.plan(series),closing)).scenarios[1]
                    self.assertEqual(scenario.portfolio_before.mark,mark)
                    self.assertEqual(scenario.portfolio_before.mark.observed_at,self.at(8))
                else:
                    with self.assertRaises(ValueError):
                        self.run_backtest(series,(self.plan(series),closing))

    def test_future_mark_cannot_support_an_earlier_account_risk_decision(self):
        series=self.research()
        mark=replace(self.mark("1.1022",minute=8),available_at=self.at(10))
        closing=self.temporal_close(series,observed_at=self.at(9),available_at=self.at(9),mark=mark)
        with self.assertRaises(ValueError):
            self.run_backtest(series,(self.plan(series),closing))

    def test_temporal_guard_does_not_invent_equity_for_unvalued_state(self):
        series=self.research()
        result=self.run_backtest(series,(self.plan(series),))
        self.assertEqual(result.final_portfolio.valuation_status,"UNVALUED")
        self.assertIsNone(result.final_portfolio.equity)
        closing=self.closing_plan(series)
        closing=replace(closing,risk_inputs=replace(closing.risk_inputs,state_mark=None))
        with self.assertRaises(ValueError):
            self.run_backtest(series,(self.plan(series),closing))

    def test_outcome_constructor_cannot_bypass_account_state_timing(self):
        series=self.research()
        scenario=self.run_backtest(series,(self.plan(series),self.closing_plan(series))).scenarios[1]
        evidence=replace(scenario.risk_evidence,account=replace(scenario.risk_evidence.account,observed_at=self.at(0)))
        intent=self.api.build_simulated_intent(scenario.decision,evidence.risk_decision,proposal=scenario.proposal,evidence=evidence)
        fill=replace(scenario.fill_outcome,intent=intent.intent)
        ledger=scenario.portfolio_before.processed_fills+(AccountingFill(outcome=fill,action=scenario.action,account_scope=scenario.portfolio_before.account_scope),)
        after=replace(scenario.portfolio_after,processed_fills=ledger)
        with self.assertRaises(ValueError):
            replace(scenario,risk_evidence=evidence,intent_outcome=intent,fill_outcome=fill,portfolio_after=after,account_available_at=self.at(0))

    def test_ordered_account_timing_preserves_research_risk_volume_and_portfolio_goldens(self):
        series=self.research()
        closing=self.temporal_close(series,observed_at=self.at(8),available_at=self.at(9),mark=self.mark("1.1022",minute=7))
        result=self.run_backtest(series,(self.plan(series),closing))
        self.assertEqual((result.buy_count,result.sell_count,result.hold_count),(1,1,7))
        self.assertEqual([item.risk_decision.simulation_volume for item in result.scenarios],[D(".09"),D(".09")])
        self.assertEqual([item.risk_decision.trade_risk for item in result.scenarios],[D("90"),D("90")])
        self.assertEqual((result.final_portfolio.realized_gross_pnl,result.final_portfolio.charged_fees,result.final_portfolio.balance),
            (D("18"),D("2.50"),D("10015.50")))

    def test_resource_isolation_of_complete_pipeline_no_trade_and_invalid_paths(self):
        code="""
import os,sys
from datetime import date,datetime
from decimal import Decimal
sys.path[:0]=[SOURCE,TESTS]
from test_offline_backtest import OfflineBacktestTests
case=OfflineBacktestTests()
case.setUp()
series=case.research()
plans=(case.plan(series),case.closing_plan(series))
stale=case.temporal_close(series,observed_at=case.at(0),available_at=case.at(0))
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
    result=case.run_backtest(series,plans)
    assert result.final_portfolio.balance==Decimal('10015.50') and not result.broker_execution_authorized
    assert case.run_backtest(series).final_portfolio.balance==Decimal('10000')
    try:
        case.run_backtest(series,(plans[0],stale))
    except ValueError:
        pass
    else:
        raise AssertionError('account predates supporting evidence')
    try:
        case.api.run_offline_backtest(None,(),config=case.config,final_mark=None)
    except ValueError:
        pass
    else:
        raise AssertionError('invalid source accepted')
finally:
    sys.setprofile(None)
assert 'MetaTrader5' not in sys.modules and 'sqlite3' not in sys.modules
"""
        code=code.replace("SOURCE",repr(str(ROOT/"src"))).replace("TESTS",repr(str(ROOT/"tests/offline")))
        result=subprocess.run([sys.executable,"-S","-B","-c",code],capture_output=True,text=True,timeout=25)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)


if __name__=="__main__":
    unittest.main()
