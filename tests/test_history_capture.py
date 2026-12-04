"""Supplied synthetic readings to history; only integration tests touch temp SQLite."""

from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path

import pytest

from core.history_capture import prepare_power_history_sample
from core.history_storage import PowerHistoryStorage
from core.measurement_binding import RawPowerReading, bind_power_measurement
from core.project_v2 import migrate_project_v1_to_v2
from core.storage import SQLiteStorage

NOW = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
MAX_AGE = timedelta(seconds=30)
MAX_SKEW = timedelta(seconds=5)


def project(unit='kW', source=None):
    data = json.loads((Path(__file__).resolve().parents[1] / 'examples/simple-project.json').read_text('utf-8'))
    data['channels'][0].update(unit=unit, source=source or {
        'kind': 'ha', 'entity_id': 'sensor.synthetic_power'})
    return data


def reading(value=2.5, **changes):
    return replace(RawPowerReading('synthetic:canonical-grid', value, NOW, NOW), **changes)


def capture(data, raw, **changes):
    return prepare_power_history_sample(data, changes.pop('measurement_id', 'grid_primary'), raw,
        **{'record_id': 'sample_1', 'polarity': 1, 'recorded_at': NOW,
           'max_age': MAX_AGE, 'max_skew': MAX_SKEW, **changes})


def fingerprint(data):
    body = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return sha256(body.encode('utf-8')).hexdigest()


def test_w_scale_and_explicit_polarity_are_applied_exactly_once():
    data = project('W', {'kind': 'modbus', 'address': 100, 'function_code': 3,
                         'data_type': 's16', 'scale': -0.1})
    point = capture(data, reading(10000), polarity=-1)
    assert point.power_kw == 1 and point.issues == ()
    assert point.project_id == data['id'] and point.grid_id == 'grid_main'
    assert point.measurement_id == 'grid_primary' and point.channel_id == 'power_grid'
    assert point.source_id == 'synthetic:canonical-grid'
    assert point.project_revision == fingerprint(data)


@pytest.mark.parametrize('value', [0, -2.5, 2.5])
def test_zero_and_signed_kw_are_not_clamped_or_treated_as_missing(value):
    point = capture(project(), reading(value))
    assert point.power_kw == value and point.issues == ()
    assert point.measured_at == point.received_at == point.recorded_at == NOW


@pytest.mark.parametrize('raw', [
    None,
    reading(measured_at=None),
    reading(received_at=None),
    reading(measured_at=NOW - timedelta(seconds=31)),
    reading(value=None), reading(value=True), reading(value=float('nan')),
    reading(value=float('inf')), reading(value=10 ** 400),
    reading(measured_at=NOW + timedelta(seconds=1)),
    reading(received_at=NOW + timedelta(seconds=1)),
    reading(received_at=NOW - timedelta(seconds=1)),
])
def test_invalid_quality_preserves_binder_issues_and_known_original_times(raw):
    data = project()
    bound = bind_power_measurement(data, 'grid_primary', raw, polarity=1,
                                   now=NOW, max_age=MAX_AGE, max_skew=MAX_SKEW)
    point = capture(data, raw)
    assert point.power_kw is None and point.issues
    assert point.issues == bound.value.issues
    assert point.measured_at == bound.value.oldest_measurement
    assert point.received_at == bound.received_at
    assert point.recorded_at == NOW
    assert point.source_id == ('power_grid' if raw is None else raw.source_id)
    if raw is None:
        assert point.measured_at is None and point.received_at is None


def test_unconfigured_source_cannot_make_valid_power_but_keeps_supplied_times():
    point = capture(project(source={'kind': 'unconfigured'}), reading())
    assert point.power_kw is None
    assert 'power_grid: source_unconfigured' in point.issues
    assert point.measured_at == point.received_at == NOW


@pytest.mark.parametrize('version', [1, 2])
def test_capture_revision_matches_archive_and_explicit_append_replay(tmp_path, version):
    data = project()
    data['name'] = 'Synthetische Wärme · unabhängig'
    if version == 2:
        data = migrate_project_v1_to_v2(data)
    point = capture(data, reading())
    store = SQLiteStorage(tmp_path / 'synthetic.sqlite')
    store.initialize()
    history = PowerHistoryStorage(store)
    history.initialize()
    revision = history.archive_project(data)
    assert point.project_revision == revision == fingerprint(data)
    assert history.append_samples(point.project_id, revision, [point]) == 1
    assert history.append_samples(point.project_id, revision, [point]) == 0
    assert history.read_samples(point.project_id, point.grid_id, point.channel_id,
                                start=NOW, end=NOW + timedelta(seconds=1)) == (point,)


@pytest.mark.parametrize('options', [
    {'measurement_id': 'unknown'}, {'measurement_id': None},
    {'record_id': '../other'}, {'record_id': ''}, {'polarity': True}, {'polarity': 0},
    {'recorded_at': None}, {'recorded_at': NOW.replace(tzinfo=None)},
    {'max_age': timedelta(seconds=-1)}, {'max_skew': timedelta(seconds=-1)},
])
def test_invalid_mapping_record_identity_and_limits_are_rejected(options):
    with pytest.raises(ValueError):
        capture(project(), reading(), **options)


@pytest.mark.parametrize('raw', [{'value': 2.5}, 2.5, True, object()])
def test_only_raw_reading_or_none_is_accepted(raw):
    with pytest.raises(ValueError):
        capture(project(), raw)


def test_invalid_project_and_source_ids_and_naive_reading_time_are_rejected():
    data = project()
    data['id'] = '../other'
    with pytest.raises(ValueError):
        capture(data, reading())
    for raw in (reading(source_id=''), reading(source_id='x' * 129),
                reading(measured_at=NOW.replace(tzinfo=None))):
        with pytest.raises(ValueError):
            capture(project(), raw)


def test_dst_fold_and_offset_times_are_preserved_as_distinct_utc_instants():
    first = datetime.fromisoformat('2026-10-25T02:00:00+02:00')
    second = datetime.fromisoformat('2026-10-25T02:00:00+01:00')
    points = [capture(project(), reading(measured_at=stamp, received_at=stamp),
                      record_id=f'fold_{i}', recorded_at=stamp)
              for i, stamp in enumerate((first, second))]
    assert points[1].measured_at - points[0].measured_at == timedelta(hours=1)
    for point in points:
        assert point.measured_at == point.received_at == point.recorded_at
        assert all(stamp.tzinfo is timezone.utc for stamp in (
            point.measured_at, point.received_at, point.recorded_at))


def test_later_input_edits_do_not_change_captured_result_or_original_revision():
    data = project()
    original = deepcopy(data)
    point = capture(data, reading())
    data['channels'][0]['source']['entity_id'] = 'sensor.later_edit'
    data['measurements'].clear()
    data['name'] = 'Changed'
    assert point.project_revision == fingerprint(original)
    assert point.channel_id == 'power_grid' and point.power_kw == 2.5 and point.issues == ()
    with pytest.raises(FrozenInstanceError):
        point.power_kw = 0
