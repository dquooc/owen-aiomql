"""Pure, explicit observations; no acquisition, persistence or readiness gate."""

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
import sys
from types import ModuleType
from typing import TYPE_CHECKING
from uuid import UUID

from .recovery import RecoveryStatus
from .runtime_status import ReconciliationState, RuntimeErrorCategory, RuntimeState
from .supervisor import (
    CheckpointStatus, ConnectionStatus, ShutdownStatus, SupervisorEvent,
    SupervisorHealth, SupervisorJournalHealth, SupervisorOperation, SupervisorState,
    _TRANSITIONS,
)

if TYPE_CHECKING:
    from .journal import JournalEntry, JournalErrorCode

SCHEMA_VERSION = 1
MAX_EVIDENCE_EVENTS = 500
_MAX_SEQUENCE = 2**63 - 1


def _lifecycle_paths():
    # Enumerate the existing single-use lifecycle, including partial prefixes.
    paths = [(SupervisorState.CREATED,)]
    for path in paths:
        for state in sorted(_TRANSITIONS[path[-1]], key=lambda state: state.value):
            if state not in path:
                paths.append((*path, state))
    return tuple(paths)


_LIFECYCLE_PATHS = _lifecycle_paths()


class Severity(StrEnum):
    INFO = 'INFO'
    WARNING = 'WARNING'
    CRITICAL = 'CRITICAL'


class RuntimeHealthCategory(StrEnum):
    UNKNOWN = 'UNKNOWN'
    IDLE = 'IDLE'
    STARTING = 'STARTING'
    ACTIVE = 'ACTIVE'
    DEGRADED = 'DEGRADED'
    STOPPING = 'STOPPING'
    STOPPED = 'STOPPED'
    FAILED = 'FAILED'


class JournalStatus(StrEnum):
    UNKNOWN = 'UNKNOWN'
    DISABLED = 'DISABLED'
    ENABLED = 'ENABLED'


class WarningCode(StrEnum):
    LIVE_STATUS_UNKNOWN = 'LIVE_STATUS_UNKNOWN'
    SUPERVISOR_FAILED = 'SUPERVISOR_FAILED'
    SUPERVISOR_DEGRADED = 'SUPERVISOR_DEGRADED'
    RUNTIME_FAILED = 'RUNTIME_FAILED'
    RUNTIME_DEGRADED = 'RUNTIME_DEGRADED'
    JOURNAL_FAILURE = 'JOURNAL_FAILURE'
    DURABILITY_UNCERTAIN = 'DURABILITY_UNCERTAIN'
    SHUTDOWN_UNCONFIRMED = 'SHUTDOWN_UNCONFIRMED'
    RECONCILIATION_UNKNOWN = 'RECONCILIATION_UNKNOWN'
    RECONCILIATION_REJECTED = 'RECONCILIATION_REJECTED'
    RECOVERY_FAILED = 'RECOVERY_FAILED'
    OBSERVED_ERROR = 'OBSERVED_ERROR'
    HISTORICAL_FAILURE = 'HISTORICAL_FAILURE'
    SHUTDOWN_UNCERTAIN = 'SHUTDOWN_UNCERTAIN'
    EVIDENCE_NEWER_THAN_SNAPSHOT = 'EVIDENCE_NEWER_THAN_SNAPSHOT'


@dataclass(frozen=True, slots=True)
class MonitoringWarning:
    code: WarningCode
    severity: Severity


@dataclass(frozen=True, slots=True)
class MonitoringReport:
    """Validated observation returned by observe(), never a live readiness claim."""

    schema_version: int
    observed_at: datetime
    supervisor_state: SupervisorState | None
    runtime_state: RuntimeState | None
    runtime_health: RuntimeHealthCategory
    connection: ConnectionStatus | None
    last_error: RuntimeErrorCategory | None
    shutdown: ShutdownStatus | None
    journal: JournalStatus
    journal_run_id: UUID | None
    confirmed_durable_sequence: int | None
    first_unconfirmed_sequence: int | None
    journal_error: 'JournalErrorCode | None'
    recovery: RecoveryStatus | None
    recovery_completed: bool | None
    reconciliation: ReconciliationState | None
    reconciliation_approved: bool | None
    checkpoint: CheckpointStatus | None
    checkpoint_advanced: bool | None
    historical_run_id: UUID | None
    historical_state: SupervisorState | None
    historical_sequence: int | None
    historical_event_id: int | None
    historical_timestamp: datetime | None
    warnings: tuple[MonitoringWarning, ...]
    severity: Severity

    @property
    def broker_account_verified(self) -> None:
        # No accepted input carries account/trade-mode verification evidence.
        return None

    def to_dict(self) -> dict:
        """A fresh JSON-compatible value; no paths, raw errors or caller metadata."""
        enum_fields = ('supervisor_state', 'runtime_state', 'runtime_health', 'connection',
                       'last_error', 'shutdown', 'journal', 'journal_error', 'recovery',
                       'reconciliation', 'checkpoint', 'historical_state', 'severity')
        values = {name: None if (value := getattr(self, name)) is None else value.value
                  for name in enum_fields}
        values.update(
            schema_version=self.schema_version, observed_at=_timestamp(self.observed_at),
            journal_run_id=None if self.journal_run_id is None else str(self.journal_run_id),
            historical_run_id=None if self.historical_run_id is None else str(self.historical_run_id),
            confirmed_durable_sequence=self.confirmed_durable_sequence,
            first_unconfirmed_sequence=self.first_unconfirmed_sequence,
            recovery_completed=self.recovery_completed,
            reconciliation_approved=self.reconciliation_approved,
            broker_account_verified=None, checkpoint_advanced=self.checkpoint_advanced,
            historical_sequence=self.historical_sequence, historical_event_id=self.historical_event_id,
            historical_timestamp=None if self.historical_timestamp is None else _timestamp(self.historical_timestamp),
            warnings=[{'code': warning.code.value, 'severity': warning.severity.value} for warning in self.warnings],
        )
        return values


def _journal_contract():
    # Already-read evidence must have its defining module loaded. Never import
    # it while validating input: even a rejected input must perform no I/O.
    module = sys.modules.get(__package__ + '.journal')
    _require(type(module) is ModuleType)
    return module


def _timestamp(value: datetime) -> str:
    return value.isoformat(timespec='microseconds').removesuffix('+00:00') + 'Z'


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError('Invalid monitoring evidence.')


def _utc(value, observed_at=None) -> None:
    _require(type(value) is datetime and value.tzinfo is timezone.utc)
    if observed_at is not None:
        _require(value <= observed_at)


def _sequence(value, minimum=0) -> None:
    _require(type(value) is int and minimum <= value <= _MAX_SEQUENCE)


def _validate_snapshot(snapshot, observed_at) -> None:
    _require(type(snapshot) is SupervisorHealth)
    for name, expected, optional in (
        ('state', SupervisorState, False), ('runtime_state', RuntimeState, True),
        ('connection', ConnectionStatus, False), ('last_error', RuntimeErrorCategory, True),
        ('recovery', RecoveryStatus, False), ('reconciliation', ReconciliationState, False),
        ('checkpoint', CheckpointStatus, False), ('shutdown', ShutdownStatus, False),
        ('last_successful_operation', SupervisorOperation, True),
    ):
        value = getattr(snapshot, name)
        _require(type(value) is expected or (optional and value is None))
    for name in ('last_successful_read_at', 'last_read_attempt_at',
                 'checkpoint_completed_through', 'last_successful_operation_at'):
        value = getattr(snapshot, name)
        if value is not None:
            _utc(value, observed_at)
    _require(snapshot.checkpoint_advanced is None or type(snapshot.checkpoint_advanced) is bool)
    if snapshot.checkpoint_advanced is True or snapshot.recovery is RecoveryStatus.COMPLETED:
        _require(snapshot.reconciliation is ReconciliationState.APPROVED
                 and snapshot.checkpoint is CheckpointStatus.PRESENT
                 and snapshot.checkpoint_completed_through is not None)
    if snapshot.state is SupervisorState.STOPPED:
        _require(snapshot.shutdown is ShutdownStatus.CONFIRMED)
    health = snapshot.journal
    if health is not None:
        _require(type(health) is SupervisorJournalHealth)
        _require(type(health.run_id) is UUID and health.run_id.version == 4)
        _sequence(health.durable_through)
        if health.failed_sequence is None:
            _require(health.failure is None)
        else:
            JournalErrorCode = _journal_contract().JournalErrorCode

            _sequence(health.failed_sequence, 1)
            _require(health.failed_sequence == health.durable_through + 1
                     and type(health.failure) is JournalErrorCode)


def _validate_entries(entries, observed_at):
    _require(type(entries) is tuple and len(entries) <= MAX_EVIDENCE_EVENTS)
    if not entries:
        return {}
    journal = _journal_contract()
    JournalEntry, JOURNAL_SCHEMA = journal.JournalEntry, journal.SCHEMA_VERSION
    _event_fields = journal._event_fields

    previous_id = 0
    runs = {}
    for entry in entries:
        _require(type(entry) is JournalEntry)
        _require(type(entry.schema_version) is int and entry.schema_version == JOURNAL_SCHEMA)
        _sequence(entry.event_id, 1)
        _require(entry.event_id > previous_id)
        _utc(entry.timestamp, observed_at)
        try:
            _event_fields(entry.run_id, entry.sequence,
                          SupervisorEvent(entry.kind, entry.timestamp, entry.supervisor_state, entry.error_category))
        except ValueError:
            raise ValueError('Invalid monitoring evidence.') from None
        run = runs.setdefault(entry.run_id, [])
        if run:
            _require(entry.sequence == run[-1].sequence + 1
                     and entry.supervisor_state in _TRANSITIONS[run[-1].supervisor_state])
        run.append(entry)
        previous_id = entry.event_id
    for run in runs.values():
        _require(any(_matches(path, run) for path in _LIFECYCLE_PATHS))
    return runs


def _matches(path, entries):
    return all(entry.sequence <= len(path) and path[entry.sequence - 1] is entry.supervisor_state
               for entry in entries)


def _same_boundary_error(sequence, entries, snapshot):
    return all(entry.error_category is snapshot.last_error
               for entry in entries if entry.sequence == sequence)


def _validate_durability(snapshot, runs):
    if snapshot is None or snapshot.journal is None:
        return False
    health = snapshot.journal
    entries = runs.get(health.run_id, ())
    if health.failed_sequence is not None:
        # Persistence stops permanently at the first unconfirmed append. That
        # append alone can be present after an ambiguous commit; never later ones.
        _require(not entries or entries[-1].sequence <= health.failed_sequence)
        _require(any(len(path) >= health.failed_sequence and path[-1] is snapshot.state
                     and _matches(path, entries) and _same_boundary_error(len(path), entries, snapshot)
                     for path in _LIFECYCLE_PATHS))
        return False
    anchor = max(1, health.durable_through)
    if health.durable_through == 0:
        _require(snapshot.state is SupervisorState.CREATED)
    _require(_same_boundary_error(anchor, entries, snapshot))
    _require(any(len(path) >= anchor and path[anchor - 1] is snapshot.state
                 and _matches(path, entries) for path in _LIFECYCLE_PATHS))
    # Later records can make the supplied snapshot stale. Keep both observations
    # and explicitly flag their different boundaries; do not update confirmation.
    return bool(entries and entries[-1].sequence > health.durable_through)


def observe(*, observed_at: datetime, snapshot: SupervisorHealth | None = None,
            journal_entries: 'tuple[JournalEntry, ...]' = (), schema_version: int = SCHEMA_VERSION) -> MonitoringReport:
    """Aggregate caller evidence once. A journal page must be unfiltered and ordered.

    No clock, filesystem, SQLite, SDK, task, supervisor or ledger operation occurs.
    Supplied snapshots are observations, not proof of current process liveness.
    """
    _require(type(schema_version) is int and schema_version == SCHEMA_VERSION)
    _utc(observed_at)
    if snapshot is not None:
        _validate_snapshot(snapshot, observed_at)
    runs = _validate_entries(journal_entries, observed_at)
    newer_evidence = _validate_durability(snapshot, runs)

    state = None if snapshot is None else snapshot.state
    runtime = None if snapshot is None else snapshot.runtime_state
    health = None if snapshot is None else snapshot.journal
    reconciliation = None if snapshot is None else snapshot.reconciliation
    recovery = None if snapshot is None else snapshot.recovery
    latest = journal_entries[-1] if journal_entries else None
    warnings = []

    def warn(condition, code, severity):
        if condition:
            warnings.append(MonitoringWarning(code, severity))

    warn(snapshot is None, WarningCode.LIVE_STATUS_UNKNOWN, Severity.INFO)
    warn(state is SupervisorState.FAILED, WarningCode.SUPERVISOR_FAILED, Severity.CRITICAL)
    warn(state is SupervisorState.DEGRADED, WarningCode.SUPERVISOR_DEGRADED, Severity.WARNING)
    warn(runtime is RuntimeState.FAILED, WarningCode.RUNTIME_FAILED, Severity.CRITICAL)
    warn(runtime is RuntimeState.DEGRADED, WarningCode.RUNTIME_DEGRADED, Severity.WARNING)
    warn(health is not None and health.failure is not None, WarningCode.JOURNAL_FAILURE, Severity.WARNING)
    warn(health is not None and health.failed_sequence is not None, WarningCode.DURABILITY_UNCERTAIN, Severity.WARNING)
    warn(snapshot is not None and snapshot.shutdown is ShutdownStatus.UNCONFIRMED,
         WarningCode.SHUTDOWN_UNCONFIRMED, Severity.CRITICAL)
    approved = None
    if reconciliation in (ReconciliationState.APPROVED, ReconciliationState.REJECTED):
        approved = reconciliation is ReconciliationState.APPROVED
    warn(approved is None, WarningCode.RECONCILIATION_UNKNOWN, Severity.INFO)
    warn(approved is False, WarningCode.RECONCILIATION_REJECTED, Severity.WARNING)
    warn(recovery is RecoveryStatus.FAILED, WarningCode.RECOVERY_FAILED, Severity.WARNING)
    warn(snapshot is not None and snapshot.last_error is not None, WarningCode.OBSERVED_ERROR, Severity.WARNING)
    historical_failed = any(entry.supervisor_state is SupervisorState.FAILED for entry in journal_entries)
    historical_error = any(entry.error_category is not None for entry in journal_entries)
    warn(historical_failed or historical_error, WarningCode.HISTORICAL_FAILURE,
         Severity.CRITICAL if historical_failed else Severity.WARNING)
    warn(snapshot is not None and snapshot.shutdown is ShutdownStatus.UNKNOWN,
         WarningCode.SHUTDOWN_UNCERTAIN, Severity.WARNING)
    warn(newer_evidence, WarningCode.EVIDENCE_NEWER_THAN_SNAPSHOT, Severity.WARNING)
    severity_order = {Severity.INFO: 0, Severity.WARNING: 1, Severity.CRITICAL: 2}
    severity = max((warning.severity for warning in warnings), key=severity_order.__getitem__, default=Severity.INFO)
    runtime_health = (RuntimeHealthCategory.UNKNOWN if runtime is None else
                      RuntimeHealthCategory.IDLE if runtime is RuntimeState.CREATED else
                      RuntimeHealthCategory.ACTIVE if runtime is RuntimeState.RUNNING else
                      RuntimeHealthCategory(runtime.value))
    completed = (True if recovery is RecoveryStatus.COMPLETED else
                 False if recovery is RecoveryStatus.FAILED else None)
    return MonitoringReport(
        schema_version=SCHEMA_VERSION, observed_at=observed_at, supervisor_state=state,
        runtime_state=runtime, runtime_health=runtime_health,
        connection=None if snapshot is None else snapshot.connection,
        last_error=None if snapshot is None else snapshot.last_error,
        shutdown=None if snapshot is None else snapshot.shutdown,
        journal=JournalStatus.UNKNOWN if snapshot is None else
                JournalStatus.DISABLED if health is None else JournalStatus.ENABLED,
        journal_run_id=None if health is None else health.run_id,
        confirmed_durable_sequence=None if health is None else health.durable_through,
        first_unconfirmed_sequence=None if health is None else health.failed_sequence,
        journal_error=None if health is None else health.failure,
        recovery=recovery, recovery_completed=completed, reconciliation=reconciliation,
        reconciliation_approved=approved, checkpoint=None if snapshot is None else snapshot.checkpoint,
        checkpoint_advanced=None if snapshot is None else snapshot.checkpoint_advanced,
        historical_run_id=None if latest is None else latest.run_id,
        historical_state=None if latest is None else latest.supervisor_state,
        historical_sequence=None if latest is None else latest.sequence,
        historical_event_id=None if latest is None else latest.event_id,
        historical_timestamp=None if latest is None else latest.timestamp,
        warnings=tuple(warnings), severity=severity,
    )
