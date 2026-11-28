"""Explicit offline/read-only engine composition and synchronous lifecycle."""

from collections.abc import Callable
from logging import getLogger
import sys

from .config import EngineConfig, load_config
from .logging import configure_logging
from .safety import evaluate_startup_safety
from .execution import EngineRuntime, build_runtime
from .mt5_readonly import MT5ReadOnlySession, SessionFactory
from .recovery import OneShotRecovery, RecoveryStatus


def compose_runtime(config: EngineConfig | None = None, *, session_factory: SessionFactory | None = None,
                    repository_factory=None, recovery_clock=None) -> EngineRuntime:
    """Construct one runtime only after config/logging/startup safety.

    Recovery dependencies are built only after explicit opt-in and safety.
    Construction never starts recovery; the caller owns run/shutdown.
    """
    config = load_config() if config is None else config
    if not isinstance(config, EngineConfig):
        raise TypeError('config must be an EngineConfig')
    logger = configure_logging(config.log_level)
    decision = evaluate_startup_safety(config)
    if decision.read_only_mt5:
        config.validate_mt5_identity()
        recovery, session = None, None
        try:
            if decision.recovery_execution:
                recovery = OneShotRecovery(config, repository_factory=repository_factory, clock=recovery_clock)
            session = (MT5ReadOnlySession if session_factory is None else session_factory)(config)
            if recovery is None:
                runtime = build_runtime(decision, read_only_session=session)
            else:
                runtime = build_runtime(decision, read_only_session=session, recovery=recovery)
        except BaseException as error:
            try:
                try:
                    if recovery is not None:
                        recovery.close()
                finally:
                    if session is not None:
                        session.shutdown()
            except BaseException:
                error.add_note('Engine resource cleanup also failed; details withheld.')
            raise
    else:
        runtime = build_runtime(decision)
    try:
        logger.getChild('entrypoint').info('engine bootstrap initialized mode=%s', config.mode.value)
        logger.getChild('entrypoint').info(
            'startup capabilities offline=%s dry_run=%s read_only=%s mt5_connection=%s read_only_mt5=%s recovery=%s orders=%s live=%s',
            decision.offline_runtime, runtime.policy.dry_run, runtime.policy.read_only, decision.mt5_connection,
            decision.read_only_mt5, decision.recovery_execution, decision.order_submission, decision.live_trading)
    except BaseException as error:
        _shutdown_after_failure(runtime, error)
        raise
    return runtime


def run_engine(config: EngineConfig | None = None, *, session_factory: SessionFactory | None = None,
               repository_factory=None, recovery_clock=None) -> int:
    """Own the synchronous run/shutdown pair; propagate failures/cancellation."""
    if session_factory is None and repository_factory is None and recovery_clock is None:
        runtime = compose_runtime(config)
    else:
        runtime = compose_runtime(config, session_factory=session_factory,
                                  repository_factory=repository_factory, recovery_clock=recovery_clock)
    try:
        status = runtime.run()
        if isinstance(runtime, EngineRuntime):
            if runtime.recovery_status is not RecoveryStatus.NOT_REQUESTED:
                _log_recovery_result(runtime)
            if runtime.read_only_session is None:
                getLogger('aiomql_engine.entrypoint').debug(
                    'MT5 SDK present during offline execution=%s', 'MetaTrader5' in sys.modules)
    except BaseException as error:
        _shutdown_after_failure(runtime, error)
        raise
    runtime.shutdown()
    return status


def _log_recovery_result(runtime: EngineRuntime) -> None:
    logger = getLogger('aiomql_engine.recovery')
    logger.info('recovery status=%s', runtime.recovery_status.value)
    result = runtime.recovery_result
    if result is None:
        return
    reconciliation = result.reconciliation_result
    report = result.ingestion_report
    logger.info(
        'recovery evidence assurance=%s reconciliation=%s reason=%s checkpoint_advanced=%s '
        'retrieved=%d inserted=%d duplicates=%d conflicts=%d',
        runtime.recovery_assurance, reconciliation.status if reconciliation else None,
        reconciliation.reason if reconciliation else None, result.checkpoint_before != result.checkpoint_after,
        report.retrieved, report.inserted, report.duplicates, report.conflicts)


def _shutdown_after_failure(runtime: EngineRuntime, error: BaseException) -> None:
    try:
        runtime.shutdown()
    except BaseException:
        error.add_note('Engine resource cleanup also failed; details withheld.')


def main() -> int:
    """Return the bootstrap status; terminal interruption follows exit-code 130."""
    try:
        return run_engine()
    except KeyboardInterrupt:
        return 130


def run_cli(entrypoint: Callable[[], int]) -> int:
    """Keep raw dependency exceptions out of command-line diagnostics."""
    try:
        return entrypoint()
    except Exception:
        print('Engine execution failed; details withheld.', file=sys.stderr)
        return 1
