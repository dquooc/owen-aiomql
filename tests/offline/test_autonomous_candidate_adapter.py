"""Focused offline adapter tests using accepted replay, portfolio and pricing fixtures."""

from dataclasses import FrozenInstanceError, replace
from datetime import timedelta
from decimal import Decimal
import sys
import unittest
from unittest.mock import patch

import test_autonomous_research_gate as gate_fixtures
import test_entry_eligibility as entry_fixtures
import test_exit_stop_pricing as exit_fixtures

from aiomql_engine.autonomous_candidate_adapter import CandidateAdapterReason as Reason, adapt_research_event
from aiomql_engine.autonomous_plans import PlanDisposition, StopRole, TradeAction
from aiomql_engine.autonomous_research_gate import ResearchGateReason, ResearchGateStatus
from aiomql_engine.autonomous_state import RiskHealth
from aiomql_engine.causal_replay import run_sma_replay
from aiomql_engine.entry_eligibility import EntryEligibilityPolicy, EntryEligibilityReason
from aiomql_engine.entry_stop_pricing import FixedStopPolicy
from aiomql_engine.exit_eligibility import ExitEligibilityReason
from aiomql_engine.historical_bars import HistoricalSeries
from aiomql_engine.risk_evaluation import evaluate_risk
from aiomql_engine.strategy_signals import Signal, SmaCrossoverParameters

D = Decimal
FRAME = gate_fixtures.FRAME
TICK = timedelta(microseconds=1)
at = gate_fixtures.at


class AutonomousCandidateAdapterTests(unittest.TestCase):
    def setUp(self):
        self.gate = gate_fixtures.AutonomousResearchGateTests()
        self.gate.setUp()
        self.books = entry_fixtures.plan_fixtures.AutonomousPlanTests()
        self.books.setUp()

    def inputs(self, values=entry_fixtures.BUY, *, position=None):
        cutoff = at(len(values))
        bid, ask = entry_fixtures.market(values, cutoff=cutoff)
        series = HistoricalSeries(symbol=bid.symbol, timeframe=bid.timeframe,
                                  price_basis=bid.price_basis, bars=bid.bars)
        replay = run_sma_replay(
            series, SmaCrossoverParameters(short_window=3, long_window=5),
            start_at=at(6), end_at=cutoff,
        )
        event = self.gate.event(replay, len(replay.steps) - 1)
        portfolio = self.books.portfolio(positioned=position is not None, short=position is Signal.SELL, as_of=cutoff)
        watermark = replay.steps[-2].latest_visible_bar_at if len(replay.steps) > 1 else None
        state = self.gate.case.state(portfolio=portfolio, latest_considered_close_at=watermark)
        return dict(
            state=state, event=event, bid=bid, ask=ask,
            entry_policy=EntryEligibilityPolicy(
                max_signal_age=FRAME, max_reference_age=FRAME, max_bar_delay=timedelta(0),
            ),
            stop_policy=FixedStopPolicy(distance=D(".0100"), price_tick=D(".0001"), grid_origin=D("0")),
            max_exit_signal_age=FRAME, provenance="synthetic adapter evidence",
        )

    def candidate(self, args, action, entry, stop):
        result = adapt_research_event(**args)
        self.assertIs(result.gate.status, ResearchGateStatus.ALLOW)
        self.assertIs(result.reason, Reason.CANDIDATE)
        self.assertIs(result.plan.disposition, PlanDisposition.CANDIDATE)
        candidate = result.plan.candidate
        event = args["event"]
        self.assertIs(candidate.action, action)
        self.assertIs(candidate.key, event.key)
        self.assertIs(candidate.research, event.replay.steps[event.step_index].decision)
        self.assertIs(candidate.portfolio_before, args["state"].portfolio)
        self.assertEqual((candidate.trade.entry, candidate.trade.stop), (D(entry), D(stop)))
        self.assertIs(candidate.trade.entry, candidate.reference.reference_bar.close)
        self.assertEqual(candidate.portfolio_observed_at, args["state"].portfolio_observed_at)
        self.assertEqual(candidate.portfolio_available_at, args["state"].portfolio_available_at)
        self.assertEqual(candidate.proposed_at, event.considered_at)
        self.assertEqual(candidate.provenance, args["provenance"])
        self.assertFalse(hasattr(candidate, "risk_decision"))
        self.assertFalse(hasattr(candidate, "volume"))
        return candidate

    def test_flat_buy_produces_unsized_open_long(self):
        args = self.inputs()
        candidate = self.candidate(args, TradeAction.OPEN_LONG, "1.1011", "1.0911")
        self.assertIs(candidate.stop_role, StopRole.OPEN_PROTECTIVE)
        self.assertIs(candidate.reference.reference_bar, args["ask"].bars[-1])
        self.assertIsNone(candidate.desired_close_volume)

    def test_flat_sell_produces_unsized_open_short(self):
        args = self.inputs(entry_fixtures.SELL)
        candidate = self.candidate(args, TradeAction.OPEN_SHORT, "1.0997", "1.1097")
        self.assertIs(candidate.stop_role, StopRole.OPEN_PROTECTIVE)
        self.assertIs(candidate.reference.reference_bar, args["bid"].bars[-1])
        self.assertIsNone(candidate.desired_close_volume)

    def test_long_sell_produces_full_close_with_original_position_and_stop(self):
        args = self.inputs(exit_fixtures.LONG_EXIT, position=Signal.BUY)
        candidate = self.candidate(args, TradeAction.CLOSE_FULL, "1.1000", "1.1100")
        self.assertIs(candidate.stop_role, StopRole.CLOSE_ASSESSMENT)
        self.assertIs(candidate.desired_close_volume, args["state"].portfolio.position.volume)
        self.assertEqual(args["state"].processed_fills[0].outcome.protective_stop, D("1.09"))

    def test_short_buy_produces_full_close_with_original_position_and_stop(self):
        args = self.inputs(exit_fixtures.SHORT_EXIT, position=Signal.SELL)
        candidate = self.candidate(args, TradeAction.CLOSE_FULL, "1.1008", "1.0908")
        self.assertIs(candidate.stop_role, StopRole.CLOSE_ASSESSMENT)
        self.assertIs(candidate.desired_close_volume, args["state"].portfolio.position.volume)
        self.assertEqual(args["state"].processed_fills[0].outcome.protective_stop, D("1.11"))

    def test_hold_and_same_direction_yield_hold_plans(self):
        for args, reason in (
            (self.inputs(("1.1",) * 6), EntryEligibilityReason.HOLD_SIGNAL),
            (self.inputs(exit_fixtures.LONG_EXIT, position=Signal.SELL), ExitEligibilityReason.SAME_DIRECTION),
        ):
            with self.subTest(reason=reason):
                result = adapt_research_event(**args)
                self.assertIs(result.gate.status, ResearchGateStatus.ALLOW)
                self.assertIs(result.plan.disposition, PlanDisposition.HOLD)
                self.assertIs(result.reason, reason)
                self.assertIsNone(result.plan.candidate)

    def test_pending_defers_before_reaching_candidate_pipeline(self):
        args = self.inputs(exit_fixtures.LONG_EXIT[:7])
        pending = self.gate.case.state(pending=self.gate.case.scenario())
        result = adapt_research_event(**(args | {"state": pending}))
        self.assertIs(result.gate.status, ResearchGateStatus.DEFER)
        self.assertIs(result.gate.reason, ResearchGateReason.PENDING_SCENARIO)
        self.assertIsNone(result.plan)

    def test_duplicate_unknown_and_breach_yield_no_plan(self):
        args = self.inputs()
        state = args["state"]
        for changed, status, reason in (
            (replace(state, latest_considered_close_at=state.as_of),
             ResearchGateStatus.SKIP, ResearchGateReason.DUPLICATE_OR_OLDER_CLOSE),
            (replace(state, risk_health=RiskHealth.UNKNOWN), ResearchGateStatus.DEFER, ResearchGateReason.RISK_UNKNOWN),
            (replace(state, risk_health=RiskHealth.BREACH), ResearchGateStatus.DEFER, ResearchGateReason.RISK_BREACH),
        ):
            with self.subTest(reason=reason):
                result = adapt_research_event(**(args | {"state": changed}))
                self.assertEqual((result.gate.status, result.gate.reason), (status, reason))
                self.assertIs(result.reason, Reason.GATE_BLOCKED)
                self.assertIsNone(result.plan)

    def test_mismatched_key_replay_views_and_stale_evidence_yield_no_candidate(self):
        args = self.inputs()
        event = args["event"]
        different_replay = self.inputs(entry_fixtures.SELL)["event"].replay
        for changes, gate_status, reason in (
            ({"event": replace(event, key=replace(event.key, latest_close_at=at(5)))},
             ResearchGateStatus.SKIP, Reason.GATE_BLOCKED),
            ({"event": replace(event, replay=different_replay)}, ResearchGateStatus.ALLOW, Reason.INVALID_EVIDENCE),
            ({"bid": replace(args["bid"], as_of=args["bid"].as_of + TICK)},
             ResearchGateStatus.ALLOW, Reason.INVALID_EVIDENCE),
            ({"event": replace(event, considered_at=event.considered_at - TICK)},
             ResearchGateStatus.SKIP, Reason.GATE_BLOCKED),
            ({"provenance": " "}, ResearchGateStatus.ALLOW, Reason.INVALID_EVIDENCE),
            ({"stop_policy": replace(args["stop_policy"], distance=D(".0001"))},
             ResearchGateStatus.ALLOW, Reason.INVALID_EVIDENCE),
        ):
            with self.subTest(changes=tuple(changes)):
                result = adapt_research_event(**(args | changes))
                self.assertEqual((result.gate.status, result.reason), (gate_status, reason))
                self.assertIsNone(result.plan)

    def test_exact_decimal_immutable_deterministic_no_io(self):
        args = self.inputs()
        state_before = repr(args["state"])
        forbidden = AssertionError("Unexpected I/O")
        with (
            patch("builtins.open", side_effect=forbidden),
            patch("os.scandir", side_effect=forbidden),
            patch("socket.socket", side_effect=forbidden),
            patch("sqlite3.connect", side_effect=forbidden),
        ):
            result = adapt_research_event(**args)
            self.assertEqual(result, adapt_research_event(**args))
        self.assertEqual(repr(args["state"]), state_before)
        self.assertIs(result.plan.candidate.trade.entry, args["ask"].bars[-1].close)
        self.assertEqual(result.plan.candidate.trade.stop.as_tuple(), D("1.0911").as_tuple())
        self.assertTrue(result.simulation_only)
        self.assertFalse(result.broker_execution_authorized)
        with self.assertRaises(FrozenInstanceError):
            result.plan = None

    def test_risk_calls_only_reproduce_original_historical_approvals(self):
        flat = self.inputs()
        closing = self.inputs(exit_fixtures.LONG_EXIT, position=Signal.BUY)
        evidence = closing["state"].processed_fills[0].outcome.intent.evidence
        calls = []
        original_profile = sys.getprofile()

        def observe(frame, event, arg):
            if event == "call" and frame.f_code is evaluate_risk.__code__:
                inputs = frame.f_locals
                calls.append(tuple(inputs[name] for name in ("trade", "account", "instrument", "policy", "assessed_at")))

        sys.setprofile(observe)
        try:
            self.assertIs(adapt_research_event(**flat).reason, Reason.CANDIDATE)
            self.assertEqual(calls, [])
            self.assertIs(adapt_research_event(**closing).reason, Reason.CANDIDATE)
        finally:
            sys.setprofile(original_profile)

        self.assertTrue(calls)
        for trade, account, instrument, policy, assessed_at in calls:
            self.assertIs(trade, evidence.trade)
            self.assertIs(account, evidence.account)
            self.assertIs(instrument, evidence.instrument)
            self.assertIs(policy, evidence.policy)
            self.assertEqual(assessed_at, evidence.proposed_at)
            self.assertLess(assessed_at, closing["event"].considered_at)
