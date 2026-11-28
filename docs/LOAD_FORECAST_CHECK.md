# Lastprognose lokal überprüfen

`tools/check_load_forecast.py` ist ein ausdrücklich gestartetes Entwicklerwerkzeug. Es liest eine angegebene lokale JSON-Datei und schreibt einen Rücktestbericht als UTF-8-JSON auf die Standardausgabe. Es verbindet sich weder mit Home Assistant noch mit Geräten, Datenbank oder Internet. Es aktiviert kein Fachmodul und ändert keine Konfiguration. Dies ist noch keine HACS-Bedienfunktion.

Damit lässt sich die vorhandene Lastprognose mit einer einfachen Vergleichsprognose auf denselben historischen Zielintervallen prüfen. Die Vergleichsprognose übernimmt jeweils den gemessenen Mittelwert genau 168 verstrichene Stunden zuvor. Das ist bei Zeitumstellung keine identische lokale Kalenderwochenzeit.

## Eingabedatei

Die Datei enthält vollständige Viertelstunden-Mittelwerte des Hausverbrauchs, keine momentanen Leistungssamples, Zählerstände oder Energiemengen. Einheit ausdrücklich `W` oder `kW`, `aggregation` ausdrücklich `mean`. Quellenkennung und Mittelwertdeklaration sind Angaben des Datenlieferanten; das Werkzeug bestätigt keine elektrische Messabdeckung oder Geräteidentität.

Dieses bewusst lückenhafte Beispiel ist vollständig synthetisch:

```json
{
  "schema_version": 1,
  "source_id": "synthetisches-beispiel",
  "unit": "W",
  "aggregation": "mean",
  "rows": [
    {"start": "2026-11-01T00:00:00Z", "duration_minutes": 15, "value": 1000},
    {"start": "2026-11-08T00:00:00Z", "duration_minutes": 15, "value": 1000},
    {"start": "2026-11-15T00:00:00Z", "duration_minutes": 15, "value": 1000},
    {"start": "2026-11-22T00:00:00Z", "duration_minutes": 15, "value": 2000}
  ]
}
```

Das Dateiformat 1 gehört nur zu diesem Werkzeug, nicht zu den Projektimportformaten. Nur die gezeigten Felder sind erlaubt. Zeitstempel benötigen einen Offset und ein Viertelstundenraster; Zeilen müssen eindeutig und in UTC aufsteigend sein. Werte müssen endlich und nicht negativ sein. Grenzen: 8 MiB UTF-8 einschließlich optionaler BOM und 1–60000 Zeilen. Doppelte JSON-Schlüssel und nicht endliche Zahlen werden abgewiesen. Lücken werden weder interpoliert noch mit Null gefüllt.

Private Originaldaten und Berichte gehören ausschließlich außerhalb von Git, zum Beispiel in den ignorierten Ordner `private/`. Das Werkzeug schreibt selbst keine Ergebnisdatei.

## Aufruf

Vom Repository-Verzeichnis mit der eingerichteten Python-Testumgebung:

```powershell
.\.venv\Scripts\python.exe tools/check_load_forecast.py private/lastmittel.json --start 2026-11-22T00:00:00Z --count 1 --timezone UTC
```

Für reale historische Daten die tatsächliche Ortszeitzone angeben, etwa `Europe/Berlin`. Dafür müssen Zeitzonendaten installiert sein; die Testumgebung enthält `tzdata`. Es gibt keinen Rückfall auf die Betriebssystemzeitzone. `--start` ist der erste **historische** Zielbeginn. `--count` wählt 1–384 aufeinanderfolgende UTC-Viertelstunden, Standard 96. Das sind verstrichene Intervalle: Ein lokaler Kalendertag bei Zeitumstellung kann 92 oder 100 Intervalle haben. Der Bericht verwendet eindeutige UTC-Zeitstempel.

Optionale Prognoseparameter entsprechen dem bestehenden Kern: `--lookback-days` (56), `--min-sample-days` (3) und `--half-life-days` (21). Sie stehen im Bericht. Es wird nichts dauerhaft gespeichert.

Für jeden Zielbeginn berechnet der Rücktest eine neue Prognose mit ausschließlich vorher abgeschlossenen Messintervallen. Nachträgliche Messwertkorrekturen oder die damalige tatsächliche Datenverfügbarkeit werden nicht rekonstruiert. Jedes Ziel benötigt eine Istmessung, genügend Modellhistorie und die Vergleichsmessung 168 Stunden zuvor. Fehlt etwas, scheitert der ganze Bericht statt nur gut belegte Intervalle auszuwählen. Fehler liefern Status 2 und eine allgemeine Meldung auf der Fehlerausgabe, keinen Teilbericht oder Dateiinhalte.

## Bericht verstehen

- `model` und `baseline`: mittlerer absoluter Fehler `mae_kw` und mittlere vorzeichenbehaftete Abweichung `bias_kw`, jeweils in kW. Positiver Bias bedeutet zu hoch geschätzte Last.
- `mae_improvement_kw`: Baseline-MAE minus Modell-MAE. Positiv bedeutet in dieser Auswahl besser, negativ schlechter; keine automatische Modellauswahl.
- `targets`: identische Zielkohorte mit Istwert, Modellbändern, verwendeter Tagesanzahl/Methode und Vergleichswert, durchgehend in kW.
- `limitations`: Grenzen der Auswertung. Die Bänder beschreiben historische Streuung und sind keine kalibrierten Wahrscheinlichkeitsintervalle.

Ein Rücktest auf ausgewählten Daten beweist keine allgemeine Prognosegüte oder künftige Einsparung. Reale Quelldaten, repräsentative Vergleichszeiträume, produktive Datenanbindung und die HA-Oberfläche bleiben getrennte nächste Schritte.
