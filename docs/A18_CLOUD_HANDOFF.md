# AIOMQL A18 Cloud handoff

Prepared on 2026-11-08 (Asia/Saigon). This is a task handoff, not an
implementation or acceptance record. A17 remains PENDING. A18 has not been
implemented or tested in this Windows session.

## Ready-to-use Cloud task

Implement the independent offline portion of A18: runtime lifecycle, resource
ownership, immutable health monitoring, and concurrency/failure contracts for
the AIOMQL read-only engine.

Repository: `https://github.com/DQuooc/owen-aiomql`

Accepted A16 base: `95d1b7f1ae1209e359770dcdfe99bf373d919801`.

First inspect OS, repository root, branch, HEAD, `git status --short`, recent
history, and applicable `AGENTS.md` instructions. Verify that the accepted A16
commit is present and inspect its contracts before implementing anything.
Do not reset, clean, stash, discard, or overwrite work in the selected checkout.
If the checkout lacks A16, report the missing contract instead of inventing it.

The Windows working tree has uncommitted A17 changes. They are NOT present in
the accepted A16 commit and must not be assumed to exist in Cloud. A17 native
acceptance is blocked by Smart App Control and remains PENDING. This new task
explicitly authorizes independent A18 offline work; it does not accept A17.

### Scope and compatibility

Read the current handover, `docs/engine.md`, `src/aiomql_engine/`, and relevant
`tests/offline/` files. Treat current source, tests, and Git history as evidence;
older handover roadmap restrictions are superseded only by this A18 task.

Develop A18 against accepted A16 interfaces only:

- `EngineConfig` and the pure `evaluate_startup_safety()` decision.
- Lazy `MT5ReadOnlySession` / `ReadOnlySession` acquisition, guarded bounded
  history reads, and idempotent session shutdown.
- The existing broker-write denial boundary.

Prefer additive modules and a separate explicit managed-runtime composition
entrypoint. Preserve existing A16 default startup and public behavior. The old
offline runtime tests permit resource-free reuse after shutdown; a new managed
lifecycle can reject use after shutdown without silently changing that accepted
API. Document which runtime owns which lifecycle contract.

Avoid changing these files because they overlap the Windows A17 implementation:

```text
docs/engine.md
src/aiomql_engine/config.py
src/aiomql_engine/entrypoint.py
src/aiomql_engine/execution.py
src/aiomql_engine/safety.py
tools/windows/README.md
```

Do not import or require A17's uncommitted `recovery.py`, `ledger_api.py`,
`RecoveryStatus`, runtime recovery properties, or repository/clock seams.
Defer wiring A17 recovery results, durable repository ownership, checkpoint
reads, and ingestion telemetry into A18. A18 may define pure typed reporting
contracts and test explicit pending evidence without executing A17.

### Required behavior

1. Define typed runtime states such as CREATED, STARTING, CONNECTED, RUNNING,
   DEGRADED, STOPPING, STOPPED, FAILED, with pure explicit legal transitions.
   Reject invalid transitions predictably. Specify precisely whether RUNNING
   means an active operation or an idle ready runtime.
2. Own read-only resources explicitly. Acquire deterministically, release partial
   startup resources, make repeated shutdown safe, and perform effective cleanup
   at most once. A runtime that fails to acquire ownership must never shut down
   the winning runtime's resources. Do not reconnect automatically.
3. Provide immutable health snapshots containing only safe metadata:
   runtime_state, connected, last_read_attempt_at, last_successful_read_at,
   last_error_category, reconciliation_status, checkpoint_completed_through.
   Represent UNKNOWN / NOT_ATTEMPTED explicitly. Validate aware timestamps and
   use bounded error categories rather than arbitrary exception text.
4. Keep connection, successful read, successful ingestion, reconciliation
   approval, and checkpoint completion separate. A read must not fabricate an
   ingestion success or approval. Pending remains pending. UNKNOWN checkpoint
   state must be distinguishable from a known absent checkpoint.
5. Reject overlapping operations within one managed runtime and use after
   shutdown. Support cancellation propagation and shutdown requested during an
   operation. Do not close the session while a native call is still running.
   A shutdown request and completed cleanup must be observable as different
   events when an operation is in flight.
6. Native MT5 calls are synchronous and cannot be safely interrupted mid-call.
   Do not report cancellation/completion based only on an expired Python timeout;
   do not detach worker calls and claim cleanup has completed.
7. Account for the native SDK's process-wide session behavior. Do not claim that
   separate Python session objects establish independent native ownership. Any
   in-process ownership mechanism must have an explicit scope and tests.
   Cross-process terminal ownership requires a later lease/lock design; document
   that limitation rather than introducing an unsafe partial lock.

No scheduler, periodic recovery, background service/trading worker, broker
mutation API, order submission/modification/cancellation, position mutation,
or automatic trading activation is authorized. Never call native order_send,
Buy/Sell, or other broker writers. Never print credentials, tokens, environment
contents, or sensitive MT5 session data. No native MT5 test is authorized here.

### Tests and verification

Use RED -> minimal implementation -> GREEN -> regression in a legitimate Cloud
Python environment. Do not bypass Windows Application Control or assume Cloud
testing establishes native Windows acceptance.

Cover legal/illegal transitions, initialization, partial startup cleanup,
idempotent shutdown, resource ownership, health accuracy, unknown states,
pending reconciliation, no false checkpoint advancement, overlapping operation
rejection, shutdown during an in-flight operation, cancellation, and native
synchronous-call limitations. Verify default imports/startup have no native MT5
imports, SQLite effects, worker/scheduler creation, or broker-write exposure.

Run focused A18 tests and the full available offline suite:

```text
python -B -m unittest discover -s tests/offline -p "test_*.py" -v
git diff --check
git status --short
```

Report actual counts, failures and skips. A clean A16 checkout historically had
734 offline tests; the Windows A17 tree historically reported 763. Neither is a
guaranteed current expected count. Cloud will not include uncommitted Windows
A17 tests unless separately supplied. Preserve this difference in the report.

Review for secrets, accidental broker-write capabilities, A16 compatibility,
and A17 file overlaps. Return an additive patch and test evidence for later
review against the Windows worktree. Do not commit, push, or begin A19.

### Required final report

```text
TASK A18 OFFLINE IMPLEMENTATION: COMPLETE / BLOCKED

Environment:
- OS:
- repository:
- branch:
- HEAD:

A17 preservation:
- existing changes preserved:
- overlapping files:
- deferred integrations:

A18:
- lifecycle models:
- ownership:
- health monitoring:
- concurrency contracts:
- cleanup semantics:

Tests:
- focused:
- full offline:
- git diff --check:

Safety:
- native broker-write calls:
- broker mutations:
- native MT5 imported by default:

Files changed:
- ...

Outstanding dependencies:
- ...

A17 STATUS: PENDING
A18 OFFLINE STATUS: ACCEPTED / PENDING
A18 WINDOWS NATIVE STATUS: PENDING
Commit: NO
Push: NO
```

## Windows handoff evidence

At preparation: Windows, `E:\BLC\Dev_AI_MT5`, branch `main`, HEAD equal to the
accepted A16 commit above. `.venv\Scripts\python.exe --version` was still
blocked by Application Control, with Smart App Control On. No Cloud executor
tool is attached to this chat, so no Cloud task was created or run here.

Existing A17 implementation/tests and unrelated edits were left unchanged.
The complete Windows `git diff --check` reports four pre-existing trailing
whitespace errors: `src/aiomql/core/constants.py:79`,
`src/aiomql/core/task_queue.py:10`, and
`src/aiomql/ledger/normalize.py:31,37`. Do not silently fix or transfer those
unrelated changes into an A16-based Cloud task.
