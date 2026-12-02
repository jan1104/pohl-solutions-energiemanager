# Vertrag für primäre Leistungshistorie

`core/history.py` ist der erste reine Datenbaustein für die gemeinsame Messhistorie im Grundmodul. Er prüft und friert ausdrücklich übergebene Datensätze ein. Er öffnet keine Datenbank, Datei oder Geräteverbindung und startet keine Erfassung. Die gesonderte Speicherkomponente mit Konfigurationsarchiv, asynchronem Zugang und ausdrücklicher HA-Projektvorbereitung steht in [HISTORY_STORAGE.md](HISTORY_STORAGE.md). Erfassung und Diagrammansicht bleiben offen. Die bestehende gemeinsame SQLite-Konfigurationsablage bleibt unverändert.

## Ein Datensatz

`PowerHistorySample` beschreibt einen primären Leistungswert mit ausdrücklich übergebener Herkunft. Die Pflichtangaben sind:

| Feld | Bedeutung |
| --- | --- |
| `record_id` | Stabile Kennung des einzelnen Datensatzes innerhalb seines Projekts, vom Aufrufer vergeben. Keine automatisch erzeugte Kennung. |
| `project_id`, `grid_id` | Projekt und tatsächlicher elektrischer Netzanschluss. |
| `measurement_id`, `channel_id` | Bilanzmessung und zugeordneter Gerätekanal. |
| `source_id` | Kanonische Kennung der zugrunde liegenden Quelle, keine Zugangsdaten. |
| `project_revision` | Ausdrücklicher SHA-256-Inhaltsverweis auf die zugehörige Projektkonfiguration, 64 kleine Hex-Zeichen. |
| `recorded_at` | Bewusst übergebener Erfassungszeitpunkt; niemals still die Systemuhr verwenden. |
| `measured_at`, `received_at` | Echte Mess- und Empfangszeit oder jeweils ausdrücklich `None`, wenn unbekannt. |
| `power_kw` | Endliche vorzeichenbehaftete AC-Wirkleistung in kW oder `None` bei ungültiger Qualität. |
| `issues` | Unveränderliche Folge von Qualitätsproblemen; Standard ist eine leere Folge. |

Scope- und Datensatzkennungen verwenden 1–128 ASCII-Buchstaben, Ziffern, Unterstrich, Punkt oder Bindestrich. Die Quellenkennung darf 1–128 Unicode-Zeichen enthalten; sie muss nicht leer und als UTF-8 darstellbar sein. Qualitätsprobleme sind Listen/Tupel mit höchstens 32 nicht leeren UTF-8-Texten zu jeweils höchstens 256 Zeichen. Listen werden kopiert und zu Tupeln. Ausgaben sind unveränderliche Dataclasses.

Die Kennungen und die Revision sind Herkunftsangaben des Aufrufers. Dieser reine Datensatzvertrag bestätigt weder ihre tatsächliche Zuordnung noch Geräteidentität, elektrische Abdeckung oder das Vorhandensein der referenzierten Konfiguration. Die gesonderte Speicher-API verlangt einen passenden archivierten Konfigurationsstand und prüft Messstelle, Kanal und Netzanschluss dagegen. Messrichtigkeit und tatsächliche Quellenidentität bleiben Angaben des vertrauenswürdigen Aufrufers.

## Zeit, Einheit und Qualität

Alle bekannten Zeitstempel benötigen eine Zeitzone und werden unter Erhalt des tatsächlichen Zeitpunkts nach UTC normalisiert. Auch doppelte lokale Herbststunden bleiben dadurch unterscheidbar. Es gibt kein vorgeschriebenes Viertelstundenraster: Dies sind Punktmessungen, keine vollständigen Intervallmittelwerte.

Ein gültiger Datensatz hat einen endlichen numerischen Wert ohne Boolean, keine Qualitätsprobleme und bekannte Zeiten mit `measured_at <= received_at <= recorded_at`. Null und negative Leistung bleiben erhalten. Es erfolgt keine W/kW-Umrechnung oder Vorzeichenkorrektur; der Aufrufer liefert bereits die normalisierte Leistung. Für Netzmessungen gilt weiter: positiv Bezug, negativ Einspeisung; für Batterie-AC-Leistung positiv Laden. Die konkrete Messrolle stammt aus der zugehörigen Konfiguration.

Bei Qualitätsproblemen muss `power_kw` ausdrücklich `None` sein. Mindestens ein Problemtext ist erforderlich. Bekannte Originalzeiten bleiben erhalten, auch wenn ihre Reihenfolge ungültig ist; unbekannte Zeiten bleiben `None`. Dadurch gehen Diagnoseereignisse nicht verloren. Ein fehlender Wert wird nicht durch Null ersetzt. Diese strukturelle Prüfung bewertet kein gerätespezifisches Höchstalter neu und bescheinigt keine aktuelle Frische.

Ein Punkt darf nicht direkt als 15-Minuten-Mittel oder Energiemenge behandelt werden. Zeitliche Aggregation, vollständige Intervallabdeckung und Übergabe an die Lastprognose sind getrennte spätere Aufgaben.

## Begrenzter Batch

`prepare_power_history_batch(records)` akzeptiert eine Liste oder ein Tupel mit 1–256 geprüften Datensätzen und liefert ein unabhängiges Tupel. Die Reihenfolge bleibt erhalten. Es werden keine Quellen zusammengeführt, Zeitpunkte sortiert oder Lücken aufgefüllt. Mehrere Kanäle, Quellen oder Qualitätsereignisse dürfen denselben Messzeitpunkt besitzen.

Innerhalb eines Batches ist `(project_id, record_id)` eindeutig. Wiederholt sich dieses Paar, scheitert der gesamte Batch, auch bei identischen Werten oder anderen Grid-/Kanalangaben. Dasselbe `record_id` in unterschiedlichen Projekten bleibt unabhängig. Die ausdrückliche Speicher-API behandelt identische Wiederholungen zwischen Batches idempotent und weist widersprüchliche Inhalte ab; Details stehen in HISTORY_STORAGE.md.

## Nächster Schritt zur gemeinsamen Datenbank

Der vorhandene Konfigurationsspeicher wird nicht als unbegrenzte Messhistorie verwendet. Die optionale Speicherkomponente mit Migration, Konfigurationsarchiv, Schreib-/Lese-API, asynchroner Projektbindung und ausdrücklicher Runtime-Schnittstelle ist in HISTORY_STORAGE.md beschrieben; Rollback, Wiederöffnen, parallele Zugriffe und Erhalt der Konfiguration werden mit temporären Datenbanken geprüft. Fachmodulzuteilung, Aufbewahrung und gesonderte Korrekturbeziehungen bleiben offen. Erst danach folgen Erfassung, Qualitätsdarstellung und Diagramme. Setup, Import und Status dürfen dadurch keine Gerätezugriffe auslösen.
