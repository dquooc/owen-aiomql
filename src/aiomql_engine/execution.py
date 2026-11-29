"""Engine-only dry-run capability boundary; no live transport execution branch."""

from collections.abc import Mapping
import asyncio
from dataclasses import dataclass, field, replace
from datetime import datetime
from threading import Lock
from typing import NoReturn, Protocol

from .safety import StartupSafetyDecision
from .mt5_readonly import MT5ReadOnlySession, ReadOnlySession
from .recovery import OneShotRecovery, RecoveryStatus
from .runtime_status import (ReconciliationState, RuntimeErrorCategory, RuntimeHealth,
                             RuntimeLifecycleError, RuntimeState)


class BrokerWriteDeniedError(PermissionError):
    """The engine denied mutation before touching an adapter or request."""


class BrokerRequestWriter(Protocol):
    """Future request transport seam, not an SDK or a new trading API."""

    async def submit(self, request: Mapping[str, object]) -> object: ...


@dataclass(frozen=True, slots=True)
class BrokerWritePolicy:
    dry_run: bool = True
    read_only: bool = True

    def __post_init__(self) -> None:
        if type(self.dry_run) is not bool or type(self.read_only) is not bool:
            raise TypeError('execution policy flags must be bool')
        if not self.dry_run or not self.read_only:
            raise ValueError('only dry-run/read-only engine execution is implemented')

    @property
    def local_computation(self) -> bool:
        return True

    @property
    def broker_writes(self) -> bool:
        return False


@dataclass(frozen=True, slots=True)
class BrokerWriteBarrier:
    """Single request seam covering all engine broker mutations.

    An optional opaque writer can be bound for future composition/tests, but A9
    deliberately contains NO call to it, even for a malformed/future policy.
    Startup binds none. Direct legacy library calls outside this engine seam are
    outside its scope; this is an application boundary, not a Python sandbox.
    """

    policy: BrokerWritePolicy
    _writer: BrokerRequestWriter | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.policy, BrokerWritePolicy):
            raise TypeError('policy must be a BrokerWritePolicy')

    async def submit(self, request: Mapping[str, object]) -> NoReturn:
        """Deny before inspecting request/adapter; never fabricate a broker result."""
        raise BrokerWriteDeniedError('broker mutation is disabled in the engine runtime')


@dataclass(frozen=True, slots=True)
class EngineRuntime:
    """Own optional read session and one-shot recovery; no background work."""

    policy: BrokerWritePolicy
    broker_writes: BrokerWriteBarrier
    read_only_session: ReadOnlySession | None = field(default=None, repr=False, compare=False)
    _recovery: OneShotRecovery | None = field(default=None, repr=False, compare=False)
    _lock: Lock = field(default_factory=Lock, init=False, repr=False, compare=False)
    _health: RuntimeHealth = field(default_factory=RuntimeHealth, init=False, repr=False, compare=False)
    _operating: bool = field(default=False, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.policy, BrokerWritePolicy) or not isinstance(self.broker_writes, BrokerWriteBarrier):
            raise TypeError('runtime requires execution policy and broker-write barrier')
        if self.broker_writes.policy != self.policy:
            raise ValueError('runtime policy must match its broker-write barrier')

    def _update_health(self, **changes) -> None:
        object.__setattr__(self, '_health', replace(self._health, **changes))

    def _begin(self) -> None:
        with self._lock:
            if self._health.state is not RuntimeState.CREATED:
                raise RuntimeLifecycleError('runtime must be created and idle before run')
            self._update_health(state=RuntimeState.STARTING,
                                connected=None if self.read_only_session is not None else False)
            object.__setattr__(self, '_operating', True)

    def _open(self) -> None:
        BrokerWritePolicy.__post_init__(self.policy)
        if self.read_only_session is not None:
            self.read_only_session.open()
        with self._lock:
            self._update_health(state=RuntimeState.RUNNING, connected=self.read_only_session is not None)

    def _record_read(self, *, started_at: datetime | None = None,
                     completed_at: datetime | None = None) -> None:
        with self._lock:
            if started_at is not None:
                self._update_health(last_read_attempt_at=started_at)
            else:
                self._update_health(last_successful_read_at=completed_at)

    def _finish(self, status: int) -> int:
        with self._lock:
            result = self.recovery_result
            reconciliation = result.reconciliation_result if result is not None else None
            checkpoint = result.checkpoint_after if result is not None else None
            self._update_health(
                state=RuntimeState.DEGRADED if status else RuntimeState.RUNNING,
                last_error=RuntimeErrorCategory.RECOVERY if status else None,
                reconciliation=(ReconciliationState.NOT_ATTEMPTED if reconciliation is None
                                else ReconciliationState(reconciliation.status.value)),
                checkpoint_known=result is not None,
                checkpoint_completed_through=None if checkpoint is None else checkpoint.completed_through,
                checkpoint_advanced=None if result is None else result.checkpoint_before != checkpoint,
            )
            object.__setattr__(self, '_operating', False)
        return status

    def run(self) -> int:
        """Execute the runtime once. The caller shuts it down after return."""
        if self._recovery is not None:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                return asyncio.run(self.run_async())
            self._begin()
            error = RuntimeLifecycleError('recovery in a running event loop requires await runtime.run_async()')
            self._stop(error)
            raise error
        self._begin()
        try:
            self._open()
            return self._finish(0)
        except BaseException as error:
            self._stop(error)
            raise

    async def run_async(self) -> int:
        """Await one recovery on the caller's loop, without a worker or scheduler."""
        if self._recovery is None:
            return self.run()
        self._begin()
        try:
            self._open()
            status = await self._recovery.execute(self.read_only_session, record_read=self._record_read)
            return self._finish(status)
        except BaseException as error:
            self._recovery.status = RecoveryStatus.FAILED
            self._stop(error)
            raise

    @property
    def recovery_status(self) -> RecoveryStatus:
        return RecoveryStatus.NOT_REQUESTED if self._recovery is None else self._recovery.status

    @property
    def recovery_result(self):
        return None if self._recovery is None else self._recovery.result

    @property
    def recovery_assurance(self):
        return None if self._recovery is None else self._recovery.assurance

    def health_snapshot(self) -> RuntimeHealth:
        """Return the current status without polling the session or reading the ledger."""
        with self._lock:
            health = self._health
            session = self.read_only_session
            if health.state in (RuntimeState.RUNNING, RuntimeState.DEGRADED) and isinstance(session, MT5ReadOnlySession):
                connected = None if session.shutdown_confirmed is False else session.connected
                return replace(health, connected=connected)
            return health

    def shutdown(self) -> None:
        """Release owned resources once. An active operation must unwind first."""
        self._stop()

    def _stop(self, error: BaseException | None = None) -> None:
        with self._lock:
            state = self._health.state
            if state in (RuntimeState.STOPPING, RuntimeState.STOPPED, RuntimeState.FAILED):
                return
            if self._operating and error is None:
                raise RuntimeLifecycleError('cannot shut down while a runtime operation is active')
            category = self._health.last_error
            reconciliation = self._health.reconciliation
            if error is not None:
                if isinstance(error, (asyncio.CancelledError, KeyboardInterrupt)):
                    category = RuntimeErrorCategory.CANCELLED
                else:
                    category = (RuntimeErrorCategory.STARTUP if state is RuntimeState.STARTING
                                else RuntimeErrorCategory.RECOVERY)
                if self.recovery_assurance is not None:
                    reconciliation = ReconciliationState.UNKNOWN
            self._update_health(state=RuntimeState.STOPPING, connected=None, last_error=category,
                                reconciliation=reconciliation)
        cleanup_failed = False
        session_closed = self.read_only_session is None
        try:
            try:
                if self._recovery is not None:
                    self._recovery.close()
            finally:
                if self.read_only_session is not None:
                    self.read_only_session.shutdown()
                    session_closed = (not isinstance(self.read_only_session, MT5ReadOnlySession)
                                      or self.read_only_session.shutdown_confirmed is True)
        except BaseException:
            cleanup_failed = True
            if error is None:
                category = RuntimeErrorCategory.SHUTDOWN
                raise
            error.add_note('Engine resource cleanup also failed; details withheld.')
        finally:
            with self._lock:
                confirmed = session_closed and not cleanup_failed
                if error is None and not confirmed:
                    category = RuntimeErrorCategory.SHUTDOWN
                state = RuntimeState.STOPPED if error is None and confirmed else RuntimeState.FAILED
                self._update_health(state=state, last_error=category, connected=False if session_closed else None,
                                    shutdown_confirmed=confirmed)
                object.__setattr__(self, '_operating', False)


def build_runtime(decision: StartupSafetyDecision, *, read_only_session: ReadOnlySession | None = None,
                  recovery: OneShotRecovery | None = None) -> EngineRuntime:
    """Bind approved dependencies without starting session or recovery work."""
    if not isinstance(decision, StartupSafetyDecision):
        raise TypeError('decision must be a StartupSafetyDecision')
    StartupSafetyDecision.__post_init__(decision)
    if read_only_session is not None and not decision.read_only_mt5:
        raise ValueError('startup safety prohibits an MT5 session')
    if (recovery is not None) != decision.recovery_execution or recovery is not None and read_only_session is None:
        raise ValueError('recovery wiring must match the startup decision and read session')
    policy = BrokerWritePolicy(dry_run=decision.dry_run, read_only=decision.read_only)
    return EngineRuntime(policy, BrokerWriteBarrier(policy), read_only_session, recovery)
