"""Pure explicit reader port: no SQLite owner, implicit calls or writes."""

import asyncio
from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone

import pytest

from core.history_reader import ModuleHistoryReader

NOW = datetime(2026, 12, 2, tzinfo=timezone.utc)


def test_reader_construction_is_inert_fixed_and_read_only():
    calls = []
    reader = ModuleHistoryReader('synthetic_project', calls.append, calls.append)
    assert calls == []
    for method in ('initialize', 'async_initialize', 'async_append_samples', 'async_archive_project'):
        assert not hasattr(reader, method)
    with pytest.raises(FrozenInstanceError):
        reader.project_id = 'other'
    for args in (('', calls.append, calls.append), ('project', None, calls.append)):
        with pytest.raises(ValueError):
            ModuleHistoryReader(*args)


def test_reader_normalizes_range_and_cursor_before_callback():
    async def run():
        calls = []

        async def read(*args, **kwargs):
            calls.append((args, kwargs))
            return ()

        async def get(revision):
            calls.append(revision)
            return None

        reader = ModuleHistoryReader('synthetic_project', read, get)
        local = NOW.astimezone(timezone(timedelta(hours=1)))
        assert await reader.async_read_samples('grid', 'channel', start=local,
            end=local + timedelta(hours=1), limit=5, after=(local, 'sample_1')) == ()
        args, query = calls[0]
        assert args == ('grid', 'channel') and query['limit'] == 5
        assert query['start'].tzinfo is timezone.utc and query['start'] == NOW
        assert query['end'] == NOW + timedelta(hours=1)
        assert query['after'][0].tzinfo is timezone.utc and query['after'] == (NOW, 'sample_1')
        assert await reader.async_get_project('a' * 64) is None
        assert calls[1] == 'a' * 64
    asyncio.run(run())


@pytest.mark.parametrize('options', [{'limit': True}, {'after': [NOW, 'sample']},
                                     {'start': NOW.replace(tzinfo=None)}, {'end': NOW}])
def test_invalid_queries_never_invoke_owner(options):
    async def run():
        calls = []
        reader = ModuleHistoryReader('synthetic_project', calls.append, calls.append)
        with pytest.raises(ValueError):
            await reader.async_read_samples('grid', 'channel',
                **{'start': NOW, 'end': NOW + timedelta(hours=1), **options})
        with pytest.raises(ValueError):
            await reader.async_get_project('invalid')
        assert not calls
    asyncio.run(run())
