# A19.1 offline packaging and release provenance

This foundation adds release metadata for the existing offline bootstrap bundle.
It does not add MT5 to that bundle or accept A17/A18. A19.2 Windows build and
native acceptance remain pending. No executable was rebuilt for A19.1.

## Official and development builds

The existing `tools/windows/build_engine.py` command remains unchanged. It is
the accepted console/onedir bootstrap build and explicitly excludes MetaTrader5.
Using that command alone does not produce an official release manifest.

For a future official release, use an approved Windows Python 3.13+ interpreter,
install the separate pinned `tools/windows/requirements-build.txt` dependencies,
then run:

```powershell
python -B tools/windows/release_engine.py
```

This command actually builds and replaces generated PyInstaller output. It must
not be run as part of the A19.1 offline task. It rejects dirty source (including
untracked, nonignored files) before invoking the existing builder. It requires
PyInstaller 6.16.0 and rechecks commit and worktree state after a successful build
and after artifact inventory. Failed builds do not produce a new manifest.
Use an exclusive, clean checkout with no concurrent source or bundle changes.
Before/after checks cannot establish that an edit was not made and reverted
between observations. Ignored configuration files are not build inputs.

For deliberately dirty development builds, the future command is:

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
| schema_version | Integer 1; unknown schema versions are rejected |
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
database files and journals, temporary files, caches, development metadata
directories, and named MetaTrader5 payloads cause rejection. The verifier also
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

On 2026-11-28, the focused provenance and bootstrap packaging suites ran under
Windows Python 3.13.18. Of 31 tests, 30 passed and the filesystem symlink test
was skipped because the host did not permit symlink creation. A19.2 native
packaging acceptance remains pending.

The distributable remains an offline bootstrap with no live trading capability.
Recovery and future read-only runtime integration require separately accepted
A17/A18 work and Windows validation. No scheduler, broker mutations, or trading
activation is introduced here.

References: [PyInstaller 6.16 onedir and exclusion options](https://pyinstaller.org/en/v6.16.0/usage.html),
[Python distribution metadata](https://docs.python.org/3/library/importlib.metadata.html).


## A19.3 integrated read-only bundle

On Windows x64 with the approved CPython and pinned dependencies, use
`tools/windows/requirements-integrated-build.txt` and build from clean Git source:

```powershell
python -B tools/windows/release_engine.py --mode integrated-read-only
python -B tools/windows/release_provenance.py --bundle dist/integrated-read-only/AIOMQL_Engine --manifest dist/integrated-read-only/AIOMQL_Engine.release.json
```

The existing `--mode offline-only` remains the default and keeps its output
paths and version 1 manifest. The integrated output uses manifest version 2
with an explicit build mode, the pinned MetaTrader5 and NumPy versions, and
hashes for the complete bundle. The builder collects the native SDK, its NumPy
dependency, SQLite support, and the isolated ledger source modules. The ledger
loader retains its private package namespace. Keep the `_internal` directory
with the executable and keep the sidecar beside the whole bundle.

Use `AIOMQL_ENGINE_MODE=read_only` and `AIOMQL_ENGINE_MT5_ENABLED=true` with the
expected login, expected server, and `AIOMQL_ENGINE_MT5_TERMINAL_PID` of the
already running terminal in the same Windows session. The adapter resolves that
process to a terminal executable before loading the SDK and verifies the
connected terminal installation and expected account. The SDK accepts the
executable path; the process should remain running throughout initialization.

For one-shot recovery, also set `AIOMQL_ENGINE_RECOVERY_ENABLED=true`, the
dedicated registered SQLite ledger path and broker namespace, and a timezone-aware
bootstrap start. Supply `AIOMQL_ENGINE_RECOVERY_END` for a historical UTC window;
omit it to recover through the current UTC time. The history limit defaults to
seven days. Read-only and dry-run settings remain enforced. Debug logging shows
the account guards, exact UTC fetch bounds, and SDK shutdown without printing
identities or credentials. Recovery logging reports assurance, reconciliation,
and checkpoint advancement. Keep ledgers and operator configuration outside
the distribution.
