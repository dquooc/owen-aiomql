"""Opt-in Windows acceptance of one A17 recovery against a registered demo ledger.

Run in a fresh process with AIOMQL_RUN_A17_NATIVE_TESTS=1 and explicit
AIOMQL_ENGINE_* recovery settings. DATABASE_PATH must name a dedicated,
already provisioned SQLite file inside this checkout. This runner does not
register accounts, authenticate, retry, or submit broker mutations.
"""

from contextlib import closing
from datetime import datetime, timedelta, timezone
from importlib import import_module
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))

from aiomql_engine import compose_runtime
from aiomql_engine.config import load_config
from aiomql_engine.ledger_api import load_ledger
from aiomql_engine.mt5_readonly import MT5ReadOnlySession
from aiomql_engine.runtime_status import ReconciliationState, RuntimeState
from aiomql_engine.safety import evaluate_startup_safety


def require(condition, stage):
    if not condition:
        raise RuntimeError('A17 acceptance failed: ' + stage)


def run_acceptance(config, *, sdk_loader=None, horizon=None):
    """Run one bounded recovery; return only non-identifying acceptance facts."""
    decision = evaluate_startup_safety(config)
    require(decision.recovery_execution and decision.read_only_mt5 and decision.dry_run
            and decision.read_only and not decision.order_submission and not decision.live_trading,
            'read-only recovery safety decision')
    path = config.database_path.resolve(strict=True)
    require(path.is_file() and path.is_relative_to(ROOT.resolve()), 'dedicated project ledger file')
    require(path.name == 'a17_acceptance.sqlite3', 'dedicated acceptance ledger filename')
    ledger = load_ledger()
    with closing(ledger.SQLiteDealRepository(path)) as repository:
        account = repository.resolve_account(broker_namespace=config.recovery_broker_namespace,
                                             server=config.mt5_expected_server,
                                             login=config.mt5_expected_login)
        require(account is not None, 'pre-registered account')
        before = repository.get_checkpoint(account.mt5_account_id)
    require(before is None, 'acceptance ledger must have no checkpoint')
    end = datetime.now(timezone.utc) if horizon is None else horizon
    start = config.recovery_bootstrap_start
    require(start is not None and start.tzinfo is not None and start.utcoffset() is not None,
            'explicit bootstrap start')
    require(start <= end and end - start <= timedelta(days=config.mt5_max_history_days),
            'strict bounded history window')

    events, attempted_writes, wrappers = [], [], []

    def deny_write(*args, **kwargs):
        attempted_writes.append('blocked')
        raise RuntimeError('Broker mutation blocked before native execution')

    class DemoReads:
        def __init__(self, sdk):
            self.sdk = sdk
            self.ACCOUNT_TRADE_MODE_DEMO = sdk.ACCOUNT_TRADE_MODE_DEMO

        def initialize(self, *, timeout):
            events.append('initialize')
            return self.sdk.initialize(timeout=timeout)

        def account_info(self):
            info = self.sdk.account_info()
            require(info is not None and info.trade_mode == self.ACCOUNT_TRADE_MODE_DEMO,
                    'logged-in demo account')
            require(info.login == config.mt5_expected_login and info.server == config.mt5_expected_server,
                    'configured account identity')
            events.append('account')
            return info

        def terminal_info(self):
            info = self.sdk.terminal_info()
            require(info is not None and info.connected is True, 'connected terminal')
            events.append('terminal')
            return info

        def history_deals_get(self, date_from, date_to):
            require((date_from, date_to) == (start, end), 'exact bounded history range')
            require(events.count('history') == 0, 'one source-history fetch')
            events.append('history')
            return self.sdk.history_deals_get(date_from, date_to)

        def shutdown(self):
            events.append('shutdown')
            return self.sdk.shutdown()

    sdk = import_module('MetaTrader5') if sdk_loader is None else sdk_loader()
    wrapper = DemoReads(sdk)
    wrappers.append(wrapper)
    runtime = None
    with patch.object(sdk, 'order_send', deny_write, create=True):
        try:
            runtime = compose_runtime(config, session_factory=lambda c: MT5ReadOnlySession(c, sdk_loader=lambda: wrapper),
                                      recovery_clock=lambda: end)
            require(events == [] and runtime.health_snapshot().state is RuntimeState.CREATED,
                    'composition has no native effects')
            status = runtime.run()
            result = runtime.recovery_result
            require(status == 0 and runtime.recovery_status == 'PENDING_RECONCILIATION',
                    'explicit pending outcome')
            require(result is not None and result.outcome is ledger.RecoveryOutcome.PENDING_RECONCILIATION,
                    'recovery result')
            require(result.reconciliation_result.status is ledger.ReconciliationStatus.INDETERMINATE
                    and result.reconciliation_result.reason is ledger.ReconciliationReason.EVIDENCE_INSUFFICIENT,
                    'conservative reconciliation')
            require(runtime.recovery_assurance is ledger.SourceHistoryAssurance.CALL_COMPLETED_UNVERIFIED,
                    'native source assurance')
            require(result.checkpoint_before == result.checkpoint_after == before,
                    'no checkpoint advancement')
            health = runtime.health_snapshot()
            require(health.state is RuntimeState.RUNNING and health.connected is True
                    and health.last_read_attempt_at is not None and health.last_successful_read_at is not None
                    and health.last_error is None and health.reconciliation is ReconciliationState.INDETERMINATE
                    and health.checkpoint_known and health.checkpoint_completed_through is None,
                    'runtime health during pending reconciliation')
        finally:
            if runtime is not None:
                runtime.shutdown()
                runtime.shutdown()

    with closing(ledger.SQLiteDealRepository(path)) as repository:
        after = repository.get_checkpoint(account.mt5_account_id)
    require(after == before and events.count('history') == 1 and events.count('shutdown') == 1,
            'durable checkpoint and deterministic cleanup')
    require(events.count('account') >= 3 and not attempted_writes,
            'account guards and zero broker mutations')
    stopped = runtime.health_snapshot()
    require(stopped.state is RuntimeState.STOPPED and stopped.connected is False,
            'runtime stopped and disconnected')
    return {'result': 'PASS', 'recovery_status': 'PENDING_RECONCILIATION',
            'reconciliation': 'INDETERMINATE', 'source_assurance': 'CALL_COMPLETED_UNVERIFIED',
            'runtime_state': stopped.state.value, 'runtime_connected': stopped.connected,
            'history_calls': 1, 'checkpoint_advanced': False,
            'retrieved_deals': result.ingestion_report.retrieved,
            'inserted_deals': result.ingestion_report.inserted,
            'duplicate_deals': result.ingestion_report.duplicates,
            'shutdown_calls': events.count('shutdown'), 'broker_mutation_attempts': len(attempted_writes),
            'native_order_send_calls': 0}


def main():
    if sys.platform != 'win32' or os.environ.get('AIOMQL_RUN_A17_NATIVE_TESTS') != '1':
        print('A17 native acceptance requires Windows and explicit process-scoped opt-in.', file=sys.stderr)
        return 2
    try:
        report = run_acceptance(load_config())
    except Exception as error:
        print('A17 native acceptance FAIL (' + type(error).__name__ + '); details withheld.', file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
