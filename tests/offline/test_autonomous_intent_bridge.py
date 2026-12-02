"""Focused tests over real A74, A77.2b, A63 and A64 records."""

from copy import copy
from dataclasses import FrozenInstanceError, replace
from datetime import timedelta
from decimal import Decimal, Inexact, localcontext
import unittest
from unittest.mock import patch

import test_autonomous_risk_bridge as fixtures

from aiomql_engine.autonomous_intent_bridge import CapturedRiskAssessment, build_autonomous_intent
from aiomql_engine.autonomous_plans import StopRole, TradeAction
from aiomql_engine.risk_evaluation import RiskStatus
from aiomql_engine.simulated_intents import build_simulated_intent
from aiomql_engine.simulation_exposure import ExposureStatus
from aiomql_engine.strategy_signals import Signal

D = Decimal
TICK = timedelta(microseconds=1)


class AutonomousIntentBridgeTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.AutonomousRiskBridgeTests()
        self.case.setUp()

    def capture(self, **kwargs):
        return CapturedRiskAssessment(
            **self.case.inputs(**kwargs), research_provenance="synthetic research source",
        )

    def test_open_long_and_short_preserve_exact_trade_and_provenance(self):
        for sell, action, signal in (
            (False, TradeAction.OPEN_LONG, Signal.BUY),
            (True, TradeAction.OPEN_SHORT, Signal.SELL),
        ):
            with self.subTest(action=action):
                capture = self.capture(sell=sell)
                result = build_autonomous_intent(capture)
                candidate, intent = result.candidate, result.intent
                self.assertIs(candidate, capture.candidate)
                self.assertEqual((candidate.action, candidate.stop_role, intent.direction),
                                 (action, StopRole.OPEN_PROTECTIVE, signal))
                self.assertIs(intent.proposal.trade, candidate.trade)
                self.assertIs(intent.research_decision, candidate.research)
                self.assertIs(intent.entry, candidate.trade.entry)
                self.assertIs(intent.protective_stop, candidate.trade.stop)
                self.assertIs(intent.evidence.account, capture.assessment.effective_account)
                self.assertIs(intent.evidence.instrument, capture.instrument)
                self.assertIs(intent.evidence.policy, capture.policy)
                self.assertEqual(intent.research_provenance, capture.research_provenance)
                self.assertEqual(intent.evidence.proposal_provenance, candidate.provenance)
                self.assertEqual(intent.volume_units, candidate.portfolio_before.scope.volume_units)
                self.assertEqual(intent.proposed_at, capture.assessment.risk_decision.assessed_at)

    def test_close_full_keeps_assessment_stop_scoped_to_close_and_uses_effective_budget(self):
        capture = self.capture(sell=True, close=True)
        position = capture.candidate.portfolio_before.position
        opening = capture.candidate.portfolio_before.processed_fills[0].outcome.intent
        original_stop = opening.protective_stop
        result = build_autonomous_intent(capture)
        self.assertEqual(result.candidate.action, TradeAction.CLOSE_FULL)
        self.assertEqual(result.candidate.stop_role, StopRole.CLOSE_ASSESSMENT)
        self.assertIs(result.candidate.portfolio_before.position, position)
        self.assertEqual(result.intent.volume, position.volume)
        self.assertIs(result.intent.protective_stop, capture.candidate.trade.stop)
        self.assertIs(opening.protective_stop, original_stop)
        self.assertNotEqual(result.intent.protective_stop, original_stop)
        self.assertEqual(result.intent.evidence.account.available_risk_budget, D("90"))
        self.assertEqual(capture.account_state.account.available_risk_budget, D("200"))

    def test_rejected_risk_and_undersized_close_yield_no_intent(self):
        rejected = self.capture(budget="0")
        undersized = self.capture(sell=True, close=True, budget="89.999999999999999999")
        self.assertIs(rejected.assessment.risk_decision.status, RiskStatus.REJECTED)
        self.assertIs(undersized.assessment.risk_decision.status, RiskStatus.APPROVED_FOR_SIMULATION)
        for capture in (rejected, undersized):
            with self.subTest(reason=capture.assessment.reason):
                self.assertIs(capture.assessment.status, RiskStatus.REJECTED)
                self.assertIsNone(build_autonomous_intent(capture))

    def test_standalone_results_and_changed_capture_evidence_are_rejected(self):
        capture = self.capture()
        self.assertIsNone(build_autonomous_intent(capture.assessment))
        with self.assertRaises(TypeError):
            replace(capture, assessment=capture.assessment)
        for name, value in (
            ("instrument", replace(capture.instrument, valid_until=capture.instrument.valid_until + TICK)),
            ("policy", replace(capture.policy, max_signal_age=capture.policy.max_signal_age + TICK)),
            ("research_provenance", "other research source"),
        ):
            with self.subTest(field=name):
                changed = copy(capture)
                object.__setattr__(changed, name, value)
                self.assertIsNone(build_autonomous_intent(changed))

    def test_changed_stop_or_invalid_quantity_yield_no_intent(self):
        capture = self.capture()
        candidate = capture.candidate
        for volume in (D(0), capture.assessment.risk_decision.simulation_volume.quantize(D(".0000"))):
            with self.subTest(volume=volume):
                risk = copy(capture.assessment.risk_decision)
                object.__setattr__(risk, "simulation_volume", volume)
                changed = copy(capture)
                object.__setattr__(changed, "assessment", replace(capture.assessment, risk_decision=risk))
                self.assertIsNone(build_autonomous_intent(changed))
        changed_candidate = replace(candidate, trade=replace(candidate.trade, stop=D("1.0910")))
        changed = copy(capture)
        object.__setattr__(changed, "candidate", changed_candidate)
        object.__setattr__(changed, "assessment", replace(capture.assessment, approved_candidate=changed_candidate))
        self.assertIsNone(build_autonomous_intent(changed))

    def test_unknown_or_invalid_account_state_yields_no_intent(self):
        args = self.case.inputs()
        state = args["account_state"]
        unknown = replace(state.exposure, pending_clear=None)
        self.assertIs(unknown.status, ExposureStatus.UNKNOWN)
        for account_state in (None, replace(state, exposure=unknown), replace(state, available_at=state.available_at + TICK)):
            with self.subTest(account_state=type(account_state).__name__):
                capture = CapturedRiskAssessment(
                    **(args | {"account_state": account_state}), research_provenance="synthetic research source",
                )
                self.assertIsNone(build_autonomous_intent(capture))

    def test_a68_observation_floor_is_inclusive_and_early_observation_rejects(self):
        capture = self.capture(sell=True, close=True, at_support_floor=True)
        result = build_autonomous_intent(capture)
        self.assertEqual(result.intent.price_assumptions_at, capture.candidate.proposed_at)
        early = copy(capture.candidate)
        object.__setattr__(early, "portfolio_observed_at", early.portfolio_observed_at - TICK)
        self.assertIsNone(build_autonomous_intent(replace(capture, candidate=early)))

    def test_exact_decimal_volume_and_original_decision_preserve_identity(self):
        capture = self.capture(budget="29.999999999999999999")
        risk = capture.assessment.risk_decision
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            flags = dict(context.flags)
            result = build_autonomous_intent(capture)
            self.assertEqual(dict(context.flags), flags)
        self.assertIs(result.risk_decision, risk)
        self.assertIs(result.intent.volume, risk.simulation_volume)
        self.assertEqual(result.intent.volume.as_tuple(), D(".02").as_tuple())

    def test_conversion_is_immutable_deterministic_and_uses_a64_without_io(self):
        capture = self.capture(sell=True, close=True)
        expected = build_autonomous_intent(capture)
        forbidden = AssertionError("Unexpected I/O, reassessment, or fill")
        with (
            patch("builtins.open", side_effect=forbidden),
            patch("os.scandir", side_effect=forbidden),
            patch("socket.socket", side_effect=forbidden),
            patch("sqlite3.connect", side_effect=forbidden),
            patch("subprocess.Popen", side_effect=forbidden),
            patch("aiomql_engine.simulated_fills.simulate_fill", side_effect=forbidden),
            patch("aiomql_engine.autonomous_intent_bridge.assess_candidate_risk", side_effect=forbidden),
            patch("aiomql_engine.autonomous_intent_bridge.build_simulated_intent",
                  wraps=build_simulated_intent) as builder,
        ):
            result = build_autonomous_intent(capture)
        builder.assert_called_once()
        self.assertIs(builder.call_args.args[1], capture.assessment.risk_decision)
        self.assertEqual(expected, result)
        self.assertTrue(result.simulation_only)
        self.assertFalse(result.broker_execution_authorized)
        self.assertFalse(result.intent.broker_execution_authorized)
        with self.assertRaises(FrozenInstanceError):
            capture.policy = None
        with self.assertRaises(FrozenInstanceError):
            result.intent = None
