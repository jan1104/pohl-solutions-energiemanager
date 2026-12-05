# Ausdrückliche Installation des Historien-Schemas

`core/history_storage.py` ergänzt eine optionale, eigenständig versionierte Historienkomponente in derselben SQLite-Datei wie die vorhandene Projekt-/Modulkonfiguration. Schema, ausdrückliche Konfigurationsarchiv-API, atomare Batch-Schreibfunktion und begrenzte Bereichsabfragen sind implementiert. Erfassung, Aufbewahrung und HA-Bedienung bleiben offen. Der reine Datensatzvertrag steht in [HISTORY_CONTRACT.md](HISTORY_CONTRACT.md).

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
| `power_history_samples` | Primäre kW-Punkte mit Herkunft, getrennten Zeiten und Qualität. Batch-Schreib-API und begrenzte Bereichsabfrage implementiert. |
| `power_history_lookup` | Index aus Projekt, Netzanschluss, Kanal, Erfassungszeit und Datensatzkennung für die Bereichsabfrage. Diagrammansicht noch offen. |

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

## Begrenzte Bereiche konsistent lesen

`read_samples(project_id, grid_id, channel_id, *, start, end, limit=256, after=None)` liefert ein unveränderliches Tupel aus höchstens 256 `PowerHistorySample`-Datensätzen. Projekt, Netzanschluss und Kanal müssen ausdrücklich angegeben werden. `start` und `end` benötigen eine Zeitzone und werden vor jeder Abfrage nach UTC normalisiert. Der Bereich ist nach **Erfassungszeit `recorded_at`** halb offen: `start <= recorded_at < end`, höchstens 31 verstrichene Tage. Das ist keine Abfrage nach Geräte-Messzeit und kein lokaler Kalendermonat. Mess- und Empfangszeit bleiben getrennte Felder.

Die Reihenfolge ist `(recorded_at, record_id)`. Für die nächste Seite den letzten Datensatz als `after=(last.recorded_at, last.record_id)` verwenden. Der Cursor ist exklusiv und muss innerhalb desselben angefragten Bereichs liegen; seine Kennung muss nicht tatsächlich gespeichert sein. `limit` ist eine echte Ganzzahl von 1 bis 256. Eine leere Seite ist `()`, kein Nullverbrauch. Zwischen getrennten Seiten besteht kein eingefrorener Gesamtbestand: Spätere Einfügungen vor dem Cursor erfordern einen neuen Scan. Der Aufrufer behält denselben Scope und Zeitraum für eine fortgesetzte Abfrage bei.

Eine Seite liest globale Kennung, Komponentenschema, Punktzeilen und ihre Konfigurationsarchive in **einer** SQLite-Lesetransaktion. Verschiedene archivierte Revisionen dürfen vorkommen. Jede benötigte Revision wird einmal geprüft; vollständige Projektbäume werden nacheinander verarbeitet und nicht über Revisionen hinweg gesammelt. Dies ist eine begrenzte synchrone Kernabfrage, kein Nachweis der Laufzeit auf Raspberry-Pi-Hardware.

Jede zurückzugebende Zeile wird erneut durch den Datensatzvertrag geprüft und mit ihrer kanonischen Speicherform verglichen. Nichtkanonische Zeitformate, fehlerhaftes/überlanges Qualitäts-JSON, nicht endliche Werte, fehlende Archive und falsche archivierte Zuordnungen führen zum Fehler der ganzen Seite ohne Teilrückgabe oder Reparatur. Die Prüfung umfasst die ausgewählten Zeilen, keine vollständige Untersuchung anderer Datenbankbereiche. Ungültige Messqualität bleibt als `None` samt Problemen sichtbar. Ein ehemals gültiger historischer Punkt wird nicht als frisch für heutige Regelung ausgegeben.

Es gibt keine Lückenfüllung, Mittelwertbildung oder Annahme durchgehender Messabdeckung. Nicht gespeicherte Intervalle bleiben fehlend; Punkte werden nicht still in 15-Minuten-Prognosen umgewandelt. Der lesende Aufruf installiert oder archiviert nichts und ändert keine Daten.

## Asynchroner Zugang mit fester Projektbindung

`core/history_context.py` stellt `AsyncPowerHistory(project_id, handle, executor)` für vertrauenswürdigen Kerncode bereit. Der Konstruktor erhält den bereits vorhandenen `PowerHistoryStorage`-Besitzer und einen ausdrücklich injizierten asynchronen Executor. Er prüft nur Parameter und öffnet keine Datei. Die Projekt-ID bleibt unveränderlich; ein späterer Wechsel des aktiven Projekts leitet diesen Zugang nicht um.

Die Methoden sind `async_archive_project(project)`, `async_get_project(revision)`, `async_append_samples(revision, records)`, `async_read_samples(grid_id, channel_id, ...)` und die ausdrückliche Wartungsmethode `async_prune_samples(grid_id, channel_id, before=..., limit=256)`. Es gibt keinen anderen Projektparameter, allgemeines SQL oder eine Installations-/Migrationsmethode. Ein fremdes Projekt beim Archivieren beziehungsweise eine fremde Projekt-/Revisionsbindung in einer Batch wird vor Worker-Arbeit abgewiesen. Schema und Archiv werden weiterhin ausschließlich durch die vorhandenen ausdrücklichen Kernfunktionen geprüft, nicht automatisch angelegt.

Reine Eingabeprüfung findet vor der Worker-Warteschlange statt. Projektbäume werden validiert und kopiert, Batchlisten eingefroren und Anfragezeiten samt Cursor nach UTC normalisiert. Nachträgliche Änderungen des Aufrufers verändern die angenommene Operation nicht. SQLite-Arbeit läuft über den Executor außerhalb der Eventloop. Die begrenzte reine Vorprüfung ist keine harte CPU-Isolation und kein Raspberry-Pi-Leistungsnachweis.

Ein Taskabbruch wartet auf bereits angenommene Worker-Arbeit bis zu deren Abschluss oder Fehler, auch bei erneutem Abbruch. **`CancelledError` beweist daher nicht, dass die Daten unverändert sind.** Ein Commit kann bereits erfolgreich sein. Einen abgebrochenen Append ausdrücklich nachlesen oder mit denselben unveränderten Datensätzen und stabilen Kennungen idempotent wiederholen; keine neue Kennung erfinden, nur weil die Rückgabe abgebrochen wurde. Ein später Workerfehler wird vollständig abgewartet, aber bei bereits angefordertem Abbruch bleibt die Rückgabe `CancelledError`.

Die Wartung fixiert ihren UTC-Stichtag und prüft Scope sowie Limit vor der Worker-Warteschlange. Sie führt genau eine begrenzte synchrone Löschtransaktion über denselben Besitzer aus. **Ein erneuter Prune-Aufruf ist nicht idempotent:** Er kann die nächste Charge vor demselben Stichtag entfernen. Nach abgebrochener Rückgabe deshalb den verbleibenden Bereich nachlesen; weder Löschanzahl noch unveränderten Bestand aus dem Abbruch ableiten und keinen automatischen Wiederholungsversuch starten. Es gibt keinen internen Wiederholungsloop.

Dieser Zugang ist nicht automatisch Bestandteil von `ModuleContext` oder `BaseRuntime`. Er bestätigt keine aktive Projekt-/Revisionsgültigkeit und besitzt keinen Geräte- oder Hintergrundsammler. Lebensdauer-, Stop- und aktuelle Revisionsprüfung gehören zur folgenden Runtime-Anbindung. Die feste Scope ist eine Schnittstellengrenze für vertrauenswürdigen Pythoncode, keine Sicherheitsgrenze innerhalb desselben Prozesses.

## Ausdrücklich vom HA-Projektbesitzer vorbereiten

Projektverwaltung 0.1.4 bietet intern `ProjectStore.async_history_context(expected_revision=...)`. Der Aufruf verlangt ein geladenes gespeichertes Projekt und dessen aktuelle lokale Inhaltsrevision. Ohne Projekt oder bei abweichender Revision wird vor der Historienvorbereitung abgebrochen. Der Projektlock bleibt gehalten, bis bereits angenommene Arbeit vollständig abgeschlossen ist, auch bei Taskabbruch.

Der HA-Executor verwendet genau den vorhandenen gemeinsamen SQLite-Besitzer: Zuerst wird die optionale Historienkomponente ausdrücklich installiert/geprüft, dann der private übernommene Projektstand archiviert und seine Inhaltsrevision verglichen. Anschließend wird ein `AsyncPowerHistory` mit fester Projekt-ID und HA-Executor zurückgegeben. Es entsteht keine zweite Datenbankdatei; die aktuelle Projektkonfiguration und ihre Revision werden nicht geändert.

Schema-Installation und Archivierung sind zwei getrennte Transaktionen. Bei einem Fehler kann deshalb die Komponente bereits installiert sein; ein erneuter ausdrücklicher Aufruf prüft diesen Stand und kann die Vorbereitung fortsetzen. Bei Abbruch kann die gesamte Vorbereitung bereits erfolgreich abgeschlossen sein, obwohl der Aufrufer keinen Kontext erhält. Es gibt keinen Rückbau bestätigter Teilschritte.

Laden, Import, Status und normale Integrationseinrichtung rufen diese Methode nicht auf. Es gibt dafür noch keine Bedienfunktion, WebSocket-/Serviceschnittstelle oder laufende Erfassung. Die lokale SHA-Prüfung bei Vorbereitung ist kein Nachweis unveränderter externer Datenbankinhalte oder der späteren Aktualität eines direkt ausgegebenen Kontextes. Ein solcher Kontext bleibt eine historische Projektbindung, auch wenn ein anderes Projekt aktiv wird. Für Runtime-Aufrufe gelten die folgenden zusätzlichen Grenzen.

## Runtime-Bindung und Stop

Grundmodul 0.1.7 führte vier ausdrückliche interne Methoden ein; 0.1.9 ergänzt begrenzte Wartung, 0.1.10 die Übernahme gelieferter Rohmessungen und 0.1.11 gelieferter HA-Zustände:

| Methode | Verhalten |
| --- | --- |
| `async_prepare_history(expected_revision=...)` | Vorbereiten über den Projektbesitzer und Cache an Projekt-ID/Inhaltsrevision binden. Rückgabe ist nur Metadaten, kein ungeschützter Kontext. |
| `async_append_history(records, expected_revision=...)` | Punkte ausschließlich für genau den vorbereiteten aktuellen Archivstand schreiben. |
| `async_read_history(grid_id, channel_id, expected_revision=..., start=..., end=..., ...)` | Begrenzte Seite im aktuellen Projekt lesen; die Punkte können verschiedene historische Konfigurationsrevisionen besitzen. |
| `async_get_history_project(project_revision, expected_revision=...)` | Ausdrücklich bezeichnete historische Konfiguration desselben vorbereiteten Projekts abrufen. |
| `async_prune_history(grid_id, channel_id, expected_revision=..., before=..., limit=256)` | Genau eine begrenzte Charge vor einem ausdrücklich genannten UTC-Stichtag entfernen. Kein automatischer Ablauf. |
| `async_record_history_measurement(measurement_id, reading, expected_revision=..., record_id=..., polarity=..., recorded_at=..., max_age=..., max_skew=...)` | Eine ausdrücklich gelieferte dekodierte Rohmessung mit dem aktuellen Projekt binden und über denselben Append-Pfad speichern. |
| `async_record_ha_history_state(measurement_id, expected_revision=..., record_id=..., entity_id=..., state=..., unit=..., source_id=..., received_at=..., recorded_at=..., max_age=..., polarity=..., measured_at=None)` | Einen ausdrücklich gelieferten HA-Leistungszustand auf Entität und Einheit prüfen und über denselben Append-Pfad speichern. Kein HA-Zustandsabruf. |

Jeder Aufruf verlangt eine geladene Runtime und die aktuelle lokale Projekt-SHA. Vor dem ersten Lesen/Schreiben ist die Vorbereitung ausdrücklich aufzurufen. Nach Projektänderung oder -wechsel ist erneut vorzubereiten; ein alter Cache wird nicht still umgeleitet. Batch-/Anfrageeingaben werden schon vor dem Warten auf den Historienlock geprüft und eingefroren beziehungsweise nach UTC normalisiert.

Vor Annahme der Arbeit und nach jedem erfolgreichen Await werden Projekt-/Revisionsbindung geprüft. Ein überholtes Ergebnis wird mit `ProjectConflictError` verworfen. Ein bereits angenommener Schreibvorgang kann dabei noch korrekt im alten Projektarchiv gespeichert worden sein. Das ist keine Rücknahme bestätigter Datenbankarbeit und keine Zusicherung unveränderter externer Datenbankinhalte. Stabile Datensatzkennungen und gezieltes Nachlesen bleiben für die Behandlung unklarer Rückgaben nötig.

Historienoperationen und Vorbereitung laufen über einen gemeinsamen Runtime-Lock. Stop sperrt neue Arbeit sofort und wartet auf bereits angenommene Arbeit einschließlich ihres Abbruch-Drains, bevor er den Cache entfernt. Bereits wartende Aufrufe dürfen danach keine neue Worker-Arbeit starten. Auch ein abgebrochener Stop-Aufrufer wartet auf dieselbe weiterhin besessene Bereinigung. Eine gestoppte Runtime öffnet sich nicht wieder.

Runtime-Start, Status, Import und normale Einrichtung bereiten keine Historie vor. Die direkte Kern-/Projektbesitzer-API bleibt für vertrauenswürdigen Code verfügbar und ist keine Sicherheitsgrenze innerhalb desselben Pythonprozesses. Diese Runtime-Schnittstelle fügt noch keinen Messsammler, Gerätezugriff oder automatischen Fachmodulzugang hinzu.

Die Wartung verwendet denselben Historienlock, Projekt-/Revisionsschutz und Stop-Drain wie Lesen und Schreiben. Ihr Stichtag wird bereits vor dem Lock nach UTC fixiert; eine wartende Anfrage darf nach Projektwechsel oder Stop keinen neuen Worker starten. Änderungen während einer bereits angenommenen Löschung können die Ergebnisrückgabe mit `ProjectConflictError` verwerfen, obwohl die Charge im ursprünglichen Projekt bereits gelöscht wurde. Abbruch kann ebenso nach Commit gemeldet werden. In beiden Fällen den verbleibenden Bereich ausdrücklich nachlesen: Ein erneuter Prune kann die nächste Charge entfernen und wird niemals automatisch wiederholt. Es gibt keine Rücknahme bestätigter Löschungen, Benutzer-/WebSocket-Schnittstelle, Fachmodulfreigabe oder vorgegebene Aufbewahrungsdauer.

Die Rohmessungsübernahme lädt ausschließlich den bereits im Projektbesitzer vorhandenen Export. Sie verwendet `prepare_power_history_sample` und prüft dessen abgeleitete SHA gegen die erwartete lokale Revision, bevor sie den bestehenden `async_append_history`-Pfad aufruft. Projektbindung, Messwertqualität und bekannte Zeitstempel sind vor dem Warten auf den Historienlock eingefroren. Skalierung, Einheit und Polarität werden nicht erneut angewendet. Die Historie muss vorher ausdrücklich vorbereitet sein; der Aufruf archiviert nicht automatisch und holt keine Geräte-/HA-Zustände ab. Ungültige Qualitätsereignisse werden als `None` mit Originalzeiten gespeichert, nicht als Null. Ein Projektwechsel beim Warten verhindert neue Worker-Arbeit; Änderungen während angenommener Arbeit verwerfen die Rückgabe, können aber den Datensatz im alten Projekt bereits gespeichert haben. Stop und Abbruch warten wie beim normalen Append auf angenommene Arbeit. Identische Eingaben unter derselben stabilen Kennung sind idempotent; geänderte Erfassungszeit oder Qualität unter derselben Kennung führen zum Konflikt. Es gibt keine automatische Wiederholung, Fachmodul-Schreibfreigabe oder öffentliche Serviceschnittstelle.

Die HA-Übernahme verwendet ebenfalls den aktuellen Export und denselben geschützten Append-Pfad, bereitet aber den Zustand über `prepare_ha_power_history_sample` vor. Entität, Quellart, Einheit und numerischer Text werden durch den vorhandenen HA-Adapter geprüft. Bereits normalisierte kW werden unmittelbar angehängt, niemals erneut als Rohwert skaliert. Alle gelieferten Zeiten und die Qualität sind vor dem Lock festgelegt. Fehlende Messzeit bleibt unbekannt; `unknown`/`unavailable` oder falsche Einheit/Entität werden abgewiesen, ohne Datensatz zu speichern. Ein zulässiger numerischer Zustand mit veralteter/fehlender Zeit kann dagegen als `None` mit Qualitätsproblemen gespeichert werden. Vorbereitung, Replay-, Projektwechsel-, Stop- und Abbruchregeln entsprechen dem normalen Append. Die Methode greift nicht auf `hass.states` zu und meldet kein Abonnement an. Übergebene Metadaten stammen weiter vom vertrauenswürdigen Aufrufer; es gibt keine automatische Entitätsüberwachung oder Fachmodul-Schreibfreigabe.

## Historie einem Fachmodul nur lesend zuteilen

Grundmodul 0.1.8 unterstützt `async_register_module(..., history_access=True)`. Standard ist ausdrücklich `False`: Bisherige und gewöhnlich registrierte Module erhalten `ModuleContext.history == None`. Die Erweiterung ist optional und ändert die bestehende Konfigurationsschnittstelle nicht.

Ein Opt-in verlangt einen echten Boolean, einen bereits ausdrücklich vorbereiteten Historienzugang des aktuellen Projekts und eine deklarierte kompatible Grundmodulabhängigkeit mit Mindestversion mindestens 0.1.8. Die vorhandene kompatible Speicherabhängigkeit bleibt ebenfalls erforderlich. Diese Voraussetzungen werden vor dem Anlegen/Öffnen des Modulnamensraums geprüft; nach dessen Await werden Projektstand und Vorbereitung erneut geprüft. Die Registrierung installiert kein Historien-Schema und führt keine Historienabfrage oder Modulberechnung aus. Auch Status ruft den Reader oder Handler nicht auf.

Ein freigegebener Kontext erhält einen unveränderlichen `ModuleHistoryReader` mit fester Projekt-ID. Seine einzigen Datenmethoden sind `async_read_samples(grid_id, channel_id, ...)` und `async_get_project(project_revision)`. Es gibt keinen Projektwechselparameter, SQL-Zugang, Initialisierung, Archivierungs- oder Schreibmethode. Die Begrenzungen und Qualitätshinweise der normalen Historienabfrage gelten unverändert.

Die Callback-Verbindung läuft durch die vorhandenen Runtime-Methoden. Vor jedem Lesen werden Runtime-Lebensdauer, feste Projekt-ID, bereiter Modulzustand und Vorbereitung geprüft; pro Aufruf werden aktuelle lokale Revision und Modulgeneration erfasst. Nach dem Await müssen Scope, Revision und Generation weiterhin passen. Ein währenddessen deaktiviertes und wieder aktiviertes Modul erhält deshalb kein altes Ergebnis. Ein neuer Aufruf kann nach gültiger Reaktivierung wieder funktionieren. Diese Prüfung gilt auch für separat behaltene Reader, nicht nur innerhalb eines Registry-Handlers.

Änderungen derselben Projekt-ID zwischen Aufrufen verlangen zunächst eine erneute ausdrückliche Historienvorbereitung. Bis dahin meldet der Port `ModuleUnavailable`, ohne das gesunde Modul dauerhaft als fehlgeschlagen zu markieren; danach kann derselbe Reader wieder lesen. Echte Daten-/Archivfehler werden dadurch nicht verborgen. Ein Projekt-ID-Wechsel, Stop oder überholtes Ergebnis innerhalb eines Aufrufs wird abgewiesen; der Reader wird nicht auf ein anderes Projekt umgeleitet. Die bestehenden Modulkontextregeln können einen überholten Kontext deaktivieren.

Dies ist eine ausdrückliche interne Zuteilung an vertrauenswürdigen Pythoncode, keine Installation von Modulcode oder Sicherheitsgrenze im selben Prozess. Eine normale Bedienoberfläche, automatische Erfassung und Schreibfreigabe für Fachmodule entstehen dadurch nicht.

## Begrenzter lesender WebSocket-Zugang

`pohl_energy/history/read` ist ein Administrator-Befehl für die spätere Historienansicht. Er verlangt `expected_revision`, `grid_id`, `channel_id`, `start` und `end` als ISO-Zeitpunkte mit Zeitzone. Optional sind `limit` (1–256, Standard 256) und `after: {recorded_at, record_id}` als exklusiver Fortsetzungscursor. Die bestehenden Grenzen bleiben erhalten: Bereich `[start, end)` nach Aufzeichnungszeit, höchstens 31 verstrichene Tage, sortiert nach Aufzeichnungszeit und Datensatzkennung. Keine Systemuhr oder aktuellen Grenzzeiten werden eingesetzt.

Der Befehl verwendet ausschließlich `BaseRuntime.async_read_history` unter dem vorhandenen Setup-Lock. Die Historie muss bereits ausdrücklich durch vertrauenswürdigen Anwendungscode oder den separaten Vorbereitungsbefehl vorbereitet sein. **Der Leseaufruf installiert kein Schema, archiviert kein Projekt und aktiviert keine Erfassung.** Ohne Vorbereitung wird eine Fehlermeldung geliefert; eine normale Bedienansicht folgt getrennt. Unload kann den verwendeten Besitzer während der Anfrage nicht austauschen. Revisions- und Stop-Schutz der Runtime gelten weiterhin. Nichtadministratoren erhalten keinen Zugriff.

Das Antwortformat mit `schema_version: 1` enthält `project_id`, die aktuelle `revision`, `unit: "kW"`, `time_basis: "recorded_at"` und `samples`. Jeder Punkt enthält alle Felder des Historienvertrags; bekannte Zeiten sind UTC-ISO-Text mit sechs Nachkommastellen, unbekannte Zeiten und ungültige Leistung bleiben JSON-`null`. `issues` ist eine Liste. Die historische `project_revision` jedes Punktes bleibt von der aktuellen Antwortrevision unterscheidbar. Es gibt keine Lückenfüllung, Mittelwertbildung oder Zusicherung aktueller Messfrische.

Bei voller Seite enthält `next_after` den letzten Cursor, sonst `null`. Ein Cursor ist nur eine Fortsetzungsmöglichkeit, kein Nachweis weiterer Punkte; die nächste Seite kann leer sein. Jede Seite ist ein eigener konsistenter Lesestand. Fehler sind begrenzt und ohne Datenbank-/Payloadinhalte: `not_loaded`, `conflict`, `invalid_history_request` (einschließlich fehlender Vorbereitung oder abgewiesener Daten) beziehungsweise `storage_error`. Die vorhandenen WebSocket-Schemafehler bleiben `invalid_format`. Es werden keine Punkt-Schreib- oder Löschbefehle ergänzt. Eine deutsche Diagrammansicht bleibt der nächste Schritt.

## Historie über einen eigenen Befehl vorbereiten

`pohl_energy/history/prepare` verlangt ausschließlich die aktuelle `expected_revision` und Administratorrechte. Nur dieser gesonderte Aufruf verwendet `BaseRuntime.async_prepare_history` unter dem Setup-Lock: Die optionale Historienkomponente wird über den vorhandenen gemeinsamen Datenbankbesitzer installiert beziehungsweise geprüft und der gespeicherte aktuelle Projektstand archiviert. Erfolgreich werden ausschließlich `project_id` und `revision` zurückgegeben. Die aktive Konfiguration bleibt unverändert. Wiederholung prüft denselben Stand und erzeugt weder doppelte Archive noch Messpunkte.

Die bestehenden Teilcommit-/Abbruchgrenzen gelten: Schema und Archiv sind getrennte Transaktionen; eine fehlerhafte oder abgebrochene Rückgabe beweist keinen unveränderten Datenbankstand. Eine erneute ausdrückliche Vorbereitung kann bestätigte Teilschritte prüfen und fortsetzen. Es gibt keinen automatischen Wiederholungsversuch. Ein veralteter Projektstand, fehlende Laufzeit oder fehlendes gespeichertes Projekt wird abgewiesen; Fehlermeldungen geben keine Datenbankdetails aus.

Der Vorbereitungsbefehl aktiviert keinen Sammler, kein Abonnement, keine HA-Zustandsabfrage und keine Geräteverbindung. Insbesondere ruft `history/read` ihn nicht auf; normale Einrichtung, Status und Import tun dies weiterhin ebenfalls nicht. Nach Konfigurationsänderung oder Neustart ist eine erneute ausdrückliche Vorbereitung nötig. Die kommende Oberfläche muss diese Aktion als Vorbereitung der Datenablage benennen, ohne eine laufende Erfassung oder Gerätesteuerung zu behaupten.

## Atomare Installation und Wiederholung

Der vorhandene Speicherbesitzer beginnt `BEGIN IMMEDIATE` und prüft die globale Datenbankkennung/-version, bevor Historienobjekte untersucht werden. Tabellen, Index, Versionszeile und abschließende Prüfung liegen in derselben Transaktion. Es wird kein `executescript` mit implizitem Commit verwendet. Bei einem Fehler werden alle neuen Objekte und Metadaten zurückgerollt; bestehende Konfigurationsdokumente bleiben erhalten.

Bei Wiederholung müssen die gespeicherten SQL-Definitionen und die Versionszeile exakt dem unterstützten Schema entsprechen. Namenskonflikte einschließlich anderer Groß-/Kleinschreibung, Teilinstallationen, Views, geänderte Definitionen sowie zusätzliche explizite Indizes oder Trigger an Historientabellen werden abgewiesen. Implizite SQLite-Constraintindizes sind Teil der Tabellenstruktur. Semantisch ähnliche, anders geschriebene Definitionen werden nicht automatisch übernommen oder repariert. Unabhängige Konfigurationstabellen bleiben außerhalb dieser Komponentenprüfung.

Konkurrierende Installationen werden über die gemeinsame SQLite-Schreibtransaktion serialisiert. Die vorhandene ausdrückliche Datenbanksicherung nimmt auch diese Tabellen und ihre Inhalte mit. Dies ist kein Nachweis für Hardware-Stromausfälle oder den Restore-Ablauf einer tatsächlichen Anlage.

## Ausdrückliche begrenzte Aufbewahrungswartung

Die synchrone Kernmethode `prune_samples(project_id, grid_id, channel_id, before=..., limit=256)` entfernt höchstens 256 Punkte eines ausdrücklich benannten Projekt-/Netz-/Kanals. Der Pflichtstichtag muss zeitzonenbewusst sein und wird nach UTC normalisiert. Maßgeblich ist die Aufzeichnungszeit `recorded_at`, strikt vor dem Stichtag; gleiche oder spätere Zeitpunkte bleiben erhalten. Die ältesten Punkte werden zuerst ausgewählt, bei gleicher Zeit nach Datensatzkennung. Die Rückgabe zählt tatsächlich gelöschte Zeilen; weitere Chargen erfordern weitere ausdrückliche Aufrufe.

Komponentenprüfung, Auswahl, kanonische Punktprüfung, Archiv-/Zuordnungsprüfung und Löschung liegen in einer gemeinsamen Schreibtransaktion. Erst nachdem alle ausgewählten Kandidaten geprüft wurden, beginnt die Löschung. Auch ein späterer Fehler rollt die gesamte Charge zurück. Ein kanonischer Punkt ohne Leistungswert mit dokumentierten Qualitätsproblemen darf ebenfalls verfallen. Beschädigte Kandidaten werden dagegen nicht still entfernt. Dies prüft die ausgewählte Charge, nicht die Integrität der gesamten Datenbank.

Projektarchive und Konfigurationsdokumente bleiben vollständig erhalten, auch wenn kein Punkt mehr auf ein Archiv verweist. Es gibt keine automatische Archivbereinigung, kein `VACUUM` und keine Zusicherung freigegebenen Dateispeicherplatzes. Die Methode installiert kein Schema. Asynchroner Kernzugang und Runtime unterstützen diese ausdrückliche Wartung; der Fachmodulport erhält keine Löschmethode. Keine Uhr, Standardaufbewahrungsdauer, Zeitsteuerung oder produktive Löschung wird dadurch aktiviert. Die Abnahme verwendet ausschließlich synthetische temporäre SQLite-Dateien.

## Noch offen

Nächste Schritte sind Aufbewahrungspolitik und Bedienfreigabe, Korrekturbeziehungen sowie eine ausdrückliche Erfassung und Diagramme. Es gibt noch keinen im Produkt laufenden Messsammler; Fachmodule erhalten nur den ausdrücklich zugeteilten lesenden Port. Schreiboperationen bleiben beim vorhandenen vertrauenswürdigen Kern-/Runtime-Code.
