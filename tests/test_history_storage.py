"""Explicit optional schema only; synthetic temporary shared SQLite files."""

from concurrent.futures import ThreadPoolExecutor
import sqlite3
from threading import Barrier

import pytest

from core.history_storage import PowerHistoryStorage
from core.storage import APPLICATION_ID, DATABASE_VERSION, SQLiteStorage, StorageSchemaError


def repository(tmp_path):
    store = SQLiteStorage(tmp_path / 'shared.sqlite')
    store.initialize()
    store.for_module('synthetic_project', 'meter', schema_version=1).put(
        'settings', {'value': 42}, expected_revision=None)
    return store


def objects(store):
    with sqlite3.connect(store.path) as connection:
        return connection.execute('SELECT name,type,sql FROM sqlite_master ORDER BY name').fetchall()


def test_constructor_and_missing_file_do_not_create_or_initialize_a_database(tmp_path):
    store = SQLiteStorage(tmp_path / 'absent.sqlite')
    history = PowerHistoryStorage(store)
    assert not store.path.exists()
    with pytest.raises(sqlite3.OperationalError):
        history.initialize()
    assert not store.path.exists()
    with pytest.raises(ValueError):
        PowerHistoryStorage(store.path)


def test_explicit_extension_reopens_and_preserves_configuration_and_global_version(tmp_path):
    store = repository(tmp_path)
    old = objects(store)
    PowerHistoryStorage(store).initialize()
    installed = objects(store)
    assert set(old).issubset(installed)
    assert len(installed) > len(old)
    reopened = SQLiteStorage(store.path)
    reopened.initialize()
    PowerHistoryStorage(reopened).initialize()
    assert objects(store) == installed
    document = reopened.for_module('synthetic_project', 'meter', schema_version=1).get('settings')
    assert document.revision == 1 and document.data == {'value': 42}
    with sqlite3.connect(store.path) as connection:
        assert connection.execute('PRAGMA application_id').fetchone() == (APPLICATION_ID,)
        assert connection.execute('PRAGMA user_version').fetchone() == (DATABASE_VERSION,)
        assert connection.execute('SELECT * FROM power_history_meta').fetchall() == [(1, 1)]
        assert connection.execute('SELECT count(*) FROM power_history_samples').fetchone() == (0,)
        assert connection.execute('SELECT count(*) FROM power_history_revisions').fetchone() == (0,)


@pytest.mark.parametrize('statement', [
    'CREATE VIEW power_history_meta AS SELECT 1',
    'CREATE VIEW POWER_HISTORY_META AS SELECT 1',
    'CREATE TABLE power_history_samples (wrong TEXT)',
    'CREATE TABLE power_history_revisions (project_id TEXT)',
    'CREATE TABLE power_history_lookup (wrong TEXT)',
])
def test_conflicting_or_partial_objects_are_not_adopted_or_repaired(tmp_path, statement):
    store = repository(tmp_path)
    with sqlite3.connect(store.path) as connection:
        connection.execute(statement)
    before = objects(store)
    with pytest.raises(StorageSchemaError):
        PowerHistoryStorage(store).initialize()
    assert objects(store) == before


@pytest.mark.parametrize('corruption', [
    'UPDATE power_history_meta SET schema_version=2',
    'DELETE FROM power_history_meta',
    'DROP INDEX power_history_lookup',
    'ALTER TABLE power_history_samples ADD COLUMN unexpected TEXT',
    'CREATE TRIGGER extra_history_trigger AFTER INSERT ON power_history_samples BEGIN SELECT 1; END',
    'CREATE TRIGGER extra_meta_trigger AFTER UPDATE ON power_history_meta BEGIN SELECT 1; END',
    'CREATE INDEX extra_history_index ON power_history_samples (source_id)',
])
def test_existing_component_requires_exact_version_and_definitions(tmp_path, corruption):
    store = repository(tmp_path)
    PowerHistoryStorage(store).initialize()
    with sqlite3.connect(store.path) as connection:
        connection.execute(corruption)
    before = objects(store)
    with pytest.raises(StorageSchemaError):
        PowerHistoryStorage(store).initialize()
    assert objects(store) == before


def test_failure_after_all_ddl_rolls_back_every_history_object(tmp_path, monkeypatch):
    store = repository(tmp_path)
    before = objects(store)

    def fail_after_create(connection):
        assert connection.execute('SELECT * FROM power_history_meta').fetchall() == [(1, 1)]
        raise RuntimeError('synthetic final validation failure')

    with monkeypatch.context() as patch:
        patch.setattr(PowerHistoryStorage, '_check_schema', staticmethod(fail_after_create))
        with pytest.raises(RuntimeError, match='synthetic'):
            PowerHistoryStorage(store).initialize()
    assert objects(store) == before
    PowerHistoryStorage(store).initialize()


@pytest.mark.parametrize('setup', [
    '', 'CREATE TABLE foreign_data (value TEXT)', 'PRAGMA application_id=123', 'PRAGMA user_version=99',
])
def test_uninitialized_or_foreign_database_is_preserved(tmp_path, setup):
    store = SQLiteStorage(tmp_path / 'other.sqlite')
    with sqlite3.connect(store.path) as connection:
        connection.execute(setup)
        metadata = (connection.execute('PRAGMA application_id').fetchone(),
                    connection.execute('PRAGMA user_version').fetchone())
    before = objects(store)
    with pytest.raises(StorageSchemaError):
        PowerHistoryStorage(store).initialize()
    assert objects(store) == before
    with sqlite3.connect(store.path) as connection:
        assert (connection.execute('PRAGMA application_id').fetchone(),
                connection.execute('PRAGMA user_version').fetchone()) == metadata


def test_concurrent_initializers_share_one_atomic_extension(tmp_path):
    store = repository(tmp_path)
    barrier = Barrier(2)

    def initialize():
        history = PowerHistoryStorage(SQLiteStorage(store.path))
        barrier.wait(timeout=5)
        history.initialize()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(initialize) for _ in range(2)]
        for future in futures:
            future.result(timeout=10)
    PowerHistoryStorage(store).initialize()


def test_history_reference_cannot_point_at_other_project_revision(tmp_path):
    store = repository(tmp_path)
    PowerHistoryStorage(store).initialize()
    with sqlite3.connect(store.path) as connection:
        connection.execute('PRAGMA foreign_keys=ON')
        connection.execute('INSERT INTO power_history_revisions VALUES (?,?,?)',
                           ('project_a', 'a' * 64, '{}'))
        statement = 'INSERT INTO power_history_samples VALUES (?,?,?,?,?,?,?,?,?,?,?,?)'
        row = ('project_b', 'record_1', 'grid', 'measurement', 'channel', 'source', 'a' * 64,
               '2026-11-30T00:00:00+00:00', None, None, None, '["missing_time"]')
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(statement, row)
        connection.execute(statement, ('project_a', *row[1:]))
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute('DELETE FROM power_history_revisions')


def test_shared_backup_contains_component_and_keeps_config_readable(tmp_path):
    store = repository(tmp_path)
    PowerHistoryStorage(store).initialize()
    with sqlite3.connect(store.path) as connection:
        connection.execute('PRAGMA foreign_keys=ON')
        connection.execute('INSERT INTO power_history_revisions VALUES (?,?,?)',
                           ('synthetic_project', 'a' * 64, '{"synthetic":true}'))
        connection.execute('INSERT INTO power_history_samples VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                           ('synthetic_project', 'sample_1', 'grid', 'measurement', 'channel',
                            'source', 'a' * 64, '2026-11-30T00:00:00+00:00', None, None,
                            None, '["missing_time"]'))
    backup = store.backup(tmp_path / 'synthetic-backup.sqlite')
    copy = SQLiteStorage(backup)
    PowerHistoryStorage(copy).initialize()
    assert objects(store) == objects(copy)
    assert copy.for_module('synthetic_project', 'meter', schema_version=1).get('settings').data == {'value': 42}
    with sqlite3.connect(copy.path) as connection:
        assert connection.execute('SELECT record_id,power_kw,issues FROM power_history_samples').fetchall() == [
            ('sample_1', None, '["missing_time"]')]
