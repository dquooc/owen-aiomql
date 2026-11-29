"""Read-only operational journal diagnostics, separate from engine startup."""

import argparse
import json
import os
from pathlib import Path
import sys
from stat import S_ISREG
from uuid import UUID

from .journal import JournalError, JournalErrorCode, OperationalJournal


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError('invalid diagnostic arguments')


def _parser():
    parser = _Parser(description='Inspect persisted operational evidence. Live engine health remains unknown.')
    commands = parser.add_subparsers(dest='command', required=True)
    status = commands.add_parser('status', help='Summarize persisted evidence and unknown live state')
    journal = commands.add_parser('journal', help='Inspect an existing operational journal')
    journal_commands = journal.add_subparsers(dest='journal_command', required=True)
    summary = journal_commands.add_parser('summary', help='Summarize persisted evidence')
    events = journal_commands.add_parser('events', help='Read a bounded page of persisted events')
    for command in (status, summary, events):
        command.add_argument('--journal', required=True, help='Explicit existing operational journal file')
        command.add_argument('--json', action='store_true', help='Emit stable JSON')
    events.add_argument('--limit', type=int, required=True, help='Maximum number of events, 1 through 500')
    events.add_argument('--after', type=int, default=None, help='Exclusive global event ID cursor, 0 or greater')
    events.add_argument('--run-id', default=None, help='UUID4 run identity filter')
    events.add_argument('--kind', default=None, help='Approved lifecycle event kind filter')
    return parser


def _utc(value):
    return value.isoformat(timespec='microseconds').removesuffix('+00:00') + 'Z'


def _summary(journal):
    summary = journal.summary()
    latest = summary.latest
    return {
        'schema_version': summary.schema_version,
        'capacity': summary.capacity,
        'total_events': summary.stored,
        'utilization': summary.stored / summary.capacity,
        'distinct_runs': summary.distinct_runs,
        'latest_run_id': None if latest is None else str(latest.run_id),
        'latest_event_timestamp': None if latest is None else _utc(latest.timestamp),
        'latest_known_lifecycle_state': None if latest is None else latest.supervisor_state.value,
        'incomplete_runs': summary.incomplete_runs,
        'failed_runs': summary.failed_runs,
        'live_state': None,
        'reconciliation': None,
        'checkpoint_approval': None,
        'durability_evidence': 'CONFIRMED_PERSISTED_EVENTS_ONLY',
    }


def _events(journal, args):
    run = None if args.run_id is None else UUID(args.run_id)
    if args.after is None:
        entries = journal.latest(limit=args.limit, kind=args.kind, run_id=run)
    else:
        entries = journal.after(args.after, limit=args.limit, kind=args.kind, run_id=run)
    return {
        'events': [{
            'event_id': entry.event_id,
            'run_id': str(entry.run_id),
            'sequence': entry.sequence,
            'timestamp_utc': _utc(entry.timestamp),
            'kind': entry.kind,
            'supervisor_state': entry.supervisor_state.value,
            'error_category': None if entry.error_category is None else entry.error_category.value,
            'schema_version': entry.schema_version,
        } for entry in entries],
        'order': 'event_id_desc' if args.after is None else 'event_id_asc',
        'next_cursor': entries[-1].event_id if args.after is not None and entries else None,
    }


def _human(data):
    if 'events' in data:
        lines = ['Persisted events ordered by ' + data['order']]
        for entry in data['events']:
            lines.append(f"{entry['event_id']} {entry['run_id']} {entry['sequence']} "
                         f"{entry['timestamp_utc']} {entry['kind']} "
                         f"error={entry['error_category'] or 'NONE'}")
        lines.append('Next cursor: ' + str(data['next_cursor']))
        return '\n'.join(lines)
    return '\n'.join((
        f"Journal schema: {data['schema_version']}",
        f"Persisted events: {data['total_events']} / {data['capacity']} ({data['utilization']:.1%})",
        f"Distinct runs: {data['distinct_runs']}",
        f"Latest run: {data['latest_run_id'] or 'UNKNOWN'}",
        f"Latest event UTC: {data['latest_event_timestamp'] or 'UNKNOWN'}",
        f"Latest persisted state: {data['latest_known_lifecycle_state'] or 'UNKNOWN'}",
        f"Potentially incomplete runs: {data['incomplete_runs']}",
        f"Failed runs: {data['failed_runs']}",
        'Live state: UNKNOWN',
        'Reconciliation: UNKNOWN',
        'Checkpoint approval: UNKNOWN',
        'Durability evidence: CONFIRMED_PERSISTED_EVENTS_ONLY',
    ))


def _selected_path(value):
    path = Path(value).absolute()
    resolved = path.resolve(strict=True)
    if path != resolved and os.name == 'nt':
        from ctypes import WinDLL, create_unicode_buffer
        from ctypes import wintypes

        expand = WinDLL('kernel32', use_last_error=True).GetLongPathNameW
        expand.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
        expand.restype = wintypes.DWORD
        buffer = create_unicode_buffer(32768)
        size = expand(str(path), buffer, len(buffer))
        if not 0 < size < len(buffer):
            raise JournalError(JournalErrorCode.UNAVAILABLE)
        # Expand only Windows short-name spelling; reparse redirection must
        # still differ from the resolved path and be rejected.
        path = Path(buffer.value)
    if path != resolved:
        raise JournalError(JournalErrorCode.UNAVAILABLE)
    return resolved


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    use_json = '--json' in args
    try:
        options = _parser().parse_args(args)
        path = _selected_path(options.journal)
        # Reject redirected parent directories as well as final-file aliases.
        info = path.stat()
        if not S_ISREG(info.st_mode) or info.st_nlink != 1 or path.resolve(strict=True) != path:
            raise JournalError(JournalErrorCode.UNAVAILABLE)
        # SQLite WAL readers can create shared-memory sidecars even in mode=ro.
        # Accepted journals use rollback mode; refuse WAL without opening SQLite.
        with path.open('rb') as stream:
            header = stream.read(20)
        if header.startswith(b'SQLite format 3\x00') and header[18:20] != b'\x01\x01':
            raise JournalError(JournalErrorCode.INCOMPATIBLE)
        journal = OperationalJournal(path, read_only=True)
        data = _events(journal, options) if getattr(options, 'journal_command', None) == 'events' else _summary(journal)
    except (ValueError, TypeError):
        error, code = 'INVALID_ARGUMENTS', 2
    except JournalError as failure:
        error, code = failure.code.value, 3
    except OSError:
        error, code = 'UNAVAILABLE', 3
    except Exception:
        error, code = 'DIAGNOSTIC_FAILED', 3
    else:
        print(json.dumps(data, sort_keys=True, allow_nan=False) if use_json else _human(data))
        return 0
    if use_json:
        print(json.dumps({'error': error}, sort_keys=True))
    else:
        print('Diagnostic error: ' + error, file=sys.stderr)
    return code


if __name__ == '__main__':
    raise SystemExit(main())
