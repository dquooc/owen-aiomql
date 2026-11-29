"""A37 adversarial diagnostics tests using disposable local files only."""

from contextlib import closing, redirect_stdout, redirect_stderr
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from aiomql_engine.diagnostics import main
from aiomql_engine.journal import OperationalJournal, JournalError
from aiomql_engine.supervisor import SupervisorEvent, SupervisorState


class A37DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path=Path(self.folder.name)/'operations.sqlite3'
        self.journal=OperationalJournal.create(self.path)
        self.journal.append(run_id=uuid4(),sequence=1,event=SupervisorEvent(
            'SUPERVISOR_CREATED',datetime(2026,1,1,tzinfo=timezone.utc),SupervisorState.CREATED,None))

    def files(self):
        return {p.name:sha256(p.read_bytes()).hexdigest() for p in self.path.parent.iterdir() if p.is_file()}

    def test_underlying_readonly_handle_rejects_wal_without_sidecars(self):
        with closing(sqlite3.connect(self.path,isolation_level=None)) as db:
            self.assertEqual(db.execute('PRAGMA journal_mode=WAL').fetchone(),('wal',))
        before=self.files()
        with self.assertRaises(JournalError) as error:
            OperationalJournal(self.path,read_only=True)
        self.assertEqual(error.exception.code,'INCOMPATIBLE')
        self.assertEqual(self.files(),before)

    def test_existing_handle_rejects_mode_change_before_summary_and_events(self):
        reader=OperationalJournal(self.path,read_only=True)
        with closing(sqlite3.connect(self.path,isolation_level=None)) as db:
            db.execute('PRAGMA journal_mode=WAL')
        before=self.files()
        for query in (reader.summary,lambda:reader.latest(limit=1),lambda:reader.after(0,limit=1)):
            with self.subTest(query=query):
                with self.assertRaises(JournalError) as error:
                    query()
                self.assertEqual(error.exception.code,'INCOMPATIBLE')
                self.assertEqual(self.files(),before)

    def test_uri_characters_are_literal_and_readonly(self):
        special=self.path.parent/'space # percent% question?.sqlite3'
        if os.name=='nt':
            special=special.with_name('space # percent%.sqlite3')
        self.path.rename(special)
        before=self.files()
        reader=OperationalJournal(special,read_only=True)
        self.assertEqual(reader.summary().stored,1)
        self.assertEqual(reader.after(0,limit=1)[0].event_id,1)
        out,err=io.StringIO(),io.StringIO()
        with redirect_stdout(out),redirect_stderr(err):
            code=main(['status','--journal',str(special),'--json'])
        self.assertEqual((code,err.getvalue()),(0,''))
        self.assertEqual(json.loads(out.getvalue())['total_events'],1)
        self.assertEqual(self.files(),before)

    @unittest.skipUnless(os.name=='nt','Windows sharing semantics')
    def test_input_cannot_be_replaced_or_switched_to_wal_during_sqlite_open(self):
        reader=OperationalJournal(self.path,read_only=True)
        replacement=self.path.parent/'replacement.sqlite3'
        OperationalJournal.create(replacement)
        connect=sqlite3.connect
        attempts=[]
        def attacked(*args,**kwargs):
            if 'mode=ro' in str(args[0]):
                try:
                    os.replace(replacement,self.path)
                except PermissionError:
                    attempts.append('replacement denied')
                else:
                    self.fail('input replaced after validation')
                moved=self.path.parent.with_name(self.path.parent.name+'.renamed')
                try:
                    self.path.parent.rename(moved)
                except PermissionError:
                    attempts.append('parent replacement denied')
                else:
                    moved.rename(self.path.parent)
                    self.fail('ancestor renamed after validation')
                try:
                    writer=connect(self.path,isolation_level=None)
                except sqlite3.Error:
                    attempts.append('writer denied')
                else:
                    try:
                        writer.execute('PRAGMA journal_mode=WAL').fetchone()
                    except sqlite3.Error:
                        attempts.append('writer denied')
                    else:
                        self.fail('writer changed mode while input was pinned')
                    finally:
                        writer.close()
            return connect(*args,**kwargs)
        before=self.files()
        with patch('aiomql_engine.journal.sqlite3.connect',side_effect=attacked):
            self.assertEqual(reader.summary().stored,1)
        self.assertEqual(attempts,['replacement denied','parent replacement denied','writer denied'])
        self.assertEqual(self.files(),before)

    def test_deal_ledger_swapped_before_query_is_rejected_without_writes(self):
        from aiomql_engine.ledger_api import load_ledger
        reader=OperationalJournal(self.path,read_only=True)
        ledger=self.path.parent/'deal.sqlite3'
        with closing(load_ledger().SQLiteDealRepository(ledger)):
            pass
        os.replace(ledger,self.path)
        before=self.files()
        with self.assertRaises(JournalError):
            reader.summary()
        self.assertEqual(self.files(),before)

    def test_symlink_and_directory_aliases_rejected_when_supported(self):
        alias=self.path.parent/'alias.sqlite3'
        try:
            alias.symlink_to(self.path)
        except OSError:
            self.skipTest('Host does not permit symlink creation')
        before=self.files()
        out=io.StringIO()
        with redirect_stdout(out):
            code=main(['status','--journal',str(alias),'--json'])
        self.assertEqual(code,3)
        self.assertEqual(json.loads(out.getvalue())['error'],'UNAVAILABLE')
        self.assertEqual(self.files(),before)


    @unittest.skipUnless(os.name=='nt','Windows junctions')
    def test_windows_junction_path_is_rejected(self):
        target=self.path.parent/'real'
        target.mkdir()
        (target/self.path.name).write_bytes(self.path.read_bytes())
        alias=self.path.parent/'junction'
        def quoted(path):
            return "'" + str(path).replace("'", "''") + "'"
        command="$ErrorActionPreference='Stop'; New-Item -ItemType Junction -Path " + quoted(alias) + " -Target " + quoted(target) + " | Out-Null"
        response=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',command],
                                capture_output=True,timeout=15)
        self.assertEqual(response.returncode,0,response.stderr.decode(errors='replace'))
        out=io.StringIO()
        before=self.files()
        with redirect_stdout(out):
            code=main(['status','--journal',str(alias/self.path.name),'--json'])
        self.assertEqual((code,json.loads(out.getvalue())['error']),(3,'UNAVAILABLE'))
        self.assertEqual(self.files(),before)

    def test_relative_path_and_hostile_cursor_keep_json_private(self):
        before=self.files()
        previous=Path.cwd()
        try:
            os.chdir(self.path.parent)
            out=io.StringIO()
            with redirect_stdout(out):
                code=main(['journal','events','--journal',self.path.name,'--limit','1','--after','0','--json'])
            self.assertEqual(code,0)
            self.assertEqual(len(json.loads(out.getvalue())['events']),1)
            out=io.StringIO()
            with redirect_stdout(out):
                code=main(['journal','events','--journal',self.path.name,'--limit','1','--after','private-path?mode=rw','--json'])
            self.assertEqual((code,json.loads(out.getvalue())['error']),(2,'INVALID_ARGUMENTS'))
            self.assertNotIn('private-path',out.getvalue())
        finally:
            os.chdir(previous)
        self.assertEqual(self.files(),before)
