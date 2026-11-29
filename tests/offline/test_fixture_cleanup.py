"""Regression for independently owned SQLite fixture cleanup."""
from contextlib import contextmanager
import importlib
import os
from pathlib import Path
import tempfile
import unittest
from uuid import UUID

AFFECTED_MODULES = (
    "test_checkpoint_conditional", "test_checkpoint_crash", "test_conditional_recovery",
    "test_ingestion_evidence_binding", "test_ledger_snapshot",
    "test_recovery_hardening", "test_recovery_reconciliation",
)


@contextmanager
def isolated_directory():
    previous = Path.cwd()
    with tempfile.TemporaryDirectory(dir=previous) as directory:
        os.chdir(directory)
        try:
            yield Path(directory)
        finally:
            os.chdir(previous)


class FixtureCleanupTests(unittest.TestCase):
    def test_affected_tests_leave_no_sqlite_files_after_success(self):
        for name in AFFECTED_MODULES:
            with self.subTest(module=name), isolated_directory() as folder:
                module = importlib.import_module(name)
                suite = unittest.defaultTestLoader.loadTestsFromModule(module)
                cases = [case for group in suite for case in group]
                self.assertTrue(cases)
                result = unittest.TestResult()
                cases[0].run(result)
                self.assertTrue(result.wasSuccessful(), result.failures + result.errors)
                self.assertEqual(list(folder.iterdir()), [], "Fixture files survived a successful test")


    def test_cleanup_failure_is_reported_and_remaining_cleanup_runs(self):
        from unittest.mock import patch
        from ledger_fixtures import LedgerFixture
        from test_deal_normalizer import ledger
        repositories = []

        class Owner(unittest.TestCase):
            def runTest(owner):
                fixture = LedgerFixture(owner)
                repositories.append(fixture.repo)

        with isolated_directory() as folder:
            with patch.object(ledger.SQLiteDealRepository, "close",
                              side_effect=OSError("injected repository cleanup failure")):
                result = unittest.TestResult()
                Owner().run(result)
            self.assertFalse(result.wasSuccessful())
            self.assertEqual(len(result.errors), 1)
            self.assertIn("injected repository cleanup failure", result.errors[0][1])
            self.assertEqual(list(folder.iterdir()), [])
            repositories[0].close()

    def test_partial_setup_failure_still_closes_repository_and_removes_files(self):
        from unittest.mock import patch
        from ledger_fixtures import LedgerFixture
        from test_deal_normalizer import ledger
        repositories = []

        class FailingRegistration(ledger.SQLiteDealRepository):
            def register_account(repository, account):
                repositories.append(repository)
                raise RuntimeError("injected fixture registration failure")

        class Owner(unittest.TestCase):
            def setUp(owner):
                LedgerFixture(owner)

            def runTest(owner):
                raise AssertionError("body must not run")

        with isolated_directory() as folder:
            with patch.object(ledger, "SQLiteDealRepository", FailingRegistration):
                result = unittest.TestResult()
                Owner().run(result)
            self.assertEqual(len(result.errors), 1)
            self.assertIn("injected fixture registration failure", result.errors[0][1])
            self.assertEqual(result.failures, [])
            self.assertEqual(list(folder.iterdir()), [])
            with self.assertRaisesRegex(RuntimeError, "closed"):
                repositories[0].get_checkpoint(UUID(int=1))

    def test_body_failure_does_not_leave_fixture_files(self):
        from ledger_fixtures import LedgerFixture

        class Owner(unittest.TestCase):
            def runTest(owner):
                LedgerFixture(owner)
                raise RuntimeError("injected test body failure")

        with isolated_directory() as folder:
            result = unittest.TestResult()
            Owner().run(result)
            self.assertEqual(len(result.errors), 1)
            self.assertIn("injected test body failure", result.errors[0][1])
            self.assertEqual(list(folder.iterdir()), [])

    def test_async_cancellation_cleans_resources_on_the_running_owner(self):
        import asyncio
        from ledger_fixtures import LedgerFixture

        class Owner(unittest.IsolatedAsyncioTestCase):
            def setUp(owner):
                LedgerFixture(owner)

            async def runTest(owner):
                raise asyncio.CancelledError("injected cancellation")

        with isolated_directory() as folder:
            result = unittest.TestResult()
            Owner().run(result)
            self.assertEqual(len(result.errors), 1)
            self.assertIn("CancelledError", result.errors[0][1])
            self.assertEqual(list(folder.iterdir()), [])

    def test_fixtures_have_independent_databases_and_repository_lifetimes(self):
        from ledger_fixtures import LedgerFixture
        from test_deal_normalizer import ledger, raw_deal
        repositories = []

        class Owner(unittest.TestCase):
            def runTest(owner):
                first, second = LedgerFixture(owner), LedgerFixture(owner)
                repositories.extend((first.repo, second.repo))
                owner.assertNotEqual(first.path.parent, second.path.parent)
                deal = ledger.normalize_deal(first.account, raw_deal(), first.start, "cleanup-fixture")
                first.repo.ingest(first.account, deal)
                owner.assertIsNotNone(first.repo.get(first.account.mt5_account_id, 9001))
                owner.assertIsNone(second.repo.get(second.account.mt5_account_id, 9001))

        with isolated_directory() as folder:
            result = unittest.TestResult()
            Owner().run(result)
            self.assertTrue(result.wasSuccessful(), result.errors + result.failures)
            self.assertEqual(list(folder.iterdir()), [])
            for repository in repositories:
                with self.assertRaisesRegex(RuntimeError, "closed"):
                    repository.get_checkpoint(UUID(int=1))

    def test_wal_and_shm_are_released_before_fixture_directory_cleanup(self):
        import sqlite3
        from ledger_fixtures import LedgerFixture
        observed_sidecars = []

        class Owner(unittest.TestCase):
            def runTest(owner):
                fixture = LedgerFixture(owner)
                db = sqlite3.connect(fixture.path, isolation_level=None)
                owner.addCleanup(db.close)
                owner.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
                db.execute("CREATE TABLE cleanup_probe(value)")
                db.execute("INSERT INTO cleanup_probe VALUES (1)")
                for suffix in ("-wal", "-shm"):
                    sidecar = Path(str(fixture.path) + suffix)
                    owner.assertTrue(sidecar.is_file(), "WAL fixture must exercise real sidecars")
                    observed_sidecars.append(sidecar)

        with isolated_directory() as folder:
            result = unittest.TestResult()
            Owner().run(result)
            self.assertTrue(result.wasSuccessful(), result.errors + result.failures)
            self.assertEqual(len(observed_sidecars), 2)
            self.assertEqual(list(folder.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
