# Änderungen

## Unveröffentlicht

- GitHub-Actions-Helfer auf ihre Node-24-Versionen aktualisiert; die belegte Node-20-Abkündigungswarnung wird damit an der Ursache behandelt. Testlaufzeiten und HA-Version bleiben unverändert. Kein automatisches npm-Caching, kein HACS-Release; offene UI-Arbeit bleibt separat.

- Entwurf auf eigenem Entwicklungszweig: Messhistorienansicht mit ausdrücklicher Vorbereitung, Kanal-/Zeitraumauswahl, begrenzten Seiten, Einzelpunkten und Tabelle. Bridge prüft Scope, UTC-Mikrosekunden, Qualität und Cursor; keine automatische Erfassung. Visuelle Desktop-/Mobilabnahme steht aus. Keine Übernahme nach Main oder HACS-Veröffentlichung vor dieser Abnahme.

- Historienablage über einen separaten Administrator-Befehl ausdrücklich vorbereiten: aktuelle Projekt-SHA prüfen, gemeinsame Speicherkomponente installieren/prüfen und den Projektstand archivieren. Wiederholung ist möglich; Teilcommits bei Fehler/Abbruch bleiben nachvollziehbar. Lesen, Setup und Import bereiten weiterhin nichts automatisch vor; keine Erfassung, Zustandsabfrage oder Geräteverbindung.

- Administratoren können eine begrenzte Historienseite über `pohl_energy/history/read` lesen: aktuelle Projekt-SHA, expliziter Zeitbereich und Kanal, UTC-Zeiten, Qualitätsprobleme und Fortsetzungscursor. Keine automatische Vorbereitung, Speicherung oder Geräteabfrage; ohne vorbereitete Historie bleibt der Zugriff ausdrücklich nicht verfügbar. Bedienansicht folgt getrennt.

- Gelieferte MQTT-Nachrichten rein für Historie vorbereiten: bestehende Verbindungs-/Topic-/Payloadprüfung nutzen und normierte kW einmal übernehmen. Route und Retained-Angabe im unveränderlichen Übergabeergebnis erhalten; kein Brokerzugriff, Runtime-Write oder neues Speicherschema. Sample-Append persistiert weiterhin nur den Punkt, keine zusätzlichen Zustellmetadaten.

- Grundmodul 0.1.11 übernimmt ausdrücklich gelieferte HA-Leistungszustände über Entitäts-/Einheitenprüfung und vorhandenen geschützten Historien-Append. Bereits normalisierte kW und Zeiten vor dem Lock fixieren; keine zweite Umrechnung, Zustandsabfrage, automatische Vorbereitung oder Entitätsüberwachung.

- Gelieferte HA-Leistungszustände rein für die Historie vorbereiten: vorhandene Entitäts-/Einheiten-/Zustandsprüfung nutzen und bereits normalisierte kW ohne zweite Umrechnung übernehmen. Zeitqualität und Projektarchiv-SHA bleiben erhalten. Kein Zustandsabruf, Abonnement, Runtime-Aufruf oder Datenbankschreiben.

- Grundmodul 0.1.10 übernimmt ausdrücklich gelieferte Rohmessungen über den vorhandenen Projektbinder und geschützten Historien-Append. Zuordnung, SHA und Zeitqualität vor dem Lock fixieren; Projektwechsel und Stop sperren wartende neue Writes. Keine automatische Vorbereitung, Zustandsabfrage, Erfassung oder Fachmodul-Schreibfreigabe.

- Gelieferte Rohleistungswerte rein für die Historie vorbereiten: Projekt-/Messstellenzuordnung und Archivrevision ableiten, vorhandene Einheiten-/Skalierungs-/Polaritätslogik einmal anwenden und Zeit-/Qualitätsprobleme erhalten. Kein Abruf, Archivieren, Speichern oder automatisches Sammeln; Werte bleiben Punktmessungen.

- Grundmodul 0.1.9 bindet begrenzte Historienwartung an vorbereiteten Projektstand, erwartete Revision und Runtime-Lebensdauer. Stichtag vor Lock fixieren; Stop wartet angenommene Löschungen ab und sperrt wartende neue Jobs. Überholte Rückgaben nehmen bestätigte Löschungen nicht zurück; keine automatische Wiederholung, Aufbewahrungsdauer oder Fachmodul-/Bedienfreigabe.

- Ausdrückliche Historienwartung im projektgebundenen asynchronen Kernzugang ergänzt: Scope/Limit und UTC-Stichtag vor der Warteschlange prüfen, eine begrenzte Charge über den gemeinsamen Executor ausführen und angenommene Arbeit auch bei wiederholtem Abbruch abwarten. Erneute Löschaufrufe können weitere Chargen entfernen; keine automatische Wiederholung, Runtime-/Modulfreigabe oder Aufbewahrungspolitik.

- Historienpunkte über eine ausdrückliche synchrone Kernmethode begrenzt entfernen: benannter Projekt-/Netz-/Kanalbezug, Pflichtstichtag nach Aufzeichnungszeit und höchstens 256 geprüfte Punkte je Transaktion. Fehler rollen die ganze Charge zurück; Archive und Konfiguration bleiben erhalten. Keine automatische Aufbewahrung, Runtime-/Modulfreigabe oder produktive Löschung.

- Grundmodul 0.1.8 teilt Fachmodulen Historie ausdrücklich nur lesend zu. Standard bleibt ohne Historienzugang; Opt-in verlangt vorbereiteten Projektstand und deklarierte Abhängigkeiten. Behaltene Reader prüfen Projekt, Modulzustand und Generation; fehlende erneute Vorbereitung bleibt vorübergehende Nichtverfügbarkeit. Keine automatische Erfassung oder Schreibfreigabe.

- Grundmodul 0.1.7 bindet ausdrückliche Historienoperationen an Projekt, lokale Revision und Runtime-Lebensdauer. Stop wartet angenommene Arbeit ab und sperrt wartende neue Aufrufe; veraltete Ergebnisse werden verworfen. Bereits bestätigte Altprojekt-Schreibvorgänge bleiben erhalten. Keine automatische Vorbereitung oder Erfassung.

- Projektverwaltung 0.1.4 kann den Historienzugang ausdrücklich für den geladenen Projektstand über denselben SQLite-Besitzer vorbereiten. Lokale Inhaltsrevision vor Vorbereitung prüfen und angenommene Arbeit unter dem Projektlock abwarten. Keine automatische Installation beim Laden/Import/Status und noch kein Runtime-Stop- oder späterer Aktualitätsnachweis.

- Asynchronen Historienzugang mit unveränderlicher Projektbindung ergänzt. Eingaben vor der Warteschlange prüfen/kopieren, SQLite-Arbeit über einen übergebenen Executor ausführen und bei Abbruch bereits angenommene Arbeit vollständig abwarten. Noch keine automatische Modul-/HA-Anbindung oder Erfassung.

- Leistungshistorien seitenweise nach Erfassungszeit lesen: expliziter Projekt-/Netz-/Kanalbezug, UTC-Bereich bis 31 Tage und höchstens 256 unveränderliche Punkte. Eine Seite prüft Punkte und Archivzuordnung im gemeinsamen Lesestand; beschädigte Daten liefern keinen Teilbericht. Keine Lückenfüllung oder automatische Erfassung.

- Primäre Leistungspunkte ausdrücklich in begrenzten atomaren Batches speichern. Messstelle, Kanal und Netzanschluss gegen die archivierte Konfiguration prüfen; identische Wiederholungen schreiben nichts, Konflikte rollen die ganze Batch zurück. Keine automatische Erfassung oder HA-Aktivierung.

- Validierte Projektkonfigurationen ausdrücklich und unveränderlich für die spätere Messhistorie archivieren. Kanonische Inhaltsrevision entspricht dem Projektstore; identische Wiederholungen schreiben nichts, Konflikte werden nicht überschrieben. Einzelabruf prüft Struktur, Projekt-ID und SHA. Keine Messpunkterfassung oder HA-Aktivierung.

- Optionale Historientabellen ausdrücklich und atomar in der gemeinsamen SQLite-Datenbank installieren. Eigene Komponentenversion, Projekt-Revisions-Fremdschlüssel und strikte Schema-/Konfliktprüfung; Konfiguration und globale Datenbankversion bleiben unverändert. Noch keine Messdaten-API oder automatische Installation in HA.

- Ersten reinen Vertrag für gemeinsame Leistungshistorie ergänzt: unveränderliche kW-Punktmessungen mit Projekt-/Quellen-/Revisionsbezug, getrennten UTC-Zeiten und ausdrücklicher Qualität. Begrenzte Batches prüfen Datensatzkennungen; noch keine Datenbankänderung oder automatische Erfassung.

- Arbeitsplan auf das HACS-Grundmodul ausgerichtet: abgeschlossene Preisquellen von offenen Schritten für gemeinsame Messhistorie, lesende Kommunikation und einfache Diagramme getrennt. Dokumentationsänderung ohne neue Produktfunktion oder Veröffentlichung.

- Lokaler Lastprognose-Rücktest als Entwicklerwerkzeug: ausdrücklich gelieferte historische Mittelwerte aus einer begrenzten JSON-Datei gegen die 168-Stunden-Baseline prüfen und gleiche Zielintervalle samt Fehlermaßen ausgeben. Keine HA-/Geräteverbindung, Speicherung oder Aussage über reale Prognosegüte.

- Nicht darstellbare Kosten im Planer ausdrücklich abweisen: Netz-/Intervallkosten, Pfadkosten, Gesamtkosten, Baseline und Ersparnis dürfen weder Infinity noch NaN ergeben. Große Ganzzahlen melden einen Eingabefehler; endliche Werte werden nicht begrenzt oder durch Ersatzwerte ersetzt.

- Planer weist auf Null gerundete oder in UTC nicht darstellbare Zeitintervalle als Eingabefehler ab. Lücken und Überlappungen werden auch unter einer Millisekunde abgewiesen; gültige gekürzte HA-Intervalle und Zeitumstellung bleiben unterstützt.

- Übergebene historische Viertelstunden-Mittelwerte mit expliziter Einheit und Quellenkennung für Lastprognose/Rücktest normalisieren. UTC-Reihenfolge, Werte und Intervalle prüfen; Lücken bleiben offen. Noch kein Dateiimport, Provider oder automatische Erfassung.

- Unicode-Schreibvarianten gesperrter Zugangsdaten-Feldnamen auch im Browserpfad für Projektformat 1 abweisen. Import, Export und direkte Prüfung verwenden jetzt dieselbe Regel wie Format 2 und das Backend.

- Lastprognose 0.1.1 verwirft Ergebnisse, wenn sich ihre gespeicherten Einstellungen während der Berechnung ändern. Grundmodul 0.1.6 behandelt ausdrücklich nicht verfügbare Modulergebnisse als abgewiesene Anfrage statt dauerhaften Modulfehler; erneute Aufrufe bleiben ausdrücklich erforderlich.

- Browserimport verlangt für Messgrößen ausdrücklich Text. Arrays wie `["active_power"]` werden nicht mehr versehentlich als gültige Messgröße akzeptiert; Prüfung stimmt mit dem Python-Backend überein.

- Gespeicherte Konfigurationsdokumente beim Lesen auf doppelte JSON-Schlüssel prüfen. Beschädigte oder mehrdeutige Daten werden ausdrücklich abgewiesen, statt still den letzten Wert zu übernehmen; keine automatische Reparatur.

- Herkunft berechneter Leistungswerte von veränderlichen Formellisten lösen. Nachträgliche Änderungen einer Eingabeformel verändern keine bereits ausgegebenen Berechnungsnachweise mehr, auch bei ungültigem Messwert.

- Lastprognose-Fachmodul zusätzlich durch die echte HA-Grundlaufzeit prüfen: ausdrückliche Registrierung, gemeinsamer Speicher, Executor-Ausführung, Fehlerisolation und Verwerfen überholter Ergebnisse. Keine automatische Aktivierung ergänzt.

- Erstes ausdrücklich registrierbares Lastprognose-Fachmodul vorbereitet: eigene Modulversion, Konfiguration im gemeinsamen Speicher und Berechnung über einen übergebenen Executor. Keine automatische Aktivierung, Datenbeschaffung oder Planung.

- Lastprognose verlangt echte Zahlen und eine ausdrückliche Zeitzone: Boolean wird nicht mehr als kW übernommen, ungültige Typen und nicht darstellbare Historienparameter liefern Eingabefehler statt Laufzeitfehler oder Host-Zeitzonen-Fallback.

- Fachmodule können ihre gespeicherten Dokumentkennungen seitenweise im eigenen Projekt-/Modulbereich auflisten, ohne Konfigurationsinhalte zu laden. Strikte Seitengröße und Schemaprüfung; auch im asynchronen Speicherkontext verfügbar.

- Gemeinsamer Modulspeicher kann bis zu 128 ausgewählte Konfigurationsdokumente in einem konsistenten Lesestand liefern. Projekt-/Modulgrenzen, Revisionen und Schemaprüfung bleiben erhalten; auch über den asynchronen Modulkontext nutzbar.

- Auf Null gerundete Prognosedauern vor der Preiszuordnung abweisen, damit keine Division durch Null oder lautlos leeren Intervalle entstehen. Übergroße Ganzzahlen auch bei direkt übergebenen Preiswerten als Eingabefehler behandeln.

- Preis-HTTP-Antworten vor dem Zwischenspeichern streng prüfen: doppelte JSON-Schlüssel, nicht endliche Zahlen, ungültiges Unicode und übermäßige Tiefe abweisen. Fehler enthalten keine Antwortinhalte; ungültige Antworten werden nicht gecacht.

- Lastprognose-Rücktest um Vergleich mit einer einfachen 168-Stunden-Persistenz ergänzt. Beide Verfahren verwenden dieselben Zielintervalle; fehlende Vergleichsmessungen werden abgewiesen. Positive und negative MAE-Differenzen sichtbar, keine automatische Modellauswahl.

- Überlaufende Prognosefehlerstatistiken ausdrücklich abweisen, damit Vergleiche keine unendlichen Kennzahlen oder NaN liefern.

- Kostenrechnung weist numerisch nicht darstellbare Ergebnisse ausdrücklich ab: keine unendlichen Speicherkosten oder Verwechslung von Unterlauf mit ungenutztem Speicher. Sehr kleine Wirkungsgrade führen zu einem Eingabefehler statt Division durch Null.

- Lastprognose berechnet die Ortszeit jeder geeigneten historischen Messung nur einmal pro Aufruf und nutzt gemeinsame Uhrzeitgruppen für alle Zielintervalle. Weniger wiederholte Zeitzonenumrechnungen bei gleichem Prognoseverfahren.

- Ausdrücklichen rollierenden Lastprognose-Rücktest ergänzt: pro Zielzeit nur abgeschlossene Historie verwenden und MAE/Bias samt Einzelprognosen ausgeben. Fehlende Messungen oder Historie werden nicht übersprungen. Rein offline, keine automatische Planung.

- Lastprognose bei sehr kurzer Halbwertszeit korrigiert: Gewichte relativ zur neuesten passenden Messung berechnen. Vollständiger numerischer Unterlauf darf nicht mehr die kleinste historische Last als alle Prognosebänder auswählen.

- Übergebene HA-Leistungszustände rein einer gespeicherten Messstelle zuordnen: Entität und Einheit exakt prüfen, Zahlen eindeutig dekodieren und gemeinsame Zeit-/Herkunftsprüfung nutzen. Fehlende Zustände ergeben keine Nullwerte; noch kein automatisches Lesen von HA-Entitäten.

- MQTT-Nachrichten optional an den gespeicherten Kommunikationsweg binden: Verbindung vor Topic und Payload prüfen, Logger-Ketten auflösen und gleichnamige Topics verschiedener Verbindungen trennen. Gemeinsame Wegprüfung mit Modbus; weiterhin keine Brokerverbindung oder automatische Erfassung.

- MQTT-Eingabeprüfung: Auch durch JSON-Escapes eingeschleuste einzelne Unicode-Surrogate in Schlüsseln und Metadaten abweisen. Gültige Zeichenpaare bleiben lesbar; Fehler geben keine Nachrichteninhalte preis.

- Zugestellte MQTT-JSON-Leistungsnachrichten rein zuordnen: exaktes Topic, begrenzter Objektpfad, Einheiten und Quellenherkunft. Ungültige oder mehrdeutige Payloads abweisen; fehlende Gerätezeit bleibt ungültig, auch bei retained-Nachrichten. Noch keine Brokeranbindung oder automatische Erfassung.

## 0.6.0 — 2026-11-17

- Projektverwaltung 0.1.3: Modbus-Messkanäle optional mit manuell gelieferten Registerantworten simulieren. Explizite Reihenfolge, dekodierter Rohwert und zugeordneter Leseweg; Rohwertprüfung bleibt Standard. Keine Geräteverbindung oder Ergebnisspeicherung. Desktop-/Mobilansicht mit synthetischen Daten geprüft.

- Grundmodul 0.1.5: Gemeinsame HA-Dienste, Panel und Datenreferenzen auch nach Fehlern oder Abbruch beim letzten Runtime-/Coordinator-Abbau entfernen. Weitere aktive Einträge bleiben erhalten; Fehler werden weiterhin weitergegeben.

- Grundmodul 0.1.4: Ausdrücklich registrierte Fachmodule erhalten den gemeinsamen projektgebundenen Datenbankkontext. Registrierung und Status führen keine Fachhandler aus; Projektwechsel und Stop verhindern überholte Aktivierung oder Ergebnisse. Noch keine automatische Modulverwaltung oder Gerätefreigabe.

- Projektverwaltung 0.1.2: Exporttext und Statuszusammenfassung für unveränderte Projektstände wiederverwenden. Ausgabeformate bleiben erhalten; verschachtelte zurückgegebene Daten können den gespeicherten Zustand nicht verändern.

- Projektverwaltung 0.1.1: Inhaltskennung pro übernommenem Projektstand wiederverwenden. Reine Revisionsabfragen serialisieren und hashen den gesamten Projektbaum nicht mehr wiederholt; Import-/Konflikt-/Migrationsschutz bleibt erhalten.

- Grundmodul 0.1.3: Gespeicherte Modbus-Leistungsmessstellen intern über den gemeinsamen HA-Verbindungsbesitzer lesen und mit Einheit, Skalierung und Herkunft zuordnen. Unbekannte Gerätezeit bleibt ungültig; Ergebnisse geänderter Projektstände werden verworfen. Noch keine Leseoberfläche oder Messhistorie.

- Grundmodul 0.1.2: Gemeinsame lesende Verbindungen an die HA-Lebensdauer angebunden. Ausschließlich ein ausdrücklicher interner Leseaufruf erzeugt den Manager; Projektwechsel und Unload schließen ihn geordnet. Überholte Ergebnisse werden verworfen. Noch keine Leseoberfläche oder automatische Geräteerfassung.

- Transparentes RTU über TCP als lesenden FC03/04-Transport ergänzt: ausdrücklicher Port, serielle Geräteadresse und CRC-Prüfung. Geteilte Verbindung pro Endpunkt; widersprüchliche MBAP-/RTU-Einträge werden vor dem Senden abgewiesen. Synthetisch getestet, noch kein automatischer HA-Geräteabruf.

- Grundmodul 0.1.1: Statusabrufe führen keine zusätzlich registrierten Fachmodulhandler mehr aus und quittieren deren Fehler nicht. Die drei eingebauten Diagnoseprüfungen und die Anzeige aller Modulzustände bleiben erhalten.

- Gemeinsame SQLite-Datenbank ausdrücklich als konsistente, geprüfte Kopie sichern. Bestehende Ziele werden nie überschrieben; alle Projekt-/Modulbereiche und Revisionen bleiben erhalten. Noch keine automatische Sicherung, HA-Bedienung oder Wiederherstellung.

- Fachmodule erhalten ausdrücklich einen asynchronen, fest an Projekt und Modul gebundenen Zugang zur gemeinsamen SQLite-Konfigurationsdatenbank. Schreibdaten werden vor Worker-Übergabe kopiert, Revisionen geprüft und laufende Arbeit bei Abbruch abgewartet. Noch keine automatische Modulaktivierung oder Messhistorie.

- Beim Hinzufügen eines Modbus-Geräts die eigene Unit-ID (1–247) direkt eingeben. Das optionale Feld erscheint nur für Modbus-Verbindungen; keine Adresse wird angenommen oder vom vorherigen Gerät übernommen.
- Neue HA-Projekte beginnen direkt mit der ersten Anlage. Projekt und Speicherformat werden atomar angelegt.
- Speichern und Wechseln der Ansicht schützen offene Formulare und ungeprüfte JSON-Änderungen vor versehentlichem Verwerfen.
- Überlaufende Modbus-Registerbereiche bereits beim Import und Bearbeiten der Quelle ablehnen. 32-Bit-Werte dürfen höchstens an Adresse 65534 beginnen.
- Modbus-Messkanäle über einen eingesetzten Reader dekodieren und in kW umrechnen. Synthetische Tests prüfen Gateway-Route, Skalierung und Messzeit.
- Gespeicherte Messkanäle im HA-Panel mit einem Testwert prüfen. Das simulierte Ergebnis zeigt die Umrechnung in kW und die gewählte Ausrichtung.
- Messquellen in Format-2-Projekten direkt bearbeiten. Das Formular unterstützt Modbus mit FC03/FC04, MQTT, Home Assistant und offene Quellen. Ein Wechsel ersetzt nur die Quellenfelder.
- Netzmessung am Format-2-Anschluss zuordnen. Die Auswahl zeigt freie Gesamtwirkleistungskanäle desselben Anschlusses. Neue Kanäle benötigen Name und Einheit. Offene Datenquellen bleiben sichtbar.
- Home-Assistant-Projekte können im Projektmenü die Anlagenstruktur prüfen und ausdrücklich übernehmen. Die Umstellung prüft beide Quellrevisionen und sichert das Original in SQLite.
- Format-2-Projekte führen zuerst durch die Anlage und danach zum Netzanschluss. Optionale Anschlussdaten lassen sich aufklappen. Offene Netzmessungen sind im Aufbau erkennbar. Die lokale Vorschau startet mit diesem Ablauf.
- Home Assistant öffnet vorhandene Projekte in Format 1 oder 2 und prüft Speicherimporte gegen das vorhandene Format. Format-2-Exporte bleiben im Importlimit. Veraltete Schreibzugriffe nach einem Schemawechsel melden einen Konflikt und laden den aktuellen Stand.
- Explizite atomare Schema-Migration im Grundspeicher und vorbereiteter Projekt-Formatwechsel: Vorschau mit SHA/Revision, geschützter Originalstand, vollständiger Rollback und Erhalt der Herkunftsmetadaten. Die Migration erfolgt über eine separate Entwicklungs-API.
- Gemeinsames JSON-Budget für Entwicklungsformat 2: Zahlenbereich und Unicode prüfen, gleiche Größenentscheidung in Python/JavaScript; keine stille Rundung oder verlorenen JS-Felder. Grenztests und unveränderte Originale bei abgelehnter Migration. Aktives Format 1 unverändert.
- Format-2-Entwicklungsmodell auch in JavaScript validierbar: explizite Vorschau-Migration und strukturierte Konfigurationshinweise mit Python-Vertragstests. Aktive Oberfläche, Import/Export und gespeicherte Projekte bleiben Format 1; JSON-Grenzvertrag im Folgeschritt vereinheitlicht.
- Entwicklungsmodell für Projekt → Anlage → Anschluss/Messgerät ergänzt: leere Anlagen, ungemessene Anschlussentwürfe und optionale Anschlussmetadaten. Organisatorische Zuordnung und elektrische Grenzen bleiben getrennt.
- Explizite Vorschau-Migration erhält vorhandene IDs/Verbindungen und markiert Anlagenzuordnung als unbestätigt. 23 neue synthetische Tests. Noch keine Aktivierung in HA/Oberfläche, keine Umschreibung gespeicherter Projekte und kein Release; siehe `docs/PROJECT_SCHEMA_V2_DRAFT.md`.

## 0.5.1 — 2026-11-04

- Projektoberfläche vereinfacht: fokussierter Einstieg für leere Projekte, kompakte Hauptaktionen und schrittweises Öffnen von Hinzufügen, Projektoptionen und Expertenfunktionen.
- Import-/Export-/Vorlagenaktionen, Umbenennung und JSON-Editor bleiben erreichbar, überlagern aber nicht mehr die normale Projektübersicht. Speicherung und Revisionsschutz unverändert.

## 0.5.0 — 2026-11-04

- Testbares Grundmodul im HA-Panel: Projekt-/Grundmodulnavigation, echte Produkt-/Modulversionen, Speicherstatus und gezielter Statusabruf ohne Veränderung des Projektentwurfs.
- Zentraler SQLite-Projektstand mit einmaliger, atomarer Übernahme der bestehenden HA-Projektdatei. Original bleibt bytegleich als Sicherung erhalten; danach keine parallelen Schreibquellen. Inhaltliche SHA-Revisionsprüfung bleibt erhalten.
- Tatsächliche Basisfunktionen Grundmodul, Konfigurationsspeicher und Projektverwaltung über Modulregistry verfügbar. Eigene Modulversionen unabhängig vom Produktpaket. Umfang und Testschritte: `docs/TESTING_0_5.md`.

- Erste zentrale SQLite-Konfigurationsablage für das Grundmodul: getrennte Projekt-/Modulbereiche, eigene Schemaversionen, Schutz vor veralteten Schreibständen und atomare Mehrdokumentänderungen. 21 neue Datenbanktests.
- Bestehender HA-Projektspeicher bleibt unverändert maßgeblich. Automatische Modulkontextanbindung, Migration, Historien und Sicherung folgen; siehe `docs/CENTRAL_STORAGE.md`. Keine Datenbankdateien in Git.
- Erste versionierte Modulgrundlage: getrennte Modul-/API-Versionen, explizite Abhängigkeiten, begrenzte Async-Aufrufe, gezielte Fehlerfortpflanzung und Schutz gegen überholte Ergebnisse/Fehler. 18 neue synthetische Tests.
- Prognose als eigener Fachbaustein vorgesehen. Kernel noch nicht in HA verdrahtet; konkrete Datenverträge, Provider, Migrationen und Moduloberfläche folgen. Getrennte Versionen bedeuten kein unterbrechungsfreies Update oder Prozessisolation; siehe `docs/MODULE_KERNEL.md`.
- Bedien-/Modulentwurf konkretisiert: zentrale Eingabeorte, Herkunft automatisch/manuell bezogener Werte, wiederverwendbare Gerätebausteine und gemeinsame Messgruppen. Keine neue Laufzeitfunktion; siehe `docs/DEVICE_MODULES_AND_SETUP.md`.
- Zentrale lesende Verbindungsverwaltung: Geräte-/Profilreferenzen teilen einen nativen TCP-/Gatewayclient und dessen Warteschlange. Geräteeigene Unit-ID und Gatewayroute werden unabhängig vom elektrischen Messort aufgelöst.
- Gemeinsamer Register-Lesevertrag, geordnetes Beenden und explizite Ablehnung noch nicht implementierter Transportarten. Keine automatische HA-Anbindung oder USB-/RTU-over-TCP-Implementierung. Gesamtdatenfluss: `docs/SYSTEM_LOGIC.md`.
- Dokumentierten 1-kW-Viertelstundenfall im Planer korrigiert: begrenzte zusätzliche Energiezustände machen kleine Eigenverbrauchs-/Überschussübergänge wählbar, ohne das ursprüngliche Raster oder Endziel zu ändern. Vollständige Ergänzung nur innerhalb der Grenze von 1001 Zuständen, sonst sichtbarer Hinweis.
- Sechs neue Optimiererregressionen und ausführbarer synthetischer Ressourcenvergleich. Bleibt eine endliche Näherung; allgemeine kleine Arbitrageleistungen, Endenergiepolitik und Raspberry-Pi-Nachweis weiter offen. Details: `docs/SMALL_POWER_PLANNING.md`.
- Einzelne Projektmessstellen offline an ausdrücklich übergebene Rohwerte binden: Messort, Quelle, Rolle und Phase erhalten; Skalierung, W→kW und explizite Vorzeichenausrichtung nachvollziehbar ausführen. Keine Geräteverbindung oder Auswertung als Importnebenwirkung.
- Fehlende Mess-/Empfangszeiten bleiben unbekannt und ungültig. 26 weitere synthetische Tests; Quellenalias-/Abdeckungsprüfung, Adapter-/UI-Anbindung weiterhin offen.
- HA-unabhängige Prüfung von AC-Messwerten und gewichteten Ableitungen: Quellenherkunft, Mess-/Empfangszeit, Datenalter und Gleichzeitigkeit ausdrücklich führen; unbekannte oder ungültige Werte nicht durch null ersetzen.
- Kreisabhängigkeiten, Netzanschlussvermischung und mehrfach verwendete Ursprungsquellen ablehnen. Aus seinen Eingängen berechneter Netzbezug kann nicht als unabhängiger Bilanznachweis derselben Eingänge dienen.
- 23 synthetische Regressionen für Haus-/Nettozweigbilanz, Lade-/Entladevorzeichen, Fehlerfälle und Zeitgrenzen. Noch keine Projekt-/UI-/Polling-Anbindung oder elektrische Abdeckungsprüfung; Details: `docs/RUNTIME_METERING.md`. Keine neue Veröffentlichung.

## 0.4.0 — 2026-11-03

- Eigener HA-Seitenleisteneintrag „Energiemanager“ mit eingebauter Projektoberfläche und HA-Farben, ohne separate Browserinstallation.
- Projekt direkt aus HA laden/speichern, grafisch Netzanschlüsse, Bereiche, Verbindungen und Geräte hinzufügen; Batterien einem WR zuordnen, Import/Export und drei Strukturansichten.
- Adminpflicht für Projektzugriffe und Konfliktprüfung beim Speichern; Entwurf bleibt bei veraltetem Stand erhalten. Keine HA-Zugangsdaten werden an die eingebettete Seite weitergegeben.
- Im Projektmodus nur Statussensor; alte Plansensoren reversibel deaktivieren und bei Simulation wieder aktivieren, Benutzer-/Gerätesperren erhalten.
- HACS-ZIP enthält geprüfte Frontendassets, mobile HA-Navigation und erweiterte HA-/Browserprüfungen.

- HA-unabhängige, ausschließlich lesende Modbus-TCP-Basis mit expliziten Zieladressen für TCP-zu-RTU-Gateways. Gemeinsamer Zugriff pro Client wird serialisiert; Rahmenprüfung, begrenzte Wartezeit und Wiederverbindung nach Fehler/Abbruch.
- Erstes UMG-103-CBM-Leseprofil für Wirk-/Phasenleistungen mit dokumentierter Float-Dekodierung und W→kW-Umrechnung.
- Loopback-Simulatorprüfungen für mehrere Gatewayziele, ungültige Antworten, Gerätefehler, Timeout und Abbruch. Lesender Transport noch nicht an Geräteformulare/automatische Abfrage angeschlossen; keine Live-Geräte getestet.

## 0.3.1 — 2026-11-03

- Ersteinrichtung fragt nur den Namen des Energiemanagers ab; keine Prognose-/SOC-/Leistungssensoren und kein Projektmodus-Schalter mehr im Einstieg.
- Bei Projektverwaltung ein leeres benanntes Projekt einmalig anlegen; gespeicherte Projekte bei Reload oder erneutem Setup erhalten.
- Bisherige sensorbasierte Simulation in ein separates Optionsmenü verschoben; bestehende Simulationseinträge bleiben nutzbar.
- HA-Laufzeitprüfung für Namensvalidierung, einfache Einrichtung, getrennte Simulation und Erhalt importierter Daten erweitert.
- Standort-/Gerätegruppenmodell präzisiert, noch kein grafischer Geräteassistent oder direkter Gerätetreiber.

## 0.3.0 — 2026-11-03

- HACS-Releasepaket mit passendem Assetnamen, wiederholbarem Build und Prüfung von ZIP-Struktur/Versionen. HACS erfordert ein öffentliches Repository; Sichtbarkeit bleibt bis ausdrücklicher Freigabe privat.
- Ausführbares Projektformat mit getrennten Netzanschlüssen, Bereichen, elektrischen Zweigen, Verbindungen, Geräten, Batterien und Messzuordnungen.
- Validierter JSON-Import/-Export, stabile Beziehungen, Kreis-/Doppelzählungs-/Quellnetzprüfung und anonyme Referenz-/Startvorlagen.
- Lokale Projektoberfläche mit drei Strukturansichten, Namenbearbeitung, Bereichsfilter, Importvorschau, Editor und expliziter Browser-Speicherung.
- HA-Projektmodus ohne Prognose-/SOC-Zwang, persistentes Projekt sowie Import-/Export-/Statusaktionen; keine Geräteverbindungen oder Aktorbefehle.
- Python-/Browser-Vertragsprüfungen, atomarer CLI-Roundtrip und erweiterter echter HA-Test für Speicherung und Fehlerfälle.
- Projektkonfiguration noch nicht an Mehrspeicheroptimierung oder einen vollständigen grafischen Geräteassistenten angeschlossen. Testablauf: docs/TESTING_0_3.md.

## 0.2.0 — 2026-11-03

- Unabhängige Preisquellen für Bezug und Einspeisung: Prognose, HA-Sensor, JSON-URL, Festpreis und experimenteller SMARD-Adapter.
- Explizite Einheiten, Faktor und Aufschlag; vollständige Zeitabdeckung, negative Preise und fehlende Folgetagspreise validieren.
- Bedingte Preisquellen-Einrichtung in HA sowie lokale Konfigurationsvorschau mit Export.
- Begrenzte asynchrone JSON-Abrufe, Quellenangabe und dokumentierter aktueller SMARD-Nutzungsstatus.
- Tests für Preisnormalisierung, Tariftrennung, Zeitumstellung und Datenlücken.
- Priorisierter Arbeitsplan für die eingerichtete Weiterentwicklung alle sechs Stunden.

## 0.1.0 — 2026-11-03

Erste Entwicklungsversion. Lokale Planung und Simulation; keine Gerätesteuerung.

- Projektgrundlage, Konventionen und automatische Prüfungen.
- Wirtschaftlichkeitsrechnung und Viertelstundenplanung.
- Home-Assistant-Integration für validierte Prognosen und lesbare Planwerte.
- Lokaler deutschsprachiger Oberflächenprototyp.
- Prognosegrundlage mit historischen Lastprofilen und überprüfbaren Annahmen.
