"""Delivered MQTT history preparation only; synthetic inputs and temp SQLite."""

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

NOW = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
MAX_AGE = timedelta(seconds=30)


@pytest.fixture(scope='module')
def modules():
    package = ModuleType('_pohl_mqtt_history_test')
    package.__path__ = [str(Path(__file__).resolve().parents[1] /
                            'custom_components/pohl_solutions_energiemanager')]
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(sys.modules, package.__name__, package)
        yield SimpleNamespace(
            adapter=import_module(f'{package.__name__}.adapters.mqtt_measurement'),
            history=import_module(f'{package.__name__}.core.history_storage'),
            storage=import_module(f'{package.__name__}.core.storage'),
            schema=import_module(f'{package.__name__}.core.project_v2'))


def project(modules, version=2, *, gateway=False, unit='W'):
    data = json.loads((Path(__file__).resolve().parents[1] / 'examples/simple-project.json').read_text('utf-8'))
    data['channels'][0].update(unit=unit, source={
        'kind': 'mqtt', 'topic': 'synthetic/meter/power', 'json_path': 'power'})
    data['connections'][0]['kind'] = 'mqtt'
    if gateway:
        data['devices'][0]['via_device_id'] = 'logger'
        data['devices'].append({'id': 'logger', 'name': 'Synthetischer Logger', 'kind': 'gateway',
            'area_id': 'area_main', 'node_id': 'storage', 'connection_id': 'connection_main'})
    else:
        data['devices'][0]['connection_id'] = 'connection_main'
    return modules.schema.migrate_project_v1_to_v2(data) if version == 2 else data


def capture(modules, data=None, **changes):
    return modules.adapter.prepare_connected_mqtt_power_history_sample(
        data if data is not None else project(modules), 'grid_primary', **{
            'record_id': 'sample_1', 'connection_id': 'connection_main',
            'topic': 'synthetic/meter/power', 'payload': b'{"power":2500}',
            'source_id': 'synthetic:mqtt-grid', 'received_at': NOW, 'recorded_at': NOW,
            'max_age': MAX_AGE, 'polarity': -1, 'retained': False,
            'measured_at': NOW - timedelta(seconds=2), **changes})


def fingerprint(data):
    return sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


@pytest.mark.parametrize('version', [1, 2])
@pytest.mark.parametrize('gateway', [False, True])
@pytest.mark.parametrize('retained', [False, True])
def test_route_retained_and_normed_sample_without_io(modules, monkeypatch, version, gateway, retained):
    data = project(modules, version, gateway=gateway)
    before = deepcopy(data)
    binder = Mock(wraps=modules.adapter.bind_connected_mqtt_power_message)
    forbidden = Mock(side_effect=AssertionError('Pure preparation performed I/O'))
    monkeypatch.setattr(modules.adapter, 'bind_connected_mqtt_power_message', binder)
    monkeypatch.setattr('socket.socket', forbidden)
    monkeypatch.setattr('sqlite3.connect', forbidden)
    result = capture(modules, data, retained=retained)
    assert result.route.connection_id == 'connection_main' and result.retained is retained
    point = result.sample
    assert point.power_kw == -2.5 and point.issues == ()
    assert point.project_id == data['id'] and point.grid_id == 'grid_main'
    assert point.measurement_id == 'grid_primary' and point.channel_id == 'power_grid'
    assert point.source_id == 'synthetic:mqtt-grid' and point.project_revision == fingerprint(data)
    assert point.measured_at == NOW - timedelta(seconds=2) and point.received_at == NOW
    binder.assert_called_once()
    forbidden.assert_not_called()
    assert data == before


@pytest.mark.parametrize('unit,payload,polarity,expected', [
    ('W', '{"power":0}', -1, 0), ('W', '{"power":-2500}', 1, -2.5),
    ('W', '{"power":-2500}', -1, 2.5), ('kW', '{"power":2.5}', -1, -2.5),
    ('kW', '{"power":-2.5}', 1, -2.5),
])
def test_w_kw_zero_and_polarity_are_applied_once(modules, unit, payload, polarity, expected):
    result = capture(modules, project(modules, unit=unit), payload=payload, polarity=polarity)
    assert result.sample.power_kw == expected and result.sample.issues == ()


@pytest.mark.parametrize('retained', [False, True])
@pytest.mark.parametrize('measured,received,issue', [
    (None, NOW, 'missing_time'),
    (NOW - timedelta(seconds=31), NOW, 'stale'),
    (NOW + timedelta(seconds=1), NOW, 'invalid_time_order'),
    (NOW, NOW + timedelta(seconds=1), 'invalid_time_order'),
    (NOW, NOW - timedelta(seconds=1), 'invalid_time_order'),
    (NOW, None, 'missing_time'),
])
def test_retention_does_not_invent_freshness_or_replace_original_times(modules, retained, measured, received, issue):
    result = capture(modules, retained=retained, measured_at=measured, received_at=received)
    assert result.retained is retained and result.sample.power_kw is None
    assert f'synthetic:mqtt-grid: {issue}' in result.sample.issues
    assert result.sample.measured_at == measured and result.sample.received_at == received
    assert result.sample.recorded_at == NOW


@pytest.mark.parametrize('connection_id', ['other_broker', None, ' connection_main'])
def test_wrong_connection_fails_before_payload_processing(modules, monkeypatch, connection_id):
    parser = Mock(side_effect=AssertionError('Wrong-connection payload was parsed'))
    monkeypatch.setattr(modules.adapter, '_parse_payload', parser)
    with pytest.raises(ValueError, match='Message connection does not match'):
        capture(modules, connection_id=connection_id, payload=b'{broken')
    parser.assert_not_called()


@pytest.mark.parametrize('options', [
    {'topic': 'other/topic'}, {'topic': None}, {'retained': 1},
    {'payload': b'\xff'}, {'payload': '{broken'},
    {'payload': '{"power":1,"power":2}'}, {'payload': '{"power":NaN}'},
    {'payload': '{"power":true}'}, {'payload': '{"wrong":2500}'},
])
def test_topic_and_payload_failures_keep_existing_binder_contract(modules, options):
    data = project(modules)
    arguments = {'connection_id': 'connection_main', 'topic': 'synthetic/meter/power',
        'payload': b'{"power":2500}', 'source_id': 'synthetic:mqtt-grid', 'received_at': NOW,
        'now': NOW, 'max_age': MAX_AGE, 'polarity': -1, 'retained': False,
        'measured_at': NOW - timedelta(seconds=2), **options}
    with pytest.raises(ValueError) as original:
        modules.adapter.bind_connected_mqtt_power_message(data, 'grid_primary', **arguments)
    with pytest.raises(ValueError) as prepared:
        capture(modules, data, **options)
    assert str(prepared.value) == str(original.value)


@pytest.mark.parametrize('version', [1, 2])
@pytest.mark.parametrize('retained', [False, True])
def test_only_sample_is_archived_and_replay_is_idempotent(modules, tmp_path, version, retained):
    data = project(modules, version)
    result = capture(modules, data, retained=retained)
    store = modules.storage.SQLiteStorage(tmp_path / 'synthetic.sqlite')
    store.initialize()
    history = modules.history.PowerHistoryStorage(store)
    history.initialize()
    revision = history.archive_project(data)
    point = result.sample
    assert point.project_revision == revision == fingerprint(data)
    assert history.append_samples(point.project_id, revision, [point]) == 1
    assert history.append_samples(point.project_id, revision, [point]) == 0
    assert history.read_samples(point.project_id, point.grid_id, point.channel_id,
        start=NOW, end=NOW + timedelta(seconds=1)) == (point,)
    assert not hasattr(point, 'retained') and not hasattr(point, 'route')


def test_wrapper_route_and_sample_are_frozen_detached_values(modules):
    data = project(modules, gateway=True)
    revision = fingerprint(data)
    result = capture(modules, data, retained=True)
    data['devices'][-1]['connection_id'] = 'later_edit'
    data['channels'][0]['source']['topic'] = 'later/topic'
    assert result.route.connection_id == 'connection_main' and result.sample.project_revision == revision
    for obj, attr, value in ((result, 'retained', False), (result, 'sample', None),
                             (result.route, 'connection_id', 'other'), (result.sample, 'power_kw', 0)):
        with pytest.raises(FrozenInstanceError):
            setattr(obj, attr, value)


def test_dst_known_times_normalize_to_utc_without_changing_retained_metadata(modules):
    first = datetime.fromisoformat('2026-10-25T02:00:00+02:00')
    second = datetime.fromisoformat('2026-10-25T02:00:00+01:00')
    results = [capture(modules, record_id=f'fold_{i}', measured_at=stamp, received_at=stamp,
        recorded_at=stamp, retained=True) for i, stamp in enumerate((first, second))]
    assert results[1].sample.measured_at - results[0].sample.measured_at == timedelta(hours=1)
    for result in results:
        assert result.retained is True and result.sample.power_kw == -2.5
        assert all(stamp.tzinfo is timezone.utc for stamp in (
            result.sample.measured_at, result.sample.received_at, result.sample.recorded_at))
