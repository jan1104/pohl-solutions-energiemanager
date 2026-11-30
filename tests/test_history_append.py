"""Atomic explicit history writes with synthetic mappings and temporary SQLite."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from threading import Barrier

import pytest

from core.history import PowerHistorySample
from core.history_storage import PowerHistoryStorage
from core.project_v2 import migrate_project_v1_to_v2
from core.storage import SQLiteStorage, StorageConflict, StorageSchemaError

NOW = datetime(2026, 11, 30, 12, 0, 0, 123456, tzinfo=timezone.utc)


def repository(tmp_path, *, configured=True, version=2):
    store = SQLiteStorage(tmp_path / 'shared.sqlite')
    store.initialize()
    history = PowerHistoryStorage(store)
    history.initialize()
    data = json.loads((Path(__file__).resolve().parents[1] / 'examples/simple-project.json').read_text('utf-8'))
    if configured:
        data['channels'][0]['source'] = {'kind': 'ha', 'entity_id': 'sensor.synthetic_power'}
    if version == 2:
        data = migrate_project_v1_to_v2(data)
    revision = history.archive_project(data)
    sample = PowerHistorySample('sample_1', data['id'], 'grid_main', 'grid_primary', 'power_grid',
                                'synthetic-source', revision, NOW, NOW - timedelta(seconds=2),
                                NOW - timedelta(seconds=1), -2.5)
    return store, history, data, sample


def append(history, sample, records=None):
    return history.append_samples(sample.project_id, sample.project_revision,
                                  [sample] if records is None else records)


def rows(store):
    with sqlite3.connect(store.path) as connection:
        return connection.execute('SELECT * FROM power_history_samples ORDER BY record_id').fetchall()


@pytest.mark.parametrize('version', [1, 2])
def test_explicit_append_reopens_with_exact_times_units_and_no_repeat_dml(tmp_path, version, monkeypatch):
    store, history, data, sample = repository(tmp_path, version=version)
    assert append(history, sample) == 1
    stored = rows(store)
    assert stored[0][7:12] == ('2026-11-30T12:00:00.123456+00:00',
                              '2026-11-30T11:59:58.123456+00:00',
                              '2026-11-30T11:59:59.123456+00:00', -2.5, '[]')
    original = store._connection
    statements = []

    @contextmanager
    def traced(*args, **kwargs):
        with original(*args, **kwargs) as connection:
            connection.set_trace_callback(statements.append)
            yield connection

    with monkeypatch.context() as patch:
        patch.setattr(store, '_connection', traced)
        assert append(history, sample) == 0
    assert not any(sql.lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE', 'REPLACE'))
                   for sql in statements)
    assert rows(store) == stored
    reopened = PowerHistoryStorage(SQLiteStorage(store.path))
    assert append(reopened, sample) == 0
    assert reopened.get_project(data['id'], sample.project_revision) == data


def test_invalid_quality_and_unknown_times_remain_missing_not_zero(tmp_path):
    store, history, _, sample = repository(tmp_path, configured=False)
    with pytest.raises(ValueError, match='configured'):
        append(history, sample)
    invalid = replace(sample, power_kw=None, measured_at=None, received_at=None,
                      issues=['missing_time', 'source_unconfigured'])
    assert append(history, invalid) == 1
    assert rows(store)[0][8:] == (None, None, None, '["missing_time","source_unconfigured"]')


@pytest.mark.parametrize('changes', [
    {'measurement_id': 'absent'}, {'channel_id': 'absent'}, {'grid_id': 'another_grid'},
])
def test_bad_mapping_rolls_back_earlier_new_points(tmp_path, changes):
    store, history, _, sample = repository(tmp_path)
    bad = replace(sample, record_id='sample_2', **changes)
    with pytest.raises(ValueError, match='mapping'):
        append(history, sample, [sample, bad])
    assert rows(store) == []


@pytest.mark.parametrize('changes', [{'power_kw': 9}, {'source_id': 'different-source'},
                                    {'recorded_at': NOW + timedelta(seconds=1)}])
def test_conflicting_record_rolls_back_entire_batch_without_overwriting(tmp_path, changes):
    store, history, _, sample = repository(tmp_path)
    append(history, sample)
    before = rows(store)
    with pytest.raises(StorageConflict):
        append(history, sample, [replace(sample, record_id='new'), replace(sample, **changes)])
    assert rows(store) == before


def test_new_revision_does_not_reinterpret_existing_identity(tmp_path):
    store, history, data, sample = repository(tmp_path)
    append(history, sample)
    data['name'] = 'Synthetic later configuration'
    revision = history.archive_project(data)
    with pytest.raises(StorageConflict):
        append(history, replace(sample, project_revision=revision))
    assert rows(store)[0][6] == sample.project_revision


def test_unknown_or_corrupt_archive_never_creates_samples(tmp_path):
    store, history, _, sample = repository(tmp_path)
    with pytest.raises(ValueError, match='archived before'):
        append(history, replace(sample, project_revision='f' * 64))
    with sqlite3.connect(store.path) as connection:
        connection.execute('UPDATE power_history_revisions SET body=?', ('corrupt',))
    with pytest.raises(ValueError, match='invalid content'):
        append(history, sample)
    assert rows(store) == []


def test_mixed_scope_and_duplicate_batch_fail_before_opening_sqlite(tmp_path, monkeypatch):
    store, history, _, sample = repository(tmp_path)

    def forbidden(*args, **kwargs):
        raise AssertionError('Invalid batch must fail before SQLite')

    monkeypatch.setattr(store, '_connection', forbidden)
    for batch in ([sample, sample], [replace(sample, project_id='other')],
                  [replace(sample, project_revision='f' * 64)], []):
        with pytest.raises(ValueError):
            append(history, sample, batch)


def test_batch_is_detached_before_transaction_and_setup_is_never_implicit(tmp_path, monkeypatch):
    store, history, _, sample = repository(tmp_path)
    records = [sample]
    original = store._transaction

    @contextmanager
    def clear_before_lock():
        records.clear()
        with original() as connection:
            yield connection

    with monkeypatch.context() as patch:
        patch.setattr(store, '_transaction', clear_before_lock)
        assert append(history, sample, records) == 1
    assert len(rows(store)) == 1
    other = SQLiteStorage(tmp_path / 'without-component.sqlite')
    other.initialize()
    with pytest.raises(StorageSchemaError):
        append(PowerHistoryStorage(other), sample)
    with sqlite3.connect(other.path) as connection:
        assert connection.execute("SELECT name FROM sqlite_master WHERE name LIKE 'power_history_%'").fetchall() == []


def test_parallel_identical_batches_commit_only_one_copy(tmp_path):
    store, _, _, sample = repository(tmp_path)
    barrier = Barrier(2)

    def write():
        history = PowerHistoryStorage(SQLiteStorage(store.path))
        barrier.wait(timeout=5)
        return append(history, sample)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(write) for _ in range(2)]
        assert sorted(future.result(timeout=10) for future in futures) == [0, 1]
    assert len(rows(store)) == 1
