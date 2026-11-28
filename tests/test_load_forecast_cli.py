"""Local file-to-report path with synthetic history, never HA or devices."""

from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'tools/check_load_forecast.py'


@pytest.fixture(scope='module')
def tool():
    spec = importlib.util.spec_from_file_location('_offline_load_tool_test', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def payload():
    return {'schema_version': 1, 'source_id': 'synthetic-means', 'unit': 'W',
            'aggregation': 'mean', 'rows': [
                {'start': f'2026-11-{day:02d}T00:{minute:02d}:00Z', 'duration_minutes': 15,
                 'value': 4000 if day == 22 else 1000}
                for day in (1, 8, 15, 22) for minute in (0, 15, 30, 45)]}


def encoded(data):
    return json.dumps(data).encode('utf-8')


def test_report_compares_identical_cohort_without_future_measurement_leakage(tool):
    history = tool.decode_history(b'\xef\xbb\xbf' + encoded(payload()))
    report = tool.check_history(history, start=datetime(2026, 11, 22, tzinfo=timezone.utc),
                                count=4, local_zone=timezone.utc)
    assert report['source_id'] == 'synthetic-means'
    assert report['intervals'] == len(report['targets']) == 4
    assert report['model'] == {'mae_kw': 3, 'bias_kw': -3}
    assert report['baseline']['mae_kw'] == 3 and report['mae_improvement_kw'] == 0
    assert all(row['actual_kw'] == 4 and row['p50_kw'] == row['baseline_kw'] == 1
               for row in report['targets'])
    assert report['targets'][0]['start'] == '2026-11-22T00:00:00+00:00'
    assert len(report['limitations']) == 3


@pytest.mark.parametrize('change', [
    {'schema_version': True}, {'schema_version': 2}, {'extra': 'not accepted'},
    {'unit': 'Wh'}, {'aggregation': 'instant'}, {'rows': []}, {'source_id': '\ud800'},
])
def test_invalid_envelopes_fail_without_returning_partial_history(tool, change):
    with pytest.raises(ValueError, match='Format 1'):
        tool.decode_history(encoded({**payload(), **change}))


@pytest.mark.parametrize('body', [b'{"schema_version":1,"schema_version":1}',
                                  b'{"rows":[{"value":1,"value":2}]}',
                                  b'{"value":NaN}', b'{"value":1e999}', b'\xff'])
def test_ambiguous_or_nonfinite_json_is_rejected(tool, body):
    with pytest.raises(ValueError, match='Format 1'):
        tool.decode_history(body)


def test_size_bound_and_missing_actuals_do_not_make_partial_reports(tool, monkeypatch):
    body = encoded(payload())
    with monkeypatch.context() as patch:
        patch.setattr(tool, 'MAX_BYTES', len(body) - 1)
        with pytest.raises(ValueError):
            tool.decode_history(body)
    data = payload()
    data['rows'].pop()
    with pytest.raises(ValueError, match='Lastmessung'):
        tool.check_history(tool.decode_history(encoded(data)),
                           start=datetime(2026, 11, 22, tzinfo=timezone.utc),
                           count=4, local_zone=timezone.utc)


def test_missing_baseline_is_not_silently_excluded(tool):
    data = payload()
    data['rows'] = [row for row in data['rows'] if row['start'] != '2026-11-15T00:00:00Z']
    with pytest.raises(ValueError, match='168'):
        tool.check_history(tool.decode_history(encoded(data)),
                           start=datetime(2026, 11, 22, tzinfo=timezone.utc),
                           count=4, local_zone=timezone.utc, min_sample_days=2)


def test_repeated_autumn_clock_hours_keep_distinct_utc_targets(tool):
    data = payload()
    data['rows'] = [
        {'start': (datetime(2026, 10, day, tzinfo=timezone.utc)
                   + timedelta(minutes=15 * i)).isoformat(), 'duration_minutes': 15, 'value': 1000}
        for day in (4, 11, 18, 25) for i in range(12)]
    report = tool.check_history(tool.decode_history(encoded(data)),
                                start=datetime.fromisoformat('2026-10-25T02:45:00+02:00'),
                                count=4, local_zone=ZoneInfo('Europe/Berlin'))
    assert [row['start'] for row in report['targets']] == [
        f'2026-10-25T{hour}:00+00:00' for hour in ('00:45', '01:00', '01:15', '01:30')]
    assert report['model']['mae_kw'] == report['baseline']['mae_kw'] == 0


@pytest.mark.parametrize('count', [0, 385, True])
def test_target_count_is_bounded(tool, count):
    with pytest.raises(ValueError, match='384'):
        tool.check_history(tool.decode_history(encoded(payload())),
                           start=datetime(2026, 11, 22, tzinfo=timezone.utc),
                           count=count, local_zone=timezone.utc)


def run_cli(path, *args):
    return subprocess.run([sys.executable, str(SCRIPT), str(path), '--start',
                           '2026-11-22T00:00:00Z', '--count', '4', '--timezone', 'UTC', *args],
                          capture_output=True, text=True, encoding='utf-8', timeout=30)


def test_actual_cli_reads_only_explicit_file_and_outputs_json(tmp_path):
    path = tmp_path / 'private-synthetic-history.json'
    original = encoded(payload())
    path.write_bytes(original)
    result = run_cli(path)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report['kind'] == 'offline_load_backtest' and report['model']['mae_kw'] == 3
    assert result.stderr == '' and path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


def test_cli_error_is_sanitized_and_has_no_partial_json(tmp_path):
    path = tmp_path / 'private-synthetic-history.json'
    path.write_bytes(b'{"private-payload-marker":NaN}')
    result = run_cli(path)
    assert result.returncode == 2 and result.stdout == ''
    assert 'private-payload-marker' not in result.stderr
    assert 'Traceback' not in result.stderr and 'Rücktest nicht möglich' in result.stderr


@pytest.mark.parametrize('extra', [('--timezone', 'not/a/real/zone'),
                                    ('--start', '2026-11-22T00:00:00'),
                                    ('--half-life-days', 'nan')])
def test_cli_rejects_invalid_clock_or_forecast_settings(tmp_path, extra):
    path = tmp_path / 'private-synthetic-history.json'
    path.write_bytes(encoded(payload()))
    result = run_cli(path, *extra)
    assert result.returncode == 2 and result.stdout == '' and 'Traceback' not in result.stderr
