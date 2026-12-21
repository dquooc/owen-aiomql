"""Focused controller-state fixtures over accepted offline records."""

from copy import copy
from dataclasses import FrozenInstanceError, replace
from datetime import timedelta, timezone
from decimal import Decimal
import unittest
from unittest.mock import patch

import test_autonomous_intent_bridge as intent_fixtures
import test_simulated_portfolio as portfolio_fixtures

from aiomql_engine.autonomous_intent_bridge import build_autonomous_intent
from aiomql_engine.autonomous_plans import StopRole
from aiomql_engine.autonomous_state import AutonomousState, ControllerPhase, PendingScenario, RiskHealth
from aiomql_engine.simulated_fills import FillWindow
from aiomql_engine.simulated_portfolio import AccountingAction

TICK = timedelta(microseconds=1)


class AutonomousStateTests(unittest.TestCase):
    def setUp(self):
        self.ledger = portfolio_fixtures.PortfolioAccountingTests()
        self.ledger.setUp()
        self.scenarios = intent_fixtures.AutonomousIntentBridgeTests()
        self.scenarios.setUp()

    def scenario(self, *, close=False, at_support_floor=False):
        capture = self.scenarios.capture(sell=close, close=close, at_support_floor=at_support_floor)
        intent = build_autonomous_intent(capture)
        proposed_at = capture.candidate.proposed_at
        horizon = proposed_at + 2 * self.ledger.frame
        return PendingScenario(
            capture=capture, intent_result=intent,
            window=FillWindow(start_at=proposed_at, end_at=horizon),
            costs=self.ledger.opening.outcome.costs,
            accounting_action=AccountingAction.CLOSE if close else AccountingAction.OPEN,
            proposed_at=proposed_at, settlement_horizon=horizon,
        )

    def state(self, *, portfolio=None, pending=None, **changes):
        if pending is not None:
            portfolio = pending.candidate.portfolio_before
        elif portfolio is None:
            portfolio = self.ledger.account()
        outcomes = tuple(item.outcome for item in portfolio.processed_fills)
        considered = [outcome.intent.latest_visible_bar_at for outcome in outcomes]
        if pending is not None:
            considered.append(pending.candidate.key.latest_close_at)
        values = dict(
            run_scope="synthetic-run", symbol=portfolio.symbol, account_scope=portfolio.account_scope,
            portfolio=portfolio, portfolio_observed_at=portfolio.as_of, portfolio_available_at=portfolio.as_of,
            latest_considered_close_at=max(considered, default=None),
            last_settled_horizon=max((outcome.window.end_at for outcome in outcomes), default=None),
            risk_health=RiskHealth.KNOWN, as_of=portfolio.as_of, provenance="synthetic controller state",
            pending=pending,
        )
        if pending is not None:
            values.update(run_scope=pending.candidate.key.run_scope,
                          portfolio_observed_at=pending.candidate.portfolio_observed_at,
                          portfolio_available_at=pending.candidate.portfolio_available_at)
        return AutonomousState(**(values | changes))

    def test_initial_known_flat_uses_authoritative_ledger_and_permits_prior_observation(self):
        portfolio = self.ledger.account()
        initial_at = portfolio.scope.initial_at
        state = self.state(portfolio=portfolio, portfolio_observed_at=initial_at - TICK,
                           portfolio_available_at=initial_at)
        self.assertIs(state.portfolio, portfolio)
        self.assertIs(state.processed_fills, portfolio.processed_fills)
        self.assertEqual((state.processed_fills, state.phase), ((), ControllerPhase.SETTLED))
        self.assertTrue(state.verified_flat)
        self.assertIsNone(state.latest_considered_close_at)
        self.assertIsNone(state.last_settled_horizon)
        self.assertFalse(replace(state, risk_health=RiskHealth.UNKNOWN).verified_flat)
        self.assertFalse(replace(state, as_of=state.as_of + TICK).verified_flat)

    def test_known_position_preserves_actual_fill_and_scope(self):
        portfolio = self.ledger.account((self.ledger.opening,), mark=self.ledger.mark())
        state = self.state(portfolio=portfolio)
        self.assertIs(state.portfolio.position, portfolio.position)
        self.assertIs(state.processed_fills[0], self.ledger.opening)
        self.assertEqual((state.symbol, state.account_scope), (portfolio.symbol, portfolio.account_scope))
        self.assertIs(state.risk_health, RiskHealth.KNOWN)
        self.assertFalse(state.verified_flat)
        unvalued = self.ledger.account((self.ledger.opening,))
        self.assertIs(self.state(portfolio=unvalued, risk_health=RiskHealth.BREACH).risk_health, RiskHealth.BREACH)
        with self.assertRaises(ValueError):
            self.state(portfolio=unvalued)
        with self.assertRaises(ValueError):
            replace(state, account_scope="other-account")

    def test_pending_open_preserves_intent_and_is_never_verified_flat(self):
        pending = self.scenario()
        state = self.state(pending=pending)
        self.assertIs(state.pending, pending)
        self.assertIs(pending.candidate, pending.capture.candidate)
        self.assertIs(pending.intent, pending.intent_result.intent)
        self.assertIs(pending.candidate.stop_role, StopRole.OPEN_PROTECTIVE)
        self.assertIsNone(state.portfolio.position)
        self.assertIs(state.phase, ControllerPhase.PENDING)
        self.assertFalse(state.verified_flat)
        self.assertEqual(state.processed_fills, ())
        self.assertEqual(state.latest_considered_close_at, pending.candidate.key.latest_close_at)

    def test_pending_close_uses_full_quantity_and_scoped_costs(self):
        pending = self.scenario(close=True)
        state = self.state(pending=pending)
        self.assertIs(pending.accounting_action, AccountingAction.CLOSE)
        self.assertIs(pending.candidate.stop_role, StopRole.CLOSE_ASSESSMENT)
        self.assertEqual(pending.intent.volume, state.portfolio.position.volume)
        self.assertEqual(len(state.processed_fills), 1)
        self.assertEqual(state.processed_fills[0].outcome.protective_stop, Decimal("1.09"))
        with self.assertRaises(ValueError):
            replace(pending, accounting_action=AccountingAction.OPEN)
        with self.assertRaises(ValueError):
            replace(pending, costs=replace(pending.costs, commission_currency="EUR"))

    def test_mismatched_candidate_intent_volume_and_run_are_rejected(self):
        pending = self.scenario(close=True)
        other = self.scenario()
        reformatted = copy(pending.intent)
        proposal = replace(pending.intent.proposal, volume=Decimal("0.0900"))
        object.__setattr__(reformatted, "proposal", proposal)
        shifted = copy(pending.intent)
        shifted_time = pending.proposed_at.astimezone(timezone(self.ledger.frame))
        shifted_proposal = copy(pending.intent.proposal)
        object.__setattr__(shifted_proposal, "proposed_at", shifted_time)
        object.__setattr__(shifted, "proposal", shifted_proposal)
        for intent_result in (
            replace(pending.intent_result, candidate=other.candidate),
            replace(pending.intent_result, intent=other.intent),
            replace(pending.intent_result, intent=reformatted),
            replace(pending.intent_result, intent=shifted),
        ):
            with self.subTest(intent_result=intent_result.intent.direction), self.assertRaises(ValueError):
                replace(pending, intent_result=intent_result)
        with self.assertRaises(ValueError):
            replace(self.state(pending=pending), run_scope="other-run")

    def test_invalid_proposal_horizon_watermark_and_multiple_pending_reject(self):
        pending = self.scenario(close=True)
        state = self.state(pending=pending)
        for changes in (
            {"proposed_at": pending.proposed_at - TICK},
            {"settlement_horizon": pending.proposed_at},
            {"window": replace(pending.window, end_at=pending.window.end_at + TICK)},
        ):
            with self.subTest(changes=tuple(changes)), self.assertRaises(ValueError):
                replace(pending, **changes)
        for changes in (
            {"pending": (pending, pending)},
            {"as_of": pending.settlement_horizon + TICK},
            {"latest_considered_close_at": state.latest_considered_close_at - TICK},
            {"last_settled_horizon": state.last_settled_horizon - TICK},
            {"last_settled_horizon": state.as_of + TICK},
            {"as_of": state.as_of.astimezone(timezone(self.ledger.frame))},
        ):
            with self.subTest(changes=tuple(changes)), self.assertRaises(ValueError):
                replace(state, **changes)
        self.assertIs(replace(state, as_of=pending.settlement_horizon).phase, ControllerPhase.PENDING)

    def test_a68_support_floor_rejects_backdated_observation_and_future_fills(self):
        marked = self.ledger.account((self.ledger.opening,), mark=self.ledger.mark())
        closed = self.ledger.account((self.ledger.opening, self.ledger.close_long()))
        for portfolio, floor in ((marked, marked.mark.available_at),
                                 (closed, closed.processed_fills[-1].outcome.window.end_at)):
            with self.subTest(valuation=portfolio.valuation_status):
                state = self.state(portfolio=portfolio, portfolio_observed_at=floor)
                self.assertEqual(state.portfolio_observed_at, floor)
                with self.assertRaises(ValueError):
                    replace(state, portfolio_observed_at=floor - TICK)
        incomplete = copy(closed)
        object.__setattr__(incomplete, "as_of", closed.processed_fills[-1].outcome.window.end_at - TICK)
        with self.assertRaises(ValueError):
            self.state(portfolio=incomplete)
        self.assertIs(self.state(pending=self.scenario(close=True, at_support_floor=True)).phase,
                      ControllerPhase.PENDING)

    def test_state_and_pending_are_immutable_and_deterministic(self):
        pending = self.scenario()
        state = self.state(pending=pending)
        self.assertEqual(state, replace(state))
        self.assertEqual(hash(state), hash(replace(state)))
        self.assertEqual((state.schema_version, pending.schema_version), (1, 1))
        self.assertTrue(state.simulation_only and pending.simulation_only)
        self.assertFalse(state.broker_execution_authorized or pending.broker_execution_authorized)
        with self.assertRaises(FrozenInstanceError):
            state.pending = None
        with self.assertRaises(FrozenInstanceError):
            pending.settlement_horizon = pending.proposed_at

    def test_state_validation_has_no_io_new_assessment_or_fill(self):
        pending = self.scenario(close=True)
        forbidden = AssertionError("Unexpected external I/O or new simulation operation")
        with (
            patch("builtins.open", side_effect=forbidden),
            patch("os.scandir", side_effect=forbidden),
            patch("socket.socket", side_effect=forbidden),
            patch("sqlite3.connect", side_effect=forbidden),
            patch("subprocess.Popen", side_effect=forbidden),
            patch("aiomql_engine.autonomous_intent_bridge.assess_candidate_risk", side_effect=forbidden),
            patch("aiomql_engine.simulated_fills.simulate_fill", side_effect=forbidden),
            patch("aiomql_engine.simulated_portfolio.account_portfolio", side_effect=forbidden),
        ):
            state = self.state(pending=replace(pending))
        self.assertFalse(state.broker_execution_authorized)
        self.assertIs(state.pending.intent, pending.intent)

    def test_chi_xac_minh_a64_mot_lan(self):
        from aiomql_engine import autonomous_intent_bridge as bridge
        from aiomql_engine import autonomous_state as state
        from aiomql_engine import simulated_intents as intents

        pending = self.scenario()
        for ten, tao in (("PendingScenario", lambda: replace(pending)),
                         ("AutonomousState", lambda: self.state(pending=pending))):
            with (
                self.subTest(duong=ten),
                patch.object(state, "build_autonomous_intent", create=True,
                             wraps=bridge.build_autonomous_intent) as tao_cu,
                patch.object(bridge, "build_autonomous_intent", wraps=bridge.build_autonomous_intent) as tao_moi,
                patch.object(bridge, "build_simulated_intent", wraps=bridge.build_simulated_intent) as tao_a64,
                patch.object(intents, "evaluate_risk", wraps=intents.evaluate_risk) as danh_gia,
            ):
                tao()
                self.assertEqual((tao_cu.call_count + tao_moi.call_count, tao_a64.call_count,
                                  danh_gia.call_count), (0, 0, 1))

    def test_tu_choi_intent_hop_le_khac_nguon(self):
        pending = self.scenario()
        khac = replace(pending.capture, research_provenance="nguon-khac")
        intent = build_autonomous_intent(khac).intent
        with self.assertRaises(ValueError):
            replace(pending, intent_result=replace(pending.intent_result, intent=intent))

    def test_tu_choi_bang_chung_va_quyet_dinh_bi_doi(self):
        pending = self.scenario()
        result = pending.intent_result
        with self.assertRaises(ValueError):
            replace(pending, intent_result=replace(result, risk_decision=copy(result.risk_decision)))
        volume = pending.intent.volume
        object.__setattr__(pending.intent.proposal, "volume", volume.quantize(Decimal("0.00000000")))
        with self.assertRaises(ValueError):
            replace(pending)
        pending = self.scenario()
        object.__setattr__(pending.intent.evidence, "proposal_provenance", "gia")
        with self.assertRaises(ValueError):
            self.state(pending=pending)

    def test_tu_choi_sai_cau_truc_va_co_mo_phong(self):
        pending = self.scenario()
        for obj, field, value in (
            (pending.intent_result, "simulation_only", 1),
            (pending.intent_result, "broker_execution_authorized", True),
            (pending.capture, "assessment", object()),
            (pending.capture, "_input_snapshot", ()),
            (pending.intent, "evidence", None),
        ):
            with self.subTest(truong=field):
                original = getattr(obj, field)
                object.__setattr__(obj, field, value)
                with self.assertRaises(ValueError):
                    replace(pending)
                object.__setattr__(obj, field, original)
