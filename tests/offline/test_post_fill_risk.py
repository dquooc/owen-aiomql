"""Focused post-fill risk checks over accepted synthetic fills and portfolios."""

from dataclasses import FrozenInstanceError, replace
from datetime import timedelta
from decimal import Decimal, Inexact, ROUND_UP, localcontext
import unittest

import test_simulated_portfolio as fixtures

from aiomql_engine.historical_bars import PriceBasis
from aiomql_engine.post_fill_risk import (
    PostFillRiskCheck as Check,
    PostFillRiskLimits,
    PostFillRiskStatus as Status,
    assess_post_fill_risk,
)
from aiomql_engine.simulation_exposure import derive_exposure

D = Decimal
TICK = timedelta(microseconds=1)


class PostFillRiskTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.PortfolioAccountingTests()
        self.case.setUp()

    def inputs(self, *, opening=None, partial=False, marked=True):
        if opening is None:
            opening = self.case.adapt(fixtures.accepted_fill(source="1.0998"))
        fills = (opening, self.case.close_long(partial=True)) if partial else (opening,)
        side = PriceBasis.BID if opening.outcome.fill.execution_price_basis is PriceBasis.ASK else PriceBasis.ASK
        mark = self.case.mark("1.10", basis=side) if marked else None
        snapshot = self.case.account(fills, mark=mark)
        now = snapshot.as_of
        exposure = derive_exposure(
            snapshot,
            instrument=snapshot.scope.instrument,
            instrument_available_at=snapshot.scope.instrument.observed_at,
            assessed_at=now,
            portfolio_observed_at=now,
            portfolio_available_at=now,
            max_mark_age=self.case.frame,
            pending_clear=True,
            provenance="synthetic exposure",
        )
        limits = PostFillRiskLimits(
            scope=snapshot.scope, max_total_risk=D("90"), max_opening_risk=D("90"),
            observed_at=now, available_at=now, valid_until=now,
        )
        return dict(snapshot=snapshot, assessed_at=now, portfolio_observed_at=now,
                    portfolio_available_at=now, exposure=exposure, limits=limits,
                    opening_allowance=opening.outcome.intent.risk_decision)

    def test_equal_caps_and_allowance_are_within_model(self):
        args = self.inputs()
        result = assess_post_fill_risk(**args)
        self.assertEqual(result.status, Status.WITHIN_DECLARED_MODEL)
        self.assertEqual((result.existing_risk, result.opening_risk), (D("90"), D("90")))
        self.assertEqual((result.breaches, result.unknown_checks), ((), ()))
        self.assertIs(result.opening, args["snapshot"].processed_fills[0])
        self.assertIs(result.opening_allowance, args["opening_allowance"])

    def test_short_uses_actual_bid_fill_and_original_stop(self):
        opening = self.case.adapt(fixtures.accepted_fill(sell=True))
        args = self.inputs(opening=opening)
        result = assess_post_fill_risk(**args)
        self.assertEqual(result.status, Status.BREACH)
        self.assertEqual(result.opening_risk, D("100.8"))
        self.assertEqual(result.breaches, (Check.TOTAL_EXPOSURE_LIMIT, Check.OPENING_RISK_LIMIT,
                                           Check.OPENING_RISK_ALLOWANCE))

    def test_partial_close_does_not_reduce_original_opening_risk(self):
        args = self.inputs(opening=self.case.opening, partial=True)
        result = assess_post_fill_risk(**args)
        self.assertEqual(result.status, Status.BREACH)
        self.assertEqual((result.existing_risk, result.opening_risk), (D("56"), D("100.8")))
        self.assertEqual(result.breaches, (Check.OPENING_RISK_LIMIT, Check.OPENING_RISK_ALLOWANCE))

    def test_opening_breach_survives_missing_mark_and_limits(self):
        args = self.inputs(opening=self.case.opening, marked=False)
        result = assess_post_fill_risk(**(args | {"limits": None}))
        self.assertEqual(result.status, Status.BREACH)
        self.assertEqual(result.breaches, (Check.OPENING_RISK_ALLOWANCE,))
        self.assertEqual(result.unknown_checks, (Check.TOTAL_EXPOSURE_LIMIT, Check.OPENING_RISK_LIMIT))
        self.assertIsNone(result.existing_risk)

    def test_existing_exposure_breach_survives_missing_opening_allowance(self):
        args = self.inputs()
        limits = replace(args["limits"], max_total_risk=D("89.999999999999999999"))
        result = assess_post_fill_risk(**(args | {"limits": limits, "opening_allowance": None}))
        self.assertEqual(result.status, Status.BREACH)
        self.assertEqual(result.breaches, (Check.TOTAL_EXPOSURE_LIMIT,))
        self.assertEqual(result.unknown_checks, (Check.OPENING_RISK_ALLOWANCE,))

    def test_unbound_evidence_does_not_support_comparisons(self):
        args = self.inputs()
        allowance = replace(args["opening_allowance"])
        limits = replace(args["limits"], scope=replace(args["snapshot"].scope, account_scope="other"))
        exposure = self.inputs()["exposure"]
        for name, evidence, expected in (
            ("opening_allowance", allowance, (Check.OPENING_RISK_ALLOWANCE,)),
            ("limits", limits, (Check.TOTAL_EXPOSURE_LIMIT, Check.OPENING_RISK_LIMIT)),
            ("exposure", exposure, (Check.TOTAL_EXPOSURE_LIMIT,)),
        ):
            with self.subTest(evidence=name):
                result = assess_post_fill_risk(**(args | {name: evidence}))
                self.assertEqual(result.status, Status.UNKNOWN)
                self.assertEqual(result.unknown_checks, expected)

    def test_observation_covers_every_processed_fill_horizon(self):
        args = self.inputs(partial=True)
        floor = args["snapshot"].processed_fills[-1].outcome.window.end_at
        at_floor = assess_post_fill_risk(**(args | {"portfolio_observed_at": floor}))
        self.assertEqual(at_floor.status, Status.WITHIN_DECLARED_MODEL)
        early = assess_post_fill_risk(**(args | {"portfolio_observed_at": floor - TICK}))
        self.assertEqual(early.status, Status.UNKNOWN)
        self.assertIsNone(early.opening_risk)
        self.assertEqual(early.existing_risk, D("50"))

    def test_limits_require_current_validity_and_publication(self):
        args = self.inputs()
        now = args["assessed_at"]
        for timestamps in (
            {"observed_at": now - TICK, "available_at": now - TICK, "valid_until": now - TICK},
            {"available_at": now + TICK, "valid_until": now + TICK},
        ):
            with self.subTest(timestamps=timestamps):
                result = assess_post_fill_risk(**(args | {"limits": replace(args["limits"], **timestamps)}))
                self.assertEqual(result.status, Status.UNKNOWN)
                self.assertEqual(result.unknown_checks, (Check.TOTAL_EXPOSURE_LIMIT, Check.OPENING_RISK_LIMIT))

    def test_exact_and_immutable_under_hostile_decimal_context(self):
        args = self.inputs(opening=self.case.opening, partial=True)
        expected = assess_post_fill_risk(**args)
        with localcontext() as context:
            context.prec = 2
            context.rounding = ROUND_UP
            context.traps[Inexact] = True
            flags = dict(context.flags)
            result = assess_post_fill_risk(**args)
            self.assertEqual(result, expected)
            self.assertEqual(dict(context.flags), flags)
        self.assertTrue(result.simulation_only)
        self.assertFalse(result.broker_execution_authorized)
        self.assertFalse(result.opening.outcome.post_fill_risk_validated)
        self.assertIs(result.opening_allowance, result.opening.outcome.intent.risk_decision)
        with self.assertRaises(FrozenInstanceError):
            result.status = Status.WITHIN_DECLARED_MODEL
