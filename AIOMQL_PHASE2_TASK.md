\# AIOMQL — PHASE 2 MASTER ENGINEERING TASK



\*\*Repository:\*\* `https://github.com/dquooc/owen-aiomql`  

\*\*Windows checkout:\*\* `E:\\BLC\\Dev\_AI\_MT5`  

\*\*Purpose:\*\* Complete the offline-verifiable foundations of A17, A18, A19 and their integration without introducing broker mutations.



> This is an execution specification, \*\*not\*\* an assertion that any pending work is accepted. Inspect the actual checkout and evidence before making changes or asserting results.



\## Role and autonomy



You are the lead engineer and coding agent for AIOMQL / MT5 Engine Phase 2. Work through the gates below without repeatedly asking for the next task. Make the smallest safe, reviewable changes. Do not guess unavailable APIs, overwrite pre-existing work, or report tests that were not actually executed. Stop only for a real blocker, safety issue, or a gate requiring user approval.



\## 0 — Known project facts and newer evidence



\- A1–A16 were previously accepted. A16 read-only session/adapter commit: `95d1b7f1ae1209e359770dcdfe99bf373d919801`.

\- A17 durable one-shot recovery was provisionally implemented; pending acceptance, \*\*not\*\* accepted.

\- A19.1 release provenance was provisionally implemented; pending acceptance, \*\*not\*\* accepted.

\- A18 lifecycle/monitoring design existed; implementation status must be inspected.

\- Latest reported preservation branch: `work/pending-a17-a19-20261108` containing provisional A17 commit `c4c7322` and A19.1 commit `b311cf5`. \*\*Verify\*\* these in the actual repository before use.

\- Latest reported offline baseline: Python 3.13.18 ran a fake-SDK test suite with \*\*786 tests: 785 passed, 1 skipped\*\*. This is a historical report, not proof that your new changes pass. Identify the skip and whether it is expected.

\- There were \*\*seven pre-existing working-tree edits\*\* when the latest checkout was examined. Preserve them. Inspect and classify all modifications/untracked files before work.

\- Prior Windows Smart App Control blocked some Python executables. Newer report indicates project Python did run the offline suite; re-check current availability, never presume either working or blocked.

\- Windows-native MT5 and Windows packaging acceptance have \*\*not\*\* been established for Phase 2.

\- Baseline `git diff --check` was previously affected by unrelated whitespace in `constants.py`, `task\_queue.py`, and `ledger/normalize.py`. Assess current status; distinguish pre-existing vs introduced errors.

\- `AIOMQL\_PHASE2\_TASK.md` was previously blank in the Windows checkout; \*\*this document is the authoritative task text once copied to the repository\*\*. Do not rely on a generated external `Pasted text.txt`.



\## 1 — Mandatory discovery and preservation gate



Before modifying anything:



1\. Identify OS, executor, workspace root, branch, HEAD, Git remote and whether the repository has `.git`, `src/`, `tests/`, `tools/`.

2\. Run/read equivalent of `git status --short`, `git branch --show-current`, `git log -8 --oneline`, `git remote -v`, and relevant branch history. Fetch remote \*metadata\* if safe and available; do not merge or reset.

3\. Inspect `AIOMQL\_CODEX\_HANDOVER.md`, `docs/engine.md`, existing A17/A19 handoffs and task docs, source modules and tests.

4\. Verify preservation branch and provisional commits above; identify what is in HEAD, what is only on another branch, and what is uncommitted/untracked.

5\. Classify every pending edit as A17, A18, A19, task docs, unrelated, or generated. Identify cross-phase overlap. Preserve all seven reported edits (or current equivalent) and all other existing work.

6\. Do \*\*not\*\* `git reset --hard`, `git clean`, discard, force-checkout, auto-stash or overwrite unknown files. If current checkout cannot safely be modified, use a separate worktree/branch only after verifying it will not affect pending edits, or stop and explain the conflict.

7\. Do not cherry-pick provisional commits onto code already containing equivalent changes. Do not recreate A17/A19 implementation blindly if missing in Cloud.

8\. Exclude `.env`, API tokens/passwords, credentials, private keys, real SQLite DBs, logs, caches, build output and other secrets from commits or reports.



\*\*Gate:\*\* report actual baseline and where all A17/A19 source lives. If unavailable, continue only independent work. If execution environment is Cloud/Linux, native MT5 and Windows EXE checks remain pending.



\## 2 — Absolute trading/broker safety



All Phase 2 engine paths are \*\*MT5 READ-ONLY\*\*. Prohibited actions include:



\- calling or exposing native `order\_send` from engine flows;

\- Buy/Sell, pending-order placement, amend/cancel, position modification/close;

\- any broker write or automatic trading activation;

\- use of legacy trader/writer as a backdoor;

\- implicit account switching, reconnect, or automatic broker retries.



Read-only `initialize`, account/terminal information, bounded deal history and shutdown are allowed under explicit opt-in. Local SQLite ledger writes are allowed. Fake SDKs may contain mutation \*traps\* that must never be invoked. Never attempt a tiny demo trade. No real MT5 calls outside a clearly isolated native acceptance step. Secrets must never be logged, dumped, embedded into release metadata or copied into test artifacts.



Preserve default engine behavior: offline, dry-run, read-only, MT5/recovery disabled; no native MT5 import/connection during default import/bootstrap. Respect legacy library boundaries.



\## 3 — A17: One-shot durable read-only recovery



\### Goal



Integrate the accepted A16 read-only adapter into existing ledger contracts for one explicitly requested recovery attempt:



```

Explicit opt-in

&#x20; -> MT5ReadOnlySession

&#x20; -> bounded history source

&#x20; -> DealIngestor (existing contracts)

&#x20; -> durable SQLite repository

&#x20; -> RecoveryManager

&#x20; -> source/ledger evidence and reconciliation

&#x20; -> explicit recovery outcome

```



Inspect existing A17 provisional implementation/tests first. Reuse A1–A4 models, repositories, evaluator, manager, coordination and evidence. Do not rewrite correct existing code.



\### Required behavior



\- Recovery disabled by default and only available with fully explicit, validated config.

\- Explicit, persistent SQLite path; no silent fallback DB, no production DB in tests. Engine owns repository lifecycle and cleanup on success/errors/cancellation.

\- Only already registered ledger accounts; never auto-register an unknown account. Persisted account identity must match configured expected MT5 login/server and native session. Mismatch fails closed prior to ingestion where possible, with pre/post fetch guards as current source contract requires.

\- Validate UTC-aware bounded start/end, bootstrap, overlap and requested/planned window against A16 limits \*\*before\*\* calling native history. Reject over-limit ranges; do not silently clamp/truncate.

\- One planned horizon and exactly one live history fetch per attempt; bind evidence to the \*same\* fetched batch.

\- Preserve immutable original deal and DUPLICATE/CONFLICT observation semantics; persist across restart/replay.

\- Preserve SQLite CAS checkpoint rules and snapshot validation, including race safety.

\- Real MetaTrader5 source remains `CALL\_COMPLETED\_UNVERIFIED`, so reconciliation is `INDETERMINATE / EVIDENCE\_INSUFFICIENT`, recovery `PENDING\_RECONCILIATION`, \*\*no checkpoint advancement\*\*. Do not use `VERIFIED\_COMPLETE` to force approval; do not rewrite evaluator to permit it.

\- Differentiate recovery-not-requested, pending, failed, completed; never conflate successful read/ingestion with checkpoint completion.

\- No scheduler, background worker, periodic retries, distributed lease, EA bridge or broker trading in A17.



\### A17 tests/gates



Test offline with fake read-only SDK/source and dedicated SQLite:



\- safe defaults and missing/contradictory config;

\- unknown/incorrect account rejection;

\- correct guarded bounded range and one-fetch guarantee;

\- cleanup on initialize, read, storage, reconciliation and cancellation failures;

\- persistence across DB reopen/restart;

\- duplicate replay and conflict preservation;

\- evidence and pending result semantics;

\- checkpoint boundary remains unchanged;

\- mutation-call trap count zero.



Run focused A17 and relevant A1–A4 suites, then full offline regression in a working authorized Python environment. Record actual counts and skips; do not reuse historical counts as current results. Actual Windows native A17 acceptance is a \*\*separate gate\*\*, using a demo terminal, opt-in and dedicated test ledger only; never claim it based on Cloud fake tests.



\## 4 — A18: Runtime lifecycle, ownership and health



\### Goal



Implement a minimal, deterministic lifecycle foundation without enabling autonomous polling or broker writes:



```

engine bootstrap -> startup safety -> resource acquisition

&#x20;-> read-only session -> explicit runtime operation

&#x20;-> health snapshot -> graceful shutdown

```



\### A18.1 Typed lifecycle



Inspect existing engine states first. Add immutable or strongly typed state and explicit legal transitions as appropriate (candidate vocabulary: CREATED, STARTING, CONNECTED, RUNNING, DEGRADED, STOPPING, STOPPED, FAILED). Invalid transitions fail predictably. Keep connection success separate from ingestion success and reconciliation approval. Avoid redundant state managers.



\### A18.2 Resource ownership



\- deterministic open/close and exactly-once effective cleanup;

\- idempotent shutdown even after partial startup failure;

\- no use after shutdown;

\- never close resources owned by another runtime;

\- prevent overlapping operations within a runtime;

\- propagate cancellations and errors transparently;

\- native SDK calls are synchronous and cannot safely be assumed cancelled merely because a Python timeout expired;

\- no hidden reconnect/retry;

\- if multi-process ownership needs a distributed lease/lock, document and defer rather than implementing an unsafe shortcut.



\### A18.3 Immutable health/status model



Provide safe, read-only snapshots with explicit `UNKNOWN`/`NOT\_ATTEMPTED` semantics where appropriate:



\- runtime state;

\- connected status;

\- last read attempt time;

\- last successful read time;

\- sanitized last error category;

\- reconciliation state;

\- checkpoint completed-through boundary.



No raw credentials, environment dumps, secrets, or sensitive account metadata in logs. `connected` != `ingestion succeeded`; `ingestion succeeded` != `reconciliation approved`; `successful fetch` != `checkpoint advanced`.



\### A18.4 Dependencies and tests



If verified A17 contracts are present, integrate telemetry without replacing A17 ownership. Otherwise implement independent state/ownership/health pieces and explicitly defer A17-dependent parts. No periodic service loop, scheduler or background worker.



Test legal/illegal transitions, session lifecycle, partial failure cleanup, idempotent shutdown, concurrent operations, cancellation while a native sync call is in flight, status snapshot accuracy, reconciliation pending and unchanged checkpoint, safe defaults, zero write traps. Run focused and full offline regression.



\## 5 — A19: Windows packaging provenance and release foundation



Inspect and preserve any existing provisional A19.1 implementation, especially:



```

tools/windows/release\_provenance.py

tools/windows/release\_engine.py

tests/offline/test\_release\_provenance.py

docs/windows\_release\_provenance.md

```



Inspect existing `tools/windows/build\_engine.py`, `requirements-build.txt`, `engine\_entry.py`, `README.md` and packaging tests. Do not duplicate missing provisional work without establishing where it resides.



\### Required manifest



Deterministic, documented schema covering:



\- exact source Git commit SHA and dirty/clean state;

\- UTC build timestamp;

\- Python, PyInstaller and relevant dependency versions;

\- complete `onedir` bundle inventory including EXE and `\_internal`;

\- relative normalized file paths, sizes and SHA256 for each artifact;

\- verification procedure that detects changed/missing files.



Reject unexpected symlinks/path traversal, secret-like filenames, `.env`, credential/private-key material, actual SQLite DBs, logs, caches and temporary artifacts. Record that filename/blocklist checks \*\*do not prove arbitrary content is free of secrets\*\*. Do not expose local usernames/absolute paths in release metadata.



Official releases require traceable clean source and stable provenance before/after build. Label development builds as non-official. Keep existing offline bootstrap build compatible. Do not add the MetaTrader5 SDK/broker-write capability to a distributable prematurely. A Windows binary cannot be accepted based on a Linux package build.



Test fake-bundle manifests, deterministic enumeration, SHA256 integrity, path normalization, missing/changed files, disallowed artifacts, dirty-tree handling, metadata schema, default no-MT5-import and source-provenance handling. Run focused A19 test suite and full offline regression.



A19.2 native packaging acceptance is \*\*PENDING\*\* until an authorized Windows Python/build runtime exists, required A17/A18 integration is accepted, and a real Windows `onedir` build plus packaged read-only smoke completes.



\## 6 — Cross-phase integration and regression



After individual offline components are verified:



```

A16 MT5 read-only session

&#x20; -> A17 one-shot bounded durable recovery

&#x20; -> A18 lifecycle/health (when available)

&#x20; -> A19 release metadata/build foundation

```



Audit and test, as justified by actual code:



\- offline startup no MT5/DB side effects;

\- explicit opt-in safety;

\- no new native write path/legacy trader import;

\- read-only account/terminal guards;

\- range and one-fetch guarantees;

\- ledger durability, duplicate/conflict observations;

\- conservative reconciliation and unchanged checkpoint;

\- resource ownership, cleanup and in-flight call semantics;

\- sanitized logging and metadata;

\- packaging manifests and build safety.



Add integration tests for meaningful uncovered contracts, not redundant coverage. Never delete a substantive test just to obtain a green suite; replace brittle wording-only assertions while preserving behavioral checks.



\## 7 — Engineering workflow and verification



For each independent workstream:



```

inspect actual contracts -> RED test -> minimal implementation -> GREEN

&#x20;-> focused regression -> full regression -> safety audit -> diff review

```



Use the best authorized Python executor available. If Windows Smart App Control blocks the executable, do \*\*not\*\* bypass/disable the policy or substitute an unapproved executable. You may run offline tests on an authorized Cloud Linux executor that has the actual branch; native Windows acceptance remains separate. No pretending that mentioning “Cloud” switches executor.



Run and report:



```

python -B -m unittest discover -s tests/offline -p "test\_\*.py" -v

git diff --check

git status --short

```



If one suite is unavailable, state precisely why and distinguish it from test failures. Record focused/full totals: run, passed, failed, errors, skipped; analyze unexpected skips. For diff whitespace, attribute failures to current work or pre-existing files; fix only introduced whitespace and don't silently mutate unrelated sources.



\## 8 — Git discipline and acceptance



\- Work in a dedicated \*\*Phase 2 development branch\*\*; protect `main` and preserve provisional branch `work/pending-a17-a19-20261108` and all uncommitted state.

\- No destructive reset, clean, force-push, or overwrite existing work.

\- Keep separate logical commits for A17, A18, A19 and integration. Create an acceptance-labeled commit only if test and review gates have actually passed. If blocked, preserve work as explicitly \*\*provisional\*\* and report as such.

\- Do not merge to `main`, push to `main`, create/merge PR, or force-push.

\- Do not push any branch without user approval and pre-push secret/artifact audit.

\- No credentials, `.env`, DB, logs, build artifacts or caches in commits.



Maintain three separate status dimensions for each workstream:



1\. \*\*IMPLEMENTED\*\* — code exists;

2\. \*\*OFFLINE VERIFIED\*\* — offline tests actually executed/passed;

3\. \*\*WINDOWS NATIVE VERIFIED\*\* — actual native acceptance executed/passed where relevant.



\*\*Do not collapse these into a single PASS.\*\* A17/A19 code with unexecuted tests is not accepted; Cloud fake tests are not Windows native evidence.



\## 9 — Deliverables



1\. Reviewed implementation of the safe available A17/A18/A19 workstreams.

2\. Focused tests and meaningful cross-phase integration tests.

3\. Documentation and roadmap updated to reflect \*verified\* state.

4\. Reviewable Git diffs, separate commits only for verified components when branch conditions permit.

5\. Offline regression result with actual run counts and skips.

6\. Windows native and release acceptance checklist, explicitly pending until executed.

7\. Blocker inventory and exact next permissible action.



If a dependency is missing or a task cannot be run, complete independent safe work without claiming acceptance. Do not start live trading or EA bridge.



\## 10 — Final report template



```

AIOMQL PHASE 2 ENGINEERING REPORT



Environment:

\- OS:

\- executor (Windows local / Cloud Linux / other):

\- repository root:

\- branch:

\- HEAD before:

\- HEAD after:

\- worktree before/after:



Existing work:

\- A17 found (branch/commit/files):

\- A18 found:

\- A19 found (branch/commit/files):

\- seven pre-existing edits preserved:

\- pre-existing whitespace findings:



A17:

\- implementation:

\- focused tests (run/pass/fail/error/skip):

\- offline status (VERIFIED/PENDING):

\- Windows native status (VERIFIED/PENDING):

\- checkpoint advance with real MT5 unverified evidence:

\- commit (or provisional):



A18:

\- implementation:

\- ownership/lifecycle/health:

\- focused tests:

\- offline status:

\- Windows native status:

\- commit (or provisional):



A19:

\- manifest/provenance implementation:

\- focused tests:

\- offline status:

\- real Windows packaged release status:

\- commit (or provisional):



Integration:

\- tests:

\- results:



Full offline regression:

\- run:

\- passed:

\- failed:

\- errors:

\- skipped:

\- environment:



Safety:

\- real order\_send calls:

\- broker mutation calls:

\- broker write capability introduced:

\- secrets found:

\- checkpoint semantics preserved:



Git:

\- git diff --check:

\- working-tree status:

\- branches modified/pushed:

\- main modified:

\- PR created:



Remaining blockers:

\- ...

Next specific task:

\- ...



FINAL VERDICT:

\- PHASE 2 OFFLINE ACCEPTED / PARTIAL / BLOCKED

\- WINDOWS NATIVE ACCEPTANCE ACCEPTED / PENDING

```



\*\*Execution instruction:\*\* Continue autonomously through every safe available gate, but never fabricate environment access or test results. Stop at true blockers or approval gates and give an exact, evidence-based report.



