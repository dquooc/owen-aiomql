"""Exercise the risk bridge with accepted A74, A77.2a and A63 inputs."""

from copy import copy
from dataclasses import FrozenInstanceError, replace
from datetime import timedelta
from decimal import Decimal, Inexact, ROUND_UP, localcontext
import unittest
from unittest.mock import patch

import test_autonomous_plans as candidate_fixtures

from aiomql_engine.autonomous_account_state import SimulationRiskBudget, derive_account_state
from aiomql_engine.autonomous_risk_bridge import RiskBridgeReason, assess_candidate_risk
from aiomql_engine.autonomous_plans import TradeAction
from aiomql_engine.risk_evaluation import RiskPolicy, RiskReason, RiskStatus, evaluate_risk
from aiomql_engine.simulation_exposure import ExposureStatus, derive_exposure
from aiomql_engine.strategy_signals import Signal

D = Decimal
TICK = timedelta(microseconds=1)


class AutonomousRiskBridgeTests(unittest.TestCase):
    def setUp(self):
        self.case = candidate_fixtures.AutonomousPlanTests()
        self.case.setUp()

    def inputs(self, *, sell=False, close=False, budget="200", at_support_floor=False):
        candidate = self.case.candidate(sell=sell, close=close)
        portfolio = candidate.portfolio_before
        now = candidate.proposed_at
        if at_support_floor:
            support = portfolio.processed_fills[-1].outcome.window.end_at
            candidate = replace(candidate, portfolio_observed_at=support, portfolio_available_at=support)
        evidence = dict(
            instrument=portfolio.scope.instrument,
            instrument_available_at=portfolio.scope.instrument.observed_at,
            assessed_at=now,
            portfolio_observed_at=candidate.portfolio_observed_at,
            portfolio_available_at=candidate.portfolio_available_at,
            max_mark_age=candidate_fixtures.FRAME,
            provenance="synthetic exposure",
        )
        exposure = derive_exposure(portfolio, pending_clear=True, **evidence)
        budget = SimulationRiskBudget(
            scope=portfolio.scope, available_risk_budget=D(budget),
            observed_at=now, available_at=now, valid_until=now,
        )
        max_account_age = candidate_fixtures.FRAME
        state = derive_account_state(
            portfolio=portfolio, exposure=exposure, budget=budget,
            decision_at=now, max_account_age=max_account_age,
        )
        policy = RiskPolicy(
            max_trade_risk=D("500"), max_trade_fraction=D("0.1"),
            max_total_risk=D("500"), max_signal_age=candidate_fixtures.FRAME,
        )
        return dict(candidate=candidate, account_state=state, instrument=exposure.instrument,
                    policy=policy, max_account_age=max_account_age)

    def test_open_buy_and_sell_keep_the_candidate_unsized_and_use_direct_a63(self):
        for sell, action, signal in (
            (False, TradeAction.OPEN_LONG, Signal.BUY),
            (True, TradeAction.OPEN_SHORT, Signal.SELL),
        ):
            with self.subTest(action=action):
                args = self.inputs(sell=sell)
                result = assess_candidate_risk(**args)
                candidate, account = args["candidate"], args["account_state"].account
                self.assertEqual(result.status, RiskStatus.APPROVED_FOR_SIMULATION)
                self.assertIs(result.approved_candidate, candidate)
                self.assertEqual((candidate.action, candidate.research.signal), (action, signal))
                self.assertIsNone(candidate.desired_close_volume)
                self.assertIsNone(result.close_allocation_cap)
                self.assertIs(result.effective_account, account)
                expected = evaluate_risk(
                    trade=candidate.trade, account=account, instrument=args["instrument"],
                    policy=args["policy"], assessed_at=candidate.proposed_at,
                )
                self.assertEqual(result.risk_decision, expected)
                self.assertEqual(result.risk_decision.simulation_volume.as_tuple(),
                                 expected.simulation_volume.as_tuple())

    def test_a63_rejections_survive_for_open_and_close(self):
        open_args = self.inputs(budget="0")
        close_args = self.inputs(sell=True, close=True)
        policy = replace(close_args["policy"], max_total_risk=close_args["account_state"].account.existing_risk)
        for args, reason in (
            (open_args, RiskReason.NO_RISK_BUDGET),
            (close_args | {"policy": policy}, RiskReason.TOTAL_RISK_LIMIT),
        ):
            with self.subTest(reason=reason):
                result = assess_candidate_risk(**args)
                self.assertEqual((result.status, result.reason, result.risk_decision.reason),
                                 (RiskStatus.REJECTED, RiskBridgeReason.A63_REJECTED, reason))
                self.assertIsNone(result.approved_candidate)
                self.assertIsNone(result.risk_decision.simulation_volume)

    def test_full_close_budget_cap_preserves_position_and_original_exposure(self):
        for sell in (True, False):
            with self.subTest(sell=sell):
                args = self.inputs(sell=sell, close=True)
                original = args["account_state"].account
                candidate = args["candidate"]
                result = assess_candidate_risk(**args)
                self.assertEqual(result.status, RiskStatus.APPROVED_FOR_SIMULATION)
                self.assertIs(result.approved_candidate, candidate)
                self.assertIs(candidate.desired_close_volume, candidate.portfolio_before.position.volume)
                self.assertEqual(result.risk_decision.simulation_volume, candidate.desired_close_volume)
                self.assertEqual(result.close_allocation_cap, D("90"))
                self.assertEqual(result.effective_account.available_risk_budget, D("90"))
                self.assertEqual(original.available_risk_budget, D("200"))
                self.assertIs(result.effective_account.existing_risk, original.existing_risk)
                self.assertGreater(result.risk_decision.projected_total_risk, result.risk_decision.trade_risk)

    def test_undersized_close_is_rejected_without_changing_a63_volume(self):
        args = self.inputs(sell=True, close=True, budget="89.999999999999999999")
        result = assess_candidate_risk(**args)
        self.assertEqual((result.status, result.reason),
                         (RiskStatus.REJECTED, RiskBridgeReason.CLOSE_VOLUME_MISMATCH))
        self.assertIsNone(result.approved_candidate)
        self.assertEqual(result.risk_decision.status, RiskStatus.APPROVED_FOR_SIMULATION)
        self.assertEqual(result.risk_decision.simulation_volume.as_tuple(), D(".08").as_tuple())
        self.assertIs(result.effective_account, args["account_state"].account)

    def test_rejects_inconsistent_candidate_account_and_instrument(self):
        args = self.inputs(sell=True, close=True)
        state, instrument = args["account_state"], args["instrument"]
        wrong_quantity = copy(args["candidate"])
        object.__setattr__(wrong_quantity, "desired_close_volume", D(".08"))
        for changes in (
            {"candidate": wrong_quantity},
            {"account_state": self.inputs(sell=True, close=True)["account_state"]},
            {"account_state": replace(state, account=replace(state.account, currency="EUR"))},
            {"account_state": replace(state, account=replace(state.account, available_risk_budget=D(201)))},
            {"instrument": replace(instrument, volume_step=D(".02"))},
            {"instrument": replace(instrument, observed_at=instrument.observed_at + TICK)},
        ):
            with self.subTest(changes=tuple(changes)):
                result = assess_candidate_risk(**(args | changes))
                self.assertEqual((result.status, result.reason),
                                 (RiskStatus.REJECTED, RiskBridgeReason.INVALID_BINDING))
                self.assertIsNone(result.approved_candidate)
                self.assertIsNone(result.risk_decision)

    def test_missing_or_unknown_exposure_fails_closed(self):
        args = self.inputs()
        state = args["account_state"]
        unknown = replace(state.exposure, pending_clear=None)
        self.assertIs(unknown.status, ExposureStatus.UNKNOWN)
        for exposure in (None, unknown):
            with self.subTest(exposure=type(exposure).__name__):
                result = assess_candidate_risk(**(args | {"account_state": replace(state, exposure=exposure)}))
                self.assertEqual(result.reason, RiskBridgeReason.INVALID_BINDING)
                self.assertIsNone(result.risk_decision)

    def test_a68_support_and_publication_boundaries_are_preserved(self):
        args = self.inputs(sell=True, close=True, at_support_floor=True)
        candidate, state = args["candidate"], args["account_state"]
        self.assertEqual(assess_candidate_risk(**args).status, RiskStatus.APPROVED_FOR_SIMULATION)
        early_candidate = copy(candidate)
        object.__setattr__(early_candidate, "portfolio_observed_at", candidate.portfolio_observed_at - TICK)
        for changes in (
            {"candidate": early_candidate},
            {"account_state": replace(state, available_at=candidate.proposed_at + TICK)},
            {"max_account_age": candidate_fixtures.FRAME - TICK},
        ):
            with self.subTest(changes=tuple(changes)):
                self.assertEqual(assess_candidate_risk(**(args | changes)).reason, RiskBridgeReason.INVALID_BINDING)

    def test_exact_decimal_volume_and_immutable_result(self):
        args = self.inputs(budget="29.999999999999999999")
        with localcontext() as context:
            context.prec = 2
            context.rounding = ROUND_UP
            context.traps[Inexact] = True
            flags = dict(context.flags)
            result = assess_candidate_risk(**args)
            self.assertEqual(dict(context.flags), flags)
        self.assertEqual(result.risk_decision.simulation_volume.as_tuple(), D(".02").as_tuple())
        self.assertTrue(result.simulation_only)
        self.assertFalse(result.broker_execution_authorized)
        with self.assertRaises(FrozenInstanceError):
            result.approved_candidate = None

    def test_uses_the_unmodified_a63_decision_without_io_or_intent_generation(self):
        args = self.inputs(sell=True, close=True)
        decisions = []

        def capture(**inputs):
            decision = evaluate_risk(**inputs)
            decisions.append(decision)
            return decision

        forbidden = AssertionError("Unexpected I/O or intent generation")
        with (
            patch("builtins.open", side_effect=forbidden),
            patch("os.scandir", side_effect=forbidden),
            patch("socket.socket", side_effect=forbidden),
            patch("sqlite3.connect", side_effect=forbidden),
            patch("subprocess.Popen", side_effect=forbidden),
            patch("aiomql_engine.simulated_intents.build_simulated_intent", side_effect=forbidden),
            patch("aiomql_engine.autonomous_risk_bridge.evaluate_risk", side_effect=capture) as evaluator,
        ):
            result = assess_candidate_risk(**args)
        evaluator.assert_called_once()
        self.assertIs(result.risk_decision, decisions[0])
        self.assertIs(evaluator.call_args.kwargs["instrument"], args["instrument"])
        self.assertIs(evaluator.call_args.kwargs["policy"], args["policy"])
