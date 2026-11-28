# Windows release provenance

The Phase 2 release has two accepted Windows profiles. A19.2 delivers the
offline-only bootstrap. A19.3 includes the MT5 SDK for explicitly enabled
read-only recovery. A19.1 introduced the manifest and full bundle verifier
used by both builds. See the [accepted release record](#accepted-phase-2-release-record)
for source commits, artifact hashes and validation results.

## Official and development builds

The default `tools/windows/build_engine.py` command produces the offline
console/onedir bundle and excludes MetaTrader5. Use the release entrypoint to
produce the official manifest. On an approved Windows Python 3.13+ interpreter
with the pinned `tools/windows/requirements-build.txt` dependencies, the
offline-only release command is:

```powershell
python -B tools/windows/release_engine.py --mode offline-only
```

This command builds and replaces generated PyInstaller output. It rejects
tracked changes and untracked, nonignored files before invoking the builder.
It requires
PyInstaller 6.16.0 and rechecks commit and worktree state after a successful build
and after artifact inventory. Failed builds do not produce a new manifest.
Use an exclusive, clean checkout with no concurrent source or bundle changes.
Before/after checks cannot establish that an edit was not made and reverted
between observations. Ignored configuration files are not build inputs.

For a development build that allows a dirty checkout, use:

```powershell
python -B tools/windows/release_engine.py --development
```

It labels metadata `development` and records the actual dirty flag. A development
manifest cannot be promoted to an official one by changing that label. Rebuild
from clean source for an official release. A dirty commit reference does not
identify the uncommitted source contents. No new Git commit or push is performed
by either command.

## Metadata schema version 1

Output is an external sidecar at `dist/AIOMQL_Engine.release.json`:

| Field | Meaning |
| --- | --- |
| schema_version | Integer 1 for the offline-only profile |
| product | AIOMQL_Engine |
| release_kind | official or development |
| source.commit | Full 40-character Git HEAD SHA |
| source.dirty | Boolean recorded before build and checked afterward |
| toolchain.python | Actual interpreter version, without its executable path |
| toolchain.pyinstaller | Installed PyInstaller distribution version |
| toolchain.dependencies | Versions of altgraph, packaging, pefile, pyinstaller-hooks-contrib, pywin32-ctypes and setuptools; null means not installed |
| built_at_utc | Aware UTC timestamp at successful build completion, ending in Z |
| bundle_format | pyinstaller-onedir |
| artifacts | Sorted records with relative POSIX path, size_bytes and SHA256 |

Installed distribution metadata is queried without importing those packages or
the native SDK. There is no full dependency/environment dump, username,
absolute source/output path, credential field, or arbitrary exception text.
Additional fields are rejected by schema validation. Tool versions must match a
restricted version syntax rather than accepting arbitrary text or file paths.

JSON uses sorted keys, stable indentation, ASCII escaping and a trailing LF.
Identical inputs, artifact contents and explicit timestamps produce identical
metadata. Real build timestamps intentionally vary. This does not promise
byte-for-byte reproducible PyInstaller builds or binary-to-source attestation.

## Whole-bundle SHA256 coverage and exclusions

Every regular file below `dist/AIOMQL_Engine/` is inventoried, including the EXE,
`_internal/`, runtime DLLs, bundled archives and all supporting data. The sidecar
must stay outside this directory, so it does not need to hash itself. Empty
directories are not artifacts. A nonempty `AIOMQL_Engine.exe` is required.

Paths use forward slashes relative to the bundle root. Absolute paths, traversal,
backslashes, Windows alternate data stream syntax, reserved device names,
control characters, nonnormalized Unicode names and case-insensitive collisions
are rejected. Symbolic links, junctions and nonregular files are rejected.
Changes detected while reading a file reject inventory generation.

The inventory requires a nonempty EXE and at least one nonempty file under
`_internal/`. Environment files, common credential and private-key names,
database files and journals, temporary files, caches and development metadata
directories cause rejection. The integrated profile allows exactly one named
MetaTrader5 native core and requires the isolated ledger package. The offline
profile rejects MetaTrader5 payloads. The verifier also
checks the first 4 KiB of each file for a SQLite signature or a recognized
text private-key header. These checks cannot establish that arbitrary content,
packed archives, or renamed SDK binaries are free of secrets or prohibited
payloads. Inspect build inputs and dependencies before distribution.

## Verification and distribution

Offline verification needs only Python's standard library, no native SDK or
PyInstaller import:

```powershell
python -B tools/windows/release_provenance.py --bundle dist/AIOMQL_Engine --manifest dist/AIOMQL_Engine.release.json
```

The verifier validates the schema, recomputes the entire inventory, and rejects
modified, missing, additional, or unsafe files. Exit 0 means the supplied
manifest matches the supplied bundle; exit 1 means verification failed. The
manifest is not cryptographically signed. Verification alone does not prove
publisher identity or protect against replacing both bundle and manifest.

Distribute the complete `AIOMQL_Engine/` onedir directory with its external
manifest. Preserve `_internal/` and all relative layout. Distributing only the
EXE is incomplete. Always verify after transfer. A previous manifest can remain
after a failed subsequent build; failed build output is not releasable and
must never be accepted solely because a sidecar exists.

The historical A13 EXE-only hash and unknown source build commit remain
historical records. These new tools do not retroactively assign source
provenance to that artifact.

## Verification status and scope

`tests/offline/test_release_provenance.py` uses disposable fake bundles and
mocked build/Git boundaries. It covers hashing, normalized relative paths,
schema stability, contamination rejection, source gates, verifier tamper
detection, and import isolation. No real build, native MT5 connection, database
integration or broker call is needed.

The A19.2 and A19.3 accepted build and test evidence appears below. These
profiles cover offline startup and explicitly opted-in, bounded MT5 read-only
operation. Live trading readiness remains unassessed.

References: [PyInstaller 6.16 onedir and exclusion options](https://pyinstaller.org/en/v6.16.0/usage.html),
[Python distribution metadata](https://docs.python.org/3/library/importlib.metadata.html).


## A19.3 integrated read-only bundle

On Windows x64 with the approved CPython and pinned dependencies, use
`tools/windows/requirements-integrated-build.txt` and build from clean Git source:

```powershell
python -B tools/windows/release_engine.py --mode integrated-read-only
python -B tools/windows/release_provenance.py --bundle dist/integrated-read-only/AIOMQL_Engine --manifest dist/integrated-read-only/AIOMQL_Engine.release.json
```

The `--mode offline-only` default keeps its output paths. The integrated
manifest records the build mode, pinned MetaTrader5 and NumPy versions, and
hashes for the complete bundle. Historical offline and integrated manifests
use schemas 1 and 2 respectively. New official builds use [schema 3](#official-builds-with-verified-project-source). The builder collects the native SDK, its NumPy
dependency, SQLite support, and the isolated ledger source modules. The ledger
loader retains its private package namespace. Keep the `_internal` directory
with the executable and keep the sidecar beside the whole bundle.

Use `AIOMQL_ENGINE_MODE=read_only` and `AIOMQL_ENGINE_MT5_ENABLED=true` with the
expected login, expected server, and `AIOMQL_ENGINE_MT5_TERMINAL_PID` of the
already running terminal in the same Windows session. The adapter resolves that
process to a terminal executable before loading the SDK and verifies the
connected terminal installation and expected account. The SDK attaches by
executable path after the PID check. Keep the selected process running throughout
initialization.

For one-shot recovery, also set `AIOMQL_ENGINE_RECOVERY_ENABLED=true`, the
dedicated registered SQLite ledger path and broker namespace, and a timezone-aware
bootstrap start. Supply `AIOMQL_ENGINE_RECOVERY_END` for a historical UTC window;
omit it to recover through the current UTC time. The history limit defaults to
seven days. Read-only and dry-run settings remain enforced. Debug logging shows
the account guards, exact UTC fetch bounds, and SDK shutdown without printing
identities or credentials. Recovery logging reports assurance, reconciliation,
and checkpoint advancement. Keep ledgers and operator configuration outside
the distribution.


## Accepted Phase 2 release record

| Accepted artifact | A19.2 offline-only | A19.3 integrated read-only |
| --- | --- | --- |
| Source commit | `f4c90ba14230c6a208898ac7f8967b77a68f1a30` | `9cdbe55bacaa513b2f2efbaae075276acbb5bdaf` |
| Build timestamp (UTC) | `2026-11-27T20:16:13.374295Z` | `2026-11-28T05:58:52.240206Z` |
| EXE SHA-256 | `46b52b9af0160ad0e3e7618ca34a3a6ce8403a8adc24633d6946a8074b2c4f92` | `9be612b4488bc42037c782f621c374163c0af95e863b2fcfa04d024e836f0bc8` |
| Manifest SHA-256 | `7cb7897255cd79c980d2a744a073c89e9b176ab552ab19dba4a24a0579849668` | `195aba78fae6df3928ff4a2a4a5c805d8756eb183e45ee8e54baff29feb42412` |
| Files in manifest | 61 | 129 |
| Windows toolchain | Python 3.13.18, PyInstaller 6.16.0 | Python 3.13.18, PyInstaller 6.16.0, MetaTrader5 5.0.5640, NumPy 2.4.2 |

Both manifests record clean source, dependency versions and every file's
SHA-256. A20 reverified both existing originals and the integrated distribution
copy without rebuilding. The documentation commit records this evidence. The
manifests retain the source commits used to build the binaries.

The A17 and A18 source-level Windows checks each passed across two attempts
against MetaQuotes-Demo. They verified bounded one-shot recovery and replay,
lifecycle health, exclusive ownership within the process and deterministic
shutdown. Both accepted artifact profiles started offline successfully. The
copied A19.3 executable also passed native recovery and replay against the
operator-opened demo terminal. Each run verified the account guards, made one
seven-day UTC fetch, and shut down once. The initial run inserted one deal.
Replay found one duplicate. The reopened ledger held one deal without
conflicts or checkpoint advancement. Assurance remained
`CALL_COMPLETED_UNVERIFIED`, reconciliation was
`INDETERMINATE / EVIDENCE_INSUFFICIENT`, and recovery was
`PENDING_RECONCILIATION`. Eight packaged negative cases made zero history
queries. The native acceptance runs recorded zero broker mutations.

A20 reran the focused release and read-only suite on Windows with 145 tests,
144 passes and one skip. The full offline regression ran 800 tests with
799 passes and one skip. Both suites had zero failures and errors. The same
symlink test was skipped because Windows did not permit symlink creation.
The A20 integration branch preserves the eight commits between remote
`main` at `95d1b7f1ae1209e359770dcdfe99bf373d919801` and the accepted A19.3 source.
Live trading readiness remains outside Phase 2 acceptance.


## Official builds with verified project source

New official builds use manifest schema version 3 for both profiles.
Each `project_sources` record contains the repo-relative path, Git blob ID,
and SHA-256 of the exact staged bytes. Legacy manifests remain verifiable
in their original schemas. The verifier checks that the integrated ledger
file set and hashes match the staged source records.

The builder audits the Python source trees against the checked-out commit.
It rejects missing, modified, linked, extra, and ignored Python modules,
and stages only the required project files directly from Git blobs.
Windows CRLF checkout conversion is allowed, and staging uses canonical blob
bytes. PyInstaller reads only the staged project tree, and its analysis
and staged bytes are checked again before a manifest is emitted. The pinned
SDK and NumPy are external toolchain dependencies recorded separately.

An interrupted or otherwise unconfirmed native MT5 shutdown keeps the
process-wide ownership lock held. Subsequent MT5 sessions require a fresh
engine process. The shutdown failure carries a sanitized diagnostic.
