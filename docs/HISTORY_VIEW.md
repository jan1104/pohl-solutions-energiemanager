# Messhistorie – Entwicklungsentwurf

Die Ansicht liegt auf `feat/history-view-draft`. Sie ist vor der visuellen Desktop-/Mobilabnahme weder für Main noch für ein HACS-Release freigegeben. Der Entwicklungszweig dient der Versionssicherung, Codeprüfung und GitHub-CI; automatische Tests ersetzen keine visuelle Prüfung. Die bisherigen Browserprüfversuche wurden durch die fehlende Unterstützung der Browser-URL-Prüfung beendet.

## Bedienung

Der zusätzliche Bereich „Messhistorie“ verwendet ausschließlich das gespeicherte Projekt. Offene Bearbeitungen blockieren Abrufe. „Historienablage vorbereiten“ ruft den gesonderten Administrator-Befehl ausdrücklich auf; dies installiert beziehungsweise prüft die Ablage und archiviert den Projektstand. Es startet keine Erfassung.

Messkanal und Zeitraum werden ausgewählt, danach lädt „Werte laden“ eine begrenzte Seite. Zeitangaben werden aus der lokalen Browserzeit in ausdrückliche ISO-Zeitpunkte umgewandelt. Weitere Seiten sind nur für dieselbe Auswahl verfügbar; höchstens 512 Punkte werden dargestellt. Ein Fortsetzungscursor garantiert keine weitere Aufzeichnung. Eine leere Ablage zeigt einen Hinweis statt Beispieldaten.

Das Diagramm zeigt Einzelpunkte nach Aufzeichnungszeit ohne Verbindungslinien oder Intervallmittel. Die Tabelle enthält Messzeit, Leistung, Qualität und Quelle; Empfangszeit, Datensatzkennung und Konfigurationsrevision sind aufklappbar. Fehlende Leistung bleibt fehlend, Null und negative Werte bleiben erhalten. Große endliche Leistungen erhalten eine kompakte Zahlendarstellung und überlaufsichere Diagrammkoordinaten.

Die HA-Bridge akzeptiert ausschließlich die beiden bestehenden Historienbefehle. Sie prüft Projekt/SHA, Zeitbereich, Begrenzung, Mikrosekundenordnung, Cursor und Qualität. Backendfehler werden bereinigt, unbekannte Antwortfelder entfernt. Veraltete Antworten nach Entwurfs-, Filter- oder Revisionsänderungen werden verworfen. Es gibt keinen Zustandsabruf, Timer, Gerätezugriff oder Schreibbefehl für Messpunkte.

## Automatische Prüfung des Entwurfs

Am 11.12.2026 lokal erfolgreich: 98 JavaScript-Tests, 984 Python-Tests und 42 Untertests, Ruff, JavaScript-Syntax und Diff-Prüfung. Ein Windows-Symlink-Test ist wegen fehlender Systemunterstützung übersprungen. Preview und paketierte Projektdateien sind synchronisiert. Die echte HA-Laufzeitprüfung wird zusätzlich auf GitHub ausgeführt; ein erfolgreicher Lauf ist keine visuelle Abnahme.

## Noch ausstehende visuelle Abnahme

- Desktop: leerer Zustand, ausdrückliche Vorbereitung, geladene Werte und Fehler/Rückkehr prüfen.
- Schmale Ansicht: Bedienelemente, Tab-Navigation, Diagramm und die innerhalb ihres Bereichs scrollbare Tabelle prüfen; kein verdeckter Hauptinhalt.
- Synthetische negative, Null- und fehlende Werte sowie Quellen-/Qualitätstexte kontrollieren.
- Prüfen, dass weder Tabwechsel noch Filterwechsel selbst einen Abruf oder eine Vorbereitung auslösen.

Der ignorierte lokale Harness `work/serve-history-qa.py` enthält nur synthetische Daten und dient genau dieser Abnahme. Eine reale HA-Installation, Gerätekompatibilität oder Prognosegüte wird daraus nicht abgeleitet. Nach bestandener Abnahme können Ergebnisse dokumentiert und der Entwurf ausdrücklich zur Übernahme bereitgestellt werden.
