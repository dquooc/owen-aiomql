"""A42 independent evidence, severity, privacy and purity regressions."""

from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))

from aiomql_engine.journal import JournalEntry, JournalErrorCode
from aiomql_engine.monitoring import observe
from aiomql_engine.recovery import RecoveryStatus
from aiomql_engine.runtime_status import ReconciliationState, RuntimeErrorCategory, RuntimeState
from aiomql_engine.supervisor import (
    CheckpointStatus, ConnectionStatus, ShutdownStatus, SupervisorHealth,
    SupervisorJournalHealth, SupervisorState,
)


class MonitoringAdversarialTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 29, tzinfo=timezone.utc)
        self.run = UUID('12345678-1234-4234-9234-123456789abc')
        self.other = UUID('87654321-4321-4321-9321-cba987654321')
        self.snapshot = SupervisorHealth(
            SupervisorState.RUNNING, RuntimeState.RUNNING, ConnectionStatus.NOT_ATTEMPTED,
            None, None, None, RecoveryStatus.NOT_REQUESTED, ReconciliationState.NOT_ATTEMPTED,
            CheckpointStatus.NOT_ATTEMPTED, None, None, ShutdownStatus.NOT_ATTEMPTED,
            None, None, SupervisorJournalHealth(self.run, 3))

    def entry(self, state, sequence, *, identifier=None, run=None, error=None):
        state = SupervisorState(state)
        return JournalEntry(sequence if identifier is None else identifier,
                            self.run if run is None else run, sequence, self.now,
                            'SUPERVISOR_CREATED' if state is SupervisorState.CREATED else 'ENGINE_'+state.value,
                            state, error, 1)

    def report(self, snapshot=None, entries=()):
        return observe(observed_at=self.now, snapshot=self.snapshot if snapshot is None else snapshot,
                       journal_entries=entries)

    def stopped(self, **changes):
        return replace(self.snapshot, state=SupervisorState.STOPPED, runtime_state=RuntimeState.STOPPED,
                       shutdown=ShutdownStatus.CONFIRMED, **changes)

    def test_same_run_same_sequence_conflicting_state_is_rejected(self):
        with self.assertRaisesRegex(ValueError, '^Invalid monitoring evidence[.]$'):
            self.report(entries=(self.entry('FAILED', 3, error=RuntimeErrorCategory.STARTUP),))

    def test_terminal_event_cannot_be_followed_by_another_state(self):
        snapshot = self.stopped(journal=SupervisorJournalHealth(self.run, 5))
        with self.assertRaises(ValueError):
            self.report(snapshot, (self.entry('FAILED', 3),))

    def test_partial_pages_cannot_hide_impossible_sequence_positions(self):
        for state, sequence in (('RUNNING', 2), ('STOPPED', 2), ('STARTING', 4), ('STOPPED', 6)):
            with self.subTest(state=state, sequence=sequence), self.assertRaises(ValueError):
                observe(observed_at=self.now, journal_entries=(self.entry(state, sequence),))

    def test_confirmed_prefix_must_be_possible_for_observed_lifecycle(self):
        for durable in (1, 2, 4, 6, 2**63-1):
            snapshot = replace(self.snapshot, journal=SupervisorJournalHealth(self.run, durable))
            with self.subTest(durable=durable), self.assertRaises(ValueError):
                self.report(snapshot)

    def test_failed_prefix_cannot_acknowledge_later_persisted_events(self):
        snapshot = self.stopped(journal=SupervisorJournalHealth(self.run, 2, 3, JournalErrorCode.STORAGE))
        with self.assertRaises(ValueError):
            self.report(snapshot, (self.entry('RUNNING', 3), self.entry('STOPPING', 4)))

    def test_stopped_requires_confirmed_cleanup(self):
        for shutdown in ShutdownStatus:
            if shutdown is not ShutdownStatus.CONFIRMED:
                with self.subTest(shutdown=shutdown), self.assertRaises(ValueError):
                    self.report(replace(self.stopped(), shutdown=shutdown))

    def test_newer_same_run_failure_is_explicit_and_does_not_promote_prefix(self):
        data = self.report(entries=(self.entry('STOPPING', 4), self.entry('FAILED', 5))).to_dict()
        self.assertEqual(data['supervisor_state'], 'RUNNING')
        self.assertEqual(data['historical_state'], 'FAILED')
        self.assertEqual(data['confirmed_durable_sequence'], 3)
        self.assertEqual(data['severity'], 'CRITICAL')
        self.assertIn('EVIDENCE_NEWER_THAN_SNAPSHOT', [warning['code'] for warning in data['warnings']])
        self.assertIsNone(data['recovery_completed'])
        self.assertIsNone(data['reconciliation_approved'])

    def test_ambiguous_commit_preserves_confirmation_and_first_failure(self):
        snapshot = self.stopped(journal=SupervisorJournalHealth(self.run, 3, 4, JournalErrorCode.INTERRUPTED))
        data = self.report(snapshot, (self.entry('STOPPING', 4),)).to_dict()
        self.assertEqual((data['confirmed_durable_sequence'], data['first_unconfirmed_sequence']), (3, 4))
        self.assertEqual(data['journal_error'], 'INTERRUPTED')
        self.assertEqual(data['severity'], 'WARNING')
        self.assertIsNone(data['checkpoint_advanced'])

    def test_stale_partial_page_does_not_change_the_snapshot_prefix(self):
        snapshot = self.stopped(journal=SupervisorJournalHealth(self.run, 5))
        report = self.report(snapshot, (self.entry('STARTING', 2), self.entry('RUNNING', 3)))
        self.assertEqual(report.supervisor_state, 'STOPPED')
        self.assertEqual(report.historical_state, 'RUNNING')
        self.assertEqual(report.confirmed_durable_sequence, 5)
        self.assertIsNone(report.reconciliation_approved)

    def test_other_run_is_not_correlated_with_live_confirmation(self):
        report = self.report(entries=(self.entry('FAILED', 3, run=self.other),))
        self.assertEqual(report.journal_run_id, self.run)
        self.assertEqual(report.historical_run_id, self.other)
        self.assertEqual(report.confirmed_durable_sequence, 3)
        self.assertEqual(report.supervisor_state, 'RUNNING')
        self.assertIsNone(report.broker_account_verified)

    def test_historical_failure_is_visible_without_claiming_live_failure(self):
        data = observe(observed_at=self.now, journal_entries=(self.entry('FAILED', 3),)).to_dict()
        self.assertEqual(data['severity'], 'CRITICAL')
        self.assertIn('HISTORICAL_FAILURE', [warning['code'] for warning in data['warnings']])
        self.assertIsNone(data['supervisor_state'])
        self.assertEqual(data['runtime_health'], 'UNKNOWN')
        self.assertEqual(data['journal'], 'UNKNOWN')
        self.assertIsNone(data['confirmed_durable_sequence'])

    def test_known_historical_errors_are_not_hidden_by_a_later_healthy_run(self):
        page = (self.entry('STOPPED', 5, error=RuntimeErrorCategory.READ),
                self.entry('CREATED', 1, identifier=6, run=self.other))
        report = observe(observed_at=self.now, journal_entries=page)
        self.assertEqual(report.historical_state, 'CREATED')
        self.assertEqual(report.severity, 'WARNING')
        self.assertIn('HISTORICAL_FAILURE', [warning.code for warning in report.warnings])

    def test_retained_snapshot_error_remains_a_warning_after_shutdown(self):
        report = self.report(self.stopped(journal=SupervisorJournalHealth(self.run, 5),
                                         last_error=RuntimeErrorCategory.READ))
        self.assertEqual(report.severity, 'WARNING')
        self.assertIn('OBSERVED_ERROR', [warning.code for warning in report.warnings])

    def test_unknown_cleanup_is_explicit_but_normal_stopping_is_not_failed(self):
        unknown = replace(self.snapshot, state=SupervisorState.FAILED, runtime_state=RuntimeState.FAILED,
                          journal=SupervisorJournalHealth(self.run, 3), shutdown=ShutdownStatus.UNKNOWN)
        report = self.report(unknown)
        self.assertEqual(report.severity, 'CRITICAL')
        self.assertIn('SHUTDOWN_UNCERTAIN', [warning.code for warning in report.warnings])
        stopping = replace(self.snapshot, state=SupervisorState.STOPPING, runtime_state=RuntimeState.STOPPING,
                           journal=SupervisorJournalHealth(self.run, 4), shutdown=ShutdownStatus.IN_PROGRESS)
        self.assertEqual(self.report(stopping).severity, 'INFO')

    def test_malformed_snapshot_types_and_metadata_fail_closed(self):
        for value in ({}, SimpleNamespace(**{'state': 'RUNNING'}), self.snapshot.__class__, object()):
            with self.subTest(kind=type(value)), self.assertRaises(ValueError):
                observe(observed_at=self.now, snapshot=value)
        for changes in ({'journal': {'password': 'private'}}, {'last_error': RuntimeError('private')},
                        {'checkpoint_advanced': {'path': 'private'}}, {'state': 'account-private'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError) as error:
                self.report(replace(self.snapshot, **changes))
            self.assertNotIn('private', str(error.exception))

    def test_repeated_interleaved_gapped_and_conflicting_events_are_rejected(self):
        first = self.entry('CREATED', 1)
        for page in ((first, first), (self.entry('STARTING', 2), first),
                     (first, self.entry('RUNNING', 3)),
                     (first, self.entry('CREATED', 1, identifier=2, run=self.other),
                      self.entry('RUNNING', 3, identifier=3))):
            with self.subTest(page=page), self.assertRaises(ValueError):
                observe(observed_at=self.now, journal_entries=page)

    def test_utc_json_privacy_and_deep_immutability(self):
        report = self.report()
        self.assertEqual(report.to_dict(), self.report().to_dict())
        self.assertEqual(json.loads(json.dumps(report.to_dict())), report.to_dict())
        self.assertEqual(report.to_dict()['observed_at'], '2026-11-29T00:00:00.000000Z')
        with self.assertRaises(FrozenInstanceError):
            report.observed_at = self.now+timedelta(seconds=1)
        with self.assertRaises(TypeError):
            report.warnings[0] = None
        with self.assertRaises(FrozenInstanceError):
            report.warnings[0].severity = 'private'
        copy = report.to_dict()
        copy['warnings'][0]['code'] = 'password-private'
        self.assertNotIn('private', json.dumps(report.to_dict()))
        for timestamp in (self.now.replace(tzinfo=None), self.now.astimezone(timezone(timedelta(hours=1)))):
            with self.subTest(timestamp=timestamp), self.assertRaises(ValueError):
                observe(observed_at=timestamp)

    def test_disabled_journal_cannot_borrow_durability_from_historical_events(self):
        report = self.report(replace(self.snapshot, journal=None), (self.entry('RUNNING', 3),))
        self.assertEqual(report.journal, 'DISABLED')
        self.assertIsNone(report.journal_run_id)
        self.assertIsNone(report.confirmed_durable_sequence)
        self.assertIsNone(report.first_unconfirmed_sequence)

    def test_all_valid_evidence_paths_are_resource_free(self):
        with patch('sqlite3.connect', side_effect=AssertionError('SQLite')), \
             patch('builtins.open', side_effect=AssertionError('file')), \
             patch('pathlib.Path.open', side_effect=AssertionError('path')), \
             patch('socket.socket', side_effect=AssertionError('network')), \
             patch('threading.Thread.start', side_effect=AssertionError('thread')), \
             patch('subprocess.Popen', side_effect=AssertionError('process')), \
             patch('asyncio.create_task', side_effect=AssertionError('task')), \
             patch('aiomql_engine.supervisor.EngineSupervisor.__init__', side_effect=AssertionError('supervisor')), \
             patch('aiomql_engine.ledger_api.load_ledger', side_effect=AssertionError('ledger')), \
             patch('aiomql_engine.mt5_readonly._load_sdk', side_effect=AssertionError('SDK')):
            for snapshot in (self.snapshot, replace(self.snapshot, journal=None),
                             self.stopped(journal=SupervisorJournalHealth(self.run, 3, 4, JournalErrorCode.STORAGE))):
                self.report(snapshot, (self.entry('RUNNING', 3),)).to_dict()
            observe(observed_at=self.now, journal_entries=(self.entry('FAILED', 3),)).to_dict()

    def test_invalid_evidence_cannot_trigger_a_lazy_import_or_file_access(self):
        # Isolate from discovery's imports: the caller has not read a journal.
        script = """
from datetime import datetime, timezone
from dataclasses import replace
import sys
from uuid import UUID
from aiomql_engine.monitoring import observe
from aiomql_engine.supervisor import (SupervisorHealth, SupervisorState, ConnectionStatus,
    CheckpointStatus, ShutdownStatus, SupervisorJournalHealth)
from aiomql_engine.runtime_status import ReconciliationState, RuntimeState
from aiomql_engine.recovery import RecoveryStatus
now = datetime(2026,11,29,tzinfo=timezone.utc)
health = SupervisorHealth(SupervisorState.RUNNING, RuntimeState.RUNNING,
    ConnectionStatus.NOT_ATTEMPTED, None, None, None, RecoveryStatus.NOT_REQUESTED,
    ReconciliationState.NOT_ATTEMPTED, CheckpointStatus.NOT_ATTEMPTED, None, None,
    ShutdownStatus.NOT_ATTEMPTED, None, None,
    SupervisorJournalHealth(UUID('12345678-1234-4234-9234-123456789abc'), 0, 1, object()))
def audit(event, arguments):
    if event in ('open', 'subprocess.Popen', '_thread.start_new_thread') or event.startswith(('sqlite3.', 'socket.')):
        raise AssertionError('Forbidden resource access: '+event)
sys.addaudithook(audit)
for kwargs in ({'journal_entries': (object(),)}, {'snapshot': health}):
    try:
        observe(observed_at=now, **kwargs)
    except ValueError as error:
        assert str(error) == 'Invalid monitoring evidence.'
    else:
        raise AssertionError('Malformed evidence accepted')
assert 'aiomql_engine.journal' not in sys.modules
assert 'sqlite3' not in sys.modules
assert 'MetaTrader5' not in sys.modules
"""
        result = subprocess.run([sys.executable, '-S', '-B', '-c', script], cwd=ROOT,
                                env={**os.environ, 'PYTHONPATH': str(ROOT/'src')},
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)

    def test_actual_offline_supervisor_snapshots_and_stale_pages_are_compatible(self):
        import tempfile
        from aiomql_engine.journal import OperationalJournal
        from aiomql_engine.supervisor import EngineSupervisor, SupervisorOperationError

        for mode in ('normal', 'stop_before_start', 'failed_start'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory, \
                 patch('aiomql_engine.mt5_readonly._load_sdk', side_effect=AssertionError('SDK')):
                journal = OperationalJournal.create(Path(directory)/'journal.sqlite3')
                supervisor = EngineSupervisor(journal=journal)
                snapshots = [supervisor.health_snapshot()]
                try:
                    if mode == 'normal':
                        supervisor.start()
                        snapshots.append(supervisor.health_snapshot())
                    elif mode == 'failed_start':
                        with patch('aiomql_engine.supervisor.compose_runtime', side_effect=RuntimeError('private')):
                            with self.assertRaises(SupervisorOperationError):
                                supervisor.start()
                    supervisor.request_shutdown()
                    snapshots.append(supervisor.health_snapshot())
                    page = journal.after(0, limit=500)
                    for snapshot in snapshots:
                        report = observe(observed_at=datetime.now(timezone.utc), snapshot=snapshot, journal_entries=page)
                        self.assertEqual(report.supervisor_state, snapshot.state)
                        self.assertEqual(report.confirmed_durable_sequence, snapshot.journal.durable_through)
                        self.assertIsNone(report.broker_account_verified)
                finally:
                    supervisor.request_shutdown()

    def test_real_supervisor_first_failure_and_ambiguous_commit_at_each_transition(self):
        import tempfile
        from aiomql_engine.journal import JournalError, OperationalJournal
        from aiomql_engine.supervisor import EngineSupervisor

        for failed_sequence in range(1, 6):
            for ambiguous in (False, True):
                with self.subTest(sequence=failed_sequence, ambiguous=ambiguous), \
                     tempfile.TemporaryDirectory() as directory, \
                     patch('aiomql_engine.mt5_readonly._load_sdk', side_effect=AssertionError('SDK')):
                    journal = OperationalJournal.create(Path(directory)/'journal.sqlite3')
                    original_append = journal.append

                    def append(**kwargs):
                        if kwargs['sequence'] == failed_sequence:
                            if ambiguous:
                                original_append(**kwargs)
                            raise JournalError(JournalErrorCode.STORAGE)
                        return original_append(**kwargs)

                    with patch.object(journal, 'append', side_effect=append):
                        supervisor = EngineSupervisor(journal=journal)
                        try:
                            supervisor.start()
                            supervisor.request_shutdown()
                            snapshot = supervisor.health_snapshot()
                            page = journal.after(0, limit=500)
                            report = observe(observed_at=datetime.now(timezone.utc), snapshot=snapshot,
                                             journal_entries=page)
                            self.assertEqual(report.confirmed_durable_sequence, failed_sequence-1)
                            self.assertEqual(report.first_unconfirmed_sequence, failed_sequence)
                            self.assertEqual(report.journal_error, 'STORAGE')
                            self.assertEqual(report.supervisor_state, 'STOPPED')
                            self.assertEqual(report.shutdown, 'CONFIRMED')
                            self.assertEqual(report.severity, 'WARNING')
                            self.assertIsNone(report.reconciliation_approved)
                            self.assertEqual(len(page), failed_sequence if ambiguous else failed_sequence-1)
                        finally:
                            supervisor.request_shutdown()

    def test_same_boundary_error_categories_cannot_conflict(self):
        for snapshot, entry in (
            (self.snapshot, self.entry('RUNNING', 3, error=RuntimeErrorCategory.READ)),
            (replace(self.snapshot, last_error=RuntimeErrorCategory.READ), self.entry('RUNNING', 3)),
            (replace(self.snapshot, last_error=RuntimeErrorCategory.READ),
             self.entry('RUNNING', 3, error=RuntimeErrorCategory.STORAGE)),
            (replace(self.snapshot, journal=SupervisorJournalHealth(self.run, 2, 3, JournalErrorCode.STORAGE)),
             self.entry('RUNNING', 3, error=RuntimeErrorCategory.READ)),
        ):
            with self.subTest(snapshot=snapshot, entry=entry), self.assertRaises(ValueError):
                self.report(snapshot, (entry,))
