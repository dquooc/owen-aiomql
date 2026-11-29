# A42 independent operational monitoring safety review

Reviewed source: `70128740c558789b1cb81a509ef27729ffdbd329`, based on
`2fb748bfeebc2adee044f40fbf97bccaba992d73`.

Scope: actual monitoring implementation, report serialization, A41 tests and
documentation; Supervisor lifecycle/error/cleanup and journal append/read
contracts. All adversarial execution is offline. No native MT5 or production
ledger access is required. Findings below cite lines in the reviewed source.

## Findings

### P1-1: independent validation accepted contradictory same-run evidence

Location: `src/aiomql_engine/monitoring.py:146`, `:182`, `:220`.

Reproduction: supply RUNNING with confirmed sequence 3 and a same-run FAILED
record at sequence 3. A41 returned both facts with INFO severity. A STOPPED
record at impossible sequence 2, a RUNNING confirmation prefix of 9223372036854775807,
and records beyond a permanent first append failure were also accepted.
STOPPED with UNKNOWN or NOT_ATTEMPTED shutdown was accepted despite Supervisor
only entering STOPPED after confirmed cleanup.

Impact: contradictory or impossible evidence could be presented as a normal
observation, including invalid durability boundaries and completed cleanup.
Independent per-object type checks did not establish cross-evidence consistency.
Error categories could also disagree at the same state/sequence boundary; a
separate regression reproduced all four tested category/null combinations.

Correction: validate possible sequence/state positions against the existing
Supervisor transition graph, correlate only matching run IDs, reject incompatible
boundaries and records after the first ambiguous append, and require confirmed
cleanup for STOPPED. Compatible later records produce an explicit stale-snapshot
warning without advancing confirmation. Missing records remain missing; graph
compatibility is not a claim that an omitted record exists or was persisted.

Coverage: A42 same-boundary conflict, terminal-state conflict, impossible partial
prefix, gapped/interleaved pages, impossible confirmed range, post-failure record,
STOPPED cleanup, stale page and distinct-run tests. Real offline Supervisor
snapshots validate normal, shutdown-before-start and failed-start paths. Ten
before/after-commit failure scenarios cover every normal lifecycle append.

### P1-2: known failure evidence could be classified INFO

Location: `src/aiomql_engine/monitoring.py:234` through `:248`.

Reproduction: pass only a persisted FAILED event, or an errored historical event
followed by a healthy event from a different run. A41 returned INFO. A bounded
retained snapshot error also did not affect severity. Explicit UNKNOWN cleanup
had no distinct uncertainty warning.

Impact: consumers relying on severity could miss supplied failure evidence.
Historical failures must be visible without being relabeled as current liveness
or current Supervisor failure.

Correction: bounded HISTORICAL_FAILURE warnings (CRITICAL for any FAILED event,
WARNING for an error alone), OBSERVED_ERROR, SHUTDOWN_UNCERTAIN, and
EVIDENCE_NEWER_THAN_SNAPSHOT. Historical state, live state, approval and durability
fields remain independent. STOPPING/IN_PROGRESS alone remains informational.
Schema keys remain unchanged; the fixed warning vocabulary adds four codes.

Coverage: missing-live historical failure, older errored run followed by another
run, retained bounded error, UNKNOWN shutdown, normal STOPPING, and newer same-run
failure. Existing FAILED/DEGRADED and reconciliation tests remain in force.

### P1-3: malformed input could cause filesystem access during aggregation

Location: `src/aiomql_engine/monitoring.py:175`, `:186`.

Reproduction: in a fresh process that imports monitoring but has not read a
journal, pass `journal_entries=(object(),)` or a malformed journal failure value.
The validator imported journal before rejecting input. A subprocess audit hook
caught an `open` event in importlib while executing observe(). With bytecode
writing enabled, such a lazy import may also populate a cache. No production
database mutation was observed or required to reproduce the defect.

Impact: aggregation was not resource-free for invalid inputs. Existing tests had
already imported journal and therefore masked the first-call import path.

Correction: resolve journal contracts solely from an already-loaded, exact module
object; if absent, reject with the existing fixed ValueError. No journal storage,
Supervisor, CLI or SDK implementation is changed.

Coverage: isolated subprocess rejects malformed event and failure values while
file, SQLite, socket, process and thread resource access is trapped. Default
monitoring and confirmed-only snapshots keep SQLite and MT5 unloaded.

## Classification and limits

No P0 finding. Three P1 findings corrected. No additional confirmed P2/P3 defect.
Reports remain frozen/slotted, warnings remain immutable tuples of frozen values,
and serialization returns fresh containers with bounded enums and explicit nulls.
No account identity, raw exception, filesystem path or arbitrary metadata field
is introduced. Reports obtained through observe() are validated caller evidence,
not authenticated evidence. Manually bypassing constructors or modifying Python
module globals is outside this API's trust boundary.

The monitor cannot prove prefix durability from a partial page or prove process
liveness/freshness. It preserves the supplied confirmation assertion and rejects
observably impossible relationships without filling missing evidence. Persisted
FAILED warnings describe past evidence, including other runs, never current
broker state or reconciliation approval. UTC observation time remains explicit.

## Verification record

The initial 20 adversarial tests produced 23 failing assertions/subtests and
zero errors against the reviewed source; the resource-access stack trace and
individual reproductions are retained in the ignored A42 verification evidence.
Final exact regression counts and source commit are recorded in that evidence
and the final engineering report after verification. No acceptance is inferred
from these initial reproductions.

## Final local verification

Windows Python 3.13.18, native SDK absent from the offline interpreter search path.

| Suite | Run | Passed | Skipped | Failures / errors |
| --- | ---: | ---: | ---: | --- |
| A41 monitoring | 20 | 20 | 0 | 0 / 0 |
| A42 adversarial | 23 | 23 | 0 | 0 / 0 |
| A26 Supervisor | 18 | 18 | 0 | 0 / 0 |
| A31 journal and adversarial | 31 | 31 | 0 | 0 / 0 |
| A36 diagnostics and adversarial | 24 | 23 | 1 | 0 / 0 |
| Read-only lifecycle | 104 | 104 | 0 | 0 / 0 |
| Complete offline suite | 935 | 933 | 2 | 0 / 0 |

The two full-suite skips are the existing diagnostics and release-provenance
symlink cases: this host denies symlink creation. The focused suites overlap
with the full run; their counts are not additive. No native acceptance is claimed.
Default module CLI and a guarded CLI run passed without native SDK or SQLite
imports, Supervisor construction or deal-ledger access. Source diff whitespace
checks passed. Aggregation resource traps cover valid and rejected inputs.

Three original A41 fixtures were corrected to actual Supervisor contracts:
STOPPED now has confirmed cleanup; a failed sequence 4 observes STOPPING or
later; a RUNNING run's fully confirmed prefix is sequence 3, not 1. The existing
assertions remain, with the unrelated history sequence deliberately different
from the live prefix. No regression is disabled or skipped by these corrections.

Preservation verification matches the pre-review fingerprints for all seven
original tracked edits, both task specifications, A26/A27, A31/A32 and
A36/A37/A38.1 evidence, the accepted A23.4 archive and the 1692-file protected database-area
inventory. The protected main remains clean at the expected base. No release rebuild,
worktree deletion, production ledger/checkpoint change, native connection, broker
mutation, push, PR, merge, rebase, tag or publication was performed.

Verdict: A42 PASS after the three local P1 corrections. Observations remain
caller assertions with the freshness, authentication and partial-page limits
stated above. No remaining P0/P1 blocker was identified.
