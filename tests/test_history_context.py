"""Project-scoped async history through real temporary SQLite and executors."""

import asyncio
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone, tzinfo
import json
from pathlib import Path
import sqlite3
from threading import get_ident

import pytest

from core.history import PowerHistorySample
from core.history_context import AsyncPowerHistory
from core.history_storage import PowerHistoryStorage
from core.storage import SQLiteStorage, StorageSchemaError

NOW = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)


def project():
    data = json.loads((Path(__file__).resolve().parents[1] / 'examples/simple-project.json').read_text('utf-8'))
    data['channels'][0]['source'] = {'kind': 'ha', 'entity_id': 'sensor.synthetic_power'}
    return data


def repository(tmp_path):
    store = SQLiteStorage(tmp_path / 'shared.sqlite')
    store.initialize()
    handle = PowerHistoryStorage(store)
    handle.initialize()
    return handle


def sample(revision):
    return PowerHistorySample('sample_1', 'simple_project', 'grid_main', 'grid_primary',
                                'power_grid', 'synthetic-source', revision, NOW, NOW, NOW, -2.5)


def test_context_construction_is_inert_fixed_and_has_no_install_interface(tmp_path):
    store = SQLiteStorage(tmp_path / 'absent.sqlite')
    calls = []
    context = AsyncPowerHistory('simple_project', PowerHistoryStorage(store), calls.append)
    assert not store.path.exists() and not calls
    assert not hasattr(context, 'initialize') and not hasattr(context, 'async_initialize')
    with pytest.raises(FrozenInstanceError):
        context.project_id = 'another_project'
    for args in (('', PowerHistoryStorage(store), calls.append),
                 ('simple_project', store, calls.append),
                 ('simple_project', PowerHistoryStorage(store), None)):
        with pytest.raises(ValueError):
            AsyncPowerHistory(*args)


def test_all_operations_run_in_worker_and_preserve_scope_and_data(tmp_path):
    async def run():
        handle = repository(tmp_path)
        threads = []
        loop_thread = get_ident()

        async def executor(operation):
            def work():
                threads.append(get_ident())
                return operation()
            return await asyncio.to_thread(work)

        context = AsyncPowerHistory('simple_project', handle, executor)
        data = project()
        revision = await context.async_archive_project(data)
        point = sample(revision)
        assert await context.async_append_samples(revision, [point]) == 1
        assert await context.async_append_samples(revision, [point]) == 0
        assert await context.async_read_samples('grid_main', 'power_grid',
                                                 start=NOW, end=NOW + timedelta(hours=1)) == (point,)
        copied = await context.async_get_project(revision)
        copied['channels'].clear()
        assert await context.async_get_project(revision) == data
        assert len(threads) == 6 and all(thread != loop_thread for thread in threads)
        other = AsyncPowerHistory('other_project', handle, executor)
        assert await other.async_get_project(revision) is None
        assert await other.async_read_samples('grid_main', 'power_grid',
                                               start=NOW, end=NOW + timedelta(hours=1)) == ()
    asyncio.run(run())


def test_invalid_arguments_never_enter_worker_queue(tmp_path):
    async def run():
        handle = repository(tmp_path)
        calls = []

        async def executor(operation):
            calls.append(operation)
            raise AssertionError('Invalid input must fail before executor')

        context = AsyncPowerHistory('simple_project', handle, executor)
        foreign = project()
        foreign['id'] = 'another_project'
        secret = project()
        secret['settings']['password'] = 'synthetic-only'
        for data in (foreign, secret):
            with pytest.raises(ValueError):
                await context.async_archive_project(data)
        with pytest.raises(ValueError):
            await context.async_get_project('bad-revision')
        with pytest.raises(ValueError):
            await context.async_append_samples('a' * 64, [replace(sample('a' * 64), project_id='other')])
        for options in ({'limit': True}, {'after': [NOW, 'sample_1']}, {'end': NOW},
                        {'start': NOW.replace(tzinfo=None)}):
            with pytest.raises(ValueError):
                await context.async_read_samples('grid_main', 'power_grid',
                    **{'start': NOW, 'end': NOW + timedelta(hours=1), **options})
        assert calls == []
    asyncio.run(run())


def test_archive_and_batch_are_detached_before_queued_work(tmp_path):
    async def run():
        handle = repository(tmp_path)
        queued, release = asyncio.Event(), asyncio.Event()

        async def executor(operation):
            queued.set()
            await release.wait()
            return await asyncio.to_thread(operation)

        context = AsyncPowerHistory('simple_project', handle, executor)
        data = project()
        original_name = data['name']
        task = asyncio.create_task(context.async_archive_project(data))
        try:
            await queued.wait()
            data['name'] = 'Changed after queue acceptance'
            release.set()
            revision = await task
            assert (await context.async_get_project(revision))['name'] == original_name
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
        queued.clear()
        release.clear()
        point = sample(revision)
        records = [point]
        task = asyncio.create_task(context.async_append_samples(revision, records))
        try:
            await queued.wait()
            records.clear()
            release.set()
            assert await task == 1
            assert await context.async_read_samples('grid_main', 'power_grid',
                start=NOW, end=NOW + timedelta(hours=1)) == (point,)
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
    asyncio.run(run())


def test_query_clock_and_cursor_are_normalized_before_worker_queue(tmp_path):
    class MutableZone(tzinfo):
        offset = timedelta(hours=1)

        def utcoffset(self, value):
            return self.offset

        def dst(self, value):
            return timedelta(0)

    async def run():
        handle = repository(tmp_path)
        revision = handle.archive_project(project())
        point = sample(revision)
        handle.append_samples(point.project_id, revision, [point])
        queued, release = asyncio.Event(), asyncio.Event()

        async def executor(operation):
            queued.set()
            await release.wait()
            return await asyncio.to_thread(operation)

        context = AsyncPowerHistory(point.project_id, handle, executor)
        zone = MutableZone()
        start = datetime(2026, 12, 1, 13, tzinfo=zone)
        task = asyncio.create_task(context.async_read_samples(
            'grid_main', 'power_grid', start=start, end=start + timedelta(hours=1),
            after=(start, 'a')))
        try:
            await queued.wait()
            zone.offset = timedelta(hours=2)
            release.set()
            assert await task == (point,)
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
    asyncio.run(run())


@pytest.mark.parametrize('worker_conflict', [False, True])
def test_repeated_cancellation_drains_accepted_commit_or_conflict(tmp_path, worker_conflict):
    async def run():
        handle = repository(tmp_path)
        revision = handle.archive_project(project())
        point = sample(revision)
        if worker_conflict:
            handle.append_samples(point.project_id, revision, [point])
        queued, release = asyncio.Event(), asyncio.Event()

        async def executor(operation):
            queued.set()
            await release.wait()
            return await asyncio.to_thread(operation)

        context = AsyncPowerHistory(point.project_id, handle, executor)
        submitted = replace(point, power_kw=9) if worker_conflict else point
        task = asyncio.create_task(context.async_append_samples(revision, [submitted]))
        try:
            await queued.wait()
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert await context.async_read_samples('grid_main', 'power_grid',
                start=NOW, end=NOW + timedelta(hours=1)) == (point,)
            assert await context.async_append_samples(revision, [point]) == 0
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
    asyncio.run(run())


def test_async_context_does_not_install_optional_schema(tmp_path):
    async def run():
        store = SQLiteStorage(tmp_path / 'no-component.sqlite')
        store.initialize()
        context = AsyncPowerHistory('simple_project', PowerHistoryStorage(store), asyncio.to_thread)
        with pytest.raises(StorageSchemaError):
            await context.async_archive_project(project())
        with sqlite3.connect(store.path) as connection:
            assert connection.execute("SELECT name FROM sqlite_master WHERE name LIKE 'power_history_%'").fetchall() == []
    asyncio.run(run())
