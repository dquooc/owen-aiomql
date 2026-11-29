"""Engine-owned connection/read seam; importing this module never loads the SDK.

The async read methods structurally implement ledger.source.MetaTraderHistoryClient.
No aiomql root import is needed (that root eagerly imports legacy trading code).
Normalization, source evidence and reconciliation remain owned by the ledger.
"""

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from importlib import import_module
from logging import getLogger
from pathlib import Path
import sys
from threading import Lock, RLock
from typing import Any, Protocol

from .config import EngineConfig
from .runtime_status import RuntimeErrorCategory
from .safety import evaluate_startup_safety


class ReadOnlySessionError(RuntimeError):
    """Sanitized connection/read failure, without SDK exception text."""

    def __init__(self, message: str, *, category: RuntimeErrorCategory = RuntimeErrorCategory.READ):
        self.category = category
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class AccountInfo:
    login: int
    server: str


@dataclass(frozen=True, slots=True)
class TerminalInfo:
    connected: bool


class ReadOnlySession(Protocol):
    def open(self) -> None: ...
    def shutdown(self) -> None: ...
    async def account_info(self) -> AccountInfo: ...
    async def terminal_info(self) -> TerminalInfo: ...
    async def history_deals_get(self, *, date_from: datetime, date_to: datetime) -> Any: ...


SessionFactory = Callable[[EngineConfig], ReadOnlySession]

# The native package exposes one connection per process. A second engine
# session must never initialize or shut down the first session's connection.
# If native shutdown cannot be confirmed, leave this lock held for the lifetime
# of the process. There is no safe owner to hand an uncertain connection to.
_SDK_OWNER = Lock()
_LOG = getLogger('aiomql_engine.mt5')


def _terminal_path(pid: int) -> Path:
    from .windows_terminal import running_terminal_path
    return running_terminal_path(pid)


def _load_sdk() -> Any:
    return import_module('MetaTrader5')


@dataclass(frozen=True, slots=True, repr=False)
class _ReadCalls:
    initialize: Callable[..., Any]
    account_info: Callable[..., Any]
    terminal_info: Callable[..., Any]
    history_deals_get: Callable[..., Any]
    shutdown: Callable[..., Any]


def _field(value: Any, name: str) -> Any:
    return value.get(name) if isinstance(value, Mapping) else getattr(value, name, None)


class MT5ReadOnlySession:
    """One explicit terminal session, with no login/account-switch or writer API.

    Uses the already authenticated terminal. Each native call is synchronous;
    async read signatures adapt the existing source protocol without a worker,
    event-loop ownership, retry or scheduler. Native calls cannot be interrupted
    mid-call; cancellation is checked before reads. One lock serializes session
    operations, including both account guards and history. This is an application
    boundary, not a Python sandbox or proof against external A -> B -> A switches.
    """

    __slots__ = ('__config', '__loader', '__calls', '__attempted', '__opened', '__closed', '__lock',
                 '__terminal_path', '__owns_sdk', '__last_read_error')

    def __init__(self, config: EngineConfig, *, sdk_loader: Callable[[], Any] = _load_sdk):
        if not evaluate_startup_safety(config).read_only_mt5:
            raise ValueError('read-only MT5 connectivity must be explicitly enabled')
        config.validate_mt5_identity()
        self.__config = config
        self.__loader = sdk_loader
        self.__calls: _ReadCalls | None = None
        self.__owns_sdk = False
        self.__attempted = False
        self.__opened = False
        self.__closed = False
        self.__lock = RLock()
        self.__terminal_path: Path | None = None
        self.__last_read_error: RuntimeErrorCategory | None = None

    def _invoke(self, stage: str, call: Callable[..., Any], *args: Any,
                category: RuntimeErrorCategory = RuntimeErrorCategory.READ,
                preserve_category: bool = False, **kwargs: Any) -> Any:
        try:
            return call(*args, **kwargs)
        except Exception as error:
            if preserve_category and isinstance(error, ReadOnlySessionError):
                category = error.category
            raise ReadOnlySessionError(f'MT5 {stage} failed; SDK details withheld', category=category) from None

    def _cleanup_after_error(self, primary: BaseException) -> None:
        try:
            self.shutdown()
        except BaseException:
            primary.add_note('MT5 shutdown unconfirmed; this process cannot reopen MT5.')

    def open(self) -> None:
        with self.__lock:
            if self.__closed:
                raise ReadOnlySessionError('MT5 session is closed')
            if self.__opened:
                return
            try:
                pid = self.__config.mt5_terminal_pid
                if getattr(sys, 'frozen', False) and pid is None:
                    raise ReadOnlySessionError('packaged MT5 requires an explicitly selected terminal PID',
                                               category=RuntimeErrorCategory.TERMINAL_UNAVAILABLE)
                if pid is not None:
                    self.__terminal_path = self._invoke('terminal process selection', _terminal_path, pid,
                                                        category=RuntimeErrorCategory.TERMINAL_UNAVAILABLE)
                sdk = self._invoke('SDK loading', self.__loader, category=RuntimeErrorCategory.SDK_INITIALIZATION)
                _LOG.debug('MT5 SDK loaded')
                # Retain only named read/lifecycle callables, never the SDK facade.
                self.__calls = self._invoke('read API binding', lambda: _ReadCalls(
                    sdk.initialize, sdk.account_info, sdk.terminal_info,
                    sdk.history_deals_get, sdk.shutdown), category=RuntimeErrorCategory.SDK_INITIALIZATION)
                terminal_args = ()
                if pid is not None:
                    current_path = self._invoke('terminal process verification', _terminal_path, pid,
                                                category=RuntimeErrorCategory.TERMINAL_UNAVAILABLE)
                    if current_path != self.__terminal_path:
                        raise ReadOnlySessionError('selected terminal process changed before initialization',
                                                   category=RuntimeErrorCategory.TERMINAL_UNAVAILABLE)
                    terminal_args = (str(self.__terminal_path),)
                if not _SDK_OWNER.acquire(blocking=False):
                    raise ReadOnlySessionError('MT5 ownership is unavailable in this process',
                                               category=RuntimeErrorCategory.OWNERSHIP_UNAVAILABLE)
                self.__owns_sdk = True
                _LOG.debug('MT5 initialize requested')
                self.__attempted = True
                if self._invoke('initialize', self.__calls.initialize, *terminal_args,
                                category=RuntimeErrorCategory.SDK_INITIALIZATION,
                                timeout=self.__config.mt5_timeout_ms) is not True:
                    raise ReadOnlySessionError('MT5 initialization failed',
                                               category=RuntimeErrorCategory.SDK_INITIALIZATION)
                self._invoke('account verification', self._account, preserve_category=True,
                             category=RuntimeErrorCategory.ACCOUNT_UNVERIFIED)
                self._invoke('terminal verification', self._terminal, preserve_category=True,
                             category=RuntimeErrorCategory.TERMINAL_UNAVAILABLE)
                self.__opened = True
                _LOG.debug('MT5 startup account and terminal verified')
            except BaseException as error:
                self._cleanup_after_error(error)
                raise

    @property
    def connected(self) -> bool:
        """Last known session status, available while a synchronous call is running."""
        return self.__opened

    @property
    def shutdown_confirmed(self) -> bool | None:
        '''Whether closure was requested and this session released its SDK ownership.'''
        return not self.__owns_sdk if self.__closed else None

    @property
    def last_read_error(self) -> RuntimeErrorCategory | None:
        return self.__last_read_error

    def _account(self) -> AccountInfo:
        value = self._invoke('account read', self.__calls.account_info,
                             category=RuntimeErrorCategory.ACCOUNT_UNVERIFIED)
        login, server = _field(value, 'login'), _field(value, 'server')
        if (type(login) is not int or login != self.__config.mt5_expected_login
                or not isinstance(server, str) or server != self.__config.mt5_expected_server):
            raise ReadOnlySessionError('MT5 account identity mismatch or unavailable',
                                       category=RuntimeErrorCategory.ACCOUNT_UNVERIFIED)
        return AccountInfo(login=login, server=server)

    def _terminal(self) -> TerminalInfo:
        value = self._invoke('terminal read', self.__calls.terminal_info,
                             category=RuntimeErrorCategory.TERMINAL_UNAVAILABLE)
        if _field(value, 'connected') is not True:
            raise ReadOnlySessionError('MT5 terminal is not connected',
                                       category=RuntimeErrorCategory.TERMINAL_UNAVAILABLE)
        if self.__terminal_path is not None:
            folder = _field(value, 'path')
            if not isinstance(folder, str) or Path(folder).resolve() != self.__terminal_path.parent:
                raise ReadOnlySessionError('MT5 is connected to a different terminal installation',
                                           category=RuntimeErrorCategory.TERMINAL_UNAVAILABLE)
        return TerminalInfo(connected=True)

    async def _read(self, operation: Callable[[], Any]) -> Any:
        try:
            # A cancelled task must not enter a synchronous native read.
            await asyncio.sleep(0)
            with self.__lock:
                if not self.__opened or self.__closed:
                    raise ReadOnlySessionError('MT5 session is not open')
                return self._invoke('read', operation, preserve_category=True)
        except BaseException as error:
            if isinstance(error, ReadOnlySessionError):
                self.__last_read_error = error.category
            self._cleanup_after_error(error)
            raise

    async def account_info(self) -> AccountInfo:
        return await self._read(self._account)

    async def terminal_info(self) -> TerminalInfo:
        return await self._read(self._terminal)

    async def history_deals_get(self, *, date_from: datetime, date_to: datetime) -> Any:
        # Transport bounds only; source collection/record validation stays in
        # MetaTraderDealHistorySource / DealIngestor, without duplicating evidence.
        for value in (date_from, date_to):
            if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
                raise ValueError('history boundaries must be timezone-aware')
        start, end = date_from.astimezone(timezone.utc), date_to.astimezone(timezone.utc)
        if start > end or end - start > timedelta(days=self.__config.mt5_max_history_days):
            raise ValueError('history range is reversed or exceeds the configured limit')

        def fetch() -> Any:
            self._account()
            self._terminal()
            _LOG.debug('MT5 pre-fetch account and terminal verified')
            _LOG.debug('MT5 history fetch from_utc=%s to_utc=%s', start.isoformat(), end.isoformat())
            result = self._invoke('history read', self.__calls.history_deals_get, start, end)
            self._account()
            _LOG.debug('MT5 post-fetch account verified')
            if result is None:
                raise ReadOnlySessionError('MT5 history is unavailable')
            return result

        return await self._read(fetch)

    def shutdown(self) -> None:
        with self.__lock:
            if self.__closed:
                return
            self.__closed = True
            self.__opened = False
            calls, self.__calls = self.__calls, None
            self.__loader = None
            if not self.__owns_sdk:
                return
            if self.__attempted:
                try:
                    result = self._invoke('shutdown', calls.shutdown, category=RuntimeErrorCategory.SHUTDOWN)
                except KeyboardInterrupt:
                    raise KeyboardInterrupt() from None
                except asyncio.CancelledError:
                    raise asyncio.CancelledError() from None
                # The SDK documents None; the pinned Windows SDK also returns True.
                if result is not None and result is not True:
                    raise ReadOnlySessionError('MT5 shutdown returned an unconfirmed status',
                                               category=RuntimeErrorCategory.SHUTDOWN)
            _SDK_OWNER.release()
            self.__owns_sdk = False
            if self.__attempted:
                _LOG.debug('MT5 shutdown complete')
