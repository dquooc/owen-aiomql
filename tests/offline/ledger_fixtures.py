"""Synchronous, per-test SQLite resources; never instantiate a TestCase as a fixture."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
from uuid import UUID

from test_deal_ingestion import FakeSource
from test_deal_normalizer import ledger
from test_ledger_recovery_manager import CountingClock


class LedgerFixture:
    """Register cleanup immediately on the real owner, in dependency order."""

    def __init__(self, owner):
        folder = tempfile.TemporaryDirectory(prefix="aiomql-ledger-", dir=Path.cwd())
        owner.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "ledger.sqlite3"
        self.repo = ledger.SQLiteDealRepository(self.path)
        owner.addCleanup(self.repo.close)
        self.account = ledger.AccountRef(
            UUID("cc17f0e2-0784-4d99-81cc-ce44e990767c"),
            "broker-a", "server-live", 123456, "Broker A", 2)
        self.repo.register_account(self.account)
        self.start = datetime(2023, 11, 14, 22, 13, 20, tzinfo=timezone.utc)
        self.end = self.start + timedelta(days=1)


class VerifiedIngestor(ledger.DealIngestor):
    """Offline stronger-contract double; production assurance is unchanged."""

    async def ingest_range_with_evidence(self, *args, **kwargs):
        execution = await super().ingest_range_with_evidence(*args, **kwargs)
        if execution.source_evidence is not None:
            execution = replace(execution, source_evidence=replace(execution.source_evidence,
                                assurance=ledger.SourceHistoryAssurance.VERIFIED_COMPLETE))
        return execution


class ConditionalRecoveryFixture(LedgerFixture):
    def __init__(self, owner):
        super().__init__(owner)
        self.start = self.start.replace(microsecond=123000)
        self.end = self.start + timedelta(minutes=1, microseconds=456)
        self.clock = CountingClock(self.end, [])
        self.coordinator = ledger.AccountRecoveryCoordinator()

    def manager(self, records=(), verified=True, account=None, **changes):
        source = FakeSource(account or self.account, records)
        ingestor = (VerifiedIngestor if verified else ledger.DealIngestor)(source, self.repo)
        dependencies = dict(account_lookup=self.repo, checkpoints=self.repo,
                            config=ledger.RecoveryConfig(overlap=timedelta(seconds=1), bootstrap_start=self.start),
                            clock=self.clock, ingestor=ingestor, coordinator=self.coordinator)
        dependencies.update(changes)
        return ledger.RecoveryManager(**dependencies), source
