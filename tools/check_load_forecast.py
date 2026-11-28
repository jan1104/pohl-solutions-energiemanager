"""Explicit local load backtest; no HA, database, provider or device access."""

import argparse
from datetime import datetime, timedelta, timezone
import importlib
import json
from math import isfinite
from pathlib import Path
import sys
from types import ModuleType
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = '_pohl_offline_load_check'
if PACKAGE not in sys.modules:
    package = ModuleType(PACKAGE)
    package.__path__ = [str(ROOT / 'custom_components/pohl_solutions_energiemanager')]
    sys.modules[PACKAGE] = package
history_adapter = importlib.import_module(f'{PACKAGE}.load_history')
forecasting = importlib.import_module(f'{PACKAGE}.forecasting')
MAX_BYTES = 8 * 1024 * 1024


def decode_history(body):
    """Bounded, unambiguous JSON envelope, independent of file/network APIs."""
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate JSON key')
            key.encode('utf-8')
            result[key] = value
        return result

    def number(value):
        result = float(value)
        if not isfinite(result):
            raise ValueError('Invalid JSON number')
        return result

    try:
        if not isinstance(body, bytes) or len(body) > MAX_BYTES:
            raise ValueError('Invalid history body')
        data = json.loads(body.decode('utf-8-sig'), object_pairs_hook=unique,
                          parse_float=number, parse_constant=number)
        if not isinstance(data, dict) or set(data) != {
                'schema_version', 'source_id', 'unit', 'aggregation', 'rows'}:
            raise ValueError('Invalid history envelope')
        if type(data['schema_version']) is not int or data['schema_version'] != 1:
            raise ValueError('Unsupported history format')
        for key in ('source_id', 'unit', 'aggregation'):
            if not isinstance(data[key], str):
                raise ValueError('History metadata requires text')
            data[key].encode('utf-8')
        return history_adapter.normalize_load_history(
            data['rows'], unit=data['unit'], aggregation=data['aggregation'],
            source_id=data['source_id'])
    except (ValueError, UnicodeError, RecursionError, OverflowError, TypeError):
        raise ValueError('Lastdatei benötigt eindeutiges UTF-8-JSON im dokumentierten Format 1.') from None


def check_history(history, *, start, count, local_zone, lookback_days=56,
                  min_sample_days=3, half_life_days=21.0):
    """Compare a bounded continuous UTC target cohort with complete actuals."""
    if type(count) is not int or not 1 <= count <= 384:
        raise ValueError('Zwischen 1 und 384 Zielintervalle angeben.')
    forecasting._aware(start)
    start = start.astimezone(timezone.utc)
    targets = [start + timedelta(minutes=15 * i) for i in range(count)]
    result = forecasting.compare_load_forecast(
        list(history.observations), targets, local_zone=local_zone,
        lookback_days=lookback_days, min_sample_days=min_sample_days,
        half_life_days=half_life_days)
    actuals = {row.start: row.load_kw for row in history.observations}
    return {
        'kind': 'offline_load_backtest', 'source_id': history.source_id,
        'local_zone': str(local_zone), 'intervals': result.model.intervals,
        'settings': {'lookback_days': lookback_days, 'min_sample_days': min_sample_days,
                     'half_life_days': half_life_days},
        'model': {'mae_kw': result.model.mae_kw, 'bias_kw': result.model.bias_kw},
        'baseline': {'method': 'Persistenz 168 Stunden UTC',
                     'mae_kw': result.baseline.mae_kw, 'bias_kw': result.baseline.bias_kw},
        'mae_improvement_kw': result.mae_improvement_kw,
        'targets': [{'start': predicted.start.isoformat(), 'actual_kw': actuals[predicted.start],
                     'p10_kw': predicted.p10_kw, 'p50_kw': predicted.p50_kw,
                     'p90_kw': predicted.p90_kw, 'sample_days': predicted.sample_days,
                     'method': predicted.method, 'baseline_kw': baseline.p50_kw}
                    for predicted, baseline in zip(result.model.predictions,
                                                   result.baseline.predictions, strict=True)],
        'limitations': [
            'Nur ausgewählte gelieferte Historie; kein allgemeiner Nachweis der Prognosegüte.',
            'Intervallmittel und Quellenkennung sind Angaben des Datenlieferanten.',
            'Bänder beschreiben historische Streuung, keine kalibrierten Wahrscheinlichkeiten.',
        ],
    }


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='Pohl Solutions · lokaler Lastprognose-Rücktest')
    parser.add_argument('input', type=Path, help='Private JSON-Datei mit vollständigen Viertelstundenmitteln')
    parser.add_argument('--start', required=True, help='Erster historischer Zielbeginn als ISO-Zeit mit Offset')
    parser.add_argument('--count', type=int, default=96, help='Anzahl Viertelstunden in UTC (1–384, Standard 96)')
    parser.add_argument('--timezone', required=True, help='Historische Ortszeit, z. B. Europe/Berlin')
    parser.add_argument('--lookback-days', type=int, default=56)
    parser.add_argument('--min-sample-days', type=int, default=3)
    parser.add_argument('--half-life-days', type=float, default=21.0)
    args = parser.parse_args()
    try:
        with args.input.open('rb') as stream:
            history = decode_history(stream.read(MAX_BYTES + 1))
        report = check_history(
            history, start=datetime.fromisoformat(args.start.replace('Z', '+00:00')),
            count=args.count, local_zone=ZoneInfo(args.timezone), lookback_days=args.lookback_days,
            min_sample_days=args.min_sample_days, half_life_days=args.half_life_days)
        output = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    except (OSError, ValueError, KeyError, OverflowError):
        parser.exit(2, 'Rücktest nicht möglich: Datei, Format, Zeitzone, Zielabdeckung und Historie prüfen.\n')
    print(output)


if __name__ == '__main__':
    main()
