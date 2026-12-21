"""Focused gate tests over genuine A62 replay and A78.1 state fixtures."""

from copy import copy
from dataclasses import FrozenInstanceError, replace
from datetime import timedelta
from decimal import Decimal
import unittest
from unittest.mock import patch

import test_autonomous_plans as research_fixtures
import test_autonomous_state as state_fixtures

from aiomql_engine.autonomous_plans import DecisionKey
from aiomql_engine.autonomous_research_gate import (
    ResearchEvent,
    ResearchGateReason as Reason,
    ResearchGateStatus as Status,
    check_research_event,
)
from aiomql_engine.autonomous_state import RiskHealth
from aiomql_engine.causal_replay import run_sma_replay
from aiomql_engine.historical_bars import HistoricalBar, HistoricalSeries, PriceBasis
from aiomql_engine.strategy_signals import SmaCrossoverParameters

at = research_fixtures.at
FRAME = research_fixtures.FRAME
TICK = timedelta(microseconds=1)


class AutonomousResearchGateTests(unittest.TestCase):
    def setUp(self):
        self.case = state_fixtures.AutonomousStateTests()
        self.case.setUp()

    def replay(self, *, batch=False, delay=False, short_window=3):
        arrivals = {7: 8} if batch else {7: 8, 8: 9} if delay else {}
        bars = tuple(
            HistoricalBar(
                symbol="EURUSD", timeframe=FRAME, price_basis=PriceBasis.BID,
                open_at=at(n - 1), close_at=at(n), available_at=at(arrivals.get(n, n)),
                open=Decimal(price), high=Decimal(price), low=Decimal(price), close=Decimal(price),
                provenance="synthetic replay",
            )
            for n, price in enumerate((5, 4, 3, 2, 1, 9, 7, 8, 6), start=1)
        )
        series = HistoricalSeries(symbol="EURUSD", timeframe=FRAME, price_basis=PriceBasis.BID, bars=bars)
        return run_sma_replay(
            series, SmaCrossoverParameters(short_window=short_window, long_window=5),
            start_at=at(6), end_at=at(9),
        )

    def event(self, replay, index, *, considered_at=None):
        step = replay.steps[index]
        return ResearchEvent(
            replay=replay, step_index=index, account_scope=self.case.ledger.scope.account_scope,
            considered_at=step.evaluated_at if considered_at is None else considered_at,
            key=DecisionKey(
                run_scope="synthetic-run", symbol=replay.symbol, timeframe=replay.timeframe,
                research_basis=replay.price_basis, parameters=replay.parameters,
                latest_close_at=step.latest_visible_bar_at,
            ),
        )

    def flat_state(self, minute, *, watermark=None, **changes):
        return self.case.state(
            portfolio=self.case.ledger.account(as_of=at(minute)),
            latest_considered_close_at=watermark, **changes,
        )

    def assert_gate(self, state, event, status, reason):
        result = check_research_event(state, event)
        self.assertEqual((result.status, result.reason), (status, reason))
        return result

    def test_first_and_next_events_allow_at_exact_availability_including_batched_gap(self):
        replay = self.replay()
        self.assert_gate(self.flat_state(6), self.event(replay, 0), Status.ALLOW, Reason.ELIGIBLE)
        self.assert_gate(self.flat_state(7, watermark=at(6)), self.event(replay, 1),
                         Status.ALLOW, Reason.ELIGIBLE)
        batch = self.replay(batch=True)
        self.assertEqual(batch.steps[1].newly_available_bar_count, 2)
        self.assert_gate(self.flat_state(8, watermark=at(6)), self.event(batch, 1),
                         Status.ALLOW, Reason.ELIGIBLE)

    def test_duplicate_older_and_skipped_replay_batch_are_distinguished(self):
        replay = self.replay()
        state = self.flat_state(8, watermark=at(7))
        for index in (0, 1):
            with self.subTest(index=index):
                event = self.event(replay, index, considered_at=at(8))
                self.assert_gate(state, event, Status.SKIP, Reason.DUPLICATE_OR_OLDER_CLOSE)
        self.assert_gate(replace(state, latest_considered_close_at=at(6)), self.event(replay, 2),
                         Status.DEFER, Reason.MISSING_PREDECESSOR)

    def test_close_time_does_not_substitute_for_causal_availability(self):
        replay = self.replay(delay=True)
        state = self.flat_state(7, watermark=at(6))
        event = self.event(replay, 1, considered_at=at(8) - TICK)
        self.assertLess(event.key.latest_close_at, event.considered_at)
        self.assert_gate(state, event, Status.SKIP, Reason.NOT_AVAILABLE)

    def test_pending_open_defers_next_event_even_with_flat_portfolio(self):
        pending = self.case.scenario()
        state = self.case.state(pending=pending)
        self.assertIsNone(state.portfolio.position)
        self.assertFalse(state.verified_flat)
        self.assert_gate(state, self.event(self.replay(), 1), Status.DEFER, Reason.PENDING_SCENARIO)

    def test_settlement_horizon_is_inclusive_only_after_pending_is_cleared(self):
        pending = self.case.scenario()
        replay = self.replay()
        horizon = pending.settlement_horizon
        event = self.event(replay, 2)
        self.assertEqual(event.considered_at, horizon)
        self.assert_gate(self.case.state(pending=pending, as_of=horizon), event,
                         Status.DEFER, Reason.PENDING_SCENARIO)
        settled = self.flat_state(8, watermark=at(7), last_settled_horizon=horizon)
        self.assert_gate(settled, event, Status.ALLOW, Reason.ELIGIBLE)
        earlier = self.event(replay, 1, considered_at=horizon)
        self.assert_gate(replace(settled, latest_considered_close_at=at(6)), earlier,
                         Status.SKIP, Reason.BEFORE_SETTLEMENT)

    def test_unknown_and_breach_risk_both_block_consideration(self):
        event = self.event(self.replay(), 0)
        for health, reason in ((RiskHealth.UNKNOWN, Reason.RISK_UNKNOWN), (RiskHealth.BREACH, Reason.RISK_BREACH)):
            with self.subTest(health=health):
                self.assert_gate(self.flat_state(6, risk_health=health), event, Status.DEFER, reason)

    def test_wrong_run_instrument_account_and_stream_scope_reject(self):
        event = self.event(self.replay(), 0)
        state = self.flat_state(6)
        for changed in (
            replace(event, key=replace(event.key, run_scope="other-run")),
            replace(event, key=replace(event.key, symbol="GBPUSD")),
            replace(event, account_scope="other-account"),
            replace(event, key=replace(event.key, timeframe=2 * FRAME)),
            replace(event, key=replace(event.key, parameters=SmaCrossoverParameters(short_window=2, long_window=5))),
        ):
            with self.subTest(event=changed.key):
                self.assert_gate(state, changed, Status.SKIP, Reason.SCOPE_MISMATCH)
        pending = self.case.state(pending=self.case.scenario())
        self.assert_gate(pending, self.event(self.replay(short_window=2), 1), Status.SKIP, Reason.SCOPE_MISMATCH)

    def test_known_position_is_supported_and_a68_observation_and_cutoff_are_enforced(self):
        ledger = self.case.ledger
        mark = ledger.mark(observed_at=at(8))
        portfolio = ledger.account((ledger.opening,), as_of=at(8), mark=mark)
        state = self.case.state(portfolio=portfolio, latest_considered_close_at=at(7))
        self.assertFalse(state.verified_flat)
        event = self.event(self.replay(), 2)
        self.assert_gate(state, event, Status.ALLOW, Reason.ELIGIBLE)
        stale = copy(state)
        object.__setattr__(stale, "portfolio_observed_at", mark.available_at - TICK)
        self.assert_gate(stale, event, Status.DEFER, Reason.PORTFOLIO_UNAVAILABLE)
        later = replace(state, as_of=at(9), latest_considered_close_at=at(8))
        self.assert_gate(later, self.event(self.replay(), 3), Status.DEFER, Reason.PORTFOLIO_UNAVAILABLE)

    def test_result_is_immutable_deterministic_and_gate_has_no_side_effects(self):
        state = self.flat_state(7, watermark=at(6))
        event = self.event(self.replay(), 1)
        snapshot = repr(state)
        forbidden = AssertionError("Unexpected evaluation, simulation, or I/O")
        with (
            patch("builtins.open", side_effect=forbidden),
            patch("os.scandir", side_effect=forbidden),
            patch("socket.socket", side_effect=forbidden),
            patch("sqlite3.connect", side_effect=forbidden),
            patch("aiomql_engine.causal_replay.evaluate_sma_crossover", side_effect=forbidden),
            patch("aiomql_engine.autonomous_intent_bridge.build_autonomous_intent", side_effect=forbidden),
            patch("aiomql_engine.simulated_fills.simulate_fill", side_effect=forbidden),
            patch("aiomql_engine.simulated_portfolio.account_portfolio", side_effect=forbidden),
        ):
            result = self.assert_gate(state, event, Status.ALLOW, Reason.ELIGIBLE)
            self.assertEqual(check_research_event(state, event), result)
        self.assertEqual(repr(state), snapshot)
        self.assertEqual(state.latest_considered_close_at, at(6))
        self.assertTrue(result.simulation_only)
        self.assertFalse(result.broker_execution_authorized)
        with self.assertRaises(FrozenInstanceError):
            result.status = Status.SKIP
