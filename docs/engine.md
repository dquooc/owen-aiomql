# Engine bootstrap

The A5–A12 sections below record their original implementation/Cloud stages.
A8–A9 add the explicit startup gate and non-live runtime boundary, without
activating a connection. Later Windows artifact and A10 read-only acceptance
are recorded in the local release section below.

The SDK-independent composition root is `aiomql_engine.main() -> int`, also
available through `python -m aiomql_engine` when `src` is on the Python import
path. No executable build, console-script registration or packaging choice is
made yet. The existing `aiomql` package eagerly imports SDK-dependent trading
modules; this independent root preserves that library's import/API behavior.

A5 provides a synchronous `run_engine() -> int` boundary with a successful empty
bootstrap. It owns no event loop, starts no tasks, and can be called from an
already running loop without nesting asyncio.run. main preserves runner status,
maps KeyboardInterrupt to 130, and lets internal exceptions/cancellation propagate.
Import does not bootstrap, load the SDK, read config, access credentials, connect,
create files, run recovery or advance checkpoints. Later phases wire bootstrap
configuration/logging; trading and runtime startup are outside A5.

## A6 bootstrap configuration

`EngineConfig` in `aiomql_engine.config` is frozen/slotted, with lexical Path
validation and strict enum/bool/nonnegative timedelta domains. It does not replace
the trading library's mutable account/state/store `aiomql.core.Config`, nor does
it instantiate it. No credentials are stored or requested. The path is omitted
from repr; validation messages do not echo supplied environment values.

`load_config(environ=None)` reads explicit `AIOMQL_ENGINE_` names only:

| Suffix | Default | Accepted environment value |
| --- | --- | --- |
| MODE | offline | offline, read_only |
| DATABASE_PATH | aiomql.sqlite3 | Nonblank file path, without NUL; no filesystem probing |
| LOG_LEVEL | INFO | DEBUG, INFO, WARNING, ERROR, CRITICAL |
| MT5_ENABLED | false | true, false |
| RECOVERY_ENABLED | false | true, false |
| RECOVERY_OVERLAP_MS | 0 | Nonnegative ASCII integer milliseconds |
| DRY_RUN / READ_ONLY | true | true (false is unsupported by current bootstrap) |
| LIVE_TRADING_ENABLED / ORDER_SUBMISSION_ENABLED | false | false (true is unsupported) |

Parsing is case-sensitive and distinguishes unset from malformed/empty. Unknown
environment names are ignored; there is no environment dump, mutation, .env
parser, config-file write, or credential lookup. Duration/path/enum/bool failures
raise without secret values. Static defaults are separate from parsing/validation.

`run_engine(config=None)` loads settings once, or uses an explicitly supplied
EngineConfig. MT5/recovery flags are requests for future wiring and perform no
work in A6: no file/database is created, no session/recovery/checkpoint starts.
This configuration domain restriction is not A8 startup safety implementation.

## A7 engine logging

The composition root now loads/validates config, calls
`configure_logging(LogLevel, stream=None)`, emits
`engine bootstrap initialized mode=<enum value>`, then returns 0. This does not
claim MT5 connection or readiness for trading. Unexpected configuration/logging
setup failures propagate; KeyboardInterrupt remains exit 130.

The standard-library console handler belongs only to the `aiomql_engine` logger
hierarchy, with `LEVEL logger.name message` format and no timestamp/clock read.
Child/module loggers inherit it. Root and trading-library loggers are untouched;
propagation from the engine to root is disabled. A short configuration lock makes
repeated setup reuse one owned handler, update stream/level and avoid duplication.
User-attached handlers are preserved and remain their owner's responsibility.
Import does not add handlers or configure any logger.

Startup logs only a fixed message and validated mode; they never log config repr,
database paths, arbitrary environment input or credential objects. There are no
credential fields in EngineConfig, no .env reads, no generic redaction framework,
file handler/rotation, remote logs or runtime recovery/trading wiring.

Run source bootstrap from the repository root without installing the trading SDK:

```sh
PYTHONPATH=src python -B -m aiomql_engine
```

PowerShell equivalent: set `$env:PYTHONPATH = 'src'` for the current shell, then
`python -B -m aiomql_engine`. No database/session/checkpoint work is performed.
Focused suites are `test_engine_entrypoint.py`, `test_engine_config.py`, and
`test_engine_logging.py`. Linux Cloud verification does not replace Windows
acceptance. A8 Startup Safety is not implemented by these bootstrap stages.

Cloud verification for A5–A7: 24 focused engine tests and 660/660 full offline
tests pass with Python 3.13 (24 added to the user-reported Windows baseline of
636 tests). The full offline run used local event-loop wakeup sockets outside the
sandbox, with a 45-second bound; no test was skipped. This is Cloud implementation
validation, and Windows acceptance remains required. No runtime work or packaging
is implied by a successful bootstrap exit.

## A8 startup safety

`evaluate_startup_safety(EngineConfig) -> StartupSafetyDecision` is pure: no
environment reads, normalization, filesystem, SDK, recovery, checkpoint or task
access. The frozen/slotted decision has explicit bool capabilities for offline
runtime, future MT5 connection/read-only access, recovery, order submission and
live trading, plus dry-run/read-only flags. It is not a live authorization token.

Default startup permits offline dry-run/read-only bootstrap and denies connection,
recovery and all broker writes. Offline plus MT5 enabled raises StartupSafetyError.
Recovery requests are rejected because recovery startup wiring does not exist.
Trading/order flags or disabled dry-run/read-only are rejected, even for malformed
config instances that bypassed A6 validation. Values/credentials are never echoed.
Config is neither mutated nor silently repaired.

A READ_ONLY mode config with MT5 enabled can represent future connection and
read-only access permissions while still forbidding broker writes. Evaluating or
logging these permissions does not connect; A10 is explicitly out of scope here.
Startup loads config, configures logging, evaluates safety exactly once, logs only
safe mode/capability fields and returns. A rejected gate propagates without a
success message. Import remains inert. There is no startup recovery or checkpoint
advancement. These capabilities do not modify the independent trading library.

## A9 dry-run execution boundary

`build_runtime(StartupSafetyDecision) -> EngineRuntime` revalidates the decision
and produces immutable `BrokerWritePolicy` and `BrokerWriteBarrier` objects.
The composition root builds this handle exactly once after the gate. It starts
no runtime loop, read adapter, recovery, database or checkpoint work. Public
main/run_engine still return exit status, not a trading/session handle.

The engine's single mutation seam is async `BrokerWriteBarrier.submit(request)`.
Existing library inspection shows market/new orders and position closes use DEAL,
pending orders use PENDING, changes use MODIFY/SLTP, cancellations use REMOVE, and
close-by uses CLOSE_BY. Those request shapes all reach the same engine barrier;
it denies every request, including unknown shapes, before inspecting request data
or accessing an adapter. Denial raises BrokerWriteDeniedError and returns no fake
success, ticket or broker result. No native mutation function is invoked.

The process default runtime binds no writer at all. An optional opaque writer
can be supplied directly to the barrier for composition tests/future integration;
its repr is hidden and A9 contains no call to it. Even a malformed future policy
cannot activate a live execution branch: live activation is not implemented.
Repeated denial does not mutate inputs, runtime objects or adapter state.

Policy permits local computation/planning/logging; it does not execute arbitrary
callbacks or label them safe. Local database work retains its existing subsystem
contracts. Read adapter passthrough is intentionally not supplied before A10.
Recovery/checkpoint execution is never implied by dry-run or runtime construction.

The barrier is an engine application boundary, not a Python security sandbox.
Future engine wiring must route every broker mutation through this seam and must
not expose an unguarded legacy trader/SDK. Direct use of the existing trading
library outside the engine is unchanged, as are its tests and live test behavior.

Focused suites `test_engine_safety.py` and `test_engine_dry_run.py` cover pure
capabilities, contradictory/malformed requests, future read-only permissions,
exact startup ordering, zero adapter calls, immutable policy, repeated denial,
secret-safe diagnostics and no runtime activation. Windows acceptance is required.
A10 MT5 Read-only Smoke is not implemented or executed in Cloud.

A8–A9 Cloud verification passes 40 focused engine tests and all 676 offline tests,
without skips or timeout (16 added to the A7 suite). Full offline concurrency
verification used local event-loop wakeup sockets outside the sandbox with a
45-second bound. Legacy `src/aiomql` and live tests are unchanged. This remains
Cloud implementation validation; Windows acceptance is required before A10.

## A11 explicit offline runtime composition

`compose_runtime(config=None) -> EngineRuntime` is the single composition root:
load/validate config, configure engine logging, evaluate startup safety, build the
existing runtime/policy/barrier, emit safe capability fields, return the handle.
Construction is explicit and isolated per call; no service locator, runtime
singleton, source, repository, database or RecoveryManager is created.

`run_engine(config=None)` owns `runtime.run()` and a finally-protected
`runtime.shutdown()`. Status is preserved; exceptions/cancellation propagate;
main still maps KeyboardInterrupt to 130. If startup logging raises after the
runtime was constructed, composition shuts it down before propagating the error.
Explicit callers of compose_runtime own the same run/shutdown pair themselves.

The current runtime has no active services/resources: run completes synchronously
with 0, and shutdown is a repeatable no-op. Repeated runs are resource-free and
do not change the write barrier. No event loop, background worker or daemon is
invented. The console logger belongs to the composition root, not runtime cleanup.
Existing policy/barrier fields and construction remain backward compatible.

Recovery-disabled startup does not build recovery dependencies. Recovery-enabled
startup remains unsupported and fails at safety before dependency construction.
Read-only MT5 permission still does not connect. A11 did not validate A10 or
supply live read adapters or general/live runtime activation. The later explicit
Windows A10 smoke is recorded separately below.

## A12 Windows packaging preparation

The prepared launcher and OS-guarded build command are documented in
[tools/windows/README.md](../tools/windows/README.md). The target is
`AIOMQL_Engine.exe`, using a pinned, separate PyInstaller dependency and an onedir
console bundle of the current offline bootstrap only. No additional package data,
credential/config/database files, live SDK or runtime hooks are included.

Binary build was not performed in A12; it required the later Windows A13 work.
Cloud checks covered only structure, syntax, import safety, OS/Python guards and
mocked command/status contracts. A12 did not change project dependencies/lockfile
or establish A10 acceptance. Successful offline composition does not establish
MT5 connectivity or acceptance.

A11–A12 Cloud validation adds 8 runtime-lifecycle and 9 packaging-contract tests.
All 57 focused engine tests and 693/693 full offline tests pass with Python 3.13,
without skips/timeouts. Full concurrency verification uses local asyncio wakeup
sockets outside the sandbox with a 45-second bound. At that Cloud stage Windows
runtime/binary acceptance was outstanding; no A13 build or deployment was
performed by those checks.

## Windows local release record (2026-11-03)

The existing Windows artifact is
`dist\AIOMQL_Engine\AIOMQL_Engine.exe` (1767518 bytes; LastWriteTime
`2026-11-03 01:01:04`, Asia/Saigon). Its SHA256 and full release record are in
[the Windows packaging/release document](../tools/windows/README.md#local-release-record-2026-11-03).
**build commit chưa xác minh**: existing records do not bind the binary to a
source commit. A packaging-preparation, acceptance, or current checkout commit
must not be substituted for build provenance.

Distribute the entire onedir directory `dist\AIOMQL_Engine\`, including its
`_internal\` dependencies; distributing only the EXE is incomplete. The artifact
remains an offline bootstrap with trading/order submission disabled. Its presence
and checksum do not establish a packaged MT5 connection or automatic recovery.

A10 is **ACCEPTED in the bounded live read-only scope**: **2/2 live PASS**,
**702/702 pre-live and 702/702 post-live offline PASS**, all exit 0. Actual-batch
assurance remains `CALL_COMPLETED_UNVERIFIED`; reconciliation remains
`INDETERMINATE / EVIDENCE_INSUFFICIENT`, recovery remains
`PENDING_RECONCILIATION`, and the checkpoint is unchanged with zero advancement.
Broker writes and order/position mutations are **0**. This is the previously
completed explicit source-level smoke, not new runtime wiring or a binary live
test. No rebuild, live run, or runtime change accompanies this documentation
update. See [the handover](../AIOMQL_CODEX_HANDOVER.md#17-a10--mt5-read-only-smoke--accepted)
for the accepted evidence.

## A16 engine-owned read-only session

A16 extends the earlier bootstrap stages above with a real session seam. Fake-SDK
implementation validation and the separate Windows native read-only acceptance
below have passed. The A10 acceptance and existing binary record remain historical
evidence for their original scope; they were not substituted for A16 validation.

`aiomql_engine.mt5_readonly.MT5ReadOnlySession` implements the existing
`aiomql.ledger.source.MetaTraderHistoryClient` structurally: async
`account_info()` and keyword-only `history_deals_get(date_from=..., date_to=...)`.
It also exposes async `terminal_info()` and synchronous `open()` / `shutdown()`.
Account/terminal results are minimal immutable engine snapshots. History retains
raw SDK records for the existing source/normalizer/ingestor; A16 adds no evidence
model, account registration, ledger wiring, or reconciliation policy.

`compose_runtime(config, session_factory=...)` evaluates the existing safety gate,
requires an explicit expected account binding, then constructs the injected
`ReadOnlySession`. Construction does not load or initialize the SDK. Only
`runtime.run()` opens it. `run_engine(config, session_factory=...)` owns the
run/finally-shutdown pair and does not fetch history. Explicit composition callers
own the same lifecycle and may issue bounded reads between run and shutdown.
Offline composition never invokes the session factory. Recovery remains rejected.

The default loader imports `MetaTrader5` only inside explicit session open. The
session binds only initialize/account/terminal/history/shutdown callables; it
exposes no SDK facade, login/account-switch operation, arbitrary attribute
forwarding or broker writer. It uses the terminal's existing authentication;
configure/sign in to the intended terminal separately. No credentials, `.env`
loader or credential fallback is introduced.

Additional EngineConfig / explicit `AIOMQL_ENGINE_` environment settings:

| Suffix | Default | Contract |
| --- | --- | --- |
| MT5_EXPECTED_LOGIN | unset | Positive integer; required before MT5 session construction |
| MT5_EXPECTED_SERVER | unset | Exact nonblank server identity; required before construction |
| MT5_TIMEOUT_MS | 10000 | Positive initialization timeout, at most 2147483647 ms |
| MT5_MAX_HISTORY_DAYS | 7 | Positive maximum duration per history request, at most 999999999 days |

Connectivity still requires `MODE=read_only`, `MT5_ENABLED=true`,
`DRY_RUN=true`, `READ_ONLY=true`, with trading/order submission/recovery disabled.
Identity settings are excluded from config repr and startup logs. Startup logs
describe requested capabilities, not proof that connection has succeeded.

Open validates account login/server and terminal.connected. Every bounded history
read validates aware ordered UTC endpoints (preserving microseconds), enforces the
configured duration limit, checks account and terminal before the SDK call, then
checks account again before returning the batch. A mismatch discards the batch and
closes the session. Empty history is valid; None is a failure. Source collection
and record validation remain in MetaTraderDealHistorySource and DealIngestor.
Real source assurance stays `CALL_COMPLETED_UNVERIFIED`.

Open is idempotent while active; shutdown is idempotent and permanently closes the
session. Each initialization attempt has at most one native shutdown attempt,
including failed initialization, startup verification failure and read errors.
SDK exceptions are replaced by fixed diagnostics; cancellation/KeyboardInterrupt
propagate after cleanup. A shutdown failure closes the local handle and is not
retried; if cleanup fails during another error, the original error is preserved.

Native SDK calls are synchronous, including those behind async read signatures.
A session lock serializes native operations; there is no worker, service loop,
scheduler, automatic retry or recovery. Cancellation is checked before reads;
an in-flight native call cannot be interrupted, and the configured initialization
timeout is not a history timeout. Callers must use finally-protected shutdown.
Session locks do not coordinate separate sessions/processes or prevent external
terminal account switching (including A -> B -> A). This remains an application
read-only boundary, not a Python security sandbox or history-completeness proof.

Offline verification uses `tests/offline/test_engine_mt5_readonly.py` with fake SDK
mutation traps and existing engine/source contracts. The A10 local safety probe
now injects an inert read session so it continues to test capability/denial without
native SDK access. The obsolete packaging test requiring the old phrase
`NOT accepted` was removed; executable build/launcher contracts remain covered.

A16 does not change the build script's SDK exclusion or implement persistent
recovery, production SQLite composition, monitoring, packaging, or trading.

### A16 Windows native acceptance — 2026-11-03

**ACCEPTED for explicit bounded read-only sessions through engine composition.**
Executed in `E:\BLC\Dev_AI_MT5` with `.venv\Scripts\python.exe`, Python 3.13.18
and MetaTrader5 distribution 5.0.5640. Base HEAD remained `581b48b`; A16 source was
uncommitted. No commit, push, rebuild, account login/switch or credential loading
was performed. Opt-in and engine settings were scoped to a fresh child process.

`tools/windows/accept_a16_readonly.py` exercised the actual default
`compose_runtime -> MT5ReadOnlySession -> runtime.run -> shutdown` path. A narrow
instrumentation facade forwarded only native initialize, account/terminal reads,
history and shutdown. The SDK importer was traced, with a process-local native
writer tripwire installed but never invoked. Offline/default startup did not load
the SDK; read-only composition remained lazy until runtime.run. The currently
authenticated terminal was verified as demo without printing account identity.

Observed positive native attempt:

```text
runtime result = 0
initialize PASS; terminal connected PASS
pre-fetch expected-account guard PASS
UTC request: 2026-10-27T03:47:23.814628+00:00
          -> 2026-11-03T03:47:23.814628+00:00
configured limit = 7 days; actual window = 7 days
native history calls = 1; result not None; retrieved deals = 1
post-fetch expected-account guard PASS
shutdown PASS; repeated cleanup idempotent
closed session read rejected without another native call
```

Three invalid/unbounded/reversed history requests were rejected before any native
history call. A second native attempt changed only the expected identity; the
same actual demo account was observed and rejected by the A16 adapter before
history. No account switch was attempted. Across both attempts, native initialize
calls were 2, shutdown calls were 2, and no connection remained owned by the
runner. Disconnected/missing terminal cases were checked safely with fake SDKs.

```text
native order_send calls = 0
broker mutation calls = 0
order mutations = 0
position mutations = 0
writer tripwire attempts = 0
```

Source A16 files and all 865 pre-existing SQLite files were checksum-identical
immediately before/after the native run. No ledger/recovery path was activated.
Existing source assurance stays CALL_COMPLETED_UNVERIFIED; this acceptance makes
no claim of complete history, checkpoint completion, packaged runtime readiness,
or trading capability.

Pre-review confirmed the removed packaging test checked prose strings only,
including obsolete `NOT accepted` wording. Runtime, write-barrier, SDK exclusion,
launcher and build contracts remain covered; no behavioral replacement was needed.

Verification: **31/31 focused A16 PASS**, **2/2 runner fake-contract PASS**, native
acceptance runner **exit 0**, and post-native full offline **734/734 PASS**, no
skips, 12.360s, exit 0. The two added runner tests cover successful one-fetch
composition/negative identity/cleanup and a non-demo rejection before history.
`git diff --check` passed. Native testing did not execute the old A10 live suite
or unrestricted pytest discovery.

## A17 one-shot read-only recovery

A17 extends the accepted A16 session with one explicitly requested recovery into
an existing durable SQLite ledger. Windows source-level A17 acceptance passed on
MetaQuotes-Demo. See the [accepted release record](windows_release_provenance.md#accepted-phase-2-release-record).

Defaults remain offline, MT5 disabled and recovery disabled. `database_path` now
defaults to `None`, so an omitted path cannot silently select a fallback ledger.
With recovery enabled, the startup gate requires read-only mode, MT5 enabled,
dry-run/read-only true, trading/order submission false, explicit expected MT5
login/server, an explicit durable database path and a broker namespace. Overlap
must be nonnegative and no larger than the configured A16 history limit.

Additional explicit `AIOMQL_ENGINE_` settings:

| Suffix | Default | Contract |
| --- | --- | --- |
| DATABASE_PATH | unset | Existing ledger file; no temporary/fallback database or parent creation by the engine |
| RECOVERY_BROKER_NAMESPACE | unset | Explicit namespace bound to the expected terminal/broker configuration |
| RECOVERY_BOOTSTRAP_START | unset | ISO-8601 aware datetime, canonicalized to UTC; required by the existing planner when no checkpoint exists |

The existing `RECOVERY_ENABLED`, `RECOVERY_OVERLAP_MS`, and A16 identity/history
limit settings retain their meanings. Unknown accounts fail closed. Account
provisioning remains a separate action using existing repository APIs; engine
composition never registers accounts, creates UUIDs or switches terminal accounts.

`compose_runtime(..., repository_factory=None, recovery_clock=None)` accepts
optional test seams in addition to `session_factory`. After the pure safety gate,
`OneShotRecovery` resolves the explicit existing file, opens the accepted
SQLiteDealRepository and resolves its registered AccountRef by configured
namespace/server/login. Repository account identity must match the configuration.
The session is constructed only after that lookup succeeds. There is no clock
capture, source fetch, ingestion or recovery execution during composition.
The caller owns finally-protected shutdown, as with A16.

`aiomql_engine.ledger_api.load_ledger()` uses the isolated-package pattern already
used in A10 to load the original `src/aiomql/ledger/` code without executing the
legacy `aiomql` trading root. Loading is lazy and cached under one private engine
namespace, with cleanup on import failure. This is not a second ledger
implementation: normalization, repository, planner, manager and evaluator source
remain unchanged. All A17 ledger objects use this single namespace's types and
coordinator. Do not mix model instances independently loaded under another package
name; persisted account UUIDs/data retain the existing schema and semantics.
This source-level loading does not establish frozen-bundle packaging support.

`runtime.run()` executes one requested recovery on a foreground event loop. A
caller already running an event loop uses `await runtime.run_async()`; the sync
recovery path rejects nested-loop use before native work and closes its ledger.
The ordinary offline/A16-only sync paths still do not own an event loop.
Reusing the same recovery runtime is rejected; an explicit replay requires a new
composition. No scheduler, periodic task, worker or automatic retry is introduced.

Execution uses the A16 session and the existing MetaTraderDealHistorySource,
DealIngestor and RecoveryManager. The manager captures one horizon and prepares
once. A bounded ingestion seam validates that exact planned range before calling
the existing ingestor/source: an oversized range is rejected, never clamped,
chunked, substituted with bootstrap bounds or silently advanced. Missing/future
bootstrap and invalid checkpoint ranges fail under the existing planner. A16
also retains its own native history guards/limit. Ledger/config identity checks
and native pre/post account guards all remain required.

Runtime exposes:

- `recovery_status`: NOT_REQUESTED, REQUESTED, PENDING_RECONCILIATION, FAILED, or
  COMPLETED according to actual execution/accepted manager outcome.
- `recovery_result`: the original RecoveryResult, or None when no result exists.
- `recovery_assurance`: the actual ingestion evidence assurance, or None if no
  guarded batch evidence was produced; it is never inferred from success/counts.

For a clean current MT5 batch the unchanged chain is
`CALL_COMPLETED_UNVERIFIED -> INDETERMINATE / EVIDENCE_INSUFFICIENT ->
PENDING_RECONCILIATION`, with identical checkpoint before/after. A preserved
conflict still yields the existing REJECTED / CONFLICT_PRESENT and FAILED outcome.
There is no policy change to force APPROVED or checkpoint completion.
The sync exit status is 0 for pending/not-requested and 1 for an actual failed
RecoveryResult; operational failures/cancellation propagate after cleanup.
Safe run_engine status logs distinguish pending from failed and contain no config,
path, account identity or arbitrary error dumps.

`run_engine` closes repository and session in finally on success or failure.
Explicit composition callers must also always call shutdown. Repository close is
idempotent, including startup failure and cancellation; session cleanup is attempted
even if repository cleanup raises. Earlier per-record commits survive failures
according to the existing ledger contract. Fresh composition/reopen preserves
duplicates and conflict observations without inventing a checkpoint.

Focused fake-SDK tests are in `tests/offline/test_engine_recovery.py`, including
real SQLite reopen/replay, exact bounds/horizon/fetch count, absence of checkpoint
advancement, startup/storage/cancellation cleanup, source assurance, status logging
and isolated imports. They never connect to native MT5. A separate opt-in
Windows native runner in `tools/windows/accept_a17_readonly.py` verifies the
same read-only contract against a dedicated demo ledger. This release requires
no production database migration.

Phase 2 verification on 2026-11-28 used Windows Python 3.13.18. All 35 focused
A17 tests and all 525 focused ledger tests passed. The provisional source is in
`c4c7322`. Phase 2 tests also confirm that cleanup preserves the original
startup or reconciliation failure and that earlier committed deals remain
durable. The later Windows runs confirmed one bounded fetch per attempt,
durable duplicate replay and no checkpoint advancement.

## A18 explicit runtime lifecycle and health

Compose a fresh runtime for each invocation. Call `run()` from synchronous
code or `await run_async()` for recovery from an existing event loop. A runtime
starts in `CREATED`, enters `STARTING` during startup and reports `RUNNING` once
startup succeeds. A failed recovery result reports `DEGRADED` and retains its
existing return code. An operational exception or cancellation releases owned
resources and reports `FAILED`. Explicit shutdown passes through `STOPPING`
to `STOPPED`, or to `FAILED` if cleanup raises. Shutdown is idempotent and any
new run after leaving `CREATED` raises `RuntimeLifecycleError`.

Each runtime owns its repository and its session. A supplied factory must
return an exclusively owned session. The native adapter allows one engine-owned
MT5 session per process. A competing runtime fails before native initialization
and cannot shut down the owner. Shutdown rejects an active runtime operation.
Native SDK calls execute synchronously on the calling thread. An asyncio
cancellation is delivered when control returns to a cancellation point. No
worker, retry, reconnect, or polling is started. Coordination with another
process or legacy SDK client requires external isolation.

`runtime.health_snapshot()` returns an immutable `RuntimeHealth` value without
I/O. Connection status is the last known session status, with `None` for an
unknown state. The UTC timestamps record entry into the bounded history source
and its successful return. Later ingestion guards, storage and reconciliation
have their own outcomes. The snapshot carries only a fixed error category. It
reports `NOT_ATTEMPTED` when reconciliation produced no result because it was
skipped, and `UNKNOWN` if the downstream operation raised after source evidence
was produced. `checkpoint_known` distinguishes an unavailable boundary from a
known absence of a checkpoint. A completed-through value comes from the ledger
result and survives shutdown in the snapshot.

All 41 focused runtime and read-only session tests passed. An integration test
also observed one guarded fetch, `INDETERMINATE` reconciliation, and an
unchanged pre-existing checkpoint after reopening SQLite. The full offline
suite at that stage ran 795 tests, with 794 passes and one skip because Windows
did not permit creating a symlink. The subsequent native A17/A18 runs passed
lifecycle, health, account guards and deterministic shutdown.

## Phase 2 Windows acceptance checklist

- Use a connected, already authenticated Windows MT5 demo terminal and a
  dedicated `a17_acceptance.sqlite3` inside the project with a pre-registered
  matching account and no checkpoint. Supply explicit read-only recovery
  settings and opt in only for the runner process as documented in
  [Windows tooling](../tools/windows/README.md#phase-2-source-level-native-acceptance).
- Run `python -B tools/windows/accept_a17_readonly.py`. Confirm one bounded
  history fetch, the expected account guards, an indeterminate result, an
  unchanged checkpoint, and a stopped and disconnected runtime. The sanitized
  report must record zero native writes and zero trapped mutation attempts.
- Verify the full `onedir` distribution and sidecar, then run the default offline
  smoke. For the integrated profile, run the bounded replay from the executable
  against the selected demo terminal. Consult the accepted evidence and
  [release provenance procedure](windows_release_provenance.md).

## A26 engine supervisor

Use one `EngineSupervisor` per lifecycle. Construction has no runtime side
effects. `start()` composes the engine through the existing startup gate and
runs any explicitly configured one-shot recovery. The default supervisor uses
`EngineConfig()` and stays offline, regardless of environment settings. Supply
an explicit `EngineConfig` to open MT5. A caller that uses environment-based
configuration must call `load_config()` explicitly and pass the result.

```python
from aiomql_engine import EngineSupervisor

supervisor = EngineSupervisor()
try:
    status = supervisor.start()
    if status == 0:
        health = supervisor.health_snapshot()
finally:
    supervisor.request_shutdown()

final_health = supervisor.wait_for_shutdown(timeout=0)
events = supervisor.events()
```

On an existing asyncio loop, await `start_async()`. The caller owns the
operation. The supervisor creates no worker, periodic task, or retry. Either
start API may be used only once. The CLI and the direct `EngineRuntime` APIs
remain available.

| State | Legal next states | Meaning |
| --- | --- | --- |
| `CREATED` | `STARTING`, `STOPPING` | No runtime has been created |
| `STARTING` | `RUNNING`, `DEGRADED`, `FAILED` | Composition, native open, or explicitly requested one-shot recovery is in progress |
| `RUNNING` | `STOPPING` | The explicit start returned success |
| `DEGRADED` | `STOPPING` | Recovery returned a failure result without raising |
| `STOPPING` | `STOPPED`, `FAILED` | The lifecycle owner is closing resources |
| `STOPPED`, `FAILED` | Terminal | Waiters can retrieve the final snapshot |

A shutdown request made during startup or recovery records `REQUESTED`. The
start caller drains that operation and then shuts down. Shutdown requests when
idle perform cleanup synchronously. Repeated requests during cleanup or after a
terminal state are idempotent. A request before start closes the supervisor
without creating a runtime. A waiter can use `wait_for_shutdown(timeout)`
from another thread, or call it after the operation unwinds. It returns
`None` on timeout. The thread executing the active operation may check
with `timeout=0`, but cannot block waiting for itself.

Native calls are synchronous. Cancellation is observed when the caller
regains control and never closes the SDK during an active native call. The
supervisor preserves task cancellation and keyboard interrupts while
sanitizing operational exceptions. `SupervisorOperationError.category`
identifies bounded categories such as `ACCOUNT_UNVERIFIED`,
`TERMINAL_UNAVAILABLE`, `SDK_INITIALIZATION`, `OWNERSHIP_UNAVAILABLE`,
`READ`, `RECOVERY`, `STORAGE`, and `SHUTDOWN`. The snapshot can show
`FAILED` with `CONFIRMED` cleanup when an operation failed but its resources
were released. `UNCONFIRMED` records uncertain cleanup. `UNKNOWN` means
no runtime cleanup status was available, such as after a composition error.
An unconfirmed native shutdown still poisons process-wide MT5 ownership.

Snapshots and events are immutable local observations. Reading them never
calls MT5 or opens SQLite. The runtime state can be `RUNNING` during explicit
recovery while the supervisor is still `STARTING`. Connection status reports
the last observed read-only session state and can become stale. Read timestamps
are recorded by the bounded history source. A source read can succeed even
when subsequent ingestion or reconciliation fails. The last successful
lifecycle operation records completed start or shutdown separately.

Recovery outcome, reconciliation, and checkpoint are independent fields.
`PENDING_RECONCILIATION` can coexist with `RUNNING`, and a connection
alone gives no reconciliation approval. Checkpoint status distinguishes
`NOT_ATTEMPTED`, `UNKNOWN`, `ABSENT`, and `PRESENT`. A missing
`checkpoint_advanced` value means recovery did not return enough evidence
to report advancement. The supervisor never advances a checkpoint itself.

`events()` exposes the finite lifetime transition sequence with UTC
timestamps and bounded metadata. Events include only kind, state, and a
fixed error category. They contain no account identity, raw SDK diagnostics,
credentials, or paths. The history is process-local and is discarded with
the supervisor.

For persistent A26 lifecycle evidence, see the [A31 operational event journal](operational_journal.md).

## A41 operational monitoring

The optional [operational monitoring API](operational_monitoring.md) aggregates
explicit supervisor snapshots and already-read journal events into immutable,
sanitized JSON-compatible reports. It performs no acquisition or background work
and does not participate in startup, readiness or recovery decisions.
