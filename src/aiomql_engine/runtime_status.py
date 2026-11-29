"""Immutable status of the engine's explicit, read-only lifecycle."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class RuntimeState(StrEnum):
    CREATED = 'CREATED'
    STARTING = 'STARTING'
    RUNNING = 'RUNNING'
    DEGRADED = 'DEGRADED'
    STOPPING = 'STOPPING'
    STOPPED = 'STOPPED'
    FAILED = 'FAILED'


class RuntimeErrorCategory(StrEnum):
    STARTUP = 'STARTUP'
    RECOVERY = 'RECOVERY'
    CANCELLED = 'CANCELLED'
    SHUTDOWN = 'SHUTDOWN'
    TERMINAL_UNAVAILABLE = 'TERMINAL_UNAVAILABLE'
    ACCOUNT_UNVERIFIED = 'ACCOUNT_UNVERIFIED'
    SDK_INITIALIZATION = 'SDK_INITIALIZATION'
    OWNERSHIP_UNAVAILABLE = 'OWNERSHIP_UNAVAILABLE'
    READ = 'READ'
    STORAGE = 'STORAGE'


class ReconciliationState(StrEnum):
    NOT_ATTEMPTED = 'NOT_ATTEMPTED'
    UNKNOWN = 'UNKNOWN'
    APPROVED = 'APPROVED'
    INDETERMINATE = 'INDETERMINATE'
    REJECTED = 'REJECTED'


class RuntimeLifecycleError(RuntimeError):
    """A lifecycle request is invalid in the runtime's current state."""


@dataclass(frozen=True, slots=True)
class RuntimeHealth:
    """Last observed status. None connection and false checkpoint_known mean unknown."""

    state: RuntimeState = RuntimeState.CREATED
    connected: bool | None = False
    last_read_attempt_at: datetime | None = None
    last_successful_read_at: datetime | None = None
    last_error: RuntimeErrorCategory | None = None
    reconciliation: ReconciliationState = ReconciliationState.NOT_ATTEMPTED
    checkpoint_known: bool = False
    checkpoint_completed_through: datetime | None = None
    checkpoint_advanced: bool | None = None
    shutdown_confirmed: bool | None = None
