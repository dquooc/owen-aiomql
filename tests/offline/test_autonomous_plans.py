"""A74 relationships over real accepted offline evidence; no manual approval stubs."""
from dataclasses import FrozenInstanceError, fields, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, Inexact, ROUND_UP, localcontext
import importlib
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from aiomql_engine.historical_bars import HistoricalBar, HistoricalSeries, PriceBasis
from aiomql_engine.risk_evaluation import ProposedTradeRisk
from aiomql_engine.simulated_portfolio import (
    AccountingAction, AccountingFill, PortfolioScope, ValuationMark, account_portfolio,
)
from aiomql_engine.strategy_signals import Signal, SmaCrossoverParameters, evaluate_sma_crossover
from test_simulated_portfolio import accepted_fill

D = Decimal
MODULE = 'aiomql_engine.autonomous_plans'
FRAME = timedelta(minutes=1)
START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def at(n):
    return START + n * FRAME


def research(sell=False, closing=False, empty=False):
    prices = () if empty else ((5, 6, 7, 8, 9, 1) if sell else (5, 4, 3, 2, 1, 9))
    if closing:
        prices = (5, 4, 3, 2, 1, 9, 0, 0, 0) if sell else (5, 6, 7, 8, 9, 1, 10, 10, 10)
    bars = tuple(HistoricalBar(symbol='EURUSD', timeframe=FRAME, price_basis=PriceBasis.BID,
        open_at=at(i), close_at=at(i+1), available_at=at(i+1),
        open=D(p), high=D(p), low=D(p), close=D(p), provenance='synthetic-research')
        for i, p in enumerate(prices))
    series = HistoricalSeries(symbol='EURUSD', timeframe=FRAME, price_basis=PriceBasis.BID, bars=bars)
    return evaluate_sma_crossover(series.view(as_of=at(len(prices))),
                                 SmaCrossoverParameters(short_window=3, long_window=5))


class AutonomousPlanTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec(MODULE), 'A74 proposal contract missing')
        self.api = importlib.import_module(MODULE)

    def key(self, decision=None, **changes):
        decision = research() if decision is None else decision
        values = dict(run_scope='synthetic-run', symbol=decision.symbol, timeframe=decision.timeframe,
                      research_basis=decision.price_basis, parameters=decision.parameters,
                      latest_close_at=decision.decision_at)
        values.update(changes)
        return self.api.DecisionKey(**values)

    def price(self, decision=None, *, sell=False, value=None, **changes):
        decision = research(sell) if decision is None else decision
        p = D(('1.1040' if sell else '1.1000') if value is None else value)
        stamp = decision.decision_at
        bar = HistoricalBar(symbol=decision.symbol, timeframe=decision.timeframe,
            price_basis=PriceBasis.BID if sell else PriceBasis.ASK,
            open_at=stamp-decision.timeframe, close_at=stamp, available_at=stamp,
            open=p, high=p, low=p, close=p, provenance='synthetic-side-close')
        values = dict(reference_bar=bar, as_of=decision.as_of, price=p,
                      role=self.api.PriceRole.REFERENCE_CLOSE, provenance='caller-close-assumption')
        values.update(changes)
        return self.api.CausalPriceAssumption(**values)

    def portfolio(self, *, positioned=False, short=False, mark_available=None, as_of=None, closed=False):
        opening = accepted_fill(sell=short)
        scope = PortfolioScope(account_scope='synthetic-account', account_currency='USD',
            initial_balance=D('10000'), initial_at=at(6), initially_flat=True,
            history_complete_through=at(60),
            instrument=replace(opening.intent.evidence.instrument, valid_until=at(100)),
            volume_units='synthetic-contract-unit', provenance='caller-complete-history')
        ledger = (AccountingFill(outcome=opening, action=AccountingAction.OPEN,
                                account_scope=scope.account_scope),) if positioned or closed else ()
        if closed:
            closing = accepted_fill(sell=True, offset=3, entry='1.1040', stop='1.1140', source='1.1034')
            ledger += (AccountingFill(outcome=closing, action=AccountingAction.CLOSE,
                                      account_scope=scope.account_scope),)
        cutoff = as_of if as_of is not None else at(9) if positioned else at(6)
        mark = ValuationMark(symbol='EURUSD', price_basis=PriceBasis.ASK if short else PriceBasis.BID,
            price=D('1.1022'), observed_at=at(8), available_at=mark_available or at(8),
            provenance='caller-liquidation-mark') if positioned else None
        return account_portfolio(scope, ledger, as_of=cutoff, mark=mark)

    def candidate(self, *, sell=False, close=False, **changes):
        decision = research(sell, closing=close)
        portfolio = self.portfolio(positioned=close, short=not sell) if close else self.portfolio()
        reference = self.price(decision, sell=sell)
        values = dict(research=decision, key=self.key(decision),
            action=self.api.TradeAction.CLOSE_FULL if close else
                   self.api.TradeAction.OPEN_SHORT if sell else self.api.TradeAction.OPEN_LONG,
            trade=ProposedTradeRisk(decision=decision, entry=reference.price,
                                    stop=D('1.1140' if sell else '1.0900')),
            reference=reference, stop_role=self.api.StopRole.CLOSE_ASSESSMENT if close else
                                           self.api.StopRole.OPEN_PROTECTIVE,
            desired_close_volume=portfolio.position.volume if close else None,
            portfolio_before=portfolio, portfolio_observed_at=decision.as_of,
            portfolio_available_at=decision.as_of, proposed_at=decision.as_of,
            provenance='caller-unsized-candidate')
        values.update(changes)
        return self.api.TradeCandidate(**values)

    def outcome(self, *, disposition=None, candidate=None, decision=None, **changes):
        decision = candidate.research if candidate is not None else research(empty=True) if decision is None else decision
        disposition = self.api.PlanDisposition.HOLD if disposition is None else disposition
        reason = {self.api.PlanDisposition.CANDIDATE:self.api.PlanReason.UNASSESSED_CANDIDATE,
                  self.api.PlanDisposition.HOLD:self.api.PlanReason.NO_ACTION,
                  self.api.PlanDisposition.REJECTED:self.api.PlanReason.UNSUPPORTED_CONDITION}[disposition]
        values = dict(disposition=disposition, reason=reason, research=decision,
                      key=self.key(decision), candidate=candidate)
        values.update(changes)
        return self.api.PlanDecision(**values)

    def test_flat_buy_open_long_is_unsized_and_preserves_prices(self):
        c = self.candidate()
        self.assertEqual((c.action, c.research.signal, c.reference.price_basis),
                         (self.api.TradeAction.OPEN_LONG, Signal.BUY, PriceBasis.ASK))
        self.assertEqual(c.trade.entry.as_tuple(), D('1.1000').as_tuple())
        self.assertIsNone(c.desired_close_volume)
        self.assertIsNone(c.portfolio_before.position)
        self.assertFalse(hasattr(c, 'volume'))
        self.assertFalse(hasattr(c, 'risk_decision'))

    def test_flat_sell_open_short_uses_bid_and_upper_stop(self):
        c = self.candidate(sell=True)
        self.assertEqual((c.action, c.research.signal, c.reference.price_basis),
                         (self.api.TradeAction.OPEN_SHORT, Signal.SELL, PriceBasis.BID))
        self.assertGreater(c.trade.stop, c.trade.entry)

    def test_long_sell_close_retains_opening_stop_and_full_quantity(self):
        c = self.candidate(sell=True, close=True)
        self.assertEqual(c.desired_close_volume, D('.09'))
        self.assertEqual(c.portfolio_before.position.direction, Signal.BUY)
        self.assertEqual(c.stop_role, self.api.StopRole.CLOSE_ASSESSMENT)
        self.assertEqual(c.portfolio_before.processed_fills[0].outcome.protective_stop, D('1.09'))
        self.assertEqual(c.trade.stop, D('1.1140'))

    def test_short_buy_close_retains_short_position_and_ask_reference(self):
        c = self.candidate(close=True)
        self.assertEqual(c.portfolio_before.position.direction, Signal.SELL)
        self.assertEqual(c.reference.price_basis, PriceBasis.ASK)
        self.assertEqual(c.desired_close_volume.as_tuple(), c.portfolio_before.position.volume.as_tuple())

    def test_candidate_outcome_binds_entire_candidate(self):
        c = self.candidate()
        result = self.outcome(disposition=self.api.PlanDisposition.CANDIDATE, candidate=c)
        self.assertIs(result.candidate, c)
        with self.assertRaises(ValueError):
            replace(result, research=replace(c.research, visible_bar_count=7))
        with self.assertRaises(ValueError):
            replace(result, key=replace(c.key, run_scope='different-run'))

    def test_hold_and_rejected_have_no_order_approval_fill_or_pnl(self):
        for disposition in (self.api.PlanDisposition.HOLD, self.api.PlanDisposition.REJECTED):
            result = self.outcome(disposition=disposition)
            self.assertIsNone(result.candidate)
            for name in ('intent', 'volume', 'risk_decision', 'fill', 'pnl'):
                self.assertFalse(hasattr(result, name))
            with self.assertRaises(ValueError):
                self.outcome(disposition=disposition, candidate=self.candidate())

    def test_candidate_disposition_requires_candidate_and_reason_matches(self):
        with self.assertRaises(ValueError):
            self.outcome(disposition=self.api.PlanDisposition.CANDIDATE)
        with self.assertRaises(ValueError):
            self.outcome(reason=self.api.PlanReason.UNASSESSED_CANDIDATE)

    def test_key_uses_latest_close_not_evaluation_time(self):
        d = research()
        self.assertEqual(self.key(d), self.key(replace(d, as_of=at(7))))
        self.assertNotEqual(self.key(d), self.key(d, run_scope='another-run'))
        self.assertNotEqual(self.key(d), self.key(d, latest_close_at=at(7)))

    def test_key_complete_parameters_and_header_must_match_decision(self):
        c = self.candidate()
        for changes in (dict(symbol='OTHER'), dict(timeframe=FRAME*2), dict(research_basis=PriceBasis.ASK),
                        dict(parameters=SmaCrossoverParameters(short_window=2, long_window=5)),
                        dict(latest_close_at=at(5)), dict(latest_close_at=None)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(c, key=replace(c.key, **changes))

    def test_trade_complete_decision_binding_includes_sma_representation(self):
        c = self.candidate()
        for d in (replace(c.research, visible_bar_count=7), replace(c.research, as_of=at(7)),
                  replace(c.research, current_short_sma=D('4.00'))):
            with self.subTest(decision=d), self.assertRaises(ValueError):
                replace(c, trade=replace(c.trade, decision=d))

    def test_plan_complete_decision_binding_rejects_decimal_reformatting(self):
        c = self.candidate()
        d = replace(c.research, current_short_sma=D('4.00'))
        self.assertEqual(d, c.research)  # Numerical dataclass equality is too weak.
        with self.assertRaises(ValueError):
            self.outcome(disposition=self.api.PlanDisposition.CANDIDATE, candidate=c, research=d)

    def test_reference_headers_and_latest_close_must_match(self):
        c = self.candidate()
        for bar in (replace(c.reference.reference_bar, symbol='OTHER'),
                    replace(c.reference.reference_bar, timeframe=FRAME*2, open_at=at(4)),
                    replace(c.reference.reference_bar, open_at=at(4), close_at=at(5))):
            ref = replace(c.reference, reference_bar=bar)
            with self.subTest(bar=bar), self.assertRaises(ValueError):
                replace(c, reference=ref)

    def test_reference_close_role_is_explicit_and_representation_exact(self):
        ref = self.price()
        self.assertEqual((ref.symbol, ref.timeframe, ref.reference_close_at, ref.reference_available_at),
                         ('EURUSD', FRAME, at(6), at(6)))
        for changes in (dict(role='REFERENCE_CLOSE'), dict(price=D('1.10000')), dict(price=D('1.1001'))):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(ref, **changes)

    def test_trade_entry_must_match_reference_representation(self):
        c = self.candidate()
        with self.assertRaises(ValueError):
            replace(c, trade=replace(c.trade, entry=D('1.10000')))

    def test_wrong_execution_side_reference_rejects_both_directions(self):
        for sell in (False, True):
            c = self.candidate(sell=sell)
            ref = replace(c.reference, reference_bar=replace(c.reference.reference_bar,
                    price_basis=PriceBasis.ASK if sell else PriceBasis.BID))
            with self.subTest(sell=sell), self.assertRaises(ValueError):
                replace(c, reference=ref)

    def test_mid_and_last_execution_references_are_unsupported(self):
        for basis in (PriceBasis.MID, PriceBasis.LAST, 'ASK'):
            with self.subTest(basis=basis), self.assertRaises(ValueError):
                bar = replace(self.price().reference_bar, price_basis=basis)
                self.price(reference_bar=bar)

    def test_wrong_stop_side_and_equality_reject(self):
        for sell in (False, True):
            c = self.candidate(sell=sell)
            for stop in (c.trade.entry, D('1.09') if sell else D('1.20')):
                with self.subTest(sell=sell, stop=stop), self.assertRaises(ValueError):
                    replace(c, trade=replace(c.trade, stop=stop))

    def test_stop_role_is_bound_to_action_not_just_direction(self):
        for c in (self.candidate(), self.candidate(sell=True, close=True)):
            wrong = self.api.StopRole.CLOSE_ASSESSMENT if c.action is not self.api.TradeAction.CLOSE_FULL else self.api.StopRole.OPEN_PROTECTIVE
            with self.assertRaises(ValueError):
                replace(c, stop_role=wrong)
            with self.assertRaises(ValueError):
                replace(c, stop_role=str(c.stop_role))

    def test_close_from_flat_and_open_from_position_fail_closed(self):
        close = self.candidate(sell=True, close=True)
        with self.assertRaises(ValueError):
            replace(close, portfolio_before=self.portfolio())
        opened = self.candidate()
        with self.assertRaises(ValueError):
            replace(opened, portfolio_before=self.portfolio(positioned=True), proposed_at=at(9),
                    portfolio_observed_at=at(9), portfolio_available_at=at(9))

    def test_close_same_side_partial_overclose_and_representation_reject(self):
        c = self.candidate(sell=True, close=True)
        for target in (None, D('.04'), D('.10'), D('.090'), D('0'), D('-1'), True, 0.09):
            with self.subTest(target=target), self.assertRaises(ValueError):
                replace(c, desired_close_volume=target)
        with self.assertRaises(ValueError):
            replace(c, portfolio_before=self.portfolio(positioned=True, short=True))
        with self.assertRaises(ValueError):
            replace(self.candidate(), desired_close_volume=D('.09'))

    def test_hold_research_cannot_be_trade_candidate(self):
        c = self.candidate()
        d = research(empty=True)
        with self.assertRaises(ValueError):
            replace(c, research=d, key=self.key(d), trade=replace(c.trade, decision=d))

    def test_open_action_direction_mismatch_and_reduce_reject(self):
        c = self.candidate()
        for action in (self.api.TradeAction.OPEN_SHORT, 'OPEN_LONG', 'REDUCE', 'REVERSE', True):
            with self.subTest(action=action), self.assertRaises(ValueError):
                replace(c, action=action)

    def test_price_rejects_future_close_and_delayed_availability(self):
        ref = self.price()
        for changes in (dict(as_of=at(6)-timedelta(microseconds=1)),
                        dict(reference_bar=replace(ref.reference_bar, available_at=at(6)+timedelta(microseconds=1)))):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(ref, **changes)

    def test_future_reference_cutoff_and_research_cannot_precede_proposal(self):
        c = self.candidate()
        with self.assertRaises(ValueError):
            replace(c, reference=replace(c.reference, as_of=at(6)+timedelta(microseconds=1)))
        with self.assertRaises(ValueError):
            replace(c, proposed_at=at(6)-timedelta(microseconds=1))

    def test_delayed_reference_may_only_be_proposed_after_available(self):
        c = self.candidate()
        later = at(6)+timedelta(microseconds=1)
        ref = replace(c.reference, reference_bar=replace(c.reference.reference_bar, available_at=later), as_of=later)
        with self.assertRaises(ValueError):
            replace(c, reference=ref)
        self.assertEqual(replace(c, reference=ref, proposed_at=later).proposed_at, later)

    def test_portfolio_header_research_basis_and_future_snapshot_reject(self):
        c = self.candidate()
        for snapshot in (replace(c.portfolio_before, scope=replace(c.portfolio_before.scope,
                                      instrument=replace(c.portfolio_before.scope.instrument, price_basis=PriceBasis.ASK))),
                         replace(c.portfolio_before, as_of=at(7))):
            with self.subTest(snapshot=snapshot), self.assertRaises(ValueError):
                replace(c, portfolio_before=snapshot)

    def test_temporal_fill_horizon_and_delayed_mark_floor(self):
        c = self.candidate(sell=True, close=True)
        boundary = at(8)+timedelta(seconds=30)
        snapshot = self.portfolio(positioned=True, mark_available=boundary)
        for shift, valid in ((-1, False), (0, True), (1, True)):
            observed = boundary+timedelta(microseconds=shift)
            with self.subTest(shift=shift):
                if valid:
                    result = replace(c, portfolio_before=snapshot, portfolio_observed_at=observed)
                    self.assertEqual(result.portfolio_before.mark.available_at, boundary)
                else:
                    with self.assertRaises(ValueError):
                        replace(c, portfolio_before=snapshot, portfolio_observed_at=observed)
        with self.assertRaises(ValueError):
            replace(c, portfolio_observed_at=at(8)-timedelta(microseconds=1))

    def test_later_publication_does_not_repair_stale_observation(self):
        c = self.candidate(sell=True, close=True)
        with self.assertRaises(ValueError):
            replace(c, portfolio_observed_at=at(7), portfolio_available_at=at(9))
        with self.assertRaises(ValueError):
            replace(c, portfolio_observed_at=at(9), portfolio_available_at=at(8))
        with self.assertRaises(ValueError):
            replace(c, portfolio_available_at=at(10))

    def test_flat_after_close_retains_closing_horizon_floor(self):
        c = self.candidate(proposed_at=at(12), portfolio_observed_at=at(12), portfolio_available_at=at(12))
        snapshot = self.portfolio(closed=True, as_of=at(12))
        self.assertIsNone(snapshot.position)
        with self.assertRaises(ValueError):
            replace(c, portfolio_before=snapshot, portfolio_observed_at=at(11)-timedelta(microseconds=1))
        self.assertEqual(replace(c, portfolio_before=snapshot, portfolio_observed_at=at(11)).portfolio_before.balance,
                         D('10015.50'))

    def test_initial_independent_state_keeps_old_observation_without_invented_floor(self):
        c = self.candidate(portfolio_observed_at=at(-1), portfolio_available_at=at(0))
        self.assertEqual(c.portfolio_observed_at, at(-1))
        self.assertEqual(c.portfolio_before.processed_fills, ())

    def test_exact_proposal_equality_and_microsecond_boundary(self):
        c = self.candidate()
        self.assertEqual(c.reference.reference_available_at, c.proposed_at)
        for shift in (0, 1):
            self.assertEqual(replace(c, proposed_at=at(6)+timedelta(microseconds=shift)).proposed_at,
                             at(6)+timedelta(microseconds=shift))
        with self.assertRaises(ValueError):
            replace(c, proposed_at=at(6)-timedelta(microseconds=1))

    def test_nonfinite_nonpositive_and_float_price_reject(self):
        ref = self.price()
        for value in (D('NaN'), D('sNaN'), D('Infinity'), D('-Infinity'), D('0'), D('-1'), 1.1, 1, True, '1.1000'):
            with self.subTest(value=str(value)), self.assertRaises(ValueError):
                replace(ref, price=value)

    def test_canonical_utc_required_for_all_new_timestamp_fields(self):
        c = self.candidate()
        bad = (at(6).replace(tzinfo=None), at(6).astimezone(timezone(timedelta(hours=7))), '2026-01-01')
        for value in bad:
            for model, name in ((c, 'proposed_at'), (c, 'portfolio_observed_at'), (c, 'portfolio_available_at'),
                                (c.reference, 'as_of'), (c.key, 'latest_close_at')):
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    replace(model, **{name:value})

    def test_text_type_timeframe_and_mutable_substitutes_reject(self):
        key = self.key()
        for changes in (dict(run_scope=''), dict(run_scope=' padded '), dict(symbol=7), dict(timeframe=True),
                        dict(timeframe=timedelta(0)), dict(parameters={'short_window':3,'long_window':5}),
                        dict(research_basis='BID')):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(key, **changes)
        c = self.candidate()
        for name, value in (('research', {}), ('trade', {}), ('portfolio_before', []), ('key', {}),
                            ('reference', {}), ('provenance', '')):
            with self.subTest(name=name), self.assertRaises(ValueError):
                replace(c, **{name:value})

    def test_schema_bool_and_authorization_cannot_be_enabled(self):
        c = self.candidate()
        for model in (c, c.key, c.reference, self.outcome()):
            for changes in (dict(schema_version=True), dict(schema_version=2), dict(simulation_only=False),
                            dict(simulation_only=1), dict(broker_execution_authorized=True),
                            dict(broker_execution_authorized=0)):
                with self.subTest(model=type(model).__name__, changes=changes), self.assertRaises(ValueError):
                    replace(model, **changes)

    def test_exact_model_subclasses_and_tampered_nested_records_reject(self):
        c = self.candidate()
        class FakeKey(self.api.DecisionKey):
            pass
        with self.assertRaises(ValueError):
            FakeKey(run_scope='run', symbol='EURUSD', timeframe=FRAME, research_basis=PriceBasis.BID,
                    parameters=c.key.parameters, latest_close_at=at(6))
        invalid = replace(c.research)
        object.__setattr__(invalid, 'visible_bar_count', True)
        with self.assertRaises(ValueError):
            replace(c, research=invalid)
        invalid_bar = replace(c.reference.reference_bar)
        object.__setattr__(invalid_bar, 'available_at', at(7))
        with self.assertRaises(ValueError):
            replace(c.reference, reference_bar=invalid_bar)

    def test_empty_history_key_cannot_claim_latest_close(self):
        empty = research(empty=True)
        self.assertIsNone(self.outcome(decision=empty).key.latest_close_at)
        with self.assertRaises(ValueError):
            self.outcome(decision=empty, key=self.key(empty, latest_close_at=at(0)))
        with self.assertRaises(ValueError):
            self.outcome(decision=research(), key=self.key(research(), latest_close_at=None))

    def test_frozen_slotted_keyword_only_and_deterministic_equality(self):
        c = self.candidate()
        for model in (c, c.key, c.reference, self.outcome()):
            self.assertFalse(hasattr(model, '__dict__'))
            self.assertEqual(model, replace(model))
            self.assertEqual(hash(model), hash(replace(model)))
            with self.assertRaises(FrozenInstanceError):
                setattr(model, fields(model)[0].name, None)
            with self.assertRaises(TypeError):
                type(model)(None)

    def test_decimal_context_independence_preserves_inputs(self):
        c = self.candidate(sell=True, close=True)
        before = repr(c)
        with localcontext() as context:
            context.prec = 2
            context.rounding = ROUND_UP
            context.traps[Inexact] = True
            self.assertEqual(replace(c), c)
        self.assertEqual(repr(c), before)

    def test_new_contract_does_not_generate_strategy_intents_fills_or_state(self):
        c = self.candidate(sell=True, close=True)
        # Existing evidence validation can reproduce historical risk/accounting;
        # construction must not call these production *generation* entrypoints.
        with patch('aiomql_engine.strategy_signals.evaluate_sma_crossover', side_effect=AssertionError('new signal')), \
             patch('aiomql_engine.simulated_intents.build_simulated_intent', side_effect=AssertionError('new intent')), \
             patch('aiomql_engine.simulated_fills.simulate_fill', side_effect=AssertionError('new fill')), \
             patch('aiomql_engine.simulated_portfolio.account_portfolio', side_effect=AssertionError('new snapshot')):
            result = self.outcome(disposition=self.api.PlanDisposition.CANDIDATE, candidate=replace(c))
            self.assertIs(result.candidate.portfolio_before, c.portfolio_before)

    def test_fresh_import_and_contract_construction_have_no_io_or_native_sdk(self):
        # Audit only after interpreter startup; child imports the test module but
        # runs no external fixtures except this explicit pure smoke.
        script = r'''
import importlib.abc,json,sys
from pathlib import Path
root=Path(sys.argv[1])
sys.path[:0]=[str(root/'src'),str(root/'tests/offline')]
class NoNative(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname.lower().startswith(('metatrader5','aiomql.')):raise AssertionError('native import attempted:'+fullname)
sys.meta_path.insert(0,NoNative())
from test_autonomous_plans import AutonomousPlanTests
case=AutonomousPlanTests();case.setUp()
c=case.candidate(sell=True,close=True)
def audit(event,args):
 if event=='open':raise AssertionError('contract file access')
 if event.startswith(('socket.','sqlite3.','subprocess.','os.system','os.listdir','os.scandir')):raise AssertionError(event)
sys.addaudithook(audit)
from dataclasses import replace
result=case.outcome(disposition=case.api.PlanDisposition.CANDIDATE,candidate=replace(c))
assert not any(name.lower().startswith('metatrader5') for name in sys.modules)
assert not result.broker_execution_authorized
print(json.dumps({'native_imports':0,'file_access':0,'generated_transactions':0}))
'''
        with tempfile.TemporaryDirectory(prefix='a74-owned-') as folder:
            p = subprocess.run([sys.executable, '-B', '-c', script, str(ROOT)], cwd=folder,
                               text=True, capture_output=True, check=False)
            self.assertEqual(p.returncode, 0, p.stdout+p.stderr)
            self.assertIn('"file_access": 0', p.stdout)
            self.assertEqual(list(Path(folder).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
