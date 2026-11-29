"""Dedicated, append-only SQLite storage for Supervisor lifecycle evidence."""

from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
import os
import sqlite3
from stat import S_ISREG
from uuid import UUID

from .runtime_status import RuntimeErrorCategory
from .supervisor import SupervisorEvent, SupervisorState

SCHEMA_VERSION = 1
MAX_QUERY_LIMIT = 500
DEFAULT_CAPACITY = 100_000
MAX_CAPACITY = 1_000_000
_APPLICATION_ID = 0x41494F4A  # AIOJ
_BUSY_SECONDS = 0.2
_MAX_ID = 2**63 - 1

# V1's allowlist is fixed. A change to the stored vocabulary needs a schema version.
_STATES = ('CREATED', 'STARTING', 'RUNNING', 'DEGRADED', 'STOPPING', 'STOPPED', 'FAILED')
_KINDS = ('SUPERVISOR_CREATED', *('ENGINE_' + state for state in _STATES[1:]))
_ERRORS = ('STARTUP', 'RECOVERY', 'CANCELLED', 'SHUTDOWN', 'TERMINAL_UNAVAILABLE', 'ACCOUNT_UNVERIFIED',
           'SDK_INITIALIZATION', 'OWNERSHIP_UNAVAILABLE', 'READ', 'STORAGE')
_SCHEMA = {
    'journal_settings': f"""CREATE TABLE journal_settings (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    capacity INTEGER NOT NULL CHECK (capacity BETWEEN 1 AND {MAX_CAPACITY})
) STRICT""",
    'journal_events': f"""CREATE TABLE journal_events (
    event_id INTEGER PRIMARY KEY CHECK (event_id > 0),
    run_id TEXT NOT NULL CHECK (length(run_id) = 36),
    sequence INTEGER NOT NULL CHECK (sequence > 0),
    timestamp_utc TEXT NOT NULL CHECK (length(timestamp_utc) = 27 AND substr(timestamp_utc, 27) = 'Z'),
    kind TEXT NOT NULL CHECK (kind IN {_KINDS}),
    supervisor_state TEXT NOT NULL CHECK (supervisor_state IN {_STATES}),
    error_category TEXT CHECK (error_category IN {_ERRORS}),
    schema_version INTEGER NOT NULL CHECK (schema_version = {SCHEMA_VERSION}),
    CHECK (kind = CASE supervisor_state WHEN 'CREATED' THEN 'SUPERVISOR_CREATED' ELSE 'ENGINE_' || supervisor_state END),
    CHECK ((sequence = 1) = (supervisor_state = 'CREATED')),
    UNIQUE (run_id, sequence)
) STRICT""",
    'journal_kind_cursor': 'CREATE INDEX journal_kind_cursor ON journal_events(kind, event_id)',
    'journal_no_replacements': """CREATE TRIGGER journal_no_replacements BEFORE INSERT ON journal_events
WHEN EXISTS (SELECT 1 FROM journal_events WHERE event_id = NEW.event_id)
  OR EXISTS (SELECT 1 FROM journal_events WHERE run_id = NEW.run_id AND sequence = NEW.sequence)
BEGIN SELECT RAISE(ABORT, 'journal is append-only'); END""",
    'journal_no_updates': """CREATE TRIGGER journal_no_updates BEFORE UPDATE ON journal_events
BEGIN SELECT RAISE(ABORT, 'journal is append-only'); END""",
    'journal_no_deletes': """CREATE TRIGGER journal_no_deletes BEFORE DELETE ON journal_events
BEGIN SELECT RAISE(ABORT, 'journal is append-only'); END""",
}
_COLUMNS = 'event_id, run_id, sequence, timestamp_utc, kind, supervisor_state, error_category, schema_version'


class JournalErrorCode(StrEnum):
    UNAVAILABLE = 'UNAVAILABLE'
    READ_ONLY = 'READ_ONLY'
    LOCKED = 'LOCKED'
    CORRUPT = 'CORRUPT'
    INCOMPATIBLE = 'INCOMPATIBLE'
    CONFLICT = 'CONFLICT'
    CAPACITY = 'CAPACITY'
    STORAGE = 'STORAGE'
    INTERRUPTED = 'INTERRUPTED'


class JournalError(RuntimeError):
    """A failure category that does not expose raw SQLite messages or paths."""

    def __init__(self, code: JournalErrorCode):
        self.code = code
        super().__init__(f'Operational journal failed ({code.value}).')


@dataclass(frozen=True, slots=True)
class JournalEntry:
    event_id: int
    run_id: UUID
    sequence: int
    timestamp: datetime
    kind: str
    supervisor_state: SupervisorState
    error_category: RuntimeErrorCategory | None
    schema_version: int


@dataclass(frozen=True, slots=True)
class JournalRetention:
    capacity: int
    stored: int


@dataclass(frozen=True, slots=True)
class JournalSummary:
    schema_version: int
    capacity: int
    stored: int
    distinct_runs: int
    latest: JournalEntry | None
    incomplete_runs: int
    failed_runs: int


def _integer(value, minimum, maximum, name):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f'{name} must be an integer between {minimum} and {maximum}')
    return value


def _run(value):
    if type(value) is not UUID or value.version != 4:
        raise ValueError('run_id must be a UUID4')
    return str(value)


def _event_fields(run_id, sequence, event):
    run = _run(run_id)
    _integer(sequence, 1, _MAX_ID, 'sequence')
    if (type(event) is not SupervisorEvent or type(event.state) is not SupervisorState
            or type(event.kind) is not str or event.kind not in _KINDS
            or event.kind != _KINDS[_STATES.index(event.state.value)]
            or (sequence == 1) != (event.state is SupervisorState.CREATED)):
        raise ValueError('event must be an approved supervisor transition')
    if event.error is not None and (type(event.error) is not RuntimeErrorCategory or event.error.value not in _ERRORS):
        raise ValueError('event error must be a sanitized category')
    if type(event.timestamp) is not datetime or event.timestamp.tzinfo is not timezone.utc:
        raise ValueError('event timestamp must use UTC')
    timestamp = event.timestamp.isoformat(timespec='microseconds').removesuffix('+00:00') + 'Z'
    error = None if event.error is None else event.error.value
    return run, sequence, timestamp, event.kind, event.state.value, error, SCHEMA_VERSION


def _entry(row):
    identifier, run, sequence, timestamp, kind, state, error, version = row
    try:
        entry = JournalEntry(identifier, UUID(run), sequence, datetime.fromisoformat(timestamp),
                             kind, SupervisorState(state), None if error is None else RuntimeErrorCategory(error), version)
        fields = _event_fields(entry.run_id, sequence, SupervisorEvent(kind, entry.timestamp, entry.supervisor_state,
                                                                      entry.error_category))
        if row[1:] != fields or type(identifier) is not int or identifier < 1:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise JournalError(JournalErrorCode.CORRUPT) from None
    return entry


def _path(value):
    path = Path(value)
    if path.name in ('', '.', '..') or ':' in path.name:
        raise ValueError('journal requires a dedicated filesystem path')
    try:
        return path.parent.resolve(strict=True) / path.name
    except OSError:
        raise JournalError(JournalErrorCode.UNAVAILABLE) from None


def _verify_header(path, *, rollback_only=False):
    try:
        info = path.lstat()
        if (not S_ISREG(info.st_mode) or info.st_nlink != 1
                or path.resolve(strict=True) != path):
            raise JournalError(JournalErrorCode.UNAVAILABLE)
        with path.open('rb') as stream:
            header = stream.read(100)
    except OSError:
        raise JournalError(JournalErrorCode.UNAVAILABLE) from None
    if len(header) != 100 or not header.startswith(b'SQLite format 3\x00'):
        raise JournalError(JournalErrorCode.CORRUPT)
    if rollback_only and header[18:20] != b'\x01\x01':
        raise JournalError(JournalErrorCode.INCOMPATIBLE)
    if (int.from_bytes(header[68:72], 'big') != _APPLICATION_ID
            or int.from_bytes(header[60:64], 'big') != SCHEMA_VERSION):
        raise JournalError(JournalErrorCode.INCOMPATIBLE)


def _sqlite_error(error):
    code = getattr(error, 'sqlite_errorcode', 0) & 0xff
    if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        return JournalErrorCode.LOCKED
    if code in (sqlite3.SQLITE_READONLY, sqlite3.SQLITE_PERM):
        return JournalErrorCode.READ_ONLY
    if code in (sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CORRUPT):
        return JournalErrorCode.CORRUPT
    if code == sqlite3.SQLITE_CANTOPEN:
        return JournalErrorCode.UNAVAILABLE
    return JournalErrorCode.STORAGE


@contextmanager
def _read_guard(path):
    """Hold Windows input/ancestor handles until SQLite has closed its reader."""
    handles = []
    close = None
    try:
        if os.name == 'nt':
            from ctypes import WinDLL, Structure, byref, get_last_error, sizeof
            from ctypes import wintypes

            kernel = WinDLL('kernel32', use_last_error=True)
            create = kernel.CreateFileW
            create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                               wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
            create.restype = wintypes.HANDLE
            close = kernel.CloseHandle
            close.argtypes = (wintypes.HANDLE,)
            close.restype = wintypes.BOOL
            info = kernel.GetFileInformationByHandleEx
            info.argtypes = (wintypes.HANDLE, wintypes.INT, wintypes.LPVOID, wintypes.DWORD)
            info.restype = wintypes.BOOL

            class AttributeTag(Structure):
                _fields_ = [('attributes', wintypes.DWORD), ('tag', wintypes.DWORD)]

            # Pin root-to-leaf directory entries against rename/reparse replacement.
            for item in (*reversed(path.parents), path):
                directory = item != path
                access = 0x80 if directory else 0x80000000  # attributes / GENERIC_READ
                sharing = 0x3 if directory else 0x1  # final file denies write and delete
                handle = create(str(item), access, sharing, None, 3, 0x02200000, None)
                if handle == wintypes.HANDLE(-1).value:
                    code = JournalErrorCode.LOCKED if get_last_error() in (32, 33) else JournalErrorCode.UNAVAILABLE
                    raise JournalError(code)
                handles.append(handle)
                tag = AttributeTag()
                if not info(handle, 9, byref(tag), sizeof(tag)):
                    raise JournalError(JournalErrorCode.UNAVAILABLE)
                if tag.attributes & 0x400 or bool(tag.attributes & 0x10) != directory:
                    raise JournalError(JournalErrorCode.UNAVAILABLE)
        _verify_header(path, rollback_only=True)
        yield
    finally:
        for handle in reversed(handles):
            close(handle)


@contextmanager
def _connect(path, *, writable=False, guard=True):
    mode = 'rw' if writable else 'ro'
    try:
        with _read_guard(path) if not writable and guard else nullcontext():
            with closing(sqlite3.connect(f'{path.as_uri()}?mode={mode}', uri=True, timeout=_BUSY_SECONDS,
                                         isolation_level=None)) as db:
                db.execute('PRAGMA trusted_schema = OFF')
                if writable:
                    db.execute('PRAGMA synchronous = FULL')
                else:
                    db.execute('PRAGMA temp_store = MEMORY')
                    db.execute('PRAGMA query_only = ON')
                yield db
    except sqlite3.Error as error:
        raise JournalError(_sqlite_error(error)) from None


def _validate_schema(db):
    if (db.execute('PRAGMA application_id').fetchone() != (_APPLICATION_ID,)
            or db.execute('PRAGMA user_version').fetchone() != (SCHEMA_VERSION,)):
        raise JournalError(JournalErrorCode.INCOMPATIBLE)
    objects = dict(db.execute("SELECT name, sql FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*'"))
    if objects != _SCHEMA:
        raise JournalError(JournalErrorCode.INCOMPATIBLE)
    row = db.execute('SELECT capacity FROM journal_settings WHERE singleton = 1').fetchone()
    if row is None or type(row[0]) is not int or not 1 <= row[0] <= MAX_CAPACITY:
        raise JournalError(JournalErrorCode.CORRUPT)
    return row[0]


class OperationalJournal:
    """Explicit handle to a dedicated file. Each operation owns its connection."""

    def __init__(self, path: str | Path, *, read_only: bool = False):
        if type(read_only) is not bool:
            raise TypeError('read_only must be a bool')
        self._path = _path(path)
        self._read_only = read_only
        _verify_header(self._path)
        with _connect(self._path, guard=read_only) as db:
            _validate_schema(db)

    @classmethod
    def create(cls, path: str | Path, *, capacity: int = DEFAULT_CAPACITY):
        """Initialize a new file exclusively. An existing file is never reused."""
        _integer(capacity, 1, MAX_CAPACITY, 'capacity')
        target = _path(path)
        try:
            with target.open('xb'):
                pass
        except PermissionError:
            raise JournalError(JournalErrorCode.READ_ONLY) from None
        except OSError:
            raise JournalError(JournalErrorCode.UNAVAILABLE) from None
        with _connect(target, writable=True) as db:
            db.execute('BEGIN IMMEDIATE')
            if (db.execute('PRAGMA application_id').fetchone() != (0,)
                    or db.execute('PRAGMA user_version').fetchone() != (0,)
                    or db.execute('SELECT 1 FROM sqlite_schema LIMIT 1').fetchone() is not None):
                raise JournalError(JournalErrorCode.INCOMPATIBLE)
            db.execute(f'PRAGMA application_id = {_APPLICATION_ID}')
            db.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')
            for statement in _SCHEMA.values():
                db.execute(statement)
            db.execute('INSERT INTO journal_settings (singleton, capacity) VALUES (1, ?)', (capacity,))
            db.commit()
        return cls(target)

    def append(self, *, run_id: UUID, sequence: int, event: SupervisorEvent,
               event_id: int | None = None) -> JournalEntry:
        """Append once. Optional event_id asserts the identity of an exact replay."""
        fields = _event_fields(run_id, sequence, event)
        if event_id is not None:
            _integer(event_id, 1, _MAX_ID, 'event_id')
        if self._read_only:
            raise JournalError(JournalErrorCode.READ_ONLY)
        _verify_header(self._path)
        with _connect(self._path, writable=True) as db:
            # Verify before taking a write lock and again inside it.
            _validate_schema(db)
            db.execute('BEGIN IMMEDIATE')
            capacity = _validate_schema(db)
            row = db.execute(f'SELECT {_COLUMNS} FROM journal_events WHERE run_id = ? AND sequence = ?',
                             fields[:2]).fetchone()
            if row is not None:
                if row[1:] != fields or (event_id is not None and row[0] != event_id):
                    raise JournalError(JournalErrorCode.CONFLICT)
                return _entry(row)
            last, = db.execute('SELECT COALESCE(MAX(sequence), 0) FROM journal_events WHERE run_id = ?',
                               fields[:1]).fetchone()
            if event_id is not None or sequence != last + 1:
                raise JournalError(JournalErrorCode.CONFLICT)
            stored, = db.execute('SELECT COUNT(*) FROM journal_events').fetchone()
            if stored >= capacity:
                raise JournalError(JournalErrorCode.CAPACITY)
            cursor = db.execute(
                """INSERT INTO journal_events (run_id, sequence, timestamp_utc, kind, supervisor_state,
                                               error_category, schema_version)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""", fields)
            entry = _entry((cursor.lastrowid, *fields))
            db.commit()
            return entry

    def for_run(self, run_id: UUID, *, limit: int, after_sequence: int = 0,
                kind: str | None = None) -> tuple[JournalEntry, ...]:
        sequence = _integer(after_sequence, 0, _MAX_ID, 'after_sequence')
        return self._read('run_id = ? AND sequence > ?', (_run(run_id), sequence), 'sequence', limit, kind)

    def latest(self, *, limit: int, kind: str | None = None,
               run_id: UUID | None = None) -> tuple[JournalEntry, ...]:
        return self._read('event_id > ?', (0,), 'event_id DESC', limit, kind, run_id)

    def after(self, event_id: int, *, limit: int, kind: str | None = None,
              run_id: UUID | None = None) -> tuple[JournalEntry, ...]:
        cursor = _integer(event_id, 0, _MAX_ID, 'event_id')
        return self._read('event_id > ?', (cursor,), 'event_id', limit, kind, run_id)

    def _read(self, where, args, order, limit, kind, run_id=None):
        _integer(limit, 1, MAX_QUERY_LIMIT, 'limit')
        if run_id is not None:
            where += ' AND run_id = ?'
            args = (*args, _run(run_id))
        if kind is not None:
            if type(kind) is not str or kind not in _KINDS:
                raise ValueError('unknown event kind')
            where += ' AND kind = ?'
            args = (*args, kind)
        _verify_header(self._path)
        with _connect(self._path) as db:
            db.execute('BEGIN')
            _validate_schema(db)
            return tuple(_entry(row) for row in db.execute(
                f'SELECT {_COLUMNS} FROM journal_events WHERE {where} ORDER BY {order} LIMIT ?', (*args, limit)))

    def retention(self) -> JournalRetention:
        """Report the immutable capacity and the current number of retained rows."""
        _verify_header(self._path)
        with _connect(self._path) as db:
            db.execute('BEGIN')
            capacity = _validate_schema(db)
            stored, = db.execute('SELECT COUNT(*) FROM journal_events').fetchone()
            return JournalRetention(capacity, stored)

    def summary(self) -> JournalSummary:
        """Aggregate persisted evidence in one read-only snapshot; no live status."""
        _verify_header(self._path)
        with _connect(self._path) as db:
            db.execute('BEGIN')
            capacity = _validate_schema(db)
            stored, runs = db.execute(
                'SELECT COUNT(*), COUNT(DISTINCT run_id) FROM journal_events').fetchone()
            latest = db.execute(
                f'SELECT {_COLUMNS} FROM journal_events ORDER BY event_id DESC LIMIT 1').fetchone()
            incomplete, failed = db.execute("""
                SELECT COALESCE(SUM(supervisor_state NOT IN ('STOPPED', 'FAILED')), 0),
                       COALESCE(SUM(supervisor_state = 'FAILED'), 0)
                FROM journal_events
                WHERE event_id IN (SELECT MAX(event_id) FROM journal_events GROUP BY run_id)
            """).fetchone()
            return JournalSummary(SCHEMA_VERSION, capacity, stored, runs,
                                  None if latest is None else _entry(latest), incomplete, failed)
