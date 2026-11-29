'''Materialize audited project-owned PyInstaller inputs from an exact Git commit.'''

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import subprocess
import tempfile


ENGINE = 'src/aiomql_engine/'
LEDGER = 'src/aiomql/ledger/'
ENTRY = 'tools/windows/engine_entry.py'
_PYTHON_SUFFIXES = {'.py', '.pyw', '.pyi', '.pyc', '.pyd'}
_COMMIT = re.compile(r'[0-9a-f]{40}\Z')


class ProvenanceError(ValueError):
    '''A release gate failure with no local paths or secret data.'''


def _git(root, *args, data=None):
    result = subprocess.run(['git', '--no-replace-objects', *args], cwd=root, input=data,
                            capture_output=True, check=False)
    if result.returncode != 0:
        raise ProvenanceError('Release provenance rejected: Git source unavailable')
    return result.stdout


def _is_link(path):
    return path.is_symlink() or path.is_junction()


def _files(root, directories, *, python_only):
    files = set()
    def raise_walk_error(error):
        raise error

    for directory in directories:
        start = root / directory
        if _is_link(start) or not start.is_dir() or start.resolve() != start:
            raise ProvenanceError('Release provenance rejected: missing or linked source tree')
        for folder, dirs, names in start.walk(on_error=raise_walk_error):
            for name in dirs + names:
                path = folder / name
                if _is_link(path):
                    raise ProvenanceError('Release provenance rejected: linked source input')
            for name in names:
                path = folder / name
                if not python_only or path.suffix.casefold() in _PYTHON_SUFFIXES:
                    if not path.is_file():
                        raise ProvenanceError('Release provenance rejected: nonregular source input')
                    files.add(path.relative_to(root).as_posix())
    return files


def _tracked_python(root, commit):
    top = _git(root, 'rev-parse', '--show-toplevel').decode('utf-8').strip()
    if (Path(top).resolve() != root or not _COMMIT.fullmatch(commit)
            or _git(root, 'rev-parse', '--verify', 'HEAD').strip() != commit.encode()):
        raise ProvenanceError('Release provenance rejected: checked-out source commit mismatch')
    tree = _git(root, 'ls-tree', '-r', '-z', '--full-tree', commit, '--', 'src', 'tools/windows')
    tracked = {}
    folded = set()
    for record in tree.split(b'\0'):
        if not record:
            continue
        header, name = record.split(b'\t', 1)
        path = name.decode('utf-8')
        if Path(path).suffix.casefold() not in _PYTHON_SUFFIXES:
            continue
        mode, kind, oid = header.split()
        if kind != b'blob' or mode not in (b'100644', b'100755') or path.casefold() in folded:
            raise ProvenanceError('Release provenance rejected: nonregular or ambiguous Git source')
        tracked[path] = oid
        folded.add(path.casefold())
    if set(tracked) != _files(root, ('src', 'tools/windows'), python_only=True):
        raise ProvenanceError('Release provenance rejected: missing or extra checkout Python source')
    return tracked


def checkout_ledger_paths(root):
    """Return tracked ledger inputs for the standalone developer build."""
    commit = _git(root, 'rev-parse', '--verify', 'HEAD').decode('ascii').strip()
    return tuple(path for path in _tracked_python(root, commit) if path.startswith(LEDGER))


def _blobs(root, tracked):
    objects = BytesIO(_git(root, 'cat-file', '--batch', data=b'\n'.join(tracked.values()) + b'\n'))
    for path, expected in tracked.items():
        oid, kind, size = objects.readline().split()
        if oid != expected or kind != b'blob':
            raise ProvenanceError('Release provenance rejected: wrong Git source blob')
        content = objects.read(int(size))
        if len(content) != int(size) or objects.read(1) != b'\n':
            raise ProvenanceError('Release provenance rejected: incomplete Git source blob')
        actual = (root / path).read_bytes()
        # Windows Git may check out LF Python sources with CRLF. The staged copy
        # always uses the exact blob, and no other worktree transformation is allowed.
        if actual != content and (b'\r' in content or actual != content.replace(b'\n', b'\r\n')):
            raise ProvenanceError('Release provenance rejected: checkout source bytes differ from Git')
        yield path, oid.decode('ascii'), content


@dataclass(frozen=True, slots=True)
class StagedSource:
    root: Path
    records: tuple[dict[str, str], ...]

    def verify(self):
        expected = {item['path']: item['sha256'] for item in self.records}
        if set(expected) != _files(self.root, ('src', 'tools'), python_only=False):
            raise ProvenanceError('Release provenance rejected: staged source set changed')
        for path, digest in expected.items():
            if sha256((self.root / path).read_bytes()).hexdigest() != digest:
                raise ProvenanceError('Release provenance rejected: staged source bytes changed')


@contextmanager
def stage_release_source(root, commit, *, integrated):
    '''Audit checkout sources, then supply only materialized project blob inputs.'''
    root = root.resolve(strict=True)
    tracked = _tracked_python(root, commit)
    if ENTRY not in tracked or ENGINE + '__init__.py' not in tracked or (
            integrated and LEDGER + '__init__.py' not in tracked):
        raise ProvenanceError('Release provenance rejected: required project source is missing')
    build = root / 'build'
    build.mkdir(exist_ok=True)
    if _is_link(build) or build.resolve(strict=True) != build:
        raise ProvenanceError('Release provenance rejected: redirected staging directory')
    with tempfile.TemporaryDirectory(prefix='release-source-', dir=build) as directory:
        stage = Path(directory)
        if stage.resolve(strict=True) != stage or stage.parent != build:
            raise ProvenanceError('Release provenance rejected: redirected staging directory')
        records = []
        for path, oid, content in _blobs(root, tracked):
            if path == ENTRY or path.startswith(ENGINE) or (integrated and path.startswith(LEDGER)):
                if not path.endswith('.py'):
                    raise ProvenanceError('Release provenance rejected: unexpected project module type')
                target = stage / path
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open('xb') as output:
                    output.write(content)
                records.append({'path': path, 'git_blob': oid, 'sha256': sha256(content).hexdigest()})
        capsule = StagedSource(stage, tuple(sorted(records, key=lambda record: record['path'])))
        capsule.verify()
        yield capsule
