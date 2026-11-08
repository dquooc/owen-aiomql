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

Recognized unsafe names reject the entire bundle: environment files, common
credential/private-key names, SQLite/database files and journals, temporary
files, caches, development metadata directories, and native MetaTrader5 payloads.
Unsafe files are never silently skipped while remaining in the distributable.
Resolve the packaging contamination before trying again. These filename checks
do not inspect secrets embedded inside arbitrary binary/text contents or packed
archives; inspect build inputs and dependencies as part of release review.
An unrecognized renamed SDK binary is likewise outside filename detection.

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

In the current Windows session Python is blocked by Smart App Control. Focused
and full offline execution remain pending in an approved Python/Cloud
environment. Source review does not replace executing the tests. No native
Windows release acceptance is claimed.

The distributable remains an offline bootstrap with no live trading capability.
Recovery and future read-only runtime integration require separately accepted
A17/A18 work and Windows validation. No scheduler, broker mutations, or trading
activation is introduced here.

References: [PyInstaller 6.16 onedir and exclusion options](https://pyinstaller.org/en/v6.16.0/usage.html),
[Python distribution metadata](https://docs.python.org/3/library/importlib.metadata.html).
