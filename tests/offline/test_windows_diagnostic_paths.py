"""A38.1 Windows short-path compatibility with the diagnostic read guard."""

from contextlib import redirect_stdout
import ctypes
from ctypes import create_unicode_buffer
from ctypes import wintypes
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import platform
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))

from aiomql_engine.diagnostics import main
from aiomql_engine.journal import OperationalJournal


@unittest.skipUnless(os.name=='nt','Windows pathname semantics')
class WindowsDiagnosticPathTests(unittest.TestCase):
    def test_short_name_expansion_does_not_reject_a_valid_journal(self):
        parent=Path(os.environ['LOCALAPPDATA'])/'Temp'
        with tempfile.TemporaryDirectory(dir=parent) as folder:
            path=Path(folder)/'long diagnostic journal fixture.sqlite3'
            OperationalJournal.create(path)
            kernel=ctypes.WinDLL('kernel32',use_last_error=True)
            buffer=create_unicode_buffer(32768)
            short=kernel.GetShortPathNameW
            short.argtypes=(wintypes.LPCWSTR,wintypes.LPWSTR,wintypes.DWORD)
            short.restype=wintypes.DWORD
            size=short(str(path),buffer,len(buffer))
            self.assertGreater(size,0)
            alias=Path(buffer.value)
            self.assertNotEqual(alias,path.resolve(), 'Fixture must reproduce a short-name spelling difference')
            expand=kernel.GetLongPathNameW
            expand.argtypes=short.argtypes
            expand.restype=wintypes.DWORD
            size=expand(str(alias),buffer,len(buffer))
            self.assertGreater(size,0)
            self.assertEqual(Path(buffer.value),alias.resolve(strict=True))
            before={p.name:sha256(p.read_bytes()).hexdigest() for p in path.parent.iterdir()}
            out=io.StringIO()
            with redirect_stdout(out):
                code=main(['status','--journal',str(alias),'--json'])
            self.assertEqual((code,json.loads(out.getvalue()).get('total_events')), (0,0), out.getvalue())
            self.assertEqual({p.name:sha256(p.read_bytes()).hexdigest() for p in path.parent.iterdir()},before)

    def test_ci_temp_path_probe_reports_only_operation_metadata(self):
        if os.environ.get('GITHUB_ACTIONS')!='true':
            return
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'probe.sqlite3'
            OperationalJournal.create(path)
            resolved=path.resolve(strict=True)
            kernel=ctypes.WinDLL('kernel32',use_last_error=True)
            expand=kernel.GetLongPathNameW
            expand.argtypes=(wintypes.LPCWSTR,wintypes.LPWSTR,wintypes.DWORD)
            expand.restype=wintypes.DWORD
            buffer=create_unicode_buffer(32768)
            size=expand(str(path.absolute()),buffer,len(buffer))
            classification=('short_name_expansion' if path.absolute()!=resolved and size
                            and Path(buffer.value)==resolved else 'canonical_spelling')
            print(json.dumps({'stage':'GetLongPathNameW_and_cli_canonical_comparison',
                              'winerror':0 if size else ctypes.get_last_error(),
                              'access':0,'sharing':0,'classification':classification,
                              'python':platform.python_version(),'windows':platform.win32_ver()[1]},sort_keys=True))
            self.assertGreater(size,0)
            self.assertEqual(Path(buffer.value),resolved)
