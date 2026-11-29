"""SDK-free release inventory and verification for the Windows onedir bundles.

Every distributable file is hashed. Unsafe entries reject the entire bundle;
they are never silently omitted from a manifest of an unsafe distribution.
Metadata is evidence of a build, not a signature or a reproducible-build claim.
"""

import argparse
from datetime import datetime, timezone
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import stat
import subprocess
import tempfile
import unicodedata

from build_engine import BuildMode, INTEGRATED_DEPENDENCIES
from release_source import ENGINE, ENTRY, LEDGER, ProvenanceError

BUILD_DEPENDENCIES = ('altgraph', 'packaging', 'pefile', 'pyinstaller-hooks-contrib',
                      'pywin32-ctypes', 'setuptools')
_FIELDS = {'schema_version', 'product', 'release_kind', 'source', 'toolchain',
           'built_at_utc', 'bundle_format', 'artifacts'}
_VERSION = re.compile(r'[0-9][A-Za-z0-9.!+_-]{0,79}\Z')
_SHA = re.compile(r'[0-9a-f]{64}\Z')
_MT5_DIRECTORY = '_internal/MetaTrader5'
_MT5_BINARY = re.compile(r'_internal/MetaTrader5/_core\.cp3[0-9]+-win_amd64\.pyd\Z')
_LEDGER_INIT = '_internal/aiomql/ledger/__init__.py'
_COMMIT = re.compile(r'[0-9a-f]{40}\Z')
_PRIVATE_KEY_HEADER = re.compile(br'-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----')
_FORBIDDEN_PARTS = {'.git', '.aws', '.ssh', '.gnupg', '.codex', '.agents', '.venv', '__pycache__',
                    '.pytest_cache', '.mypy_cache', '.ruff_cache', 'cache', 'caches',
                    '.netrc', '_netrc', '.npmrc', '.pypirc'}
_RESERVED = {'con', 'prn', 'aux', 'nul', *(f'com{i}' for i in range(1, 10)),
             *(f'lpt{i}' for i in range(1, 10))}




def _require(condition, stage):
    if not condition:
        raise ProvenanceError('Release provenance rejected: ' + stage)


def validate_artifact_path(value, *, mode=BuildMode.OFFLINE):
    """Require a portable, normalized relative POSIX path without unsafe names."""
    _require(isinstance(value, str) and bool(value), 'artifact path')
    _require(not any(ord(c) < 32 or ord(c) == 127 for c in value)
             and not any(c in value for c in '\\:<>"|?*'), 'artifact path characters')
    path = PurePosixPath(value)
    _require(not path.is_absolute() and path.as_posix() == value
             and all(part not in ('', '.', '..') for part in value.split('/')),
             'relative artifact path')
    if 'metatrader5' in value.casefold():
        _require(mode is BuildMode.INTEGRATED and
                 (value == _MT5_DIRECTORY or _MT5_BINARY.fullmatch(value)), 'unexpected native SDK path')
    if any(part.casefold() == 'aiomql' for part in path.parts):
        ledger = re.fullmatch(r'_internal/aiomql/ledger/[A-Za-z_][A-Za-z_0-9]*\.py', value)
        _require(mode is BuildMode.INTEGRATED and
                 (value in {'_internal/aiomql', '_internal/aiomql/ledger'} or ledger),
                 'unexpected aiomql package path')
    for part in path.parts:
        folded = part.casefold()
        _require(part == unicodedata.normalize('NFC', part) and part == part.rstrip(' .'),
                 'portable artifact name')
        _require(folded.split('.')[0] not in _RESERVED, 'reserved artifact name')
        _require(folded not in _FORBIDDEN_PARTS and not folded.startswith('.env')
                 and not any(word in folded for word in ('credential', 'password', 'secret', 'token')),
                 'forbidden bundle content')
        _require(not re.search(r'\.(?:sqlite3?|db)(?:-(?:wal|shm|journal))?$|'
                               r'\.(?:pem|key|p12|pfx|tmp|temp|log|pyc|pyo|bak|swp)$', folded),
                 'forbidden bundle content')
    return value


def _regular_file_record(path, relative):
    before = path.lstat()
    _require(stat.S_ISREG(before.st_mode), 'nonregular artifact')
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        opened = os.fstat(stream.fileno())
        _require((opened.st_dev, opened.st_ino) == (before.st_dev, before.st_ino),
                 'artifact changed during inventory')
        prefix = stream.read(4096)
        header = prefix.removeprefix(b'\xef\xbb\xbf').lstrip().partition(b'\n')[0].rstrip(b'\r')
        _require(not prefix.startswith(b'SQLite format 3\x00')
                 and _PRIVATE_KEY_HEADER.fullmatch(header) is None, 'forbidden bundle content')
        digest.update(prefix)
        size = len(prefix)
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            size += len(chunk)
            digest.update(chunk)
        after = os.fstat(stream.fileno())
    _require((opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) ==
             (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
             and size == after.st_size, 'artifact changed during inventory')
    return {'path': relative, 'size_bytes': size, 'sha256': digest.hexdigest()}


def inventory_bundle(bundle, *, mode=BuildMode.OFFLINE):
    """Inventory the complete directory, rejecting links and Windows collisions."""
    root = Path(bundle)
    try:
        _require(not root.is_symlink() and not root.is_junction() and root.is_dir(),
                 'missing or linked bundle directory')
        records, names = [], set()

        def walk(folder):
            for entry in sorted(folder.iterdir(), key=lambda p: p.name):
                relative = validate_artifact_path(entry.relative_to(root).as_posix(), mode=mode)
                key = relative.casefold()
                _require(key not in names, 'case-insensitive artifact collision')
                names.add(key)
                _require(not entry.is_symlink() and not entry.is_junction(), 'linked artifact')
                if entry.is_dir():
                    walk(entry)
                else:
                    records.append(_regular_file_record(entry, relative))

        walk(root)
        _require(any(r['path'] == 'AIOMQL_Engine.exe' and r['size_bytes'] > 0 for r in records),
                 'missing or empty engine executable')
        _require(any(r['path'].startswith('_internal/') and r['size_bytes'] > 0 for r in records),
                 'missing or empty internal runtime payload')
        if mode is BuildMode.INTEGRATED:
            _require(sum(bool(_MT5_BINARY.fullmatch(r['path'])) and r['size_bytes'] > 0 for r in records) == 1,
                     'missing or ambiguous MetaTrader5 native core')
            _require(any(r['path'] == _LEDGER_INIT and r['size_bytes'] > 0 for r in records),
                     'missing isolated ledger package')
        return sorted(records, key=lambda record: record['path'])
    except OSError:
        raise ProvenanceError('Release provenance rejected: artifact access') from None


def git_source(root):
    """Read only SHA and dirtiness; do not retain status paths or Git diagnostics."""
    def git(*args):
        try:
            result = subprocess.run(['git', *args], cwd=root, capture_output=True,
                                    text=True, check=False)
        except OSError:
            raise ProvenanceError('Release provenance rejected: Git unavailable') from None
        _require(result.returncode == 0, 'Git source unavailable')
        return result.stdout
    commit = git('rev-parse', '--verify', 'HEAD').strip()
    _require(_COMMIT.fullmatch(commit) is not None, 'Git source commit')
    dirty = bool(git('status', '--porcelain=v1', '--untracked-files=all').strip())
    return {'commit': commit, 'dirty': dirty}


def collect_toolchain(mode=BuildMode.OFFLINE):
    """Read allowlisted installed distribution versions without importing SDKs."""
    def version(name, required=False):
        try:
            return metadata.version(name)
        except metadata.PackageNotFoundError:
            _require(not required, 'PyInstaller metadata unavailable')
            return None
    dependencies = {name: version(name) for name in BUILD_DEPENDENCIES}
    if mode is BuildMode.INTEGRATED:
        dependencies.update({name: version(name, True) for name in INTEGRATED_DEPENDENCIES})
    return {'python': platform.python_version(), 'pyinstaller': version('PyInstaller', True),
            'dependencies': dependencies}


def _validate_header(manifest):
    _require(type(manifest) is dict, 'metadata fields')
    version = manifest.get('schema_version')
    _require(type(version) is int and version in (1, 2, 3), 'metadata schema version')
    fields = _FIELDS if version == 1 else _FIELDS | {'build_mode'}
    if version == 3:
        fields = fields | {'project_sources'}
    _require(set(manifest) == fields, 'metadata fields')
    if version == 3:
        _require(manifest['build_mode'] in (BuildMode.OFFLINE.value, BuildMode.INTEGRATED.value)
                 and manifest['release_kind'] == 'official', 'staged official build mode')
        mode = BuildMode(manifest['build_mode'])
    else:
        mode = BuildMode.OFFLINE if version == 1 else BuildMode.INTEGRATED
        _require(version == 1 or manifest['build_mode'] == mode.value, 'build mode')
    _require(manifest['product'] == 'AIOMQL_Engine'
             and manifest['bundle_format'] == 'pyinstaller-onedir', 'product and bundle format')
    _require(manifest['release_kind'] in ('official', 'development'), 'release kind')
    source = manifest['source']
    _require(type(source) is dict and set(source) == {'commit', 'dirty'}, 'source fields')
    _require(isinstance(source['commit'], str) and _COMMIT.fullmatch(source['commit']) is not None
             and type(source['dirty']) is bool, 'source values')
    _require(manifest['release_kind'] != 'official' or not source['dirty'], 'official source must be clean')
    toolchain = manifest['toolchain']
    _require(type(toolchain) is dict and set(toolchain) == {'python', 'pyinstaller', 'dependencies'},
             'toolchain fields')
    dependencies = toolchain['dependencies']
    expected_dependencies = set(BUILD_DEPENDENCIES)
    if mode is BuildMode.INTEGRATED:
        expected_dependencies.update(INTEGRATED_DEPENDENCIES)
    _require(type(dependencies) is dict and set(dependencies) == expected_dependencies,
             'dependency allowlist')
    if mode is BuildMode.INTEGRATED:
        _require(all(dependencies[name] == version for name, version in INTEGRATED_DEPENDENCIES.items()),
                 'integrated dependency pins')
    for value in (toolchain['python'], toolchain['pyinstaller']):
        _require(isinstance(value, str) and _VERSION.fullmatch(value) is not None, 'tool version')
    for value in dependencies.values():
        _require(value is None or isinstance(value, str) and _VERSION.fullmatch(value) is not None,
                 'dependency version')
    timestamp = manifest['built_at_utc']
    _require(isinstance(timestamp, str) and timestamp.endswith('Z'), 'UTC build timestamp')
    try:
        parsed = datetime.fromisoformat(timestamp)
        _require(parsed.utcoffset() is not None and parsed.utcoffset().total_seconds() == 0,
                 'UTC build timestamp')
    except ValueError:
        raise ProvenanceError('Release provenance rejected: UTC build timestamp') from None
    return mode


def _validate_records(records, mode):
    _require(type(records) is list and bool(records), 'artifact inventory')
    seen, paths = set(), []
    for record in records:
        _require(type(record) is dict and set(record) == {'path', 'size_bytes', 'sha256'}, 'artifact fields')
        path = validate_artifact_path(record['path'], mode=mode)
        _require(path.casefold() not in seen, 'duplicate artifact')
        seen.add(path.casefold())
        paths.append(path)
        _require(type(record['size_bytes']) is int and record['size_bytes'] >= 0
                 and isinstance(record['sha256'], str) and _SHA.fullmatch(record['sha256']) is not None,
                 'artifact digest and size')
    _require(paths == sorted(paths), 'artifact order')


def _validate_project_sources(manifest, mode):
    records = manifest['project_sources']
    _require(type(records) is list and bool(records), 'project source records')
    sources = {}
    for item in records:
        _require(type(item) is dict and set(item) == {'path', 'git_blob', 'sha256'}, 'project source record')
        path = item['path']
        _require(isinstance(path, str) and (path == ENTRY or re.fullmatch(
            r'src/(?:aiomql_engine|aiomql/ledger)/(?:[A-Za-z_][A-Za-z_0-9]*/)*[A-Za-z_][A-Za-z_0-9]*\.py', path)),
            'project source path')
        _require(path not in sources and isinstance(item['git_blob'], str)
                 and _COMMIT.fullmatch(item['git_blob']) and isinstance(item['sha256'], str)
                 and _SHA.fullmatch(item['sha256']), 'project source digest')
        sources[path] = item['sha256']
    _require(list(sources) == sorted(sources) and len({path.casefold() for path in sources}) == len(sources)
             and {ENTRY, ENGINE + '__init__.py'} <= sources.keys(), 'project source set')
    ledger = {'_internal/' + path.removeprefix('src/'): digest
              for path, digest in sources.items() if path.startswith(LEDGER)}
    if mode is BuildMode.INTEGRATED:
        _require(_LEDGER_INIT in ledger, 'project ledger source set')
    else:
        _require(not ledger, 'offline project source set')
    packaged = {record['path']: record['sha256'] for record in manifest['artifacts']
                if record['path'].startswith('_internal/aiomql/ledger/')}
    _require(packaged == ledger, 'packaged ledger differs from staged Git blobs')


def create_manifest(*, bundle, source, toolchain, built_at, official=True,
                    mode=BuildMode.OFFLINE, project_sources=None):
    """Create deterministic metadata for explicit build inputs and timestamp."""
    _require(type(official) is bool, 'official flag')
    _require(isinstance(built_at, datetime) and built_at.tzinfo is not None
             and built_at.utcoffset() is not None, 'aware build timestamp')
    manifest = {'schema_version': 1, 'product': 'AIOMQL_Engine',
                'release_kind': 'official' if official else 'development',
                'source': source, 'toolchain': toolchain,
                'built_at_utc': built_at.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z'),
                'bundle_format': 'pyinstaller-onedir', 'artifacts': []}
    mode = BuildMode(mode)
    if project_sources is not None:
        manifest.update(schema_version=3, build_mode=mode.value, project_sources=project_sources)
    elif mode is BuildMode.INTEGRATED:
        manifest.update(schema_version=2, build_mode=mode.value)
    _validate_header(manifest)
    manifest['artifacts'] = inventory_bundle(bundle, mode=mode)
    if project_sources is not None:
        _validate_project_sources(manifest, mode)
    return manifest


def canonical_json(manifest):
    mode = _validate_header(manifest)
    _validate_records(manifest['artifacts'], mode)
    if manifest['schema_version'] == 3:
        _validate_project_sources(manifest, mode)
    return json.dumps(manifest, sort_keys=True, ensure_ascii=True, indent=2, allow_nan=False) + '\n'


def verify_manifest(bundle, manifest):
    """Reject missing, extra, modified or unsafe files, and unknown metadata."""
    canonical_json(manifest)
    mode = _validate_header(manifest)
    _require(manifest['artifacts'] == inventory_bundle(bundle, mode=mode), 'bundle inventory mismatch')


def write_manifest(output, bundle, manifest):
    """Atomically write an external sidecar; never exclude a self-hashed file."""
    output, root = Path(output), Path(bundle).resolve(strict=True)
    _require(not output.resolve().is_relative_to(root), 'manifest must be outside bundle')
    verify_manifest(bundle, manifest)
    payload = canonical_json(manifest)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n',
                                         dir=output.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Verify a Windows onedir release manifest.')
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
        verify_manifest(args.bundle, manifest)
    except (OSError, ValueError, TypeError, KeyError):
        print('Release manifest verification failed; details withheld.')
        return 1
    print('Release manifest verification passed.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
