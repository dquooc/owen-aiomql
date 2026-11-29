"""Explicit, single-use supervision of the offline/read-only engine."""

import asyncio
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import StrEnum
import sys
from threading import Event, Lock, get_ident
from typing import TYPE_CHECKING, NoReturn

from .config import EngineConfig
from .entrypoint import compose_runtime
from .execution import EngineRuntime
from .mt5_readonly import MT5ReadOnlySession, ReadOnlySessionError, SessionFactory
from .recovery import RecoveryStatus
from .runtime_status import ReconciliationState, RuntimeErrorCategory, RuntimeState

if TYPE_CHECKING:
    from uuid import UUID

    from .journal import JournalErrorCode, OperationalJournal


class SupervisorState(StrEnum):
    CREATED = 'CREATED'
    STARTING = 'STARTING'
    RUNNING = 'RUNNING'
    DEGRADED = 'DEGRADED'
    STOPPING = 'STOPPING'
    STOPPED = 'STOPPED'
    FAILED = 'FAILED'


class ConnectionStatus(StrEnum):
    NOT_ATTEMPTED = 'NOT_ATTEMPTED'
    UNKNOWN = 'UNKNOWN'
    CONNECTED = 'CONNECTED'
    DISCONNECTED = 'DISCONNECTED'


class CheckpointStatus(StrEnum):
    NOT_ATTEMPTED = 'NOT_ATTEMPTED'
    UNKNOWN = 'UNKNOWN'
    ABSENT = 'ABSENT'
    PRESENT = 'PRESENT'


class ShutdownStatus(StrEnum):
    NOT_ATTEMPTED = 'NOT_ATTEMPTED'
    REQUESTED = 'REQUESTED'
    IN_PROGRESS = 'IN_PROGRESS'
    CONFIRMED = 'CONFIRMED'
    UNCONFIRMED = 'UNCONFIRMED'
    UNKNOWN = 'UNKNOWN'


class SupervisorOperation(StrEnum):
    START = 'START'
    SHUTDOWN = 'SHUTDOWN'


_TRANSITIONS = {
    SupervisorState.CREATED: {SupervisorState.STARTING, SupervisorState.STOPPING},
    SupervisorState.STARTING: {SupervisorState.RUNNING, SupervisorState.DEGRADED, SupervisorState.FAILED},
    SupervisorState.RUNNING: {SupervisorState.STOPPING},
    SupervisorState.DEGRADED: {SupervisorState.STOPPING},
    SupervisorState.STOPPING: {SupervisorState.STOPPED, SupervisorState.FAILED},
    SupervisorState.STOPPED: set(),
    SupervisorState.FAILED: set(),
}


class SupervisorLifecycleError(RuntimeError):
    """A request overlaps an operation or is invalid in this lifecycle."""


class SupervisorOperationError(RuntimeError):
    """An operational failure reduced to a bounded category."""

    def __init__(self, category: RuntimeErrorCategory):
        self.category = category
        super().__init__(f'Engine supervisor operation failed ({category.value}).')


@dataclass(frozen=True, slots=True)
class SupervisorEvent:
    """Process-local event with only a UTC timestamp, state and category."""

    kind: str
    timestamp: datetime
    state: SupervisorState
    error: RuntimeErrorCategory | None


@dataclass(frozen=True, slots=True)
class SupervisorJournalHealth:
    '''Last confirmed persistence, independent of lifecycle and recovery status.'''
    run_id: 'UUID'
    durable_through: int = 0
    failed_sequence: int | None = None
    failure: 'JournalErrorCode | None' = None


@dataclass(frozen=True, slots=True)
class SupervisorHealth:
    """Last observed runtime facts. Reading this never polls MT5 or SQLite."""

    state: SupervisorState
    runtime_state: RuntimeState | None
    connection: ConnectionStatus
    last_successful_read_at: datetime | None
    last_read_attempt_at: datetime | None
    last_error: RuntimeErrorCategory | None
    recovery: RecoveryStatus
    reconciliation: ReconciliationState
    checkpoint: CheckpointStatus
    checkpoint_completed_through: datetime | None
    checkpoint_advanced: bool | None
    shutdown: ShutdownStatus
    last_successful_operation: SupervisorOperation | None
    last_successful_operation_at: datetime | None
    journal: SupervisorJournalHealth | None = None


class EngineSupervisor:
    """Own one runtime. The start caller executes all explicitly enabled work."""

    def __init__(self, config: EngineConfig | None = None, *, session_factory: SessionFactory | None = None,
                 repository_factory=None, recovery_clock=None, journal: 'OperationalJournal | None' = None):
        if config is not None and not isinstance(config, EngineConfig):
            raise TypeError('config must be an EngineConfig')
        self._config = EngineConfig() if config is None else config
        self._session_factory = session_factory
        self._repository_factory = repository_factory
        self._recovery_clock = recovery_clock
        self._lock = Lock()
        self._terminated = Event()
        self._runtime: EngineRuntime | None = None
        self._owner_thread: int | None = None
        self._state = SupervisorState.CREATED
        self._shutdown = ShutdownStatus.NOT_ATTEMPTED
        self._error: RuntimeErrorCategory | None = None
        self._last_operation: SupervisorOperation | None = None
        self._last_operation_at: datetime | None = None
        self._recovery = (RecoveryStatus.REQUESTED if self._config.recovery_enabled
                          else RecoveryStatus.NOT_REQUESTED)
        self._events: list[SupervisorEvent] = []
        self._journal = journal
        self._journal_interruption: BaseException | None = None
        self._journal_health: SupervisorJournalHealth | None = None
        if journal is not None:
            from uuid import uuid4

            from .journal import OperationalJournal

            if not isinstance(journal, OperationalJournal):
                raise TypeError('journal must be an OperationalJournal')
            self._journal_health = SupervisorJournalHealth(uuid4())
        self._record_event('SUPERVISOR_CREATED')
        self._check_journal_interruption()

    def _record_event(self, kind: str) -> None:
        event = SupervisorEvent(kind, datetime.now(timezone.utc), self._state, self._error)
        self._events.append(event)
        health = self._journal_health
        if health is None or health.failed_sequence is not None:
            return

        from .journal import JournalError, JournalErrorCode

        sequence = len(self._events)
        try:
            self._journal.append(run_id=health.run_id, sequence=sequence, event=event)
        except BaseException as error:
            # Journal failures must not strand STOPPING or mask actual SDK cleanup.
            if isinstance(error, JournalError) and isinstance(error.code, JournalErrorCode):
                failure = error.code
            else:
                failure = JournalErrorCode.STORAGE if isinstance(error, Exception) else JournalErrorCode.INTERRUPTED
            self._journal_health = replace(health, failed_sequence=sequence, failure=failure)
            if not isinstance(error, Exception):
                self._journal_interruption = error
        else:
            self._journal_health = replace(health, durable_through=sequence)

    def _check_journal_interruption(self) -> None:
        error, self._journal_interruption = self._journal_interruption, None
        if error is not None:
            _raise_sanitized(error, RuntimeErrorCategory.CANCELLED)

    def _transition(self, state: SupervisorState) -> None:
        # All transitions after construction are serialized by _lock.
        if state not in _TRANSITIONS[self._state]:
            raise SupervisorLifecycleError('Illegal engine supervisor state transition.')
        self._state = state
        self._record_event(f'ENGINE_{state.value}')

    def _succeeded(self, operation: SupervisorOperation) -> None:
        self._last_operation = operation
        self._last_operation_at = datetime.now(timezone.utc)

    def _terminate(self, state: SupervisorState) -> None:
        self._transition(state)
        self._owner_thread = None
        self._terminated.set()

    def events(self) -> tuple[SupervisorEvent, ...]:
        """Return the bounded lifetime event sequence in transition order."""
        with self._lock:
            return tuple(self._events)

    def health_snapshot(self) -> SupervisorHealth:
        with self._lock:
            health = self._runtime.health_snapshot() if self._runtime is not None else None
            connection = ConnectionStatus.NOT_ATTEMPTED
            if health is not None and self._runtime.read_only_session is not None:
                if health.connected is None:
                    connection = ConnectionStatus.UNKNOWN
                elif health.connected:
                    connection = ConnectionStatus.CONNECTED
                elif health.state is not RuntimeState.CREATED:
                    connection = ConnectionStatus.DISCONNECTED

            checkpoint = CheckpointStatus.NOT_ATTEMPTED
            if self._config.recovery_enabled and health is not None and health.state is not RuntimeState.CREATED:
                if not health.checkpoint_known:
                    checkpoint = CheckpointStatus.UNKNOWN
                elif health.checkpoint_completed_through is None:
                    checkpoint = CheckpointStatus.ABSENT
                else:
                    checkpoint = CheckpointStatus.PRESENT

            shutdown = self._shutdown
            if health is not None and health.state is RuntimeState.STOPPING:
                shutdown = ShutdownStatus.IN_PROGRESS
            return SupervisorHealth(
                state=self._state,
                runtime_state=health.state if health is not None else None,
                connection=connection,
                last_successful_read_at=health.last_successful_read_at if health is not None else None,
                last_read_attempt_at=health.last_read_attempt_at if health is not None else None,
                last_error=self._error,
                recovery=self._recovery,
                reconciliation=health.reconciliation if health is not None else ReconciliationState.NOT_ATTEMPTED,
                checkpoint=checkpoint,
                checkpoint_completed_through=health.checkpoint_completed_through if health is not None else None,
                checkpoint_advanced=health.checkpoint_advanced if health is not None else None,
                shutdown=shutdown,
                last_successful_operation=self._last_operation,
                last_successful_operation_at=self._last_operation_at,
                journal=self._journal_health,
            )

    def start(self) -> int:
        """Start synchronously. Call start_async on an existing event loop."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise SupervisorLifecycleError('Use start_async from a running event loop.')
        return asyncio.run(self.start_async())

    async def start_async(self) -> int:
        """Compose and start exactly once, awaiting any explicitly enabled recovery."""
        with self._lock:
            self._transition(SupervisorState.STARTING)
            self._owner_thread = get_ident()

        runtime = None
        try:
            self._check_journal_interruption()
            runtime = compose_runtime(self._config, session_factory=self._session_factory,
                                      repository_factory=self._repository_factory, recovery_clock=self._recovery_clock)
            with self._lock:
                self._runtime = runtime
            status = await runtime.run_async()
            # A synchronous native open may have delayed an asyncio cancellation.
            await asyncio.sleep(0)
            with self._lock:
                self._recovery = runtime.recovery_status
                if status == 0:
                    self._transition(SupervisorState.RUNNING)
                else:
                    self._error = _recovery_error(runtime)
                    self._transition(SupervisorState.DEGRADED)
                if self._journal_interruption is not None:
                    # Reserve cleanup before another thread can request shutdown.
                    self._begin_shutdown()
                    self._check_journal_interruption()
                if status == 0:
                    self._succeeded(SupervisorOperation.START)
                self._owner_thread = None
                stop_requested = self._shutdown is ShutdownStatus.REQUESTED
                if stop_requested:
                    self._begin_shutdown()
        except BaseException as error:
            self._fail_start(runtime, error)

        if stop_requested:
            self._stop()
        return status

    def _fail_start(self, runtime: EngineRuntime | None, error: BaseException) -> NoReturn:
        fallback = RuntimeErrorCategory.STARTUP
        confirmed = None
        if runtime is not None:
            fallback = runtime.health_snapshot().last_error or fallback
            try:
                runtime.shutdown()
            except BaseException:
                # The primary interruption/failure remains authoritative.
                pass
            confirmed = runtime.health_snapshot().shutdown_confirmed
        category = _error_category(error, fallback)
        with self._lock:
            self._error = category
            if runtime is not None:
                self._recovery = runtime.recovery_status
            if self._state in (SupervisorState.RUNNING, SupervisorState.DEGRADED):
                self._begin_shutdown()
            self._shutdown = _shutdown_status(confirmed)
            self._terminate(SupervisorState.FAILED)
        _raise_sanitized(error, category)

    def request_shutdown(self) -> None:
        """Queue shutdown during startup/recovery, or perform it if idle."""
        with self._lock:
            if self._state is SupervisorState.STARTING:
                self._shutdown = ShutdownStatus.REQUESTED
                return
            if self._state in (SupervisorState.STOPPING, SupervisorState.STOPPED, SupervisorState.FAILED):
                return
            self._begin_shutdown()
        self._stop()

    def _begin_shutdown(self) -> None:
        self._transition(SupervisorState.STOPPING)
        self._shutdown = ShutdownStatus.IN_PROGRESS
        self._owner_thread = get_ident()

    def _stop(self) -> None:
        runtime = self._runtime
        try:
            if runtime is not None:
                runtime.shutdown()
        except BaseException as error:
            category = _error_category(error, RuntimeErrorCategory.SHUTDOWN)
            with self._lock:
                self._error = category
                self._shutdown = ShutdownStatus.UNCONFIRMED
                self._terminate(SupervisorState.FAILED)
            _raise_sanitized(error, category)

        confirmed = True if runtime is None else runtime.health_snapshot().shutdown_confirmed
        with self._lock:
            self._shutdown = _shutdown_status(confirmed)
            if confirmed is True:
                self._succeeded(SupervisorOperation.SHUTDOWN)
                self._terminate(SupervisorState.STOPPED)
                return
            self._error = RuntimeErrorCategory.SHUTDOWN
            self._terminate(SupervisorState.FAILED)
        raise SupervisorOperationError(RuntimeErrorCategory.SHUTDOWN)

    def wait_for_shutdown(self, timeout: float | None = None) -> SupervisorHealth | None:
        """Return terminal health, or None on timeout. Call from another thread while busy."""
        with self._lock:
            if timeout != 0 and self._owner_thread == get_ident():
                raise SupervisorLifecycleError('The active operation cannot wait for its own shutdown.')
        return self.health_snapshot() if self._terminated.wait(timeout) else None


def _shutdown_status(confirmed: bool | None) -> ShutdownStatus:
    if confirmed is None:
        return ShutdownStatus.UNKNOWN
    return ShutdownStatus.CONFIRMED if confirmed else ShutdownStatus.UNCONFIRMED


def _error_category(error: BaseException, fallback: RuntimeErrorCategory) -> RuntimeErrorCategory:
    if isinstance(error, (asyncio.CancelledError, KeyboardInterrupt)):
        return RuntimeErrorCategory.CANCELLED
    if isinstance(error, ReadOnlySessionError) and isinstance(error.category, RuntimeErrorCategory):
        return error.category
    # A SQLite failure already loaded the module. Offline startup keeps it lazy.
    sqlite_error = getattr(sys.modules.get('sqlite3'), 'Error', ())
    if isinstance(error, sqlite_error):
        return RuntimeErrorCategory.STORAGE
    return fallback


def _recovery_error(runtime: EngineRuntime) -> RuntimeErrorCategory:
    result = runtime.recovery_result
    if result is not None and any(error.stage == 'STORAGE' for error in result.ingestion_report.errors):
        return RuntimeErrorCategory.STORAGE
    session = runtime.read_only_session
    if isinstance(session, MT5ReadOnlySession) and session.last_read_error is not None:
        return session.last_read_error
    return RuntimeErrorCategory.RECOVERY


def _raise_sanitized(error: BaseException, category: RuntimeErrorCategory) -> NoReturn:
    if isinstance(error, asyncio.CancelledError):
        raise asyncio.CancelledError() from None
    if isinstance(error, KeyboardInterrupt):
        raise KeyboardInterrupt() from None
    raise SupervisorOperationError(category) from None
