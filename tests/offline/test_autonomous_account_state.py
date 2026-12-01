"""Focused account-state derivation tests over accepted offline fixtures."""

from copy import copy
from dataclasses import FrozenInstanceError, replace
from datetime import timedelta, timezone
from decimal import Decimal, Inexact, localcontext
import unittest
from unittest.mock import patch

import test_simulated_portfolio as fixtures

from aiomql_engine.autonomous_account_state import SimulationRiskBudget, derive_account_state
from aiomql_engine.simulation_exposure import ExposureStatus, derive_exposure

D = Decimal
TICK = timedelta(microseconds=1)


class AutonomousAccountStateTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.PortfolioAccountingTests()
        self.case.setUp()

    def inputs(self, portfolio=None, *, pending_clear=True, observed_at=None, available_at=None):
        if portfolio is None:
            portfolio = self.case.account()
        now = portfolio.as_of
        exposure = derive_exposure(
            portfolio,
            instrument=portfolio.scope.instrument,
            instrument_available_at=portfolio.scope.instrument.observed_at,
            assessed_at=now,
            portfolio_observed_at=now if observed_at is None else observed_at,
            portfolio_available_at=now if available_at is None else available_at,
            max_mark_age=self.case.frame,
            pending_clear=pending_clear,
            provenance="synthetic exposure",
        )
        budget = SimulationRiskBudget(
            scope=portfolio.scope,
            available_risk_budget=D("73.1250"),
            observed_at=now,
            available_at=now,
            valid_until=now,
        )
        return dict(portfolio=portfolio, exposure=exposure, budget=budget,
                    decision_at=now, max_account_age=self.case.frame)

    def test_known_flat_uses_actual_equity_and_explicit_budget(self):
        args = self.inputs()
        state = derive_account_state(**args)
        self.assertIsNone(state.portfolio.position)
        self.assertIs(state.portfolio.scope, args["portfolio"].scope)
        self.assertIs(state.account.equity, args["portfolio"].equity)
        self.assertIs(state.account.existing_risk, args["exposure"].existing_risk)
        self.assertEqual((state.account.equity, state.account.existing_risk, state.account.pending_risk),
                         (D("10000"), D(0), D(0)))
        self.assertTrue(state.account.exposure_complete)
        self.assertIs(state.account.available_risk_budget, args["budget"].available_risk_budget)
        with self.assertRaises(ValueError):
            derive_account_state(**(args | {"budget": None}))

    def test_known_open_uses_valued_equity_exposure_and_original_scope(self):
        portfolio = self.case.account((self.case.opening,), mark=self.case.mark())
        state = derive_account_state(**self.inputs(portfolio))
        self.assertIs(state.portfolio.position, portfolio.position)
        self.assertIs(state.portfolio.scope.instrument, portfolio.scope.instrument)
        self.assertEqual((state.account.symbol, state.account.currency), ("EURUSD", "USD"))
        self.assertEqual(state.account.equity, D("10016.75"))
        self.assertNotEqual(state.account.equity, portfolio.balance)
        self.assertEqual(state.account.existing_risk, D("118.8"))

    def test_unknown_or_inconsistent_exposure_fails_closed(self):
        args = self.inputs(pending_clear=None)
        self.assertIs(args["exposure"].status, ExposureStatus.UNKNOWN)
        with self.assertRaises(ValueError):
            derive_account_state(**args)
        portfolio = self.case.account((self.case.opening,), mark=self.case.mark())
        args = self.inputs(portfolio)
        contradicted = copy(args["exposure"])
        object.__setattr__(contradicted, "existing_risk", D(0))
        invalid_amount = copy(args["exposure"])
        object.__setattr__(invalid_amount, "existing_risk", D("sNaN"))
        for exposure in (None, contradicted, invalid_amount, self.inputs()["exposure"]):
            with self.subTest(exposure=type(exposure).__name__), self.assertRaises(ValueError):
                derive_account_state(**(args | {"exposure": exposure}))

    def test_unvalued_nonpositive_unrepresentable_or_inconsistent_equity_rejects(self):
        zero_scope = replace(self.case.scope, initial_balance=D(0))
        over_precise_mark = self.case.mark("1.103212345678901234567890123456789")
        valued = self.case.account((self.case.opening,), mark=self.case.mark())
        inconsistent = copy(valued)
        object.__setattr__(inconsistent, "equity", D("1"))
        portfolios = (
            self.case.account((self.case.opening,)),
            self.case.account(scope=zero_scope),
            self.case.account((self.case.opening,), scope=zero_scope, mark=self.case.mark("1.10")),
            self.case.account((self.case.opening,), mark=over_precise_mark),
            inconsistent,
        )
        for portfolio in portfolios:
            with self.subTest(equity=portfolio.equity), self.assertRaises(ValueError):
                derive_account_state(**self.inputs(portfolio))

    def test_budget_currency_mismatch_rejects(self):
        args = self.inputs()
        scope = args["portfolio"].scope
        instrument = replace(scope.instrument, loss_currency="EUR", conversion_currency="EUR")
        foreign = replace(scope, account_currency="EUR", instrument=instrument)
        with self.assertRaises(ValueError):
            derive_account_state(**(args | {"budget": replace(args["budget"], scope=foreign)}))

    def test_a68_observation_must_cover_fill_windows_and_used_mark(self):
        opening = self.case.opening
        for fills, mark in (
            ((opening, self.case.close_long()), None),
            ((opening,), self.case.mark(available_at=self.case.at(6), observed_at=self.case.at(5))),
        ):
            portfolio = self.case.account(fills, mark=mark)
            support = mark.available_at if mark else fills[-1].outcome.window.end_at
            args = self.inputs(portfolio, observed_at=support)
            self.assertEqual(derive_account_state(**args).account.observed_at, support)
            early = copy(args["exposure"])
            object.__setattr__(early, "portfolio_observed_at", support - TICK)
            with self.subTest(mark=mark is not None), self.assertRaises(ValueError):
                derive_account_state(**(args | {"exposure": early}))

    def test_publication_freshness_and_exact_boundary_timestamps(self):
        now = self.case.at(6)
        observed_at = now - self.case.frame
        args = self.inputs(observed_at=observed_at, available_at=now)
        state = derive_account_state(**args)
        self.assertEqual((state.account.observed_at, state.available_at, state.account.valid_until),
                         (observed_at, now, now))
        future_budget = replace(args["budget"], available_at=now + TICK, valid_until=now + TICK)
        expired_budget = replace(args["budget"], observed_at=now - TICK,
                                 available_at=now - TICK, valid_until=now - TICK)
        early_exposure = copy(args["exposure"])
        object.__setattr__(early_exposure, "portfolio_available_at", observed_at - TICK)
        for changes in (
            {"budget": future_budget},
            {"budget": expired_budget},
            {"exposure": early_exposure},
            {"max_account_age": self.case.frame - TICK},
            {"decision_at": now + TICK},
            {"decision_at": now.replace(tzinfo=timezone(self.case.frame))},
        ):
            with self.subTest(changes=tuple(changes)), self.assertRaises(ValueError):
                derive_account_state(**(args | changes))

    def test_result_is_deterministic_immutable_and_decimal_exact(self):
        portfolio = self.case.account((self.case.opening,), mark=self.case.mark())
        args = self.inputs(portfolio)
        expected = derive_account_state(**args)
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            flags = dict(context.flags)
            state = derive_account_state(**args)
            self.assertEqual(state, expected)
            self.assertEqual(dict(context.flags), flags)
        self.assertEqual(state.account.equity.as_tuple(), portfolio.equity.as_tuple())
        self.assertTrue(state.simulation_only)
        self.assertFalse(state.broker_execution_authorized)
        with self.assertRaises(FrozenInstanceError):
            state.account.equity = D(1)
        with self.assertRaises(FrozenInstanceError):
            state.available_at = portfolio.as_of - TICK

    def test_derivation_does_not_use_io_accounting_replay_or_risk_evaluation(self):
        args = self.inputs(self.case.account((self.case.opening,), mark=self.case.mark()))
        forbidden = AssertionError("Unexpected external operation or replay")
        with (
            patch("builtins.open", side_effect=forbidden),
            patch("os.scandir", side_effect=forbidden),
            patch("socket.socket", side_effect=forbidden),
            patch("sqlite3.connect", side_effect=forbidden),
            patch("subprocess.Popen", side_effect=forbidden),
            patch("aiomql_engine.risk_evaluation.evaluate_risk", side_effect=forbidden),
            patch("aiomql_engine.simulated_intents.evaluate_risk", side_effect=forbidden),
            patch("aiomql_engine.simulated_portfolio.PortfolioSnapshot.__post_init__", side_effect=forbidden),
        ):
            self.assertFalse(derive_account_state(**args).broker_execution_authorized)
