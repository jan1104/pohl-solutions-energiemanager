# Nächste Entwicklungsschritte

Aktueller Schwerpunkt ist das einfache HACS-Grundmodul. Die Preisquellen unter 0.2 sind bereits implementiert und kein aktueller offener Meilenstein. Der priorisierte nächste Ablauf steht in [WORK_PLAN.md](WORK_PLAN.md): gemeinsame Messhistorie, fehlende gemeinsam genutzte lesende Kommunikationsadapter und darauf aufbauende Messwert-/Diagrammansicht. Diese Funktionen sind noch offen; vorhandene Konfigurationsspeicherung und Offline-Adapter ersetzen keine automatische Erfassung. Prognose und Planung werden anschließend als Fachfunktionen weiter angebunden. HACS-Produktversion bleibt 0.6.0; Main-Änderungen sind kein neues Release.

## 0.1 — überprüfbare Grundlage

Rechenkern, Szenariodaten, Kostenmodell, historische Lastprofilhilfe, HA-Einrichtung und UI-Prototyp. Lokale Kern-/Eingabetests und Browserlogik werden ausgeführt. Vollständiger HA-Start und Verhalten in einer echten Testinstanz sind zusätzlich zu prüfen; unter dem lokalen Windows-System konnte HA wegen plattformabhängiger Abhängigkeiten nicht vollständig gestartet werden.

## 0.2 — Preisquellen und Konfiguration

Auswählbare Bezugs-/Einspeisequellen, JSON-URL, HA-Sensor, Festpreis, beobachteter SMARD-Adapter und klare Tarifumrechnung. Erweiterte Datenvalidierung und getrennte lokale Konfigurationsvorschau. Details und Quellenstatus siehe [PRICE_SOURCES.md](PRICE_SOURCES.md). Arbeitsfortschritt siehe [WORK_PLAN.md](WORK_PLAN.md).

## Danach — echte Datengrundlage

- Leistungshistorienvertrag, SQLite-Schema, Archiv, Batch-Schreiben/-Lesen und asynchroner Projektzugang implementiert: [HISTORY_CONTRACT.md](HISTORY_CONTRACT.md), [HISTORY_STORAGE.md](HISTORY_STORAGE.md). Runtime-Lebensdauerschutz und ausdrücklich nur lesender Fachmodulport sind vorhanden. Begrenzte Aufbewahrungswartung ist als ausdrückliche synchrone und projektgebundene asynchrone Kern-API vorhanden; Runtime-Schutz für ausdrückliche Wartung ist vorhanden. Reine Vorbereitung gelieferter Rohmessungen leitet Scope/Revision ab und erhält Qualität ohne Speicherung. Ausdrückliche Runtime-Übernahme nutzt denselben vorbereiteten Append-Pfad mit Projekt-/Revisions-/Stop-Schutz. Gelieferte HA-Zustände lassen sich rein über die bestehende Identitäts-/Einheitenprüfung ohne zweite Umrechnung in Historienpunkte übergeben. Ausdrückliche HA-Runtime-Übernahme nutzt denselben vorbereiteten, geschützten Append ohne Zustandsabruf. Reine MQTT-Übergabe erhält Route/Retained im Ergebnis und erzeugt einen Historienpunkt ohne zweite Umrechnung. Adminbeschränkter WebSocket liest begrenzte Seiten aus bereits vorbereiteter Historie ohne automatische Aktivierung. Ein separater Administrator-WebSocket bereitet die gemeinsame Ablage ausdrücklich vor, ohne Erfassung. Die Historienansicht auf diesen vorhandenen Befehlen liegt als Entwicklungszweig-Entwurf vor; visuelle Desktop-/Mobilabnahme steht vor Übernahme nach Main noch aus ([HISTORY_VIEW.md](HISTORY_VIEW.md)). Persistente Zustellmetadaten, MQTT-Runtime, Aufbewahrungspolitik/Bedienfreigabe, Intervallaggregation und laufende Erfassung bleiben offen.
- Planer prüft abgeleitete Kosten, laufende Pfadwerte, Gesamtkosten/Baseline und Ersparnis auf Endlichkeit. Nicht darstellbare Berechnungen werden vollständig abgewiesen; keine Ersatzpreise oder still ausgelassenen Kandidaten.
- Direkter Planer verlangt positive darstellbare UTC-Intervalle mit exakt anschließenden Grenzen. Auch kleine Lücken/Überlappungen werden abgewiesen; gekürzte HA-Intervalle und Zeitumstellung sind durch Regressionen abgesichert.
- Gesperrte Feldnamen werden auch im Legacy-Browserpfad mit denselben relevanten Unicode-Faltungen wie im Backend geprüft. Keine Änderung gültiger Projektzuordnungen.
- Lastprognose 0.1.1 prüft auch ihre Einstellungsrevision vor Rückgabe. Überholte Ergebnisse werden ohne automatische Wiederholung abgewiesen; Grundmodul 0.1.6 unterscheidet ausdrückliche Nichtverfügbarkeit von einem Ausführungsfehler.
- Python-/Browservertrag für Messgrößentypen vereinheitlicht: Arrays und andere Nicht-Textwerte werden auch bei unzugewiesenen Format-2-Kanälen abgewiesen. Keine Änderung gültiger Projektzuordnungen.
- Gespeicherte Konfigurationen werden beim Lesen zusätzlich auf eindeutige JSON-Schlüssel geprüft; beschädigte Inhalte werden abgewiesen, nicht automatisch repariert. Wiederherstellungsbedienung bleibt offen.
- Lastprognose-Fachmodul mit Manifest 0.1.0, gemeinsamem Konfigurationskontext und ausdrücklich übergebenem Berechnungs-Executor implementiert. Automatische Aktivierung, Provider, GUI und produktive Laufzeitanbindung bleiben offen.
- Konkretes Lastprognose-Fachmodul in die echte HA-Smoke-Abnahme aufgenommen: explizite Registrierung, HA-Executor, Fehlerisolation, Revisionsschutz und Stop werden mit temporärem Projekt geprüft. Dies aktiviert das Modul nicht in Anwenderprojekten.
- Fachmodule können gespeicherte Dokumentkennungen begrenzt im eigenen Bereich auflisten (`list_keys`/`async_list_keys`); keine globale Datenfreigabe oder automatische Modulaktivierung.
- Gemeinsamer Konfigurationsspeicher unterstützt konsistente Mehrdokumentlesung (`get_many`/`async_get_many`, bis 128 benannte Schlüssel) innerhalb eines Projekt-/Modulbereichs; kein Ersatz für noch offene Messhistorien.
- Zuerst Anlage, dann Anschluss und Messgerät: [PROJECT_SCHEMA_V2_DRAFT.md](PROJECT_SCHEMA_V2_DRAFT.md). Entwicklungsmodell und explizite Migrationsvorschau geprüft; JS-Struktur-/Migrationsvertrag und gemeinsamer JSON-Grenzvertrag geprüft; expliziter Persistenzwechsel mit Originalerhalt und versionsbewusste HA-Speicherung implementiert. Die Format-2-Ansicht führt bereits durch Anlage und Netzanschluss. Bestehende Projekte können nach Vorschau und Bestätigung umgestellt werden. Die geführte Netzmessung unterstützt vorhandene und neue Gesamtwirkleistungskanäle. Messquellen lassen sich in der Ansicht konfigurieren. Gespeicherte Kanäle lassen sich ausdrücklich mit einem Testwert prüfen. Der Modbus-Lesepfad ist mit synthetischen Registerantworten geprüft. Die Quellenprüfung berücksichtigt die Registerbreite bereits beim Import. Eine ausdrücklich gewählte synthetische Registerantwort lässt sich jetzt im vorhandenen Testformular prüfen; die visuelle Desktop-/Mobilabnahme wurde am 17.11.2026 im wieder verfügbaren In-App-Browser abgeschlossen. Reale Leseprüfung und Geräteparameter bleiben weitere Schritte.
- Zentrale Datenspeicherung im Grundmodul: [CENTRAL_STORAGE.md](CENTRAL_STORAGE.md). HA-Projektablage seit 0.5.0 an SQLite angeschlossen; ausdrücklicher asynchroner Konfigurationszugang für Fachmodule implementiert; überschreibungsfreie konsistente Sicherung als Kern-API implementiert; automatische Aktivierung, Historien und Sicherungs-/Restore-Bedienung noch offen.
- Grundmodul und eigene Prognosemodule: [MODULE_KERNEL.md](MODULE_KERNEL.md). Basisfunktionen und ausdrückliche Fachmodulregistrierung mit gemeinsamem Datenbankkontext in HA angebunden; konkrete Prognose-/Fachverträge, automatische Aktivierung und Provider noch offen.
- Gemeinsame Grundfunktionen/Datenfluss: [SYSTEM_LOGIC.md](SYSTEM_LOGIC.md). Zentrale TCP-/Gatewayverwaltung, lesendes RTU-over-TCP und Profil-Lesevertrag implementiert; zentraler Besitzer an HA-Lebensdauer und interne ausdrückliche Register-/Messstellenlesung angebunden; Bedienoberfläche, physische Gatewayprüfung und weitere Transportarten offen.
- MQTT: Reine Bindung ausdrücklich gelieferter JSON-Leistungsnachrichten mit Herkunft und Zeitqualität vorbereitet; zusätzlicher verbindungsgebundener Einstieg prüft den gespeicherten Geräte-/Loggerweg vor der Payload-Verarbeitung ([MQTT_MEASUREMENT_BINDING.md](MQTT_MEASUREMENT_BINDING.md)). UTF-8-Prüfung umfasst auch durch JSON-Escapes erzeugte Zeichen. Brokerverbindung, Abonnements und HA-Einrichtung weiterhin offen. Noch nicht im HACS-Release 0.6.0.
- Vorhandene HA-Entitäten und Node-RED-Flows inventarisieren, ohne Zugangsdaten ins Repository zu übernehmen.
- Reiner Adapter für ausdrücklich übergebene HA-Leistungszustände implementiert: gespeicherte Entität/Einheit und Zeitqualität prüfen. Zustandsabruf, Ereignisabonnement und automatische Übernahme bleiben offen; noch nicht im HACS-Release 0.6.0.
- Vorzeichen/Einheiten und Messstellenbilanz Eastron/Janitza abgleichen.
- Berechnungsnachweise von Leistungswerten bleiben auch bei später veränderten Eingabe-Formellisten unverändert. Tatsächliche Messabdeckung und Gerätezuordnung müssen weiterhin belegt werden.
- Reine Laufzeitprüfung von Messwertalter, Originalmesszeit, Quellenherkunft und Ableitungen sowie explizite Einzelmessstellenbindung an übergebene Rohwerte umgesetzt. Automatische Quellenidentität, elektrische Abdeckung und lesende Adapteranbindung noch offen. Siehe [RUNTIME_METERING.md](RUNTIME_METERING.md).
- Verfügbarkeit der Preisquellen einschließlich Zeitumstellung und verzögerter Folgetagsveröffentlichung weiter überwachen und einen geeigneten produktiven Datenanbieter festlegen.
- HTTP-Preis-JSON wird vor dem Cache auf eindeutige Schlüssel, endliche Zahlen, Unicode und begrenzte Tiefe geprüft; ungültige Antworten werden nicht als Preise übernommen. Produktive Anbieter-/Vertragsklärung bleibt offen.
- Preiszuordnung weist auf Null gerundete Prognosedauern und numerisch nicht darstellbare direkte Preiswerte als Eingabefehler ab. Positive darstellbare Teilintervalle bleiben unterstützt.
- Separate tatsächliche Bezugs- und Einspeiseverträge abbilden.
- Numerische Grenzen der Kostenrechnung geprüft: nicht darstellbare abgeleitete Kosten/Energien werden abgewiesen; keine unendlichen Ergebnisse oder stille Unterlauf-Nullen. Reale Vertrags-/Lebensdauerdaten bleiben erforderlich.
- PV-/Wetterprognose anbinden; historische Lastmessungen importieren.
- Reiner Normalisierer für gelieferte historische 15-Minuten-Lastmittelwerte in W/kW samt Quellenkennung implementiert. Übergabe an bestehenden Rücktest geprüft; produktive Provider-/Datenbank- und GUI-Anbindung bleiben offen.
- Ausdrücklich lokaler Datei-Rücktest als Entwicklerwerkzeug implementiert: [LOAD_FORECAST_CHECK.md](LOAD_FORECAST_CHECK.md). Strenges begrenztes JSON, vollständige gleiche Zielkohorte, Modell-/Baseline-Fehler und UTC-Ausgabe. Kein HACS-Importdialog, aktive Planung oder produktiver Datenanbieter.
- Prognose-Eingabevertrag prüft numerische Typen ohne Boolean und eine ausdrückliche lokale Zeitzone; kein stiller Host-Zeitzonen-Fallback. Reale Quelldaten und Provideranbindung bleiben offen.
- Rollierender Offline-Rücktest mit Einzelprognosen, MAE/Bias und vollständiger Istabdeckung implementiert (`forecasting.backtest_load_forecast`). `compare_load_forecast` ergänzt eine einfache Persistenz-Baseline genau 168 Stunden zuvor mit identischen Zielintervallen. Reale historische Daten und Nachweis tatsächlicher Prognosegüte bleiben offen. Jeder Zielbeginn ist eigener Wissensstand; keine automatische Planung, Modellauswahl oder Datenerfassung.
- Numerische Stabilität der historischen Lastprognose: Altersgewichte relativ zur neuesten passenden Messung normalisiert, damit kurze Halbwertszeiten nicht alle Gewichte auslöschen. Regressionsfälle synthetisch geprüft; keine Aussage zur realen Prognosegüte.
- Historische Ortszeiten werden pro Prognoseaufruf einmal umgerechnet und für alle Zielintervalle nach Uhrzeit gruppiert. Deterministische Aufrufzählung geprüft; Ressourcenmessung auf tatsächlicher Raspberry-Pi-Hardware weiterhin offen.

## 0.3 bis 0.5 — Projektverwaltung und native HA-Oberfläche

- Ab 0.5.1 ruhige Projektübersicht: ein nächster Schritt für leere Projekte; seltene Aktionen und Formulare werden gezielt geöffnet.
- Umgesetzt: HA-Seitenleisteneintrag „Energiemanager“, dauerhaft gespeichertes Projekt, Basisformulare für Netzanschlüsse, Bereiche, Verbindungen und Geräte; Import/Export und getrennte Strukturansichten.
- Offen: durchgehend geführte Messquellen-Zuordnung, Kostenmodell und aktive Planung in dieser Oberfläche integrieren.
- Geräteprofile mit Quellen, Firmware und nachgewiesenen Fähigkeiten.
- Mehrere Speicher, getrennte Reserveziele und Anschlussleistungsgrenzen.
- 1-kW-Viertelstundenfehler im bisherigen endlichen Modell mit zusätzlichen Kandidatenzuständen korrigiert; allgemeine kontinuierliche Genauigkeit und Raspberry-Pi-Ressourcennachweis bleiben offen. Siehe [SMALL_POWER_PLANNING.md](SMALL_POWER_PLANNING.md).
- Sensitivitätsvergleich verschiedener Kapazitäten, SOC-Fenster und Kostenannahmen.
- Automatisch geplante Restenergieziele und Szenarien bei Prognoseunsicherheit.

## Später, erst nach gesonderter Freigabe — begrenzter Regelbetrieb

- Ein getesteter Solis/BSE-Adapter oder dokumentierte Node-RED-Befehlsschnittstelle.
- Vor Freigabe: Lesen, kleine Leistungsbefehle, Vorzeichen, Grenzen und Ausfallverhalten an der Testanlage nachweisen.
- Frische Netzbilanz, BMS-Grenzen, Stellrampen, Mindesthaltezeiten und Abweichung zwischen Plan und Ist.
- Definierter Rückfall bei HA-Neustart, Kommunikationsausfall, falschen Preisen und Messausfall.
- Erst anschließend automatische Aktorfreigabe; keine zweite konkurrierende Steuerung.

## Später

Heizstäbe, Wallboxen und flexible Verbraucher; zusätzliche Geräteadapter; nichtlineare Wirkungsgrade; belegte Alterungskennlinien; robuste/stochastische Planung; Vergleich tatsächlicher Einsparung mit fairen Gegenfällen. Diese Punkte sind Entwurf, keine bereits vorhandenen Funktionen.
