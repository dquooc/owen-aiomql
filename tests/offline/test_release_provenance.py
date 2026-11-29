"""A19.1 fake-bundle contracts; never invoke PyInstaller or native MT5."""

from contextlib import nullcontext
from copy import deepcopy
from hashlib import sha256
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/windows'))


class ReleaseProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('release_provenance'),
                             'A19.1 release provenance foundation is missing')
        import release_provenance
        self.api = release_provenance
        self.temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.bundle = self.folder / 'AIOMQL_Engine'
        self.bundle.mkdir()
        (self.bundle / 'AIOMQL_Engine.exe').write_bytes(b'abc')
        (self.bundle / '_internal').mkdir()
        (self.bundle / '_internal/python313.dll').write_bytes(b'abc')
        self.source = {'commit': '95d1b7f1ae1209e359770dcdfe99bf373d919801', 'dirty': False}
        self.toolchain = {'python': '3.13.18', 'pyinstaller': '6.16.0',
                          'dependencies': {name: None for name in self.api.BUILD_DEPENDENCIES}}
        self.timestamp = datetime(2026, 11, 8, 9, 0, tzinfo=timezone.utc)

    def manifest(self, **overrides):
        values = dict(bundle=self.bundle, source=self.source, toolchain=self.toolchain,
                      built_at=self.timestamp, official=True)
        values.update(overrides)
        return self.api.create_manifest(**values)

    def test_inventory_covers_executable_and_nested_runtime_with_known_sha256(self):
        inventory = self.manifest()['artifacts']
        digest = 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'
        self.assertEqual(inventory, [
            {'path': 'AIOMQL_Engine.exe', 'size_bytes': 3, 'sha256': digest},
            {'path': '_internal/python313.dll', 'size_bytes': 3, 'sha256': digest}])

    def test_stable_schema_canonical_json_and_utc_timestamp(self):
        first, second = self.manifest(), self.manifest()
        self.assertEqual(self.api.canonical_json(first), self.api.canonical_json(second))
        self.assertEqual(set(first), {'schema_version', 'product', 'release_kind', 'source',
                                     'toolchain', 'built_at_utc', 'bundle_format', 'artifacts'})
        self.assertEqual(first['schema_version'], 1)
        self.assertEqual(first['built_at_utc'], '2026-11-08T09:00:00Z')
        self.assertNotIn(str(self.folder), self.api.canonical_json(first))

    def test_integrated_manifest_requires_native_core_ledger_and_pinned_dependencies(self):
        mode = self.api.BuildMode.INTEGRATED
        toolchain = deepcopy(self.toolchain)
        toolchain['dependencies'].update(self.api.INTEGRATED_DEPENDENCIES)
        build = lambda: self.manifest(toolchain=deepcopy(toolchain), mode=mode)

        with self.assertRaises(self.api.ProvenanceError):
            build()
        sdk = self.bundle / '_internal/MetaTrader5/_core.cp313-win_amd64.pyd'
        sdk.parent.mkdir()
        sdk.write_bytes(b'native fixture')
        with self.assertRaises(self.api.ProvenanceError):
            build()
        ledger = self.bundle / '_internal/aiomql/ledger/__init__.py'
        ledger.parent.mkdir(parents=True)
        ledger.write_text('# ledger fixture')
        manifest = build()
        self.assertEqual((manifest['schema_version'], manifest['build_mode']), (2, mode.value))
        self.assertEqual(self.api.canonical_json(manifest), self.api.canonical_json(build()))
        self.api.verify_manifest(self.bundle, manifest)
        with self.assertRaises(self.api.ProvenanceError):
            self.manifest()
        unexpected = sdk.with_name('extra.pyd')
        unexpected.write_bytes(b'unexpected file')
        with self.assertRaises(self.api.ProvenanceError):
            self.api.verify_manifest(self.bundle, manifest)
        unexpected.unlink()
        toolchain['dependencies']['numpy'] = '0.0'
        with self.assertRaises(self.api.ProvenanceError):
            build()
        sdk.write_bytes(b'changed native fixture')
        with self.assertRaises(self.api.ProvenanceError):
            self.api.verify_manifest(self.bundle, manifest)

    def test_environment_secret_values_never_enter_metadata(self):
        import os
        with patch.dict(os.environ, {'AWS_SECRET_ACCESS_KEY': 'sentinel-not-a-real-secret'}):
            encoded = self.api.canonical_json(self.manifest())
        self.assertNotIn('sentinel-not-a-real-secret', encoded)
        self.assertNotIn('AWS_SECRET_ACCESS_KEY', encoded)

    def test_creation_order_does_not_change_inventory_and_paths_use_forward_slashes(self):
        (self.bundle / '_internal/z.dll').write_bytes(b'z')
        (self.bundle / '_internal/a.dll').write_bytes(b'a')
        paths = [record['path'] for record in self.manifest()['artifacts']]
        self.assertEqual(paths, ['AIOMQL_Engine.exe', '_internal/a.dll',
                                 '_internal/python313.dll', '_internal/z.dll'])

    def test_missing_executable_missing_directory_and_empty_bundle_fail(self):
        (self.bundle / 'AIOMQL_Engine.exe').unlink()
        with self.assertRaises(self.api.ProvenanceError):
            self.manifest()
        with self.assertRaises(self.api.ProvenanceError):
            self.api.inventory_bundle(self.folder / 'absent')

    def test_executable_without_runtime_payload_is_incomplete(self):
        (self.bundle / '_internal/python313.dll').unlink()
        with self.assertRaises(self.api.ProvenanceError):
            self.manifest()
        (self.bundle / '_internal').rmdir()
        with self.assertRaises(self.api.ProvenanceError):
            self.manifest()

    def test_recognizable_database_and_private_key_rejected_even_if_renamed(self):
        payload = self.bundle / '_internal/resources.dat'
        for sample in (b'SQLite format 3\x00' + bytes(1024),
                       b'-----BEGIN OPENSSH PRIVATE KEY-----\nfictional-key-data\n'):
            with self.subTest(format=sample[:6]):
                payload.write_bytes(sample)
                with self.assertRaises(self.api.ProvenanceError) as error:
                    self.manifest()
                self.assertNotIn(str(self.bundle), str(error.exception))

    def test_contaminated_bundles_fail_instead_of_hiding_unhashed_files(self):
        for relative in ('.env', '.env.production', '_internal/credentials.json',
                         'ledger.sqlite3', 'ledger.sqlite3-wal', 'cache.db-shm',
                         '__pycache__/module.pyc', '.aws/config', 'private.key',
                         'output.tmp', 'MetaTrader5/sdk.pyd', '_internal/.netrc'):
            with self.subTest(relative=relative):
                path = self.bundle / relative
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b'sensitive fixture')
                try:
                    with self.assertRaises(self.api.ProvenanceError) as error:
                        self.manifest()
                    self.assertNotIn('sensitive fixture', str(error.exception))
                    self.assertNotIn(str(self.folder), str(error.exception))
                finally:
                    path.unlink()
                    if path.parent not in (self.bundle, self.bundle / '_internal'):
                        path.parent.rmdir()

    def test_symlinks_are_rejected(self):
        external = self.folder / 'external.dll'
        external.write_bytes(b'external')
        link = self.bundle / 'linked.dll'
        try:
            link.symlink_to(external)
        except OSError:
            self.skipTest('Host does not permit symlink creation')
        with self.assertRaises(self.api.ProvenanceError):
            self.manifest()

    def test_manifest_rejects_case_collisions_and_unsorted_records(self):
        manifest = self.manifest()
        manifest['artifacts'].append(dict(manifest['artifacts'][0], path='aiomql_engine.EXE'))
        with self.assertRaises(self.api.ProvenanceError):
            self.api.verify_manifest(self.bundle, manifest)
        manifest = self.manifest()
        manifest['artifacts'].reverse()
        with self.assertRaises(self.api.ProvenanceError):
            self.api.verify_manifest(self.bundle, manifest)

    def test_unsafe_relative_path_spellings_are_rejected(self):
        for name in ('../outside', '/absolute', 'C:/Users/name', 'a\\b', 'a//b',
                     './a', 'a/../b', 'a:b', 'a/CON', 'a/file. ', 'a\nfile'):
            with self.subTest(name=name), self.assertRaises(self.api.ProvenanceError):
                self.api.validate_artifact_path(name)

    def test_official_dirty_source_rejected_and_development_explicitly_marked(self):
        dirty = dict(self.source, dirty=True)
        with self.assertRaises(self.api.ProvenanceError):
            self.manifest(source=dirty)
        manifest = self.manifest(source=dirty, official=False)
        self.assertEqual(manifest['release_kind'], 'development')
        self.assertTrue(manifest['source']['dirty'])

    def test_bad_source_or_toolchain_values_cannot_leak_paths(self):
        for source in ({'commit': '/private/path', 'dirty': False},
                       {'commit': self.source['commit'], 'dirty': 'false'},
                       dict(self.source, password='secret')):
            with self.assertRaises(self.api.ProvenanceError):
                self.manifest(source=source)
        toolchain = deepcopy(self.toolchain)
        toolchain['dependencies']['unrequested-package'] = '1.0'
        with self.assertRaises(self.api.ProvenanceError):
            self.manifest(toolchain=toolchain)
        with self.assertRaises(self.api.ProvenanceError):
            self.manifest(built_at=self.timestamp.replace(tzinfo=None))

    def test_verification_detects_modified_missing_and_extra_bundle_files(self):
        manifest = self.manifest()
        self.api.verify_manifest(self.bundle, manifest)
        dll = self.bundle / '_internal/python313.dll'
        dll.write_bytes(b'changed')
        with self.assertRaises(self.api.ProvenanceError):
            self.api.verify_manifest(self.bundle, manifest)
        dll.unlink()
        with self.assertRaises(self.api.ProvenanceError):
            self.api.verify_manifest(self.bundle, manifest)
        dll.write_bytes(b'abc')
        (self.bundle / 'extra.dll').write_bytes(b'extra')
        with self.assertRaises(self.api.ProvenanceError):
            self.api.verify_manifest(self.bundle, manifest)

    def test_verifier_rejects_unknown_schema_and_fields(self):
        for changes in ({'schema_version': 2}, {'password': 'secret'},
                        {'release_kind': 'official', 'source': dict(self.source, dirty=True)}):
            manifest = dict(self.manifest(), **changes)
            with self.assertRaises(self.api.ProvenanceError):
                self.api.verify_manifest(self.bundle, manifest)

    def test_manifest_is_written_outside_the_bundle_and_round_trips(self):
        manifest = self.manifest()
        output = self.folder / 'AIOMQL_Engine.release.json'
        self.api.write_manifest(output, self.bundle, manifest)
        self.assertEqual(json.loads(output.read_text(encoding='utf-8')), manifest)
        with self.assertRaises(self.api.ProvenanceError):
            self.api.write_manifest(self.bundle / 'release.json', self.bundle, manifest)

    def test_successful_mocked_build_writes_verifiable_sidecar_for_official_and_development(self):
        import release_engine
        dist_bundle = self.folder / 'dist' / 'AIOMQL_Engine'
        dist_bundle.mkdir(parents=True)
        (dist_bundle / 'AIOMQL_Engine.exe').write_bytes(b'abc')
        (dist_bundle / '_internal').mkdir()
        (dist_bundle / '_internal/python313.dll').write_bytes(b'abc')
        for official in (True, False):
            source = dict(self.source, dirty=not official)
            staged = Mock(records=tuple(
                {'path': name, 'git_blob': '1' * 40, 'sha256': sha256(b'fixture').hexdigest()}
                for name in ('src/aiomql_engine/__init__.py', 'tools/windows/engine_entry.py')))
            with patch.object(release_engine, 'stage_release_source', return_value=nullcontext(staged)), \
                    patch.object(release_engine.build_engine, 'ROOT', self.folder), \
                    patch.object(release_engine, 'git_source', return_value=source), \
                    patch.object(release_engine, 'collect_toolchain', return_value=self.toolchain), \
                    patch.object(release_engine.build_engine, 'main', return_value=0):
                self.assertEqual(release_engine.build_release(self.folder, official=official), 0)
            manifest = json.loads((self.folder / 'dist/AIOMQL_Engine.release.json').read_text())
            self.api.verify_manifest(dist_bundle, manifest)
            self.assertEqual(manifest['source'], source)
            self.assertEqual(manifest['release_kind'], 'official' if official else 'development')

    def test_git_source_records_only_sha_and_dirty_without_status_paths(self):
        responses = [Mock(returncode=0, stdout=self.source['commit'] + '\n'),
                     Mock(returncode=0, stdout='?? do-not-record-this-path\n')]
        with patch.object(self.api.subprocess, 'run', side_effect=responses):
            self.assertEqual(self.api.git_source(ROOT), dict(self.source, dirty=True))

    def test_toolchain_queries_allowlisted_metadata_without_importing_packages(self):
        queried = []
        def version(name):
            queried.append(name)
            return '6.16.0' if name == 'PyInstaller' else '1.0'
        with patch.object(self.api.metadata, 'version', side_effect=version):
            toolchain = self.api.collect_toolchain()
        self.assertEqual(set(queried), {'PyInstaller', *self.api.BUILD_DEPENDENCIES})
        self.assertEqual(toolchain['pyinstaller'], '6.16.0')

    def test_fresh_offline_import_and_verification_do_not_load_native_or_legacy_code(self):
        script = '''
import importlib.abc, sys
sys.path.insert(0, 'tools/windows')
class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, *args):
        if fullname.split('.')[0] in ('MetaTrader5', 'aiomql', 'PyInstaller'):
            raise AssertionError('native, legacy or packager import')
sys.meta_path.insert(0, Block())
import release_provenance, release_engine
assert 'MetaTrader5' not in sys.modules
'''
        process = subprocess.run([sys.executable, '-B', '-c', script], cwd=ROOT,
                                 capture_output=True, text=True, timeout=15)
        self.assertEqual(process.returncode, 0, process.stderr)


class ReleaseBuildGateTests(unittest.TestCase):
    def test_non_windows_release_cli_does_no_source_or_build_work(self):
        import release_engine
        import contextlib
        import io
        with patch.object(release_engine.sys, 'platform', 'linux'), \
                patch.object(release_engine, 'build_release', side_effect=AssertionError('build')), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(release_engine.main([]), 2)

    def test_dirty_official_source_never_invokes_builder(self):
        import release_engine
        dirty = {'commit': '95d1b7f1ae1209e359770dcdfe99bf373d919801', 'dirty': True}
        with patch.object(release_engine, 'git_source', return_value=dirty), \
                patch.object(release_engine.build_engine, 'main', side_effect=AssertionError('build')):
            with self.assertRaises(release_engine.ProvenanceError):
                release_engine.build_release(ROOT, official=True)

    def test_failed_build_or_changed_head_emits_no_manifest(self):
        import release_engine
        clean = {'commit': '95d1b7f1ae1209e359770dcdfe99bf373d919801', 'dirty': False}
        toolchain = {'python': '3.13.18', 'pyinstaller': '6.16.0', 'dependencies': {}}
        staging = lambda *args, **kwargs: nullcontext(Mock())
        with patch.object(release_engine, 'stage_release_source', side_effect=staging), \
                patch.object(release_engine, 'git_source', return_value=clean), \
                patch.object(release_engine, 'collect_toolchain', return_value=toolchain), \
                patch.object(release_engine.build_engine, 'main', return_value=7), \
                patch.object(release_engine, 'write_manifest', side_effect=AssertionError('manifest')):
            self.assertEqual(release_engine.build_release(ROOT), 7)
        changed = dict(clean, commit='1' * 40)
        with patch.object(release_engine, 'stage_release_source', side_effect=staging), \
                patch.object(release_engine, 'git_source', side_effect=[clean, changed]), \
                patch.object(release_engine, 'collect_toolchain', return_value=toolchain), \
                patch.object(release_engine.build_engine, 'main', return_value=0), \
                patch.object(release_engine, 'write_manifest', side_effect=AssertionError('manifest')):
            with self.assertRaises(release_engine.ProvenanceError):
                release_engine.build_release(ROOT)


if __name__ == '__main__':
    unittest.main()
