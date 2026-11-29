# A36 operational diagnostics

Use the existing engine package's module interface to inspect an explicitly
selected journal. These commands construct no supervisor and execute no runtime
operation. Engine environment settings have no effect on diagnostics.

```powershell
$env:PYTHONPATH = 'src'
python -B -m aiomql_engine.diagnostics status --journal 'operations/events.sqlite3'
python -B -m aiomql_engine.diagnostics journal summary --journal 'operations/events.sqlite3' --json
python -B -m aiomql_engine.diagnostics journal events --journal 'operations/events.sqlite3' --limit 20 --json
python -B -m aiomql_engine.diagnostics journal events --journal 'operations/events.sqlite3' --limit 20 --after 0 --json
```

The default `python -m aiomql_engine` startup contract remains available.
Diagnostics are a separate module command. This project has no registered
`aiomql` console command.

## Select the journal explicitly

Every command requires `--journal PATH`. Select an existing operational
journal created by `OperationalJournal.create()`. Diagnostics do not create,
repair, migrate, rotate or change files. Missing files, unsupported schemas,
deal ledgers, symlink redirection and hardlink aliases are rejected.
SQLite connections use URI `mode=ro`, `query_only=ON`, and memory-only query
temporary storage. The read guard checks the journal header for every read,
including underlying summary and event APIs. It does not use `immutable=1`,
so SQLite locking and transaction snapshot behavior remain active.

Diagnostics support the accepted rollback-journal database format. WAL journals
are rejected before SQLite is opened because a WAL reader can create shared
memory sidecars. Converting database modes is an operator action outside this
CLI. On Windows, each guarded read holds handles on the file and its ancestor
directories through SQLite connection closure. Sharing flags deny file writes,
file replacement, and ancestor renaming during that interval. Reparse points
are rejected while the handles are acquired. An existing writable handle can
prevent inspection and returns a sanitized LOCKED error without retries.
Selection is per operation; a handle does not assert that a later query still
selects the same file as an earlier query.

Use operator-controlled local directories. The Windows guard is verified
against replacement and mode-switch attempts. Other platforms retain header
checks and SQLite read-only locking but have no Windows sharing guard. This
does not establish race-free identification on arbitrary filesystems or protect
against privileged filesystem changes.

## Read persisted evidence

`status` and `journal summary` produce the same snapshot. The summary reports
schema version, capacity, utilization, event count, distinct run count and
latest persisted event. It counts runs whose last stored state is `FAILED`
and potentially incomplete runs whose last stored state is neither `STOPPED`
nor `FAILED`.

A last persisted `RUNNING` event may survive a process exit or persistence
failure. It does not establish the current engine state. Missing final events
can represent an active run, interrupted process or stopped persistence.
The journal cannot distinguish these cases. A terminal persisted `FAILED`
event alone also cannot establish whether native cleanup was confirmed.

Live state, reconciliation and checkpoint approval are always unknown.
Journal events do not contain recovery approval or checkpoint evidence.
Summary aggregates use a single SQLite read snapshot over retained records.
They can inspect the whole journal up to its configured capacity, while
returning only a fixed-size summary. They do not materialize an unbounded list
of events.

Example JSON for an empty journal uses stable keys and explicit nulls.

```json
{
  "capacity": 100000,
  "checkpoint_approval": null,
  "distinct_runs": 0,
  "durability_evidence": "CONFIRMED_PERSISTED_EVENTS_ONLY",
  "failed_runs": 0,
  "incomplete_runs": 0,
  "latest_event_timestamp": null,
  "latest_known_lifecycle_state": null,
  "latest_run_id": null,
  "live_state": null,
  "reconciliation": null,
  "schema_version": 1,
  "total_events": 0,
  "utilization": 0.0
}
```

The schema version identifies the on-disk event representation. UTC timestamps
use ISO 8601 with six fractional digits and a trailing `Z`. Durability evidence
means a record was read from the committed journal snapshot. The CLI has no
access to a previous supervisor's first unconfirmed write, native resource
ownership, or current operational health.

## Retrieve bounded event pages

`journal events` requires `--limit` from 1 through 500. With no cursor, it
returns the latest events in descending event-ID order. Supply `--after ID`
to retrieve ascending pages using an exclusive global event-ID cursor.
Start with `--after 0` and pass the returned `next_cursor` to the next request.
An empty page has a null next cursor. Latest-mode output has a null next cursor,
so cursor-based traversal begins explicitly with `--after`.

Optional `--run-id UUID4` and `--kind ENGINE_FAILED` filters can be combined
with either mode. Cursors are file-scoped signed 64-bit nonnegative integers.
Run sequence numbers remain distinct from global event IDs. Queries use
parameter binding and deterministic order. Pagination can observe newly
committed events across separate requests.

Event JSON has `events`, `order` and `next_cursor` fields. Each event contains
`event_id`, `run_id`, `sequence`, `timestamp_utc`, `kind`,
`supervisor_state`, `error_category` and `schema_version`. Errors without a
category use JSON null. Human output includes the same persisted identifiers.

## Exit codes and privacy

| Exit code | Meaning |
| --- | --- |
| 0 | Inspection succeeded or help was displayed |
| 2 | Invalid command, missing argument, filter, cursor or limit |
| 3 | File access, database, schema, locking or inspection failure |

JSON failures emit only `{"error": "CATEGORY"}` to stdout. Categories include
`INVALID_ARGUMENTS`, `UNAVAILABLE`, `CORRUPT`, `INCOMPATIBLE`, `LOCKED`,
and `DIAGNOSTIC_FAILED`. Human failures use stderr. Errors do not echo argument
values, paths or raw exceptions.

Output includes operational UUIDs and lifecycle timestamps. It contains no
database paths, account identities, credentials, environment values or deal
contents. Operators should handle the operational evidence according to their
local access policy.
