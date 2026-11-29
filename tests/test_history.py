"""Synthetic history contract only: no database, HA, transport or capture."""

from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone

import pytest

from core.history import PowerHistorySample, prepare_power_history_batch

NOW = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)


def sample(**changes):
    return PowerHistorySample(**{
        'record_id': 'sample_1', 'project_id': 'synthetic_project', 'grid_id': 'grid_a',
        'measurement_id': 'grid_power', 'channel_id': 'meter_total',
        'source_id': 'synthetic:meter:total', 'project_revision': 'a' * 64,
        'recorded_at': NOW, 'received_at': NOW - timedelta(seconds=1),
        'measured_at': NOW - timedelta(seconds=2), 'power_kw': -2.5, **changes})


def test_signed_kw_and_context_are_preserved_in_immutable_record():
    result = sample()
    assert result.power_kw == -2.5 and result.project_revision == 'a' * 64
    assert result.grid_id == 'grid_a' and result.source_id == 'synthetic:meter:total'
    with pytest.raises(FrozenInstanceError):
        result.power_kw = 0
    assert sample(power_kw=0).power_kw == 0


def test_times_are_utc_without_changing_distinct_measurement_receipt_and_recording():
    local = timezone(timedelta(hours=1))
    result = sample(measured_at=(NOW - timedelta(seconds=3)).astimezone(local))
    assert result.measured_at == NOW - timedelta(seconds=3)
    assert result.measured_at.tzinfo is timezone.utc
    assert result.measured_at < result.received_at < result.recorded_at


def test_invalid_quality_keeps_unknown_value_and_original_bad_time_order():
    issues = ['source: invalid_time_order']
    result = sample(power_kw=None, measured_at=NOW + timedelta(minutes=1), issues=issues)
    issues.clear()
    assert result.power_kw is None and result.measured_at > result.recorded_at
    assert result.issues == ('source: invalid_time_order',)
    missing = sample(power_kw=None, measured_at=None, received_at=None, issues=['missing_time'])
    assert missing.measured_at is None and missing.received_at is None


@pytest.mark.parametrize('changes', [
    {'record_id': ''}, {'project_id': '../other'}, {'grid_id': 'x' * 129},
    {'measurement_id': None}, {'channel_id': True}, {'source_id': ''},
    {'source_id': '\ud800'}, {'issues': ['\ud800']},
    {'project_revision': 'not-a-content-revision'}, {'project_revision': 'A' * 64},
    {'recorded_at': None}, {'measured_at': datetime(2026, 11, 29)},
    {'received_at': '2026-11-29T12:00:00Z'},
    {'power_kw': True}, {'power_kw': '2.5'}, {'power_kw': float('nan')},
    {'power_kw': float('inf')}, {'power_kw': 10 ** 400}, {'power_kw': None},
    {'issues': ['stale']}, {'issues': 'stale'}, {'issues': ['']}, {'issues': ['x'] * 33},
    {'measured_at': None}, {'received_at': NOW - timedelta(seconds=3)},
    {'received_at': NOW + timedelta(seconds=1)},
    {'recorded_at': datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=1)))},
])
def test_invalid_records_fail_before_any_persistence(changes):
    with pytest.raises(ValueError):
        sample(**changes)


def test_batch_detaches_caller_list_and_never_merges_simultaneous_channels_or_projects():
    original = sample()
    other = replace(original, record_id='sample_2', channel_id='another_channel')
    other_project = replace(original, project_id='another_project')
    records = [original, other, other_project]
    result = prepare_power_history_batch(records)
    records.clear()
    assert result == (original, other, other_project)
    assert len(result) == 3


def test_autumn_fold_times_are_preserved_as_distinct_utc_instants():
    first = datetime.fromisoformat('2026-10-25T02:00:00+02:00')
    second = datetime.fromisoformat('2026-10-25T02:00:00+01:00')
    batch = prepare_power_history_batch([
        sample(record_id=f'fold_{i}', measured_at=instant) for i, instant in enumerate((first, second))])
    assert batch[1].measured_at - batch[0].measured_at == timedelta(hours=1)
    assert all(row.measured_at.tzinfo is timezone.utc for row in batch)


def test_duplicate_identity_is_rejected_even_if_values_or_scope_differ():
    original = sample()
    for other in (original, replace(original, power_kw=9), replace(original, grid_id='grid_b')):
        with pytest.raises(ValueError, match='Duplicate'):
            prepare_power_history_batch([original, other])


def test_batch_limits_and_order_do_not_imply_complete_interval_means():
    records = [sample(record_id=f'sample_{i}', measured_at=NOW - timedelta(seconds=i + 2))
               for i in range(256)]
    assert prepare_power_history_batch(records) == tuple(records)
    for invalid in ([], records + [sample(record_id='extra')], [None], iter(records)):
        with pytest.raises(ValueError):
            prepare_power_history_batch(invalid)
