"""A47 independent readiness/alert safety regressions; offline observations only."""

from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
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
from aiomql_engine.journal import JournalEntry, JournalErrorCode
from aiomql_engine.monitoring import (observe, MonitoringReport, MonitoringWarning, Severity, WarningCode)
from aiomql_engine.readiness import (evaluate_readiness, ReadinessPolicy, ReadinessAssessment, ReadinessAlert,
    ReadinessState, EvidenceFreshness, EvidenceCategory, AlertCode)
from aiomql_engine.recovery import RecoveryStatus
from aiomql_engine.runtime_status import ReconciliationState, RuntimeErrorCategory, RuntimeState
from aiomql_engine.supervisor import (SupervisorHealth, SupervisorJournalHealth, SupervisorState,
    ConnectionStatus, CheckpointStatus, ShutdownStatus)


class ReadinessAdversarialTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026,11,29,tzinfo=timezone.utc)
        self.run = UUID('12345678-1234-4234-9234-123456789abc')
        self.other = UUID('87654321-4321-4321-9321-cba987654321')
        self.policy = ReadinessPolicy(evaluated_at=self.now,max_observation_age=timedelta(minutes=5))
        self.snapshot = SupervisorHealth(SupervisorState.RUNNING,RuntimeState.RUNNING,ConnectionStatus.CONNECTED,
            None,None,None,RecoveryStatus.NOT_REQUESTED,ReconciliationState.NOT_ATTEMPTED,
            CheckpointStatus.NOT_ATTEMPTED,None,None,ShutdownStatus.NOT_ATTEMPTED,None,None)

    def entry(self, state, sequence, *, identifier=None, run=None, error=None):
        state = SupervisorState(state)
        return JournalEntry(sequence if identifier is None else identifier,self.run if run is None else run,
            sequence,self.now,'SUPERVISOR_CREATED' if state is SupervisorState.CREATED else 'ENGINE_'+state.value,
            state,error,1)

    def report(self, **changes):
        return observe(observed_at=self.now,snapshot=replace(self.snapshot,**changes))

    def assess(self, report=None, policy=None):
        return evaluate_readiness(self.report() if report is None else report,
                                  self.policy if policy is None else policy)

    def test_missing_live_with_historical_warning_remains_unknown(self):
        record = self.entry('STOPPED',5,error=RuntimeErrorCategory.READ)
        report = observe(observed_at=self.now,journal_entries=(record,))
        policies = (self.policy,replace(self.policy,evaluated_at=self.now+timedelta(minutes=6)),
                    replace(self.policy,evaluated_at=self.now-timedelta(seconds=1),future_tolerance=timedelta(seconds=1)))
        for policy in policies:
            with self.subTest(time=policy.evaluated_at):
                result = self.assess(report,policy)
                self.assertEqual(result.classification,'UNKNOWN')
                self.assertEqual(result.severity,'WARNING')
                self.assertFalse(result.live_observation_present)
                self.assertIn('HISTORICAL_FAILURE',[alert.code for alert in result.alerts])
                self.assertFalse(result.actions_authorized)

    def test_presence_flag_cannot_contradict_missing_observation_alert(self):
        missing = self.assess(observe(observed_at=self.now))
        present = self.assess(self.report(state=SupervisorState.DEGRADED))
        for result in (missing,present):
            with self.subTest(present=result.live_observation_present),self.assertRaises(ValueError):
                replace(result,live_observation_present=not result.live_observation_present)

    def test_stale_indicator_and_alert_cannot_contradict_each_other(self):
        fresh = self.assess()
        stale = self.assess(policy=replace(self.policy,evaluated_at=self.now+timedelta(minutes=6)))
        cases = ((fresh,{'evidence_freshness':EvidenceFreshness.STALE}),
                 (stale,{'evidence_freshness':EvidenceFreshness.FRESH}),
                 (stale,{'alerts':tuple(alert for alert in stale.alerts if alert.code is not AlertCode.OBSERVATION_STALE),
                         'severity':Severity.INFO}))
        for result,changes in cases:
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                replace(result,**changes)

    def test_future_indicator_and_alert_cannot_contradict_each_other(self):
        skew = self.assess(policy=replace(self.policy,evaluated_at=self.now-timedelta(seconds=1),
                                         future_tolerance=timedelta(seconds=1)))
        with self.assertRaises(ValueError):
            replace(skew,alerts=tuple(alert for alert in skew.alerts if alert.code is not AlertCode.OBSERVATION_IN_FUTURE),
                    severity=Severity.INFO)
        future_alert = ReadinessAlert(AlertCode.OBSERVATION_IN_FUTURE,Severity.WARNING,EvidenceCategory.FRESHNESS)
        with self.assertRaises(ValueError):
            replace(self.assess(),alerts=(future_alert,*self.assess().alerts),severity=Severity.WARNING)

    def dense_report(self):
        return observe(observed_at=self.now,
            snapshot=replace(self.snapshot,state=SupervisorState.FAILED,runtime_state=RuntimeState.DEGRADED,
                recovery=RecoveryStatus.FAILED,reconciliation=ReconciliationState.REJECTED,
                last_error=RuntimeErrorCategory.SHUTDOWN,shutdown=ShutdownStatus.UNCONFIRMED,
                journal=SupervisorJournalHealth(self.run,0,1,JournalErrorCode.STORAGE)),
            journal_entries=(self.entry('FAILED',3,run=self.other,error=RuntimeErrorCategory.STARTUP),))

    def test_ready_search_with_independent_durability_and_lifecycle_combinations(self):
        positions={'CREATED':1,'STARTING':2,'RUNNING':3,'DEGRADED':3,'STOPPING':4,'STOPPED':5,'FAILED':3}
        count = 0
        for state in SupervisorState:
            for runtime in (None,*RuntimeState):
                for recovery in RecoveryStatus:
                    for reconciliation in ReconciliationState:
                        for journal_mode in ('disabled','confirmed','failed'):
                            if journal_mode=='disabled':
                                journal=None
                            elif journal_mode=='confirmed':
                                journal=SupervisorJournalHealth(self.run,positions[state.value])
                            else:
                                first=1 if state is SupervisorState.CREATED else 2
                                journal=SupervisorJournalHealth(self.run,first-1,first,JournalErrorCode.STORAGE)
                            changes=dict(state=state,runtime_state=runtime,recovery=recovery,
                                reconciliation=reconciliation,journal=journal,
                                shutdown=ShutdownStatus.CONFIRMED if state is SupervisorState.STOPPED else ShutdownStatus.NOT_ATTEMPTED)
                            if reconciliation is ReconciliationState.APPROVED:
                                changes.update(checkpoint=CheckpointStatus.PRESENT,checkpoint_completed_through=self.now)
                            try:
                                report=self.report(**changes)
                            except ValueError:
                                continue  # Input was not supported by MonitoringReport's own producer.
                            result=self.assess(report)
                            self.assertNotEqual(result.classification,'READY')
                            self.assertFalse(result.ready_supported)
                            self.assertFalse(result.actions_authorized)
                            self.assertIsNone(result.operational_verification)
                            count+=1
        self.assertGreater(count,3000)

    def test_missing_live_critical_history_remains_blocked(self):
        report=observe(observed_at=self.now,journal_entries=(self.entry('FAILED',3),))
        for delta in (timedelta(0),timedelta(days=100)):
            result=self.assess(report,replace(self.policy,evaluated_at=self.now+delta))
            self.assertEqual(result.classification,'BLOCKED')
            self.assertEqual(result.severity,'CRITICAL')
            self.assertFalse(result.live_observation_present)
            self.assertIn('LIVE_STATUS_UNKNOWN',[alert.code for alert in result.alerts])

    def test_live_degradation_is_not_downgraded_by_staleness(self):
        report=self.report(state=SupervisorState.DEGRADED,runtime_state=RuntimeState.DEGRADED)
        for delta in (timedelta(0),timedelta(minutes=6)):
            result=self.assess(report,replace(self.policy,evaluated_at=self.now+delta))
            self.assertEqual(result.classification,'DEGRADED')
            self.assertEqual(result.severity,'WARNING')
            self.assertTrue(result.live_observation_present)

    def test_alert_dense_valid_input_preserves_every_critical_and_warning(self):
        report=self.dense_report()
        result=self.assess(report,replace(self.policy,evaluated_at=self.now+timedelta(days=1)))
        alerts={alert.code.value:alert for alert in result.alerts}
        self.assertGreaterEqual(len(alerts),12)
        for warning in report.warnings:
            self.assertIn(warning.code.value,alerts)
            self.assertEqual(warning.severity,alerts[warning.code.value].severity)
        self.assertEqual(result.classification,'BLOCKED')
        self.assertEqual(result.severity,'CRITICAL')
        for code in ('SUPERVISOR_FAILED','SHUTDOWN_UNCONFIRMED','HISTORICAL_FAILURE'):
            self.assertEqual(alerts[code].severity,'CRITICAL')
        self.assertIn('OBSERVATION_STALE',alerts)
        self.assertIn('NO_CONFIRMED_EVENTS',alerts)
        self.assertLessEqual(len(result.alerts),len(AlertCode))
        ranks={'CRITICAL':0,'WARNING':1,'INFO':2}
        ordering=[(ranks[alert.severity],alert.code.value) for alert in result.alerts]
        self.assertEqual(ordering,sorted(ordering))

    def test_saturated_warning_input_is_rejected_without_silent_truncation(self):
        critical={WarningCode.SUPERVISOR_FAILED,WarningCode.RUNTIME_FAILED,
                  WarningCode.SHUTDOWN_UNCONFIRMED,WarningCode.HISTORICAL_FAILURE}
        informational={WarningCode.LIVE_STATUS_UNKNOWN,WarningCode.RECONCILIATION_UNKNOWN}
        warnings=tuple(MonitoringWarning(code,Severity.CRITICAL if code in critical else
                       Severity.INFO if code in informational else Severity.WARNING) for code in WarningCode)
        report=replace(self.report(),warnings=warnings,severity=Severity.CRITICAL)
        for collection in (warnings,(*warnings,warnings[0]),list(warnings)):
            with self.subTest(length=len(collection)),self.assertRaises(ValueError):
                self.assess(replace(report,warnings=collection))

    def test_alert_duplicates_and_unsorted_collections_cannot_hide_critical(self):
        result=self.assess(self.dense_report())
        for collection in ((result.alerts[0],*result.alerts),tuple(reversed(result.alerts)),
                           list(result.alerts),(*result.alerts,)*(len(AlertCode)+1)):
            with self.subTest(kind=type(collection),length=len(collection)),self.assertRaises(ValueError):
                replace(result,alerts=collection)
        for classification in (ReadinessState.DEGRADED,ReadinessState.UNKNOWN,ReadinessState.READY):
            with self.subTest(classification=classification),self.assertRaises(ValueError):
                replace(result,classification=classification)
        with self.assertRaises(ValueError):
            replace(result,severity=Severity.INFO)

    def test_valid_historical_running_is_only_an_observation(self):
        report=observe(observed_at=self.now,journal_entries=(self.entry('RUNNING',3),))
        result=self.assess(report)
        self.assertEqual(result.classification,'UNKNOWN')
        self.assertEqual(result.evidence_freshness,'FRESH')
        self.assertFalse(result.live_observation_present)
        self.assertIsNone(result.operational_verification)
        self.assertFalse(result.actions_authorized)

    def test_unconfirmed_sequence_is_not_promoted_by_a_stored_record(self):
        report=observe(observed_at=self.now,
            snapshot=replace(self.snapshot,journal=SupervisorJournalHealth(self.run,2,3,JournalErrorCode.INTERRUPTED)),
            journal_entries=(self.entry('RUNNING',3),))
        before=report.to_dict()
        result=self.assess(report)
        self.assertEqual(result.classification,'DEGRADED')
        self.assertEqual(report.to_dict(),before)
        self.assertEqual((report.confirmed_durable_sequence,report.first_unconfirmed_sequence),(2,3))
        self.assertIn('DURABILITY_UNCERTAIN',[alert.code for alert in result.alerts])
        self.assertFalse(result.actions_authorized)

    def test_approved_reconciliation_and_recovery_never_authorize_any_action(self):
        report=self.report(recovery=RecoveryStatus.COMPLETED,reconciliation=ReconciliationState.APPROVED,
                           checkpoint=CheckpointStatus.PRESENT,checkpoint_completed_through=self.now,
                           checkpoint_advanced=True,journal=SupervisorJournalHealth(self.run,3))
        result=self.assess(report)
        self.assertEqual(result.classification,'UNKNOWN')
        self.assertFalse(result.actions_authorized)
        self.assertFalse(result.ready_supported)
        self.assertIsNone(result.operational_verification)
        with self.assertRaises(ValueError):
            replace(result,classification=ReadinessState.READY)

    def test_datetime_extremes_are_exact_without_overflow(self):
        minimum=datetime.min.replace(tzinfo=timezone.utc)
        maximum=datetime.max.replace(tzinfo=timezone.utc)
        for observed,evaluated in ((minimum,maximum),(maximum,minimum),(minimum,minimum),(maximum,maximum)):
            report=observe(observed_at=observed)
            policy=ReadinessPolicy(evaluated_at=evaluated,max_observation_age=timedelta.max,
                                   future_tolerance=timedelta.max)
            result=self.assess(report,policy)
            age=evaluated-observed
            exact=(age.days*86400+age.seconds)*1000000+age.microseconds
            self.assertEqual(result.observation_age_us,exact)
            self.assertEqual(result.classification,'UNKNOWN')
            json.dumps(result.to_dict(),allow_nan=False)
        with self.assertRaises(ValueError):
            self.assess(observe(observed_at=maximum),ReadinessPolicy(evaluated_at=minimum,
                        max_observation_age=timedelta.max))

    def test_microsecond_threshold_and_future_tolerance_boundaries(self):
        policy=replace(self.policy,max_observation_age=timedelta(microseconds=1))
        for age,expected in ((0,'FRESH'),(1,'FRESH'),(2,'STALE')):
            result=self.assess(policy=replace(policy,evaluated_at=self.now+timedelta(microseconds=age)))
            self.assertEqual(result.evidence_freshness,expected)
            self.assertEqual(result.observation_age_us,age)
        future=replace(policy,evaluated_at=self.now-timedelta(microseconds=1),future_tolerance=timedelta(microseconds=1))
        self.assertEqual(self.assess(policy=future).evidence_freshness,'FUTURE_TOLERATED')
        with self.assertRaises(ValueError):
            self.assess(policy=replace(future,evaluated_at=self.now-timedelta(microseconds=2)))
        for threshold in (timedelta(0),timedelta(microseconds=-1),True,None):
            with self.subTest(threshold=threshold),self.assertRaises(ValueError):
                replace(self.policy,max_observation_age=threshold)

    def test_timezone_conversion_must_be_explicit_and_never_uses_host_time(self):
        offset=self.now.astimezone(timezone(timedelta(hours=7)))
        for timestamp in (offset,self.now.replace(tzinfo=None),self.now.replace(tzinfo=timezone(timedelta(0),'custom-zero'))):
            with self.subTest(timestamp=timestamp),self.assertRaises(ValueError):
                replace(self.policy,evaluated_at=timestamp)
            with self.assertRaises(ValueError):
                self.assess(replace(self.report(),observed_at=timestamp))
        normalized=offset.astimezone(timezone.utc)
        self.assertEqual(self.assess(policy=replace(self.policy,evaluated_at=normalized)),self.assess())

    def test_contradictory_report_boolean_durability_and_warning_evidence_rejected(self):
        report=self.report(journal=SupervisorJournalHealth(self.run,3))
        changes=({'first_unconfirmed_sequence':3,'journal_error':JournalErrorCode.STORAGE},
                 {'first_unconfirmed_sequence':5,'journal_error':JournalErrorCode.STORAGE},
                 {'confirmed_durable_sequence':False},{'recovery_completed':True},
                 {'reconciliation_approved':True},{'checkpoint_advanced':True},
                 {'historical_run_id':self.other},{'severity':Severity.CRITICAL},
                 {'warnings':()},{'journal_error':'account-private'})
        for change in changes:
            with self.subTest(change=change),self.assertRaises(ValueError) as error:
                self.assess(replace(report,**change))
            self.assertNotIn('private',str(error.exception))

    def test_malformed_objects_and_policy_versions_fail_closed(self):
        for report in (None,{},object(),object.__new__(MonitoringReport)):
            with self.subTest(report_type=type(report)),self.assertRaises(ValueError):
                evaluate_readiness(report,self.policy)
        for policy in (None,{},object(),object.__new__(ReadinessPolicy)):
            with self.subTest(policy_type=type(policy)),self.assertRaises(ValueError):
                evaluate_readiness(self.report(),policy)
        for value in (False,True,0,2,'1'):
            with self.subTest(version=value),self.assertRaises(ValueError):
                replace(self.policy,schema_version=value)
        bad=replace(self.report(),warnings=(object.__new__(MonitoringWarning),))
        with self.assertRaises(ValueError):
            self.assess(bad)
        with self.assertRaises(ValueError):
            object.__new__(ReadinessAssessment).to_dict()

    def test_deep_immutability_and_json_privacy_remain_stable(self):
        report=self.dense_report()
        first=self.assess(report)
        self.assertEqual(first,self.assess(report))
        payload=first.to_dict()
        self.assertEqual(json.loads(json.dumps(payload,sort_keys=True,allow_nan=False)),payload)
        for key,value in (('classification',ReadinessState.READY),('actions_authorized',True),
                          ('operational_verification',True)):
            with self.subTest(key=key),self.assertRaises((FrozenInstanceError,TypeError,AttributeError)):
                setattr(first,key,value)
        with self.assertRaises(FrozenInstanceError):
            first.alerts[0].severity=Severity.INFO
        with self.assertRaises(TypeError):
            first.alerts[0]=None
        payload['alerts'].append({'password':'private'})
        for text in ('password','account_id','server','login','database_path','traceback','private',str(self.run)):
            self.assertNotIn(text,json.dumps(first.to_dict()))
        self.assertIsNone(first.to_dict()['operational_verification'])
        self.assertFalse(first.to_dict()['actions_authorized'])
        self.assertFalse(first.to_dict()['ready_supported'])

    def test_valid_and_rejected_inputs_use_no_forbidden_resources(self):
        report=self.dense_report()
        missing=observe(observed_at=self.now,journal_entries=(self.entry('STOPPED',5,error=RuntimeErrorCategory.READ),))
        invalid=replace(self.report(),last_error=RuntimeError('password-private'))
        with patch('sqlite3.connect',side_effect=AssertionError('SQLite')), \
             patch('builtins.open',side_effect=AssertionError('file')), \
             patch('pathlib.Path.open',side_effect=AssertionError('path')), \
             patch('socket.socket',side_effect=AssertionError('network')), \
             patch('threading.Thread.start',side_effect=AssertionError('thread')), \
             patch('subprocess.Popen',side_effect=AssertionError('process')), \
             patch('asyncio.create_task',side_effect=AssertionError('task')), \
             patch('aiomql_engine.supervisor.EngineSupervisor.__init__',side_effect=AssertionError('Supervisor')), \
             patch('aiomql_engine.mt5_readonly._load_sdk',side_effect=AssertionError('SDK')), \
             patch('aiomql_engine.ledger_api.load_ledger',side_effect=AssertionError('ledger')):
            self.assess(report).to_dict()
            self.assertEqual(self.assess(missing).classification,'UNKNOWN')
            for value in (None,{},invalid):
                with self.assertRaises(ValueError):
                    evaluate_readiness(value,self.policy)
            with self.assertRaises(ValueError):
                replace(self.assess(),evidence_freshness=EvidenceFreshness.STALE)

    def test_first_call_and_rejected_inputs_never_import_resources_or_read_clock(self):
        script="""
from dataclasses import replace
from datetime import datetime,timedelta,timezone
import json
import sys
from aiomql_engine.monitoring import observe
from aiomql_engine.readiness import ReadinessPolicy,evaluate_readiness
now=datetime(2026,11,29,tzinfo=timezone.utc)
report=observe(observed_at=now)
policy=ReadinessPolicy(evaluated_at=now,max_observation_age=timedelta(minutes=5))
invalid=replace(report,journal_error='password-private')
def audit(event,args):
    if event in ('open','subprocess.Popen','_thread.start_new_thread') or event.startswith(('sqlite3.','socket.')):
        raise AssertionError('forbidden resource')
    if event=='import' and args[0] in ('MetaTrader5','sqlite3','aiomql','aiomql_engine.journal'):
        raise AssertionError('forbidden import')
def profile(frame,event,arg):
    if event=='c_call' and getattr(arg,'__name__','') in ('now','utcnow','time','monotonic'):
        raise AssertionError('implicit clock')
sys.addaudithook(audit)
sys.setprofile(profile)
for source in (report,None,{},invalid):
    try:
        result=evaluate_readiness(source,policy)
        json.dumps(result.to_dict())
    except ValueError:
        assert source is not report
    else:
        assert source is report
        assert result.classification=='UNKNOWN' and not result.actions_authorized
sys.setprofile(None)
assert 'MetaTrader5' not in sys.modules and 'sqlite3' not in sys.modules
assert 'aiomql_engine.journal' not in sys.modules and 'aiomql' not in sys.modules
"""
        result=subprocess.run([sys.executable,'-S','-B','-c',script],cwd=ROOT,
            env={**os.environ,'PYTHONPATH':str(ROOT/'src')},capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_serialization_revalidates_mutated_presence_and_freshness(self):
        for field,value in (('live_observation_present',False),('evidence_freshness',EvidenceFreshness.FRESH)):
            result=self.assess(policy=replace(self.policy,evaluated_at=self.now+timedelta(minutes=6)))
            object.__setattr__(result,field,value)  # Deliberately bypass frozen assignment for the boundary check.
            with self.subTest(field=field),self.assertRaises(ValueError):
                result.to_dict()

    def test_late_historical_critical_dominates_many_lower_severity_signals(self):
        report=observe(observed_at=self.now,
            snapshot=replace(self.snapshot,state=SupervisorState.DEGRADED,runtime_state=RuntimeState.DEGRADED,
                recovery=RecoveryStatus.FAILED,reconciliation=ReconciliationState.REJECTED,
                last_error=RuntimeErrorCategory.READ,shutdown=ShutdownStatus.UNKNOWN,
                journal=SupervisorJournalHealth(self.run,0,1,JournalErrorCode.STORAGE)),
            journal_entries=(self.entry('FAILED',3,run=self.other),))
        self.assertGreaterEqual(len(report.warnings),9)
        self.assertNotEqual(report.warnings[0].severity,'CRITICAL')
        result=self.assess(report,replace(self.policy,evaluated_at=self.now+timedelta(days=1)))
        self.assertEqual(result.classification,'BLOCKED')
        self.assertEqual(result.alerts[0].code,'HISTORICAL_FAILURE')
        self.assertEqual(result.alerts[0].severity,'CRITICAL')
        for warning in report.warnings:
            self.assertIn(warning.code.value,[alert.code.value for alert in result.alerts])
