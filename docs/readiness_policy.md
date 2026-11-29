# A46 readiness and alert policy

## Existing evidence contracts

MonitoringReport schema v1 is a frozen, slotted observation returned by observe().
It separates supplied Supervisor/runtime lifecycle, connection, recovery,
reconciliation and checkpoint facts from the latest persisted historical event.
Journal mode, run UUID, confirmed prefix, first unconfirmed sequence and bounded
error category are separate. The first unconfirmed append can exist after an
ambiguous commit without becoming confirmed. A42 rejects contradictory run/state
boundaries and never fills missing events.

A report's fixed warnings can summarize earlier records omitted from its latest
historical fields. Historical FAILED can therefore remain CRITICAL even when
the latest supplied event belongs to a healthy-looking different run. Reports
contain no independently verified liveness/freshness assertion; broker/account
verification is always unknown. The report does not retain checkpoint timestamps
or the entire source journal page. The policy must not invent either.

## Local policy design

The additive API is evaluate_readiness(report, policy). ReadinessPolicy requires
an explicit UTC evaluated_at and a positive max_observation_age. An optional
nonnegative future_tolerance cannot exceed that age threshold. No wall clock is
read. Report age is measured in exact signed integer microseconds. A timestamp
beyond the tolerance is rejected; tolerated future time is explicitly marked
FUTURE_TOLERATED, and age beyond the threshold is STALE. A fresh report timestamp
cannot prove fresh underlying facts or process liveness. Missing live evidence
is reported separately from report age, so missing and stale can coexist.

All classifications describe supplied evidence for an operator. Critical alerts
produce BLOCKED. Explicit STOPPING/STOPPED Supervisor or runtime observations
also produce BLOCKED without asserting a critical failure. Known degradation,
persistence failure, unconfirmed append, rejected reconciliation, failed recovery
or retained error produces DEGRADED. Otherwise the assessment is UNKNOWN.
Missing or stale evidence and unresolved recovery produce explicit alerts.
Critical or known inactive evidence takes precedence over missing information.
Without a live observation, noncritical historical warnings remain visible but
the classification is UNKNOWN. With a live observation, known noncritical
adverse evidence produces DEGRADED. Neither label proves current liveness.

READY is reserved and intentionally unreachable for every supported schema-v1
report and policy. No supported input supplies independently verified operational
readiness. RUNNING, connection state, approved reconciliation, completed recovery,
confirmed journal writes and a fresh wrapper timestamp cannot remove that limit.
No label authorizes trading, connecting, recovery, checkpoint advancement or any
automatic action. The assessment always reports actions_authorized=false.

Alerts are fixed typed codes with severity and evidence category. They are unique,
bounded by the code vocabulary, and sorted by severity (CRITICAL, WARNING, INFO)
then code. There is no description/metadata injection seam and no acquisition,
file, database, network, SDK, supervisor, scheduler, retry or persistence hook.
The existing monitoring, lifecycle, storage and CLI implementations stay intact.

## API

```python
from datetime import datetime, timedelta, timezone
from aiomql_engine.monitoring import observe
from aiomql_engine.readiness import ReadinessPolicy, evaluate_readiness

# Demonstration values only: the application supplies its observation and time.
observed_at = datetime(2026, 11, 29, tzinfo=timezone.utc)
report = observe(observed_at=observed_at)  # no live evidence supplied
policy = ReadinessPolicy(
    evaluated_at=observed_at,
    max_observation_age=timedelta(minutes=5),
    future_tolerance=timedelta(0),
)
assessment = evaluate_readiness(report, policy)
payload = assessment.to_dict()  # returns a fresh dictionary; does not persist
assert payload['classification'] == 'UNKNOWN'
assert payload['actions_authorized'] is False
```

`ReadinessPolicy`, `ReadinessAlert` and `ReadinessAssessment` are frozen/slotted
objects. Alert collections are tuples. Their constructors validate types; alert
codes have fixed evidence categories and supported severities. Assessments reject
READY, duplicated/unsorted alerts, inconsistent age/severity/classification and
arbitrary metadata. Presence and freshness fields must agree with their missing,
stale and tolerated-future alerts. Serialization revalidates the output contract and returns
fresh containers. Supplied MonitoringReport objects must have exact schema-v1
field types and consistent lifecycle, durability, boolean and warning evidence.
Invalid evidence or policy raises a fixed sanitized ValueError. No caller values
are echoed. Unknown keyword arguments are unsupported; there is no metadata seam.

## Decision precedence

| Priority | Evidence | Diagnostic classification |
| --- | --- | --- |
| 1 | Any CRITICAL alert: supplied Supervisor/runtime FAILED, historical FAILED, or unconfirmed shutdown | BLOCKED |
| 2 | Supplied Supervisor or runtime STOPPING/STOPPED | BLOCKED, normally WARNING rather than a claim of critical failure |
| 3 | Missing live observation, with no independently blocking evidence | UNKNOWN, with historical warnings retained |
| 4 | With live observation: DEGRADED lifecycle, journal failure, first unconfirmed append, failed recovery, rejected reconciliation, retained error or historical error | DEGRADED |
| 5 | Everything else: missing live/runtime evidence, startup incomplete, unknown shutdown/reconciliation, unresolved recovery, fresh but unverified, stale or tolerated future time | UNKNOWN |
| Reserved | Independently verified operational readiness unsupported by v1 | READY is unreachable |

The rules classify evidence, not a current Engine or broker. Historical FAILED
can block this assessment while current liveness stays unknown. Staleness and
unknown alerts remain present even when a known adverse fact takes precedence.
A stale failed observation remains BLOCKED with STALE freshness; a stale report
without independently blocking evidence and without live observation is UNKNOWN.
Noncritical historical warnings do not establish a degraded current observation. Disabled journaling is informational,
not a storage failure. Confirmed journal writes are not recovery approval.
NOT_REQUESTED recovery is distinguished from REQUESTED/PENDING_RECONCILIATION;
the latter emit RECOVERY_UNCERTAIN. No report proves broker-account verification.
Offline startup is supported; broker connectivity is not an authorization gate.

## Alert contract

There are 26 fixed AlertCode members, at most one of each in an assessment.
No arbitrary descriptions, exception text, account IDs, run IDs, paths or
credentials are included. Every alert has `code`, `severity` and `evidence`.
Evidence categories are OBSERVATION, HISTORICAL, DURABILITY, RECOVERY, FRESHNESS
and LIMITATION. UNKNOWN operational verification is always explicit JSON null.

The 15 monitoring warning codes retain their names and severities. Supervisor
and runtime FAILED, explicit unconfirmed shutdown, and historical FAILED are
CRITICAL. Historical error without a supplied FAILED assertion is WARNING.
A historical warning can refer to an earlier record not retained in the report's
latest-event fields; it must not be discarded because a later record looks healthy.

Additional codes are:

| Codes | Severity | Evidence |
| --- | --- | --- |
| UNSUPPORTED_READY_EVIDENCE | INFO | LIMITATION |
| SUPERVISOR_INACTIVE, RUNTIME_INACTIVE | WARNING | OBSERVATION |
| RUNTIME_STATUS_UNKNOWN, STARTUP_INCOMPLETE | INFO | OBSERVATION |
| OBSERVATION_STALE, OBSERVATION_IN_FUTURE | WARNING | FRESHNESS |
| RECOVERY_UNCERTAIN | INFO | RECOVERY |
| JOURNAL_DISABLED, JOURNAL_STATUS_UNKNOWN, NO_CONFIRMED_EVENTS | INFO | DURABILITY |

Ordering is CRITICAL before WARNING before INFO, then alphabetical code within
each severity. Assessment severity is the highest alert severity. Classification
uses the precedence table above; BLOCKED is not synonymous with CRITICAL.

## Freshness and missing evidence

Both timestamps must be exact datetime objects with canonical `timezone.utc`.
Thresholds are exact timedelta values. max_observation_age must be positive;
future_tolerance must be nonnegative and no larger than that threshold. Both
policy and assessment schema versions are 1; bool is not accepted as integer 1.

Age equals evaluated_at minus observed_at. It is serialized as exact signed
integer microseconds, without floating-point rounding. Age exactly at the
threshold is FRESH; one microsecond beyond is STALE. Negative age beyond the
explicit future tolerance is rejected. A tolerated negative age is retained
and marked FUTURE_TOLERATED with OBSERVATION_IN_FUTURE. It is never clamped into
a fresh observation. Duration comparisons support even timedelta.max without
negating that unrepresentable boundary value.

Freshness concerns only the wrapper's observation timestamp. A recently produced
report may summarize old events or an old snapshot. live_observation_present
means a Supervisor state was supplied, not that the Engine is alive or verified.
A missing live observation can have a FRESH or STALE wrapper; both conditions are
reported independently. There is no implicit time read, age refresh or polling.

## Schema-v1 JSON

Stable keys are `schema_version`, `classification`, `evaluated_at`, `observed_at`,
`evidence_freshness`, `observation_age_us`, `live_observation_present`,
`operational_verification`, `ready_supported`, `actions_authorized`, `alerts`
and `severity`. UTC timestamps always have six fractional digits and `Z`.
ready_supported and actions_authorized are always false. Operational verification
is always null. Example for the missing-live observation above:

```json
{
  "schema_version": 1,
  "classification": "UNKNOWN",
  "evaluated_at": "2026-11-29T00:00:00.000000Z",
  "observed_at": "2026-11-29T00:00:00.000000Z",
  "evidence_freshness": "FRESH",
  "observation_age_us": 0,
  "live_observation_present": false,
  "operational_verification": null,
  "ready_supported": false,
  "actions_authorized": false,
  "alerts": [
    {"code": "JOURNAL_STATUS_UNKNOWN", "severity": "INFO", "evidence": "DURABILITY"},
    {"code": "LIVE_STATUS_UNKNOWN", "severity": "INFO", "evidence": "OBSERVATION"},
    {"code": "RECONCILIATION_UNKNOWN", "severity": "INFO", "evidence": "RECOVERY"},
    {"code": "RUNTIME_STATUS_UNKNOWN", "severity": "INFO", "evidence": "OBSERVATION"},
    {"code": "UNSUPPORTED_READY_EVIDENCE", "severity": "INFO", "evidence": "LIMITATION"}
  ],
  "severity": "INFO"
}
```

## Evidence and security limits

Reports must normally come from observe(). The policy checks observable schema-v1
consistency using the existing lifecycle contract, including reduced historical
run/state correlation and confirmed/unconfirmed ranges. It cannot reconstruct
the full journal page, authenticate supplied facts, recover omitted checkpoint
timestamps or independently confirm a durable prefix. It never fills missing
records. Existing bounded historical summary warnings are retained as assertions.
Unavailable journal error type identities fail closed through the already-loaded
contract; evaluating invalid input never imports storage code or opens SQLite.

Labels and alerts are operator-only diagnostics. No current or future label by
itself authorizes a connection, broker mutation, order submission, recovery,
checkpoint update, retry, reconnect or automatic action. There is no automatic
persistence, dispatch callback, scheduler or CLI integration in this module.
The existing default CLI remains offline. No live-trading acceptance is claimed.

## Offline verification

`tests/offline/test_readiness_policy.py` covers supplied failures and degradation,
inactive states, unknown shutdown, historical failures, journal failure and
first-unconfirmed evidence, missing/stale/future observations, exact threshold
boundaries, extreme durations, contradictory/malformed objects, severity
precedence, stable sanitized JSON and deep immutability. More than 1,000 accepted
lifecycle/recovery/reconciliation combinations keep READY unreachable. Public
constructors also reject fabricated READY, metadata and critical-alert downgrades.
Resource traps and subprocess audit/profile hooks check SQLite, filesystem,
network, SDK, Supervisor/ledger construction, implicit clock and background-work
boundaries. Existing subsystem regression is run separately with disposable
fixtures; no production database or checkpoint is used.

Local A46 verification on Windows Python 3.13.18: 25 readiness tests passed.
Complete offline regression ran 960 tests: 958 passed, 2 skipped, 0 failures and
0 errors. Both skips are existing host-denied symlink cases. Monitoring (20),
A42 adversarial (23), Supervisor (18), journal (31), lifecycle (104) and Windows
compatibility (2) tests passed; diagnostics had 23 passes and 1 symlink skip.
Focused counts overlap the full suite. The API smoke output matches the JSON
example exactly; default offline CLI and source whitespace checks passed.
No native acceptance or release rebuild is claimed.

## A47 review corrections

A47 requires missing live evidence to remain UNKNOWN unless independently
BLOCKED. Noncritical historical warnings remain intact and keep WARNING severity;
historical FAILED still blocks with CRITICAL severity. Assessment construction
and serialization now reject disagreement between live_observation_present and
LIVE_STATUS_UNKNOWN, between STALE and OBSERVATION_STALE, and between
FUTURE_TOLERATED and OBSERVATION_IN_FUTURE. Schema-v1 keys, alert vocabulary,
authorization properties, temporal thresholds and existing resource boundaries
are unchanged. Detailed findings and regression evidence are recorded in
[A47 readiness safety review](A47_READINESS_REVIEW.md).

The A47 review also records a nonblocking P2 normalization edge for a UUID
created by bypassing its constructor: it is rejected with AttributeError rather
than ValueError. Ordinary UUID inputs and permission/resource guarantees are
unaffected. This P2 is documented without a production change under the
P0/P1-only correction scope.
