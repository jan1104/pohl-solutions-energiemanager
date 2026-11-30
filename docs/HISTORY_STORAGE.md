# Ausdrückliche Installation des Historien-Schemas

`core/history_storage.py` ergänzt eine optionale, eigenständig versionierte Historienkomponente in derselben SQLite-Datei wie die vorhandene Projekt-/Modulkonfiguration. Schema, ausdrückliche Konfigurationsarchiv-API und eine atomare Batch-Schreibfunktion sind implementiert. Es gibt noch keine Messdaten-Leseschnittstelle, Erfassung, Aufbewahrung oder HA-Bedienung. Der reine Datensatzvertrag steht in [HISTORY_CONTRACT.md](HISTORY_CONTRACT.md).

## Eigentümer und Aktivierung

`PowerHistoryStorage(storage)` erhält den vorhandenen `SQLiteStorage`-Besitzer. Der Konstruktor öffnet nichts und erzeugt keine Datei. Erst `initialize()` installiert die Komponente ausdrücklich. Die Datei muss bereits als unterstützte Energiemanager-Konfigurationsdatenbank initialisiert sein. Fehlende Dateien, leere/fremde oder nicht unterstützte Datenbanken werden nicht durch eine neue Datenbank ersetzt.

Die HA-Laufzeit ruft diese Funktion nicht auf. Setup, Import, Status und normale Konfigurationszugriffe aktivieren weder das Schema noch Gerätezugriffe. Der synchrone Aufruf gehört bei einer späteren HA-Anbindung in einen Executor.

## Eigene Komponentenversion

Anwendungskennung und globale Konfigurationsdatenbankversion 1 bleiben unverändert. Die optionale Historienkomponente verwendet eine eigene Metadatenzeile mit Schemaversion 1. So bleibt der vorhandene Konfigurationszugriff unverändert, ohne Historien als gewöhnliche Konfigurationsdokumente zu behandeln. Das ist eine ausdrückliche Erweiterungsmigration von „nicht installiert“ nach Version 1; andere Historienversionen werden nicht automatisch umgestellt.

Installiert werden:

| Objekt | Zweck |
| --- | --- |
| `power_history_meta` | Genau eine Versionszeile für die Historienkomponente. |
| `power_history_revisions` | Unveränderliche Projektkonfigurationen, Schlüssel aus Projekt und Inhaltsrevision. Ausdrückliche Archivierungs-/Prüf-API implementiert. |
| `power_history_samples` | Primäre kW-Punkte mit Herkunft, getrennten Zeiten und Qualität. Batch-Schreib-API implementiert, Lese-API noch offen. |
| `power_history_lookup` | Index aus Projekt, Netzanschluss, Kanal, Erfassungszeit und Datensatzkennung für spätere begrenzte Abfragen. Noch kein Diagramm-/Abfragevertrag. |

Ein Punkt verweist per Fremdschlüssel auf genau `(project_id, project_revision)` seines Konfigurationsarchivs. Eine identische Revision in einem anderen Projekt reicht nicht. Referenzierte Archivzeilen können nicht still gelöscht werden; es gibt kein `CASCADE` auf Konfigurationsbereiche. Das ersetzt keine spätere Prüfung des tatsächlichen Projektinhalts, Messorts oder Kanals. Zeitstempel-/JSON-Kodierung und vollständige fachliche Schreibprüfung müssen vor einer Daten-API festgelegt werden.

## Unveränderliche Konfiguration archivieren

`archive_project(project)` prüft ausdrücklich übergebenes Projektformat 1 oder 2 ohne Formatmigration und löst die Daten vom Aufrufer, bevor die Datenbank geöffnet wird. Der kanonische UTF-8-JSON-Körper ist auf 2 MiB begrenzt. Feldreihenfolge wird sortiert, Unicode erhalten und Zahlen werden nicht still vereinheitlicht: `1` und `1.0` behalten unterschiedliche Inhaltsrevisionen. Zugangsdaten-/Steuerfreigabefelder bleiben nach der vorhandenen Projektprüfung verboten.

Die Rückgabe ist die SHA-256-Inhaltsrevision nach demselben Verfahren wie `ProjectStore`: JSON mit `ensure_ascii=False`, sortierten Schlüsseln, kompakten Trennzeichen und `allow_nan=False`. Gespeichert wird unter `(project['id'], revision)`. Eine identische Wiederholung liest den vorhandenen Körper und führt keinen Insert/Update/Replace aus. Abweichender Inhalt am selben Schlüssel erzeugt `StorageConflict`; er wird weder überschrieben noch repariert. Ein geändertes Projekt erhält eine neue Revision, während ältere Stände abrufbar bleiben.

`get_project(project_id, project_revision)` liefert einen unabhängigen validierten Projektbaum oder `None`, wenn genau dieser Schlüssel fehlt. Globale Datenbankkennung, Komponentenschema und Körper werden in einem gemeinsamen Lesesnapshot gelesen. Anschließend werden die gelesenen Bytes streng auf eindeutiges begrenztes JSON, unterstützte Projektstruktur, passende Projekt-ID, exakte kanonische Darstellung und passenden SHA geprüft. Beschädigte oder umformatierte Körper erzeugen einen allgemeinen `ValueError` ohne Inhalte; kein Rückfall auf einen aktuellen Projektstand und keine Datenbankänderung.

Beide Aufrufe verlangen eine vorher ausdrücklich installierte Komponente; sie installieren nichts automatisch. Sie ändern weder die aktive Projektkonfiguration noch Messpunkte oder Modulfreigaben. Der Aufrufer wählt den Archivstand ausdrücklich. Die API bestätigt nicht, dass dieser Stand aktuell aktiv ist oder ein gelieferter Messpunkt dazu gehört. Sie ist eine interne Kernfunktion für vertrauenswürdigen Pythoncode, keine Berechtigungsgrenze zwischen Projekten und keine zusätzliche Freigabe allgemeiner Datenbankzugriffe für Fachmodule.

## Primäre Punkte ausdrücklich speichern

`append_samples(project_id, project_revision, records)` nimmt 1–256 `PowerHistorySample`-Datensätze aus genau dem ausdrücklich benannten Projekt und Archivstand. Die Batch wird vor Datenbankarbeit eingefroren und für die Speicherung vorbereitet. Projekt-ID, Revision und doppelte Datensatzkennungen werden vor Dateiöffnung geprüft. Die Archivierung muss bereits erfolgt sein; der Aufruf archiviert oder installiert nichts selbst.

Innerhalb einer gemeinsamen Schreibtransaktion werden Komponentenschema und Archivinhalt geprüft. Für jeden Punkt muss die archivierte Bilanzmessung existieren, ihren angegebenen Kanal verwenden und über ihren Messknoten dem angegebenen Netzanschluss gehören. Ein gültiger Punkt darf keine `unconfigured`-Quelle haben. Bei ungültiger Qualität bleiben Wert und unbekannte Zeiten `NULL`; bekannte Diagnosezeiten bleiben erhalten. Alle bekannten Zeiten werden als UTC-ISO-Text mit sechs Mikrosekundenstellen gespeichert, Probleme als kompakte UTF-8-JSON-Folge. Der Wert ist bereits normalisierte kW-Leistung; es wird nicht nochmals skaliert oder in Intervallmittel umgerechnet.

Die Rückgabe zählt nur neu eingefügte Zeilen. Eine exakt gleiche Wiederholung unter `(project_id, record_id)` zählt 0 und führt keine Insert-/Update-/Replace-Operation aus. Alle zwölf gespeicherten Felder gehören zum Vergleich, einschließlich Quellenkennung, Archivstand, Zeiten und Qualitätsproblemen. Eine Abweichung erzeugt `StorageConflict` und rollt die ganze Batch zurück, auch vorher darin eingefügte Punkte. Eine andere Konfigurationsrevision darf deshalb dieselbe Datensatzkennung nicht umdeuten. Korrekturen brauchen eine neue Kennung; eine gesonderte Korrekturbeziehung ist noch nicht implementiert.

Der Aufruf ändert keine aktuelle Projekt-/Modulkonfiguration und löst keine Gerätezugriffe aus. Quellenidentität, gelieferte Werte und gerätespezifische Qualität bleiben Angaben des vertrauenswürdigen Aufrufers; die Zuordnungsprüfung beweist weder Verdrahtung noch Messrichtigkeit oder Authentizität einer Quelle. Der aktive Projektstand wird nicht still als Ersatz für den ausdrücklich angeforderten Archivstand verwendet.

## Atomare Installation und Wiederholung

Der vorhandene Speicherbesitzer beginnt `BEGIN IMMEDIATE` und prüft die globale Datenbankkennung/-version, bevor Historienobjekte untersucht werden. Tabellen, Index, Versionszeile und abschließende Prüfung liegen in derselben Transaktion. Es wird kein `executescript` mit implizitem Commit verwendet. Bei einem Fehler werden alle neuen Objekte und Metadaten zurückgerollt; bestehende Konfigurationsdokumente bleiben erhalten.

Bei Wiederholung müssen die gespeicherten SQL-Definitionen und die Versionszeile exakt dem unterstützten Schema entsprechen. Namenskonflikte einschließlich anderer Groß-/Kleinschreibung, Teilinstallationen, Views, geänderte Definitionen sowie zusätzliche explizite Indizes oder Trigger an Historientabellen werden abgewiesen. Implizite SQLite-Constraintindizes sind Teil der Tabellenstruktur. Semantisch ähnliche, anders geschriebene Definitionen werden nicht automatisch übernommen oder repariert. Unabhängige Konfigurationstabellen bleiben außerhalb dieser Komponentenprüfung.

Konkurrierende Installationen werden über die gemeinsame SQLite-Schreibtransaktion serialisiert. Die vorhandene ausdrückliche Datenbanksicherung nimmt auch diese Tabellen und ihre Inhalte mit. Dies ist kein Nachweis für Hardware-Stromausfälle oder den Restore-Ablauf einer tatsächlichen Anlage.

## Noch offen

Nächster Schritt sind konsistente begrenzte Bereichsabfragen mit erkennbaren Qualitätsproblemen und Lücken. Danach folgen Aufbewahrung, asynchrone Modul-/HA-Anbindung und Diagramme. Es gibt noch keinen im Produkt laufenden Messsammler; ausschließlich vertrauenswürdiger Code kann die ausdrückliche Schreibfunktion aufrufen.
