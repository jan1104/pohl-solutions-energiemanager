"""Explicit async maintenance on synthetic temporary SQLite, never live files."""

import asyncio
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone, tzinfo
import json
from pathlib import Path
import sqlite3
from threading import Event, get_ident

import pytest

from core.history import PowerHistorySample
from core.history_context import AsyncPowerHistory
from core.history_storage import PowerHistoryStorage
from core.storage import SQLiteStorage, StorageSchemaError

NOW = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)


def repository(tmp_path):
    store = SQLiteStorage(tmp_path / 'synthetic.sqlite')
    store.initialize()
    handle = PowerHistoryStorage(store)
    handle.initialize()
    data = json.loads((Path(__file__).resolve().parents[1] / 'examples/simple-project.json').read_text('utf-8'))
    data['channels'][0]['source'] = {'kind': 'ha', 'entity_id': 'sensor.synthetic_power'}
    data['channels'].append({**data['channels'][0], 'id': 'other_channel'})
    data['measurements'].append({**data['measurements'][0], 'id': 'other_measurement',
                                 'role': 'branch', 'channel_id': 'other_channel'})
    revision = handle.archive_project(data)
    point = PowerHistorySample('a', data['id'], 'grid_main', 'grid_primary', 'power_grid',
                               'synthetic-source', revision, NOW, NOW, NOW, -2.5)
    return store, handle, data, point


def append(handle, point, points):
    handle.append_samples(point.project_id, point.project_revision, points)


def read(handle, point):
    return handle.read_samples(point.project_id, point.grid_id, point.channel_id,
                               start=NOW, end=NOW + timedelta(hours=1))


def test_prune_runs_in_worker_with_fixed_scope_strict_cutoff_and_limit(tmp_path):
    async def run():
        _, handle, data, point = repository(tmp_path)
        later = replace(point, record_id='b', recorded_at=NOW + timedelta(seconds=1))
        equal = replace(point, record_id='equal', recorded_at=NOW + timedelta(seconds=2))
        other_channel = replace(point, record_id='other', channel_id='other_channel',
                                measurement_id='other_measurement')
        append(handle, point, [point, later, equal, other_channel])
        other_project = deepcopy(data)
        other_project['id'] = 'another_project'
        other_revision = handle.archive_project(other_project)
        foreign = replace(point, project_id=other_project['id'], project_revision=other_revision)
        append(handle, foreign, [foreign])
        loop_thread = get_ident()
        threads = []

        async def executor(operation):
            def work():
                threads.append(get_ident())
                return operation()
            return await asyncio.to_thread(work)

        context = AsyncPowerHistory(point.project_id, handle, executor)
        cutoff = NOW + timedelta(seconds=2)
        assert await context.async_prune_samples('grid_main', 'power_grid', before=cutoff, limit=1) == 1
        assert read(handle, point) == (later, equal)
        assert await context.async_prune_samples('grid_main', 'power_grid', before=cutoff) == 1
        assert read(handle, point) == (equal,)
        assert read(handle, foreign) == (foreign,)
        assert read(handle, other_channel) == (other_channel,)
        assert threads and all(thread != loop_thread for thread in threads)
        assert handle.get_project(point.project_id, point.project_revision) == data
    asyncio.run(run())


@pytest.mark.parametrize('options', [
    {'limit': True}, {'limit': 0}, {'limit': 257}, {'limit': 1.5},
    {'before': None}, {'before': NOW.replace(tzinfo=None)},
    {'grid_id': ''}, {'channel_id': '../other'},
])
def test_invalid_arguments_never_enter_executor_queue(tmp_path, options):
    async def run():
        _, handle, _, point = repository(tmp_path)
        calls = []

        async def forbidden(operation):
            calls.append(operation)
            raise AssertionError('Invalid input must not reach executor')

        context = AsyncPowerHistory(point.project_id, handle, forbidden)
        arguments = {'grid_id': 'grid_main', 'channel_id': 'power_grid',
                     'before': NOW + timedelta(seconds=1), **options}
        with pytest.raises(ValueError):
            await context.async_prune_samples(**arguments)
        assert not calls
    asyncio.run(run())


class MutableZone(tzinfo):
    def __init__(self):
        self.offset = timedelta(hours=1)

    def utcoffset(self, value):
        return self.offset

    def dst(self, value):
        return timedelta(0)


def test_cutoff_is_normalized_before_queue_even_if_timezone_changes(tmp_path):
    async def run():
        _, handle, _, point = repository(tmp_path)
        append(handle, point, [point])
        queued, release = asyncio.Event(), asyncio.Event()

        async def executor(operation):
            queued.set()
            await release.wait()
            return await asyncio.to_thread(operation)

        context = AsyncPowerHistory(point.project_id, handle, executor)
        zone = MutableZone()
        cutoff = datetime(2026, 12, 3, 13, 0, 1, tzinfo=zone)
        task = asyncio.create_task(context.async_prune_samples('grid_main', 'power_grid', before=cutoff))
        try:
            await queued.wait()
            zone.offset = timedelta(hours=2)
            release.set()
            assert await task == 1
            assert read(handle, point) == ()
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
    asyncio.run(run())


@pytest.mark.parametrize('worker_failure', [False, True])
def test_repeated_cancellation_drains_delete_or_rollback_and_requires_readback(tmp_path, worker_failure):
    async def run():
        store, handle, _, point = repository(tmp_path)
        second = replace(point, record_id='b')
        append(handle, point, [point, second])
        if worker_failure:
            with sqlite3.connect(store.path) as connection:
                connection.execute('CREATE TABLE synthetic_reference (project_id TEXT, record_id TEXT, '
                                   'FOREIGN KEY(project_id,record_id) REFERENCES power_history_samples(project_id,record_id))')
                connection.execute('INSERT INTO synthetic_reference VALUES (?,?)', (point.project_id, 'b'))
        entered, release = Event(), Event()

        async def executor(operation):
            def work():
                entered.set()
                if not release.wait(5):
                    raise AssertionError('Synthetic maintenance worker was not released')
                return operation()
            return await asyncio.to_thread(work)

        context = AsyncPowerHistory(point.project_id, handle, executor)
        task = asyncio.create_task(context.async_prune_samples(
            'grid_main', 'power_grid', before=NOW + timedelta(seconds=1), limit=2 if worker_failure else 1))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await task
            # Retrying maintenance could delete another old point. Read back
            # instead: cancellation does not reveal whether deletion committed.
            assert read(handle, point) == ((point, second) if worker_failure else (second,))
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
    asyncio.run(run())


def test_uncancelled_worker_failure_surfaces_and_rolls_back(tmp_path):
    async def run():
        store, handle, _, point = repository(tmp_path)
        append(handle, point, [point, replace(point, record_id='b')])
        with sqlite3.connect(store.path) as connection:
            connection.execute('CREATE TABLE synthetic_reference (project_id TEXT, record_id TEXT, '
                               'FOREIGN KEY(project_id,record_id) REFERENCES power_history_samples(project_id,record_id))')
            connection.execute('INSERT INTO synthetic_reference VALUES (?,?)', (point.project_id, 'b'))
        context = AsyncPowerHistory(point.project_id, handle, asyncio.to_thread)
        with pytest.raises(sqlite3.IntegrityError):
            await context.async_prune_samples('grid_main', 'power_grid', before=NOW + timedelta(seconds=1))
        assert tuple(p.record_id for p in read(handle, point)) == ('a', 'b')
    asyncio.run(run())


def test_async_prune_does_not_install_optional_schema(tmp_path):
    async def run():
        store = SQLiteStorage(tmp_path / 'no-component.sqlite')
        store.initialize()
        context = AsyncPowerHistory('simple_project', PowerHistoryStorage(store), asyncio.to_thread)
        with pytest.raises(StorageSchemaError):
            await context.async_prune_samples('grid_main', 'power_grid', before=NOW)
        with sqlite3.connect(store.path) as connection:
            assert connection.execute("SELECT name FROM sqlite_master WHERE name LIKE 'power_history_%'").fetchall() == []
    asyncio.run(run())
