# A31 operational event journal

The supervisor can append its lifecycle events to a dedicated SQLite file.
An ordinary supervisor and the default CLI retain the A30 behavior. They run
offline by default, and construction without a journal opens no database.
The journal does no native initialization, polling, recovery, or trade work.

## Configuration and ownership

A caller explicitly owns the journal file and supplies a handle to the
supervisor. Use a dedicated local directory with permissions appropriate for
its operators. Create a new file once, then reopen that file for later runs.
The parent directory must already exist.

```python
from pathlib import Path

from aiomql_engine import EngineSupervisor
from aiomql_engine.journal import OperationalJournal

# First run, using a new file in an existing directory.
path = Path("operations") / "events.sqlite3"
journal = OperationalJournal.create(path, capacity=100_000)

# On later runs, use OperationalJournal(path) in place of create().
supervisor = EngineSupervisor(journal=journal)
try:
    supervisor.start()
finally:
    supervisor.request_shutdown()

health = supervisor.wait_for_shutdown(timeout=0)
journal_health = health.journal
print(journal_health.run_id, journal_health.durable_through)
if journal_health.failed_sequence is not None:
    print(journal_health.failed_sequence, journal_health.failure.value)
```

Each operation opens and closes its own connection. Supervisors can share an
explicit journal handle or open separate handles to the same file. A startup
path, environment variable, or CLI setting cannot opt in implicitly. The
application ID, schema version, and exact schema identify the dedicated file.
The open API refuses an unrelated or incompatible database. Create uses
exclusive creation and never reuses an existing path.

## Schema and ordering

Schema version 1 has a singleton settings row for capacity and a strict
`journal_events` table with these fields.

| Field | Contract |
| --- | --- |
| `event_id` | SQLite integer primary key and stable cursor scoped to the file |
| `run_id` | Random UUID4 assigned once per journal-enabled supervisor instance |
| `sequence` | Contiguous event number within the run, starting at 1 |
| `timestamp_utc` | ISO 8601 UTC timestamp with fixed microsecond precision |
| `kind` | Approved `SUPERVISOR_CREATED` or `ENGINE_*` lifecycle event |
| `supervisor_state` | Approved A26 state |
| `error_category` | Approved error category or SQL NULL |
| `schema_version` | Version of the event representation |

A unique constraint covers `(run_id, sequence)`. The journal accepts an
identical replay and returns the original entry and event ID. It rejects a
gap, different payload for the same sequence, or mismatched expected event
ID. The optional `append(event_id=...)` parameter asserts the existing ID
for a replay. SQLite assigns IDs for new rows.

An immediate transaction serializes writers and commits each event atomically
with `synchronous=FULL`. Commit order provides a deterministic cursor even
when timestamps are equal or the clock changes. Supervisor writes are
serialized with lifecycle transitions, including concurrent shutdown
requests. The process-local `events()` API remains unchanged.

There is no free-form payload column. Account identities, credentials, raw
SDK exceptions, paths, environment values, and deal contents are excluded.
Triggers reject ordinary SQL updates, deletions, and replacements. This is an
operational journal under the local file owner's trust, with no external
tamper-evidence or replication.

## Bounded queries and retention

Queries over a read-only handle work without a supervisor or native SDK. The
limit is mandatory and accepts 1 through 500. Optional `kind` filters accept
only known event kinds.

```python
reader = OperationalJournal(path, read_only=True)
run = reader.for_run(journal_health.run_id, after_sequence=0, limit=50)
newest = reader.latest(limit=10, kind="ENGINE_FAILED")
page = reader.after(0, limit=50)
next_page = reader.after(page[-1].event_id, limit=50) if page else ()
retention = reader.retention()
```

`for_run` reads ascending by run sequence, `after` reads ascending by event
ID, and `latest` reads descending by event ID. Cursors are exclusive. The
retention snapshot reports configured capacity and stored row count. Capacity
defaults to 100,000 events and can be set to 1 through 1,000,000 at creation.
At capacity, new writes fail and committed records remain available. There
is no automatic deletion or rotation. To rotate, explicitly create a new
journal for new supervisor instances and keep the old file for queries.
Cursors remain scoped to their original file.

## Failure handling and recovery

The first journal write failure stops persistence for that supervisor
instance. A keyboard interrupt or task cancellation during creation or start
propagates through the startup cleanup boundary. An interrupted STARTING write
prevents runtime composition and SDK initialization. An interruption while
persisting RUNNING or DEGRADED closes the runtime before propagating. During
shutdown or failure reporting, persistence interruptions remain visible in
journal health while cleanup completes and the original runtime error is
preserved. Health reports the last confirmed durable sequence, the first
unconfirmed sequence, and a bounded failure category. In-memory events,
runtime results, and SDK cleanup continue independently. Check the journal
health before treating a successful runtime operation as durable evidence.
The failed append receives no supervisor retry. SQLite waits up to 200 ms
for a lock, although filesystem I/O can take longer. A failed commit can
leave uncertainty about the attempted event. Query the original journal to
resolve that uncertainty.

The journal never deletes, migrates, or recreates an existing database on
failure. Preserve a corrupt or incompatible file and any SQLite sidecars
before inspecting it. Examine a copy or restore a known-good backup to a
separate path, then validate it with a read-only journal handle. Start new
runs with an explicitly created file if a compatible backup is unavailable.
Keep the damaged original as evidence. A new file has its own cursor space.

The journal covers lifecycle events only. Health snapshots remain last
observed, and synchronous writes can delay a transition. Durability has been
verified offline across process restarts on the local SQLite filesystem.

Use [operational diagnostics](operational_diagnostics.md) for read-only summary and bounded event inspection.
