# A41 operational monitoring

## Accepted input contracts

A26 SupervisorHealth is an immutable last-observed snapshot. Reading it does
not poll the session or ledger. Supervisor state can be STARTING while the
runtime is RUNNING during an explicitly requested one-shot recovery.
Connection, recovery, reconciliation and checkpoint evidence are separate.

A31 SupervisorJournalHealth records a run UUID, the last confirmed durable
sequence, and the first unconfirmed sequence with a bounded failure category.
A failed or ambiguous commit can exist in storage while remaining unconfirmed
in this snapshot. The monitor must preserve that uncertainty.

A31 JournalEntry records are immutable persisted observations with a schema
version, global event ID and per-run sequence. A bounded page can begin midway
through a run. Global IDs determine order even when UTC timestamps are equal
or a wall clock moves backwards.

A36 diagnostics aggregate persisted journal evidence and always leave live
state, reconciliation and checkpoint approval unknown. A38.1 supports verified
Windows short-name spelling while preserving the A37 file read guard.

## A41 scope

The monitor accepts explicit observations and an optional already-read journal
page. It performs no acquisition or persistence itself. The caller supplies
the UTC observation time. Classification must be deterministic for identical
inputs. Runtime lifecycle categories describe observed operation state and
provide no trading-readiness approval.


## API and explicit observation model

```python
from datetime import datetime, timezone
from aiomql_engine.monitoring import observe

# Values come from the caller's existing orchestration. The monitor does not
# construct a supervisor, read a journal, or read the clock.
report = observe(
    observed_at=datetime(2026, 11, 29, 0, 0, tzinfo=timezone.utc),
    snapshot=previously_observed_health,  # SupervisorHealth, or None
    journal_entries=previously_read_events,  # tuple[JournalEntry, ...], or ()
)
payload = report.to_dict()  # JSON-compatible dictionary, not persisted
```

Call `observe(observed_at=timestamp)` for an entirely unknown observation. No
CLI wiring, background worker, timer, polling, retry, acquisition callback,
automatic recovery or persistence is added. Calling the monitor does not create
or start an EngineSupervisor. It does not open files, connect to SQLite, access
ledgers, load the MT5 SDK, connect to a broker or advance a checkpoint. Journal
type validation uses only the already-loaded journal module that defined the
supplied evidence. It never imports that module during aggregation; missing
contract identity fails closed without filesystem access. Default observation leaves SQLite
and MetaTrader5 unloaded.

Reports and nested warnings are frozen, slotted dataclasses. Warnings are a
tuple. Each serialization returns fresh containers; changing a returned
JSON dictionary cannot modify the report. Unknown keyword arguments and
arbitrary metadata are not accepted.

## Schema 1

`MonitoringReport.to_dict()` always returns these stable keys. Enum values are
strings. Unavailable values are explicit JSON null. UTC timestamps use six
fractional digits and `Z`. Run IDs are random operational UUID4 values, with no
broker/account identity.

| Fields | Meaning |
| --- | --- |
| `schema_version`, `observed_at` | Monitoring version 1; caller's UTC observation time |
| `supervisor_state`, `runtime_state` | Supplied lifecycle observations, or null |
| `runtime_health` | UNKNOWN, IDLE, STARTING, ACTIVE, DEGRADED, STOPPING, STOPPED, FAILED |
| `connection`, `last_error`, `shutdown` | Existing bounded snapshot categories, or null |
| `journal` | ENABLED or DISABLED with a supplied snapshot; UNKNOWN without one |
| `journal_run_id` | Run associated with the snapshot's durability prefix, or null |
| `confirmed_durable_sequence` | Snapshot's last confirmed sequence; zero means none confirmed |
| `first_unconfirmed_sequence`, `journal_error` | First unconfirmed sequence and bounded persistence error, or null |
| `recovery`, `recovery_completed` | Explicit recovery enum; true only for COMPLETED, false for FAILED, otherwise null |
| `reconciliation`, `reconciliation_approved` | Explicit reconciliation enum; true only for APPROVED, false for REJECTED, otherwise null |
| `broker_account_verified` | Always null; these inputs cannot establish broker/account verification |
| `checkpoint`, `checkpoint_advanced` | Existing snapshot evidence, or null; never approval inferred from events |
| `historical_run_id`, `historical_state`, `historical_sequence`, `historical_event_id`, `historical_timestamp` | Last event in the supplied page, or null; it may concern a different run |
| `warnings` | Ordered list of objects with `code` and `severity`; at most 15 fixed rules |
| `severity` | Maximum warning severity; INFO when no warning rule applies |

Runtime CREATED maps to IDLE, RUNNING to ACTIVE and missing runtime state to
UNKNOWN. Other runtime states retain their names. ACTIVE describes the supplied
runtime lifecycle only; it does not approve health, readiness, trading or recovery.

## Warning rules

Rules run in the following fixed order. Severity is operational classification,
not a readiness gate.

| Code | Condition | Severity |
| --- | --- | --- |
| LIVE_STATUS_UNKNOWN | No supervisor snapshot supplied | INFO |
| SUPERVISOR_FAILED | Supervisor FAILED | CRITICAL |
| SUPERVISOR_DEGRADED | Supervisor DEGRADED | WARNING |
| RUNTIME_FAILED | Runtime FAILED | CRITICAL |
| RUNTIME_DEGRADED | Runtime DEGRADED | WARNING |
| JOURNAL_FAILURE | Snapshot reports a bounded journal failure | WARNING |
| DURABILITY_UNCERTAIN | Snapshot identifies a first unconfirmed sequence | WARNING |
| SHUTDOWN_UNCONFIRMED | Shutdown explicitly UNCONFIRMED | CRITICAL |
| RECONCILIATION_UNKNOWN | Reconciliation neither APPROVED nor REJECTED, or missing | INFO |
| RECONCILIATION_REJECTED | Explicit reconciliation REJECTED | WARNING |
| RECOVERY_FAILED | Explicit recovery FAILED | WARNING |
| OBSERVED_ERROR | Snapshot retains a bounded error category | WARNING |
| HISTORICAL_FAILURE | Any supplied event is FAILED; otherwise any supplied event retains an error | CRITICAL for FAILED; WARNING for error alone |
| SHUTDOWN_UNCERTAIN | Explicit shutdown UNKNOWN | WARNING |
| EVIDENCE_NEWER_THAN_SNAPSHOT | Same-run records extend beyond a non-failed snapshot's confirmed prefix | WARNING |

An INFO report can contain unknown reconciliation. RUNNING, ACTIVE, a confirmed
journal prefix and an absence of warnings do not establish trading readiness.
A persisted RUNNING event remains historical even with a recent timestamp.
HISTORICAL_FAILURE refers to supplied past evidence, possibly from another run;
it does not change the live state or establish a current failure. A later healthy
event does not erase an earlier supplied failure warning.
A caller-supplied snapshot also provides no independent freshness or process
liveness guarantee. The monitor does not measure age or select a current run.

## Validation and limitations

All input models and enum fields require their exact established types. Time
values must be exact datetime objects using `timezone.utc`, no later than the
caller-supplied observation time. Callers must account for wall-clock skew when
selecting that observation time. STOPPED requires explicitly CONFIRMED shutdown,
matching the Supervisor terminal-state contract. Unsupported monitoring/event schema versions,
raw strings in enum fields, arbitrary metadata and malformed types are rejected.
Invalid evidence raises a fixed, sanitized ValueError without echoing input.

Durability sequences are exact integers in SQLite's signed positive range,
with zero allowed only for the confirmed prefix. A failed sequence must be
exactly the confirmed prefix plus one, with a bounded failure category. A
missing failed sequence requires a missing failure category. The monitor never
promotes an ambiguous commit because a supplied historical record exists.
Explicit completed recovery or checkpoint advancement requires APPROVED
reconciliation plus an evidenced present checkpoint and timestamp.

Optional evidence is a tuple of at most 500 already-read events in increasing
global event ID order. Within each included run, sequences must be contiguous
and lifecycle transitions legal. A page may start midway through a run and
interleave independent runs; global IDs need not be consecutive. Use an
unfiltered page, because filtered pages can omit intermediate transitions.
Timestamps may move backwards between events. The last included event is
historical page evidence, not necessarily the latest record in the database.
The monitor cannot discover omitted pages or validate the database itself.

A42 additionally checks that each run's included state/sequence positions fit
at least one path through the existing single-use Supervisor lifecycle. This
checks compatibility only: it does not synthesize or confirm omitted records.
When a live journal run ID matches, its confirmed boundary must fit the snapshot
state and supplied records. Error categories at the same observed lifecycle
boundary must also agree. With no persistence failure, compatible later events
are retained as historical and explicitly warn that the snapshot is older; the
confirmed sequence remains unchanged. Contradictory same-run observations are
rejected. With a first persistence failure, only that first unconfirmed event may
exist as an ambiguous commit; later records for that same run are rejected.
Other run IDs are never used to validate or promote the live confirmation prefix.
Zero confirmed events without failure is compatible only with initial CREATED.

These are validated caller observations, not authenticated evidence. Report
objects should be obtained through `observe()`. No secret, path, account ID,
credential or raw exception field is accepted or serialized. The caller owns
acquisition, consent, trusted input provenance, display and persistence.

## Verification

Offline contract tests are in `tests/offline/test_operational_monitoring.py`.
They cover state/severity rules, disabled/enabled/unknown journaling, ambiguous
persistence, distinct run identities, page boundaries, clock reversal, invalid
inputs, immutable reports, JSON fields and privacy. Resource traps and isolated
subprocess audit/profile hooks verify no SQLite connection, file/network access,
SDK import, supervisor/ledger construction, clock read or background task during
aggregation. Existing supervisor, journal, diagnostics and lifecycle regression
remain separate checks of the unchanged acquisition and storage implementations.

For operator-only labels and bounded alerts over these existing reports, see the
[A46 readiness and alert policy](readiness_policy.md). Schema-v1 evidence cannot
produce READY; no assessment authorizes broker, recovery or checkpoint actions.
