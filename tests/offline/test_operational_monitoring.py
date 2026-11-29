"""A41 pure monitoring contracts; no engine creation or native SDK."""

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
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from aiomql_engine.recovery import RecoveryStatus
from aiomql_engine.runtime_status import ReconciliationState,RuntimeState
from aiomql_engine.supervisor import (
    SupervisorHealth,SupervisorState,ConnectionStatus,CheckpointStatus,ShutdownStatus,
    SupervisorJournalHealth,
)


class MonitoringTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('aiomql_engine.monitoring'),'A41 monitor missing')
        from aiomql_engine.monitoring import observe
        self.observe=observe
        self.now=datetime(2026,1,2,tzinfo=timezone.utc)
        self.snapshot=SupervisorHealth(
            state=SupervisorState.RUNNING,runtime_state=RuntimeState.RUNNING,
            connection=ConnectionStatus.CONNECTED,last_successful_read_at=None,last_read_attempt_at=None,
            last_error=None,recovery=RecoveryStatus.NOT_REQUESTED,
            reconciliation=ReconciliationState.NOT_ATTEMPTED,checkpoint=CheckpointStatus.NOT_ATTEMPTED,
            checkpoint_completed_through=None,checkpoint_advanced=None,
            shutdown=ShutdownStatus.NOT_ATTEMPTED,last_successful_operation=None,last_successful_operation_at=None)

    def report(self,snapshot=None,**kwargs):
        return self.observe(observed_at=self.now,snapshot=self.snapshot if snapshot is None else snapshot,**kwargs)

    def entry(self,state,identifier,sequence,run):
        from aiomql_engine.journal import JournalEntry
        kind='SUPERVISOR_CREATED' if state=='CREATED' else 'ENGINE_'+state
        return JournalEntry(identifier,run,sequence,self.now,kind,SupervisorState(state),None,1)

    def test_running_snapshot_does_not_infer_recovery_approval(self):
        data=self.report().to_dict()
        self.assertEqual(data['schema_version'],1)
        self.assertEqual(data['observed_at'],'2026-01-02T00:00:00.000000Z')
        self.assertEqual(data['supervisor_state'],'RUNNING')
        self.assertEqual(data['runtime_health'],'ACTIVE')
        self.assertEqual(data['journal'],'DISABLED')
        self.assertIsNone(data['reconciliation_approved'])
        self.assertIsNone(data['broker_account_verified'])
        self.assertIsNone(data['confirmed_durable_sequence'])
        self.assertEqual(data['severity'],'INFO')

    def test_failed_and_degraded_states_have_explicit_severities(self):
        for state,severity,code in (
            (SupervisorState.FAILED,'CRITICAL','SUPERVISOR_FAILED'),
            (SupervisorState.DEGRADED,'WARNING','SUPERVISOR_DEGRADED')):
            with self.subTest(state=state):
                report=self.report(replace(self.snapshot,state=state))
                self.assertEqual(report.severity,severity)
                self.assertIn(code,[warning.code for warning in report.warnings])

    def test_shutdown_states_do_not_invent_activity_or_success(self):
        for state in (SupervisorState.STARTING,SupervisorState.STOPPING,SupervisorState.STOPPED):
            with self.subTest(state=state):
                data=self.report(replace(self.snapshot,state=state,runtime_state=RuntimeState(state.value),
                                         shutdown=ShutdownStatus.CONFIRMED if state is SupervisorState.STOPPED else ShutdownStatus.NOT_ATTEMPTED)).to_dict()
                self.assertEqual(data['supervisor_state'],state)
                self.assertIsNone(data['reconciliation_approved'])
        failed=replace(self.snapshot,state=SupervisorState.FAILED,shutdown=ShutdownStatus.UNCONFIRMED)
        self.assertIn('SHUTDOWN_UNCONFIRMED',[w.code for w in self.report(failed).warnings])

    def test_missing_live_snapshot_and_historical_running_stay_unknown(self):
        run=uuid4()
        entries=(self.entry('CREATED',1,1,run),self.entry('STARTING',2,2,run),self.entry('RUNNING',3,3,run))
        data=self.observe(observed_at=self.now,journal_entries=entries).to_dict()
        self.assertIsNone(data['supervisor_state'])
        self.assertEqual(data['runtime_health'],'UNKNOWN')
        self.assertEqual(data['journal'],'UNKNOWN')
        self.assertEqual(data['historical_state'],'RUNNING')
        self.assertIsNone(data['confirmed_durable_sequence'])
        self.assertIsNone(data['reconciliation_approved'])
        self.assertIn('LIVE_STATUS_UNKNOWN',[w['code'] for w in data['warnings']])

    def test_persistence_failure_preserves_local_confirmed_prefix(self):
        from aiomql_engine.journal import JournalErrorCode
        run=uuid4()
        snapshot=replace(self.snapshot,state=SupervisorState.STOPPING,runtime_state=RuntimeState.STOPPING,
                         shutdown=ShutdownStatus.IN_PROGRESS,journal=SupervisorJournalHealth(run,3,4,JournalErrorCode.STORAGE))
        entries=(self.entry('STOPPING',4,4,run),)
        data=self.report(snapshot,journal_entries=entries).to_dict()
        self.assertEqual(data['journal'],'ENABLED')
        self.assertEqual((data['confirmed_durable_sequence'],data['first_unconfirmed_sequence']),(3,4))
        self.assertEqual(data['journal_error'],'STORAGE')
        self.assertIn('JOURNAL_FAILURE',[w['code'] for w in data['warnings']])
        self.assertIn('DURABILITY_UNCERTAIN',[w['code'] for w in data['warnings']])
        self.assertEqual(data['historical_sequence'],4)

    def test_confirmed_journal_with_no_failure_and_explicit_reconciliation(self):
        snapshot=replace(self.snapshot,journal=SupervisorJournalHealth(uuid4(),3),
                         recovery=RecoveryStatus.PENDING_RECONCILIATION,
                         reconciliation=ReconciliationState.INDETERMINATE,
                         checkpoint=CheckpointStatus.ABSENT,checkpoint_advanced=False)
        self.assertIsNone(self.report(snapshot).reconciliation_approved)
        approved=replace(snapshot,recovery=RecoveryStatus.COMPLETED,reconciliation=ReconciliationState.APPROVED,
                         checkpoint=CheckpointStatus.PRESENT,checkpoint_completed_through=self.now,
                         checkpoint_advanced=True)
        self.assertIs(self.report(approved).reconciliation_approved,True)
        rejected=replace(snapshot,reconciliation=ReconciliationState.REJECTED,recovery=RecoveryStatus.FAILED)
        self.assertIs(self.report(rejected).reconciliation_approved,False)

    def test_immutable_report_and_deterministic_serialization(self):
        first=self.report()
        self.assertEqual(first,self.report())
        self.assertEqual(json.dumps(first.to_dict(),sort_keys=True),json.dumps(self.report().to_dict(),sort_keys=True))
        with self.assertRaises(FrozenInstanceError):
            first.severity='CRITICAL'
        with self.assertRaises(FrozenInstanceError):
            first.warnings[0].code='private'
        data=first.to_dict()
        data['warnings'].clear()
        self.assertTrue(first.warnings)

    def test_invalid_observation_time_and_version_are_rejected(self):
        for value in (None,'private',self.now.replace(tzinfo=None),
                      self.now.astimezone(timezone(timedelta(hours=7)))):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.observe(observed_at=value)
        for version in (0,2,True,'1'):
            with self.subTest(version=version),self.assertRaises(ValueError):
                self.observe(observed_at=self.now,schema_version=version)

    def test_invalid_snapshot_and_sensitive_fields_are_rejected(self):
        for value in ({'state':'RUNNING'},object(),'private'):
            with self.subTest(value=type(value)),self.assertRaises(ValueError):
                self.observe(observed_at=self.now,snapshot=value)
        for changes in ({'state':'private'},{'last_error':'password=private'},
                        {'connection':'account=private'},{'reconciliation':'APPROVED'},
                        {'journal':{'run_id':str(uuid4())}},{'last_read_attempt_at':self.now+timedelta(days=1)}):
            with self.subTest(changes=changes),self.assertRaises(ValueError) as error:
                self.report(replace(self.snapshot,**changes))
            self.assertNotIn('private',str(error.exception))

    def test_inconsistent_durability_is_rejected(self):
        from aiomql_engine.journal import JournalErrorCode
        run=uuid4()
        for health in (SupervisorJournalHealth(run,-1),
                       SupervisorJournalHealth(run,3,3,JournalErrorCode.STORAGE),
                       SupervisorJournalHealth(run,3,5,JournalErrorCode.STORAGE),
                       SupervisorJournalHealth(run,3,None,JournalErrorCode.STORAGE),
                       SupervisorJournalHealth(run,3,4,None),
                       SupervisorJournalHealth(run,True)):
            with self.subTest(health=health),self.assertRaises(ValueError):
                self.report(replace(self.snapshot,journal=health))
        for changes in ({'checkpoint_advanced':True},
                        {'recovery':RecoveryStatus.COMPLETED}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                self.report(replace(self.snapshot,**changes))

    def test_invalid_journal_order_schema_and_metadata_are_rejected(self):
        run=uuid4()
        first=self.entry('CREATED',1,1,run)
        second=self.entry('STARTING',2,2,run)
        for entries in ([first],(second,first),(first,first),
                        (first,self.entry('RUNNING',3,3,run)),
                        (replace(first,schema_version=2),),
                        (replace(first,sequence=-1),),
                        (replace(first,kind='private'),),
                        (replace(first,error_category='private'),)):
            with self.subTest(entries=entries),self.assertRaises(ValueError):
                self.observe(observed_at=self.now,journal_entries=entries)

    def test_bounded_pages_allow_missing_prefix_and_interleaved_runs(self):
        a,b=uuid4(),uuid4()
        entries=(self.entry('RUNNING',5,3,a),self.entry('CREATED',6,1,b),
                 self.entry('STOPPING',7,4,a),self.entry('STARTING',8,2,b))
        report=self.observe(observed_at=self.now,journal_entries=entries)
        self.assertEqual(report.historical_state,'STARTING')
        self.assertEqual(report.historical_sequence,2)

    def test_monitor_does_not_acquire_resources_or_read_clock(self):
        with patch('sqlite3.connect',side_effect=AssertionError('SQLite')), \
             patch('socket.socket',side_effect=AssertionError('network')), \
             patch('builtins.open',side_effect=AssertionError('file')), \
             patch('aiomql_engine.supervisor.EngineSupervisor.__init__',side_effect=AssertionError('supervisor')), \
             patch('aiomql_engine.mt5_readonly._load_sdk',side_effect=AssertionError('SDK')), \
             patch('aiomql_engine.ledger_api.load_ledger',side_effect=AssertionError('ledger')):
            report=self.report()
            self.assertEqual(report,self.report())
            self.assertEqual(report.to_dict(),self.report().to_dict())

    def test_subprocess_default_monitoring_keeps_sdk_and_sqlite_unloaded(self):
        script="""
from datetime import datetime, timezone
import sys
from aiomql_engine.monitoring import observe
report=observe(observed_at=datetime(2026,1,1,tzinfo=timezone.utc))
assert report.to_dict()['supervisor_state'] is None
assert 'MetaTrader5' not in sys.modules
assert 'sqlite3' not in sys.modules
assert 'aiomql' not in sys.modules
"""
        result=subprocess.run([sys.executable,'-S','-B','-c',script],cwd=ROOT,
                              env={**os.environ,'PYTHONPATH':str(ROOT/'src')},
                              capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_event_page_boundaries_and_clock_reversal(self):
        run = uuid4()
        entries = (self.entry('CREATED', 1, 1, run), self.entry('STARTING', 2, 2, run),
                   self.entry('RUNNING', 3, 3, run), self.entry('STOPPING', 4, 4, run),
                   self.entry('STOPPED', 5, 5, run))
        reversed_clock = (entries[0], replace(entries[1], timestamp=self.now-timedelta(seconds=1)))
        self.observe(observed_at=self.now, journal_entries=reversed_clock)
        for page in ((entries[0], replace(entries[1], supervisor_state=SupervisorState.STOPPED,
                                          kind='ENGINE_STOPPED')),
                     (replace(entries[0], event_id=True),),
                     (replace(entries[0], sequence=True),),
                     (replace(entries[0], run_id='private'),),
                     (replace(entries[0], timestamp=self.now.replace(tzinfo=None)),),
                     (replace(entries[0], schema_version=True),),
                     (replace(entries[0], timestamp=self.now+timedelta(seconds=1)),)):
            with self.subTest(page=page), self.assertRaises(ValueError):
                self.observe(observed_at=self.now, journal_entries=page)
        # Independent, interleaved runs keep processing bounded at exactly 500.
        maximum = tuple(self.entry('CREATED', index+1, 1, uuid4()) for index in range(500))
        report = self.observe(observed_at=self.now, journal_entries=maximum)
        self.assertEqual(report.historical_event_id, 500)
        with self.assertRaises(ValueError):
            self.observe(observed_at=self.now, journal_entries=maximum+(self.entry('CREATED', 501, 1, uuid4()),))

    def test_historical_evidence_never_promotes_live_run_or_approval(self):
        live_run, other_run = uuid4(), uuid4()
        snapshot = replace(self.snapshot, journal=SupervisorJournalHealth(live_run, 3))
        evidence = (self.entry('STOPPING', 40, 4, other_run),)
        data = self.report(snapshot, journal_entries=evidence).to_dict()
        self.assertEqual(data['journal_run_id'], str(live_run))
        self.assertEqual(data['historical_run_id'], str(other_run))
        self.assertEqual(data['confirmed_durable_sequence'], 3)
        self.assertIsNone(data['recovery_completed'])
        self.assertIsNone(data['reconciliation_approved'])
        self.assertIsNone(data['broker_account_verified'])

    def test_nested_journal_evidence_has_zero_resource_access(self):
        from aiomql_engine.journal import JournalErrorCode
        run = uuid4()
        snapshot = replace(self.snapshot, journal=SupervisorJournalHealth(run, 1, 2, JournalErrorCode.INTERRUPTED))
        evidence = (self.entry('CREATED', 1, 1, run),)
        with patch('sqlite3.connect', side_effect=AssertionError('SQLite')), \
             patch('builtins.open', side_effect=AssertionError('file')), \
             patch('pathlib.Path.open', side_effect=AssertionError('path')), \
             patch('socket.socket', side_effect=AssertionError('network')), \
             patch('threading.Thread.start', side_effect=AssertionError('thread')), \
             patch('asyncio.create_task', side_effect=AssertionError('task')), \
             patch('aiomql_engine.supervisor.EngineSupervisor.__init__', side_effect=AssertionError('supervisor')), \
             patch('aiomql_engine.ledger_api.load_ledger', side_effect=AssertionError('ledger')), \
             patch('aiomql_engine.mt5_readonly._load_sdk', side_effect=AssertionError('SDK')):
            first = self.report(snapshot, journal_entries=evidence)
            self.assertEqual(first, self.report(snapshot, journal_entries=evidence))
            self.assertEqual(first.journal_error, 'INTERRUPTED')
            self.assertIsNone(first.checkpoint_advanced)

    def test_json_schema_is_fixed_and_contains_only_validated_categories(self):
        data = self.report().to_dict()
        self.assertEqual(set(data), {
            'schema_version', 'observed_at', 'supervisor_state', 'runtime_state', 'runtime_health',
            'connection', 'last_error', 'shutdown', 'journal', 'journal_run_id',
            'confirmed_durable_sequence', 'first_unconfirmed_sequence', 'journal_error',
            'recovery', 'recovery_completed', 'reconciliation', 'reconciliation_approved',
            'broker_account_verified', 'checkpoint', 'checkpoint_advanced', 'historical_run_id',
            'historical_state', 'historical_sequence', 'historical_event_id', 'historical_timestamp',
            'warnings', 'severity',
        })
        text = json.dumps(data, sort_keys=True, allow_nan=False)
        for forbidden in ('password', 'account_id', 'login', 'server', 'database_path', 'exception', 'traceback'):
            self.assertNotIn(forbidden, text)
        self.assertLessEqual(len(data['warnings']), 11)
        with self.assertRaises(TypeError):
            self.observe(observed_at=self.now, metadata={'password': 'private'})

    def test_subprocess_monitoring_never_reads_clock_or_imports_sdk(self):
        script = """
from datetime import datetime, timezone
import sys
from aiomql_engine.monitoring import observe
from aiomql_engine.journal import JournalEntry
from aiomql_engine.supervisor import SupervisorState
from uuid import UUID
entry = JournalEntry(1, UUID('12345678-1234-4234-9234-123456789abc'), 1,
                     datetime(2026,1,1,tzinfo=timezone.utc), 'SUPERVISOR_CREATED', SupervisorState.CREATED, None, 1)
def audit(event, arguments):
    if event == 'open' or event.startswith(('sqlite3.', 'socket.')):
        raise AssertionError(event)
    if event == 'import' and arguments[0] in ('MetaTrader5', 'aiomql'):
        raise AssertionError('native import')
def profile(frame, event, argument):
    if event == 'c_call' and getattr(argument, '__name__', '') in ('now', 'utcnow', 'time', 'monotonic'):
        raise AssertionError('clock read')
sys.addaudithook(audit)
sys.setprofile(profile)
report = observe(observed_at=datetime(2026,1,2,tzinfo=timezone.utc), journal_entries=(entry,))
assert report.to_dict()['historical_state'] == 'CREATED'
sys.setprofile(None)
assert 'MetaTrader5' not in sys.modules
assert 'aiomql' not in sys.modules
"""
        result = subprocess.run([sys.executable, '-S', '-B', '-c', script], cwd=ROOT,
                                env={**os.environ, 'PYTHONPATH': str(ROOT/'src')},
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)

    def test_confirmed_snapshot_does_not_load_journal_even_under_io_guard(self):
        script = """
from datetime import datetime, timezone
import sys
from uuid import UUID
from aiomql_engine.monitoring import observe
from aiomql_engine.supervisor import (SupervisorHealth, SupervisorState, ConnectionStatus,
    CheckpointStatus, ShutdownStatus, SupervisorJournalHealth)
from aiomql_engine.runtime_status import ReconciliationState, RuntimeState
from aiomql_engine.recovery import RecoveryStatus
health = SupervisorHealth(SupervisorState.RUNNING, RuntimeState.RUNNING,
    ConnectionStatus.NOT_ATTEMPTED, None, None, None, RecoveryStatus.NOT_REQUESTED,
    ReconciliationState.NOT_ATTEMPTED, CheckpointStatus.NOT_ATTEMPTED, None, None,
    ShutdownStatus.NOT_ATTEMPTED, None, None,
    SupervisorJournalHealth(UUID('12345678-1234-4234-9234-123456789abc'), 3))
def audit(event, arguments):
    if event == 'open' or event.startswith(('sqlite3.', 'socket.')):
        raise AssertionError(event)
sys.addaudithook(audit)
report = observe(observed_at=datetime(2026,1,2,tzinfo=timezone.utc), snapshot=health)
assert report.to_dict()['confirmed_durable_sequence'] == 3
assert 'sqlite3' not in sys.modules
assert 'aiomql_engine.journal' not in sys.modules
assert 'MetaTrader5' not in sys.modules
"""
        result = subprocess.run([sys.executable, '-S', '-B', '-c', script], cwd=ROOT,
                                env={**os.environ, 'PYTHONPATH': str(ROOT/'src')},
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
