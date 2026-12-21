"""Exercise the full decision pipeline over accepted offline fixtures."""

from dataclasses import FrozenInstanceError, replace
from decimal import Decimal, Inexact, localcontext
import unittest
from unittest.mock import patch

import test_autonomous_candidate_adapter as fixtures
from aiomql_engine import autonomous_decision_pipeline as pipeline
from aiomql_engine.simulated_fills import FillWindow
from aiomql_engine.simulated_portfolio import AccountingAction

from aiomql_engine.autonomous_account_state import SimulationRiskBudget
from aiomql_engine.autonomous_candidate_adapter import adapt_research_event
from aiomql_engine.autonomous_decision_pipeline import DecisionPipelineReason as Reason, run_decision_pipeline
from aiomql_engine.autonomous_plans import StopRole, TradeAction
from aiomql_engine.autonomous_state import RiskHealth
from aiomql_engine.autonomous_risk_bridge import RiskBridgeReason
from aiomql_engine.risk_evaluation import RiskPolicy, RiskReason, RiskStatus
from aiomql_engine.simulation_exposure import ExposureStatus, derive_exposure
from aiomql_engine.strategy_signals import Signal

D = Decimal
FRAME = fixtures.FRAME
TICK = fixtures.TICK


class AutonomousDecisionPipelineTests(unittest.TestCase):
    def setUp(self):
        self.adapters = fixtures.AutonomousCandidateAdapterTests()
        self.adapters.setUp()

    def inputs(self, values=fixtures.entry_fixtures.BUY, *, position=None, budget="200"):
        args = self.adapters.inputs(values, position=position)
        candidate_result = adapt_research_event(**args)
        state = args["state"]
        now = state.as_of
        instrument = state.portfolio.scope.instrument
        exposure = derive_exposure(
            state.portfolio, instrument=instrument, instrument_available_at=instrument.observed_at,
            assessed_at=now, portfolio_observed_at=state.portfolio_observed_at,
            portfolio_available_at=state.portfolio_available_at, max_mark_age=FRAME,
            pending_clear=True, provenance="synthetic exposure",
        )
        available = SimulationRiskBudget(
            scope=state.portfolio.scope, available_risk_budget=D(budget),
            observed_at=now, available_at=now, valid_until=now,
        )
        policy = RiskPolicy(
            max_trade_risk=D("500"), max_trade_fraction=D("0.1"),
            max_total_risk=D("500"), max_signal_age=FRAME,
        )
        del args["provenance"]
        return dict(**args, candidate_result=candidate_result, exposure=exposure,
                    budget=available, instrument=instrument, risk_policy=policy,
                    decision_at=now, max_account_age=FRAME)

    def intent_for(self, args, action, direction, expected_stop):
        result = run_decision_pipeline(**args)
        self.assertIs(result.reason, Reason.INTENT_CREATED)
        candidate = args["candidate_result"].plan.candidate
        self.assertIs(result.intent_result.candidate, candidate)
        self.assertIs(result.capture.candidate, candidate)
        self.assertIs(result.risk_decision, result.capture.assessment.risk_decision)
        self.assertIs(result.risk_decision, result.intent_result.risk_decision)
        self.assertIs(result.intent.volume, result.risk_decision.simulation_volume)
        self.assertIs(result.intent.evidence.trade, candidate.trade)
        self.assertIs(result.intent.evidence.instrument, args["instrument"])
        self.assertIs(result.intent.evidence.policy, args["risk_policy"])
        self.assertEqual(result.intent.proposed_at, args["decision_at"])
        self.assertEqual((candidate.action, result.intent.direction), (action, direction))
        self.assertEqual(result.intent.protective_stop.as_tuple(), D(expected_stop).as_tuple())
        return result

    def test_flat_buy_yields_open_long_intent(self):
        args = self.inputs()
        result = self.intent_for(args, TradeAction.OPEN_LONG, Signal.BUY, "1.0911")
        self.assertIs(result.intent_result.candidate.stop_role, StopRole.OPEN_PROTECTIVE)
        self.assertEqual(result.intent.volume, D(".20"))

    def test_flat_sell_yields_open_short_intent(self):
        args = self.inputs(fixtures.entry_fixtures.SELL)
        result = self.intent_for(args, TradeAction.OPEN_SHORT, Signal.SELL, "1.1097")
        self.assertIs(result.intent_result.candidate.stop_role, StopRole.OPEN_PROTECTIVE)

    def test_long_sell_yields_full_close_intent(self):
        args = self.inputs(fixtures.exit_fixtures.LONG_EXIT, position=Signal.BUY)
        result = self.intent_for(args, TradeAction.CLOSE_FULL, Signal.SELL, "1.1100")
        self.assertIs(result.intent_result.candidate.stop_role, StopRole.CLOSE_ASSESSMENT)
        self.assertEqual(result.intent.volume, args["state"].portfolio.position.volume)
        self.assertEqual(result.intent.evidence.account.available_risk_budget, D("90"))
        self.assertEqual(args["state"].processed_fills[0].outcome.protective_stop, D("1.09"))

    def test_short_buy_yields_full_close_intent(self):
        args = self.inputs(fixtures.exit_fixtures.SHORT_EXIT, position=Signal.SELL)
        result = self.intent_for(args, TradeAction.CLOSE_FULL, Signal.BUY, "1.0908")
        self.assertIs(result.intent_result.candidate.stop_role, StopRole.CLOSE_ASSESSMENT)
        self.assertEqual(result.intent.volume, args["state"].portfolio.position.volume)
        self.assertEqual(args["state"].processed_fills[0].outcome.protective_stop, D("1.11"))

    def test_a63_rejection_keeps_original_decision_without_intent(self):
        result = run_decision_pipeline(**self.inputs(budget="0"))
        self.assertIs(result.reason, RiskBridgeReason.A63_REJECTED)
        self.assertIs(result.risk_decision, result.capture.assessment.risk_decision)
        self.assertEqual((result.risk_decision.status, result.risk_decision.reason),
                         (RiskStatus.REJECTED, RiskReason.NO_RISK_BUDGET))
        self.assertIsNone(result.intent)

    def test_undersized_close_never_yields_intent(self):
        args = self.inputs(fixtures.exit_fixtures.LONG_EXIT, position=Signal.BUY, budget="89.999999999999999999")
        result = run_decision_pipeline(**args)
        self.assertIs(result.reason, RiskBridgeReason.CLOSE_VOLUME_MISMATCH)
        self.assertIs(result.risk_decision.status, RiskStatus.APPROVED_FOR_SIMULATION)
        self.assertEqual(result.risk_decision.simulation_volume.as_tuple(), D(".08").as_tuple())
        self.assertIsNone(result.intent_result)
        self.assertIsNone(result.intent)

    def test_unknown_missing_or_unbound_account_evidence_yields_no_intent(self):
        args = self.inputs()
        unknown = replace(args["exposure"], pending_clear=None)
        self.assertIs(unknown.status, ExposureStatus.UNKNOWN)
        for changes in (
            {"exposure": unknown}, {"exposure": None},
            {"exposure": self.inputs()["exposure"]}, {"budget": None},
        ):
            with self.subTest(changes=tuple(changes)):
                result = run_decision_pipeline(**(args | changes))
                self.assertIs(result.reason, Reason.INVALID_ACCOUNT_EVIDENCE)
                self.assertIsNone(result.risk_decision)
                self.assertIsNone(result.intent)

    def test_pending_unknown_and_unvalidated_candidate_are_blocked(self):
        args = self.inputs()
        state, supplied = args["state"], args["candidate_result"]
        fixtures_state = self.adapters.gate.case
        pending_state = fixtures_state.state(pending=fixtures_state.scenario())
        candidate = supplied.plan.candidate
        forged = replace(candidate, trade=replace(candidate.trade, stop=D("1.0921")))
        forged_result = replace(supplied, plan=replace(supplied.plan, candidate=forged))
        for changes, reason in (
            ({"state": pending_state}, Reason.CONTROLLER_BLOCKED),
            ({"state": replace(state, risk_health=RiskHealth.UNKNOWN)}, Reason.CONTROLLER_BLOCKED),
            ({"state": replace(state, risk_health=RiskHealth.BREACH)}, Reason.CONTROLLER_BLOCKED),
            ({"state": replace(state, latest_considered_close_at=state.as_of)}, Reason.CANDIDATE_MISMATCH),
            ({"candidate_result": forged_result}, Reason.CANDIDATE_MISMATCH),
            ({"candidate_result": None}, Reason.NO_CANDIDATE),
            ({"candidate_result": self.inputs(("1.1",) * 6)["candidate_result"]}, Reason.NO_CANDIDATE),
        ):
            with self.subTest(reason=reason):
                result = run_decision_pipeline(**(args | changes))
                self.assertIs(result.reason, reason)
                self.assertIsNone(result.intent)
                self.assertIsNone(result.risk_decision)

    def test_future_stale_scoped_or_mismatched_provenance_is_rejected(self):
        args = self.inputs()
        now = args["decision_at"]
        future_budget = replace(args["budget"], available_at=now + TICK, valid_until=now + TICK)
        stale_budget = replace(args["budget"], observed_at=now - TICK,
                               available_at=now - TICK, valid_until=now - TICK)
        changed_instrument = replace(args["instrument"], valid_until=args["instrument"].valid_until + TICK)
        supplied = args["candidate_result"]
        for changes, reason in (
            ({"decision_at": now + TICK}, Reason.CANDIDATE_MISMATCH),
            ({"budget": future_budget}, Reason.INVALID_ACCOUNT_EVIDENCE),
            ({"budget": stale_budget}, Reason.INVALID_ACCOUNT_EVIDENCE),
            ({"instrument": changed_instrument}, RiskBridgeReason.INVALID_BINDING),
            ({"candidate_result": replace(supplied, provenance="unmatched label")}, Reason.CANDIDATE_MISMATCH),
        ):
            with self.subTest(changes=tuple(changes), reason=reason):
                result = run_decision_pipeline(**(args | changes))
                self.assertIs(result.reason, reason)
                self.assertIsNone(result.intent)
                self.assertIsNone(result.risk_decision)

    def test_exact_decimal_immutable_deterministic_provenance_and_no_io(self):
        args = self.inputs(budget="29.999999999999999999")
        before = repr(args["state"])
        forbidden = AssertionError("Unexpected I/O")
        with (
            patch("builtins.open", side_effect=forbidden),
            patch("os.scandir", side_effect=forbidden),
            patch("socket.socket", side_effect=forbidden),
            patch("sqlite3.connect", side_effect=forbidden),
            localcontext() as context,
        ):
            context.prec = 2
            context.traps[Inexact] = True
            flags = dict(context.flags)
            result = run_decision_pipeline(**args)
            self.assertEqual(result, run_decision_pipeline(**args))
            self.assertEqual(dict(context.flags), flags)
        self.assertEqual(result.intent.volume.as_tuple(), D(".02").as_tuple())
        self.assertIs(result.intent.volume, result.risk_decision.simulation_volume)
        self.assertEqual(result.intent.research_provenance, args["bid"].bars[-1].provenance)
        self.assertEqual(result.intent.evidence.proposal_provenance, args["candidate_result"].provenance)
        self.assertEqual(repr(args["state"]), before)
        self.assertTrue(result.simulation_only)
        self.assertFalse(result.broker_execution_authorized or result.intent.broker_execution_authorized)
        with self.assertRaises(FrozenInstanceError):
            result.intent_result = None

    def dieu_kien(self, args):
        now = args["decision_at"]
        return dict(window=FillWindow(start_at=now, end_at=now + FRAME),
                    costs=self.adapters.gate.case.ledger.opening.outcome.costs)

    def test_tao_cho_mo_va_dong_giu_nguyen_intent(self):
        for args, action in (
            (self.inputs(), AccountingAction.OPEN),
            (self.inputs(fixtures.exit_fixtures.LONG_EXIT, position=Signal.BUY), AccountingAction.CLOSE),
        ):
            state = args["state"]
            result = run_decision_pipeline(**args)
            params = self.dieu_kien(args)
            with patch.object(pipeline, "build_autonomous_intent", side_effect=AssertionError):
                pending = pipeline.tao_kich_ban_cho(state, result, **params)
            self.assertIs(pending.intent, result.intent)
            self.assertIs(pending.capture, result.capture)
            self.assertIs(pending.intent_result.risk_decision, result.risk_decision)
            self.assertIs(pending.accounting_action, action)
            self.assertIs(pending.window, params["window"])
            self.assertIs(pending.costs, params["costs"])
            self.assertEqual(pending.settlement_horizon, params["window"].end_at)
            self.assertIsNone(state.pending)
            attached = replace(state, pending=pending,
                               latest_considered_close_at=pending.candidate.key.latest_close_at)
            with patch.object(pipeline, "PendingScenario", side_effect=AssertionError):
                self.assertIsNone(pipeline.tao_kich_ban_cho(attached, result, **params))

    def test_khong_tao_cho_khi_bi_tu_choi_hoac_sai_trang_thai(self):
        args = self.inputs()
        state = args["state"]
        result = run_decision_pipeline(**args)
        params = self.dieu_kien(args)
        case = self.adapters.gate.case
        for current, supplied in (
            (state, run_decision_pipeline(**self.inputs(budget="0"))),
            (state, replace(result, reason=Reason.INTENT_REJECTED)),
            (state, replace(result, capture=None)),
            (case.state(pending=case.scenario()), result),
            (replace(state, risk_health=RiskHealth.UNKNOWN), result),
            (replace(state, latest_considered_close_at=state.as_of), result),
            (replace(state, run_scope="other"), result),
            (replace(state, as_of=state.as_of + TICK), result),
        ):
            self.assertIsNone(pipeline.tao_kich_ban_cho(current, supplied, **params))

    def test_tu_choi_cua_so_va_chi_phi_khong_khop(self):
        args = self.inputs()
        result = run_decision_pipeline(**args)
        params = self.dieu_kien(args)
        for changes in (
            dict(window=replace(params["window"], start_at=args["decision_at"] + TICK)),
            dict(costs=replace(params["costs"], symbol="OTHER")),
        ):
            self.assertIsNone(pipeline.tao_kich_ban_cho(args["state"], result, **(params | changes)))

    def test_gan_cho_va_cap_nhat_moc_cung_luc(self):
        from aiomql_engine import simulated_intents as intents
        from aiomql_engine import autonomous_intent_bridge as bridge

        for args in (self.inputs(), self.inputs(fixtures.exit_fixtures.LONG_EXIT, position=Signal.BUY)):
            state, event = args["state"], args["event"]
            before = repr(state)
            result = run_decision_pipeline(**args)
            pending = pipeline.tao_kich_ban_cho(state, result, **self.dieu_kien(args))
            with (
                patch.object(pipeline, "build_autonomous_intent", side_effect=AssertionError),
                patch.object(bridge, "build_simulated_intent", side_effect=AssertionError),
                patch.object(intents, "evaluate_risk", wraps=intents.evaluate_risk) as danh_gia,
            ):
                updated = pipeline.gan_kich_ban_cho(state, pending, event=event)
                # Mỗi fill cũ và intent đang chờ đều cần một lần xác minh A64.
                self.assertEqual(danh_gia.call_count, 1 + len(state.processed_fills))
            self.assertEqual(repr(state), before)
            self.assertIs(updated.pending, pending)
            self.assertIs(updated.pending.intent_result.risk_decision, result.risk_decision)
            self.assertIs(updated.portfolio, state.portfolio)
            self.assertEqual(updated.latest_considered_close_at, event.key.latest_close_at)
            self.assertEqual(updated.last_settled_horizon, state.last_settled_horizon)
            self.assertIs(pipeline.gan_kich_ban_cho(updated, replace(pending), event=event), updated)

    def test_giu_nguyen_khi_khong_du_dieu_kien_gan(self):
        args = self.inputs()
        state, event = args["state"], args["event"]
        pending = pipeline.tao_kich_ban_cho(state, run_decision_pipeline(**args), **self.dieu_kien(args))
        rejected = self.inputs(budget="0")
        empty = pipeline.tao_kich_ban_cho(rejected["state"], run_decision_pipeline(**rejected),
                                         **self.dieu_kien(rejected))
        self.assertIsNone(empty)
        for current, supplied, research in (
            (state, empty, event),
            (state, pending, replace(event, considered_at=event.considered_at + TICK)),
            (replace(state, run_scope="other"), pending, event),
            (replace(state, latest_considered_close_at=event.key.latest_close_at), pending, event),
            (replace(state, latest_considered_close_at=state.as_of - TICK), pending, event),
            (replace(state, risk_health=RiskHealth.UNKNOWN), pending, event),
            (replace(state, portfolio=replace(state.portfolio)), pending, event),
        ):
            self.assertIs(pipeline.gan_kich_ban_cho(current, supplied, event=research), current)
        object.__setattr__(pending.intent.evidence, "research_provenance", "gia")
        self.assertIs(pipeline.gan_kich_ban_cho(state, pending, event=event), state)
