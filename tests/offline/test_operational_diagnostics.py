"""A36 read-only diagnostics against disposable operational journals."""

from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from hashlib import sha256
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('aiomql_engine.diagnostics'), 'A36 diagnostics missing')
        from aiomql_engine.diagnostics import main
        from aiomql_engine.journal import OperationalJournal
        from aiomql_engine.supervisor import SupervisorEvent, SupervisorState
        self.main = main
        self.Journal, self.Event, self.State = OperationalJournal, SupervisorEvent, SupervisorState
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'operations.sqlite3'
        self.journal = self.Journal.create(self.path)
        self.run = uuid4()
        self.now = datetime(2026, 1, 2, tzinfo=timezone.utc)

    def event(self, state, sequence, run=None):
        kind = 'SUPERVISOR_CREATED' if state == 'CREATED' else 'ENGINE_' + state
        event = self.Event(kind, self.now, self.State(state), None)
        return self.journal.append(run_id=run or self.run, sequence=sequence, event=event)

    def invoke(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = self.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def call(self, *args):
        code, out, err = self.invoke(*args, '--journal', str(self.path), '--json')
        self.assertEqual((code, err), (0, ''), out + err)
        return json.loads(out)

    def fingerprint(self):
        return {p.name: sha256(p.read_bytes()).hexdigest()
                for p in self.path.parent.iterdir() if p.is_file()}

    def test_empty_summary_has_explicit_unknowns_and_stable_fields(self):
        result = self.call('status')
        self.assertEqual(result, {
            'schema_version': 1, 'capacity': 100000, 'total_events': 0,
            'utilization': 0.0, 'distinct_runs': 0, 'latest_run_id': None,
            'latest_event_timestamp': None, 'latest_known_lifecycle_state': None,
            'incomplete_runs': 0, 'failed_runs': 0, 'live_state': None,
            'reconciliation': None, 'checkpoint_approval': None,
            'durability_evidence': 'CONFIRMED_PERSISTED_EVENTS_ONLY',
        })
        self.assertEqual(self.call('journal', 'summary'), result)

    def test_incomplete_and_failed_runs_are_persisted_observations(self):
        self.event('CREATED', 1)
        self.event('STARTING', 2)
        self.event('RUNNING', 3)
        other = uuid4()
        self.event('CREATED', 1, other)
        self.event('STARTING', 2, other)
        self.event('FAILED', 3, other)
        before = self.fingerprint()
        data = self.call('status')
        self.assertEqual((data['total_events'], data['distinct_runs'], data['incomplete_runs'],
                          data['failed_runs']), (6, 2, 1, 1))
        self.assertEqual(data['latest_run_id'], str(other))
        self.assertEqual(data['latest_known_lifecycle_state'], 'FAILED')
        self.assertIsNone(data['live_state'])
        self.assertEqual(data['latest_event_timestamp'], '2026-01-02T00:00:00.000000Z')
        self.assertEqual(self.fingerprint(), before)

    def test_read_only_summary_and_events_never_start_supervisor_or_access_deal_ledger(self):
        self.event('CREATED', 1)
        before = self.fingerprint()
        with patch('aiomql_engine.supervisor.EngineSupervisor.__init__', side_effect=AssertionError('supervisor')), \
             patch('aiomql_engine.entrypoint.compose_runtime', side_effect=AssertionError('runtime')), \
             patch('aiomql_engine.ledger_api.load_ledger', side_effect=AssertionError('ledger')):
            self.call('status')
            self.call('journal', 'events', '--limit', '1')
        self.assertEqual(self.fingerprint(), before)

    def test_latest_and_cursor_pagination_with_run_and_kind_filters(self):
        first = self.event('CREATED', 1)
        other = uuid4()
        second = self.event('CREATED', 1, other)
        third = self.event('STARTING', 2)
        latest = self.call('journal', 'events', '--limit', '2')
        self.assertEqual([e['event_id'] for e in latest['events']], [third.event_id, second.event_id])
        self.assertEqual(latest['order'], 'event_id_desc')
        page = self.call('journal', 'events', '--limit', '1', '--after', str(first.event_id))
        self.assertEqual(page['events'][0]['event_id'], second.event_id)
        self.assertEqual(page['next_cursor'], second.event_id)
        filtered = self.call('journal', 'events', '--limit', '5', '--after', '0',
                             '--run-id', str(self.run), '--kind', 'ENGINE_STARTING')
        self.assertEqual([e['event_id'] for e in filtered['events']], [third.event_id])
        self.assertIsNone(self.call('journal', 'events', '--limit', '5', '--after', '999')['next_cursor'])

    def test_limits_and_invalid_arguments_are_sanitized(self):
        for options in ([], ['--limit','0'], ['--limit','501'], ['--limit','-1'],
                        ['--limit','1','--after','-1'], ['--limit','1','--after',str(2**64)],
                        ['--limit','1','--kind','private-secret'], ['--limit','1','--run-id','private-secret'],
                        ['--limit','private-secret']):
            with self.subTest(options=options):
                code, out, err = self.invoke('journal','events',*options,'--journal',str(self.path),'--json')
                self.assertEqual(code, 2)
                data = json.loads(out)
                self.assertEqual(data['error'], 'INVALID_ARGUMENTS')
                self.assertEqual(err, '')
                self.assertNotIn('private-secret', out)
                self.assertNotIn(str(self.path), out)

    def test_missing_corrupt_wrong_schema_and_deal_ledger_do_not_mutate_files(self):
        for case in ('missing','corrupt','schema','ledger'):
            with self.subTest(case=case):
                path = self.path.parent / (case + '.sqlite3')
                if case == 'corrupt':
                    path.write_bytes(b'private-corrupt')
                elif case == 'schema':
                    self.Journal.create(path)
                    with closing(sqlite3.connect(path, isolation_level=None)) as db:
                        db.execute('PRAGMA user_version = 99')
                elif case == 'ledger':
                    from aiomql_engine.ledger_api import load_ledger
                    with closing(load_ledger().SQLiteDealRepository(path)):
                        pass
                before = self.fingerprint()
                code, out, err = self.invoke('status','--journal',str(path),'--json')
                self.assertNotEqual(code, 0)
                self.assertIsNotNone(json.loads(out)['error'])
                self.assertNotIn(str(path), out+err)
                self.assertEqual(self.fingerprint(), before)

    def test_read_only_file_and_capacity_boundary_are_queryable(self):
        path = self.path.parent / 'full.sqlite3'
        journal = self.Journal.create(path, capacity=1)
        entry = journal.append(run_id=self.run, sequence=1,
            event=self.Event('SUPERVISOR_CREATED',self.now,self.State.CREATED,None))
        self.assertEqual(journal.append(run_id=self.run,sequence=1,
            event=self.Event('SUPERVISOR_CREATED',self.now,self.State.CREATED,None)), entry)
        before = self.fingerprint()
        path.chmod(stat.S_IREAD)
        try:
            code, out, err = self.invoke('status','--journal',str(path),'--json')
            self.assertEqual((code,err), (0,''))
            self.assertEqual(json.loads(out)['utilization'],1.0)
        finally:
            path.chmod(stat.S_IREAD | stat.S_IWRITE)
        self.assertEqual(self.fingerprint(), before)

    def test_hardlink_alias_is_rejected(self):
        alias = self.path.parent / 'alias.sqlite3'
        os.link(self.path, alias)
        before = self.fingerprint()
        code, out, err = self.invoke('status','--journal',str(alias),'--json')
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(out)['error'], 'UNAVAILABLE')
        self.assertEqual(self.fingerprint(), before)

    def test_locked_journal_is_reported_without_repair(self):
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute('BEGIN EXCLUSIVE')
            before = self.fingerprint()
            code, out, err = self.invoke('status','--journal',str(self.path),'--json')
            self.assertEqual(code, 3)
            self.assertEqual(json.loads(out)['error'], 'LOCKED')
            self.assertEqual(self.fingerprint(), before)
            db.rollback()

    def test_access_denied_and_unexpected_failure_do_not_print_raw_errors(self):
        with patch('aiomql_engine.diagnostics.OperationalJournal', side_effect=PermissionError('private-path')):
            code, out, err = self.invoke('status','--journal',str(self.path),'--json')
        self.assertEqual(code,3)
        self.assertEqual(json.loads(out)['error'],'UNAVAILABLE')
        self.assertNotIn('private-path',out+err)

    def test_human_output_explains_unknown_live_state(self):
        self.event('CREATED',1)
        self.event('STARTING',2)
        self.event('RUNNING',3)
        code,out,err=self.invoke('status','--journal',str(self.path))
        self.assertEqual((code,err),(0,''))
        self.assertIn('RUNNING',out)
        self.assertIn('Live state: UNKNOWN',out)
        self.assertIn('Potentially incomplete runs: 1',out)
        self.assertNotIn(str(self.path),out)

    def test_module_cli_ignores_native_engine_configuration(self):
        code = """
import runpy, sys
from unittest.mock import patch
sys.argv=['diagnostics','status','--journal',sys.argv[1],'--json']
with patch('aiomql_engine.supervisor.EngineSupervisor.__init__',side_effect=AssertionError('supervisor')), \\
     patch('aiomql_engine.entrypoint.compose_runtime',side_effect=AssertionError('runtime')):
    try:
        runpy.run_module('aiomql_engine.diagnostics',run_name='__main__')
    except SystemExit as error:
        assert error.code == 0
assert 'MetaTrader5' not in sys.modules
assert 'aiomql' not in sys.modules
"""
        result=subprocess.run([sys.executable,'-S','-B','-c',code,str(self.path)],cwd=ROOT,timeout=10,
            env={**os.environ,'PYTHONPATH':str(ROOT/'src'),'AIOMQL_ENGINE_MT5_ENABLED':'true',
                 'AIOMQL_ENGINE_RECOVERY_ENABLED':'true'},capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIsNone(json.loads(result.stdout)['live_state'])


    def test_wal_mode_is_rejected_before_sqlite_can_touch_shared_memory(self):
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            self.assertEqual(db.execute('PRAGMA journal_mode = WAL').fetchone()[0], 'wal')
            self.event('CREATED', 1)
            before = self.fingerprint()
            with patch('aiomql_engine.journal.sqlite3.connect', side_effect=AssertionError('SQLite must not open WAL')):
                code, out, err = self.invoke('status','--journal',str(self.path),'--json')
            self.assertEqual((code,json.loads(out)['error']), (3,'INCOMPATIBLE'))
            self.assertEqual(self.fingerprint(),before)

    def test_all_sqlite_connections_use_read_only_uri(self):
        self.event('CREATED',1)
        connect=sqlite3.connect
        uris=[]
        def read_only(*args,**kwargs):
            self.assertTrue(kwargs.get('uri'))
            self.assertTrue(str(args[0]).endswith('?mode=ro'))
            uris.append(args[0])
            return connect(*args,**kwargs)
        with patch('aiomql_engine.journal.sqlite3.connect',side_effect=read_only):
            self.call('journal','summary')
            self.call('journal','events','--limit','1')
        self.assertTrue(uris)
