"""Build the Windows offline bootstrap or integrated read-only engine."""

import argparse
from enum import StrEnum

from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]


class BuildMode(StrEnum):
    OFFLINE = 'offline-only'
    INTEGRATED = 'integrated-read-only'


INTEGRATED_DEPENDENCIES = {'MetaTrader5': '5.0.5640', 'numpy': '2.4.2'}


def distribution_dir(root: Path, mode: BuildMode) -> Path:
    dist = root / 'dist'
    return dist / mode.value if mode is BuildMode.INTEGRATED else dist


def build_command(mode: BuildMode = BuildMode.OFFLINE) -> list[str]:
    """Collect the frozen entrypoint and only the opted-in runtime inputs."""
    mode = BuildMode(mode)
    work = ROOT / 'build' / 'engine'
    options = ['--exclude-module', 'MetaTrader5']
    if mode is BuildMode.INTEGRATED:
        work = work / mode.value
        options = ['--exclude-module', 'aiomql']
        for module in ('MetaTrader5', 'numpy', 'sqlite3', 'decimal', 'uuid'):
            options.extend(('--hidden-import', module))
        # The loader expects an isolated source package. Do not collect aiomql's
        # trading root or arbitrary data from the source tree.
        for path in sorted((ROOT / 'src' / 'aiomql' / 'ledger').glob('*.py')):
            options.extend(('--add-data', f'{path}:aiomql/ledger'))
    return [
        sys.executable, '-m', 'PyInstaller', '--clean', '--noconfirm', '--onedir', '--console',
        '--name', 'AIOMQL_Engine', '--paths', str(ROOT / 'src'),
        '--distpath', str(distribution_dir(ROOT, mode)), '--workpath', str(work),
        '--specpath', str(work), *options, str(ROOT / 'tools' / 'windows' / 'engine_entry.py'),
    ]


def main(mode: BuildMode = BuildMode.OFFLINE) -> int:
    """Reject unsupported hosts before invoking a packager; preserve build status."""
    if sys.platform != 'win32':
        print('Windows build required; no build performed.', file=sys.stderr)
        return 2
    if sys.version_info[:2] < (3, 13):
        print('Python 3.13 or later is required; no build performed.', file=sys.stderr)
        return 2
    return subprocess.run(build_command(mode), cwd=ROOT, check=False).returncode


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', type=BuildMode, choices=list(BuildMode), default=BuildMode.OFFLINE)
    raise SystemExit(main(parser.parse_args().mode))
