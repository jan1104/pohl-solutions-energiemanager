"""Explicit immutable project archive in synthetic temporary shared SQLite."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from threading import Barrier

import pytest

from core.history_storage import PowerHistoryStorage
from core.project_v2 import migrate_project_v1_to_v2
from core.storage import SQLiteStorage, StorageConflict, StorageSchemaError


def project(version=1):
    data = json.loads((Path(__file__).resolve().parents[1] / 'examples/simple-project.json').read_text('utf-8'))
    data['name'] = 'Synthetische Anlage · Wärme'
    return migrate_project_v1_to_v2(data) if version == 2 else data


def repository(tmp_path):
    store = SQLiteStorage(tmp_path / 'shared.sqlite')
    store.initialize()
    history = PowerHistoryStorage(store)
    history.initialize()
    return store, history


def fingerprint(data):
    # Existing ProjectStore content-SHA protocol, independent of archive calls.
    body = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return sha256(body.encode('utf-8')).hexdigest()


@pytest.mark.parametrize('version', [1, 2])
def test_archive_keeps_format_and_canonical_content_revision(tmp_path, version):
    store, history = repository(tmp_path)
    data = project(version)
    original = deepcopy(data)
    revision = history.archive_project(data)
    assert revision == fingerprint(data)
    assert history.get_project(data['id'], revision) == original
    assert history.get_project(data['id'], revision)['schema_version'] == version
    data['name'] = 'Later caller edit'
    result = history.get_project(original['id'], revision)
    result['channels'].clear()
    assert history.get_project(original['id'], revision) == original
    assert history.archive_project(dict(reversed(list(original.items())))) == revision
    with sqlite3.connect(store.path) as connection:
        assert connection.execute('SELECT count(*) FROM power_history_revisions').fetchone() == (1,)
        assert connection.execute('SELECT count(*) FROM power_history_samples').fetchone() == (0,)


def test_archive_retains_old_configuration_and_distinguishes_numeric_content(tmp_path):
    _, history = repository(tmp_path)
    data = project(2)
    data['settings']['synthetic_number'] = 1
    old = history.archive_project(data)
    data['settings']['synthetic_number'] = 1.0
    newer = history.archive_project(data)
    assert old != newer
    assert type(history.get_project(data['id'], old)['settings']['synthetic_number']) is int
    assert type(history.get_project(data['id'], newer)['settings']['synthetic_number']) is float


def test_missing_keys_never_substitute_another_project_or_current_revision(tmp_path):
    _, history = repository(tmp_path)
    data = project()
    revision = history.archive_project(data)
    assert history.get_project('other_project', revision) is None
    assert history.get_project(data['id'], 'b' * 64) is None


def test_validation_and_lookup_keys_fail_before_database_work(tmp_path, monkeypatch):
    store, history = repository(tmp_path)

    def forbidden(*args, **kwargs):
        raise AssertionError('Invalid input must not open SQLite')

    monkeypatch.setattr(store, '_connection', forbidden)
    data = project()
    data['settings']['password'] = 'synthetic-private-marker'
    with pytest.raises(ValueError):
        history.archive_project(data)
    for key in (('', 'a' * 64), ('project', 'not-a-sha'), ('project', 'A' * 64), (None, 'a' * 64)):
        with pytest.raises(ValueError):
            history.get_project(*key)


def test_archive_and_get_do_not_implicitly_install_component(tmp_path):
    store = SQLiteStorage(tmp_path / 'shared.sqlite')
    store.initialize()
    history = PowerHistoryStorage(store)
    for operation in (lambda: history.archive_project(project()),
                      lambda: history.get_project('simple_project', 'a' * 64)):
        with pytest.raises(StorageSchemaError):
            operation()
    with sqlite3.connect(store.path) as connection:
        assert connection.execute("SELECT name FROM sqlite_master WHERE name LIKE 'power_history_%'").fetchall() == []


@pytest.mark.parametrize('body', [
    '{}', '{"private_marker":"do-not-echo"}', '{"id":"a","id":"b"}',
    '{"settings":{"value":NaN}}', 'not-json',
])
def test_corrupt_archive_is_not_returned_repaired_or_overwritten(tmp_path, body):
    store, history = repository(tmp_path)
    data = project()
    revision = history.archive_project(data)
    with sqlite3.connect(store.path) as connection:
        connection.execute('UPDATE power_history_revisions SET body=?', (body,))
    with pytest.raises(ValueError, match='invalid content') as error:
        history.get_project(data['id'], revision)
    assert 'private_marker' not in str(error.value)
    with pytest.raises(StorageConflict):
        history.archive_project(data)
    with sqlite3.connect(store.path) as connection:
        assert connection.execute('SELECT body FROM power_history_revisions').fetchall() == [(body,)]


@pytest.mark.parametrize('change', ['body', 'project_id', 'revision', 'pretty_body'])
def test_structurally_valid_content_must_match_key_and_canonical_bytes(tmp_path, change):
    store, history = repository(tmp_path)
    data = project()
    revision = history.archive_project(data)
    if change == 'body':
        data['name'] = 'Changed body'
    if change == 'project_id':
        data['id'] = 'other_project'
    if change == 'pretty_body':
        body = json.dumps(data, ensure_ascii=False, indent=2)
    else:
        body = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    with sqlite3.connect(store.path) as connection:
        connection.execute('UPDATE power_history_revisions SET body=?', (body,))
        if change == 'revision':
            connection.execute('UPDATE power_history_revisions SET project_revision=?', ('f' * 64,))
            revision = 'f' * 64
    with pytest.raises(ValueError, match='invalid content'):
        history.get_project('simple_project', revision)


def test_identical_repeat_does_not_execute_an_update_or_replace(tmp_path, monkeypatch):
    store, history = repository(tmp_path)
    data = project()
    revision = history.archive_project(data)
    original = store._connection
    statements = []

    @contextmanager
    def traced(*args, **kwargs):
        with original(*args, **kwargs) as connection:
            connection.set_trace_callback(statements.append)
            yield connection

    monkeypatch.setattr(store, '_connection', traced)
    assert history.archive_project(data) == revision
    assert not any(sql.lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE', 'REPLACE'))
                   for sql in statements)


def test_preparation_detaches_input_before_transaction_wait(tmp_path, monkeypatch):
    store, history = repository(tmp_path)
    data = project()
    before = deepcopy(data)
    original = store._transaction

    @contextmanager
    def edit_while_waiting():
        data['name'] = 'Caller changed after preparation'
        with original() as connection:
            yield connection

    monkeypatch.setattr(store, '_transaction', edit_while_waiting)
    revision = history.archive_project(data)
    assert history.get_project(before['id'], revision) == before


def test_read_uses_one_snapshot_across_concurrent_commit(tmp_path, monkeypatch):
    store, history = repository(tmp_path)
    data = project()
    revision = history.archive_project(data)
    with sqlite3.connect(store.path) as connection:
        connection.execute('PRAGMA journal_mode=WAL')
    original = history._check_schema

    def corrupt_after_schema_check(connection):
        original(connection)
        with sqlite3.connect(store.path) as writer:
            writer.execute('UPDATE power_history_revisions SET body=?', ('corrupt',))

    with monkeypatch.context() as patch:
        patch.setattr(history, '_check_schema', corrupt_after_schema_check)
        assert history.get_project(data['id'], revision) == data
    with pytest.raises(ValueError, match='invalid content'):
        history.get_project(data['id'], revision)


def test_failed_commit_rolls_back_new_revision(tmp_path, monkeypatch):
    store, history = repository(tmp_path)
    original = store._transaction

    @contextmanager
    def fail_before_commit():
        with original() as connection:
            yield connection
            raise RuntimeError('synthetic commit failure')

    monkeypatch.setattr(store, '_transaction', fail_before_commit)
    with pytest.raises(RuntimeError, match='synthetic'):
        history.archive_project(project())
    assert history.get_project('simple_project', fingerprint(project())) is None


def test_parallel_identical_archiving_creates_one_immutable_revision(tmp_path):
    store, _ = repository(tmp_path)
    data = project(2)
    barrier = Barrier(2)

    def archive():
        history = PowerHistoryStorage(SQLiteStorage(store.path))
        barrier.wait(timeout=5)
        return history.archive_project(data)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(archive) for _ in range(2)]
        assert [future.result(timeout=10) for future in futures] == [fingerprint(data)] * 2
    with sqlite3.connect(store.path) as connection:
        assert connection.execute('SELECT count(*) FROM power_history_revisions').fetchone() == (1,)
