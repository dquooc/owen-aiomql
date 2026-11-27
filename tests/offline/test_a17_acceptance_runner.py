"""Exercise the A17 native runner with an inert SDK and disposable SQLite."""

from contextlib import closing
from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from uuid import UUID

from test_engine_mt5_readonly import FakeSDK

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))


class A17AcceptanceRunnerTests(unittest.TestCase):
    def setUp(self):
        from aiomql_engine.config import EngineConfig, EngineMode
        from aiomql_engine.ledger_api import load_ledger

        self.folder = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'a17_acceptance.sqlite3'
        self.ledger = load_ledger()
        self.account = self.ledger.AccountRef(
            UUID('28b2cf61-7a98-479c-a144-d0979ad7e419'), 'broker-a', 'demo-server',
            123, 'Fake demo', 0)
        with closing(self.ledger.SQLiteDealRepository(self.path)) as repository:
            repository.register_account(self.account)
        self.start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.end = datetime(2026, 1, 2, tzinfo=timezone.utc)
        self.config = EngineConfig(mode=EngineMode.READ_ONLY, mt5_enabled=True, recovery_enabled=True,
                                   database_path=self.path, mt5_expected_login=123,
                                   mt5_expected_server='demo-server', recovery_broker_namespace='broker-a',
                                   recovery_bootstrap_start=self.start)
        self.sdk = FakeSDK()
        self.sdk.ACCOUNT_TRADE_MODE_DEMO = 0
        self.sdk.account = SimpleNamespace(login=123, server='demo-server', trade_mode=0)
        self.runner = self.load_runner()
        self.addCleanup(lambda: self.assertEqual(self.sdk.mutations, 0))

    def load_runner(self):
        path = ROOT / 'tools/windows/accept_a17_readonly.py'
        spec = importlib.util.spec_from_file_location('_a17_acceptance_runner', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_pending_recovery_one_fetch_and_durable_checkpoint(self):
        report = self.runner.run_acceptance(self.config, sdk_loader=lambda: self.sdk, horizon=self.end)
        self.assertEqual(report['result'], 'PASS')
        self.assertEqual(report['history_calls'], 1)
        self.assertEqual(report['recovery_status'], 'PENDING_RECONCILIATION')
        self.assertEqual(report['runtime_state'], 'STOPPED')
        self.assertFalse(report['runtime_connected'])
        self.assertFalse(report['checkpoint_advanced'])
        self.assertEqual(self.sdk.events.count('shutdown'), 1)
        with closing(self.ledger.SQLiteDealRepository(self.path)) as repository:
            self.assertIsNone(repository.get_checkpoint(self.account.mt5_account_id))

    def test_unregistered_identity_rejected_before_native_access(self):
        from dataclasses import replace
        with self.assertRaises(RuntimeError):
            self.runner.run_acceptance(replace(self.config, recovery_broker_namespace='other'),
                                       sdk_loader=lambda: self.sdk, horizon=self.end)
        self.assertEqual(self.sdk.events, [])


if __name__ == '__main__':
    unittest.main()
