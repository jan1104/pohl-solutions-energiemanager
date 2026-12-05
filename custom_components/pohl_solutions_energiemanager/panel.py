"""Native HA sidebar panel and admin-only project configuration WebSockets."""

import asyncio
from datetime import datetime
from pathlib import Path
import sqlite3

import voluptuous as vol
from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant

from .base_runtime import DATA_BASE_RUNTIME
from .const import DOMAIN, VERSION
from .project_store import DATA_PROJECT_STORE, ProjectConflictError

PANEL_URL = "pohl-energiemanager"
STATIC_URL = "/pohl-energy-assets"
DATA_STATIC = f"{DOMAIN}_static_registered"
DATA_WEBSOCKETS = f"{DOMAIN}_websockets_registered"
DATA_PANEL = f"{DOMAIN}_panel_registered"


async def async_setup_panel(hass: HomeAssistant) -> None:
    """Register static routes/commands once; recreate the sidebar on reload."""
    if not hass.data.get(DATA_STATIC):
        await hass.http.async_register_static_paths([
            StaticPathConfig(STATIC_URL, str(Path(__file__).parent / "frontend"), False),
        ])
        hass.data[DATA_STATIC] = True
    if not hass.data.get(DATA_WEBSOCKETS):
        websocket_api.async_register_command(hass, ws_project_get)
        websocket_api.async_register_command(hass, ws_project_set)
        websocket_api.async_register_command(hass, ws_project_migration_preview)
        websocket_api.async_register_command(hass, ws_project_migrate)
        websocket_api.async_register_command(hass, ws_simulate_measurement)
        websocket_api.async_register_command(hass, ws_system_get)
        websocket_api.async_register_command(hass, ws_history_read)
        websocket_api.async_register_command(hass, ws_history_prepare)
        hass.data[DATA_WEBSOCKETS] = True
    if not hass.data.get(DATA_PANEL):
        previous = hass.data.get(frontend.DATA_PANELS, {}).get(PANEL_URL)
        try:
            await panel_custom.async_register_panel(
                hass, PANEL_URL, "pohl-energy-manager-panel",
                sidebar_title="Energiemanager", sidebar_icon="mdi:lightning-bolt",
                module_url=f"{STATIC_URL}/pohl-panel.js?v={VERSION}",
                require_admin=True, config_panel_domain=DOMAIN,
            )
        except (Exception, asyncio.CancelledError):
            current = hass.data.get(frontend.DATA_PANELS, {}).get(PANEL_URL)
            # Only remove a newly created panel whose own component/module match.
            # Never remove a pre-existing panel that caused the name conflict.
            custom = current.config.get("_panel_custom", {}) if current and current.config else {}
            if previous is None and custom.get("name") == "pohl-energy-manager-panel" and custom.get("module_url") == f"{STATIC_URL}/pohl-panel.js?v={VERSION}":
                frontend.async_remove_panel(hass, PANEL_URL)
            raise
        hass.data[DATA_PANEL] = True


def async_remove_panel(hass: HomeAssistant) -> None:
    """Keep static routes and WS handlers; both are safe across entry reloads."""
    if hass.data.pop(DATA_PANEL, False):
        frontend.async_remove_panel(hass, PANEL_URL)


def _loaded_store(hass, connection, message_id):
    if not hass.data.get(DOMAIN) or DATA_PROJECT_STORE not in hass.data:
        connection.send_error(message_id, "not_loaded", "Der Energiemanager ist nicht geladen.")
        return None
    return hass.data[DATA_PROJECT_STORE]


@websocket_api.websocket_command({vol.Required("type"): "pohl_energy/project/get"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_project_get(hass, connection, msg):
    store = _loaded_store(hass, connection, msg["id"])
    if store is not None:
        connection.send_result(msg["id"], store.snapshot())


@websocket_api.websocket_command({vol.Required("type"): "pohl_energy/system/get"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_system_get(hass, connection, msg):
    async with hass.data.setdefault(f"{DOMAIN}_setup_lock", asyncio.Lock()):
        store = _loaded_store(hass, connection, msg["id"])
        if store is None:
            return
        runtime = hass.data.get(DATA_BASE_RUNTIME)
        if runtime is None:
            connection.send_error(msg["id"], "not_loaded", "Das Grundmodul ist nicht geladen.")
            return
        connection.send_result(msg["id"], await runtime.async_system_status())


@websocket_api.websocket_command({
    vol.Required("type"): "pohl_energy/history/prepare",
    vol.Required("expected_revision"): vol.Match(r"[0-9a-f]{64}\Z"),
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_history_prepare(hass, connection, msg):
    """Explicitly install/check history and archive this project, never devices."""
    async with hass.data.setdefault(f"{DOMAIN}_setup_lock", asyncio.Lock()):
        store = _loaded_store(hass, connection, msg["id"])
        if store is None:
            return
        runtime = hass.data.get(DATA_BASE_RUNTIME)
        if runtime is None:
            connection.send_error(msg["id"], "not_loaded", "Das Grundmodul ist nicht geladen.")
            return
        try:
            result = await runtime.async_prepare_history(expected_revision=msg["expected_revision"])
        except ProjectConflictError:
            connection.send_error(msg["id"], "conflict", "Projektstand vor der Historienvorbereitung aktualisieren.")
        except ValueError:
            connection.send_error(msg["id"], "invalid_history_request",
                                  "Historie konnte für den gespeicherten Projektstand nicht vorbereitet werden.")
        except (OSError, sqlite3.Error):
            connection.send_error(msg["id"], "storage_error", "Historie konnte nicht vorbereitet werden.")
        except RuntimeError:
            connection.send_error(msg["id"], "not_loaded", "Das Grundmodul ist nicht geladen.")
        else:
            connection.send_result(msg["id"], result)


@websocket_api.websocket_command({
    vol.Required("type"): "pohl_energy/history/read",
    vol.Required("expected_revision"): vol.Match(r"[0-9a-f]{64}\Z"),
    vol.Required("grid_id"): vol.Match(r"[A-Za-z0-9_.-]{1,128}\Z"),
    vol.Required("channel_id"): vol.Match(r"[A-Za-z0-9_.-]{1,128}\Z"),
    vol.Required("start"): vol.All(str, vol.Length(min=1, max=64)),
    vol.Required("end"): vol.All(str, vol.Length(min=1, max=64)),
    vol.Optional("limit", default=256): int,
    vol.Optional("after"): {
        vol.Required("recorded_at"): vol.All(str, vol.Length(min=1, max=64)),
        vol.Required("record_id"): vol.Match(r"[A-Za-z0-9_.-]{1,128}\Z"),
    },
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_history_read(hass, connection, msg):
    """Read one prepared history page; never install, capture or open devices."""
    async with hass.data.setdefault(f"{DOMAIN}_setup_lock", asyncio.Lock()):
        store = _loaded_store(hass, connection, msg["id"])
        if store is None:
            return
        runtime = hass.data.get(DATA_BASE_RUNTIME)
        if runtime is None:
            connection.send_error(msg["id"], "not_loaded", "Das Grundmodul ist nicht geladen.")
            return
        try:
            cursor = msg.get("after")
            after = (datetime.fromisoformat(cursor["recorded_at"]), cursor["record_id"]) if cursor else None
            samples = await runtime.async_read_history(
                msg["grid_id"], msg["channel_id"], expected_revision=msg["expected_revision"],
                start=datetime.fromisoformat(msg["start"]), end=datetime.fromisoformat(msg["end"]),
                limit=msg["limit"], after=after)
        except ProjectConflictError:
            connection.send_error(msg["id"], "conflict", "Projektstand vor der Historienabfrage aktualisieren.")
        except ValueError:
            connection.send_error(msg["id"], "invalid_history_request",
                                  "Historie muss vorbereitet und die Anfrage mit gültigen Daten vereinbar sein.")
        except (OSError, sqlite3.Error):
            connection.send_error(msg["id"], "storage_error", "Historie konnte nicht gelesen werden.")
        except RuntimeError:
            connection.send_error(msg["id"], "not_loaded", "Das Grundmodul ist nicht geladen.")
        else:
            def stamp(value):
                return value.isoformat(timespec="microseconds") if value is not None else None

            rows = [{
                "record_id": s.record_id, "project_id": s.project_id, "grid_id": s.grid_id,
                "measurement_id": s.measurement_id, "channel_id": s.channel_id,
                "source_id": s.source_id, "project_revision": s.project_revision,
                "recorded_at": stamp(s.recorded_at), "measured_at": stamp(s.measured_at),
                "received_at": stamp(s.received_at), "power_kw": s.power_kw, "issues": list(s.issues),
            } for s in samples]
            # A full page permits continuation, but does not prove another row exists.
            after = {"recorded_at": rows[-1]["recorded_at"], "record_id": rows[-1]["record_id"]} if len(rows) == msg["limit"] else None
            connection.send_result(msg["id"], {
                "schema_version": 1, "project_id": store.project_id, "revision": msg["expected_revision"],
                "unit": "kW", "time_basis": "recorded_at", "samples": rows, "next_after": after,
            })


@websocket_api.websocket_command({
    vol.Required("type"): "pohl_energy/project/set",
    vol.Required("project_json"): str,
    vol.Required("expected_revision"): str,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_project_set(hass, connection, msg):
    # A configuration save must finish before unload swaps out its Store.
    async with hass.data.setdefault(f"{DOMAIN}_setup_lock", asyncio.Lock()):
        store = _loaded_store(hass, connection, msg["id"])
        if store is None:
            return
        try:
            await store.async_import(msg["project_json"], expected_revision=msg["expected_revision"])
        except ProjectConflictError as err:
            connection.send_error(msg["id"], "conflict", str(err))
        except ValueError as err:
            connection.send_error(msg["id"], "invalid_project", str(err))
        except OSError:
            connection.send_error(msg["id"], "storage_error", "Projekt konnte nicht dauerhaft gespeichert werden.")
        else:
            connection.send_result(msg["id"], store.snapshot())


async def _async_migration_response(hass, connection, msg, *, commit):
    async with hass.data.setdefault(f"{DOMAIN}_setup_lock", asyncio.Lock()):
        store = _loaded_store(hass, connection, msg["id"])
        if store is None:
            return
        try:
            if commit:
                result = await store.async_migrate_project(msg["expected_revision"], msg["source_revision"])
            else:
                result = await store.async_migration_preview(msg["expected_revision"])
        except ProjectConflictError as err:
            connection.send_error(msg["id"], "conflict", str(err))
        except ValueError as err:
            connection.send_error(msg["id"], "invalid_project", str(err))
        except OSError:
            connection.send_error(msg["id"], "storage_error", "Projektformat konnte nicht verarbeitet werden.")
        else:
            connection.send_result(msg["id"], result)


@websocket_api.websocket_command({
    vol.Required("type"): "pohl_energy/project/migration_preview",
    vol.Required("expected_revision"): vol.Match(r"[0-9a-f]{64}\Z"),
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_project_migration_preview(hass, connection, msg):
    await _async_migration_response(hass, connection, msg, commit=False)


@websocket_api.websocket_command({
    vol.Required("type"): "pohl_energy/project/migrate",
    vol.Required("expected_revision"): vol.Match(r"[0-9a-f]{64}\Z"),
    vol.Required("source_revision"): vol.All(int, vol.Range(min=1, max=2**53 - 1)),
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_project_migrate(hass, connection, msg):
    await _async_migration_response(hass, connection, msg, commit=True)


@websocket_api.websocket_command({
    vol.Required("type"): "pohl_energy/project/simulate_measurement",
    vol.Required("expected_revision"): vol.Match(r"[0-9a-f]{64}\Z"),
    vol.Required("measurement_id"): vol.Match(r"[a-zA-Z0-9_-]{1,80}\Z"),
    vol.Optional("raw_value"): vol.Any(int, float),
    vol.Optional("registers"): vol.All(vol.Length(min=1, max=2), [vol.All(int, vol.Range(min=0, max=65535))]),
    vol.Optional("byte_order"): vol.In(("big", "little")),
    vol.Optional("word_order"): vol.In(("big", "little")),
    vol.Required("polarity"): vol.All(int, vol.In((-1, 1))),
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_simulate_measurement(hass, connection, msg):
    async with hass.data.setdefault(f"{DOMAIN}_setup_lock", asyncio.Lock()):
        store = _loaded_store(hass, connection, msg["id"])
        if store is None:
            return
        try:
            raw, registers = "raw_value" in msg, "registers" in msg
            if raw == registers:
                raise ValueError("Entweder einen Testwert oder Registerwerte angeben.")
            if raw:
                if "byte_order" in msg or "word_order" in msg:
                    raise ValueError("Reihenfolge nur für Registerwerte angeben.")
                result = await store.async_simulate_measurement(
                    msg["expected_revision"], msg["measurement_id"], msg["raw_value"], msg["polarity"],
                )
            else:
                result = await store.async_simulate_registers(
                    msg["expected_revision"], msg["measurement_id"], msg["registers"],
                    msg.get("byte_order"), msg.get("word_order"), msg["polarity"],
                )
        except ProjectConflictError as err:
            connection.send_error(msg["id"], "conflict", str(err))
        except ValueError as err:
            connection.send_error(msg["id"], "invalid_project", str(err))
        except OSError:
            connection.send_error(msg["id"], "storage_error", "Gespeichertes Projekt konnte nicht gelesen werden.")
        else:
            connection.send_result(msg["id"], result)
