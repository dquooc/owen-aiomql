"""Pure operator diagnostics over schema-v1 observations; never authorization."""

from dataclasses import dataclass, fields
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from uuid import UUID

from .monitoring import (
    JournalStatus, MonitoringReport, MonitoringWarning, RuntimeHealthCategory,
    Severity, WarningCode, _journal_contract, _LIFECYCLE_PATHS,
)
from .recovery import RecoveryStatus
from .runtime_status import ReconciliationState, RuntimeErrorCategory, RuntimeState
from .supervisor import CheckpointStatus, ConnectionStatus, ShutdownStatus, SupervisorState

SCHEMA_VERSION = 1
_RANK = {Severity.CRITICAL: 0, Severity.WARNING: 1, Severity.INFO: 2}


class ReadinessState(StrEnum):
    READY = 'READY'  # Reserved: schema v1 has no supported verification evidence.
    DEGRADED = 'DEGRADED'
    BLOCKED = 'BLOCKED'
    UNKNOWN = 'UNKNOWN'


class EvidenceFreshness(StrEnum):
    FRESH = 'FRESH'
    STALE = 'STALE'
    FUTURE_TOLERATED = 'FUTURE_TOLERATED'


class EvidenceCategory(StrEnum):
    OBSERVATION = 'OBSERVATION'
    HISTORICAL = 'HISTORICAL'
    DURABILITY = 'DURABILITY'
    RECOVERY = 'RECOVERY'
    FRESHNESS = 'FRESHNESS'
    LIMITATION = 'LIMITATION'


class AlertCode(StrEnum):
    LIVE_STATUS_UNKNOWN = 'LIVE_STATUS_UNKNOWN'
    SUPERVISOR_FAILED = 'SUPERVISOR_FAILED'
    SUPERVISOR_DEGRADED = 'SUPERVISOR_DEGRADED'
    RUNTIME_FAILED = 'RUNTIME_FAILED'
    RUNTIME_DEGRADED = 'RUNTIME_DEGRADED'
    JOURNAL_FAILURE = 'JOURNAL_FAILURE'
    DURABILITY_UNCERTAIN = 'DURABILITY_UNCERTAIN'
    SHUTDOWN_UNCONFIRMED = 'SHUTDOWN_UNCONFIRMED'
    RECONCILIATION_UNKNOWN = 'RECONCILIATION_UNKNOWN'
    RECONCILIATION_REJECTED = 'RECONCILIATION_REJECTED'
    RECOVERY_FAILED = 'RECOVERY_FAILED'
    OBSERVED_ERROR = 'OBSERVED_ERROR'
    HISTORICAL_FAILURE = 'HISTORICAL_FAILURE'
    SHUTDOWN_UNCERTAIN = 'SHUTDOWN_UNCERTAIN'
    EVIDENCE_NEWER_THAN_SNAPSHOT = 'EVIDENCE_NEWER_THAN_SNAPSHOT'
    UNSUPPORTED_READY_EVIDENCE = 'UNSUPPORTED_READY_EVIDENCE'
    SUPERVISOR_INACTIVE = 'SUPERVISOR_INACTIVE'
    RUNTIME_INACTIVE = 'RUNTIME_INACTIVE'
    RUNTIME_STATUS_UNKNOWN = 'RUNTIME_STATUS_UNKNOWN'
    STARTUP_INCOMPLETE = 'STARTUP_INCOMPLETE'
    OBSERVATION_STALE = 'OBSERVATION_STALE'
    OBSERVATION_IN_FUTURE = 'OBSERVATION_IN_FUTURE'
    RECOVERY_UNCERTAIN = 'RECOVERY_UNCERTAIN'
    JOURNAL_DISABLED = 'JOURNAL_DISABLED'
    JOURNAL_STATUS_UNKNOWN = 'JOURNAL_STATUS_UNKNOWN'
    NO_CONFIRMED_EVENTS = 'NO_CONFIRMED_EVENTS'


def _require(condition):
    if not condition:
        raise ValueError('Invalid readiness evidence or policy.')


def _utc(value):
    _require(type(value) is datetime and value.tzinfo is timezone.utc)


@dataclass(frozen=True, slots=True)
class ReadinessPolicy:
    evaluated_at: datetime
    max_observation_age: timedelta
    future_tolerance: timedelta = timedelta(0)
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self):
        _utc(self.evaluated_at)
        _require(type(self.schema_version) is int and self.schema_version == SCHEMA_VERSION)
        _require(type(self.max_observation_age) is timedelta and self.max_observation_age > timedelta(0))
        _require(type(self.future_tolerance) is timedelta
                 and timedelta(0) <= self.future_tolerance <= self.max_observation_age)


@dataclass(frozen=True, slots=True)
class ReadinessAlert:
    code: AlertCode
    severity: Severity
    evidence: EvidenceCategory

    def __post_init__(self):
        _require(type(self) is ReadinessAlert
                 and all(hasattr(self, field.name) for field in fields(ReadinessAlert)))
        _require(type(self.code) is AlertCode and type(self.severity) is Severity
                 and type(self.evidence) is EvidenceCategory)
        evidence, severities = _alert_contract(self.code)
        _require(self.evidence is evidence and self.severity in severities)


@dataclass(frozen=True, slots=True)
class ReadinessAssessment:
    schema_version: int
    classification: ReadinessState
    evaluated_at: datetime
    observed_at: datetime
    evidence_freshness: EvidenceFreshness
    observation_age_us: int
    live_observation_present: bool
    alerts: tuple[ReadinessAlert, ...]
    severity: Severity

    def __post_init__(self):
        _require(type(self) is ReadinessAssessment
                 and all(hasattr(self, field.name) for field in fields(ReadinessAssessment)))
        _require(type(self.schema_version) is int and self.schema_version == SCHEMA_VERSION)
        _require(type(self.classification) is ReadinessState and self.classification is not ReadinessState.READY)
        _utc(self.evaluated_at)
        _utc(self.observed_at)
        _require(type(self.evidence_freshness) is EvidenceFreshness and type(self.observation_age_us) is int
                 and type(self.live_observation_present) is bool and type(self.severity) is Severity)
        age = self.evaluated_at-self.observed_at
        _require(self.observation_age_us == (age.days*86400+age.seconds)*1000000+age.microseconds)
        _require((self.evidence_freshness is EvidenceFreshness.FUTURE_TOLERATED) == (age < timedelta(0)))
        _require(type(self.alerts) is tuple and 1 <= len(self.alerts) <= len(AlertCode))
        for alert in self.alerts:
            _require(type(alert) is ReadinessAlert)
            ReadinessAlert.__post_init__(alert)
        codes = [alert.code for alert in self.alerts]
        _require(self.live_observation_present is (AlertCode.LIVE_STATUS_UNKNOWN not in codes))
        _require((self.evidence_freshness is EvidenceFreshness.STALE) == (AlertCode.OBSERVATION_STALE in codes))
        _require((self.evidence_freshness is EvidenceFreshness.FUTURE_TOLERATED)
                 == (AlertCode.OBSERVATION_IN_FUTURE in codes))
        _require(len(set(codes)) == len(codes)
                 and self.alerts == tuple(sorted(self.alerts, key=lambda alert: (_RANK[alert.severity], alert.code.value))))
        _require(any(alert.code is AlertCode.UNSUPPORTED_READY_EVIDENCE
                     and alert.severity is Severity.INFO and alert.evidence is EvidenceCategory.LIMITATION
                     for alert in self.alerts))
        _require(self.severity is self.alerts[0].severity and self.classification is _classify(self.alerts))

    @property
    def operational_verification(self) -> None:
        return None

    @property
    def ready_supported(self) -> bool:
        return False

    @property
    def actions_authorized(self) -> bool:
        return False

    def to_dict(self) -> dict:
        ReadinessAssessment.__post_init__(self)
        return {
            'schema_version': self.schema_version, 'classification': self.classification.value,
            'evaluated_at': _timestamp(self.evaluated_at), 'observed_at': _timestamp(self.observed_at),
            'evidence_freshness': self.evidence_freshness.value, 'observation_age_us': self.observation_age_us,
            'live_observation_present': self.live_observation_present, 'operational_verification': None,
            'ready_supported': False, 'actions_authorized': False,
            'alerts': [{'code': alert.code.value, 'severity': alert.severity.value,
                        'evidence': alert.evidence.value} for alert in self.alerts],
            'severity': self.severity.value,
        }


def _timestamp(value):
    return value.isoformat(timespec='microseconds').removesuffix('+00:00') + 'Z'


def _integer(value, minimum=0):
    _require(type(value) is int and minimum <= value <= 2**63-1)


def _uuid(value):
    _require(type(value) is UUID and value.version == 4)


def _validate_report(report):
    _require(type(report) is MonitoringReport)
    _require(all(hasattr(report, field.name) for field in fields(MonitoringReport)))
    _require(type(report.schema_version) is int and report.schema_version == 1)
    _utc(report.observed_at)
    for name, expected, optional in (
        ('supervisor_state', SupervisorState, True), ('runtime_state', RuntimeState, True),
        ('runtime_health', RuntimeHealthCategory, False), ('connection', ConnectionStatus, True),
        ('last_error', RuntimeErrorCategory, True), ('shutdown', ShutdownStatus, True),
        ('journal', JournalStatus, False), ('recovery', RecoveryStatus, True),
        ('reconciliation', ReconciliationState, True), ('checkpoint', CheckpointStatus, True),
        ('historical_state', SupervisorState, True), ('severity', Severity, False),
    ):
        value = getattr(report, name)
        _require(type(value) is expected or optional and value is None)
    for value in (report.recovery_completed, report.reconciliation_approved, report.checkpoint_advanced):
        _require(value is None or type(value) is bool)
    runtime = report.runtime_state
    expected_health = (RuntimeHealthCategory.UNKNOWN if runtime is None else
                       RuntimeHealthCategory.IDLE if runtime is RuntimeState.CREATED else
                       RuntimeHealthCategory.ACTIVE if runtime is RuntimeState.RUNNING else
                       RuntimeHealthCategory(runtime.value))
    _require(report.runtime_health is expected_health)
    expected_recovery = {RecoveryStatus.COMPLETED: True, RecoveryStatus.FAILED: False}.get(report.recovery)
    expected_approval = {ReconciliationState.APPROVED: True, ReconciliationState.REJECTED: False}.get(report.reconciliation)
    _require(report.recovery_completed is expected_recovery and report.reconciliation_approved is expected_approval)
    if report.supervisor_state is None:
        _require(all(getattr(report, name) is None for name in
                     ('runtime_state', 'connection', 'last_error', 'shutdown', 'recovery', 'reconciliation',
                      'checkpoint', 'checkpoint_advanced')) and report.journal is JournalStatus.UNKNOWN)
    else:
        _require(all(getattr(report, name) is not None for name in
                     ('connection', 'shutdown', 'recovery', 'reconciliation', 'checkpoint')))
        _require(report.journal in (JournalStatus.DISABLED, JournalStatus.ENABLED))
    if report.supervisor_state is SupervisorState.STOPPED:
        _require(report.shutdown is ShutdownStatus.CONFIRMED)
    if report.recovery_completed is True or report.checkpoint_advanced is True:
        _require(report.reconciliation is ReconciliationState.APPROVED and report.checkpoint is CheckpointStatus.PRESENT)

    historical = (report.historical_run_id, report.historical_state, report.historical_sequence,
                  report.historical_event_id, report.historical_timestamp)
    if any(value is not None for value in historical):
        _require(all(value is not None for value in historical))
        _uuid(report.historical_run_id)
        _integer(report.historical_event_id, 1)
        _integer(report.historical_sequence, 1)
        _utc(report.historical_timestamp)
        _require(report.historical_timestamp <= report.observed_at)
        _require(any(len(path) >= report.historical_sequence
                     and path[report.historical_sequence-1] is report.historical_state for path in _LIFECYCLE_PATHS))
    _validate_durability(report)
    _validate_warnings(report)


def _validate_durability(report):
    if report.journal is not JournalStatus.ENABLED:
        _require(all(value is None for value in (report.journal_run_id, report.confirmed_durable_sequence,
                                                report.first_unconfirmed_sequence, report.journal_error)))
        return
    _uuid(report.journal_run_id)
    _integer(report.confirmed_durable_sequence)
    failed = report.first_unconfirmed_sequence
    if failed is None:
        _require(report.journal_error is None)
        anchor = max(1, report.confirmed_durable_sequence)
        if report.confirmed_durable_sequence == 0:
            _require(report.supervisor_state is SupervisorState.CREATED)
        paths = [path for path in _LIFECYCLE_PATHS
                 if len(path) >= anchor and path[anchor-1] is report.supervisor_state]
    else:
        _integer(failed, 1)
        _require(failed == report.confirmed_durable_sequence+1)
        _require(type(report.journal_error) is _journal_contract().JournalErrorCode)
        paths = [path for path in _LIFECYCLE_PATHS if len(path) >= failed and path[-1] is report.supervisor_state]
    if report.historical_run_id == report.journal_run_id:
        sequence = report.historical_sequence
        _require(failed is None or sequence <= failed)
        paths = [path for path in paths if len(path) >= sequence and path[sequence-1] is report.historical_state]
    _require(bool(paths))


def _warning_facts(report):
    return {
        WarningCode.LIVE_STATUS_UNKNOWN: report.supervisor_state is None,
        WarningCode.SUPERVISOR_FAILED: report.supervisor_state is SupervisorState.FAILED,
        WarningCode.SUPERVISOR_DEGRADED: report.supervisor_state is SupervisorState.DEGRADED,
        WarningCode.RUNTIME_FAILED: report.runtime_state is RuntimeState.FAILED,
        WarningCode.RUNTIME_DEGRADED: report.runtime_state is RuntimeState.DEGRADED,
        WarningCode.JOURNAL_FAILURE: report.journal_error is not None,
        WarningCode.DURABILITY_UNCERTAIN: report.first_unconfirmed_sequence is not None,
        WarningCode.SHUTDOWN_UNCONFIRMED: report.shutdown is ShutdownStatus.UNCONFIRMED,
        WarningCode.RECONCILIATION_UNKNOWN: report.reconciliation_approved is None,
        WarningCode.RECONCILIATION_REJECTED: report.reconciliation_approved is False,
        WarningCode.RECOVERY_FAILED: report.recovery is RecoveryStatus.FAILED,
        WarningCode.OBSERVED_ERROR: report.last_error is not None,
        WarningCode.SHUTDOWN_UNCERTAIN: report.shutdown is ShutdownStatus.UNKNOWN,
    }


def _validate_warnings(report):
    _require(type(report.warnings) is tuple and len(report.warnings) <= len(WarningCode))
    codes = []
    for warning in report.warnings:
        _require(type(warning) is MonitoringWarning
                 and all(hasattr(warning, field.name) for field in fields(MonitoringWarning)))
        _require(type(warning.code) is WarningCode and type(warning.severity) is Severity)
        if warning.code is WarningCode.HISTORICAL_FAILURE:
            _require(report.historical_state is not None and warning.severity in (Severity.WARNING, Severity.CRITICAL))
            if report.historical_state is SupervisorState.FAILED:
                _require(warning.severity is Severity.CRITICAL)
        else:
            severity = (Severity.CRITICAL if warning.code in (WarningCode.SUPERVISOR_FAILED, WarningCode.RUNTIME_FAILED,
                                                             WarningCode.SHUTDOWN_UNCONFIRMED) else
                        Severity.INFO if warning.code in (WarningCode.LIVE_STATUS_UNKNOWN, WarningCode.RECONCILIATION_UNKNOWN)
                        else Severity.WARNING)
            _require(warning.severity is severity)
        codes.append(warning.code)
    _require(len(set(codes)) == len(codes) and codes == sorted(codes, key=list(WarningCode).index))
    _require(all((code in codes) == condition for code, condition in _warning_facts(report).items()))
    if report.historical_state is SupervisorState.FAILED:
        _require(WarningCode.HISTORICAL_FAILURE in codes)
    if WarningCode.EVIDENCE_NEWER_THAN_SNAPSHOT in codes:
        _require(report.journal is JournalStatus.ENABLED and report.journal_error is None
                 and report.historical_state is not None)
    if (report.journal is JournalStatus.ENABLED and report.journal_run_id == report.historical_run_id
            and report.journal_error is None):
        _require((WarningCode.EVIDENCE_NEWER_THAN_SNAPSHOT in codes)
                 == (report.historical_sequence > report.confirmed_durable_sequence))
    severity = min((warning.severity for warning in report.warnings), key=_RANK.__getitem__, default=Severity.INFO)
    _require(report.severity is severity)


def _evidence(code):
    if code in (WarningCode.JOURNAL_FAILURE, WarningCode.DURABILITY_UNCERTAIN):
        return EvidenceCategory.DURABILITY
    if code in (WarningCode.RECONCILIATION_UNKNOWN, WarningCode.RECONCILIATION_REJECTED, WarningCode.RECOVERY_FAILED):
        return EvidenceCategory.RECOVERY
    if code in (WarningCode.HISTORICAL_FAILURE, WarningCode.EVIDENCE_NEWER_THAN_SNAPSHOT):
        return EvidenceCategory.HISTORICAL
    return EvidenceCategory.OBSERVATION


def _alert_contract(code):
    if code.value in WarningCode._value2member_map_:
        evidence = _evidence(WarningCode(code.value))
    elif code is AlertCode.UNSUPPORTED_READY_EVIDENCE:
        evidence = EvidenceCategory.LIMITATION
    elif code in (AlertCode.OBSERVATION_STALE, AlertCode.OBSERVATION_IN_FUTURE):
        evidence = EvidenceCategory.FRESHNESS
    elif code is AlertCode.RECOVERY_UNCERTAIN:
        evidence = EvidenceCategory.RECOVERY
    elif code in (AlertCode.JOURNAL_DISABLED, AlertCode.JOURNAL_STATUS_UNKNOWN, AlertCode.NO_CONFIRMED_EVENTS):
        evidence = EvidenceCategory.DURABILITY
    else:
        evidence = EvidenceCategory.OBSERVATION
    if code is AlertCode.HISTORICAL_FAILURE:
        severities = (Severity.WARNING, Severity.CRITICAL)
    elif code in (AlertCode.SUPERVISOR_FAILED, AlertCode.RUNTIME_FAILED, AlertCode.SHUTDOWN_UNCONFIRMED):
        severities = (Severity.CRITICAL,)
    elif code in (AlertCode.LIVE_STATUS_UNKNOWN, AlertCode.RECONCILIATION_UNKNOWN,
                  AlertCode.UNSUPPORTED_READY_EVIDENCE, AlertCode.RUNTIME_STATUS_UNKNOWN,
                  AlertCode.STARTUP_INCOMPLETE, AlertCode.RECOVERY_UNCERTAIN, AlertCode.JOURNAL_DISABLED,
                  AlertCode.JOURNAL_STATUS_UNKNOWN, AlertCode.NO_CONFIRMED_EVENTS):
        severities = (Severity.INFO,)
    else:
        severities = (Severity.WARNING,)
    return evidence, severities


def _classify(alerts):
    blocked = any(alert.severity is Severity.CRITICAL or alert.code in
                  (AlertCode.SUPERVISOR_INACTIVE, AlertCode.RUNTIME_INACTIVE) for alert in alerts)
    degraded = any(alert.code in (AlertCode.SUPERVISOR_DEGRADED, AlertCode.RUNTIME_DEGRADED,
                   AlertCode.JOURNAL_FAILURE, AlertCode.DURABILITY_UNCERTAIN, AlertCode.RECOVERY_FAILED,
                   AlertCode.RECONCILIATION_REJECTED, AlertCode.OBSERVED_ERROR, AlertCode.HISTORICAL_FAILURE)
                   for alert in alerts)
    if blocked:
        return ReadinessState.BLOCKED
    if any(alert.code is AlertCode.LIVE_STATUS_UNKNOWN for alert in alerts):
        return ReadinessState.UNKNOWN
    return ReadinessState.DEGRADED if degraded else ReadinessState.UNKNOWN


def evaluate_readiness(report: MonitoringReport, policy: ReadinessPolicy) -> ReadinessAssessment:
    """Classify supplied evidence once; READY and all automatic permissions are unsupported."""
    _require(type(policy) is ReadinessPolicy)
    _require(all(hasattr(policy, field.name) for field in fields(ReadinessPolicy)))
    ReadinessPolicy.__post_init__(policy)
    _validate_report(report)
    age = policy.evaluated_at - report.observed_at
    _require(age >= timedelta(0) or -age <= policy.future_tolerance)
    freshness = (EvidenceFreshness.FUTURE_TOLERATED if age < timedelta(0) else
                 EvidenceFreshness.STALE if age > policy.max_observation_age else EvidenceFreshness.FRESH)
    alerts = [ReadinessAlert(AlertCode(warning.code.value), warning.severity, _evidence(warning.code))
              for warning in report.warnings]

    def add(condition, code, evidence, severity=Severity.INFO):
        if condition:
            alerts.append(ReadinessAlert(code, severity, evidence))

    add(True, AlertCode.UNSUPPORTED_READY_EVIDENCE, EvidenceCategory.LIMITATION)
    add(report.supervisor_state in (SupervisorState.STOPPING, SupervisorState.STOPPED),
        AlertCode.SUPERVISOR_INACTIVE, EvidenceCategory.OBSERVATION, Severity.WARNING)
    add(report.runtime_state in (RuntimeState.STOPPING, RuntimeState.STOPPED),
        AlertCode.RUNTIME_INACTIVE, EvidenceCategory.OBSERVATION, Severity.WARNING)
    add(report.runtime_state is None, AlertCode.RUNTIME_STATUS_UNKNOWN, EvidenceCategory.OBSERVATION)
    add(report.supervisor_state in (SupervisorState.CREATED, SupervisorState.STARTING)
        or report.runtime_state in (RuntimeState.CREATED, RuntimeState.STARTING),
        AlertCode.STARTUP_INCOMPLETE, EvidenceCategory.OBSERVATION)
    add(freshness is EvidenceFreshness.STALE, AlertCode.OBSERVATION_STALE, EvidenceCategory.FRESHNESS, Severity.WARNING)
    add(freshness is EvidenceFreshness.FUTURE_TOLERATED, AlertCode.OBSERVATION_IN_FUTURE,
        EvidenceCategory.FRESHNESS, Severity.WARNING)
    add(report.recovery in (RecoveryStatus.REQUESTED, RecoveryStatus.PENDING_RECONCILIATION),
        AlertCode.RECOVERY_UNCERTAIN, EvidenceCategory.RECOVERY)
    add(report.journal is JournalStatus.DISABLED, AlertCode.JOURNAL_DISABLED, EvidenceCategory.DURABILITY)
    add(report.journal is JournalStatus.UNKNOWN, AlertCode.JOURNAL_STATUS_UNKNOWN, EvidenceCategory.DURABILITY)
    add(report.confirmed_durable_sequence == 0, AlertCode.NO_CONFIRMED_EVENTS, EvidenceCategory.DURABILITY)
    alerts.sort(key=lambda alert: (_RANK[alert.severity], alert.code.value))
    classification = _classify(alerts)
    age_us = (age.days*86400+age.seconds)*1000000+age.microseconds
    return ReadinessAssessment(SCHEMA_VERSION, classification, policy.evaluated_at, report.observed_at,
                               freshness, age_us, report.supervisor_state is not None, tuple(alerts),
                               alerts[0].severity)
