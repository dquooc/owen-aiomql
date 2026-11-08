"""Future Windows release entrypoint; import is inert and never loads MT5.

Official releases require a clean checkout before and after the existing
offline-only builder. This module is not executed during A19.1 implementation.
"""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys

import build_engine
from release_provenance import (ProvenanceError, collect_toolchain, create_manifest,
                                git_source, write_manifest)

ROOT = Path(__file__).resolve().parents[2]


def build_release(root=ROOT, *, official=True):
    """Gate one build and bind its successful bundle to an external manifest."""
    root = Path(root).resolve()
    if type(official) is not bool or root != build_engine.ROOT.resolve():
        raise ProvenanceError('Release provenance rejected: build root or release mode')
    source = git_source(root)
    if official and source['dirty']:
        raise ProvenanceError('Release provenance rejected: official source must be clean')
    toolchain = collect_toolchain()
    if official and toolchain['pyinstaller'] != '6.16.0':
        raise ProvenanceError('Release provenance rejected: official PyInstaller pin')
    # Reuse the accepted command, including its explicit native-SDK exclusion.
    status = build_engine.main()
    if status != 0:
        return status
    after_build = git_source(root)
    if after_build != source:
        raise ProvenanceError('Release provenance rejected: source changed during build')
    bundle = root / 'dist' / 'AIOMQL_Engine'
    manifest = create_manifest(bundle=bundle, source=source, toolchain=toolchain,
                               built_at=datetime.now(timezone.utc), official=official)
    # Recheck after inventory as well. Build from an exclusive checkout: a
    # before/after check cannot detect a concurrent edit that was later reverted.
    if git_source(root) != source:
        raise ProvenanceError('Release provenance rejected: source changed during inventory')
    write_manifest(root / 'dist' / 'AIOMQL_Engine.release.json', bundle, manifest)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description='Build an offline Windows engine release with provenance.')
    parser.add_argument('--development', action='store_true',
                        help='Permit dirty source and label the manifest development.')
    args = parser.parse_args(argv)
    if sys.platform != 'win32' or sys.version_info[:2] < (3, 13):
        print('Windows with Python 3.13 or later is required; no build performed.', file=sys.stderr)
        return 2
    try:
        return build_release(official=not args.development)
    except (ProvenanceError, OSError):
        print('Release build failed; provenance checks or required tools unavailable.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
