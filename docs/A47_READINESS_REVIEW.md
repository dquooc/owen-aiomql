# A47 independent readiness and alert safety review

Reviewed source: `d3f584c7ba5206e8e384fe7174f483dbd613f14a`.
Base main: `4a4dad2d0bee422bd3ff63e7a525f814fb981f7d`.

The review inspected actual readiness implementation, public dataclasses,
classification and serialization, MonitoringReport v1 aggregation/validation,
A46 tests and documentation. Adversarial execution uses supplied in-memory
observations and offline fixtures only. References below cite the reviewed
source's line numbers, before the corrective insertion.

## Findings

### P1-1: missing live evidence could become DEGRADED

Location: `src/aiomql_engine/readiness.py:353` (`_classify`).

Reproduction: create a valid historical STOPPED event at sequence 5 with bounded
READ error, call observe() without a Supervisor snapshot, then evaluate the
result. A46 returns DEGRADED for fresh, stale and tolerated-future reports even
though live_observation_present is false. HISTORICAL_FAILURE has WARNING severity;
there is no independent blocking fact in this case.

Impact: the diagnostic classification overstates what is known about the absent
live observation. A47 requires UNKNOWN without live evidence unless another fact
independently produces BLOCKED. This does not make READY reachable or authorize
any action, but it is a major classification correctness defect.

Minimal correction: after critical/inactive blocking, return UNKNOWN when
LIVE_STATUS_UNKNOWN is present, before applying noncritical degradation rules.
Historical warnings and their original severities remain intact. Historical
FAILED remains BLOCKED/CRITICAL; live degradation remains DEGRADED even when its
report is stale. The rule changes classification, not the underlying evidence.

Regression: test_missing_live_with_historical_warning_remains_unknown covers all
three freshness categories; companion cases verify critical historical blocking,
live degradation and no liveness inferred from historical RUNNING.

### P1-2: contradictory assessment view fields could survive serialization

Location: `src/aiomql_engine/readiness.py:122` (assessment __post_init__), and
`:158` (to_dict revalidation).

Reproduction: dataclasses.replace() can flip live_observation_present while
retaining LIVE_STATUS_UNKNOWN, or change a STALE assessment to FRESH while
retaining OBSERVATION_STALE. Removing the stale/future alert, and adjusting only
the overall severity, also produced an accepted contradictory assessment. The
serializer called __post_init__, but that method did not bind these fields to
their corresponding alert facts.

Impact: stable JSON could contain inconsistent presence/freshness assertions.
A consumer selecting only the scalar view could receive a different conclusion
from a consumer selecting alerts. It remains a diagnostic integrity issue rather
than trading authorization, because READY and all permissions remain disabled.

Minimal correction: enforce three bidirectional relationships: live presence
against LIVE_STATUS_UNKNOWN, STALE against OBSERVATION_STALE, and
FUTURE_TOLERATED against OBSERVATION_IN_FUTURE. Construction and serialization
share the existing validator; schema keys and alert vocabulary do not change.

Regression: presence, stale and future constructor cases, plus deliberate frozen
assignment bypass followed by serialization, now reject contradictions with the
existing sanitized ValueError. No policy threshold is invented or reconstructed.

### P2-1: uninitialized UUID bypasses normalized error type

Location: `src/aiomql_engine/readiness.py:180` (`_uuid`) in the reviewed source.

Reproduction: take a valid journal-enabled report and use dataclasses.replace()
to set journal_run_id to object.__new__(UUID), then evaluate it. This deliberately
bypasses UUID construction. Accessing value.version raises AttributeError because
the UUID int slot is absent, rather than the documented sanitized ValueError.

Impact: minor error-type inconsistency for low-level malformed Python objects.
The object is rejected; READY, permission flags, privacy and resources are not
bypassed. Ordinary UUID construction cannot produce this object. This is not a
merge blocker and does not affect valid schema-v1 observations.

Suggested minimal correction: check UUID instance completeness before version
access, or normalize that specific AttributeError. Not implemented: A47 authorizes
production corrections only for P0/P1. An isolated offline probe reproduced the
AttributeError and confirmed no secret/path value was included in its message.

## Classification

No P0 finding. Two P1 findings corrected. One nonblocking P2 error-normalization
edge remains as described above. No confirmed P3 defect.
The production patch adds only six lines; monitoring, lifecycle, ownership,
storage, checkpoints, CLI and native adapters are unchanged.

The initial four independent regressions produced nine failing assertions or
subtests and zero errors against A46. Their log is retained separately from A46
evidence. Existing A46 tests are unchanged and remain part of final regression.

## Safety verdicts

READY is unreachable by construction, not merely by sampled tests: _classify
returns only BLOCKED, DEGRADED or UNKNOWN, and the shared assessment validator
rejects READY. Factory assessments always contain UNSUPPORTED_READY_EVIDENCE.
ready_supported and actions_authorized are constant false; operational_verification
is constant null. Approved reconciliation, completed recovery, connectivity,
confirmed journal records and a fresh wrapper timestamp cannot change those facts.

Critical alerts are classified before missing-live and degradation rules.
Inactive observations also block. Missing-live noncritical warnings remain visible
without changing the UNKNOWN classification. Historical FAILED does not establish
a current process's liveness or failure. Durability failure and first-unconfirmed evidence
remain separate, with no promotion of an ambiguous stored record.

There is no alert truncation or budget-eviction branch. At most 15 unique supported
monitoring warnings are mapped one-to-one, followed by at most 11 distinct fixed
extra codes. The 26-code bound therefore accommodates every supported combination.
Sorting preserves all alerts and puts CRITICAL first. Dense valid input preserves
all source warnings and three independent critical categories. Logically invalid
saturated, duplicated, unsorted or oversized collections reject; they are not
trimmed into apparent success.

UTC identity checks are strict and documented. Noncanonical or offset timestamps
must be explicitly converted by the caller to timezone.utc; the policy performs
no host-timezone lookup. Tests cover datetime.min/max in both directions,
timedelta.max thresholds/tolerance, exact microsecond thresholds and rejection of
zero/negative thresholds or excessive future skew. All age arithmetic remains
exact integer microseconds; no implicit clock or floating-point rounding is used.

Frozen/slotted objects, immutable alert tuples, exact enum domains and fresh JSON
containers pass privacy/immutability probes. No arbitrary description, account
identity, run ID, credential, path or raw SDK/SQLite exception is serialized.
Resource traps and fresh-process audit/profile hooks exercise valid and invalid
inputs, serialization and failure handling without file, database, SDK, clock,
network, Supervisor/ledger construction or background-resource operations.

## Remaining limits

The system validates caller assertions, not authenticated facts. Python module
global replacement is outside its trust boundary. Reports retain only the latest
historical record and bounded aggregate warnings, not the complete page or all
checkpoint timestamps. Standalone assessments do not embed the policy threshold;
callers must retain the policy when independently auditing the freshness decision.
Consistently fabricated inputs cannot be independently authenticated by this pure
layer. These documented limits do not grant authorization or make READY supported.

## Verification evidence

A47 adds an independent READY search over more than 3,000 accepted combinations
of lifecycle, runtime, recovery, reconciliation and durability modes. It includes
historical/missing-live precedence, alert density/capacity, contradictory inputs,
datetime extremes, UTC conversion, exact threshold boundaries, privacy, immutable
containers, constructor/serialization checks and resource-free rejection paths.
Exact final suite counts and the corrective commit are recorded after the full
run in the local verification evidence and final engineering report.

## Final offline results

Windows Python 3.13.18, with native MT5 absent from the offline search path.

| Suite | Run | Passed | Skipped | Failures / errors |
| --- | ---: | ---: | ---: | --- |
| A46 readiness | 25 | 25 | 0 | 0 / 0 |
| A47 adversarial | 23 | 23 | 0 | 0 / 0 |
| A41 monitoring | 20 | 20 | 0 | 0 / 0 |
| A42 monitoring adversarial | 23 | 23 | 0 | 0 / 0 |
| Supervisor | 18 | 18 | 0 | 0 / 0 |
| Journal | 31 | 31 | 0 | 0 / 0 |
| Diagnostics | 24 | 23 | 1 | 0 / 0 |
| Windows compatibility | 2 | 2 | 0 | 0 / 0 |
| Read-only lifecycle | 104 | 104 | 0 | 0 / 0 |
| Full offline regression | 983 | 981 | 2 | 0 / 0 |

Focused suites overlap the full run. Both full-suite skips are existing host-denied
symlink cases. No regression was disabled or hidden. The two P1 fixes require only
six added production lines. The original A46 test file is unchanged. No native
acceptance, broker operation or production ledger/checkpoint change is performed.

Default CLI smoke, API/documentation example comparison, static no-READY/no-
acquisition inspection and diff whitespace checks passed. Original seven edits,
both specifications, all prior evidence worktrees, main, A23.4 archive and
production database-area fingerprints match their pre-review baselines. All 91
pre-existing A46 evidence files were individually rehashed and retained unchanged.
New A47 verification logs are separate. Native connections, native broker
mutations and production ledger/checkpoint changes are zero.

Verdict: A47 PASS after two minimal P1 corrections; no remaining P0/P1 blocker.
P2-1 is an explicitly documented nonblocking follow-up and remains unmodified.
No push, merge, rebase, publication, branch/worktree deletion or native acceptance
was performed. The local corrective commit is identified in the final report.
