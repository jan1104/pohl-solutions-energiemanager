"""Supplied HA state history preparation, without HA runtime or live I/O."""

import builtins
from copy import deepcopy
from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest

NOW = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
MAX_AGE = timedelta(seconds=30)


@pytest.fixture(scope='module')
def modules():
    package = ModuleType('_pohl_ha_history_test')
    package.__path__ = [str(Path(__file__).resolve().parents[1] /
                            'custom_components/pohl_solutions_energiemanager')]
    original_import = builtins.__import__

    def no_ha(name, *args, **kwargs):
        if name == 'homeassistant' or name.startswith('homeassistant.'):
            raise AssertionError('Pure preparation imported Home Assistant')
        return original_import(name, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(sys.modules, package.__name__, package)
        with pytest.MonkeyPatch.context() as imports:
            imports.setattr(builtins, '__import__', no_ha)
            adapter = import_module(f'{package.__name__}.adapters.ha_measurement')
            history = import_module(f'{package.__name__}.core.history_storage')
            storage = import_module(f'{package.__name__}.core.storage')
            schema = import_module(f'{package.__name__}.core.project_v2')
        yield SimpleNamespace(adapter=adapter, history=history, storage=storage, schema=schema)


def project(modules, version=2, unit='W'):
    data = json.loads((Path(__file__).resolve().parents[1] / 'examples/simple-project.json').read_text('utf-8'))
    data['channels'][0].update(unit=unit, source={
        'kind': 'ha', 'entity_id': 'sensor.synthetic_power'})
    return modules.schema.migrate_project_v1_to_v2(data) if version == 2 else data


def capture(modules, data=None, **changes):
    return modules.adapter.prepare_ha_power_history_sample(
        data if data is not None else project(modules), 'grid_primary', **{
            'record_id': 'sample_1', 'entity_id': 'sensor.synthetic_power',
            'state': '2500', 'unit': 'W', 'source_id': 'synthetic:ha-grid',
            'received_at': NOW, 'recorded_at': NOW, 'max_age': MAX_AGE,
            'polarity': -1, 'measured_at': NOW - timedelta(seconds=2), **changes})


def fingerprint(data):
    return sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


@pytest.mark.parametrize('unit,state,polarity,expected', [
    ('W', '2500', -1, -2.5), ('W', '-2500', -1, 2.5), ('W', '0', -1, 0),
    ('kW', '-2.5', 1, -2.5), ('kW', '2.5', -1, -2.5),
])
def test_units_and_polarity_once_with_one_binder_and_no_io(modules, monkeypatch, unit, state, polarity, expected):
    data = project(modules, unit=unit)
    original = deepcopy(data)
    binder = Mock(wraps=modules.adapter.bind_ha_power_state)
    forbidden = Mock(side_effect=AssertionError('Pure capture performed I/O'))
    monkeypatch.setattr(modules.adapter, 'bind_ha_power_state', binder)
    monkeypatch.setattr('socket.socket', forbidden)
    monkeypatch.setattr('sqlite3.connect', forbidden)
    result = capture(modules, data, unit=unit, state=state, polarity=polarity)
    assert result.power_kw == expected and result.issues == ()
    assert result.project_id == data['id'] and result.grid_id == 'grid_main'
    assert result.channel_id == 'power_grid' and result.measurement_id == 'grid_primary'
    assert result.source_id == 'synthetic:ha-grid'
    assert result.project_revision == fingerprint(original)
    binder.assert_called_once()
    forbidden.assert_not_called()
    assert data == original


@pytest.mark.parametrize('options', [
    {'entity_id': 'sensor.other'}, {'entity_id': None}, {'unit': 'kW'},
    {'unit': 'Wh'}, {'unit': {}}, {'source_id': ''}, {'source_id': 'x' * 129},
    {'record_id': '../other'}, {'recorded_at': None},
    {'recorded_at': NOW.replace(tzinfo=None)},
])
def test_identity_unit_source_and_record_metadata_fail(modules, options):
    with pytest.raises(ValueError):
        capture(modules, **options)


def test_entity_and_unit_fail_before_history_handoff(modules, monkeypatch):
    handoff = Mock(side_effect=AssertionError('Invalid metadata reached history handoff'))
    monkeypatch.setattr(modules.adapter, '_sample_from_bound', handoff)
    for options in ({'entity_id': 'sensor.other'}, {'unit': 'kW'}):
        with pytest.raises(ValueError):
            capture(modules, **options)
    handoff.assert_not_called()


def test_wrong_source_and_unsupported_ha_scale_are_rejected(modules, monkeypatch):
    handoff = Mock(side_effect=AssertionError('Invalid source reached history handoff'))
    monkeypatch.setattr(modules.adapter, '_sample_from_bound', handoff)
    data = project(modules)
    data['channels'][0]['source'] = {'kind': 'mqtt', 'topic': 'synthetic/power'}
    with pytest.raises(ValueError, match='explicit HA source'):
        capture(modules, data)
    data = project(modules)
    data['channels'][0]['source']['scale'] = 0.1
    with pytest.raises(ValueError):
        capture(modules, data)
    handoff.assert_not_called()


@pytest.mark.parametrize('state', ['unknown', 'unavailable', 'bad text', '', 'NaN', '1e400', None, True])
def test_rejected_state_has_same_failure_contract_as_existing_binder(modules, state):
    with pytest.raises(ValueError, match='HA power state must be bounded finite numeric text'):
        capture(modules, state=state)


@pytest.mark.parametrize('measured,received,issue', [
    (None, NOW, 'missing_time'),
    (NOW - timedelta(seconds=31), NOW, 'stale'),
    (NOW + timedelta(seconds=1), NOW, 'invalid_time_order'),
    (NOW, NOW + timedelta(seconds=1), 'invalid_time_order'),
    (NOW, None, 'missing_time'),
    (NOW, NOW - timedelta(seconds=1), 'invalid_time_order'),
])
def test_invalid_quality_preserves_known_times_and_never_uses_receipt_as_measurement(modules, measured, received, issue):
    point = capture(modules, measured_at=measured, received_at=received)
    assert point.power_kw is None
    assert f'synthetic:ha-grid: {issue}' in point.issues
    assert point.measured_at == measured and point.received_at == received
    assert point.recorded_at == NOW


@pytest.mark.parametrize('version', [1, 2])
def test_hash_and_scope_match_explicit_archive_append_and_replay(modules, tmp_path, version):
    data = project(modules, version=version)
    data['name'] = 'Synthetische Wärme · ohne Laufzeit'
    point = capture(modules, data)
    store = modules.storage.SQLiteStorage(tmp_path / 'synthetic.sqlite')
    store.initialize()
    history = modules.history.PowerHistoryStorage(store)
    history.initialize()
    revision = history.archive_project(data)
    assert revision == point.project_revision == fingerprint(data)
    assert history.append_samples(point.project_id, revision, [point]) == 1
    assert history.append_samples(point.project_id, revision, [point]) == 0
    assert history.read_samples(point.project_id, point.grid_id, point.channel_id,
        start=NOW, end=NOW + timedelta(seconds=1)) == (point,)


def test_dst_fold_and_non_utc_receipt_are_normalized_without_inventing_times(modules):
    stamps = [datetime.fromisoformat(value) for value in (
        '2026-10-25T02:00:00+02:00', '2026-10-25T02:00:00+01:00')]
    points = [capture(modules, record_id=f'fold_{i}', measured_at=stamp,
        received_at=stamp + timedelta(seconds=1), recorded_at=stamp + timedelta(seconds=2))
        for i, stamp in enumerate(stamps)]
    assert points[1].measured_at - points[0].measured_at == timedelta(hours=1)
    for point in points:
        assert point.power_kw == -2.5 and point.issues == ()
        assert point.measured_at < point.received_at < point.recorded_at
        assert all(stamp.tzinfo is timezone.utc for stamp in (
            point.measured_at, point.received_at, point.recorded_at))


def test_later_project_mutation_cannot_change_sample_provenance(modules):
    data = project(modules)
    original = deepcopy(data)
    point = capture(modules, data)
    data['channels'][0]['source']['entity_id'] = 'sensor.later'
    data['measurements'].clear()
    assert point.project_revision == fingerprint(original)
    assert point.measurement_id == 'grid_primary' and point.power_kw == -2.5
    with pytest.raises(FrozenInstanceError):
        point.source_id = 'other'
