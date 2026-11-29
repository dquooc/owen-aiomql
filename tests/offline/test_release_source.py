'''Exercise the official source boundary with a disposable local Git repository.'''

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/windows'))

import build_engine
import release_engine
from release_provenance import BUILD_DEPENDENCIES, verify_manifest
from release_source import ENGINE, ENTRY, LEDGER, ProvenanceError, stage_release_source


class ReleaseSourceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sources = {
            ENGINE + '__init__.py': b'# engine fixture\n',
            ENGINE + 'main.py': b'# engine module\n',
            ENTRY: b'# entry fixture\n',
            LEDGER + '__init__.py': b'# ledger fixture\n',
            LEDGER + 'sqlite.py': b'# ledger module\n',
        }
        for name, content in self.sources.items():
            self.write(name, content)
        self.write('.gitignore', b'/build/\n/dist/\n/.env\n/*.sqlite3\n')
        self.git('init', '-q')
        self.git('add', '--all')
        self.git('-c', 'user.name=Offline fixture', '-c', 'user.email=offline@example.invalid',
                 '-c', 'commit.gpgsign=false', 'commit', '-qm', 'fixture')
        self.commit = self.git('rev-parse', 'HEAD').decode().strip()
        self.toolchain = {
            'python': '3.13.18',
            'pyinstaller': '6.16.0',
            'dependencies': dict.fromkeys(BUILD_DEPENDENCIES),
        }
        self.invocations = 0
        self.stage_transform = lambda staged, bundle, analysis: None

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.root, stderr=subprocess.PIPE)

    def write(self, path, content):
        path = self.root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def build(self, mode=build_engine.BuildMode.INTEGRATED, *, source_status=None):
        toolchain = dict(self.toolchain)
        if mode is build_engine.BuildMode.INTEGRATED:
            toolchain['dependencies'] = dict(toolchain['dependencies'], **build_engine.INTEGRATED_DEPENDENCIES)
        real_run = subprocess.run

        def packager(command, **kwargs):
            if 'PyInstaller' not in command:
                return real_run(command, **kwargs)
            self.invocations += 1
            staged = kwargs['cwd']
            self.assertNotEqual(staged, self.root)
            self.assertTrue(staged.is_relative_to(self.root / 'build'))
            self.assertEqual(Path(command[command.index('--paths') + 1]), staged / 'src')
            self.assertEqual(Path(command[-1]), staged / ENTRY)
            self.assertEqual(command[1:3], ['-I', '-B'])
            self.assertFalse(any(key.upper().startswith('PYTHON') for key in kwargs['env']))

            expected = {name: content for name, content in self.sources.items()
                        if mode is build_engine.BuildMode.INTEGRATED or not name.startswith(LEDGER)}
            self.assertEqual({p.relative_to(staged).as_posix(): p.read_bytes()
                              for p in staged.rglob('*') if p.is_file()}, expected)
            dist = Path(command[command.index('--distpath') + 1])
            bundle = dist / 'AIOMQL_Engine'
            self.write(bundle / 'AIOMQL_Engine.exe', b'EXE fixture')
            self.write(bundle / '_internal/python313.dll', b'Python fixture')
            analysis = [('engine_entry', str(staged / ENTRY), 'PYSOURCE'),
                        ('aiomql_engine', str(staged / (ENGINE + '__init__.py')), 'PYMODULE')]
            if mode is build_engine.BuildMode.INTEGRATED:
                self.write(bundle / '_internal/MetaTrader5/_core.cp313-win_amd64.pyd', b'SDK fixture')
                ledger_args = [command[position + 1] for position, flag in enumerate(command) if flag == '--add-data']
                self.assertEqual(ledger_args, [f'{staged / name}:aiomql/ledger'
                                               for name in sorted(expected) if name.startswith(LEDGER)])
                for name in expected:
                    if name.startswith(LEDGER):
                        destination = name.removeprefix('src/')
                        self.write(bundle / '_internal' / destination, (staged / name).read_bytes())
                        analysis.append((destination, str(staged / name), 'DATA'))
            self.stage_transform(staged, bundle, analysis)
            work = Path(command[command.index('--workpath') + 1])
            self.write(work / 'AIOMQL_Engine/Analysis-00.toc', repr((analysis,)).encode())
            return subprocess.CompletedProcess(command, 0)

        from contextlib import nullcontext
        source_gate = (nullcontext() if source_status is None else
                       patch.object(release_engine, 'git_source', return_value=source_status))
        with source_gate, patch.object(build_engine, 'ROOT', self.root), \
                patch.object(build_engine.sys, 'platform', 'win32'), \
                patch.object(release_engine, 'collect_toolchain', return_value=toolchain), \
                patch.object(build_engine.subprocess, 'run', side_effect=packager):
            self.assertEqual(release_engine.build_release(self.root, mode=mode), 0)
        dist = build_engine.distribution_dir(self.root, mode)
        manifest = json.loads((dist / 'AIOMQL_Engine.release.json').read_bytes())
        verify_manifest(dist / 'AIOMQL_Engine', manifest)
        return manifest

    def assert_rejected(self, message, *, invokes_packager=False, **kwargs):
        with self.assertRaisesRegex(ProvenanceError, message):
            self.build(**kwargs)
        self.assertEqual(self.invocations, int(invokes_packager))
        self.assertFalse(list(self.root.glob('dist/**/AIOMQL_Engine.release.json')))

    def test_clean_official_profiles_stage_only_exact_git_blobs(self):
        self.write('.env', b'ignored configuration fixture')
        self.write('acceptance.sqlite3', b'ignored ledger fixture')
        for mode in (build_engine.BuildMode.OFFLINE, build_engine.BuildMode.INTEGRATED):
            manifest = self.build(mode)
            self.assertEqual(manifest['schema_version'], 3)
            self.assertEqual(manifest['build_mode'], mode.value)
            self.assertEqual(manifest['source'], {'commit': self.commit, 'dirty': False})
            expected = {path for path in self.sources
                        if mode is build_engine.BuildMode.INTEGRATED or not path.startswith(LEDGER)}
            self.assertEqual({record['path'] for record in manifest['project_sources']}, expected)
            for record in manifest['project_sources']:
                path = record['path']
                self.assertEqual(record['git_blob'], self.git('rev-parse', f'{self.commit}:{path}').decode().strip())
                self.assertEqual(record['sha256'], sha256(self.git('show', f'{self.commit}:{path}')).hexdigest())
            self.assertFalse(any(item['path'].endswith(('.env', '.sqlite3')) for item in manifest['artifacts']))

    def test_ignored_checkout_ledger_module_is_rejected_even_with_clean_status(self):
        ignored = LEDGER + 'extra_fixture.py'
        (self.root / '.git/info/exclude').write_text(ignored + '\n', encoding='utf-8')
        self.write(ignored, b'# ignored fixture\n')
        self.assertEqual(self.git('status', '--porcelain=v1'), b'')
        self.assert_rejected('missing or extra checkout Python source')

    def test_untracked_module_is_rejected_before_packaging(self):
        self.write(ENGINE + 'extra_fixture.py', b'# untracked fixture\n')
        self.assert_rejected('official source must be clean')

    def test_modified_tracked_bytes_are_rejected_even_when_status_is_clean(self):
        name = LEDGER + 'sqlite.py'
        self.git('update-index', '--assume-unchanged', '--', name)
        self.write(name, b'# different checkout bytes\n')
        self.assertEqual(self.git('status', '--porcelain=v1'), b'')
        self.assert_rejected('checkout source bytes differ')

    def test_missing_tracked_module_is_rejected(self):
        name = LEDGER + 'sqlite.py'
        (self.root / name).unlink()
        self.assert_rejected('missing or extra checkout Python source',
                             source_status={'commit': self.commit, 'dirty': False})

    def test_different_checkout_commit_cannot_claim_reviewed_commit(self):
        self.write(LEDGER + 'sqlite.py', b'# second commit\n')
        self.git('-c', 'user.name=Offline fixture', '-c', 'user.email=offline@example.invalid',
                 '-c', 'commit.gpgsign=false', 'commit', '-qam', 'different source')
        self.assert_rejected('checked-out source commit mismatch',
                             source_status={'commit': self.commit, 'dirty': False})

    def test_stage_corruption_rejects_successful_packager_without_manifest(self):
        self.stage_transform = lambda stage, bundle, analysis: (stage / (LEDGER + 'sqlite.py')).write_bytes(b'different')
        self.assert_rejected('staged source bytes changed', invokes_packager=True)

    def test_off_stage_analysis_source_rejects_successful_packager(self):
        def replace_stage_source(stage, bundle, analysis):
            analysis[0] = ('engine_entry', str(self.root / ENTRY), 'PYSOURCE')
        self.stage_transform = replace_stage_source
        self.assert_rejected('project source collected outside staging', invokes_packager=True)

    def test_packaged_ledger_bytes_must_match_staged_git_blobs(self):
        def replace_output(stage, bundle, analysis):
            (bundle / '_internal/aiomql/ledger/sqlite.py').write_bytes(b'different')
        self.stage_transform = replace_output
        self.assert_rejected('packaged ledger differs from staged Git blobs', invokes_packager=True)

    def test_manifest_ledger_record_corruption_is_rejected(self):
        manifest = self.build()
        source = next(item for item in manifest['project_sources'] if item['path'] == LEDGER + 'sqlite.py')
        source['sha256'] = '0' * 64
        bundle = self.root / 'dist/integrated-read-only/AIOMQL_Engine'
        with self.assertRaisesRegex(ProvenanceError, 'packaged ledger differs from staged Git blobs'):
            verify_manifest(bundle, manifest)

    def test_crlf_checkout_is_staged_using_canonical_blob_bytes(self):
        self.write(LEDGER + 'sqlite.py', self.sources[LEDGER + 'sqlite.py'].replace(b'\n', b'\r\n'))
        with stage_release_source(self.root, self.commit, integrated=True) as stage:
            self.assertEqual((stage.root / (LEDGER + 'sqlite.py')).read_bytes(),
                             self.sources[LEDGER + 'sqlite.py'])
