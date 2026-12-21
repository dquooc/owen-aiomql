# AIOMQL — A23.2: Fix Merge Blockers and Enable Offline CI

## 0. Mission and scope

Resolve the two confirmed merge blockers from A23.1, integrate the reviewed Windows offline CI proposal, and revalidate Phase 2 read-only release readiness. Do not merge until the release and review gates are demonstrably satisfied.

Repository: `DQuooc/owen-aiomql`

Existing GitHub PR: `#2` (`a20-phase2-release-integration` -> `main`)

Expected reviewed PR HEAD (must verify against GitHub): `99263d24e40270e849e461cf8be87d7d6418d688`

Expected previous `main` BASE (must re-check): `95d1b7f1ae1209e359770dcdfe99bf373d919801`

Existing offline CI proposal: local branch `review/a23-offline-ci`, commit `1190e57` (verify ancestry and contents; do not assume available or safe).

Known original primary working checkout: `E:\BLC\Dev_AI_MT5` with **seven pre-existing tracked edits and one untracked task specification**. These are user-owned. Preserve them byte-for-byte. Other existing A19.2/A19.3/A20 worktrees and artifacts must also not be destroyed.

**Non-negotiable broker safety:** AIOMQL Phase 2 remains strictly MT5 **READ-ONLY**. No native `order_send`, Buy/Sell, order/position modification, broker writes, auto-trading, retries, background trading workers, or live-money execution. Writes to a dedicated local SQLite test ledger are permitted. Do not use production ledgers for acceptance.

## 1. Environment and Git preflight

1. Inspect actual OS, repository roots, `git worktree list --porcelain`, current branch/HEAD, `git status --porcelain=v1`, remote refs, PR head/base, and applicable `AGENTS.md`.
2. Verify the A23.1 report, the two defect sites, and their existing tests before changing source.
3. Use a **new dedicated clean branch/worktree** based on the reviewed PR HEAD for fixes. Do not edit the original checkout's uncommitted content. Do not `reset --hard`, `clean`, `stash`, force-push, discard, rename, or delete any existing user work or release artifact.
4. If expected refs or CI proposal commit differ, report the discrepancy before integrating anything. Preserve accepted Phase 2 commit history; use new corrective commits, not rebasing/re-writing the nine accepted commits.
5. Keep the working tree clean after recording tested commits. Document exactly which files and commits changed.

## 2. P0 — Poison process-wide MT5 ownership on uncertain shutdown

Source: `src/aiomql_engine/mt5_readonly.py` near existing `shutdown()` and process-global `_SDK_OWNER`.

**Confirmed defect:** The original adapter releases its process-wide ownership lock in `finally` even if native SDK `shutdown()` raises. A second session can then initialize when the previous SDK connection's state is unknown.

**Required invariant:** An **unconfirmed shutdown** must never allow a subsequent MT5 session to reach native initialization in that process.

Implement a minimal, auditable fail-closed ownership protocol, e.g. `AVAILABLE / OWNED / POISONED`, protected by appropriate synchronization. A plain lock can work only if its lifetime and poisoned state are correctly controlled.

1. Confirmed successful shutdown releases ownership, so a new session may initialize normally.
2. Any failed, raised, interrupted, or otherwise **uncertain** native shutdown permanently poisons MT5 initialization for that process lifetime. Do not silently unlock, retry, reset, or infer success.
3. Native initialization may occur only after exclusive ownership is acquired and verified **not poisoned**; competing sessions must fail before calling SDK `initialize()`.
4. Any initialization attempt where SDK state may have been altered must be followed by confirmed native shutdown before returning ownership to available. If cleanup is uncertain, poison.
5. Failures **before** owning or touching native initialization must not shut down another session's native SDK or poison its ownership. Keep cleanup explicitly correlated to ownership/acquisition attempts.
6. Preserve all pre/post identity guards, terminal PID/path guards, bounded history fetches, no broker writers, sanitized exceptions, cancellation propagation, cleanup ordering, and idempotent repeated `shutdown()`.
7. A previously poisoned process must reject future adapter opens before native `initialize()`. Do not expose any public poison-reset escape hatch.
8. An exception during cleanup must not erase the primary startup/read failure; record a safe bounded cleanup diagnostic without leaking SDK paths, credentials, or secrets.
9. Avoid test-order contamination: test permanent poison paths in a **fresh subprocess** (or equivalently isolated process with no production state reset). Do not weaken the production poison guarantee just to make test fixtures reusable.

**Minimum regression cases:**
- Successful startup/shutdown allows a subsequent session.
- Native shutdown raises: original failure is sanitized and a second session's native `initialize()` count stays zero.
- Initialization fails, cleanup shutdown raises: ownership remains poisoned and no retry reaches native initialization.
- Failure prior to ownership never closes the winning session.
- Competing in-process sessions cannot initialize simultaneously.
- Repeated shutdown cannot unpoison a poisoned process.
- Cancellation, malformed identity, missing terminal, and connection failure retain fail-closed cleanup semantics.

## 3. P1 — Bind official packaged ledger source to the recorded Git commit

Sources: `tools/windows/build_engine.py`, `tools/windows/release_provenance.py`, integrated PyInstaller spec/build pipeline, and packaging tests.

**Confirmed defect:** Integrated build input discovery reads `*.py` from the checkout, while the clean-source check can ignore Git-ignored files. A malicious/unexpected ignored ledger module could enter the official bundle yet the manifest could still claim clean source provenance.

**Required invariant:** Each **project-owned Python source file included in the official release** must have an auditable, exact relationship to a tracked Git blob in the recorded source commit. No ignored/untracked or modified source should enter a clean-source official artifact.

Implement fail-closed source enumeration, validation, and staging (or a stronger equivalent):

1. Establish exact release source commit SHA and verify it equals the checked-out source tree expected for the build.
2. Enumerate the required, Git-tracked project-owned modules from that exact commit (`git ls-tree`/blob lookups or equivalent), not merely a glob of filesystem contents.
3. Before packaging, verify the relevant on-disk module set and bytes against committed Git blobs (or stage directly from verified blobs). In particular, ensure the **ledger package** loaded into PyInstaller cannot take an ignored/untracked `*.py` module that was absent from the recorded commit.
4. Reject extra ignored or untracked source modules within any packaging-discovered source tree, even when `git status` normally ignores them. Detect missing tracked modules, modified bytes, substitutions, and source/commit mismatches.
5. Make the verified module set the **actual packaging input**, not merely an audit performed on a different copy before build. Account for time-of-check/time-of-use risks, and never silently fall back to a checkout-wide recursive glob.
6. Keep release provenance accurate: SHA-256 every file in the full `onedir`, record source SHA, toolchain/dependency versions, and verify originals and distribution copies.
7. Preserve exclusion of secrets (`.env`, keys, credentials), local SQLite files, caches, development assets, and unrelated files. Do not delete unexpected files to make the build pass; abort safely with sanitized diagnostics.
8. Avoid shipping generated/staged source that cannot be tied to the Git commit. Ensure approved `MetaTrader5`/NumPy dependencies are treated as external pinned dependencies, not falsely claimed as project-owned Git blobs.
9. Keep both offline-only and integrated-read-only release profiles functioning, with proper separation and accurate provenance labels.

**Minimum regression cases:**
- Clean tracked-source packaging succeeds with exact module hashes.
- Inject ignored `ledger/evil.py` (or equivalent) and prove the official build fails **before artifact acceptance**.
- Inject a Git-untracked module and prove rejection.
- Modify tracked ledger module bytes and prove rejection.
- Remove tracked ledger module and prove rejection.
- Substitute source from another commit while claiming the reviewed SHA and prove rejection.
- Corrupt module staging or release manifest and prove verification failure.
- No credentials/database/artifacts are bundled.
- Validate the source audit protects the **real bundle input**, not only a test directory or documentation list.

## 4. Offline GitHub Actions CI

Inspect `.github/workflows/offline-tests.yml` from `review/a23-offline-ci` at `1190e57` and confirm its parent/ancestry against the reviewed PR history. Reuse/adapt the proposal if appropriate; do not blindly cherry-pick an unexpected commit.

CI requirements:
- Trigger on GitHub pull requests targeting `main` (optional `workflow_dispatch` for explicit repeat runs).
- Use a hosted Windows runner and a supported, explicitly selected Python version compatible with the offline suite.
- Execute `python -B -m unittest discover -s tests/offline -p "test_*.py" -v` (adjust path only if source requires it), with no MT5 terminal, native broker API initialization, credentials, or live access.
- Keep offline dependencies minimal and versioned as necessary; network-free/pip-free test step is preferred if supported.
- Broker writers, native `order_send`, live trading, and artifact publication are forbidden.
- Make CI failure visible; do not swallow test exit codes or misreport skipped tests as passes.
- Test the exact CI test command locally; **GitHub CI PASS requires a real GitHub run** and is not established by local simulation alone.

## 5. Test and safety verification

Run focused tests for P0, P1, packaging, source provenance, MT5 read-only adapter, lifecycle/ownership, cancellation/cleanup, recovery, source evidence, and SQLite checkpoint invariants. Run the entire available offline regression.

For all test suites report actual **run/pass/skip/failure/error** counts. The historical baseline is 800 run, 799 passed, one Windows symlink-permission skip; updated totals may change. Do not assume or fabricate counts.

Verify the following behavior remains intact:
- Offline startup does not import/connect to native MetaTrader5.
- Read-only connections are explicitly opted into, account/terminal identities checked, history bounded.
- Broker mutation and native `order_send` invocation counts remain zero.
- Reconciliation from `CALL_COMPLETED_UNVERIFIED` remains `INDETERMINATE / EVIDENCE_INSUFFICIENT` and recovery `PENDING_RECONCILIATION`.
- Checkpoint never advances for insufficient source evidence.
- SQLite replay/deduplication and restart durability remain intact.
- Original pre-existing user changes are byte-for-byte preserved.
- Committed changes pass `git diff --check`; distinguish checks on the clean review worktree from historical whitespace issues in the original checkout.
- No credentials, database files, or generated release artifacts are committed.

## 6. Rebuild and Windows native packaged acceptance

These P0/P1 changes affect release safety and provenance, so the accepted A19.3 integrated EXE should be classified as **HISTORICALLY ACCEPTED — SUPERSEDED FOR FUTURE RELEASE USE** once replacement acceptance is completed. Do not edit, replace, delete, or falsely relabel the original A19.2/A19.3 artifacts/hashes.

After committing and verifying source fixes in a clean, attributable release worktree:
1. Rebuild both relevant profiles as required (especially the integrated `onedir`) using Python 3.13.18 and pinned PyInstaller/SDK dependencies where available; record actual versions and source SHA.
2. Verify every file SHA-256 in the full original and distribution-copy manifests; ensure the project-owned source set is exactly tied to the release commit.
3. Run packaged EXE offline smoke, including fail-closed unsafe option cases.
4. Execute **packaged** bounded one-shot native read-only smoke using the operator-opened and authenticated *demo* MT5 terminal, an explicit verified terminal PID, and a dedicated acceptance SQLite ledger **only when the operator's process-scoped approval and prerequisites are present**. Do not fabricate acceptance, attempt live-account testing, or auto-provision a production ledger/account.
5. Validate one guarded bounded history query per attempt; duplicate replay and durable restart; no unjustified reconciliation approval or checkpoint advancement; clean shutdown; zero broker mutations.
6. If demo terminal/authorization is absent, mark packaged native acceptance **PENDING** and report it as an outstanding release gate. Offline results alone cannot justify integrated-bundle acceptance.

The original A19.3 source commit is `9cdbe55bacaa513b2f2efbaae075276acbb5bdaf`, its EXE hash is `9be612b4488bc42037c782f621c374163c0af95e863b2fcfa04d024e836f0bc8`, and it validated 129 files. Do **not** copy those values into a new release report as though they describe the rebuilt artifact.

## 7. Git/PR approval gates

- Implement and commit minimal corrective changes on a **separate review branch/worktree** with clear P0, P1 and CI commit attribution.
- Do not rewrite, squash, or rebase away the nine previously accepted Phase 2 commits.
- Do not push or update PR #2 automatically. Request explicit authorization for the exact remote update after fixes are reviewed.
- Do not merge PR #2 into `main`, force-push, tag, publish artifacts, delete worktrees/branches, or alter existing accepted release binaries.
- If a blocking defect cannot be fixed safely, stop, keep PR #2 open/unmerged, and provide the smallest reproducible failing test plus options.

## 8. Required final report

Return a self-contained report with the following sections:

```text
A23.2 MERGE BLOCKERS FIXED / BLOCKED

Environment and Git:
- Windows/Python/toolchain:
- Clean fix worktree path:
- Fix branch and exact HEAD SHA:
- PR #2 remote HEAD/base verified:
- Original seven edits + untracked specification preserved:

P0 ownership:
- Defect and fix summary:
- Poison semantics and uncertainty handling:
- Isolated-subprocess negative tests and counts:

P1 packaging provenance:
- Actual packaged source enumeration/verification mechanism:
- Tracked blob hashes/staging:
- Ignored/untracked injection tests and counts:

Offline CI:
- Workflow commit and ancestry verification:
- Local CI command and result:
- Actual GitHub workflow run status (NOT RUN until run on GitHub):

Regression:
- Focused run/pass/skip/fail/error:
- Full offline run/pass/skip/fail/error:
- git diff --check:
- Broker mutations/order_send:
- Reconciliation/checkpoint invariants:

Release:
- Previous A19.3 artifact status:
- New release source SHA:
- New EXE location/hash:
- Original and copied manifest checks:
- Packaged offline smoke:
- Packaged MT5-demo read-only smoke PASS / PENDING (with actual evidence):

Integration:
- New corrective commit SHAs:
- Exact proposed PR #2 update:
- Unresolved blockers:
- MERGE READY / BLOCKED (do not claim readiness if safety, CI, or native release gates remain open):

NO PUSH / NO MERGE / NO TAG / NO PUBLISH unless separately authorized.
```

**Execution direction:** Work autonomously within these constraints. Make best effort to complete source fixes, tests, local CI and build now. If a native, remote or permission gate is unavailable, preserve current changes, report precisely which gate remains and stop without bypassing it.
