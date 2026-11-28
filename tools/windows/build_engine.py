"""Build the Windows offline bootstrap or integrated read-only engine."""

import argparse
import ast
import os
from enum import StrEnum

from pathlib import Path
import subprocess
import sys

from release_source import ENGINE, ENTRY, LEDGER, ProvenanceError, checkout_ledger_paths

ROOT = Path(__file__).resolve().parents[2]


class BuildMode(StrEnum):
    OFFLINE = 'offline-only'
    INTEGRATED = 'integrated-read-only'


INTEGRATED_DEPENDENCIES = {'MetaTrader5': '5.0.5640', 'numpy': '2.4.2'}


def distribution_dir(root: Path, mode: BuildMode) -> Path:
    dist = root / 'dist'
    return dist / mode.value if mode is BuildMode.INTEGRATED else dist


def build_command(mode: BuildMode = BuildMode.OFFLINE, *, staged=None) -> list[str]:
    """Collect the frozen entrypoint and only the opted-in runtime inputs."""
    mode = BuildMode(mode)
    source_root = ROOT if staged is None else staged.root
    work = ROOT / 'build' / 'engine'
    options = ['--exclude-module', 'MetaTrader5', '--exclude-module', 'aiomql']
    if mode is BuildMode.INTEGRATED:
        work = work / mode.value
        options = ['--exclude-module', 'aiomql']
        for module in ('MetaTrader5', 'numpy', 'sqlite3', 'decimal', 'uuid'):
            options.extend(('--hidden-import', module))
        # The loader expects an isolated source package. Do not collect aiomql's
        # trading root or arbitrary data from the source tree.
        if staged is None:
            sources = checkout_ledger_paths(ROOT)
        else:
            sources = (item['path'] for item in staged.records if item['path'].startswith(LEDGER))
        for relative in sorted(sources):
            path = source_root / relative
            destination = path.parent.relative_to(source_root / 'src').as_posix()
            options.extend(('--add-data', f'{path}:{destination}'))
    return [
        sys.executable, *(['-I', '-B'] if staged is not None else []),
        '-m', 'PyInstaller', '--clean', '--noconfirm', '--onedir', '--console',
        '--name', 'AIOMQL_Engine', '--paths', str(source_root / 'src'),
        '--distpath', str(distribution_dir(ROOT, mode)), '--workpath', str(work),
        '--specpath', str(work), *options, str(source_root / ENTRY),
    ]


def _verify_analysis(command, staged):
    work = Path(command[command.index('--workpath') + 1])
    table = work / 'AIOMQL_Engine' / 'Analysis-00.toc'
    try:
        sections = ast.literal_eval(table.read_text(encoding='utf-8'))
    except (OSError, ValueError, SyntaxError):
        raise ProvenanceError('Release provenance rejected: PyInstaller analysis unavailable') from None
    expected = {}
    for item in staged.records:
        relative = item['path']
        if relative == ENTRY:
            expected[relative] = ('engine_entry', 'PYSOURCE')
        elif relative.startswith(LEDGER):
            expected[relative] = (relative.removeprefix('src/'), 'DATA')
        else:
            module = Path(relative).relative_to('src').with_suffix('')
            if module.name == '__init__':
                module = module.parent
            expected[relative] = ('.'.join(module.parts), 'PYMODULE')
    required = {ENTRY, ENGINE + '__init__.py'} | {path for path in expected if path.startswith(LEDGER)}
    observed = set()
    for section in sections:
        if not isinstance(section, list):
            continue
        for item in section:
            if not isinstance(item, tuple) or len(item) != 3:
                continue
            name, source, kind = item
            if kind not in ('DATA', 'PYSOURCE', 'PYMODULE'):
                continue
            path = Path(source).resolve()
            normalized = name.replace(chr(92), '/')
            project_name = (normalized in ('engine_entry', 'aiomql_engine', 'aiomql')
                            or normalized.startswith(('aiomql_engine.', 'aiomql_engine/', 'aiomql.', 'aiomql/')))
            checkout_source = path.is_relative_to(ROOT / 'src') or path.is_relative_to(ROOT / 'tools/windows')
            if project_name or checkout_source or path.is_relative_to(staged.root):
                if not path.is_relative_to(staged.root):
                    raise ProvenanceError('Release provenance rejected: project source collected outside staging')
                relative = path.relative_to(staged.root).as_posix()
                if expected.get(relative) != (normalized, kind):
                    raise ProvenanceError('Release provenance rejected: unexpected staged analysis input')
                observed.add(relative)
    if not required <= observed:
        raise ProvenanceError('Release provenance rejected: required staged analysis inputs missing')


def main(mode: BuildMode = BuildMode.OFFLINE, *, staged=None) -> int:
    """Reject unsupported hosts before invoking a packager; preserve build status."""
    if sys.platform != 'win32':
        print('Windows build required; no build performed.', file=sys.stderr)
        return 2
    if sys.version_info[:2] < (3, 13):
        print('Python 3.13 or later is required; no build performed.', file=sys.stderr)
        return 2
    if staged is None:
        return subprocess.run(build_command(mode), cwd=ROOT, check=False).returncode
    command = build_command(mode, staged=staged)
    for option in ('--distpath', '--workpath', '--specpath'):
        destination = Path(command[command.index(option) + 1])
        for path in (destination, destination / 'AIOMQL_Engine'):
            if path.resolve() != path or not path.is_relative_to(ROOT):
                raise ProvenanceError('Release provenance rejected: redirected build output')
    # The packager runs from the staged tree with only the approved interpreter
    # packages and staged import path, independently of local Python overrides.
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith('PYTHON')}
    staged.verify()
    status = subprocess.run(command, cwd=staged.root, env=env, check=False).returncode
    if status == 0:
        staged.verify()
        _verify_analysis(command, staged)
    return status


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', type=BuildMode, choices=list(BuildMode), default=BuildMode.OFFLINE)
    raise SystemExit(main(parser.parse_args().mode))
