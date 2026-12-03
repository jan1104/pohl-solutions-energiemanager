"""Explicit optional history-schema migration in the shared SQLite file.

No constructor I/O, implicit initialization or automatic sample capture.
Synchronous operations belong in an executor when called from Home Assistant.
"""

from hashlib import sha256
from datetime import datetime, timedelta
import json
import re

from .history import PowerHistorySample, _identity, _utc, prepare_power_history_batch
from .project_v2 import validate_project_document
from .storage import SQLiteStorage, StorageConflict, StorageSchemaError, _decode, _encode, _identifier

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

_SAMPLE_COLUMNS = ('project_id,record_id,grid_id,measurement_id,channel_id,source_id,'
                   'project_revision,recorded_at,measured_at,received_at,power_kw,issues')


def _archived_project(body, project_id, project_revision):
    try:
        snapshot = validate_project_document(_decode(body))
        if (snapshot['id'] != project_id or _encode(snapshot) != body
                or sha256(body.encode('utf-8')).hexdigest() != project_revision):
            raise ValueError('Archive key does not match content')
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        raise ValueError('Archived project revision contains invalid content') from None
    return snapshot


def _archive_key(project_id, project_revision):
    _identifier(project_id)
    if not isinstance(project_revision, str) or not re.fullmatch(r'[0-9a-f]{64}', project_revision):
        raise ValueError('An explicit project content revision is required')


def _sample_row(sample):
    def stamp(value):
        return value.isoformat(timespec='microseconds') if value is not None else None
    return (sample.project_id, sample.record_id, sample.grid_id, sample.measurement_id,
            sample.channel_id, sample.source_id, sample.project_revision,
            stamp(sample.recorded_at), stamp(sample.measured_at), stamp(sample.received_at),
            sample.power_kw, json.dumps(sample.issues, ensure_ascii=False, separators=(',', ':')))


def _prepare_history_append(project_id, project_revision, records):
    _archive_key(project_id, project_revision)
    samples = prepare_power_history_batch(records)
    if any(s.project_id != project_id or s.project_revision != project_revision for s in samples):
        raise ValueError('History batch must match its explicit project and revision')
    return samples


def _prepare_history_prune(project_id, grid_id, channel_id, *, before, limit):
    for value in (project_id, grid_id, channel_id):
        _identity(value)
    before = _utc(before)
    if type(limit) is not int or not 1 <= limit <= 256:
        raise ValueError('History prune limit must be between 1 and 256')
    return before


def _prepare_history_query(project_id, grid_id, channel_id, *, start, end, limit, after):
    for value in (project_id, grid_id, channel_id):
        _identity(value)
    start, end = _utc(start), _utc(end)
    if not timedelta(0) < end - start <= timedelta(days=31):
        raise ValueError('History range must be positive and at most 31 elapsed days')
    if type(limit) is not int or not 1 <= limit <= 256:
        raise ValueError('History page limit must be between 1 and 256')
    if after is not None:
        if not isinstance(after, tuple) or len(after) != 2:
            raise ValueError('History cursor requires a recording time and record ID')
        cursor_time = _utc(after[0])
        _identity(after[1])
        if not start <= cursor_time < end:
            raise ValueError('History cursor must be inside the requested range')
        after = (cursor_time, after[1])
    return start, end, after


def _read_sample(row):
    try:
        issues = row[11]
        if not isinstance(issues, str) or len(issues.encode('utf-8')) > 64 * 1024:
            raise ValueError('Invalid history issues')
        sample = PowerHistorySample(
            row[1], row[0], *row[2:7], *(datetime.fromisoformat(value) if value is not None else None
                         for value in row[7:10]), row[10], json.loads(issues))
        if _sample_row(sample) != row:
            raise ValueError('Noncanonical history record')
    except (ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
        raise ValueError('Stored power history record contains invalid content') from None
    return sample


def _mapping_index(project):
    channels = {c['id']: c for c in project['channels']}
    nodes = {n['id']: n for n in project['nodes']}
    return {m['id']: (m['channel_id'], nodes[m['node_id']]['grid_id'],
                      channels[m['channel_id']]['source']['kind'] != 'unconfigured')
            for m in project['measurements']}


def _check_mapping(sample, mappings):
    mapping = mappings.get(sample.measurement_id)
    if mapping is None or mapping[:2] != (sample.channel_id, sample.grid_id):
        raise ValueError('History sample does not match its archived measurement mapping')
    if not sample.issues and not mapping[2]:
        raise ValueError('Valid history samples require a configured source')


def _check_archived_samples(connection, project_id, samples):
    by_revision = {}
    for sample in samples:
        by_revision.setdefault(sample.project_revision, []).append(sample)
    for revision, group in by_revision.items():
        archived = connection.execute(
            'SELECT body FROM power_history_revisions WHERE project_id=? AND project_revision=?',
            (project_id, revision)).fetchone()
        if archived is None:
            raise ValueError('History sample references a missing archived configuration')
        project = _archived_project(archived[0], project_id, revision)
        mappings = _mapping_index(project)
        for sample in group:
            _check_mapping(sample, mappings)
        # Do not retain complete project trees across revisions.
        del project, mappings, archived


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

    def archive_project(self, project) -> str:
        """Explicitly retain a validated immutable mapping, returning its SHA.

        Preparation is detached before database work. This neither changes the
        active project nor proves that a submitted sample belongs to it.
        """
        snapshot = validate_project_document(project)
        body = _encode(snapshot)
        revision = sha256(body.encode('utf-8')).hexdigest()
        key = (snapshot['id'], revision)
        with self._storage._transaction() as connection:
            self._check_schema(connection)
            old = connection.execute(
                'SELECT body FROM power_history_revisions WHERE project_id=? AND project_revision=?',
                key).fetchone()
            if old is None:
                connection.execute('INSERT INTO power_history_revisions VALUES (?,?,?)', (*key, body))
            elif old[0] != body:
                raise StorageConflict('Archived project revision has conflicting content')
        return revision

    def get_project(self, project_id, project_revision):
        """Read one explicit archive key with strict content/revision verification.

        A missing key is None. Corrupt content is an error, never a replacement
        with the currently active project or a partially decoded configuration.
        """
        _archive_key(project_id, project_revision)
        with self._storage._connection() as connection:
            connection.execute('BEGIN')
            self._storage._check_database(connection)
            self._check_schema(connection)
            row = connection.execute(
                'SELECT body FROM power_history_revisions WHERE project_id=? AND project_revision=?',
                (project_id, project_revision)).fetchone()
        if row is None:
            return None
        return _archived_project(row[0], project_id, project_revision)

    def append_samples(self, project_id, project_revision, records) -> int:
        """Atomically append one explicitly scoped batch, returning new row count.

        Exact repeats are idempotent. Conflicting identities abort the entire
        batch, never update old data. Mapping is checked against one archived
        revision; source identity and delivered quality remain caller assertions.
        """
        samples = _prepare_history_append(project_id, project_revision, records)
        rows = tuple(_sample_row(sample) for sample in samples)
        inserted = 0
        with self._storage._transaction() as connection:
            self._check_schema(connection)
            archived = connection.execute(
                'SELECT body FROM power_history_revisions WHERE project_id=? AND project_revision=?',
                (project_id, project_revision)).fetchone()
            if archived is None:
                raise ValueError('Referenced project revision must be archived before samples')
            project = _archived_project(archived[0], project_id, project_revision)
            mappings = _mapping_index(project)
            for sample, row in zip(samples, rows, strict=True):
                _check_mapping(sample, mappings)
                old = connection.execute(
                    f'SELECT {_SAMPLE_COLUMNS} FROM power_history_samples WHERE project_id=? AND record_id=?',
                    (project_id, sample.record_id)).fetchone()
                if old is None:
                    connection.execute(f'INSERT INTO power_history_samples ({_SAMPLE_COLUMNS}) '
                                       'VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', row)
                    inserted += 1
                elif old != row:
                    raise StorageConflict('Power history record identity has conflicting content')
        return inserted

    def read_samples(self, project_id, grid_id, channel_id, *, start, end, limit=256, after=None):
        """Read one bounded snapshot page by recording time, without gap filling.

        Range is [start,end), at most 31 elapsed days. Ordering/cursor use
        (recorded_at,record_id). Pages are independent snapshots; concurrent
        earlier inserts require a new scan, not an assumed frozen total history.
        """
        start, end, after = _prepare_history_query(
            project_id, grid_id, channel_id, start=start, end=end, limit=limit, after=after)
        parameters = [project_id, grid_id, channel_id, start.isoformat(timespec='microseconds'),
                      end.isoformat(timespec='microseconds')]
        cursor_sql = ''
        if after is not None:
            stamp = after[0].isoformat(timespec='microseconds')
            cursor_sql = ' AND (recorded_at>? OR (recorded_at=? AND record_id>?))'
            parameters.extend((stamp, stamp, after[1]))
        with self._storage._connection() as connection:
            connection.execute('BEGIN')
            self._storage._check_database(connection)
            self._check_schema(connection)
            rows = connection.execute(
                f'SELECT {_SAMPLE_COLUMNS} FROM power_history_samples '
                'WHERE project_id=? AND grid_id=? AND channel_id=? AND recorded_at>=? AND recorded_at<?'
                + cursor_sql + ' ORDER BY recorded_at,record_id LIMIT ?', (*parameters, limit)).fetchall()
            samples = tuple(_read_sample(row) for row in rows)
            _check_archived_samples(connection, project_id, samples)
        return samples

    def prune_samples(self, project_id, grid_id, channel_id, *, before, limit=256) -> int:
        """Explicitly remove a bounded oldest batch before a recording cutoff.

        No clock, default retention period, timer, archive cleanup or VACUUM is
        inferred. Only canonical points with verified archive mappings qualify;
        any error aborts the whole transaction. This API is not a module port.
        """
        before = _prepare_history_prune(project_id, grid_id, channel_id, before=before, limit=limit)
        with self._storage._transaction() as connection:
            self._check_schema(connection)
            rows = connection.execute(
                f'SELECT {_SAMPLE_COLUMNS} FROM power_history_samples '
                'WHERE project_id=? AND grid_id=? AND channel_id=? AND recorded_at<? '
                'ORDER BY recorded_at,record_id LIMIT ?',
                (project_id, grid_id, channel_id, before.isoformat(timespec='microseconds'), limit)).fetchall()
            samples = tuple(_read_sample(row) for row in rows)
            _check_archived_samples(connection, project_id, samples)
            removed = 0
            for sample in samples:
                removed += connection.execute(
                    'DELETE FROM power_history_samples WHERE project_id=? AND record_id=?',
                    (project_id, sample.record_id)).rowcount
        return removed
