"""Non-executable intent contracts and adversarial signal/risk scope binding."""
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

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from aiomql_engine.historical_bars import PriceBasis
from aiomql_engine.risk_evaluation import (
    AccountRiskSnapshot, InstrumentRiskMetadata, LossModel, ProposedTradeRisk,
    RiskPolicy, RiskStatus, evaluate_risk,
)
from aiomql_engine.strategy_signals import Signal
from test_risk_evaluation import research_decision

MODULE = "aiomql_engine.simulated_intents"
D = Decimal


class SimulatedIntentTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec(MODULE), "A64 simulated intent module missing")
        self.api = importlib.import_module(MODULE)
        self.now = datetime(2026, 1, 1, 0, 6, tzinfo=timezone.utc)
        self.signal = research_decision()
        self.trade = ProposedTradeRisk(decision=self.signal, entry=D("1.10"), stop=D("1.09"))
        self.account = AccountRiskSnapshot(symbol="EURUSD",currency="USD",equity=D("10000"),
            available_risk_budget=D("95"),existing_risk=D("100"),pending_risk=D("50"),exposure_complete=True,
            observed_at=self.now,valid_until=self.now+timedelta(minutes=10))
        self.instrument = InstrumentRiskMetadata(symbol="EURUSD",price_basis=PriceBasis.BID,
            loss_model=LossModel.LINEAR_PRICE_DISTANCE,loss_currency="USD",conversion_currency="USD",
            loss_per_price_unit_per_volume=D("100000"),conversion_to_account=D("1"),
            volume_min=D("0.01"),volume_max=D("5"),volume_step=D("0.01"),
            observed_at=self.now,valid_until=self.now+timedelta(minutes=10))
        self.policy = RiskPolicy(max_trade_risk=D("100"),max_trade_fraction=D("0.01"),
            max_total_risk=D("300"),max_signal_age=timedelta(minutes=10))
        self.evidence = self.make_evidence()
        self.risk = self.evidence.risk_decision
        self.proposal = self.make_proposal()

    def make_evidence(self, **changes):
        arguments = dict(trade=self.trade,account=self.account,instrument=self.instrument,policy=self.policy,
            proposed_at=self.now,price_assumptions_at=self.now,volume_units="synthetic-contract-unit",
            research_provenance="synthetic-a61-inputs",proposal_provenance="caller-hypothesis-a64")
        arguments.update(changes)
        return self.api.SimulationRiskEvidence(**arguments)

    def make_proposal(self, **changes):
        arguments = dict(trade=self.trade,volume=self.risk.simulation_volume,
                         volume_units="synthetic-contract-unit",proposed_at=self.now)
        arguments.update(changes)
        return self.api.SimulatedIntentProposal(**arguments)

    def build(self, **changes):
        arguments = dict(signal=self.signal,risk=self.risk,proposal=self.proposal,evidence=self.evidence)
        arguments.update(changes)
        return self.api.build_simulated_intent(**arguments)

    def no_intent(self, result, reason):
        self.assertEqual((result.status,result.reason), ("NO_INTENT",reason))
        self.assertIsNone(result.intent)

    def test_buy_golden_intent_preserves_approved_plan_and_estimate(self):
        outcome = self.build()
        self.assertEqual((outcome.status,outcome.reason), ("CREATED","ELIGIBLE"))
        intent = outcome.intent
        self.assertEqual((intent.symbol,intent.direction,intent.price_basis), ("EURUSD",Signal.BUY,PriceBasis.BID))
        self.assertEqual((intent.entry,intent.protective_stop,intent.volume,intent.volume_units),
                         (D("1.10"),D("1.09"),D("0.09"),"synthetic-contract-unit"))
        self.assertEqual((intent.risk_decision.trade_risk,intent.risk_decision.projected_total_risk), (D("90"),D("240")))
        self.assertEqual((intent.proposed_at,intent.research_at,intent.latest_visible_bar_at), (self.now,)*3)
        self.assertEqual(intent.research_provenance,"synthetic-a61-inputs")
        self.assertFalse(intent.broker_execution_authorized)
        self.assertEqual(intent.schema_version,1)

    def test_sell_golden_intent(self):
        signal = research_decision((5,6,7,8,9,1))
        trade = replace(self.trade,decision=signal,stop=D("1.11"))
        evidence = self.make_evidence(trade=trade)
        proposal = self.make_proposal(trade=trade,volume=evidence.risk_decision.simulation_volume)
        result = self.build(signal=signal,risk=evidence.risk_decision,proposal=proposal,evidence=evidence)
        self.assertEqual((result.intent.direction,result.intent.entry,result.intent.protective_stop,result.intent.volume),
                         (Signal.SELL,D("1.10"),D("1.11"),D("0.09")))

    def test_binding_generates_accepted_a63_assessment_with_complete_inputs(self):
        expected = evaluate_risk(trade=self.trade,account=self.account,instrument=self.instrument,
                                 policy=self.policy,assessed_at=self.now)
        self.assertEqual(self.evidence.risk_decision,expected)
        with self.assertRaises(TypeError):
            replace(self.evidence,risk_decision=self.risk)

    def test_hold_risk_rejection_is_preserved_without_reclassification(self):
        signal = research_decision((3,)*6)
        trade = replace(self.trade,decision=signal)
        evidence = self.make_evidence(trade=trade)
        proposal = self.make_proposal(trade=trade,volume=D("0.09"))
        result = self.build(signal=signal,risk=evidence.risk_decision,proposal=proposal,evidence=evidence)
        self.no_intent(result,"RISK_REJECTED")
        self.assertEqual((result.risk_decision.status,result.risk_reason), (RiskStatus.REJECTED,"HOLD_SIGNAL"))
        self.assertIs(result.risk_decision,evidence.risk_decision)

    def test_hold_never_uses_a_buy_approval(self):
        self.no_intent(self.build(signal=research_decision((3,)*6)),"HOLD_SIGNAL")

    def test_valid_risk_rejection_survives_even_without_binding(self):
        evidence = self.make_evidence(account=replace(self.account,pending_risk=None))
        result = self.build(risk=evidence.risk_decision,evidence=None)
        self.no_intent(result,"RISK_REJECTED")
        self.assertEqual(result.risk_reason,"MISSING_EXPOSURE")
        self.assertIs(result.risk_decision,evidence.risk_decision)

    def test_mismatched_direction_cannot_reuse_approval(self):
        signal = research_decision((5,6,7,8,9,1))
        trade = replace(self.trade,decision=signal,stop=D("1.11"))
        self.no_intent(self.build(signal=signal,proposal=self.make_proposal(trade=trade)),"SIGNAL_MISMATCH")

    def test_mismatched_symbol_cannot_reuse_approval(self):
        signal = replace(self.signal,symbol="GBPUSD")
        trade = replace(self.trade,decision=signal)
        self.no_intent(self.build(signal=signal,proposal=self.make_proposal(trade=trade)),"SIGNAL_MISMATCH")

    def test_larger_and_smaller_volumes_cannot_replace_approved_quantity(self):
        for volume in (D("0.10"),D("0.08")):
            with self.subTest(volume=volume):
                self.no_intent(self.build(proposal=self.make_proposal(volume=volume)),"VOLUME_MISMATCH")

    def test_changed_entry_is_not_attached_to_original_evidence(self):
        trade = replace(self.trade,entry=D("1.20"))
        self.no_intent(self.build(proposal=self.make_proposal(trade=trade)),"TRADE_MISMATCH")

    def test_changed_stop_is_not_attached_to_original_evidence(self):
        trade = replace(self.trade,stop=D("1.08"))
        self.no_intent(self.build(proposal=self.make_proposal(trade=trade)),"TRADE_MISMATCH")

    def test_equal_loss_distance_collision_still_requires_exact_trade_binding(self):
        trade = replace(self.trade,entry=D("1.20"),stop=D("1.19"))
        other_risk = evaluate_risk(trade=trade,account=self.account,instrument=self.instrument,
                                  policy=self.policy,assessed_at=self.now)
        self.assertEqual(other_risk,self.risk)  # A63 alone cannot distinguish these trades.
        self.no_intent(self.build(risk=other_risk,proposal=self.make_proposal(trade=trade)),"TRADE_MISMATCH")

    def test_same_buy_direction_and_aggregate_risk_do_not_bind_another_signal(self):
        signal = replace(self.signal,visible_bar_count=7)
        trade = replace(self.trade,decision=signal)
        other = evaluate_risk(trade=trade,account=self.account,instrument=self.instrument,
                             policy=self.policy,assessed_at=self.now)
        self.assertEqual(other,self.risk)
        self.no_intent(self.build(signal=signal,risk=other,proposal=self.make_proposal(trade=trade)),"SIGNAL_MISMATCH")

    def test_binding_detects_changed_assumptions_even_when_a63_output_is_equal(self):
        for field,value in (("policy",replace(self.policy,max_total_risk=D("301"))),
                             ("account",replace(self.account,equity=D("11000"))),
                             ("trade",replace(self.trade,entry=D("1.20"),stop=D("1.19")))):
            evidence = self.make_evidence()
            object.__setattr__(evidence,field,value)
            with self.subTest(field=field):
                self.no_intent(self.build(evidence=evidence),"EVIDENCE_MISMATCH")

    def test_changed_instrument_or_stored_risk_fails_binding(self):
        evidence = self.make_evidence()
        object.__setattr__(evidence,"instrument",replace(self.instrument,volume_max=D("6")))
        self.no_intent(self.build(evidence=evidence),"EVIDENCE_MISMATCH")
        evidence = self.make_evidence()
        wrong = replace(self.risk,simulation_volume=D("0.08"),trade_risk=D("80"),projected_total_risk=D("230"))
        object.__setattr__(evidence,"risk_decision",wrong)
        self.no_intent(self.build(risk=wrong,evidence=evidence),"EVIDENCE_MISMATCH")

    def test_different_valid_risk_result_does_not_attach(self):
        wrong = replace(self.risk,simulation_volume=D("0.08"),trade_risk=D("80"),projected_total_risk=D("230"))
        self.no_intent(self.build(risk=wrong),"RISK_MISMATCH")

    def test_new_trade_requires_explicit_new_assessment_scope(self):
        trade = replace(self.trade,entry=D("1.20"),stop=D("1.19"))
        evidence = self.make_evidence(trade=trade,proposal_provenance="new-explicit-hypothesis")
        proposal = self.make_proposal(trade=trade,volume=evidence.risk_decision.simulation_volume)
        result = self.build(risk=evidence.risk_decision,proposal=proposal,evidence=evidence)
        self.assertEqual((result.intent.entry,result.intent.protective_stop,result.intent.volume),
                         (D("1.20"),D("1.19"),D("0.09")))
        self.assertEqual(self.evidence.trade.entry,D("1.10"))

    def test_approval_without_evidence_produces_no_intent(self):
        self.no_intent(self.build(evidence=None),"MISSING_EVIDENCE")

    def test_required_provenance_and_units_cannot_be_missing(self):
        for name in ("research_provenance","proposal_provenance","volume_units"):
            for value in (None,""," "," label ",True):
                with self.subTest(name=name,value=value),self.assertRaises(ValueError):
                    self.make_evidence(**{name:value})

    def test_volume_units_and_proposal_time_must_match_evidence(self):
        self.no_intent(self.build(proposal=self.make_proposal(volume_units="other-unit")),"UNITS_MISMATCH")
        self.no_intent(self.build(proposal=self.make_proposal(proposed_at=self.now+timedelta(seconds=1))),"PROPOSAL_TIME_MISMATCH")

    def test_invalid_basis_metadata_is_not_repaired(self):
        metadata = replace(self.instrument,price_basis=PriceBasis.ASK)
        evidence = self.make_evidence(instrument=metadata)
        result = self.build(risk=evidence.risk_decision,evidence=evidence)
        self.no_intent(result,"RISK_REJECTED")
        self.assertEqual(result.risk_reason,"SCOPE_MISMATCH")
        object.__setattr__(metadata,"price_basis","BID")
        with self.assertRaises(ValueError):
            self.make_evidence(instrument=metadata)

    def test_later_price_assumptions_are_explicit_without_claiming_a_historical_fill(self):
        later = self.now+timedelta(minutes=2)
        evidence = self.make_evidence(proposed_at=later,price_assumptions_at=later,
            account=replace(self.account,observed_at=later),instrument=replace(self.instrument,observed_at=later))
        proposal = self.make_proposal(proposed_at=later)
        intent = self.build(risk=evidence.risk_decision,proposal=proposal,evidence=evidence).intent
        self.assertEqual((intent.research_at,intent.price_assumptions_at,intent.proposed_at), (self.now,later,later))
        self.assertEqual(intent.entry,D("1.10"))
        self.assertNotEqual(intent.entry,self.signal.current_short_sma)
        for name in ("fill","fill_price","fill_at","execution_price","execution_at"):
            self.assertFalse(hasattr(intent,name))

    def test_future_price_evidence_and_non_utc_times_are_invalid(self):
        with self.assertRaises(ValueError):
            self.make_evidence(price_assumptions_at=self.now+timedelta(microseconds=1))
        for value in (None,"2026-01-01",self.now.replace(tzinfo=None),
                      self.now.astimezone(timezone(timedelta(hours=7)))):
            for field in ("proposed_at","price_assumptions_at"):
                with self.subTest(field=field,value=value),self.assertRaises(ValueError):
                    self.make_evidence(**{field:value})

    def test_proposal_before_signal_preserves_a63_stale_signal_rejection(self):
        earlier = self.now-timedelta(minutes=1)
        evidence = self.make_evidence(proposed_at=earlier,price_assumptions_at=earlier,
            account=replace(self.account,observed_at=earlier),instrument=replace(self.instrument,observed_at=earlier))
        result = self.build(risk=evidence.risk_decision,evidence=evidence)
        self.no_intent(result,"RISK_REJECTED")
        self.assertEqual(result.risk_reason,"STALE_SIGNAL")

    def test_exact_decimal_representation_and_a63_volume_are_preserved(self):
        trade = replace(self.trade,entry=D("1.10000"),stop=D("1.09000"))
        evidence = self.make_evidence(trade=trade,instrument=replace(self.instrument,volume_min=D("0.0100"),volume_step=D("0.0100")))
        proposal = self.make_proposal(trade=trade,volume=evidence.risk_decision.simulation_volume)
        intent = self.build(risk=evidence.risk_decision,proposal=proposal,evidence=evidence).intent
        self.assertEqual(intent.entry.as_tuple(),D("1.10000").as_tuple())
        self.assertEqual(intent.protective_stop.as_tuple(),D("1.09000").as_tuple())
        self.assertEqual(intent.volume.as_tuple(),evidence.risk_decision.simulation_volume.as_tuple())

    def test_even_numeric_equal_reformatted_prices_and_volume_do_not_replace_captured_values(self):
        self.no_intent(self.build(proposal=self.make_proposal(trade=replace(self.trade,entry=D("1.100")))),"TRADE_MISMATCH")
        self.no_intent(self.build(proposal=self.make_proposal(volume=D("0.090"))),"VOLUME_MISMATCH")

    def test_invalid_quantity_types_and_nonfinite_values_reject(self):
        for value in (None,True,1,0.09,"0.09",D("0"),D("-1"),D("NaN"),D("Infinity")):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.make_proposal(volume=value)

    def test_repetition_is_equal_and_does_not_mutate_inputs_or_reserve_budget(self):
        models = self.signal,self.risk,self.proposal,self.evidence
        before = tuple(map(asdict,models))
        first = self.build()
        self.assertEqual(first,self.build())
        fresh = self.make_evidence()
        self.assertEqual(first,self.build(risk=fresh.risk_decision,evidence=fresh))
        self.assertEqual(tuple(map(asdict,models)),before)
        self.assertEqual(self.account.pending_risk,D("50"))

    def test_ambient_decimal_context_cannot_change_intent(self):
        expected = self.build()
        with localcontext() as context:
            context.prec=2
            context.rounding=ROUND_UP
            context.traps[Inexact]=True
            self.assertEqual(self.build(),expected)

    def test_models_are_immutable_and_do_not_retain_market_series(self):
        outcome = self.build()
        for model,name,value in ((self.evidence,"volume_units","x"),(self.proposal,"volume",D("1")),
                                  (outcome.intent,"broker_execution_authorized",True),(outcome,"intent",None)):
            with self.assertRaises(FrozenInstanceError):
                setattr(model,name,value)
            self.assertFalse(hasattr(model,"__dict__"))
        def keys(value):
            if isinstance(value,dict):
                return set(value).union(*(keys(item) for item in value.values()))
            if isinstance(value,(tuple,list)):
                return set().union(*(keys(item) for item in value))
            return set()
        fields=keys(asdict(outcome.intent))
        self.assertFalse(fields.intersection({"bars","series","fill_price","order_id","action","type_filling","deviation","mt5","execution_adapter"}))

    def test_intent_model_cannot_bypass_binding_or_authorize_execution(self):
        intent=self.build().intent
        for changes in (dict(schema_version=True),dict(schema_version=2),dict(broker_execution_authorized=True),
                        dict(broker_execution_authorized=0),dict(proposal=self.make_proposal(volume=D("0.1")))):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                replace(intent,**changes)

    def test_direct_intent_constructor_rejects_invalid_nested_risk_with_value_error(self):
        intent=self.build().intent
        object.__setattr__(self.evidence,"risk_decision",None)
        with self.assertRaises(ValueError):
            replace(intent)

    def test_outcome_schema_cannot_mix_no_intent_with_created_plan(self):
        outcome=self.build()
        for changes in (dict(schema_version=True),dict(status="CREATED"),dict(reason="ELIGIBLE"),dict(intent=None),
                        dict(status=self.api.IntentStatus.NO_INTENT),dict(reason=self.api.IntentReason.RISK_REJECTED)):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                replace(outcome,**changes)

    def test_invalid_api_inputs_raise_sanitized_errors(self):
        secret="credential:C:/private/account.sqlite3"
        for name in ("signal","risk","proposal","evidence"):
            for value in ({},secret):
                with self.subTest(name=name),self.assertRaises(ValueError) as caught:
                    self.build(**{name:value})
                self.assertNotIn(secret,str(caught.exception))
        object.__setattr__(self.signal,"signal","BUY")
        with self.assertRaises(ValueError):
            self.build()

    def test_unexpected_a63_failure_propagates_without_fallback(self):
        failure=RuntimeError("injected risk failure")
        with patch.object(self.api,"evaluate_risk",side_effect=failure):
            with self.assertRaises(RuntimeError) as caught:
                self.build()
        self.assertIs(caught.exception,failure)

    def test_resource_isolation_on_binding_success_rejection_and_invalid_input(self):
        code = """
import os,sys
from datetime import date,datetime
sys.path[:0]=[SOURCE,TESTS]
from dataclasses import replace
from test_simulated_intents import SimulatedIntentTests
case=SimulatedIntentTests()
case.setUp()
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
    evidence=case.make_evidence()
    outcome=case.build(risk=evidence.risk_decision,evidence=evidence)
    assert outcome.status=='CREATED' and not outcome.intent.broker_execution_authorized
    assert case.build(evidence=None).reason=='MISSING_EVIDENCE'
    rejected=case.make_evidence(account=replace(case.account,pending_risk=None))
    assert case.build(risk=rejected.risk_decision,evidence=rejected).reason=='RISK_REJECTED'
    try:
        case.build(signal=None)
    except ValueError:
        pass
    else:
        raise AssertionError('invalid signal accepted')
finally:
    sys.setprofile(None)
assert 'MetaTrader5' not in sys.modules and 'sqlite3' not in sys.modules
"""
        code=code.replace("SOURCE",repr(str(ROOT/"src"))).replace("TESTS",repr(str(ROOT/"tests/offline")))
        result=subprocess.run([sys.executable,"-S","-B","-c",code],capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)


if __name__=="__main__":
    unittest.main()
