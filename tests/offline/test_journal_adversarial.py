"""Independent A32 regressions using disposable journals and fake SDKs."""

import asyncio
from contextlib import closing
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from aiomql_engine import EngineSupervisor
from aiomql_engine.config import EngineConfig, EngineMode
from aiomql_engine.journal import JournalError, OperationalJournal
from aiomql_engine.mt5_readonly import MT5ReadOnlySession
from aiomql_engine.supervisor import SupervisorEvent, SupervisorState
from test_engine_mt5_readonly import FakeSDK


class A32JournalReviewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'operations.sqlite3'
        self.journal = OperationalJournal.create(self.path)

    def test_starting_interruption_cannot_initialize_sdk_or_report_success(self):
        for error_type in (KeyboardInterrupt, asyncio.CancelledError):
            with self.subTest(error_type=error_type):
                sdk = FakeSDK()
                config = EngineConfig(mode=EngineMode.READ_ONLY, mt5_enabled=True,
                                      mt5_expected_login=123, mt5_expected_server='demo-server')
                owner = EngineSupervisor(config, journal=self.journal,
                    session_factory=lambda c: MT5ReadOnlySession(c, sdk_loader=lambda: sdk))
                try:
                    with patch.object(self.journal, 'append', side_effect=error_type('private')):
                        with self.assertRaises(error_type):
                            owner.start()
                    health = owner.wait_for_shutdown(0)
                    self.assertEqual(health.state, 'FAILED')
                    self.assertEqual(health.last_error, 'CANCELLED')
                    self.assertIsNone(health.last_successful_operation)
                    self.assertEqual((health.journal.durable_through, health.journal.failed_sequence), (1, 2))
                    self.assertEqual(health.journal.failure, 'INTERRUPTED')
                    self.assertEqual(sdk.events, [])
                    self.assertEqual([e.kind for e in owner.events()],
                                     ['SUPERVISOR_CREATED', 'ENGINE_STARTING', 'ENGINE_FAILED'])
                finally:
                    owner.request_shutdown()

    def test_running_persistence_interruption_cleans_up_before_propagating(self):
        sdk = FakeSDK()
        config = EngineConfig(mode=EngineMode.READ_ONLY, mt5_enabled=True,
                              mt5_expected_login=123, mt5_expected_server='demo-server')
        append = self.journal.append

        def interrupt_running(**kwargs):
            if kwargs['event'].kind == 'ENGINE_RUNNING':
                raise KeyboardInterrupt('private')
            return append(**kwargs)

        owner = EngineSupervisor(config, journal=self.journal,
            session_factory=lambda c: MT5ReadOnlySession(c, sdk_loader=lambda: sdk))
        try:
            with patch.object(self.journal, 'append', side_effect=interrupt_running):
                with self.assertRaises(KeyboardInterrupt):
                    owner.start()
            health = owner.wait_for_shutdown(0)
            self.assertEqual((health.state, health.shutdown), ('FAILED', 'CONFIRMED'))
            self.assertEqual(sdk.events.count('shutdown'), 1)
            self.assertEqual(sdk.mutations, 0)
            self.assertIsNone(health.last_successful_operation)
            self.assertEqual(health.journal.failed_sequence, 3)
        finally:
            owner.request_shutdown()

    def test_committed_then_raised_is_never_acknowledged_by_supervisor(self):
        owner = EngineSupervisor(journal=self.journal)
        append = self.journal.append

        def committed_then_raised(**kwargs):
            append(**kwargs)
            raise sqlite3.OperationalError('ambiguous commit')

        with patch.object(self.journal, 'append', side_effect=committed_then_raised):
            owner.start()
        owner.request_shutdown()
        health = owner.health_snapshot().journal
        self.assertEqual((health.durable_through, health.failed_sequence), (1, 2))
        self.assertEqual([e.sequence for e in self.journal.for_run(health.run_id, limit=10)], [1, 2])

    def test_process_exit_before_commit_rolls_back_unacknowledged_insert(self):
        run = uuid4()
        event = SupervisorEvent('SUPERVISOR_CREATED', datetime(2026, 1, 1, tzinfo=timezone.utc),
                                SupervisorState.CREATED, None)
        first = self.journal.append(run_id=run, sequence=1, event=event)
        script = """
import os, sqlite3, sys
from datetime import datetime, timezone
from uuid import UUID
from aiomql_engine.journal import OperationalJournal
from aiomql_engine.supervisor import SupervisorEvent, SupervisorState
real_connect = sqlite3.connect
class ExitBeforeCommit(sqlite3.Connection):
    def commit(self):
        os._exit(23)
def connect(*args, **kwargs):
    return real_connect(*args, **kwargs, factory=ExitBeforeCommit)
sqlite3.connect = connect
journal = OperationalJournal(sys.argv[1])
journal.append(run_id=UUID(sys.argv[2]), sequence=2,
    event=SupervisorEvent('ENGINE_STARTING', datetime(2026,1,1,tzinfo=timezone.utc), SupervisorState.STARTING, None))
"""
        response = subprocess.run([sys.executable, '-S', '-B', '-c', script, str(self.path), str(run)],
            env={**os.environ, 'PYTHONPATH': str(ROOT / 'src')}, capture_output=True, timeout=10)
        self.assertEqual(response.returncode, 23, response.stderr.decode())
        self.assertEqual(OperationalJournal(self.path).latest(limit=5), (first,))
        second = self.journal.append(run_id=run, sequence=2,
            event=SupervisorEvent('ENGINE_STARTING', event.timestamp, SupervisorState.STARTING, None))
        self.assertEqual(second.event_id, first.event_id + 1)

    def test_cross_process_duplicates_and_capacity_boundary(self):
        path = self.path.parent / 'bounded.sqlite3'
        journal = OperationalJournal.create(path, capacity=1)
        script = """
from datetime import datetime, timezone
import sys, time
from pathlib import Path
from uuid import UUID
from aiomql_engine.journal import OperationalJournal, JournalError
from aiomql_engine.supervisor import SupervisorEvent, SupervisorState
barrier = Path(sys.argv[3])
for _ in range(1000):
    if barrier.exists(): break
    time.sleep(.005)
else: raise AssertionError('barrier timeout')
journal = OperationalJournal(sys.argv[1])
try:
    row=journal.append(run_id=UUID(sys.argv[2]), sequence=1,
        event=SupervisorEvent('SUPERVISOR_CREATED', datetime(2026,1,1,tzinfo=timezone.utc), SupervisorState.CREATED, None))
    print('OK', row.event_id)
except JournalError as error:
    print(error.code.value)
"""
        def contend(runs, marker):
            barrier = self.path.parent / marker
            children = [subprocess.Popen([sys.executable, '-S', '-B', '-c', script, str(path), str(run), str(barrier)],
                env={**os.environ, 'PYTHONPATH': str(ROOT / 'src')}, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                for run in runs]
            try:
                barrier.touch()
                results = []
                for child in children:
                    out, err = child.communicate(timeout=10)
                    self.assertEqual(child.returncode, 0, err.decode())
                    results.append(out.decode().strip())
                return sorted(results)
            finally:
                for child in children:
                    if child.poll() is None:
                        child.kill()
                    child.wait()
        run = uuid4()
        self.assertEqual(contend([run, run], 'same'), ['OK 1', 'OK 1'])
        self.assertEqual(contend([uuid4(), uuid4()], 'full'), ['CAPACITY', 'CAPACITY'])
        self.assertEqual((journal.retention().stored, journal.latest(limit=5)[0].event_id), (1, 1))


    def test_constructor_interruption_propagates_without_creating_runtime(self):
        with patch.object(self.journal, 'append', side_effect=KeyboardInterrupt('private')):
            with self.assertRaises(KeyboardInterrupt) as error:
                EngineSupervisor(journal=self.journal)
        self.assertNotIn('private', str(error.exception))

    def test_sqlite_full_rolls_back_and_keeps_every_acknowledged_event(self):
        real_connect = sqlite3.connect

        def constrained_connect(*args, **kwargs):
            db = real_connect(*args, **kwargs)
            if 'mode=rw' in str(args[0]):
                pages = db.execute('PRAGMA page_count').fetchone()[0]
                db.execute(f'PRAGMA max_page_count = {pages}')
            return db

        acknowledged = []
        event = SupervisorEvent('SUPERVISOR_CREATED', datetime(2026, 1, 1, tzinfo=timezone.utc),
                                SupervisorState.CREATED, None)
        with patch('aiomql_engine.journal.sqlite3.connect', side_effect=constrained_connect):
            for _ in range(500):
                try:
                    acknowledged.append(self.journal.append(run_id=uuid4(), sequence=1, event=event))
                except JournalError as error:
                    self.assertEqual(error.code, 'STORAGE')
                    break
            else:
                self.fail('test failed to exhaust the constrained SQLite page space')
        reopened = OperationalJournal(self.path)
        self.assertEqual(reopened.after(0, limit=500), tuple(acknowledged))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone(), ('ok',))
