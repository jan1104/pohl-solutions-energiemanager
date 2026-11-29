"""Immutable primary power-history contract; no I/O, capture or aggregation."""

from dataclasses import dataclass
from datetime import datetime, timezone
import re

from .metering import _finite_number

MAX_BATCH_RECORDS = 256


def _identity(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', value):
        raise ValueError('History scope and record IDs require bounded stable identifiers')


def _utc(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('History timestamps must be timezone-aware')
    try:
        return value.astimezone(timezone.utc)
    except OverflowError:
        raise ValueError('History timestamp is not representable in UTC') from None


def _text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError('History text must be bounded and nonempty')
    try:
        value.encode('utf-8')
    except UnicodeError:
        raise ValueError('History text must be valid UTF-8') from None


@dataclass(frozen=True, slots=True)
class PowerHistorySample:
    """One supplied primary-channel observation, always signed AC kW.

    Identity, mapping revision and quality are caller-supplied provenance, not
    evidence of electrical coverage or authentication. This is a point sample,
    never a declaration of a complete interval average. Invalid values remain
    None and retain issues/timestamps; they must not become zeros or forecasts.
    """

    record_id: str
    project_id: str
    grid_id: str
    measurement_id: str
    channel_id: str
    source_id: str
    project_revision: str
    recorded_at: datetime
    measured_at: datetime | None
    received_at: datetime | None
    power_kw: float | None
    issues: tuple[str, ...] = ()

    def __post_init__(self):
        for key in ('record_id', 'project_id', 'grid_id', 'measurement_id', 'channel_id'):
            _identity(getattr(self, key))
        _text(self.source_id, 128)
        if (not isinstance(self.project_revision, str)
                or not re.fullmatch(r'[0-9a-f]{64}', self.project_revision)):
            raise ValueError('History requires an explicit project content revision')
        if not isinstance(self.issues, (list, tuple)) or len(self.issues) > 32:
            raise ValueError('History issues require bounded nonempty diagnostic labels')
        for issue in self.issues:
            _text(issue, 256)
        object.__setattr__(self, 'issues', tuple(self.issues))
        for key in ('recorded_at', 'measured_at', 'received_at'):
            value = getattr(self, key)
            if value is not None or key == 'recorded_at':
                object.__setattr__(self, key, _utc(value))
        if self.power_kw is None:
            if not self.issues:
                raise ValueError('Missing history values require explicit quality issues')
        else:
            if self.issues or not _finite_number(self.power_kw):
                raise ValueError('Valid history values require finite kW without quality issues')
            if (self.measured_at is None or self.received_at is None
                    or not self.measured_at <= self.received_at <= self.recorded_at):
                raise ValueError('Valid history requires ordered measurement, receipt and recording times')
            object.__setattr__(self, 'power_kw', float(self.power_kw))


def prepare_power_history_batch(records) -> tuple[PowerHistorySample, ...]:
    """Freeze one bounded batch; duplicate project/record identities are errors.

    No database writes, idempotency decision, correction, sorting, filling of
    gaps or deduplication by timestamp occurs. Different channels and sources
    may legitimately share a measurement instant.
    """
    if not isinstance(records, (list, tuple)) or not 1 <= len(records) <= MAX_BATCH_RECORDS:
        raise ValueError('Provide between 1 and 256 power history records')
    result = tuple(records)
    identities = set()
    for record in result:
        if not isinstance(record, PowerHistorySample):
            raise ValueError('Power history records are required')
        key = (record.project_id, record.record_id)
        if key in identities:
            raise ValueError('Duplicate project/record identity in power history batch')
        identities.add(key)
    return result
