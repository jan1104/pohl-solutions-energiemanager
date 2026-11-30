# Ausdrückliche Installation des Historien-Schemas

`core/history_storage.py` ergänzt eine optionale, eigenständig versionierte Historienkomponente in derselben SQLite-Datei wie die vorhandene Projekt-/Modulkonfiguration. Der erste Schritt stellt ausschließlich das Schema bereit. Es gibt noch keine öffentliche Schreib-/Leseschnittstelle für Messdaten, keine Erfassung, Aufbewahrung oder HA-Bedienung. Der reine Datensatzvertrag steht in [HISTORY_CONTRACT.md](HISTORY_CONTRACT.md).

## Eigentümer und Aktivierung

`PowerHistoryStorage(storage)` erhält den vorhandenen `SQLiteStorage`-Besitzer. Der Konstruktor öffnet nichts und erzeugt keine Datei. Erst `initialize()` installiert die Komponente ausdrücklich. Die Datei muss bereits als unterstützte Energiemanager-Konfigurationsdatenbank initialisiert sein. Fehlende Dateien, leere/fremde oder nicht unterstützte Datenbanken werden nicht durch eine neue Datenbank ersetzt.

Die HA-Laufzeit ruft diese Funktion nicht auf. Setup, Import, Status und normale Konfigurationszugriffe aktivieren weder das Schema noch Gerätezugriffe. Der synchrone Aufruf gehört bei einer späteren HA-Anbindung in einen Executor.

## Eigene Komponentenversion

Anwendungskennung und globale Konfigurationsdatenbankversion 1 bleiben unverändert. Die optionale Historienkomponente verwendet eine eigene Metadatenzeile mit Schemaversion 1. So bleibt der vorhandene Konfigurationszugriff unverändert, ohne Historien als gewöhnliche Konfigurationsdokumente zu behandeln. Das ist eine ausdrückliche Erweiterungsmigration von „nicht installiert“ nach Version 1; andere Historienversionen werden nicht automatisch umgestellt.

Installiert werden:

| Objekt | Zweck |
| --- | --- |
| `power_history_meta` | Genau eine Versionszeile für die Historienkomponente. |
| `power_history_revisions` | Platz für unveränderliche Projektkonfigurationen, Schlüssel aus Projekt und Inhaltsrevision. Archivierungs-/Prüf-API noch offen. |
| `power_history_samples` | Platz für primäre kW-Punkte mit Herkunft, getrennten Zeiten und Qualität. Schreib-/Lese-API noch offen. |
| `power_history_lookup` | Index aus Projekt, Netzanschluss, Kanal, Erfassungszeit und Datensatzkennung für spätere begrenzte Abfragen. Noch kein Diagramm-/Abfragevertrag. |

Ein Punkt verweist per Fremdschlüssel auf genau `(project_id, project_revision)` seines Konfigurationsarchivs. Eine identische Revision in einem anderen Projekt reicht nicht. Referenzierte Archivzeilen können nicht still gelöscht werden; es gibt kein `CASCADE` auf Konfigurationsbereiche. Das ersetzt keine spätere Prüfung des tatsächlichen Projektinhalts, Messorts oder Kanals. Zeitstempel-/JSON-Kodierung und vollständige fachliche Schreibprüfung müssen vor einer Daten-API festgelegt werden.

## Atomare Installation und Wiederholung

Der vorhandene Speicherbesitzer beginnt `BEGIN IMMEDIATE` und prüft die globale Datenbankkennung/-version, bevor Historienobjekte untersucht werden. Tabellen, Index, Versionszeile und abschließende Prüfung liegen in derselben Transaktion. Es wird kein `executescript` mit implizitem Commit verwendet. Bei einem Fehler werden alle neuen Objekte und Metadaten zurückgerollt; bestehende Konfigurationsdokumente bleiben erhalten.

Bei Wiederholung müssen die gespeicherten SQL-Definitionen und die Versionszeile exakt dem unterstützten Schema entsprechen. Namenskonflikte einschließlich anderer Groß-/Kleinschreibung, Teilinstallationen, Views, geänderte Definitionen sowie zusätzliche explizite Indizes oder Trigger an Historientabellen werden abgewiesen. Implizite SQLite-Constraintindizes sind Teil der Tabellenstruktur. Semantisch ähnliche, anders geschriebene Definitionen werden nicht automatisch übernommen oder repariert. Unabhängige Konfigurationstabellen bleiben außerhalb dieser Komponentenprüfung.

Konkurrierende Installationen werden über die gemeinsame SQLite-Schreibtransaktion serialisiert. Die vorhandene ausdrückliche Datenbanksicherung nimmt auch diese Tabellen und ihre Inhalte mit. Dies ist kein Nachweis für Hardware-Stromausfälle oder den Restore-Ablauf einer tatsächlichen Anlage.

## Noch offen

Nächster Schritt ist eine begrenzte API zum Prüfen/Archivieren referenzierter Konfigurationen und atomaren Schreiben expliziter Batches. Sie muss wiederholte Datensatzkennungen, unveränderliche Wiederholungen und widersprüchliche Korrekturen ausdrücklich unterscheiden. Danach folgen konsistente begrenzte Bereichsabfragen, Aufbewahrung, asynchrone Modul-/HA-Anbindung und Diagramme. Die derzeitigen Tabellen allein bescheinigen keine geprüfte Messzuordnung und speichern im laufenden Produkt keine Messwerte.
