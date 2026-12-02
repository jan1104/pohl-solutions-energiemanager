"""Explicit retention maintenance on synthetic temporary SQLite only."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from threading import Barrier

import pytest

from core.history import PowerHistorySample
from core.history_context import AsyncPowerHistory
from core.history_reader import ModuleHistoryReader
from core.history_storage import PowerHistoryStorage
from core.storage import SQLiteStorage, StorageSchemaError

NOW = datetime(2026, 12, 2, tzinfo=timezone.utc)


def repository(tmp_path):
    store = SQLiteStorage(tmp_path / 'shared.sqlite')
    store.initialize()
    history = PowerHistoryStorage(store)
    history.initialize()
    data = json.loads((Path(__file__).resolve().parents[1] / 'examples/simple-project.json').read_text('utf-8'))
    data['channels'][0]['source'] = {'kind': 'ha', 'entity_id': 'sensor.synthetic_power'}
    data['channels'].append({**data['channels'][0], 'id': 'other_channel'})
    data['measurements'].append({**data['measurements'][0], 'id': 'other_measurement',
                                 'role': 'branch', 'channel_id': 'other_channel'})
    revision = history.archive_project(data)
    point = PowerHistorySample('sample_1', data['id'], 'grid_main', 'grid_primary', 'power_grid',
                               'synthetic-source', revision, NOW, NOW, NOW, -2.5)
    return store, history, data, point


def append(history, point, records):
    return history.append_samples(point.project_id, point.project_revision, records)


def prune(history, point, **options):
    return history.prune_samples(point.project_id, point.grid_id, point.channel_id,
                                 **{'before': NOW + timedelta(seconds=1), **options})


def stored_ids(store):
    with sqlite3.connect(store.path) as connection:
        return connection.execute('SELECT project_id,record_id FROM power_history_samples '
                                   'ORDER BY project_id,record_id').fetchall()


def test_strict_recording_cutoff_preserves_equal_newer_and_late_recorded_points(tmp_path):
    store, history, data, point = repository(tmp_path)
    records = [point, replace(point, record_id='equal', recorded_at=NOW + timedelta(seconds=1)),
               replace(point, record_id='late', recorded_at=NOW + timedelta(seconds=2),
                       measured_at=NOW - timedelta(days=1)),
               replace(point, record_id='unknown', power_kw=None, measured_at=None,
                       received_at=None, issues=['missing_time'])]
    append(history, point, records)
    assert prune(history, point) == 2
    assert stored_ids(store) == [(point.project_id, 'equal'), (point.project_id, 'late')]
    assert prune(history, point) == 0
    assert history.get_project(point.project_id, point.project_revision) == data


def test_prune_is_scoped_and_leaves_other_channels_projects_and_config_intact(tmp_path):
    store, history, data, point = repository(tmp_path)
    module = store.for_module('simple_project', 'synthetic_module', schema_version=1)
    module.put('settings', {'value': 42}, expected_revision=None)
    append(history, point, [point, replace(point, record_id='other_channel_point',
                                         channel_id='other_channel', measurement_id='other_measurement')])
    other = deepcopy(data)
    other['id'] = 'another_project'
    other_revision = history.archive_project(other)
    other_point = replace(point, project_id=other['id'], project_revision=other_revision)
    append(history, other_point, [other_point])
    for changed in ({'grid_id': 'unknown'}, {'channel_id': 'unknown'}, {'project_id': 'unknown'}):
        assert prune(history, replace(point, **changed)) == 0
    assert prune(history, point) == 1
    assert stored_ids(store) == [('another_project', 'sample_1'), ('simple_project', 'other_channel_point')]
    assert module.get('settings').data == {'value': 42} and module.get('settings').revision == 1
    assert history.get_project(point.project_id, point.project_revision) == data
    assert history.get_project(other['id'], other_revision) == other


def test_oldest_first_order_is_deterministic_at_equal_timestamps(tmp_path):
    store, history, _, point = repository(tmp_path)
    append(history, point, [replace(point, record_id=key) for key in ('z', 'a', 'm')])
    assert prune(history, point, limit=2) == 2
    assert stored_ids(store) == [(point.project_id, 'z')]
    assert prune(history, point, limit=2) == 1


def test_default_cap_removes_at_most_256_points(tmp_path):
    store, history, _, point = repository(tmp_path)
    points = [replace(point, record_id=f'point_{i:03d}') for i in range(257)]
    append(history, point, points[:256])
    append(history, point, points[256:])
    assert prune(history, point) == 256
    assert stored_ids(store) == [(point.project_id, 'point_256')]


@pytest.mark.parametrize('options', [{'limit': 0}, {'limit': 257}, {'limit': True},
                                     {'limit': 1.5}, {'before': None},
                                     {'before': NOW.replace(tzinfo=None)}])
def test_invalid_maintenance_arguments_fail_before_connection(tmp_path, monkeypatch, options):
    store, history, _, point = repository(tmp_path)

    def forbidden(*args, **kwargs):
        raise AssertionError('Invalid maintenance must fail before SQLite')

    monkeypatch.setattr(store, '_connection', forbidden)
    with pytest.raises(ValueError):
        prune(history, point, **options)


def test_cutoff_uses_utc_in_repeated_autumn_hour(tmp_path):
    store, history, _, point = repository(tmp_path)
    first = datetime.fromisoformat('2026-10-25T02:00:00+02:00')
    second = datetime.fromisoformat('2026-10-25T02:00:00+01:00')
    points = [replace(point, record_id=f'fold_{i}', recorded_at=stamp, received_at=stamp,
                      measured_at=stamp) for i, stamp in enumerate((first, second))]
    append(history, point, points)
    assert prune(history, point, before=second) == 1
    assert stored_ids(store) == [(point.project_id, 'fold_1')]


@pytest.mark.parametrize('corruption', ['point', 'archive', 'missing_archive'])
def test_corrupt_selected_candidate_prevents_all_deletion(tmp_path, corruption):
    store, history, _, point = repository(tmp_path)
    append(history, point, [replace(point, record_id='a'), replace(point, record_id='b')])
    with sqlite3.connect(store.path) as connection:
        if corruption == 'point':
            connection.execute('UPDATE power_history_samples SET issues=? WHERE record_id=?', ('[ ]', 'b'))
        elif corruption == 'archive':
            connection.execute('UPDATE power_history_revisions SET body=?', ('corrupt',))
        else:
            connection.execute('DELETE FROM power_history_revisions')
    before = stored_ids(store)
    with pytest.raises(ValueError):
        prune(history, point)
    assert stored_ids(store) == before


def test_late_foreign_key_failure_rolls_back_earlier_deletes(tmp_path):
    store, history, _, point = repository(tmp_path)
    append(history, point, [replace(point, record_id='a'), replace(point, record_id='b')])
    with sqlite3.connect(store.path) as connection:
        connection.execute('CREATE TABLE synthetic_reference (project_id TEXT, record_id TEXT, '
                           'FOREIGN KEY(project_id,record_id) REFERENCES power_history_samples(project_id,record_id))')
        connection.execute('INSERT INTO synthetic_reference VALUES (?,?)', (point.project_id, 'b'))
    before = stored_ids(store)
    with pytest.raises(sqlite3.IntegrityError):
        prune(history, point)
    assert stored_ids(store) == before


def test_parallel_prunes_never_double_count_or_touch_newer_points(tmp_path):
    store, history, _, point = repository(tmp_path)
    append(history, point, [replace(point, record_id=f'point_{i}') for i in range(4)])
    barrier = Barrier(2)

    def maintain():
        owner = PowerHistoryStorage(SQLiteStorage(store.path))
        barrier.wait(timeout=5)
        return prune(owner, point, limit=3)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(maintain) for _ in range(2)]
        assert sorted(future.result(timeout=10) for future in futures) == [1, 3]
    assert stored_ids(store) == []


def test_prune_is_not_exposed_through_async_or_module_port_and_never_installs(tmp_path):
    store, _, _, point = repository(tmp_path)
    store = SQLiteStorage(tmp_path / 'no-component.sqlite')
    store.initialize()
    owner = PowerHistoryStorage(store)
    with pytest.raises(StorageSchemaError):
        prune(owner, point)
    for port in (AsyncPowerHistory(point.project_id, owner, lambda op: None),
                 ModuleHistoryReader(point.project_id, lambda: None, lambda: None)):
        assert not hasattr(port, 'prune_samples') and not hasattr(port, 'async_prune_samples')
