"""A26 lifecycle tests with the real runtime, fake MT5 and disposable SQLite."""

import asyncio
from contextlib import closing
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
import importlib.util
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from threading import Event, Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import UUID

from test_deal_normalizer import raw_deal
from test_engine_mt5_readonly import FakeSDK

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('aiomql_engine.supervisor'), 'A26 supervisor is missing')
        from aiomql_engine import EngineSupervisor
        from aiomql_engine.config import EngineConfig, EngineMode
        from aiomql_engine.mt5_readonly import MT5ReadOnlySession
        from aiomql_engine.supervisor import SupervisorLifecycleError, SupervisorOperationError
        self.Supervisor = EngineSupervisor
        self.LifecycleError = SupervisorLifecycleError
        self.OperationError = SupervisorOperationError
        self.sdk = FakeSDK()
        self.config = EngineConfig(mode=EngineMode.READ_ONLY, mt5_enabled=True, mt5_expected_login=123,
                                   mt5_expected_server='demo-server')
        self.factory = lambda c: MT5ReadOnlySession(c, sdk_loader=lambda: self.sdk)
        self.addCleanup(lambda: self.assertEqual(self.sdk.mutations, 0))

    def compose(self, config=None, **kwargs):
        supervisor = self.Supervisor(self.config if config is None else config, session_factory=self.factory, **kwargs)
        self.addCleanup(supervisor.request_shutdown)
        return supervisor

    def test_default_lifecycle_has_immutable_snapshots_and_ordered_utc_events(self):
        with patch.dict(os.environ, {'AIOMQL_ENGINE_MT5_ENABLED': 'true'}), \
                patch('aiomql_engine.mt5_readonly._load_sdk', side_effect=AssertionError('SDK')), \
                patch('sqlite3.connect', side_effect=AssertionError('ledger')):
            supervisor = self.Supervisor(session_factory=lambda _: self.fail('offline session construction'))
            created = supervisor.health_snapshot()
            self.assertEqual(created.state, 'CREATED')
            self.assertIsNone(created.runtime_state)
            self.assertEqual(created.connection, 'NOT_ATTEMPTED')
            self.assertEqual(created.checkpoint, 'NOT_ATTEMPTED')
            self.assertEqual(created.shutdown, 'NOT_ATTEMPTED')
            self.assertIsNone(created.last_successful_operation)
            self.assertIsNone(supervisor.wait_for_shutdown(timeout=0))
            self.assertEqual(supervisor.start(), 0)
            running = supervisor.health_snapshot()
            self.assertEqual((running.state, running.runtime_state), ('RUNNING', 'RUNNING'))
            self.assertEqual(running.connection, 'NOT_ATTEMPTED')
            self.assertIsNone(running.last_read_attempt_at)
            self.assertIsNone(running.last_successful_read_at)
            self.assertEqual(running.last_successful_operation, 'START')
            with self.assertRaises(FrozenInstanceError):
                running.state = 'STOPPED'
            with self.assertRaises(self.LifecycleError):
                supervisor.start()
            supervisor.request_shutdown()
            supervisor.request_shutdown()
            stopped = supervisor.wait_for_shutdown(timeout=0)
            self.assertEqual((stopped.state, stopped.runtime_state, stopped.shutdown), ('STOPPED', 'STOPPED', 'CONFIRMED'))
            self.assertEqual(stopped.last_successful_operation, 'SHUTDOWN')
            self.assertGreaterEqual(stopped.last_successful_operation_at, running.last_successful_operation_at)
            self.assertEqual(running.state, 'RUNNING')
            self.assertEqual(stopped.reconciliation, 'NOT_ATTEMPTED')
            with self.assertRaises(self.LifecycleError):
                supervisor.start()
            events = supervisor.events()
            self.assertEqual(tuple(event.kind for event in events),
                             ('SUPERVISOR_CREATED', 'ENGINE_STARTING', 'ENGINE_RUNNING',
                              'ENGINE_STOPPING', 'ENGINE_STOPPED'))
            self.assertTrue(all(event.timestamp.utcoffset() == timedelta(0) for event in events))
            with self.assertRaises(FrozenInstanceError):
                events[0].kind = 'ENGINE_FAILED'

    def test_shutdown_before_start_prevents_construction_and_start(self):
        supervisor = self.Supervisor(self.config, session_factory=lambda _: self.fail('late session construction'))
        supervisor.request_shutdown()
        self.assertEqual(supervisor.wait_for_shutdown(0).shutdown, 'CONFIRMED')
        self.assertIsNone(supervisor.health_snapshot().runtime_state)
        with self.assertRaises(self.LifecycleError):
            supervisor.start()

    def test_snapshot_does_not_poll_a_connected_terminal(self):
        supervisor = self.compose()
        self.assertEqual(supervisor.start(), 0)
        observed = tuple(self.sdk.events)
        health = supervisor.health_snapshot()
        self.assertEqual(health.connection, 'CONNECTED')
        self.assertEqual(health.recovery, 'NOT_REQUESTED')
        self.assertIsNone(health.last_successful_read_at)
        self.assertEqual(supervisor.events()[-1].kind, 'ENGINE_RUNNING')
        self.assertEqual(tuple(self.sdk.events), observed)
        supervisor.request_shutdown()
        self.assertEqual(supervisor.health_snapshot().connection, 'DISCONNECTED')
        self.assertEqual(self.sdk.events.count('shutdown'), 1)

    def test_startup_failures_are_categorized_and_diagnostics_are_safe(self):
        for changes, category in (
                ({'terminal': SimpleNamespace(connected=False)}, 'TERMINAL_UNAVAILABLE'),
                ({'account': SimpleNamespace(login=456, server='secret-account-fixture')}, 'ACCOUNT_UNVERIFIED'),
                ({'failure': RuntimeError('secret-error-fixture')}, 'SDK_INITIALIZATION')):
            with self.subTest(category=category), patch.multiple(self.sdk, **changes):
                supervisor = self.compose()
                with self.assertRaises(self.OperationError) as caught:
                    supervisor.start()
                snapshot = supervisor.wait_for_shutdown(0)
                self.assertEqual((snapshot.state, snapshot.runtime_state), ('FAILED', 'FAILED'))
                self.assertEqual(snapshot.last_error, category)
                self.assertEqual(snapshot.shutdown, 'CONFIRMED')
                self.assertEqual(snapshot.connection, 'DISCONNECTED')
                self.assertIsNone(snapshot.last_successful_operation)
                self.assertEqual(supervisor.events()[-1].error, category)
                self.assertNotIn('secret-', repr((snapshot, supervisor.events(), caught.exception)))
                supervisor.request_shutdown()
        self.assertEqual(self.sdk.events.count('shutdown'), 3)

    def test_startup_interruption_propagates_after_cleanup(self):
        self.sdk.failure = KeyboardInterrupt('secret-interrupt-fixture')
        supervisor = self.compose()
        with self.assertRaises(KeyboardInterrupt) as caught:
            supervisor.start()
        snapshot = supervisor.wait_for_shutdown(0)
        self.assertEqual(snapshot.last_error, 'CANCELLED')
        self.assertEqual(snapshot.shutdown, 'CONFIRMED')
        self.assertEqual(self.sdk.events.count('shutdown'), 1)
        self.assertNotIn('secret-', str(caught.exception))

    def test_second_supervisor_does_not_initialize_or_close_the_owner(self):
        owner, contender = self.compose(), self.compose()
        owner.start()
        before = list(self.sdk.events)
        with self.assertRaises(self.OperationError):
            contender.start()
        self.assertEqual(contender.health_snapshot().last_error, 'OWNERSHIP_UNAVAILABLE')
        self.assertEqual(self.sdk.events, before)
        self.assertEqual(owner.health_snapshot().connection, 'CONNECTED')
        owner.request_shutdown()
        third = self.compose()
        self.assertEqual(third.start(), 0)

    def test_unconfirmed_shutdown_is_reported_and_preserves_process_poisoning(self):
        code = """
from aiomql_engine import EngineSupervisor
from aiomql_engine.config import EngineConfig, EngineMode
from aiomql_engine.mt5_readonly import MT5ReadOnlySession
from aiomql_engine.supervisor import SupervisorOperationError
from test_engine_mt5_readonly import FakeSDK

config = EngineConfig(mode=EngineMode.READ_ONLY, mt5_enabled=True, mt5_expected_login=123,
                      mt5_expected_server='demo-server')
for discovery in ('explicit', 'startup'):
    import sys
    if discovery != sys.argv[1]:
        continue
    sdk = FakeSDK()
    def unconfirmed():
        sdk.events.append('shutdown')
        return False
    sdk.shutdown = unconfirmed
    if discovery == 'startup':
        sdk.initialized = False
    def create(source):
        return EngineSupervisor(config, session_factory=lambda c: MT5ReadOnlySession(c, sdk_loader=lambda: source))
    owner = create(sdk)
    try:
        if discovery == 'explicit':
            owner.start()
            owner.request_shutdown()
        else:
            owner.start()
    except SupervisorOperationError:
        pass
    else:
        raise AssertionError('uncertain shutdown did not fail safely')
    snapshot = owner.wait_for_shutdown(0)
    assert snapshot.state == 'FAILED' and snapshot.shutdown == 'UNCONFIRMED'
    assert snapshot.connection == 'UNKNOWN'
    assert snapshot.last_error == ('SHUTDOWN' if discovery == 'explicit' else 'SDK_INITIALIZATION')
    owner.request_shutdown()
    assert sdk.events.count('shutdown') == 1
    other = FakeSDK()
    contender = create(other)
    try:
        contender.start()
    except SupervisorOperationError:
        pass
    else:
        raise AssertionError('contender broke process-wide ownership')
    assert contender.health_snapshot().last_error == 'OWNERSHIP_UNAVAILABLE'
    assert other.events == []
    assert sdk.mutations == other.mutations == 0
"""
        for mode in ('explicit', 'startup'):
            with self.subTest(mode=mode):
                result = subprocess.run([sys.executable, '-S', '-B', '-c', code, mode], cwd=ROOT, timeout=15,
                                        capture_output=True, text=True, env={
                                            **os.environ,
                                            'PYTHONPATH': os.pathsep.join(map(str, (ROOT / 'src', ROOT / 'tests/offline'))),
                                        })
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def recovery_fixture(self):
        from aiomql_engine.ledger_api import load_ledger
        self.ledger = load_ledger()
        folder = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / 'ledger.sqlite3'
        self.account = self.ledger.AccountRef(UUID('cc17f0e2-0784-4d99-81cc-ce44e990767c'),
                                              'demo-broker', 'demo-server', 123, 'test company', 0)
        with closing(self.ledger.SQLiteDealRepository(self.db)) as repo:
            repo.register_account(self.account)
        self.start_time = datetime(2023, 11, 14, tzinfo=timezone.utc)
        self.end_time = datetime(2023, 11, 15, tzinfo=timezone.utc)
        self.sdk.result = (raw_deal(),)
        return replace(self.config, recovery_enabled=True, database_path=self.db,
                       recovery_broker_namespace='demo-broker', recovery_bootstrap_start=self.start_time,
                       recovery_end=self.end_time)

    def test_pending_recovery_has_read_evidence_and_no_checkpoint_advancement(self):
        supervisor = self.compose(self.recovery_fixture())
        self.assertEqual(supervisor.start(), 0)
        health = supervisor.health_snapshot()
        self.assertEqual((health.state, health.connection), ('RUNNING', 'CONNECTED'))
        self.assertEqual(health.recovery, 'PENDING_RECONCILIATION')
        self.assertEqual(health.reconciliation, 'INDETERMINATE')
        self.assertEqual(health.checkpoint, 'ABSENT')
        self.assertIs(health.checkpoint_advanced, False)
        self.assertGreaterEqual(health.last_successful_read_at, health.last_read_attempt_at)
        self.assertEqual([event for event in self.sdk.events if isinstance(event, tuple) and event[0] == 'history'],
                         [('history', self.start_time, self.end_time)])
        supervisor.request_shutdown()
        with closing(self.ledger.SQLiteDealRepository(self.db)) as repo:
            self.assertIsNotNone(repo.get(self.account.mt5_account_id, 9001))
            self.assertIsNone(repo.get_checkpoint(self.account.mt5_account_id))

    def test_failed_history_degrades_without_inventing_a_successful_read(self):
        supervisor = self.compose(self.recovery_fixture())
        self.sdk.result = None
        self.assertEqual(supervisor.start(), 1)
        health = supervisor.health_snapshot()
        self.assertEqual((health.state, health.runtime_state), ('DEGRADED', 'DEGRADED'))
        self.assertEqual(health.connection, 'DISCONNECTED')
        self.assertEqual(health.recovery, 'FAILED')
        self.assertEqual(health.last_error, 'READ')
        self.assertIsNone(health.last_successful_read_at)
        self.assertIsNotNone(health.last_read_attempt_at)
        self.assertEqual(supervisor.events()[-1].kind, 'ENGINE_DEGRADED')
        supervisor.request_shutdown()
        self.assertEqual(self.sdk.events.count('shutdown'), 1)

    def test_sqlite_ingest_failure_is_reported_without_payload_or_advancement(self):
        config = self.recovery_fixture()
        class BadWrite(self.ledger.SQLiteDealRepository):
            def ingest(self, account, deal):
                raise sqlite3.OperationalError('secret-ledger-fixture')
        supervisor = self.compose(config, repository_factory=BadWrite)
        self.assertEqual(supervisor.start(), 1)
        health = supervisor.health_snapshot()
        self.assertEqual((health.state, health.last_error), ('DEGRADED', 'STORAGE'))
        self.assertEqual(health.connection, 'CONNECTED')
        self.assertIsNotNone(health.last_successful_read_at)
        self.assertIs(health.checkpoint_advanced, False)
        self.assertNotIn('secret-ledger-fixture', repr((health, supervisor.events())))
        supervisor.request_shutdown()
        with closing(self.ledger.SQLiteDealRepository(self.db)) as repo:
            self.assertIsNone(repo.get_checkpoint(self.account.mt5_account_id))

    def test_sqlite_open_failure_never_attempts_mt5_and_is_sanitized(self):
        config = self.recovery_fixture()
        def sqlite_open(_):
            raise sqlite3.OperationalError('secret-sqlite-path')
        supervisor = self.compose(config, repository_factory=sqlite_open)
        with self.assertRaises(self.OperationError) as caught:
            supervisor.start()
        health = supervisor.wait_for_shutdown(0)
        self.assertEqual((health.state, health.last_error), ('FAILED', 'STORAGE'))
        self.assertEqual(health.connection, 'NOT_ATTEMPTED')
        self.assertEqual(self.sdk.events, [])
        self.assertNotIn('secret-sqlite-path', repr(caught.exception))

    def test_timeout_and_shutdown_request_during_blocked_initialize(self):
        entered, release = Event(), Event()
        native_init = self.sdk.initialize
        supervisor = self.compose()
        results = []

        def block(*, timeout):
            entered.set()
            if not release.wait(timeout=10):
                raise AssertionError('test did not release startup')
            return native_init(timeout=timeout)

        self.sdk.initialize = block
        worker = Thread(target=lambda: results.append(supervisor.start()))
        worker.start()
        try:
            self.assertTrue(entered.wait(timeout=5))
            self.assertEqual(supervisor.health_snapshot().runtime_state, 'STARTING')
            self.assertEqual(supervisor.health_snapshot().connection, 'UNKNOWN')
            supervisor.request_shutdown()
            self.assertEqual(supervisor.health_snapshot().shutdown, 'REQUESTED')
            self.assertIsNone(supervisor.wait_for_shutdown(0))
            with self.assertRaises(self.LifecycleError):
                supervisor.start()
            self.assertEqual(self.sdk.events, [])
        finally:
            release.set()
            worker.join(timeout=10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results, [0])
        self.assertEqual(supervisor.wait_for_shutdown(0).state, 'STOPPED')
        self.assertEqual(self.sdk.events.count('shutdown'), 1)

    def test_async_stop_request_and_cancellation_never_close_in_flight_history(self):
        supervisor = self.compose(self.recovery_fixture())
        entered, release, cancelled = Event(), Event(), Event()
        native_fetch = self.sdk.history_deals_get
        running = []

        def block(start, end):
            entered.set()
            if not release.wait(timeout=10):
                raise AssertionError('test did not release history')
            return native_fetch(start, end)

        async def run():
            running.append((asyncio.get_running_loop(), asyncio.current_task()))
            try:
                await supervisor.start_async()
            except asyncio.CancelledError:
                cancelled.set()

        self.sdk.history_deals_get = block
        worker = Thread(target=lambda: asyncio.run(run()))
        worker.start()
        try:
            self.assertTrue(entered.wait(timeout=5))
            supervisor.request_shutdown()
            loop, task = running[0]
            loop.call_soon_threadsafe(task.cancel)
            active = supervisor.health_snapshot()
            self.assertEqual((active.state, active.runtime_state), ('STARTING', 'RUNNING'))
            self.assertEqual(active.shutdown, 'REQUESTED')
            self.assertIsNotNone(active.last_read_attempt_at)
            self.assertIsNone(active.last_successful_read_at)
            self.assertIsNone(supervisor.wait_for_shutdown(0))
            self.assertNotIn('shutdown', self.sdk.events)
        finally:
            release.set()
            worker.join(timeout=10)
        self.assertFalse(worker.is_alive())
        self.assertTrue(cancelled.is_set())
        failed = supervisor.wait_for_shutdown(0)
        self.assertEqual((failed.state, failed.last_error, failed.shutdown), ('FAILED', 'CANCELLED', 'CONFIRMED'))
        self.assertEqual(self.sdk.events.count('shutdown'), 1)
        with closing(self.ledger.SQLiteDealRepository(self.db)) as repo:
            self.assertIsNone(repo.get_checkpoint(self.account.mt5_account_id))

    def test_sync_start_rejects_a_running_event_loop_without_consuming_instance(self):
        async def run():
            supervisor = self.Supervisor()
            with self.assertRaises(self.LifecycleError):
                supervisor.start()
            self.assertEqual(supervisor.health_snapshot().state, 'CREATED')
            self.assertEqual(await supervisor.start_async(), 0)
            supervisor.request_shutdown()
        asyncio.run(run())


    def test_cancellation_during_initialize_cleans_up_after_the_native_call_returns(self):
        supervisor = self.compose()
        entered, release, cancelled = Event(), Event(), Event()
        initialize = self.sdk.initialize
        running = []

        def block(*, timeout):
            entered.set()
            if not release.wait(timeout=10):
                raise AssertionError('test did not release initialize')
            return initialize(timeout=timeout)

        async def start():
            running.append((asyncio.get_running_loop(), asyncio.current_task()))
            try:
                await supervisor.start_async()
            except asyncio.CancelledError:
                cancelled.set()

        self.sdk.initialize = block
        worker = Thread(target=lambda: asyncio.run(start()))
        worker.start()
        try:
            self.assertTrue(entered.wait(timeout=5))
            loop, task = running[0]
            loop.call_soon_threadsafe(task.cancel)
            self.assertIsNone(supervisor.wait_for_shutdown(0))
            self.assertNotIn('shutdown', self.sdk.events)
        finally:
            release.set()
            worker.join(timeout=10)
        self.assertFalse(worker.is_alive())
        self.assertTrue(cancelled.is_set())
        snapshot = supervisor.wait_for_shutdown(0)
        self.assertEqual((snapshot.state, snapshot.runtime_state), ('FAILED', 'STOPPED'))
        self.assertEqual((snapshot.shutdown, snapshot.last_error), ('CONFIRMED', 'CANCELLED'))
        self.assertEqual(self.sdk.events.count('shutdown'), 1)

    def test_interruption_after_composition_closes_the_unstarted_repository(self):
        config = self.recovery_fixture()
        closes = []

        class TrackedRepository(self.ledger.SQLiteDealRepository):
            def close(inner):
                closes.append(1)
                super().close()

        supervisor = self.compose(config, repository_factory=TrackedRepository)
        with patch('aiomql_engine.execution.EngineRuntime.run_async', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                supervisor.start()
        self.assertEqual(closes, [1])
        self.assertEqual(supervisor.wait_for_shutdown(0).shutdown, 'CONFIRMED')
        self.assertEqual(self.sdk.events, [])


    def test_shutdown_waits_for_cleanup_and_deduplicates_concurrent_requests(self):
        entered, release = Event(), Event()
        native_shutdown = self.sdk.shutdown
        terminal = []

        def block():
            entered.set()
            if not release.wait(timeout=10):
                raise AssertionError('test did not release shutdown')
            return native_shutdown()

        self.sdk.shutdown = block
        supervisor = self.compose()
        supervisor.start()
        worker = Thread(target=supervisor.request_shutdown)
        worker.start()
        waiter = Thread(target=lambda: terminal.append(supervisor.wait_for_shutdown(5)))
        try:
            self.assertTrue(entered.wait(timeout=5))
            waiter.start()
            supervisor.request_shutdown()
            health = supervisor.health_snapshot()
            self.assertEqual((health.state, health.runtime_state), ('STOPPING', 'STOPPING'))
            self.assertEqual(health.shutdown, 'IN_PROGRESS')
            self.assertIsNone(supervisor.wait_for_shutdown(0))
            self.assertEqual(self.sdk.events.count('shutdown'), 0)
        finally:
            release.set()
            worker.join(timeout=10)
            if waiter.ident is not None:
                waiter.join(timeout=10)
        self.assertFalse(worker.is_alive())
        self.assertFalse(waiter.is_alive())
        self.assertEqual(len(terminal), 1)
        self.assertEqual((terminal[0].state, terminal[0].shutdown), ('STOPPED', 'CONFIRMED'))
        self.assertEqual(self.sdk.events.count('shutdown'), 1)


    def test_offline_supervisor_does_not_load_sqlite_or_the_sdk(self):
        code = """
import sys
from aiomql_engine import EngineSupervisor

supervisor = EngineSupervisor()
assert supervisor.start() == 0
supervisor.health_snapshot()
supervisor.request_shutdown()
assert 'MetaTrader5' not in sys.modules
assert 'sqlite3' not in sys.modules
assert 'aiomql' not in sys.modules
"""
        result = subprocess.run([sys.executable, '-S', '-B', '-c', code], cwd=ROOT, timeout=10,
                                capture_output=True, text=True,
                                env={**os.environ, 'PYTHONPATH': str(ROOT / 'src')})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
