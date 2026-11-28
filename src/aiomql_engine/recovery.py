"""One explicitly requested recovery; accepted ledger/manager contracts unchanged."""

from datetime import datetime, timedelta, timezone
from enum import StrEnum

from .config import EngineConfig
from .ledger_api import load_ledger


class RecoveryStatus(StrEnum):
    NOT_REQUESTED = 'NOT_REQUESTED'
    REQUESTED = 'REQUESTED'
    PENDING_RECONCILIATION = 'PENDING_RECONCILIATION'
    FAILED = 'FAILED'
    COMPLETED = 'COMPLETED'


class OneShotRecovery:
    """Own an existing registered ledger; construction does no source/clock work."""

    def __init__(self, config: EngineConfig, *, repository_factory=None, clock=None):
        config.validate_recovery()
        if clock is not None and not callable(clock):
            raise TypeError('recovery clock must be callable')
        try:
            path = config.database_path.resolve(strict=True)
            if not path.is_file() or not path.parent.is_dir():
                raise ValueError
        except (OSError, ValueError):
            raise ValueError('recovery requires an existing ledger file in an existing parent directory') from None
        self._closed = False
        self._attempted = False
        self.result = None
        self.assurance = None
        self.status = RecoveryStatus.REQUESTED
        self.config = config
        self.ledger = load_ledger()
        if clock is None:
            clock = self.ledger.utc_now if config.recovery_end is None else lambda: config.recovery_end
        self.clock = clock
        self.repository = None
        try:
            factory = self.ledger.SQLiteDealRepository if repository_factory is None else repository_factory
            self.repository = factory(path)
            self.account = self.repository.resolve_account(
                broker_namespace=config.recovery_broker_namespace,
                server=config.mt5_expected_server, login=config.mt5_expected_login)
            if (not isinstance(self.account, self.ledger.AccountRef)
                    or (self.account.broker_namespace, self.account.server, self.account.login) !=
                    (config.recovery_broker_namespace, config.mt5_expected_server, config.mt5_expected_login)):
                raise ValueError('configured account is not registered in the selected ledger')
        except BaseException as error:
            try:
                self.close()
            except BaseException:
                error.add_note('Recovery repository cleanup also failed; details withheld.')
            raise

    async def execute(self, session, *, record_read):
        if self._attempted or self._closed:
            raise RuntimeError('one-shot recovery cannot be executed again; compose a new runtime')
        self._attempted = True
        try:
            ledger = self.ledger
            class ObservedHistorySource(ledger.MetaTraderDealHistorySource):
                async def fetch(self, account_ref, from_time, to_time):
                    record_read(started_at=datetime.now(timezone.utc))
                    batch = await super().fetch(account_ref, from_time, to_time)
                    record_read(completed_at=datetime.now(timezone.utc))
                    return batch

            source = ObservedHistorySource(session, broker_namespace=self.config.recovery_broker_namespace)
            ingestor = ledger.DealIngestor(source, self.repository)
            owner = self

            class BoundedIngestor:
                async def ingest_range_with_evidence(self, *, account_ref, from_time, to_time):
                    # Validate the manager's exact planned range before invoking
                    # the accepted ingestor/source. Never prepare or read clock twice.
                    window = ledger.RecoveryRange(from_time, to_time)
                    if window.to_time - window.from_time > timedelta(days=owner.config.mt5_max_history_days):
                        raise ValueError('planned recovery exceeds the configured history limit')
                    execution = await ingestor.ingest_range_with_evidence(
                        account_ref=account_ref, from_time=from_time, to_time=to_time)
                    if execution.source_evidence is not None:
                        owner.assurance = execution.source_evidence.assurance
                    return execution

            manager = ledger.RecoveryManager(
                account_lookup=self.repository, checkpoints=self.repository,
                snapshot_reader=self.repository, ingestor=BoundedIngestor(), clock=self.clock,
                config=ledger.RecoveryConfig(overlap=self.config.recovery_overlap,
                                             bootstrap_start=self.config.recovery_bootstrap_start))
            self.result = await manager.recover(account=self.account)
            self.status = RecoveryStatus(self.result.outcome.value)
            return 1 if self.status is RecoveryStatus.FAILED else 0
        except BaseException:
            self.status = RecoveryStatus.FAILED
            raise

    def close(self):
        if not self._closed:
            self._closed = True
            if self.repository is not None:
                self.repository.close()
