# Laufzeit der GitHub-Actions-Helfer

Am 06.12.2026 wurde im erfolgreichen Referenzlauf [47531112556](https://github.com/jan1104/pohl-solutions-energiemanager/actions/runs/47531112556) die Warnung bestätigt: Checkout v4 und Setup Node v4 deklarieren Node 20 und werden vom Runner auf Node 24 umgeleitet. Setup Python v5 verwendet ebenfalls die alte Helferlaufzeit.

Die drei Helfer verwenden nun jeweils Version 6 mit deklarierter Node-24-Laufzeit. Quellen sind die offiziellen Definitionen für [Checkout](https://github.com/actions/checkout/blob/v6/action.yml), [Setup Node](https://github.com/actions/setup-node/blob/v6/action.yml) und [Setup Python](https://github.com/actions/setup-python/blob/v6/action.yml). Der beobachtete GitHub-Runner 2.338.2 erfüllt die dokumentierten Mindestanforderungen. Eine Übernahme auf ältere selbst betriebene Runner wäre gesondert zu prüfen.

Die Testprogramme bleiben auf Node 22 beziehungsweise Python 3.13; Home Assistant bleibt auf 2026.1.0 festgelegt. Automatisches npm-Caching wird ausdrücklich deaktiviert, da der bisherige Workflow keines verwendet. pip-Caching und die vorhandenen Prüfkommandos bleiben bestehen. Diese Änderung betrifft nur die CI-Helfer, kein HACS-Release oder Deployment.

Die offene Historienoberfläche gehört nicht zu diesem Schritt. Ihre Arbeitskopie bleibt bis zur visuellen Abnahme uncommittet. Die eigentliche Abnahme dieser Workflowänderung erfolgt mit allen drei Jobs auf GitHub; lokale Produkttests ersetzen keine Ausführung der Actions.
