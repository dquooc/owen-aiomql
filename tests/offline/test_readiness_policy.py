"""A46 policy contracts: caller observations, explicit time, no acquisition."""

from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'src'))
from aiomql_engine.monitoring import observe, MonitoringWarning, Severity, WarningCode
from aiomql_engine.recovery import RecoveryStatus
from aiomql_engine.runtime_status import ReconciliationState, RuntimeErrorCategory, RuntimeState
from aiomql_engine.supervisor import (SupervisorHealth, SupervisorState, SupervisorJournalHealth,
    ConnectionStatus, CheckpointStatus, ShutdownStatus)


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('aiomql_engine.readiness'), 'A46 policy missing')
        from aiomql_engine.readiness import evaluate_readiness, ReadinessPolicy
        self.evaluate = evaluate_readiness
        self.Policy = ReadinessPolicy
        self.now = datetime(2026,11,29,tzinfo=timezone.utc)
        self.policy = self.Policy(evaluated_at=self.now, max_observation_age=timedelta(minutes=5))
        self.run = UUID('12345678-1234-4234-9234-123456789abc')
        self.snapshot = SupervisorHealth(SupervisorState.RUNNING,RuntimeState.RUNNING,
            ConnectionStatus.CONNECTED,None,None,None,RecoveryStatus.NOT_REQUESTED,
            ReconciliationState.NOT_ATTEMPTED,CheckpointStatus.NOT_ATTEMPTED,None,None,
            ShutdownStatus.NOT_ATTEMPTED,None,None)

    def report(self, **changes):
        return observe(observed_at=self.now,snapshot=replace(self.snapshot,**changes))

    def assessment(self, report=None, policy=None):
        return self.evaluate(self.report() if report is None else report,
                             self.policy if policy is None else policy)

    def codes(self, assessment):
        return [alert.code for alert in assessment.alerts]

    def test_running_fresh_connected_is_unknown_without_supported_verification(self):
        assessment = self.assessment()
        self.assertEqual(assessment.classification,'UNKNOWN')
        self.assertEqual(assessment.evidence_freshness,'FRESH')
        self.assertIn('UNSUPPORTED_READY_EVIDENCE',self.codes(assessment))
        self.assertFalse(assessment.actions_authorized)
        self.assertFalse(assessment.ready_supported)
        self.assertIsNone(assessment.operational_verification)

    def test_failed_and_degraded_supervisor(self):
        for state, expected, severity in (('FAILED','BLOCKED','CRITICAL'),('DEGRADED','DEGRADED','WARNING')):
            with self.subTest(state=state):
                result = self.assessment(self.report(state=SupervisorState(state),runtime_state=RuntimeState(state)))
                self.assertEqual(result.classification,expected)
                self.assertEqual(result.severity,severity)

    def test_stopping_and_confirmed_stopped_are_blocked_not_ready(self):
        for state, shutdown in (('STOPPING',ShutdownStatus.IN_PROGRESS),('STOPPED',ShutdownStatus.CONFIRMED)):
            with self.subTest(state=state):
                result = self.assessment(self.report(state=SupervisorState(state),runtime_state=RuntimeState(state),shutdown=shutdown))
                self.assertEqual(result.classification,'BLOCKED')
                self.assertIn('SUPERVISOR_INACTIVE',self.codes(result))
                self.assertFalse(result.actions_authorized)

    def test_unconfirmed_shutdown_is_critical_and_unknown_shutdown_stays_unknown(self):
        failed = self.report(state=SupervisorState.FAILED,shutdown=ShutdownStatus.UNCONFIRMED)
        self.assertEqual(self.assessment(failed).severity,'CRITICAL')
        unknown = self.assessment(self.report(shutdown=ShutdownStatus.UNKNOWN))
        self.assertEqual(unknown.classification,'UNKNOWN')
        self.assertIn('SHUTDOWN_UNCERTAIN',self.codes(unknown))

    def test_historical_failed_blocks_without_claiming_current_failure(self):
        from aiomql_engine.journal import JournalEntry
        record = JournalEntry(3,self.run,3,self.now,'ENGINE_FAILED',SupervisorState.FAILED,None,1)
        report = observe(observed_at=self.now,journal_entries=(record,))
        result = self.assessment(report)
        self.assertEqual(result.classification,'BLOCKED')
        self.assertEqual(result.severity,'CRITICAL')
        self.assertFalse(result.live_observation_present)
        alert = next(alert for alert in result.alerts if alert.code=='HISTORICAL_FAILURE')
        self.assertEqual(alert.evidence,'HISTORICAL')
        self.assertIsNone(result.operational_verification)

    def test_journal_failure_and_first_unconfirmed_append_degrade(self):
        from aiomql_engine.journal import JournalErrorCode
        report = self.report(journal=SupervisorJournalHealth(self.run,2,3,JournalErrorCode.STORAGE))
        result = self.assessment(report)
        self.assertEqual(result.classification,'DEGRADED')
        self.assertIn('JOURNAL_FAILURE',self.codes(result))
        self.assertIn('DURABILITY_UNCERTAIN',self.codes(result))
        self.assertEqual(report.confirmed_durable_sequence,2)
        self.assertEqual(report.first_unconfirmed_sequence,3)

    def test_disabled_journal_is_not_a_storage_failure(self):
        result = self.assessment()
        self.assertEqual(result.classification,'UNKNOWN')
        self.assertIn('JOURNAL_DISABLED',self.codes(result))
        self.assertNotIn('JOURNAL_FAILURE',self.codes(result))

    def test_missing_live_report_and_staleness_are_independent(self):
        missing = observe(observed_at=self.now)
        fresh = self.assessment(missing)
        self.assertFalse(fresh.live_observation_present)
        self.assertEqual(fresh.classification,'UNKNOWN')
        self.assertEqual(fresh.evidence_freshness,'FRESH')
        stale = self.assessment(missing,replace(self.policy,evaluated_at=self.now+timedelta(minutes=6)))
        self.assertEqual(stale.evidence_freshness,'STALE')
        self.assertIn('LIVE_STATUS_UNKNOWN',self.codes(stale))
        self.assertIn('OBSERVATION_STALE',self.codes(stale))
        self.assertEqual(stale.classification,'UNKNOWN')

    def test_stale_threshold_is_exact_and_never_reads_now(self):
        boundary = replace(self.policy,evaluated_at=self.now+timedelta(minutes=5))
        self.assertEqual(self.assessment(policy=boundary).evidence_freshness,'FRESH')
        after = replace(boundary,evaluated_at=boundary.evaluated_at+timedelta(microseconds=1))
        result = self.assessment(policy=after)
        self.assertEqual(result.evidence_freshness,'STALE')
        self.assertEqual(result.observation_age_us,300000001)
        self.assertEqual(result.classification,'UNKNOWN')

    def test_future_time_rejected_or_explicitly_tolerated(self):
        for delta in (timedelta(microseconds=1),timedelta(days=1)):
            with self.subTest(delta=delta),self.assertRaises(ValueError):
                self.assessment(policy=replace(self.policy,evaluated_at=self.now-delta))
        policy = replace(self.policy,evaluated_at=self.now-timedelta(seconds=1),future_tolerance=timedelta(seconds=1))
        result = self.assessment(policy=policy)
        self.assertEqual(result.evidence_freshness,'FUTURE_TOLERATED')
        self.assertEqual(result.observation_age_us,-1000000)
        self.assertEqual(result.classification,'UNKNOWN')
        self.assertIn('OBSERVATION_IN_FUTURE',self.codes(result))

    def test_invalid_policy_types_dates_and_thresholds_are_rejected(self):
        for changes in ({'evaluated_at':None},{'evaluated_at':self.now.replace(tzinfo=None)},
                        {'evaluated_at':self.now.astimezone(timezone(timedelta(hours=7)))},
                        {'max_observation_age':0},{'max_observation_age':timedelta(0)},
                        {'max_observation_age':timedelta(seconds=-1)}, {'future_tolerance':True},
                        {'future_tolerance':timedelta(seconds=-1)},
                        {'future_tolerance':timedelta(minutes=6)}, {'schema_version':True},{'schema_version':2}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                replace(self.policy,**changes)
        for policy in (None,{},object()):
            with self.subTest(policy=policy),self.assertRaises(ValueError):
                self.evaluate(self.report(),policy)

    def test_recovery_and_reconciliation_uncertainty_never_approve(self):
        for status in (RecoveryStatus.REQUESTED,RecoveryStatus.PENDING_RECONCILIATION):
            result = self.assessment(self.report(recovery=status,reconciliation=ReconciliationState.INDETERMINATE))
            self.assertEqual(result.classification,'UNKNOWN')
            self.assertIn('RECOVERY_UNCERTAIN',self.codes(result))
            self.assertIn('RECONCILIATION_UNKNOWN',self.codes(result))
            self.assertFalse(result.actions_authorized)
        self.assertEqual(self.assessment(self.report(recovery=RecoveryStatus.FAILED)).classification,'DEGRADED')
        self.assertEqual(self.assessment(self.report(reconciliation=ReconciliationState.REJECTED)).classification,'DEGRADED')

    def test_ready_is_unreachable_even_with_explicit_reconciliation_and_persistence(self):
        report = self.report(recovery=RecoveryStatus.COMPLETED,reconciliation=ReconciliationState.APPROVED,
                             checkpoint=CheckpointStatus.PRESENT,checkpoint_completed_through=self.now,
                             checkpoint_advanced=True,journal=SupervisorJournalHealth(self.run,3))
        result = self.assessment(report)
        self.assertEqual(result.classification,'UNKNOWN')
        self.assertFalse(result.ready_supported)
        self.assertFalse(result.actions_authorized)
        self.assertIsNone(result.operational_verification)

    def test_known_critical_failure_dominates_missing_stale_and_durability_alerts(self):
        from aiomql_engine.journal import JournalErrorCode
        report = self.report(state=SupervisorState.FAILED,runtime_state=RuntimeState.FAILED,
                             journal=SupervisorJournalHealth(self.run,2,3,JournalErrorCode.STORAGE))
        result = self.assessment(report,replace(self.policy,evaluated_at=self.now+timedelta(days=1)))
        self.assertEqual(result.classification,'BLOCKED')
        self.assertEqual(result.severity,'CRITICAL')
        self.assertEqual(result.alerts[0].severity,'CRITICAL')
        self.assertIn('OBSERVATION_STALE',self.codes(result))
        self.assertIn('JOURNAL_FAILURE',self.codes(result))

    def test_contradictory_or_sensitive_report_fields_are_rejected(self):
        report = self.report()
        for changes in ({'schema_version':2},{'schema_version':True},{'observed_at':'private'},
                        {'supervisor_state':'private'},{'runtime_health':'ACTIVE'},
                        {'checkpoint_advanced':{'password':'private'}},{'last_error':RuntimeError('private')},
                        {'reconciliation_approved':True},{'recovery_completed':True},
                        {'confirmed_durable_sequence':-1},{'journal':'ENABLED'},
                        {'severity':Severity.CRITICAL},{'warnings':list(report.warnings)},
                        {'warnings':(MonitoringWarning(WarningCode.SUPERVISOR_FAILED,Severity.CRITICAL),)}):
            with self.subTest(changes=changes),self.assertRaises(ValueError) as error:
                self.assessment(replace(report,**changes))
            self.assertNotIn('private',str(error.exception))
        failed = self.report(state=SupervisorState.FAILED)
        with self.assertRaises(ValueError):
            self.assessment(replace(failed,severity=Severity.INFO))

    def test_malformed_snapshot_and_report_types_fail_closed(self):
        for value in (None,{},object(),self.snapshot):
            with self.subTest(kind=type(value)),self.assertRaises(ValueError):
                self.evaluate(value,self.policy)
        from aiomql_engine.monitoring import MonitoringReport
        with self.assertRaises(ValueError):
            self.evaluate(object.__new__(MonitoringReport),self.policy)

    def test_immutable_alerts_and_json_are_stable_and_sanitized(self):
        result = self.assessment()
        self.assertEqual(result,self.assessment())
        self.assertEqual(json.dumps(result.to_dict(),sort_keys=True),json.dumps(self.assessment().to_dict(),sort_keys=True))
        data = result.to_dict()
        self.assertEqual(set(data),{'schema_version','classification','evaluated_at','observed_at',
            'evidence_freshness','observation_age_us','live_observation_present','operational_verification',
            'ready_supported','actions_authorized','alerts','severity'})
        self.assertEqual(data['evaluated_at'],'2026-11-29T00:00:00.000000Z')
        self.assertIsNone(data['operational_verification'])
        self.assertFalse(data['actions_authorized'])
        for forbidden in ('password','account_id','database_path','server','traceback','exception'):
            self.assertNotIn(forbidden,json.dumps(data))
        with self.assertRaises(FrozenInstanceError):
            result.classification='READY'
        with self.assertRaises(FrozenInstanceError):
            result.alerts[0].severity='private'
        with self.assertRaises(TypeError):
            result.alerts[0]=None
        data['alerts'][0]['code']='private'
        self.assertNotIn('private',json.dumps(result.to_dict()))

    def test_alert_order_and_size_are_bounded(self):
        from aiomql_engine.readiness import AlertCode
        result = self.assessment(self.report(state=SupervisorState.FAILED,shutdown=ShutdownStatus.UNCONFIRMED,
                                             last_error=RuntimeErrorCategory.SHUTDOWN))
        rank={'CRITICAL':0,'WARNING':1,'INFO':2}
        pairs=[(rank[alert.severity],alert.code.value) for alert in result.alerts]
        self.assertEqual(pairs,sorted(pairs))
        self.assertEqual(len(self.codes(result)),len(set(self.codes(result))))
        self.assertLessEqual(len(result.alerts),len(AlertCode))

    def test_no_resource_acquisition_for_valid_and_invalid_inputs(self):
        report = self.report()
        with patch('sqlite3.connect',side_effect=AssertionError('SQLite')), \
             patch('builtins.open',side_effect=AssertionError('file')), \
             patch('pathlib.Path.open',side_effect=AssertionError('path')), \
             patch('socket.socket',side_effect=AssertionError('network')), \
             patch('threading.Thread.start',side_effect=AssertionError('thread')), \
             patch('subprocess.Popen',side_effect=AssertionError('process')), \
             patch('asyncio.create_task',side_effect=AssertionError('task')), \
             patch('aiomql_engine.supervisor.EngineSupervisor.__init__',side_effect=AssertionError('supervisor')), \
             patch('aiomql_engine.ledger_api.load_ledger',side_effect=AssertionError('ledger')), \
             patch('aiomql_engine.mt5_readonly._load_sdk',side_effect=AssertionError('SDK')):
            self.assessment(report).to_dict()
            with self.assertRaises(ValueError):
                self.assessment(replace(report,journal_error=RuntimeError('private')))

    def test_subprocess_never_imports_storage_sdk_or_reads_clock(self):
        script = """
from datetime import datetime,timedelta,timezone
import json
import sys
from aiomql_engine.monitoring import observe
from aiomql_engine.readiness import ReadinessPolicy,evaluate_readiness
now=datetime(2026,11,29,tzinfo=timezone.utc)
report=observe(observed_at=now)
policy=ReadinessPolicy(evaluated_at=now,max_observation_age=timedelta(minutes=5))
def audit(event,args):
    if event in ('open','subprocess.Popen','_thread.start_new_thread') or event.startswith(('sqlite3.','socket.')):
        raise AssertionError('resource access')
    if event=='import' and args[0] in ('MetaTrader5','sqlite3','aiomql','aiomql_engine.journal'):
        raise AssertionError('resource import')
def profile(frame,event,arg):
    if event=='c_call' and getattr(arg,'__name__','') in ('now','utcnow','time','monotonic'):
        raise AssertionError('clock read')
sys.addaudithook(audit)
sys.setprofile(profile)
result=evaluate_readiness(report,policy)
assert result.classification=='UNKNOWN'
json.dumps(result.to_dict())
for value in (None,object(),{}):
    try:
        evaluate_readiness(value,policy)
    except ValueError:
        pass
    else:
        raise AssertionError('invalid report accepted')
sys.setprofile(None)
assert 'MetaTrader5' not in sys.modules and 'sqlite3' not in sys.modules
assert 'aiomql' not in sys.modules and 'aiomql_engine.journal' not in sys.modules
"""
        result = subprocess.run([sys.executable,'-S','-B','-c',script],cwd=ROOT,
                                env={**os.environ,'PYTHONPATH':str(ROOT/'src')},capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_extreme_valid_time_thresholds_do_not_overflow(self):
        policy = self.Policy(evaluated_at=self.now-timedelta(seconds=1),
                             max_observation_age=timedelta.max,future_tolerance=timedelta.max)
        self.assertEqual(self.assessment(policy=policy).evidence_freshness,'FUTURE_TOLERATED')

    def test_uninitialized_nested_warning_is_rejected_safely(self):
        report = replace(self.report(),warnings=(object.__new__(MonitoringWarning),))
        with self.assertRaisesRegex(ValueError,'^Invalid readiness evidence or policy[.]$'):
            self.assessment(report)

    def test_all_supported_lifecycle_recovery_combinations_keep_ready_unreachable(self):
        count = 0
        for state in SupervisorState:
            for runtime in (None,*RuntimeState):
                for recovery in RecoveryStatus:
                    for reconciliation in ReconciliationState:
                        changes = dict(state=state,runtime_state=runtime,recovery=recovery,
                            reconciliation=reconciliation,
                            shutdown=ShutdownStatus.CONFIRMED if state is SupervisorState.STOPPED else ShutdownStatus.NOT_ATTEMPTED)
                        if reconciliation is ReconciliationState.APPROVED:
                            changes.update(checkpoint=CheckpointStatus.PRESENT,checkpoint_completed_through=self.now)
                        try:
                            report = self.report(**changes)
                        except ValueError:
                            continue  # Outside the existing monitoring contract.
                        result = self.assessment(report)
                        self.assertNotEqual(result.classification,'READY')
                        self.assertFalse(result.actions_authorized)
                        self.assertIsNone(result.operational_verification)
                        count += 1
        self.assertGreater(count,1000)

    def test_lossy_historical_page_summaries_keep_failures_and_unknowns_distinct(self):
        from aiomql_engine.journal import JournalEntry
        other = UUID('87654321-4321-4321-9321-cba987654321')
        def entry(state,sequence,identifier,run):
            return JournalEntry(identifier,run,sequence,self.now,
                'SUPERVISOR_CREATED' if state is SupervisorState.CREATED else 'ENGINE_'+state.value,state,None,1)
        failed_then_other = (entry(SupervisorState.FAILED,3,3,self.run),entry(SupervisorState.CREATED,1,4,other))
        historical = observe(observed_at=self.now,journal_entries=failed_then_other)
        self.assertEqual(historical.historical_state,'CREATED')
        self.assertEqual(self.assessment(historical).classification,'BLOCKED')
        newer_then_other = (entry(SupervisorState.STOPPING,4,4,self.run),entry(SupervisorState.CREATED,1,5,other))
        snapshot = replace(self.snapshot,journal=SupervisorJournalHealth(self.run,3))
        report = observe(observed_at=self.now,snapshot=snapshot,journal_entries=newer_then_other)
        result = self.assessment(report)
        self.assertEqual(result.classification,'UNKNOWN')
        self.assertIn('EVIDENCE_NEWER_THAN_SNAPSHOT',self.codes(result))
        self.assertEqual(report.confirmed_durable_sequence,3)
        running = observe(observed_at=self.now,journal_entries=(entry(SupervisorState.RUNNING,3,3,self.run),))
        self.assertEqual(self.assessment(running).classification,'UNKNOWN')
        self.assertFalse(self.assessment(running).live_observation_present)

    def test_public_assessment_constructors_cannot_fabricate_ready_or_metadata(self):
        from aiomql_engine.readiness import ReadinessState, ReadinessAlert, AlertCode, EvidenceCategory
        result = self.assessment()
        for changes in ({'classification':ReadinessState.READY},{'schema_version':True},
                        {'observation_age_us':{'password':'private'}},{'alerts':list(result.alerts)},
                        {'evaluated_at':self.now.replace(tzinfo=None)},
                        {'alerts':()},{'severity':Severity.CRITICAL}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                replace(result,**changes)
        for code,severity,evidence in (('private',Severity.INFO,EvidenceCategory.LIMITATION),
            (AlertCode.UNSUPPORTED_READY_EVIDENCE,'private',EvidenceCategory.LIMITATION),
            (AlertCode.UNSUPPORTED_READY_EVIDENCE,Severity.INFO,{'path':'private'}),
            (AlertCode.SUPERVISOR_FAILED,Severity.INFO,EvidenceCategory.OBSERVATION),
            (AlertCode.SUPERVISOR_FAILED,Severity.CRITICAL,EvidenceCategory.HISTORICAL)):
            with self.subTest(code=code),self.assertRaises(ValueError):
                ReadinessAlert(code,severity,evidence)
        with self.assertRaises(FrozenInstanceError):
            self.policy.future_tolerance=timedelta(seconds=1)
