"""Engine-only dry-run capability boundary; no live transport execution branch."""

from collections.abc import Mapping
import asyncio
from dataclasses import dataclass, field
from typing import NoReturn, Protocol

from .safety import StartupSafetyDecision
from .mt5_readonly import ReadOnlySession
from .recovery import OneShotRecovery, RecoveryStatus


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

    def __post_init__(self) -> None:
        if not isinstance(self.policy, BrokerWritePolicy) or not isinstance(self.broker_writes, BrokerWriteBarrier):
            raise TypeError('runtime requires execution policy and broker-write barrier')
        if self.broker_writes.policy != self.policy:
            raise ValueError('runtime policy must match its broker-write barrier')

    def run(self) -> int:
        """Run offline, open read-only session, or execute one opted-in recovery.

        Offline runs remain resource-free. The caller owns shutdown after a
        successful run; errors/cancellation release the owned resources here.
        """
        BrokerWritePolicy.__post_init__(self.policy)
        if self._recovery is not None:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                return asyncio.run(self.run_async())
            self.shutdown()
            raise RuntimeError('recovery in a running event loop requires await runtime.run_async()')
        if self.read_only_session is not None:
            try:
                self.read_only_session.open()
            except BaseException:
                self.shutdown()
                raise
        return 0

    async def run_async(self) -> int:
        """Await one recovery on the caller's loop, without a worker or scheduler."""
        if self._recovery is None:
            return self.run()
        try:
            BrokerWritePolicy.__post_init__(self.policy)
            return await self._recovery.execute(self.read_only_session)
        except BaseException:
            self.shutdown()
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

    def shutdown(self) -> None:
        """Release the session; its shutdown is idempotent. Logger ownership is unchanged."""
        try:
            if self._recovery is not None:
                self._recovery.close()
        finally:
            if self.read_only_session is not None:
                self.read_only_session.shutdown()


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
