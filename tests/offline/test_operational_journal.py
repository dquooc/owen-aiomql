"""A31 journal contracts using temporary databases and fake SDKs only."""

from contextlib import closing
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
import importlib.util
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
from threading import Barrier, Event, Thread
import unittest
from unittest.mock import patch
from uuid import uuid4

from test_engine_mt5_readonly import FakeSDK

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('aiomql_engine.journal'), 'A31 journal is missing')
        from aiomql_engine.journal import JournalError, JournalErrorCode, OperationalJournal
        from aiomql_engine.supervisor import SupervisorEvent, SupervisorState
        self.Journal, self.Error, self.Code = OperationalJournal, JournalError, JournalErrorCode
        self.Event, self.State = SupervisorEvent, SupervisorState
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'operations.sqlite3'
        self.run_id = uuid4()
        self.now = datetime(2026, 1, 2, 3, 4, 5, 6, tzinfo=timezone.utc)
        self.created = SupervisorEvent('SUPERVISOR_CREATED', self.now, SupervisorState.CREATED, None)
        self.starting = SupervisorEvent('ENGINE_STARTING', self.now, SupervisorState.STARTING, None)

    def write(self, journal, sequence=1, event=None, **kwargs):
        return journal.append(run_id=self.run_id, sequence=sequence,
                              event=self.created if event is None else event, **kwargs)

    def test_duplicate_returns_original_identity_and_conflicting_event_id_is_rejected(self):
        journal = self.Journal.create(self.path)
        first = self.write(journal)
        self.assertEqual(self.write(journal), first)
        self.assertEqual(self.write(journal, event_id=first.event_id), first)
        with self.assertRaises(self.Error) as caught:
            self.write(journal, event=replace(self.created, timestamp=self.now + timedelta(seconds=1)))
        self.assertEqual(caught.exception.code, self.Code.CONFLICT)
        second = self.write(journal, 2, self.starting)
        with self.assertRaises(self.Error) as caught:
            self.write(journal, 2, self.starting, event_id=first.event_id)
        self.assertEqual(caught.exception.code, self.Code.CONFLICT)
        self.assertGreater(second.event_id, first.event_id)
        self.assertEqual(journal.for_run(self.run_id, limit=10), (first, second))

    def test_concurrent_same_event_has_one_committed_identity(self):
        journal = self.Journal.create(self.path)
        other = self.Journal(self.path)
        ready = Barrier(3)
        results = []

        def append(handle):
            ready.wait(timeout=5)
            results.append(self.write(handle))

        threads = [Thread(target=append, args=(handle,)) for handle in (journal, other)]
        for thread in threads:
            thread.start()
        ready.wait(timeout=5)
        for thread in threads:
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0], results[1])
        self.assertEqual(journal.latest(limit=10), (results[0],))

    def test_creation_permission_error_is_sanitized(self):
        with patch('aiomql_engine.journal.Path.open', side_effect=PermissionError('secret-parent')):
            with self.assertRaises(self.Error) as caught:
                self.Journal.create(self.path)
        self.assertEqual(caught.exception.code, self.Code.READ_ONLY)
        self.assertNotIn('secret-parent', str(caught.exception))
        self.assertFalse(self.path.exists())

    def test_sequence_gap_is_rejected_without_reserving_a_cursor(self):
        journal = self.Journal.create(self.path)
        first = self.write(journal)
        with self.assertRaises(self.Error) as error:
            self.write(journal, 3, self.starting)
        self.assertEqual(error.exception.code, self.Code.CONFLICT)
        second = self.write(journal, 2, self.starting)
        self.assertEqual(second.event_id, first.event_id + 1)

    def test_queries_order_equal_timestamps_and_paginate_across_and_within_runs(self):
        journal = self.Journal.create(self.path)
        first = self.write(journal)
        another = journal.append(run_id=uuid4(), sequence=1, event=self.created)
        second = self.write(journal, 2, self.starting)
        self.assertEqual(journal.latest(limit=2), (second, another))
        self.assertEqual(journal.after(first.event_id, limit=2), (another, second))
        self.assertEqual(journal.after(0, limit=10, kind='SUPERVISOR_CREATED'), (first, another))
        self.assertEqual(journal.for_run(self.run_id, limit=1, after_sequence=1, kind='ENGINE_STARTING'), (second,))
        self.assertEqual(journal.for_run(another.run_id, limit=1), (another,))
        self.assertEqual(first.timestamp, self.now)
        with self.assertRaises(FrozenInstanceError):
            first.sequence = 2

    def test_invalid_filters_limits_and_metadata_are_rejected(self):
        journal = self.Journal.create(self.path)
        for limit in (0, -1, True, None, 501):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                journal.latest(limit=limit)
        with self.assertRaises(TypeError):
            journal.latest()
        with self.assertRaises(ValueError):
            journal.after(-1, limit=10)
        with self.assertRaises(ValueError):
            journal.latest(limit=10, kind="' OR 1=1")
        with self.assertRaises(ValueError):
            journal.for_run('account-secret', limit=10)
        for event in (replace(self.created, kind='password-secret'), replace(self.created, error='raw-sdk-secret'),
                      replace(self.created, timestamp=self.now.replace(tzinfo=None))):
            with self.subTest(event=event), self.assertRaises(ValueError):
                self.write(journal, event=event)
        self.assertEqual(journal.latest(limit=10), ())

    def test_retention_cap_refuses_new_events_but_preserves_old_and_accepts_replay(self):
        journal = self.Journal.create(self.path, capacity=1)
        first = self.write(journal)
        with self.assertRaises(self.Error) as caught:
            self.write(journal, 2, self.starting)
        self.assertEqual(caught.exception.code, self.Code.CAPACITY)
        reopened = self.Journal(self.path)
        self.assertEqual((reopened.retention().capacity, reopened.retention().stored), (1, 1))
        self.assertEqual(self.write(reopened), first)
        self.assertEqual(reopened.latest(limit=10), (first,))

    def test_failed_commit_rolls_back_and_does_not_consume_event_id(self):
        journal = self.Journal.create(self.path)
        first = self.write(journal)
        real_connect = sqlite3.connect

        class FailingCommit(sqlite3.Connection):
            def commit(self):
                raise sqlite3.OperationalError('raw-private-path')

        def connection(*args, **kwargs):
            return real_connect(*args, **kwargs, factory=FailingCommit)

        with patch('aiomql_engine.journal.sqlite3.connect', side_effect=connection):
            with self.assertRaises(self.Error) as caught:
                self.write(journal, 2, self.starting)
            self.assertNotIn('raw-private-path', str(caught.exception))
        self.assertEqual(journal.latest(limit=10), (first,))
        self.assertEqual(self.write(journal, 2, self.starting).event_id, first.event_id + 1)

    def test_locked_file_reports_failure_and_preserves_committed_prefix(self):
        journal = self.Journal.create(self.path)
        first = self.write(journal)
        with closing(sqlite3.connect(self.path, isolation_level=None)) as other:
            other.execute('BEGIN IMMEDIATE')
            with self.assertRaises(self.Error) as error:
                self.write(journal, 2, self.starting)
            self.assertEqual(error.exception.code, self.Code.LOCKED)
            other.rollback()
        self.assertEqual(journal.latest(limit=5), (first,))

    def test_unavailable_file_and_exclusive_create_do_not_replace_any_data(self):
        with self.assertRaises(self.Error) as caught:
            self.Journal(self.path)
        self.assertEqual(caught.exception.code, self.Code.UNAVAILABLE)
        self.assertFalse(self.path.exists())
        with self.assertRaises(self.Error):
            self.Journal.create(self.path.parent / 'absent' / 'operations.sqlite3')
        self.path.write_bytes(b'preserve')
        with self.assertRaises(self.Error):
            self.Journal.create(self.path)
        self.assertEqual(self.path.read_bytes(), b'preserve')

    def test_read_only_open_and_read_only_file_do_not_allow_writes(self):
        writer = self.Journal.create(self.path)
        first = self.write(writer)
        before = self.path.read_bytes()
        reader = self.Journal(self.path, read_only=True)
        self.assertEqual(reader.latest(limit=1), (first,))
        with self.assertRaises(self.Error) as error:
            self.write(reader, 2, self.starting)
        self.assertEqual(error.exception.code, self.Code.READ_ONLY)
        self.path.chmod(stat.S_IREAD)
        try:
            with self.assertRaises(self.Error) as caught:
                self.write(writer, 2, self.starting)
            self.assertIn(caught.exception.code, (self.Code.READ_ONLY, self.Code.UNAVAILABLE))
        finally:
            self.path.chmod(stat.S_IREAD | stat.S_IWRITE)
        self.assertEqual(self.path.read_bytes(), before)

    def test_incompatible_version_and_schema_are_rejected_without_mutation(self):
        self.Journal.create(self.path)
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute('PRAGMA user_version = 2')
        before = self.path.read_bytes()
        with self.assertRaises(self.Error) as caught:
            self.Journal(self.path)
        self.assertEqual(caught.exception.code, self.Code.INCOMPATIBLE)
        self.assertEqual(self.path.read_bytes(), before)
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute('PRAGMA user_version = 1')
            db.execute('CREATE TABLE unexpected (value TEXT)')
        before = self.path.read_bytes()
        with self.assertRaises(self.Error) as caught:
            self.Journal(self.path)
        self.assertEqual(caught.exception.code, self.Code.INCOMPATIBLE)
        self.assertEqual(self.path.read_bytes(), before)

    def test_corrupt_file_is_reported_and_untouched(self):
        self.path.write_bytes(b'not a SQLite file')
        with self.assertRaises(self.Error) as caught:
            self.Journal(self.path)
        self.assertEqual(caught.exception.code, self.Code.CORRUPT)
        self.assertEqual(self.path.read_bytes(), b'not a SQLite file')

    def test_deal_ledger_is_rejected_and_unchanged(self):
        from aiomql_engine.ledger_api import load_ledger
        with closing(load_ledger().SQLiteDealRepository(self.path)):
            pass
        before = self.path.read_bytes()
        with self.assertRaises(self.Error) as caught:
            self.Journal(self.path)
        self.assertEqual(caught.exception.code, self.Code.INCOMPATIBLE)
        with self.assertRaises(self.Error):
            self.Journal.create(self.path)
        self.assertEqual(self.path.read_bytes(), before)

    def test_sqlite_schema_has_only_safe_event_fields_and_resists_updates_and_deletes(self):
        journal = self.Journal.create(self.path)
        self.write(journal)
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            columns = [column[1] for column in db.execute('PRAGMA table_info(journal_events)')]
            self.assertEqual(columns, ['event_id', 'run_id', 'sequence', 'timestamp_utc',
                                       'kind', 'supervisor_state', 'error_category', 'schema_version'])
            for statement in ('DELETE FROM journal_events',
                              'UPDATE journal_events SET timestamp_utc = timestamp_utc',
                              'INSERT OR REPLACE INTO journal_events SELECT * FROM journal_events'):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(statement)
        self.assertEqual(journal.retention().stored, 1)

    def test_explicit_journal_survives_two_independent_python_processes(self):
        journal = self.Journal.create(self.path)
        code = """
import sys
from aiomql_engine import EngineSupervisor
from aiomql_engine.journal import OperationalJournal
supervisor = EngineSupervisor(journal=OperationalJournal(sys.argv[1]))
assert supervisor.start() == 0
supervisor.request_shutdown()
assert supervisor.health_snapshot().journal.durable_through == 5
print(supervisor.health_snapshot().journal.run_id)
assert 'MetaTrader5' not in sys.modules
"""
        for _ in range(2):
            result = subprocess.run([sys.executable, '-S', '-B', '-c', code, str(self.path)], cwd=ROOT,
                                    env={**os.environ, 'PYTHONPATH': str(ROOT / 'src')},
                                    text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        entries = journal.after(0, limit=10)
        self.assertEqual([item.sequence for item in entries], [1, 2, 3, 4, 5] * 2)
        self.assertEqual(len({item.run_id for item in entries}), 2)
        self.assertEqual([item.event_id for item in entries], list(range(1, 11)))


class SupervisorJournalTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('aiomql_engine.journal'), 'A31 journal is missing')
        from aiomql_engine import EngineSupervisor
        from aiomql_engine.config import EngineConfig, EngineMode
        from aiomql_engine.journal import OperationalJournal
        from aiomql_engine.mt5_readonly import MT5ReadOnlySession
        self.Supervisor = EngineSupervisor
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'operations.sqlite3'
        self.journal = OperationalJournal.create(self.path)
        self.sdk = FakeSDK()
        self.config = EngineConfig(mode=EngineMode.READ_ONLY, mt5_enabled=True, mt5_expected_login=123,
                                   mt5_expected_server='demo-server')
        self.factory = lambda c: MT5ReadOnlySession(c, sdk_loader=lambda: self.sdk)
        self.addCleanup(lambda: self.assertEqual(self.sdk.mutations, 0))

    def create(self):
        supervisor = self.Supervisor(self.config, journal=self.journal, session_factory=self.factory)
        self.addCleanup(supervisor.request_shutdown)
        return supervisor

    def test_unconfigured_supervisor_never_opens_a_journal(self):
        with patch('aiomql_engine.journal.sqlite3.connect', side_effect=AssertionError('unexpected I/O')):
            supervisor = self.Supervisor()
            self.assertIsNone(supervisor.health_snapshot().journal)
            self.assertEqual(supervisor.start(), 0)
            supervisor.request_shutdown()
        self.assertEqual(self.journal.latest(limit=1), ())

    def test_persistence_matches_memory_and_queries_do_not_touch_mt5_or_deal_ledger(self):
        from aiomql_engine import EngineSupervisor
        with patch('aiomql_engine.recovery.load_ledger', side_effect=AssertionError('deal ledger')):
            owner = self.create()
            self.assertEqual(owner.start(), 0)
            before = tuple(self.sdk.events)
            saved = self.journal.for_run(owner.health_snapshot().journal.run_id, limit=10)
            self.assertEqual([entry.kind for entry in saved], [event.kind for event in owner.events()])
            self.assertEqual(tuple(self.sdk.events), before)
            owner.request_shutdown()
            second = EngineSupervisor(journal=self.journal)
            second.start()
            second.request_shutdown()
        health = owner.health_snapshot().journal
        self.assertEqual(health.durable_through, 5)
        self.assertIsNone(health.failed_sequence)
        self.assertNotEqual(health.run_id, second.health_snapshot().journal.run_id)
        self.assertEqual(self.journal.latest(limit=1)[0].kind, 'ENGINE_STOPPED')
        self.assertEqual(self.sdk.events.count('shutdown'), 1)

    def test_lock_during_startup_is_visible_and_records_only_committed_prefix(self):
        owner = self.create()
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute('BEGIN IMMEDIATE')
            self.assertEqual(owner.start(), 0)
            db.rollback()
        owner.request_shutdown()
        health = owner.health_snapshot()
        self.assertEqual(health.shutdown, 'CONFIRMED')
        self.assertEqual((health.journal.durable_through, health.journal.failed_sequence), (1, 2))
        self.assertEqual(health.journal.failure, 'LOCKED')
        self.assertEqual([e.kind for e in self.journal.latest(limit=5)], ['SUPERVISOR_CREATED'])
        self.assertEqual(self.sdk.events.count('shutdown'), 1)

    def test_journal_failure_before_shutdown_does_not_bypass_sdk_cleanup(self):
        owner = self.create()
        owner.start()
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute('BEGIN IMMEDIATE')
            owner.request_shutdown()
            db.rollback()
        health = owner.wait_for_shutdown(0)
        self.assertEqual((health.state, health.shutdown), ('STOPPED', 'CONFIRMED'))
        self.assertEqual((health.journal.durable_through, health.journal.failed_sequence), (3, 4))
        self.assertEqual(health.journal.failure, 'LOCKED')
        self.assertEqual(len(owner.events()), 5)
        self.assertEqual(len(self.journal.latest(limit=10)), 3)
        self.assertEqual(self.sdk.events.count('shutdown'), 1)

    def test_interrupted_journal_write_still_shuts_down_and_finishes_waiters(self):
        owner = self.create()
        owner.start()
        with patch.object(self.journal, 'append', side_effect=KeyboardInterrupt('secret-interrupt')) as write:
            owner.request_shutdown()
        write.assert_called_once()
        health = owner.wait_for_shutdown(timeout=0)
        self.assertEqual(health.shutdown, 'CONFIRMED')
        self.assertEqual(health.journal.failure, 'INTERRUPTED')
        self.assertEqual((health.journal.durable_through, health.journal.failed_sequence), (3, 4))
        self.assertNotIn('secret-interrupt', repr(health))
        self.assertEqual(self.sdk.events.count('shutdown'), 1)

    def test_concurrent_shutdown_requests_persist_one_ordered_lifecycle(self):
        entered, release = Event(), Event()
        shutdown = self.sdk.shutdown

        def block():
            entered.set()
            if not release.wait(10):
                raise AssertionError('shutdown was not released')
            return shutdown()

        self.sdk.shutdown = block
        owner = self.create()
        owner.start()
        thread = Thread(target=owner.request_shutdown)
        thread.start()
        try:
            self.assertTrue(entered.wait(5))
            owner.request_shutdown()
            self.assertEqual(self.journal.latest(limit=1)[0].kind, 'ENGINE_STOPPING')
        finally:
            release.set()
            thread.join(10)
        self.assertFalse(thread.is_alive())
        saved = self.journal.for_run(owner.health_snapshot().journal.run_id, limit=10)
        self.assertEqual([entry.sequence for entry in saved], [1, 2, 3, 4, 5])
        self.assertEqual([entry.kind for entry in saved], [event.kind for event in owner.events()])
        self.assertEqual(self.sdk.events.count('shutdown'), 1)

    def test_sdk_startup_failure_persists_only_the_bounded_error_category(self):
        from aiomql_engine.supervisor import SupervisorOperationError
        self.sdk.failure = RuntimeError('password-not-for-journal')
        owner = self.create()
        with self.assertRaises(SupervisorOperationError):
            owner.start()
        result = self.journal.latest(limit=1)[0]
        self.assertEqual((result.kind, result.error_category), ('ENGINE_FAILED', 'SDK_INITIALIZATION'))
        self.assertNotIn(b'password-not-for-journal', self.path.read_bytes())
        self.assertEqual(owner.health_snapshot().shutdown, 'CONFIRMED')

    def test_journal_failure_does_not_hide_unconfirmed_sdk_cleanup_or_release_ownership(self):
        code = """
from contextlib import closing
import sqlite3
import sys
from aiomql_engine import EngineSupervisor
from aiomql_engine.config import EngineConfig, EngineMode
from aiomql_engine.journal import OperationalJournal
from aiomql_engine.mt5_readonly import MT5ReadOnlySession
from aiomql_engine.supervisor import SupervisorOperationError
from test_engine_mt5_readonly import FakeSDK

config = EngineConfig(mode=EngineMode.READ_ONLY, mt5_enabled=True, mt5_expected_login=123, mt5_expected_server='demo-server')
sdk = FakeSDK()
calls = []
def shutdown():
    calls.append('shutdown')
    return False
sdk.shutdown = shutdown
journal = OperationalJournal(sys.argv[1])
owner = EngineSupervisor(config, journal=journal, session_factory=lambda c: MT5ReadOnlySession(c, sdk_loader=lambda: sdk))
owner.start()
with closing(sqlite3.connect(sys.argv[1], isolation_level=None)) as db:
    db.execute('BEGIN IMMEDIATE')
    try:
        owner.request_shutdown()
    except SupervisorOperationError:
        pass
    else:
        raise AssertionError('unconfirmed cleanup was hidden')
    db.rollback()
health = owner.wait_for_shutdown(0)
assert health.shutdown == 'UNCONFIRMED' and health.state == 'FAILED'
assert health.journal.failure == 'LOCKED' and health.journal.durable_through == 3
other = FakeSDK()
probe = EngineSupervisor(config, session_factory=lambda c: MT5ReadOnlySession(c, sdk_loader=lambda: other))
try:
    probe.start()
except SupervisorOperationError as error:
    assert error.category == 'OWNERSHIP_UNAVAILABLE'
else:
    raise AssertionError('process ownership was reset')
assert not other.events and calls == ['shutdown']
assert sdk.mutations == other.mutations == 0
assert 'MetaTrader5' not in sys.modules
"""
        result = subprocess.run([sys.executable, '-S', '-B', '-c', code, str(self.path)], cwd=ROOT,
                                env={**os.environ, 'PYTHONPATH': os.pathsep.join(map(str, (ROOT / 'src', ROOT / 'tests/offline')))},
                                text=True, capture_output=True, timeout=12)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
