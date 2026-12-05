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

## Gelieferte Rohmessung vorbereiten

`core/history_capture.py` bietet `prepare_power_history_sample(project, measurement_id, reading, record_id=..., polarity=..., recorded_at=..., max_age=..., max_skew=...)`. Der Aufrufer liefert einen bereits dekodierten `RawPowerReading` oder ausdrücklich `None`. Die Funktion kopiert und prüft das Projekt, berechnet dessen kanonische Inhaltsrevision mit demselben Verfahren wie das Archiv und verwendet den vorhandenen Kanalbinder. Netzanschluss, Kanal und Messstelle stammen aus dieser Zuordnung; sie werden nicht zusätzlich frei übergeben. W/kW, konfigurierte Skalierung und ausdrücklich gewählte Polarität werden genau einmal angewendet.

Der übergebene Erfassungszeitpunkt wird nach UTC normalisiert und ist zugleich der Wissensstand für die Qualitätsprüfung. Höchstalter und Zeittoleranz bleiben Pflichtangaben des Aufrufers; es gibt keine gerätespezifischen Standardwerte. Ungültige, veraltete oder fehlende Werte bleiben `None` mit den Problemen des Binders. Bekannte Originalzeiten bleiben erhalten; Empfangszeit wird nicht als Messzeit ausgegeben. Fehlt die gesamte Rohmessung, bleibt die Quelle unter der Kanalkennung als unbekannter Messwert dokumentiert. Die kanonische Quellenkennung einer vorhandenen Rohmessung ist weiterhin eine Herkunftsangabe des vertrauenswürdigen Aufrufers, kein Nachweis der physischen Geräteidentität.

Das Ergebnis ist ein unveränderlicher `PowerHistorySample`, kein gespeicherter Datensatz. Es gibt keinen Zustandsabruf, Gerätezugriff, Hintergrundsammler, Archivierungs- oder Schreibaufruf in dieser reinen Funktion. Für einen späteren ausdrücklichen Append muss genau der zugehörige Projektstand archiviert sein. Grundmodul 0.1.10 kann diese Vorbereitung über `async_record_history_measurement` ausdrücklich mit dem vorhandenen geschützten Append-Pfad verbinden; die Historie muss bereits vorbereitet sein (siehe HISTORY_STORAGE.md). Stabile Datensatzkennungen und Konfliktprüfung gelten unverändert; eine veränderte Qualität oder Erfassungszeit unter derselben Kennung ist keine identische Wiederholung. Eine Punktmessung wird weiterhin nicht zu einem Viertelstundenmittel erklärt.

## Gelieferten Home-Assistant-Zustand vorbereiten

`adapters/ha_measurement.py` bietet zusätzlich `prepare_ha_power_history_sample(project, measurement_id, record_id=..., entity_id=..., state=..., unit=..., source_id=..., received_at=..., recorded_at=..., max_age=..., polarity=..., measured_at=None)`. Der bestehende HA-Binder prüft die konfigurierte Entität, Quellart, W/kW-Einheit und begrenzten numerischen Zustand. Sein bereits normalisierter Wert wird direkt in den gemeinsamen Historienvertrag übergeben; keine zweite Umrechnung oder Vorzeichenkorrektur. Für HA-Quellen wird keine zusätzliche Skalierung erfunden.

Der übergebene Erfassungszeitpunkt dient als Wissensstand. Unbekannte Messzeit bleibt unbekannt; `last_changed` und `last_updated` werden nicht als Gerätezeit angenommen. Veraltete Werte oder ungültige Zeitreihenfolge ergeben `None` mit den Problemen des bestehenden Binders und erhalten bekannte Zeiten. Nichtnumerische Zustände wie `unknown`/`unavailable`, falsche Entität/Einheit oder eine falsche Quellart werden weiterhin als Eingabefehler abgewiesen; daraus entsteht kein erfundener Nullwert oder automatisch gespeichertes Qualitätsereignis. Die Quellenkennung bleibt eine Herkunftsangabe des vertrauenswürdigen Aufrufers.

Diese Funktion liest weder Home-Assistant-Zustände noch Dateien oder Geräte. Sie startet kein Abonnement, archiviert kein Projekt und schreibt keine Datenbank. Das Ergebnis kann ausdrücklich über den bestehenden Append-Pfad mit passendem Archivstand gespeichert werden. Grundmodul 0.1.11 verbindet dies intern über `async_record_ha_history_state` mit derselben vorbereiteten, geschützten Runtime (siehe HISTORY_STORAGE.md). Es darf nicht als Rohwert in `async_record_history_measurement` eingegeben werden: Es ist bereits normalisiert. Zustandsabruf und Abonnements bleiben gesonderte Schritte.

## Gelieferte MQTT-Nachricht vorbereiten

`prepare_connected_mqtt_power_history_sample` im MQTT-Adapter verwendet dieselbe Historienübergabe nach der vorhandenen Verbindungs-/Topic-/Payloadprüfung. Das Ergebnis enthält den Punkt zusammen mit Route und Retained-Metadatum; es gibt keinen Brokerzugriff oder Schreibaufruf. Ein späterer Append speichert nur den Punkt, keine zusätzlichen Zustellmetadaten. Details und Grenzen stehen in [MQTT_MEASUREMENT_BINDING.md](MQTT_MEASUREMENT_BINDING.md).

## Nächster Schritt zur gemeinsamen Datenbank

Der vorhandene Konfigurationsspeicher wird nicht als unbegrenzte Messhistorie verwendet. Die Speicherkomponente mit Migration, Konfigurationsarchiv, Schreib-/Lese-API, asynchroner Projektbindung, Runtime-Schnittstelle, begrenzter ausdrücklicher Wartung und lesender Fachmodulzuteilung ist in HISTORY_STORAGE.md beschrieben; Rollback, Wiederöffnen, parallele Zugriffe und Erhalt der Konfiguration werden mit temporären Datenbanken geprüft. Aufbewahrungspolitik und gesonderte Korrekturbeziehungen bleiben offen. Reine Vorbereitung und ausdrückliche Runtime-Übernahme starten keine laufende Erfassung. Qualitätsdarstellung und Diagramme folgen getrennt. Setup, Import und Status dürfen dadurch keine Gerätezugriffe auslösen.
