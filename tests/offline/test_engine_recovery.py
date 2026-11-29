"""A17 composition against fake read sessions and real reopenable SQLite files."""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import importlib.util
import io
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event, Thread
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

from test_engine_mt5_readonly import FakeSDK
from test_deal_normalizer import raw_deal

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))


class EngineRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('aiomql_engine.recovery'),
                             'A17 one-shot recovery wiring is missing')
        from aiomql_engine.ledger_api import load_ledger
        from aiomql_engine.config import EngineConfig, EngineMode
        self.ledger = load_ledger()
        self.folder = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'ledger.sqlite3'
        self.account = self.ledger.AccountRef(UUID('cc17f0e2-0784-4d99-81cc-ce44e990767c'),
                                              'broker-a', 'demo-server', 123, 'Fake company', 0)
        self.start = datetime(2023, 11, 14, tzinfo=timezone.utc)
        self.end = datetime(2023, 11, 15, tzinfo=timezone.utc)
        self.config = EngineConfig(mode=EngineMode.READ_ONLY, mt5_enabled=True, recovery_enabled=True,
                                   database_path=self.path, mt5_expected_login=123,
                                   mt5_expected_server='demo-server', recovery_broker_namespace='broker-a',
                                   recovery_bootstrap_start=self.start)
        repository = self.ledger.SQLiteDealRepository(self.path)
        repository.register_account(self.account)
        repository.close()
        self.sdk = FakeSDK()
        self.sdk.result = (raw_deal(),)
        self.repositories, self.clock_calls = [], 0
        self.addCleanup(lambda: self.assertEqual(self.sdk.mutations, 0))

    def clock(self):
        self.clock_calls += 1
        return self.end

    def repository(self, path):
        test = self
        class TrackedRepository(self.ledger.SQLiteDealRepository):
            close_calls = 0
            def close(inner):
                inner.close_calls += 1
                super().close()
            def register_account(inner, account):
                test.fail('Product path attempted account registration')
            def advance_checkpoint(inner, *args, **kwargs):
                test.fail('Unverified recovery attempted checkpoint advancement')
            advance_checkpoint_if_expected = advance_checkpoint
        repository = TrackedRepository(path)
        self.repositories.append(repository)
        return repository

    def compose(self, config=None, **kwargs):
        from aiomql_engine import compose_runtime
        from aiomql_engine.mt5_readonly import MT5ReadOnlySession
        runtime = compose_runtime(self.config if config is None else config,
                                  session_factory=kwargs.pop('session_factory', lambda c: MT5ReadOnlySession(c, sdk_loader=lambda: self.sdk)),
                                  repository_factory=kwargs.pop('repository_factory', self.repository),
                                  recovery_clock=kwargs.pop('recovery_clock', self.clock), **kwargs)
        self.addCleanup(runtime.shutdown)
        return runtime

    def fetches(self):
        return [e for e in self.sdk.events if isinstance(e, tuple) and e[0] == 'history']

    def test_composition_opens_configured_ledger_but_no_native_or_recovery_until_run(self):
        runtime = self.compose()
        self.assertEqual(len(self.repositories), 1)
        self.assertEqual(self.repositories[0].path, self.path.resolve())
        self.assertEqual(self.sdk.events, [])
        self.assertEqual(self.clock_calls, 0)
        self.assertIsNone(runtime.recovery_result)
        self.assertEqual(runtime.recovery_status, 'REQUESTED')

    def test_one_run_uses_one_horizon_fetch_and_retains_pending_reconciliation(self):
        runtime = self.compose()
        self.assertEqual(runtime.run(), 0)
        result = runtime.recovery_result
        self.assertEqual(runtime.recovery_status, 'PENDING_RECONCILIATION')
        self.assertIs(result.outcome, self.ledger.RecoveryOutcome.PENDING_RECONCILIATION)
        self.assertIs(result.reconciliation_result.status, self.ledger.ReconciliationStatus.INDETERMINATE)
        self.assertIs(result.reconciliation_result.reason, self.ledger.ReconciliationReason.EVIDENCE_INSUFFICIENT)
        self.assertEqual(result.checkpoint_before, result.checkpoint_after)
        self.assertEqual(result.ingestion_report.inserted, 1)
        self.assertEqual(self.clock_calls, 1)
        self.assertIs(runtime.recovery_assurance, self.ledger.SourceHistoryAssurance.CALL_COMPLETED_UNVERIFIED)
        self.assertEqual(self.fetches(), [('history', self.start, self.end)])
        runtime.shutdown()
        runtime.shutdown()
        self.assertEqual(self.repositories[0].close_calls, 1)
        self.assertEqual(self.sdk.events.count('shutdown'), 1)

    def test_runtime_cannot_execute_recovery_twice(self):
        runtime = self.compose()
        runtime.run()
        with self.assertRaises(RuntimeError):
            runtime.run()
        self.assertEqual((self.clock_calls, len(self.fetches())), (1, 1))

    def test_cancellation_does_not_release_resources_while_native_read_is_in_flight(self):
        entered, released, cancelled, done = (Event() for _ in range(4))
        native_fetch = self.sdk.history_deals_get
        runtime = self.compose()
        outcome = []

        def blocking_fetch(start, end):
            entered.set()
            if not released.wait(timeout=10):
                raise AssertionError('test did not release native call')
            return native_fetch(start, end)

        async def run():
            loop, task = asyncio.get_running_loop(), asyncio.current_task()
            outcome.append((loop, task))
            try:
                await runtime.run_async()
            except asyncio.CancelledError:
                cancelled.set()

        def worker():
            try:
                asyncio.run(run())
            finally:
                done.set()

        self.sdk.history_deals_get = blocking_fetch
        thread = Thread(target=worker)
        thread.start()
        try:
            self.assertTrue(entered.wait(timeout=5))
            loop, task = outcome[0]
            loop.call_soon_threadsafe(task.cancel)
            with self.assertRaises(RuntimeError):
                asyncio.run(runtime.run_async())
            with self.assertRaises(RuntimeError):
                runtime.shutdown()
            self.assertFalse(done.is_set())
            self.assertEqual(self.repositories[0].close_calls, 0)
            self.assertNotIn('shutdown', self.sdk.events)
            health = runtime.health_snapshot()
            self.assertEqual(health.state, 'RUNNING')
            self.assertIsNotNone(health.last_read_attempt_at)
            self.assertIsNone(health.last_successful_read_at)
        finally:
            released.set()
            thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertTrue(cancelled.is_set())
        self.assertEqual(self.repositories[0].close_calls, 1)
        self.assertEqual(self.sdk.events.count('shutdown'), 1)
        self.assertEqual(len(self.fetches()), 1)
        health = runtime.health_snapshot()
        self.assertEqual(health.state, 'FAILED')
        self.assertEqual(health.last_error, 'CANCELLED')
        self.assertFalse(health.connected)
        self.assertGreaterEqual(health.last_successful_read_at, health.last_read_attempt_at)
        self.assertIsNone(runtime.recovery_assurance)
        self.assertFalse(health.checkpoint_known)

    def test_restart_replays_duplicates_and_preserves_durable_original(self):
        first = self.compose()
        first.run()
        first.shutdown()
        second = self.compose()
        second.run()
        second.shutdown()
        self.assertEqual(second.recovery_result.ingestion_report.duplicates, 1)
        self.assertEqual(second.recovery_status, 'PENDING_RECONCILIATION')
        with self.reopen() as repository:
            self.assertEqual(str(repository.get(self.account.mt5_account_id, 9001).price), '1.12345')
            self.assertIsNone(repository.get_checkpoint(self.account.mt5_account_id))

    def reopen(self):
        from contextlib import closing
        return closing(self.ledger.SQLiteDealRepository(self.path))

    def test_conflict_observation_survives_reopen_and_repeated_replay(self):
        first = self.compose()
        first.run()
        first.shutdown()
        self.sdk.result = (raw_deal(price=1.25),)
        for _ in range(2):
            runtime = self.compose()
            self.assertEqual(runtime.run(), 1)
            self.assertEqual(runtime.recovery_result.ingestion_report.conflicts, 1)
            self.assertIs(runtime.recovery_result.reconciliation_result.reason, self.ledger.ReconciliationReason.CONFLICT_PRESENT)
            self.assertEqual(runtime.recovery_status, 'FAILED')
            runtime.shutdown()
        with self.reopen() as repository:
            self.assertEqual(len(repository.list_observations(self.account.mt5_account_id, 9001)), 1)
            self.assertEqual(str(repository.get(self.account.mt5_account_id, 9001).price), '1.12345')
            self.assertIsNone(repository.get_checkpoint(self.account.mt5_account_id))

    def test_bootstrap_future_missing_or_over_limit_never_fetches(self):
        for start in (None, self.end + timedelta(seconds=1), self.end - timedelta(days=8)):
            runtime = self.compose(replace(self.config, recovery_bootstrap_start=start))
            with self.assertRaises(ValueError):
                runtime.run()
            self.assertEqual(runtime.recovery_status, 'FAILED')
        self.assertEqual(self.fetches(), [])
        self.assertTrue(all(repo.close_calls == 1 for repo in self.repositories))

    def test_existing_checkpoint_range_is_not_clamped_or_bootstrap_substituted(self):
        with self.reopen() as repository:
            checkpoint = repository.advance_checkpoint(self.account, self.end - timedelta(days=8))
        runtime = self.compose()
        with self.assertRaises(ValueError):
            runtime.run()
        self.assertEqual(self.fetches(), [])
        with self.reopen() as repository:
            self.assertEqual(repository.get_checkpoint(self.account.mt5_account_id), checkpoint)

    def test_existing_checkpoint_allows_no_bootstrap_and_overlap_is_exact(self):
        checkpoint_time = self.end - timedelta(hours=1)
        with self.reopen() as repository:
            repository.advance_checkpoint(self.account, checkpoint_time)
        runtime = self.compose(replace(self.config, recovery_bootstrap_start=None, recovery_overlap=timedelta(minutes=2)))
        runtime.run()
        self.assertEqual(self.fetches(), [('history', checkpoint_time - timedelta(minutes=2), self.end)])
        self.assertEqual(runtime.recovery_result.checkpoint_before, runtime.recovery_result.checkpoint_after)

    def test_runtime_health_keeps_a_guarded_read_separate_from_checkpoint_completion(self):
        checkpoint_time = self.end - timedelta(hours=1)
        with self.reopen() as repository:
            before = repository.advance_checkpoint(self.account, checkpoint_time)
        runtime = self.compose(replace(self.config, recovery_overlap=timedelta(minutes=2)))
        initial = runtime.health_snapshot()
        self.assertEqual(runtime.run(), 0)
        running = runtime.health_snapshot()
        self.assertTrue(running.connected)
        self.assertEqual(running.state, 'RUNNING')
        self.assertEqual(running.reconciliation, 'INDETERMINATE')
        self.assertIsNone(running.last_error)
        self.assertGreaterEqual(running.last_successful_read_at, running.last_read_attempt_at)
        self.assertTrue(running.checkpoint_known)
        self.assertEqual(running.checkpoint_completed_through, checkpoint_time)
        self.assertEqual(initial.state, 'CREATED')
        self.assertFalse(initial.checkpoint_known)
        self.assertEqual(self.fetches(), [('history', checkpoint_time - timedelta(minutes=2), self.end)])

        runtime.shutdown()
        stopped = runtime.health_snapshot()
        self.assertEqual(stopped.state, 'STOPPED')
        self.assertFalse(stopped.connected)
        self.assertEqual(stopped.reconciliation, 'INDETERMINATE')
        self.assertEqual(stopped.checkpoint_completed_through, checkpoint_time)
        self.assertEqual(self.sdk.events.count('shutdown'), 1)
        with self.reopen() as repository:
            self.assertEqual(repository.get_checkpoint(self.account.mt5_account_id), before)

    def test_unknown_identity_rejected_and_repository_closed_before_session_creation(self):
        with self.assertRaises(ValueError):
            self.compose(replace(self.config, recovery_broker_namespace='unknown'),
                         session_factory=lambda c: self.fail('session created for unknown identity'))
        self.assertEqual(self.clock_calls, 0)
        self.assertEqual(self.repositories[0].close_calls, 1)
        self.assertEqual(self.sdk.events, [])

    def test_ledger_identity_mismatch_does_not_open_native_session(self):
        with self.assertRaises(ValueError):
            self.compose(replace(self.config, mt5_expected_login=999))
        self.assertEqual(self.sdk.events, [])

    def test_native_identity_mismatch_prevents_ingestion(self):
        self.sdk.account.login = 999
        runtime = self.compose()
        with self.assertRaises(RuntimeError):
            runtime.run()
        self.assertEqual(self.fetches(), [])
        with self.reopen() as repository:
            self.assertIsNone(repository.get(self.account.mt5_account_id, 9001))
        self.assertEqual(self.repositories[0].close_calls, 1)

    def test_missing_file_parent_directory_or_memory_path_has_no_fallback(self):
        for path in (self.path.parent / 'missing.sqlite3', self.path.parent / 'absent' / 'ledger.sqlite3', self.path.parent, ':memory:'):
            with self.assertRaises(ValueError):
                self.compose(replace(self.config, database_path=path))
        self.assertEqual(self.sdk.events, [])
        self.assertFalse((self.path.parent / 'absent').exists())

    def test_recovery_config_requires_explicit_path_namespace_and_connection(self):
        for changes in ({'database_path': None}, {'recovery_broker_namespace': None},
                         {'mt5_enabled': False}, {'recovery_overlap': timedelta(days=8)}):
            with self.assertRaises(ValueError):
                self.compose(replace(self.config, **changes))
        self.assertEqual(self.sdk.events, [])

    def test_invalid_bootstrap_timezone_rejected(self):
        for value in (self.start.replace(tzinfo=None), 'fake-secret'):
            with self.assertRaises((TypeError, ValueError)):
                replace(self.config, recovery_bootstrap_start=value)

    def test_explicit_environment_settings_parse_without_credentials(self):
        from aiomql_engine.config import load_config
        config = load_config({'AIOMQL_ENGINE_MODE': 'read_only', 'AIOMQL_ENGINE_MT5_ENABLED': 'true',
                              'AIOMQL_ENGINE_RECOVERY_ENABLED': 'true', 'AIOMQL_ENGINE_DATABASE_PATH': str(self.path),
                              'AIOMQL_ENGINE_MT5_EXPECTED_LOGIN': '123', 'AIOMQL_ENGINE_MT5_EXPECTED_SERVER': 'demo-server',
                              'AIOMQL_ENGINE_RECOVERY_BROKER_NAMESPACE': 'broker-a',
                              'AIOMQL_ENGINE_RECOVERY_BOOTSTRAP_START': '2023-11-14T00:00:00+00:00'})
        self.assertEqual(config, self.config)
        with self.assertRaises(ValueError) as caught:
            load_config({'AIOMQL_ENGINE_RECOVERY_BOOTSTRAP_START': 'fake-secret'})
        self.assertNotIn('fake-secret', str(caught.exception))

    def test_fetch_failure_returns_failed_result_and_runner_closes(self):
        self.sdk.result = None
        runtime = self.compose()
        self.assertEqual(runtime.run(), 1)
        self.assertEqual(runtime.recovery_status, 'FAILED')
        self.assertIs(runtime.recovery_result.outcome, self.ledger.RecoveryOutcome.FAILED)
        health = runtime.health_snapshot()
        self.assertEqual(health.state, 'DEGRADED')
        self.assertEqual(health.last_error, 'RECOVERY')
        self.assertFalse(health.connected)
        self.assertEqual(health.reconciliation, 'NOT_ATTEMPTED')
        self.assertIsNotNone(health.last_read_attempt_at)
        self.assertIsNone(health.last_successful_read_at)
        self.assertTrue(health.checkpoint_known)
        self.assertIsNone(health.checkpoint_completed_through)
        runtime.shutdown()
        self.assertEqual(self.repositories[0].close_calls, 1)

    def test_empty_history_remains_pending_with_no_checkpoint(self):
        self.sdk.result = ()
        runtime = self.compose()
        self.assertEqual(runtime.run(), 0)
        self.assertEqual(runtime.recovery_status, 'PENDING_RECONCILIATION')
        self.assertIsNone(runtime.recovery_result.checkpoint_after)
        self.assertEqual(runtime.recovery_result.ingestion_report.retrieved, 0)

    def test_cancellation_closes_repository_and_session_and_propagates(self):
        self.sdk.result = asyncio.CancelledError()
        runtime = self.compose()
        with self.assertRaises(asyncio.CancelledError):
            runtime.run()
        self.assertEqual(runtime.recovery_status, 'FAILED')
        self.assertEqual(self.repositories[0].close_calls, 1)
        self.assertEqual(self.sdk.events.count('shutdown'), 1)

    def test_reconciliation_exception_retains_ingested_deal_and_closes_resources(self):
        module = sys.modules[f'{self.ledger.__name__}.reconciliation']
        failure = RuntimeError('test reconciliation failure')
        runtime = self.compose()
        with patch.object(module, 'evaluate_reconciliation', side_effect=failure):
            with self.assertRaises(RuntimeError) as caught:
                runtime.run()
        self.assertIs(caught.exception, failure)
        self.assertEqual(runtime.recovery_status, 'FAILED')
        self.assertEqual(self.repositories[0].close_calls, 1)
        self.assertEqual(self.sdk.events.count('shutdown'), 1)
        self.assertEqual(len(self.fetches()), 1)
        with self.reopen() as repository:
            self.assertIsNotNone(repository.get(self.account.mt5_account_id, 9001))
            self.assertIsNone(repository.get_checkpoint(self.account.mt5_account_id))

    def test_failed_composition_preserves_primary_failure_when_repository_close_fails(self):
        primary = RuntimeError('test factory failure')
        close = Mock(side_effect=RuntimeError('test cleanup failure'))

        def repository_factory(path):
            repository = self.repository(path)
            original_close = repository.close
            def close_then_fail():
                original_close()
                close()
            repository.close = close_then_fail
            return repository

        with self.assertRaises(RuntimeError) as caught:
            self.compose(repository_factory=repository_factory, session_factory=Mock(side_effect=primary))
        self.assertIs(caught.exception, primary)
        close.assert_called_once_with()
        self.assertEqual(self.sdk.events, [])

    def test_run_engine_finally_closes_real_dependencies_for_pending_and_failed(self):
        from aiomql_engine import run_engine
        from aiomql_engine.mt5_readonly import MT5ReadOnlySession
        for result, status in (((), 0), (None, 1)):
            self.sdk.result = result
            self.assertEqual(run_engine(self.config, repository_factory=self.repository, recovery_clock=self.clock,
                                        session_factory=lambda c: MT5ReadOnlySession(c, sdk_loader=lambda: self.sdk)), status)
        self.assertTrue(all(repo.close_calls == 1 for repo in self.repositories))
        self.assertEqual(self.sdk.events.count('shutdown'), 2)

    def test_environment_loaded_run_logs_pending_without_identity_or_path(self):
        from aiomql_engine import run_engine
        from aiomql_engine.logging import configure_logging
        from aiomql_engine.mt5_readonly import MT5ReadOnlySession
        stream = io.StringIO()
        with patch('aiomql_engine.entrypoint.load_config', return_value=self.config), \
                patch('aiomql_engine.entrypoint.configure_logging',
                      side_effect=lambda level: configure_logging(level, stream=stream)):
            self.assertEqual(run_engine(repository_factory=self.repository, recovery_clock=self.clock,
                                        session_factory=lambda c: MT5ReadOnlySession(c, sdk_loader=lambda: self.sdk)), 0)
        self.assertIn('recovery status=PENDING_RECONCILIATION', stream.getvalue())
        self.assertNotIn(str(self.path), stream.getvalue())
        self.assertNotIn('demo-server', stream.getvalue())

    def test_explicit_recovery_end_drives_historical_window_without_clock_injection(self):
        from aiomql_engine.config import load_config

        end = load_config({'AIOMQL_ENGINE_RECOVERY_END': self.end.isoformat()}).recovery_end
        runtime = self.compose(replace(self.config, recovery_end=end), recovery_clock=None)
        self.addCleanup(runtime.shutdown)
        self.assertEqual(runtime.run(), 0)
        self.assertEqual(self.fetches(), [('history', self.start, self.end)])
        self.assertEqual(runtime.recovery_status, 'PENDING_RECONCILIATION')
        self.assertIsNone(runtime.recovery_result.checkpoint_after)

    def test_default_repository_factory_and_clock_work_without_temporary_product_path(self):
        from aiomql_engine import compose_runtime
        from aiomql_engine.mt5_readonly import MT5ReadOnlySession
        start = datetime.now(timezone.utc) - timedelta(hours=1)
        self.sdk.result = ()
        runtime = compose_runtime(replace(self.config, recovery_bootstrap_start=start),
                                  session_factory=lambda c: MT5ReadOnlySession(c, sdk_loader=lambda: self.sdk))
        self.addCleanup(runtime.shutdown)
        self.assertEqual(runtime.run(), 0)
        self.assertEqual(runtime.recovery_status, 'PENDING_RECONCILIATION')
        runtime.shutdown()
        self.assertTrue(self.path.is_file())

    def test_partial_storage_failure_keeps_prior_commit_and_no_checkpoint(self):
        ledger = self.ledger
        class FailSecond(ledger.SQLiteDealRepository):
            def ingest(inner, account, deal):
                if deal.deal_ticket == 9002:
                    raise RuntimeError('test storage failure')
                return super().ingest(account, deal)
        self.sdk.result = (raw_deal(), raw_deal(ticket=9002))
        runtime = self.compose(repository_factory=FailSecond)
        self.assertEqual(runtime.run(), 1)
        self.assertEqual(runtime.recovery_status, 'FAILED')
        self.assertEqual(runtime.recovery_result.ingestion_report.inserted, 1)
        runtime.shutdown()
        with self.reopen() as repository:
            self.assertIsNotNone(repository.get(self.account.mt5_account_id, 9001))
            self.assertIsNone(repository.get(self.account.mt5_account_id, 9002))
            self.assertIsNone(repository.get_checkpoint(self.account.mt5_account_id))

    def test_repository_cleanup_failure_does_not_skip_session_shutdown(self):
        class FailingClose(self.ledger.SQLiteDealRepository):
            def close(inner):
                super().close()
                raise RuntimeError('test close failure')
        runtime = self.compose(repository_factory=FailingClose)
        runtime.run()
        with self.assertRaises(RuntimeError):
            runtime.shutdown()
        runtime.shutdown()
        self.assertEqual(self.sdk.events.count('shutdown'), 1)

    def test_wrong_repository_account_object_is_not_trusted(self):
        ledger = self.ledger
        account = replace(self.account, login=999)
        class WrongAccount(ledger.SQLiteDealRepository):
            def resolve_account(inner, **kwargs):
                return account
        with self.assertRaises(ValueError):
            self.compose(repository_factory=WrongAccount)
        self.assertEqual(self.sdk.events, [])

    def test_ledger_loader_is_cached_without_legacy_root_or_native_imports(self):
        script = '''
import asyncio, importlib.abc, sys
from datetime import datetime, timezone
from types import SimpleNamespace
sys.path.insert(0, 'src')
class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, *args):
        if fullname == 'aiomql' or fullname.startswith('aiomql.') or fullname == 'MetaTrader5':
            raise AssertionError('legacy/native import')
sys.meta_path.insert(0, Block())
from aiomql_engine import compose_runtime
from aiomql_engine.config import EngineConfig, EngineMode
from aiomql_engine.ledger_api import load_ledger
from aiomql_engine.mt5_readonly import MT5ReadOnlySession
assert load_ledger() is load_ledger()
class Fake:
    def initialize(self, **kwargs): return True
    def shutdown(self): pass
    def account_info(self): return SimpleNamespace(login=123, server='demo-server')
    def terminal_info(self): return SimpleNamespace(connected=True)
    def history_deals_get(self, *args): return ()
config = EngineConfig(mode=EngineMode.READ_ONLY, mt5_enabled=True, recovery_enabled=True,
                      database_path=sys.argv[1], mt5_expected_login=123, mt5_expected_server='demo-server',
                      recovery_broker_namespace='broker-a',
                      recovery_bootstrap_start=datetime(2023, 11, 14, tzinfo=timezone.utc))
runtime = compose_runtime(config, session_factory=lambda c: MT5ReadOnlySession(c, sdk_loader=Fake),
                          recovery_clock=lambda: datetime(2023, 11, 15, tzinfo=timezone.utc))
try:
    assert runtime.run() == 0
    assert runtime.recovery_status == 'PENDING_RECONCILIATION'
finally:
    runtime.shutdown()
assert 'aiomql' not in sys.modules and 'MetaTrader5' not in sys.modules
'''
        result = subprocess.run([sys.executable, '-B', '-c', script, str(self.path)], cwd=ROOT,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_session_factory_or_logging_error_closes_opened_repository(self):
        def fail(config):
            raise RuntimeError('test startup')
        with self.assertRaises(RuntimeError):
            self.compose(session_factory=fail)
        self.assertEqual(self.repositories[0].close_calls, 1)
        logger = Mock()
        logger.getChild.side_effect = RuntimeError('test logging')
        with patch('aiomql_engine.entrypoint.configure_logging', return_value=logger):
            with self.assertRaises(RuntimeError):
                self.compose()
        self.assertEqual(self.repositories[1].close_calls, 1)

    def test_async_runtime_supports_existing_event_loop_without_nesting(self):
        runtime = self.compose()
        async def run():
            with patch('asyncio.run', side_effect=AssertionError('nested event loop')):
                return await runtime.run_async()
        self.assertEqual(asyncio.run(run()), 0)
        self.assertEqual(len(self.fetches()), 1)

    def test_sync_recovery_in_running_loop_rejects_before_native_work(self):
        runtime = self.compose()
        async def invalid():
            with self.assertRaises(RuntimeError):
                runtime.run()
        asyncio.run(invalid())
        self.assertEqual(self.sdk.events, [])
        self.assertEqual(self.repositories[0].close_calls, 1)

    def test_no_recovery_status_when_disabled_and_no_ledger_factory_called(self):
        from aiomql_engine import compose_runtime
        from aiomql_engine.config import EngineConfig
        with patch('sqlite3.connect', side_effect=AssertionError('default opened SQLite')):
            runtime = compose_runtime(EngineConfig(), repository_factory=lambda p: self.fail('repository factory'))
            self.assertEqual(runtime.run(), 0)
            self.assertEqual(runtime.recovery_status, 'NOT_REQUESTED')
            self.assertIsNone(runtime.recovery_result)
            runtime.shutdown()


if __name__ == '__main__':
    unittest.main()
