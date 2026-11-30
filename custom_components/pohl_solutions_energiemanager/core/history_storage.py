"""Explicit optional history-schema migration in the shared SQLite file.

No constructor I/O, implicit initialization, sample capture or persistence API.
Synchronous operations belong in an executor when called from Home Assistant.
"""

from .storage import SQLiteStorage, StorageSchemaError

HISTORY_SCHEMA_VERSION = 1
_SCHEMA = (
    ('power_history_meta', 'table',
     'CREATE TABLE power_history_meta ('
     'singleton INTEGER PRIMARY KEY CHECK(singleton=1), '
     'schema_version INTEGER NOT NULL CHECK(schema_version>0))'),
    ('power_history_revisions', 'table',
     'CREATE TABLE power_history_revisions ('
     'project_id TEXT NOT NULL, project_revision TEXT NOT NULL, body TEXT NOT NULL, '
     'PRIMARY KEY(project_id,project_revision))'),
    ('power_history_samples', 'table',
     'CREATE TABLE power_history_samples ('
     'project_id TEXT NOT NULL, record_id TEXT NOT NULL, grid_id TEXT NOT NULL, '
     'measurement_id TEXT NOT NULL, channel_id TEXT NOT NULL, source_id TEXT NOT NULL, '
     'project_revision TEXT NOT NULL, recorded_at TEXT NOT NULL, '
     'measured_at TEXT, received_at TEXT, power_kw REAL, issues TEXT NOT NULL, '
     'PRIMARY KEY(project_id,record_id), '
     'FOREIGN KEY(project_id,project_revision) '
     'REFERENCES power_history_revisions(project_id,project_revision), '
     "CHECK(power_kw IS NULL OR typeof(power_kw) IN ('integer','real')))"),
    ('power_history_lookup', 'index',
     'CREATE INDEX power_history_lookup ON power_history_samples '
     '(project_id,grid_id,channel_id,recorded_at,record_id)'),
)


class PowerHistoryStorage:
    """Own one explicitly installed component of an existing shared database.

    The configuration database version stays unchanged. This extension has its
    own strict version marker; setup/status/import never install it themselves.
    Construction merely keeps the supplied shared connection owner.
    """

    def __init__(self, storage: SQLiteStorage):
        if not isinstance(storage, SQLiteStorage):
            raise ValueError('An explicit shared SQLite storage owner is required')
        self._storage = storage

    @staticmethod
    def _objects(connection):
        names = tuple(name for name, _, _ in _SCHEMA)
        tables = tuple(name for name, kind, _ in _SCHEMA if kind == 'table')
        placeholders = ','.join('?' for _ in names)
        table_placeholders = ','.join('?' for _ in tables)
        return {name: (kind, sql) for name, kind, sql in connection.execute(
            f'SELECT name,type,sql FROM sqlite_master WHERE sql IS NOT NULL AND '
            f'(name COLLATE NOCASE IN ({placeholders}) OR '
            f'tbl_name COLLATE NOCASE IN ({table_placeholders}))', (*names, *tables))}

    @classmethod
    def _check_schema(cls, connection):
        # Compare the owned definitions as well as the version. Never silently
        # adopt an existing table/view/index with a matching name but other SQL,
        # or extra explicit indexes/triggers attached to owned tables. Implicit
        # SQLite constraint indexes have NULL SQL and belong to their table DDL.
        expected = {name: (kind, sql) for name, kind, sql in _SCHEMA}
        if cls._objects(connection) != expected:
            raise StorageSchemaError('Unsupported or incomplete power history schema')
        if connection.execute('SELECT singleton,schema_version FROM power_history_meta').fetchall() != [
                (1, HISTORY_SCHEMA_VERSION)]:
            raise StorageSchemaError('Unsupported power history component version')

    def initialize(self):
        """Atomically install absent tables or verify the exact existing schema.

        The shared owner requires the known application ID/database version and
        opens existing files only. Partial/conflicting schemas are not repaired.
        There is no automatic migration from another history component version.
        """
        with self._storage._transaction() as connection:
            if not self._objects(connection):
                for _, _, statement in _SCHEMA:
                    connection.execute(statement)
                connection.execute('INSERT INTO power_history_meta VALUES (?,?)',
                                   (1, HISTORY_SCHEMA_VERSION))
            self._check_schema(connection)
