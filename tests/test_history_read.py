"""Bounded snapshot reads of synthetic history; no runtime or device capture."""

from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3

import pytest

from core.history import PowerHistorySample
from core.history_storage import PowerHistoryStorage
from core.storage import SQLiteStorage, StorageSchemaError

NOW = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)


def repository(tmp_path):
    store = SQLiteStorage(tmp_path / 'shared.sqlite')
    store.initialize()
    history = PowerHistoryStorage(store)
    history.initialize()
    data = json.loads((Path(__file__).resolve().parents[1] / 'examples/simple-project.json').read_text('utf-8'))
    data['channels'][0]['source'] = {'kind': 'ha', 'entity_id': 'sensor.synthetic_power'}
    revision = history.archive_project(data)
    sample = PowerHistorySample('sample_1', data['id'], 'grid_main', 'grid_primary', 'power_grid',
                                'synthetic-source', revision, NOW, NOW, NOW, -2.5)
    return store, history, data, sample


def append(history, sample, records):
    return history.append_samples(sample.project_id, sample.project_revision, records)


def read(history, sample, **options):
    return history.read_samples(sample.project_id, sample.grid_id, sample.channel_id,
                                 **{'start': NOW, 'end': NOW + timedelta(hours=1), **options})


def test_read_roundtrip_keeps_signed_values_quality_and_frozen_scope(tmp_path):
    _, history, _, sample = repository(tmp_path)
    missing = replace(sample, record_id='missing', power_kw=None, measured_at=None,
                      received_at=None, issues=['missing_time'])
    append(history, sample, [sample, missing])
    result = read(history, sample)
    assert result == (missing, sample)
    assert result[0].power_kw is None and result[1].power_kw == -2.5
    with pytest.raises(FrozenInstanceError):
        result[1].power_kw = 0


def test_range_is_half_open_and_cursor_pages_equal_time_records_by_id(tmp_path):
    _, history, _, sample = repository(tmp_path)
    records = [replace(sample, record_id=key) for key in ('z', 'a', 'm')]
    records.extend([replace(sample, record_id='before', recorded_at=NOW - timedelta(seconds=1),
                            measured_at=NOW - timedelta(seconds=1), received_at=NOW - timedelta(seconds=1)),
                    replace(sample, record_id='end', recorded_at=NOW + timedelta(hours=1))])
    append(history, sample, records)
    first = read(history, sample, limit=2)
    assert [row.record_id for row in first] == ['a', 'm']
    cursor = (first[-1].recorded_at, first[-1].record_id)
    second = read(history, sample, limit=2, after=cursor)
    assert [row.record_id for row in second] == ['z']
    assert read(history, sample, after=(second[-1].recorded_at, 'zz')) == ()


def test_empty_scope_does_not_substitute_other_project_grid_or_channel(tmp_path):
    _, history, _, sample = repository(tmp_path)
    append(history, sample, [sample])
    for changed in ({'project_id': 'other'}, {'grid_id': 'other'}, {'channel_id': 'other'}):
        assert read(history, replace(sample, **changed)) == ()


@pytest.mark.parametrize('options', [
    {'limit': 0}, {'limit': 257}, {'limit': True}, {'limit': 1.5},
    {'start': NOW.replace(tzinfo=None)}, {'start': None}, {'end': NOW},
    {'end': NOW + timedelta(days=31, microseconds=1)},
    {'after': [NOW, 'sample_1']}, {'after': (NOW,)},
    {'after': (NOW.replace(tzinfo=None), 'sample_1')}, {'after': (NOW, '')},
    {'after': (NOW - timedelta(microseconds=1), 'sample_1')},
    {'after': (NOW + timedelta(hours=1), 'sample_1')},
])
def test_invalid_query_fails_before_sqlite_work(tmp_path, monkeypatch, options):
    store, history, _, sample = repository(tmp_path)

    def forbidden(*args, **kwargs):
        raise AssertionError('Invalid query must not open SQLite')

    monkeypatch.setattr(store, '_connection', forbidden)
    with pytest.raises(ValueError):
        read(history, sample, **options)


def test_autumn_offsets_and_elapsed_range_limits_are_normalized_in_utc(tmp_path):
    _, history, _, sample = repository(tmp_path)
    first = datetime.fromisoformat('2026-10-25T02:00:00+02:00')
    second = datetime.fromisoformat('2026-10-25T02:00:00+01:00')
    records = [replace(sample, record_id=f'fold_{i}', recorded_at=instant,
                       measured_at=instant, received_at=instant) for i, instant in enumerate((first, second))]
    append(history, sample, records)
    result = read(history, sample, start=first, end=second + timedelta(minutes=15))
    assert result == tuple(records)
    assert result[1].recorded_at - result[0].recorded_at == timedelta(hours=1)
    assert read(history, sample, end=NOW + timedelta(days=31)) == ()


@pytest.mark.parametrize('column,value', [
    ('issues', '[ ]'), ('issues', '["private-marker",NaN]'), ('issues', '['),
    ('recorded_at', '2026-12-01T12:00:00+00:00'),
    ('measured_at', '2026-12-01T13:00:00.000000+01:00'),
    ('power_kw', None), ('power_kw', float('inf')),
    ('channel_id', 'other'), ('measurement_id', 'absent'),
])
def test_one_corrupt_returned_row_fails_whole_page_without_repair(tmp_path, column, value):
    store, history, _, sample = repository(tmp_path)
    append(history, sample, [sample, replace(sample, record_id='a_valid')])
    # Column names are test constants, never external query input.
    with sqlite3.connect(store.path) as connection:
        connection.execute(f'UPDATE power_history_samples SET {column}=? WHERE record_id=?',
                           (value, sample.record_id))
    if column == 'channel_id':
        sample = replace(sample, channel_id='other')
    with pytest.raises(ValueError) as error:
        read(history, sample, start=NOW - timedelta(seconds=1))
    assert 'private-marker' not in str(error.value)
    with sqlite3.connect(store.path) as connection:
        assert connection.execute(f'SELECT {column} FROM power_history_samples WHERE record_id=?',
                                  (sample.record_id,)).fetchone() == (value,)


def test_default_page_cap_preserves_later_points_for_explicit_cursor(tmp_path):
    _, history, _, sample = repository(tmp_path)
    points = [replace(sample, record_id=f'point_{i:03d}', recorded_at=NOW + timedelta(microseconds=i))
              for i in range(257)]
    append(history, sample, points[:256])
    append(history, sample, points[256:])
    first = read(history, sample)
    assert first == tuple(points[:256])
    assert read(history, sample, after=(first[-1].recorded_at, first[-1].record_id)) == (points[-1],)


@pytest.mark.parametrize('corruption', ['body', 'missing'])
def test_archive_corruption_or_missing_reference_fails_entire_page(tmp_path, corruption):
    store, history, _, sample = repository(tmp_path)
    append(history, sample, [sample])
    with sqlite3.connect(store.path) as connection:
        if corruption == 'body':
            connection.execute('UPDATE power_history_revisions SET body=?', ('corrupt',))
        else:
            # Deliberately corrupt through external SQL with foreign keys off.
            connection.execute('DELETE FROM power_history_revisions')
    with pytest.raises(ValueError):
        read(history, sample)


def test_multiple_archived_revisions_are_validated_once_each(tmp_path, monkeypatch):
    import core.history_storage as module
    _, history, data, sample = repository(tmp_path)
    append(history, sample, [sample, replace(sample, record_id='same_revision')])
    data['name'] = 'Synthetic later mapping'
    revision = history.archive_project(data)
    newer = replace(sample, record_id='new_revision', project_revision=revision)
    append(history, newer, [newer])
    calls = []
    original = module._archived_project

    def counted(body, project_id, revision):
        calls.append(revision)
        return original(body, project_id, revision)

    monkeypatch.setattr(module, '_archived_project', counted)
    assert len(read(history, sample)) == 3
    assert sorted(calls) == sorted([sample.project_revision, revision])


def test_snapshot_excludes_concurrent_commit_until_next_read(tmp_path, monkeypatch):
    store, history, _, sample = repository(tmp_path)
    append(history, sample, [sample])
    with sqlite3.connect(store.path) as connection:
        connection.execute('PRAGMA journal_mode=WAL')
    original = history._check_schema
    newer = replace(sample, record_id='later')

    def commit_after_snapshot(connection):
        original(connection)
        writer = PowerHistoryStorage(SQLiteStorage(store.path))
        append(writer, newer, [newer])

    with monkeypatch.context() as patch:
        patch.setattr(history, '_check_schema', commit_after_snapshot)
        assert read(history, sample) == (sample,)
    assert len(read(history, sample)) == 2


def test_read_does_not_install_optional_schema(tmp_path):
    _, _, _, sample = repository(tmp_path)
    store = SQLiteStorage(tmp_path / 'no-component.sqlite')
    store.initialize()
    with pytest.raises(StorageSchemaError):
        read(PowerHistoryStorage(store), sample)
