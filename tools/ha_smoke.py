"""Run against real Home Assistant on Linux CI, never against a user instance."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging
from math import isclose
import sqlite3
from pathlib import Path
import sys
import tempfile
from types import MappingProxyType
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


async def seed_v1_project(hass, name, project_id):
    """Explicit old-version fixture; ordinary integration setup now creates v2."""
    from custom_components.pohl_solutions_energiemanager.const import DOMAIN
    from custom_components.pohl_solutions_energiemanager.core.storage import SQLiteStorage

    fixture = {"format": "pohl-energy-project", "schema_version": 1,
               "id": project_id, "name": name, "mode": "planning_only",
               "grids": [], "areas": [], "nodes": [], "connections": [],
               "devices": [], "channels": [], "measurements": [], "settings": {}}
    path = Path(hass.config.path(".storage", f"{DOMAIN}.sqlite3"))

    def seed():
        path.parent.mkdir(parents=True, exist_ok=True)
        repository = SQLiteStorage(path)
        repository.initialize()
        namespace = repository.for_module("global", "project", schema_version=1)
        namespace.put("active", fixture, expected_revision=None)

    await hass.async_add_executor_job(seed)
    return fixture


def assert_cached_project_revision(store):
    """Count hash calls rather than inventing timing/resource benchmarks."""
    from hashlib import sha256
    from custom_components.pohl_solutions_energiemanager import project_store

    exported = store.export()
    project = json.loads(exported["project_json"]) if exported["project_json"] is not None else None
    canonical = json.dumps(project, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    expected = sha256(canonical.encode("utf-8")).hexdigest()
    if project is not None:
        v2 = project["schema_version"] == 2
        export = project_store.export_project_v2_json if v2 else project_store.export_project_json
        summarize = project_store.project_summary_v2 if v2 else project_store.project_summary
        assert exported["project_json"] == export(project)
        assert store.status()["summary"] == summarize(project)
    forbidden = {name: Mock(side_effect=AssertionError("Unchanged snapshot was rebuilt")) for name in (
        "_project_revision", "export_project_json", "export_project_v2_json",
        "project_summary", "project_summary_v2")}
    with patch.multiple(project_store, **forbidden):
        for _ in range(1000):
            assert store.revision == expected
        for _ in range(3):
            assert store.status()["revision"] == store.export()["revision"] == store.snapshot()["revision"] == expected
    if project is not None:
        project["name"] = "Only a parsed export changed"
        status = store.status()
        original_summary = json.loads(json.dumps(store.status()["summary"]))
        status["summary"]["name"] = "Only a returned summary changed"
        status["summary"]["counts"]["devices"] = -1
        status["summary"]["warnings"].append("Only a returned warning changed")
        if "issues" in status["summary"]:
            if status["summary"]["issues"]:
                status["summary"]["issues"][0]["code"] = "Only a returned issue changed"
            status["summary"]["issues"].append({"code": "synthetic_returned_issue"})
        assert store.status()["summary"] == original_summary
        assert store.revision == expected


async def revision_cache_checks(hass):
    """Exercise every normal snapshot adoption path against real HA/SQLite."""
    from custom_components.pohl_solutions_energiemanager.core.project_v2 import migrate_project_v1_to_v2
    from custom_components.pohl_solutions_energiemanager.project_store import ProjectConflictError, ProjectStore

    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))):
            store = ProjectStore(hass)
            assert_cached_project_revision(store)
            await store.async_load()
            assert_cached_project_revision(store)
            await store.async_ensure_project("Cached project", "cached-project")
            assert_cached_project_revision(store)
            initial = store.revision
            project = json.loads(store.export()["project_json"])
            project["settings"] = {"synthetic_large_text": "abcdef" * 20000}
            await store.async_import(json.dumps(project), expected_revision=initial)
            assert store.revision != initial
            assert_cached_project_revision(store)
            peer = ProjectStore(hass)
            await peer.async_load()
            obsolete = peer.revision
            project["name"] = "Changed by first writer"
            await store.async_import(json.dumps(project), expected_revision=store.revision)
            try:
                await peer.async_import(json.dumps(project), expected_revision=obsolete)
            except ProjectConflictError:
                pass
            else:
                raise AssertionError("Competing write did not reload current revision")
            assert peer.revision == store.revision
            assert_cached_project_revision(peer)
            fixture = migrate_project_v1_to_v2(json.loads((ROOT / "examples/simple-project.json").read_text(encoding="utf-8")))
            fixture["channels"][0]["source"] = {"kind": "ha", "entity_id": "sensor.synthetic_power"}
            await store.async_import(json.dumps(fixture), expected_revision=store.revision)
            try:
                await peer.async_simulate_measurement(peer.revision, "grid_primary", 5, 1)
            except ProjectConflictError:
                pass
            else:
                raise AssertionError("Simulation did not refresh a changed snapshot")
            assert peer.revision == store.revision
            assert_cached_project_revision(peer)
            result = await peer.async_simulate_measurement(peer.revision, "grid_primary", 5, 1)
            assert result["simulated"] and result["kw"] == 5
            assert_cached_project_revision(peer)


async def project_history_context_checks(hass):
    """Only an explicit revision-bound request installs optional history storage."""
    from threading import Event

    from custom_components.pohl_solutions_energiemanager.const import DOMAIN
    from custom_components.pohl_solutions_energiemanager.core.history import PowerHistorySample
    from custom_components.pohl_solutions_energiemanager.core.history_context import AsyncPowerHistory
    from custom_components.pohl_solutions_energiemanager.core.history_storage import PowerHistoryStorage
    from custom_components.pohl_solutions_energiemanager.core.project_v2 import migrate_project_v1_to_v2
    from custom_components.pohl_solutions_energiemanager.core.storage import SQLiteStorage
    from custom_components.pohl_solutions_energiemanager.project_store import ProjectConflictError, ProjectStore

    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        database = root / ".storage" / f"{DOMAIN}.sqlite3"

        def history_objects():
            if not database.exists():
                return []
            with sqlite3.connect(database) as connection:
                return connection.execute(
                    "SELECT name FROM sqlite_master WHERE name LIKE 'power_history_%' ORDER BY name"
                ).fetchall()

        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))):
            store = ProjectStore(hass)
            assert await hass.async_add_executor_job(history_objects) == []
            for loaded in (False, True):
                if loaded:
                    await store.async_load()
                    store.status()
                    await store.async_storage_health()
                try:
                    await store.async_history_context(expected_revision=store.revision)
                except RuntimeError:
                    pass
                else:
                    raise AssertionError("History accepted an unsaved project")
                assert await hass.async_add_executor_job(history_objects) == []

            # Saving/importing configuration alone must not activate history.
            await store.async_ensure_project("Synthetic history fixture", "history-fixture")
            fixture = migrate_project_v1_to_v2(json.loads(
                (ROOT / "examples/simple-project.json").read_text(encoding="utf-8")))
            await store.async_import(json.dumps(fixture), expected_revision=store.revision)
            before = store.snapshot()
            revision = store.revision
            store.status()
            await store.async_storage_health()
            assert await hass.async_add_executor_job(history_objects) == []
            try:
                await store.async_history_context(expected_revision="0" * 64)
            except ProjectConflictError:
                pass
            else:
                raise AssertionError("History accepted an obsolete content revision")
            assert await hass.async_add_executor_job(history_objects) == []

            with patch.object(PowerHistoryStorage, "archive_project",
                              side_effect=sqlite3.OperationalError("Synthetic archive failure")):
                try:
                    await store.async_history_context(expected_revision=revision)
                except sqlite3.OperationalError:
                    pass
                else:
                    raise AssertionError("History preparation hid an archive failure")
            assert store.snapshot() == before
            # Installation is optional but durable; an archive failure remains retryable.
            assert await hass.async_add_executor_job(history_objects)

            context = await store.async_history_context(expected_revision=revision)
            assert isinstance(context, AsyncPowerHistory)
            assert context.project_id == fixture["id"]
            assert context._handle._storage is store._repository
            assert await context.async_get_project(revision) == fixture
            assert await hass.async_add_executor_job(history_objects)
            assert store.snapshot() == before

            recorded = datetime(2026, 1, 1, tzinfo=timezone.utc)
            sample = PowerHistorySample(
                "synthetic_quality_point", fixture["id"], "grid_main", "grid_primary",
                "power_grid", "synthetic_unconfigured_source", revision, recorded,
                None, None, None, ("source_unconfigured",))
            assert await context.async_append_samples(revision, [sample]) == 1
            assert await context.async_read_samples(
                "grid_main", "power_grid", start=recorded,
                end=recorded + timedelta(seconds=1)) == (sample,)
            assert store.snapshot() == before

            def persisted_state():
                repository = SQLiteStorage(database)
                namespace = repository.for_module("global", "project", schema_version=2)
                active = namespace.get("active")
                with sqlite3.connect(database) as connection:
                    marker = connection.execute("SELECT * FROM power_history_meta").fetchall()
                    archives = connection.execute("SELECT COUNT(*) FROM power_history_revisions").fetchone()[0]
                return active.data, marker, archives

            assert await hass.async_add_executor_job(persisted_state) == (fixture, [(1, 1)], 1)
            reopened = ProjectStore(hass)
            await reopened.async_load()
            assert reopened.snapshot() == before
            again = await reopened.async_history_context(expected_revision=revision)
            assert again.project_id == context.project_id
            assert await again.async_get_project(revision) == fixture
            assert await again.async_append_samples(revision, [sample]) == 0
            assert await hass.async_add_executor_job(persisted_state) == (fixture, [(1, 1)], 1)
            assert reopened.snapshot() == before

            entered, release = Event(), Event()
            original_archive = PowerHistoryStorage.archive_project

            def gated_archive(handle, project):
                entered.set()
                if not release.wait(5):
                    raise AssertionError("History cancellation fixture was not released")
                return original_archive(handle, project)

            with patch.object(PowerHistoryStorage, "archive_project", gated_archive):
                preparing = asyncio.create_task(store.async_history_context(expected_revision=revision))
                try:
                    assert await hass.async_add_executor_job(entered.wait, 5)
                    for _ in range(2):
                        preparing.cancel()
                        await asyncio.sleep(0)
                        assert store._lock.locked() and not preparing.done()
                finally:
                    release.set()
                    try:
                        await preparing
                    except asyncio.CancelledError:
                        pass
            assert not store._lock.locked()
            assert store.snapshot() == before
            assert await hass.async_add_executor_job(persisted_state) == (fixture, [(1, 1)], 1)

    # A saved empty project is valid; missing project and empty project differ.
    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))):
            empty = ProjectStore(hass)
            await empty.async_load()
            await empty.async_ensure_project("Synthetic empty history", "empty-history")
            before = empty.snapshot()
            context = await empty.async_history_context(expected_revision=empty.revision)
            assert context.project_id == "empty-history"
            assert await context.async_get_project(empty.revision) == json.loads(before["project_json"])
            assert empty.snapshot() == before


async def runtime_history_lifecycle_checks(hass):
    """Real HA executor/SQLite history stays explicit, revision-bound and drainable."""
    from dataclasses import replace
    from threading import Event

    from custom_components.pohl_solutions_energiemanager.base_runtime import BaseRuntime
    from custom_components.pohl_solutions_energiemanager.const import DOMAIN
    from custom_components.pohl_solutions_energiemanager.core.history import PowerHistorySample
    from custom_components.pohl_solutions_energiemanager.core.history_storage import PowerHistoryStorage
    from custom_components.pohl_solutions_energiemanager.core.project_v2 import migrate_project_v1_to_v2
    from custom_components.pohl_solutions_energiemanager.project_store import ProjectConflictError, ProjectStore

    async def expect(error, operation):
        try:
            await operation
        except error:
            return
        raise AssertionError(f"Expected {error}")

    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))):
            store = ProjectStore(hass)
            await store.async_load()
            await store.async_ensure_project('Synthetic runtime history', 'runtime-history-fixture')
            project = migrate_project_v1_to_v2(json.loads(
                (ROOT / "examples/simple-project.json").read_text(encoding="utf-8")))
            await store.async_import(json.dumps(project), expected_revision=store.revision)
            runtime = BaseRuntime(store)
            await runtime.async_start()
            await runtime.async_system_status()
            revision = store.revision
            now = datetime(2026, 1, 1, tzinfo=timezone.utc)
            query = {"start": now, "end": now + timedelta(seconds=1)}
            sample = PowerHistorySample(
                "runtime_quality_1", project["id"], "grid_main", "grid_primary", "power_grid",
                "synthetic_unconfigured_source", revision, now, None, None, None,
                ("source_unconfigured",))
            jobs = []

            def no_history_schema():
                with sqlite3.connect(root / ".storage" / f"{DOMAIN}.sqlite3") as connection:
                    return connection.execute(
                        "SELECT name FROM sqlite_master WHERE name LIKE 'power_history_%'").fetchall() == []

            try:
                await expect(ValueError, runtime.async_append_history(
                    [sample], expected_revision=revision))
                await expect(ValueError, runtime.async_read_history(
                    "grid_main", "power_grid", expected_revision=revision, **query))
                assert await hass.async_add_executor_job(no_history_schema)
                await expect(ProjectConflictError, runtime.async_prepare_history(expected_revision="0" * 64))
                assert await hass.async_add_executor_job(no_history_schema)
                assert await runtime.async_prepare_history(expected_revision=revision) == {
                    "project_id": project["id"], "revision": revision}
                assert await runtime.async_append_history([sample], expected_revision=revision) == 1
                assert await runtime.async_read_history(
                    "grid_main", "power_grid", expected_revision=revision, **query) == (sample,)
                assert await runtime.async_get_history_project(revision, expected_revision=revision) == project

                project["name"] = "Synthetic history revision two"
                await store.async_import(json.dumps(project), expected_revision=revision)
                current = store.revision
                await expect(ProjectConflictError, runtime.async_read_history(
                    "grid_main", "power_grid", expected_revision=revision, **query))
                await expect(ValueError, runtime.async_read_history(
                    "grid_main", "power_grid", expected_revision=current, **query))
                assert await runtime.async_prepare_history(expected_revision=current) == {
                    "project_id": project["id"], "revision": current}
                sample = replace(sample, record_id="runtime_quality_2", project_revision=current)

                # Accepted writes may commit to the captured archive; stale results must fail.
                entered, release = Event(), Event()
                original_append = PowerHistoryStorage.append_samples

                def gated_append(handle, *args):
                    entered.set()
                    if not release.wait(5):
                        raise AssertionError("Runtime history write fixture was not released")
                    return original_append(handle, *args)

                with patch.object(PowerHistoryStorage, "append_samples", gated_append):
                    writing = asyncio.create_task(runtime.async_append_history([sample], expected_revision=current))
                    jobs.append(writing)
                    try:
                        assert await hass.async_add_executor_job(entered.wait, 5)
                        project["name"] = "Synthetic history changed during write"
                        await store.async_import(json.dumps(project), expected_revision=current)
                    finally:
                        release.set()
                    await expect(ProjectConflictError, writing)
                captured = PowerHistoryStorage(store._repository)
                persisted = await hass.async_add_executor_job(lambda: captured.read_samples(
                    project["id"], "grid_main", "power_grid", **query))
                assert persisted == (replace(sample, record_id="runtime_quality_1", project_revision=revision), sample)

                current = store.revision
                await runtime.async_prepare_history(expected_revision=current)
                entered, release = Event(), Event()
                original_read = PowerHistoryStorage.read_samples

                def gated_read(handle, *args, **kwargs):
                    result = original_read(handle, *args, **kwargs)
                    entered.set()
                    if not release.wait(5):
                        raise AssertionError("Runtime history read fixture was not released")
                    return result

                with patch.object(PowerHistoryStorage, "read_samples", gated_read):
                    reading = asyncio.create_task(runtime.async_read_history(
                        "grid_main", "power_grid", expected_revision=current, **query))
                    jobs.append(reading)
                    try:
                        assert await hass.async_add_executor_job(entered.wait, 5)
                        project["id"] = "runtime-history-new-project"
                        await store.async_import(json.dumps(project), expected_revision=current)
                    finally:
                        release.set()
                    await expect(ProjectConflictError, reading)

                current = store.revision
                assert await runtime.async_prepare_history(expected_revision=current) == {
                    "project_id": project["id"], "revision": current}
                assert await runtime.async_get_history_project(current, expected_revision=current) == project
                sample = replace(sample, record_id="runtime_quality_after_switch",
                                 project_id=project["id"], project_revision=current)
                entered, release = Event(), Event()
                with patch.object(PowerHistoryStorage, "append_samples", gated_append), patch.object(
                        PowerHistoryStorage, "read_samples", side_effect=AssertionError("Queued read ran after stop")):
                    writing = asyncio.create_task(runtime.async_append_history([sample], expected_revision=current))
                    jobs.append(writing)
                    try:
                        assert await hass.async_add_executor_job(entered.wait, 5)
                        queued = asyncio.create_task(runtime.async_read_history(
                            "grid_main", "power_grid", expected_revision=current, **query))
                        jobs.append(queued)
                        await asyncio.sleep(0)
                        stopping = asyncio.create_task(runtime.async_stop())
                        jobs.append(stopping)
                        await asyncio.sleep(0)
                        assert not stopping.done() and not runtime._loaded
                        stopping.cancel()
                        await asyncio.sleep(0)
                        assert not stopping.done() and runtime._history_lock.locked()
                    finally:
                        release.set()
                    await expect(ProjectConflictError, writing)
                    await expect(RuntimeError, queued)
                    await expect(asyncio.CancelledError, stopping)
                assert runtime._history is None and runtime._history_revision is None
                persisted = await hass.async_add_executor_job(lambda: captured.read_samples(
                    project["id"], "grid_main", "power_grid", **query))
                assert persisted == (sample,)
                await expect(RuntimeError, runtime.async_prepare_history(expected_revision=current))
            finally:
                try:
                    await runtime.async_stop()
                finally:
                    await asyncio.gather(*jobs, return_exceptions=True)


async def runtime_ha_history_state_checks(hass):
    """Delivered HA state text is recorded explicitly without accessing HA states."""
    from datetime import tzinfo

    from custom_components.pohl_solutions_energiemanager.base_runtime import BaseRuntime
    from custom_components.pohl_solutions_energiemanager.core.history_storage import PowerHistoryStorage
    from custom_components.pohl_solutions_energiemanager.core.project_v2 import migrate_project_v1_to_v2
    from custom_components.pohl_solutions_energiemanager.project_store import ProjectConflictError, ProjectStore

    async def expect(error, operation):
        try:
            await operation
        except error:
            return
        raise AssertionError(f"Expected {error.__name__}")

    class MutableZone(tzinfo):
        offset = timedelta(hours=1)

        def utcoffset(self, value):
            return self.offset

    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        # StateMachine uses slots: patch its method on the real class, not an instance attribute.
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))), patch.object(
                type(hass.states), "get", side_effect=AssertionError("HA capture fetched an unsupplied state")):
            store = ProjectStore(hass)
            await store.async_load()
            await store.async_ensure_project("Synthetic delivered HA state", "ha-state-fixture")
            project = migrate_project_v1_to_v2(json.loads(
                (ROOT / "examples/simple-project.json").read_text(encoding="utf-8")))
            project["channels"][0].update(unit="W", source={"kind": "ha", "entity_id": "sensor.synthetic_power"})
            await store.async_import(json.dumps(project), expected_revision=store.revision)
            runtime = BaseRuntime(store)
            await runtime.async_start()
            jobs = []
            now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
            query = {"start": now - timedelta(minutes=1), "end": now + timedelta(minutes=1)}

            def record(record_key, **changes):
                return runtime.async_record_ha_history_state(changes.pop("measurement_id", "grid_primary"), **{
                    "expected_revision": store.revision, "record_id": record_key,
                    "entity_id": "sensor.synthetic_power", "state": "2500", "unit": "W",
                    "source_id": "synthetic:ha-state-grid", "received_at": now, "recorded_at": now,
                    "max_age": timedelta(seconds=30), "polarity": -1, "measured_at": now, **changes})

            async def points():
                return await runtime.async_read_history("grid_main", "power_grid",
                    expected_revision=store.revision, **query)

            try:
                await expect(ValueError, record("before_prepare"))
                with patch.object(PowerHistoryStorage, "append_samples", side_effect=AssertionError("Invalid HA state reached worker")):
                    await runtime._history_lock.acquire()
                    try:
                        for invalid in ({"entity_id": "sensor.wrong"}, {"unit": "kW"}, {"state": "unknown"},
                                        {"state": "unavailable"}, {"recorded_at": now.replace(tzinfo=None)}):
                            await expect(ValueError, asyncio.wait_for(record("invalid", **invalid), 1))
                        await expect(ProjectConflictError, asyncio.wait_for(record("stale_revision",
                            expected_revision="0" * 64), 1))
                    finally:
                        runtime._history_lock.release()
                await runtime.async_prepare_history(expected_revision=store.revision)
                assert await record("signed") == 1
                assert await record("zero", state="0") == 1
                assert await record("unknown_measurement_time", measured_at=None) == 1
                stale = now - timedelta(seconds=31)
                assert await record("stale_quality", measured_at=stale) == 1
                recorded = {point.record_id: point for point in await points()}
                assert recorded["signed"].power_kw == -2.5 and not recorded["signed"].issues
                assert recorded["zero"].power_kw == 0 and not recorded["zero"].issues
                missing = recorded["unknown_measurement_time"]
                assert missing.power_kw is None and missing.measured_at is None
                assert missing.received_at == missing.recorded_at == now
                assert "synthetic:ha-state-grid: missing_time" in missing.issues
                invalid = recorded["stale_quality"]
                assert invalid.power_kw is None and invalid.measured_at == stale
                assert invalid.received_at == invalid.recorded_at == now
                assert "synthetic:ha-state-grid: stale" in invalid.issues
                assert await record("signed") == 0
                assert {point.record_id: point for point in await points()} == recorded

                zone = MutableZone()
                supplied = datetime(2026, 12, 4, 13, tzinfo=zone)
                await runtime._history_lock.acquire()
                try:
                    pending = asyncio.create_task(record("frozen_ha_times", measured_at=supplied,
                        received_at=supplied, recorded_at=supplied))
                    jobs.append(pending)
                    await asyncio.sleep(0)
                    zone.offset = timedelta(hours=2)
                finally:
                    runtime._history_lock.release()
                assert await pending == 1
                fixed = next(point for point in await points() if point.record_id == "frozen_ha_times")
                assert fixed.measured_at == fixed.received_at == fixed.recorded_at == now
                assert fixed.measured_at.tzinfo is fixed.received_at.tzinfo is fixed.recorded_at.tzinfo is timezone.utc
                assert fixed.power_kw == -2.5 and not fixed.issues

                with patch.object(PowerHistoryStorage, "append_samples", side_effect=AssertionError("Obsolete queued HA state ran")):
                    await runtime._history_lock.acquire()
                    try:
                        pending = asyncio.create_task(record("queued_before_edit"))
                        jobs.append(pending)
                        await asyncio.sleep(0)
                        project["name"] = "Synthetic edit while HA state waits"
                        await store.async_import(json.dumps(project), expected_revision=store.revision)
                    finally:
                        runtime._history_lock.release()
                    await expect(ProjectConflictError, pending)
                await runtime.async_prepare_history(expected_revision=store.revision)
                assert "queued_before_edit" not in {point.record_id for point in await points()}
            finally:
                try:
                    await runtime.async_stop()
                finally:
                    await asyncio.gather(*jobs, return_exceptions=True)


async def runtime_history_record_checks(hass):
    """Record only supplied synthetic readings through the actual HA runtime owner."""
    from dataclasses import replace
    from datetime import tzinfo
    from threading import Event

    from custom_components.pohl_solutions_energiemanager.base_runtime import BaseRuntime
    from custom_components.pohl_solutions_energiemanager.core.history_storage import PowerHistoryStorage
    from custom_components.pohl_solutions_energiemanager.core.measurement_binding import RawPowerReading
    from custom_components.pohl_solutions_energiemanager.core.project_v2 import migrate_project_v1_to_v2
    from custom_components.pohl_solutions_energiemanager.core.storage import StorageConflict
    from custom_components.pohl_solutions_energiemanager.project_store import ProjectConflictError, ProjectStore

    async def expect(error, operation):
        try:
            await operation
        except error:
            return
        raise AssertionError(f"Expected {error.__name__}")

    class MutableZone(tzinfo):
        offset = timedelta(hours=1)

        def utcoffset(self, value):
            return self.offset

    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))):
            store = ProjectStore(hass)
            await store.async_load()
            await store.async_ensure_project("Synthetic recording", "record-fixture")
            project = migrate_project_v1_to_v2(json.loads(
                (ROOT / "examples/simple-project.json").read_text(encoding="utf-8")))
            project["channels"][0].update(unit="W", source={"kind": "modbus", "address": 100,
                "function_code": 3, "data_type": "s16", "scale": .1})
            await store.async_import(json.dumps(project), expected_revision=store.revision)
            runtime = BaseRuntime(store)
            await runtime.async_start()
            jobs = []
            now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
            raw = RawPowerReading("synthetic-record-source", 10000, now, now)
            captured = PowerHistoryStorage(store._repository)
            query = {"start": now - timedelta(minutes=1), "end": now + timedelta(minutes=1)}

            def record(record_key, reading=raw, **changes):
                return runtime.async_record_history_measurement(
                    changes.pop("measurement_id", "grid_primary"), reading, **{
                        "expected_revision": store.revision, "record_id": record_key,
                        "polarity": 1, "recorded_at": now, "max_age": timedelta(seconds=30),
                        "max_skew": timedelta(seconds=5), **changes})

            async def read_scope(project_id):
                return await hass.async_add_executor_job(lambda: captured.read_samples(
                    project_id, "grid_main", "power_grid", **query))

            try:
                await expect(ValueError, record("before_prepare"))
                with patch.object(PowerHistoryStorage, "append_samples", side_effect=AssertionError("Invalid record reached worker")):
                    await runtime._history_lock.acquire()
                    try:
                        for invalid in ({"recorded_at": now.replace(tzinfo=None)}, {"polarity": True},
                                        {"measurement_id": "unknown"}, {"record_id": "../invalid"}):
                            await expect(ValueError, asyncio.wait_for(record("invalid", **invalid), 1))
                        await expect(ValueError, asyncio.wait_for(record("naive_reading",
                            replace(raw, measured_at=now.replace(tzinfo=None))), 1))
                        await expect(ProjectConflictError, asyncio.wait_for(record("stale",
                            expected_revision="0" * 64), 1))
                    finally:
                        runtime._history_lock.release()
                await runtime.async_prepare_history(expected_revision=store.revision)
                for record_id, value, polarity in (("signed", 10000, -1), ("zero", 0, 1), ("negative", -10000, 1)):
                    assert await record(record_id, replace(raw, value=value), polarity=polarity) == 1
                stale_reading = replace(raw, measured_at=now - timedelta(seconds=31))
                assert await record("invalid_quality", stale_reading) == 1
                points = {point.record_id: point for point in await read_scope(project["id"])}
                assert points["signed"].power_kw == -1
                assert points["zero"].power_kw == 0 and not points["zero"].issues
                assert points["negative"].power_kw == -1
                invalid = points["invalid_quality"]
                assert invalid.power_kw is None and invalid.issues
                assert invalid.measured_at == stale_reading.measured_at
                assert invalid.received_at == invalid.recorded_at == now
                assert invalid.source_id == raw.source_id and invalid.project_revision == store.revision
                assert await record("signed", polarity=-1) == 0
                await expect(StorageConflict, record("signed", replace(raw, value=20000), polarity=-1))
                assert {point.record_id: point for point in await read_scope(project["id"])} == points

                # All supplied times must be UTC snapshots before entering the lock queue.
                zone = MutableZone()
                supplied_time = datetime(2026, 12, 4, 13, tzinfo=zone)
                await runtime._history_lock.acquire()
                try:
                    pending = asyncio.create_task(record("frozen_times",
                        replace(raw, measured_at=supplied_time, received_at=supplied_time), recorded_at=supplied_time))
                    jobs.append(pending)
                    await asyncio.sleep(0)
                    zone.offset = timedelta(hours=2)
                finally:
                    runtime._history_lock.release()
                assert await pending == 1
                fixed = next(point for point in await read_scope(project["id"]) if point.record_id == "frozen_times")
                assert fixed.measured_at == fixed.received_at == fixed.recorded_at == now
                assert fixed.measured_at.tzinfo is fixed.received_at.tzinfo is fixed.recorded_at.tzinfo is timezone.utc

                with patch.object(PowerHistoryStorage, "append_samples", side_effect=AssertionError("Obsolete queued record ran")):
                    await runtime._history_lock.acquire()
                    try:
                        pending = asyncio.create_task(record("queued_old_revision"))
                        jobs.append(pending)
                        await asyncio.sleep(0)
                        project["name"] = "Synthetic edit while record waits"
                        await store.async_import(json.dumps(project), expected_revision=store.revision)
                    finally:
                        runtime._history_lock.release()
                    await expect(ProjectConflictError, pending)
                await runtime.async_prepare_history(expected_revision=store.revision)
                entered, release = Event(), Event()
                original_append = PowerHistoryStorage.append_samples

                def gated_append(handle, *args):
                    entered.set()
                    if not release.wait(5):
                        raise AssertionError("Runtime record fixture was not released")
                    return original_append(handle, *args)

                old_project_id, old_revision = project["id"], store.revision
                with patch.object(PowerHistoryStorage, "append_samples", gated_append):
                    pending = asyncio.create_task(record("accepted_old_scope"))
                    jobs.append(pending)
                    try:
                        assert await hass.async_add_executor_job(entered.wait, 5)
                        project["id"] = "record-project-after-switch"
                        await store.async_import(json.dumps(project), expected_revision=store.revision)
                    finally:
                        release.set()
                    await expect(ProjectConflictError, pending)
                old_points = {point.record_id: point for point in await read_scope(old_project_id)}
                assert "queued_old_revision" not in old_points
                assert old_points["accepted_old_scope"].project_revision == old_revision
                assert old_points["accepted_old_scope"].power_kw == 1

                await runtime.async_prepare_history(expected_revision=store.revision)
                entered, release = Event(), Event()
                calls = []

                def tracked_append(handle, *args):
                    calls.append(args)
                    return gated_append(handle, *args)

                with patch.object(PowerHistoryStorage, "append_samples", tracked_append):
                    pending = asyncio.create_task(record("accepted_before_stop"))
                    jobs.append(pending)
                    try:
                        assert await hass.async_add_executor_job(entered.wait, 5)
                        for _ in range(2):
                            pending.cancel()
                            await asyncio.sleep(0)
                            assert not pending.done() and runtime._history_lock.locked()
                        queued = asyncio.create_task(record("queued_before_stop"))
                        jobs.append(queued)
                        await asyncio.sleep(0)
                        stopping = asyncio.create_task(runtime.async_stop())
                        jobs.append(stopping)
                        await asyncio.sleep(0)
                        assert not stopping.done() and not runtime._loaded
                    finally:
                        release.set()
                    await expect(asyncio.CancelledError, pending)
                    await expect(RuntimeError, queued)
                    await stopping
                assert len(calls) == 1
                final = await read_scope(project["id"])
                assert len(final) == 1 and final[0].record_id == "accepted_before_stop"
                assert final[0].power_kw == 1 and final[0].project_id == project["id"]
                await expect(RuntimeError, record("after_stop"))
            finally:
                try:
                    await runtime.async_stop()
                finally:
                    await asyncio.gather(*jobs, return_exceptions=True)


async def runtime_history_prune_checks(hass):
    """Explicit pruning keeps scope, cutoff and accepted-work ownership in real HA."""
    from copy import deepcopy
    from dataclasses import replace
    from datetime import tzinfo
    from threading import Event

    from custom_components.pohl_solutions_energiemanager.base_runtime import BaseRuntime
    from custom_components.pohl_solutions_energiemanager.core.history import PowerHistorySample
    from custom_components.pohl_solutions_energiemanager.core.history_storage import PowerHistoryStorage
    from custom_components.pohl_solutions_energiemanager.core.project_v2 import migrate_project_v1_to_v2
    from custom_components.pohl_solutions_energiemanager.project_store import ProjectConflictError, ProjectStore

    async def expect(error, operation):
        try:
            await operation
        except error:
            return
        raise AssertionError(f"Expected {error.__name__}")

    class MutableZone(tzinfo):
        offset = timedelta(hours=1)

        def utcoffset(self, value):
            return self.offset

    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))):
            store = ProjectStore(hass)
            await store.async_load()
            await store.async_ensure_project("Synthetic pruning", "prune-fixture")
            project = migrate_project_v1_to_v2(json.loads(
                (ROOT / "examples/simple-project.json").read_text(encoding="utf-8")))
            branch = deepcopy(project["channels"][0])
            branch["id"] = "power_branch"
            project["channels"].append(branch)
            project["measurements"].append({"id": "branch_primary", "name": "Synthetic branch",
                "role": "branch", "node_id": "storage", "channel_id": "power_branch", "includes_device_ids": []})
            await store.async_import(json.dumps(project), expected_revision=store.revision)
            runtime = BaseRuntime(store)
            await runtime.async_start()
            jobs = []
            now = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
            revision = store.revision
            captured = PowerHistoryStorage(store._repository)
            query = {"start": now, "end": now + timedelta(seconds=10)}

            def sample(index, *, project_id=None, project_revision=None):
                return PowerHistorySample(
                    f"synthetic_prune_{index}", project_id or project["id"], "grid_main", "grid_primary",
                    "power_grid", "synthetic_unconfigured_source", project_revision or store.revision,
                    now + timedelta(seconds=index), None, None, None, ("source_unconfigured",))

            async def read_scope(project_id, channel_id="power_grid"):
                return await hass.async_add_executor_job(lambda: captured.read_samples(
                    project_id, "grid_main", channel_id, **query))

            try:
                await expect(ValueError, runtime.async_prune_history(
                    "grid_main", "power_grid", expected_revision=revision, before=now))
                with patch.object(PowerHistoryStorage, "prune_samples", side_effect=AssertionError("Invalid prune reached worker")):
                    await runtime._history_lock.acquire()
                    try:
                        for invalid in ({"before": now.replace(tzinfo=None)}, {"before": None},
                                        {"before": now, "limit": True}, {"before": now, "limit": 0},
                                        {"before": now, "limit": 257}):
                            await expect(ValueError, asyncio.wait_for(runtime.async_prune_history(
                                "grid_main", "power_grid", expected_revision=revision, **invalid), 1))
                        await expect(ProjectConflictError, asyncio.wait_for(runtime.async_prune_history(
                            "grid_main", "power_grid", expected_revision="0" * 64, before=now), 1))
                    finally:
                        runtime._history_lock.release()
                await runtime.async_prepare_history(expected_revision=revision)
                points = [sample(index) for index in range(4)]
                branch_point = replace(points[0], record_id="synthetic_branch", measurement_id="branch_primary",
                                       channel_id="power_branch")
                await runtime.async_append_history([*points, branch_point], expected_revision=revision)
                other = deepcopy(project)
                other["id"] = "other-prune-project"
                other_revision = await hass.async_add_executor_job(captured.archive_project, other)
                other_point = sample(0, project_id=other["id"], project_revision=other_revision)
                await hass.async_add_executor_job(captured.append_samples, other["id"], other_revision, [other_point])
                assert await runtime.async_prune_history("grid_main", "power_grid", expected_revision=revision,
                    before=now + timedelta(seconds=2), limit=1) == 1
                assert await read_scope(project["id"]) == tuple(points[1:])
                assert await runtime.async_prune_history("grid_main", "power_grid", expected_revision=revision,
                    before=now + timedelta(seconds=2)) == 1
                assert await read_scope(project["id"]) == tuple(points[2:])
                assert await read_scope(project["id"], "power_branch") == (branch_point,)
                assert await read_scope(other["id"]) == (other_point,)
                assert await runtime.async_prune_history("other_grid", "power_grid", expected_revision=revision,
                    before=now + timedelta(seconds=10)) == 0

                # Normalize a mutable timezone before waiting for runtime ownership.
                zone = MutableZone()
                cutoff = datetime(2026, 12, 3, 13, 0, 3, tzinfo=zone)
                await runtime._history_lock.acquire()
                try:
                    pending = asyncio.create_task(runtime.async_prune_history(
                        "grid_main", "power_grid", expected_revision=revision, before=cutoff))
                    jobs.append(pending)
                    await asyncio.sleep(0)
                    zone.offset = timedelta(hours=2)
                finally:
                    runtime._history_lock.release()
                assert await pending == 1
                assert await read_scope(project["id"]) == (points[3],)

                # A queued old revision never reaches the database worker.
                with patch.object(PowerHistoryStorage, "prune_samples", side_effect=AssertionError("Obsolete queued prune ran")):
                    await runtime._history_lock.acquire()
                    try:
                        pending = asyncio.create_task(runtime.async_prune_history(
                            "grid_main", "power_grid", expected_revision=revision, before=now + timedelta(seconds=4)))
                        jobs.append(pending)
                        await asyncio.sleep(0)
                        project["name"] = "Synthetic revision before prune lock"
                        await store.async_import(json.dumps(project), expected_revision=revision)
                    finally:
                        runtime._history_lock.release()
                    await expect(ProjectConflictError, pending)
                revision = store.revision
                await runtime.async_prepare_history(expected_revision=revision)
                entered, release = Event(), Event()
                original_prune = PowerHistoryStorage.prune_samples

                def gated_prune(handle, *args, **kwargs):
                    entered.set()
                    if not release.wait(5):
                        raise AssertionError("Runtime prune fixture was not released")
                    return original_prune(handle, *args, **kwargs)

                old_project_id = project["id"]
                with patch.object(PowerHistoryStorage, "prune_samples", gated_prune):
                    pending = asyncio.create_task(runtime.async_prune_history("grid_main", "power_grid",
                        expected_revision=revision, before=now + timedelta(seconds=4)))
                    jobs.append(pending)
                    try:
                        assert await hass.async_add_executor_job(entered.wait, 5)
                        project["id"] = "prune-project-after-switch"
                        await store.async_import(json.dumps(project), expected_revision=revision)
                    finally:
                        release.set()
                    await expect(ProjectConflictError, pending)
                assert await read_scope(old_project_id) == ()
                assert await read_scope(old_project_id, "power_branch") == (branch_point,)
                assert await read_scope(other["id"]) == (other_point,)

                revision = store.revision
                await runtime.async_prepare_history(expected_revision=revision)
                final_points = [sample(0), sample(1)]
                await runtime.async_append_history(final_points, expected_revision=revision)
                entered, release = Event(), Event()
                calls = []

                def tracked_prune(handle, *args, **kwargs):
                    calls.append(args)
                    return gated_prune(handle, *args, **kwargs)

                with patch.object(PowerHistoryStorage, "prune_samples", tracked_prune):
                    pending = asyncio.create_task(runtime.async_prune_history("grid_main", "power_grid",
                        expected_revision=revision, before=now + timedelta(seconds=2), limit=1))
                    jobs.append(pending)
                    try:
                        assert await hass.async_add_executor_job(entered.wait, 5)
                        for _ in range(2):
                            pending.cancel()
                            await asyncio.sleep(0)
                            assert not pending.done() and runtime._history_lock.locked()
                        queued = asyncio.create_task(runtime.async_prune_history("grid_main", "power_grid",
                            expected_revision=revision, before=now + timedelta(seconds=2), limit=1))
                        jobs.append(queued)
                        await asyncio.sleep(0)
                        stopping = asyncio.create_task(runtime.async_stop())
                        jobs.append(stopping)
                        await asyncio.sleep(0)
                        assert not stopping.done() and not runtime._loaded
                    finally:
                        release.set()
                    await expect(asyncio.CancelledError, pending)
                    await expect(RuntimeError, queued)
                    await stopping
                assert len(calls) == 1
                # Cancellation is ambiguous to callers: observe, never retry deletion.
                assert await read_scope(project["id"]) == (final_points[1],)
                assert runtime._history is None
            finally:
                try:
                    await runtime.async_stop()
                finally:
                    await asyncio.gather(*jobs, return_exceptions=True)


async def module_history_optin_checks(hass):
    """Explicit module history access is a guarded read-only port, never a collector."""
    from threading import Event

    from custom_components.pohl_solutions_energiemanager.base_runtime import BaseRuntime
    from custom_components.pohl_solutions_energiemanager.const import DOMAIN
    from custom_components.pohl_solutions_energiemanager.core.history import PowerHistorySample
    from custom_components.pohl_solutions_energiemanager.core.history_storage import PowerHistoryStorage
    from custom_components.pohl_solutions_energiemanager.core.modules import (
        ModuleDependency, ModuleManifest, ModuleUnavailable, ModuleVersion)
    from custom_components.pohl_solutions_energiemanager.core.project_v2 import migrate_project_v1_to_v2
    from custom_components.pohl_solutions_energiemanager.project_store import ProjectStore

    def manifest(key, core="0.1.8"):
        dependencies = [ModuleDependency("storage", ModuleVersion(0, 1, 0), ModuleVersion(0, 2, 0))]
        if core is not None:
            dependencies.append(ModuleDependency("core", ModuleVersion.parse(core), ModuleVersion(0, 2, 0)))
        return ModuleManifest(key, "Synthetic history consumer", ModuleVersion(1, 0, 0), 1,
                              tuple(dependencies))

    async def expect(error, operation):
        try:
            await operation
        except error:
            return
        raise AssertionError(f"Expected {error.__name__}")

    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))):
            store = ProjectStore(hass)
            await store.async_load()
            await store.async_ensure_project("Synthetic module history", "module-history")
            project = migrate_project_v1_to_v2(json.loads(
                (ROOT / "examples/simple-project.json").read_text(encoding="utf-8")))
            await store.async_import(json.dumps(project), expected_revision=store.revision)
            runtime = BaseRuntime(store)
            await runtime.async_start()
            jobs, calls = [], []
            now = datetime(2026, 1, 1, tzinfo=timezone.utc)
            query = {"start": now, "end": now + timedelta(seconds=1)}
            revision = store.revision

            async def consumer(context, request):
                calls.append(request)
                return (await context.history.async_read_samples("grid_main", "power_grid", **query),
                        await context.history.async_get_project(revision))

            try:
                default = await runtime.async_register_module(manifest("default_no_history"), consumer, schema_version=1)
                assert default.history is None
                with patch.object(store, "async_module_context", new=AsyncMock(
                        side_effect=AssertionError("Rejected opt-in opened a module namespace"))):
                    for invalid in (None, 0, 1, "true"):
                        await expect(ValueError, runtime.async_register_module(
                            manifest("invalid_optin"), consumer, schema_version=1, history_access=invalid))
                    await expect(ValueError, runtime.async_register_module(
                        manifest("unprepared_history"), consumer, schema_version=1, history_access=True))
                    for dependency in (None, "0.1.7"):
                        await expect(ValueError, runtime.async_register_module(
                            manifest("bad_history_dependency", dependency), consumer,
                            schema_version=1, history_access=True))

                def no_history_schema():
                    with sqlite3.connect(root / ".storage" / f"{DOMAIN}.sqlite3") as connection:
                        return connection.execute(
                            "SELECT name FROM sqlite_master WHERE name LIKE 'power_history_%'").fetchall() == []

                assert await hass.async_add_executor_job(no_history_schema)
                await runtime.async_prepare_history(expected_revision=revision)
                with patch.object(store, "async_module_context", new=AsyncMock(
                        side_effect=AssertionError("Invalid core dependency opened a module namespace"))):
                    for dependency in (None, "0.1.7"):
                        await expect(ValueError, runtime.async_register_module(
                            manifest("prepared_bad_dependency", dependency), consumer,
                            schema_version=1, history_access=True))
                sample = PowerHistorySample(
                    "module_quality_point", project["id"], "grid_main", "grid_primary", "power_grid",
                    "synthetic_unconfigured_source", revision, now, None, None, None,
                    ("source_unconfigured",))
                await runtime.async_append_history([sample], expected_revision=revision)
                with patch.object(PowerHistoryStorage, "read_samples", side_effect=AssertionError("Implicit history read")), patch.object(
                        PowerHistoryStorage, "get_project", side_effect=AssertionError("Implicit archive read")):
                    context = await runtime.async_register_module(
                        manifest("history_consumer"), consumer, schema_version=1, history_access=True)
                    await runtime.async_system_status()
                    assert calls == []
                reader = context.history
                assert reader.project_id == context.project_id == project["id"]
                for forbidden in ("async_append_samples", "async_archive_project", "async_prune_samples", "async_prune_history",
                                  "async_record_history_measurement",
                                  "async_record_ha_history_state",
                                  "initialize", "async_initialize",
                                  "async_put", "storage", "_handle"):
                    assert not hasattr(reader, forbidden)
                assert await runtime.registry.async_call("history_consumer", "explicit_read") == ((sample,), project)
                assert calls == ["explicit_read"]
                archived_project = json.loads(json.dumps(project))
                project["name"] = "Synthetic same-project edit requires preparation"
                await store.async_import(json.dumps(project), expected_revision=store.revision)
                with patch.object(PowerHistoryStorage, "read_samples", side_effect=AssertionError("Unprepared port accessed DB")):
                    await expect(ModuleUnavailable, runtime.registry.async_call("history_consumer", "unprepared_read"))
                assert runtime.registry.states()["history_consumer"].status == "ready"
                await runtime.async_prepare_history(expected_revision=store.revision)
                assert await runtime.registry.async_call("history_consumer", "prepared_again") == ((sample,), archived_project)
                assert runtime.registry.states()["history_consumer"].status == "ready"
                runtime.registry.set_enabled("history_consumer", False)
                with patch.object(PowerHistoryStorage, "read_samples", side_effect=AssertionError("Disabled port accessed DB")):
                    await expect(ModuleUnavailable, reader.async_read_samples("grid_main", "power_grid", **query))

                gated = await runtime.async_register_module(
                    manifest("gated_history_consumer"), consumer, schema_version=1, history_access=True)
                entered, release = Event(), Event()
                original_read = PowerHistoryStorage.read_samples

                def gated_read(handle, *args, **kwargs):
                    result = original_read(handle, *args, **kwargs)
                    entered.set()
                    if not release.wait(5):
                        raise AssertionError("Module history read fixture was not released")
                    return result

                generation = await runtime.async_register_module(
                    manifest("generation_history_consumer"), consumer, schema_version=1, history_access=True)
                with patch.object(PowerHistoryStorage, "read_samples", gated_read):
                    pending = asyncio.create_task(generation.history.async_read_samples("grid_main", "power_grid", **query))
                    jobs.append(pending)
                    try:
                        assert await hass.async_add_executor_job(entered.wait, 5)
                        runtime.registry.set_enabled("generation_history_consumer", False)
                        runtime.registry.set_enabled("generation_history_consumer", True)
                    finally:
                        release.set()
                    await expect(ModuleUnavailable, pending)
                assert await generation.history.async_read_samples("grid_main", "power_grid", **query) == (sample,)
                entered, release = Event(), Event()
                with patch.object(PowerHistoryStorage, "read_samples", gated_read):
                    pending = asyncio.create_task(gated.history.async_read_samples("grid_main", "power_grid", **query))
                    jobs.append(pending)
                    try:
                        assert await hass.async_add_executor_job(entered.wait, 5)
                        project["id"] = "module-history-new-project"
                        await store.async_import(json.dumps(project), expected_revision=store.revision)
                    finally:
                        release.set()
                    await expect(ModuleUnavailable, pending)
                with patch.object(PowerHistoryStorage, "get_project", side_effect=AssertionError("Old port redirected")):
                    await expect(ModuleUnavailable, gated.history.async_get_project(revision))
                await runtime.async_prepare_history(expected_revision=store.revision)
                fresh = await runtime.async_register_module(
                    manifest("new_project_history"), consumer, schema_version=1, history_access=True)
                assert fresh.history.project_id == project["id"]
                await runtime.async_stop()
                with patch.object(PowerHistoryStorage, "get_project", side_effect=AssertionError("Stopped port accessed DB")):
                    await expect(ModuleUnavailable, fresh.history.async_get_project(store.revision))
            finally:
                try:
                    await runtime.async_stop()
                finally:
                    await asyncio.gather(*jobs, return_exceptions=True)


async def sqlite_migration_checks(hass):
    """Use real HA executor and real SQLite, isolated from the integration project."""
    from threading import Event

    from custom_components.pohl_solutions_energiemanager.base_runtime import BaseRuntime
    from custom_components.pohl_solutions_energiemanager.const import DOMAIN
    from custom_components.pohl_solutions_energiemanager.core.storage import ModuleStorage
    from custom_components.pohl_solutions_energiemanager.core.modules import ModuleExecutionError, ModuleManifest, ModuleVersion
    from custom_components.pohl_solutions_energiemanager.project_store import ProjectConflictError, ProjectStore

    fixture = {"format": "pohl-energy-project", "schema_version": 1,
               "id": "migration-fixture", "name": "Legacy fixture", "mode": "planning_only",
               "grids": [], "areas": [], "nodes": [], "connections": [],
               "devices": [], "channels": [], "measurements": [], "settings": {}}
    envelope = {"version": 1, "minor_version": 1, "key": f"{DOMAIN}.project", "data": fixture}
    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        # Only the config path is isolated; persistence and HA's executor are real.
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))):
            legacy = root / ".storage" / f"{DOMAIN}.project"
            legacy.parent.mkdir()
            raw = json.dumps(envelope, ensure_ascii=False).encode("utf-8")
            legacy.write_bytes(raw)
            with patch.object(ModuleStorage, "put_many", side_effect=sqlite3.OperationalError("CI disk full during migration")):
                try:
                    await ProjectStore(hass).async_load()
                except OSError:
                    pass
                else:
                    raise AssertionError("Failed migration was silently accepted")
            assert legacy.read_bytes() == raw
            first = ProjectStore(hass)
            await first.async_load()
            assert json.loads(first.export()["project_json"]) == fixture
            assert (await first.async_storage_health())["migration_status"] == "migrated_legacy"
            assert legacy.read_bytes() == raw
            other = ProjectStore(hass)
            await other.async_load()
            assert other.snapshot() == first.snapshot()
            # Existing SQLite is authoritative; a later damaged backup is not imported.
            legacy.write_bytes(b"intentionally damaged CI backup")
            reopened = ProjectStore(hass)
            await reopened.async_load()
            assert reopened.snapshot() == first.snapshot()
            changed = {**fixture, "name": "New SQLite revision"}
            old_sha = first.revision
            await first.async_import(json.dumps(changed), expected_revision=old_sha)
            try:
                await other.async_import(json.dumps(fixture), expected_revision=old_sha)
            except ProjectConflictError:
                pass
            else:
                raise AssertionError("Competing SQLite store bypassed CAS")
            assert other.snapshot() == first.snapshot()
            # Cancellation must drain the commit and update the local revision.
            started, release = Event(), Event()
            original_commit = first._sync_commit

            def delayed_commit(*args):
                started.set()
                if not release.wait(5):
                    raise OSError("CI release timeout")
                return original_commit(*args)

            cancelled_project = {**changed, "name": "Durable cancelled write"}
            with patch.object(first, "_sync_commit", side_effect=delayed_commit):
                task = asyncio.create_task(first.async_import(json.dumps(cancelled_project), expected_revision=first.revision))
                assert await hass.async_add_executor_job(started.wait, 5)
                task.cancel()
                await asyncio.sleep(0)
                assert not task.done()
                release.set()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                else:
                    raise AssertionError("Cancellation was swallowed")
            after_cancel = ProjectStore(hass)
            await after_cancel.async_load()
            assert after_cancel.snapshot() == first.snapshot()
            assert_cached_project_revision(first)
            assert_cached_project_revision(after_cancel)
            assert json.loads(first.export()["project_json"])["name"] == "Durable cancelled write"
            # Module configuration uses the same database through HA's executor.
            module = ModuleManifest("forecast_test", "Synthetic module", ModuleVersion(1, 0, 0), 1)
            context = await first.async_module_context(module, schema_version=1)
            assert context.project_id == fixture["id"]
            assert context.storage.module_id == "forecast_test"
            await context.storage.async_put("settings", {"synthetic": True}, expected_revision=None)
            reopened_context = await after_cancel.async_module_context(module, schema_version=1)
            assert (await reopened_context.storage.async_get("settings")).data == {"synthetic": True}
            unchanged_project = first.export()
            switched = {**cancelled_project, "id": "other-project"}
            await first.async_import(json.dumps(switched), expected_revision=first.revision)
            new_context = await first.async_module_context(module, schema_version=1)
            assert new_context.project_id == "other-project"
            assert await new_context.storage.async_get("settings") is None
            assert (await context.storage.async_get("settings")).data == {"synthetic": True}
            await first.async_import(unchanged_project["project_json"], expected_revision=first.revision)
            runtime = BaseRuntime(first)
            await runtime.async_start()
            assert all(m["status"] == "ready" for m in (await runtime.async_system_status())["modules"])
            with patch.object(first, "async_storage_health", new=AsyncMock(side_effect=OSError("CI database unavailable"))):
                unhealthy = await runtime.async_system_status()
                states = {m["id"]: m["status"] for m in unhealthy["modules"]}
                assert states == {"core": "ready", "storage": "failed", "project": "blocked"}
                assert unhealthy["database"]["project_persisted"] is False
            assert all(m["status"] == "ready" for m in (await runtime.async_system_status())["modules"])
            # Status must report feature states without invoking or retrying
            # their handlers. Only the built-in diagnostic reads may run here.
            feature_calls = []

            async def idle_feature(request):
                feature_calls.append("idle")
                return {"synthetic": True}

            async def failed_feature(request):
                feature_calls.append("failed")
                raise ValueError("synthetic feature failure")

            runtime.registry.register(ModuleManifest("idle_test", "Idle test", ModuleVersion(1, 0, 0), 1), idle_feature)
            runtime.registry.register(ModuleManifest("failed_test", "Failed test", ModuleVersion(1, 0, 0), 1), failed_feature)
            runtime.registry.register(ModuleManifest("blocked_test", "Blocked test", ModuleVersion(1, 0, 0), 2), idle_feature)
            await runtime.async_system_status()
            assert feature_calls == []
            try:
                await runtime.registry.async_call("failed_test")
            except ModuleExecutionError:
                pass
            else:
                raise AssertionError("Synthetic module failure was not recorded")
            runtime.registry.set_enabled("idle_test", False)
            for _ in range(2):
                diagnostics = await runtime.async_system_status()
                states = {m["id"]: m["status"] for m in diagnostics["modules"]}
                assert states["failed_test"] == "failed"
                assert states["idle_test"] == "disabled"
                assert states["blocked_test"] == "blocked"
                assert states["core"] == states["storage"] == states["project"] == "ready"
            assert feature_calls == ["failed"]
            await runtime.async_stop()
    # Invalid legacy input must never become an empty successful migration.
    bad_payloads = [b"{broken", b'{"version":1,"version":1,"data":{}}',
                    json.dumps({**envelope, "version": 2}).encode(),
                    json.dumps({**envelope, "minor_version": 2}).encode(),
                    json.dumps({**envelope, "key": "foreign.project"}).encode(),
                    json.dumps({**envelope, "data": {**fixture, "settings": {"x": float("nan")}}}).encode()]
    for raw in bad_payloads:
        with tempfile.TemporaryDirectory() as isolated:
            root = Path(isolated)
            with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))):
                legacy = root / ".storage" / f"{DOMAIN}.project"
                legacy.parent.mkdir()
                legacy.write_bytes(raw)
                store = ProjectStore(hass)
                try:
                    await store.async_load()
                except ValueError:
                    pass
                else:
                    raise AssertionError("Invalid legacy storage was silently replaced")
                assert legacy.read_bytes() == raw
                assert store.export()["project_json"] is None
    # HA's pretty indentation must not reject an otherwise valid large project.
    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))):
            legacy = root / ".storage" / f"{DOMAIN}.project"
            legacy.parent.mkdir()
            large = {**fixture, "settings": {"items": ["x" * 25] * 60000}}
            pretty = json.dumps({**envelope, "data": large}, indent=2).encode()
            assert len(pretty) > 2 * 1024 * 1024 + 65536
            legacy.write_bytes(pretty)
            store = ProjectStore(hass)
            await store.async_load()
            assert json.loads(store.export()["project_json"]) == large
            assert legacy.read_bytes() == pretty


async def connection_lifecycle_checks(hass):
    """Real HA/store lifecycle, injected synthetic transport, never site traffic."""
    from custom_components.pohl_solutions_energiemanager import base_runtime
    from custom_components.pohl_solutions_energiemanager.project_store import ProjectConflictError, ProjectStore

    managers = []

    class SyntheticManager:
        def __init__(self, connections):
            self.connections = connections
            self.calls = []
            self.closed = False
            self.read_started = asyncio.Event()
            self.read_release = asyncio.Event()
            self.close_started = asyncio.Event()
            self.close_release = asyncio.Event()
            self.read_release.set()
            self.close_release.set()
            managers.append(self)

        async def read_registers(self, connection_id, **request):
            assert not self.closed
            self.calls.append((connection_id, request))
            self.read_started.set()
            await self.read_release.wait()
            return (7,)

        async def async_close(self):
            self.close_started.set()
            await self.read_release.wait()
            await self.close_release.wait()
            self.closed = True

    async def expect(error_type, awaitable):
        try:
            await awaitable
        except error_type:
            return
        raise AssertionError(f"Expected {error_type.__name__}")

    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))), \
                patch.object(base_runtime, "ReadOnlyConnectionManager", SyntheticManager):
            store = ProjectStore(hass)
            await store.async_load()
            await store.async_ensure_project("Synthetic connections", "connection-test")
            project = json.loads(store.export()["project_json"])
            project["connections"] = [{"id": "test", "name": "Synthetic", "kind": "modbus_tcp",
                                       "host": "127.0.0.1", "port": 1502}]
            await store.async_import(json.dumps(project), expected_revision=store.revision)
            runtime = base_runtime.BaseRuntime(store)
            await runtime.async_start()
            await runtime.async_system_status()
            assert managers == []  # No owner/client/traffic as a setup side effect.

            def read(owner=runtime, revision=None):
                return owner.async_read_registers("test", expected_revision=revision or store.revision,
                                                  unit_id=1, address=0, count=1)

            assert await read() == await read() == (7,)
            assert len(managers) == 1 and len(managers[0].calls) == 2
            await expect(ProjectConflictError, read(revision="obsolete"))
            assert len(managers[0].calls) == 2
            managers[0].read_started.clear()
            managers[0].read_release.clear()
            pending = asyncio.create_task(read())
            await managers[0].read_started.wait()
            project["name"] = "Changed during synthetic read"
            await store.async_import(json.dumps(project), expected_revision=store.revision)
            managers[0].read_release.set()
            await expect(ProjectConflictError, pending)
            assert await read() == (7,)
            assert len(managers) == 2 and managers[0].closed

            # Cancellation while stop waits for ownership must still finish cleanup.
            await runtime._connection_lock.acquire()
            stopping = asyncio.create_task(runtime.async_stop())
            await asyncio.sleep(0)
            stopping.cancel()
            await asyncio.sleep(0)
            assert not stopping.done()
            stopping.cancel()
            await asyncio.sleep(0)
            assert not stopping.done()
            runtime._connection_lock.release()
            await expect(asyncio.CancelledError, stopping)
            assert managers[-1].closed
            await runtime.async_stop()
            await expect(RuntimeError, read())
            await expect(RuntimeError, runtime.async_start())

            # Stop during a draining configuration change prevents replacement.
            runtime = base_runtime.BaseRuntime(store)
            await runtime.async_start()
            assert await read(owner=runtime) == (7,)
            previous = managers[-1]
            previous.close_release.clear()
            project["name"] = "Changed before rotation"
            await store.async_import(json.dumps(project), expected_revision=store.revision)
            rotating = asyncio.create_task(read(owner=runtime))
            await previous.close_started.wait()
            stopping = asyncio.create_task(runtime.async_stop())
            await asyncio.sleep(0)
            stopping.cancel()
            await asyncio.sleep(0)
            assert not stopping.done()
            previous.close_release.set()
            await expect(ProjectConflictError, rotating)
            await expect(asyncio.CancelledError, stopping)
            assert previous.closed and len(managers) == 3

            # Bind a saved power mapping through the same runtime-owned reader.
            from custom_components.pohl_solutions_energiemanager.core.project_v2 import migrate_project_v1_to_v2
            project = migrate_project_v1_to_v2(json.loads((ROOT / "examples/simple-project.json").read_text(encoding="utf-8")))
            project["devices"][0].update(connection_id="connection_main", unit_id=7)
            project["channels"][0].update(unit="W", phase="total", source={
                "kind": "modbus", "address": 100, "function_code": 4, "data_type": "s16", "scale": 0.5})
            await store.async_import(json.dumps(project), expected_revision=store.revision)
            runtime = base_runtime.BaseRuntime(store)
            await runtime.async_start()
            saved_before_read = store.export()
            synthetic_now = datetime(2026, 11, 13, tzinfo=timezone.utc)

            def power(**overrides):
                return runtime.async_read_power_measurement("grid_primary", **({
                    "expected_revision": store.revision, "source_id": "synthetic-meter-channel",
                    "byte_order": "big", "word_order": "big", "polarity": -1,
                    "max_age": timedelta(seconds=10), "receipt_clock": lambda: synthetic_now,
                } | overrides))

            await expect(ProjectConflictError, power(expected_revision="obsolete"))
            await expect(ValueError, power(receipt_clock=synthetic_now))
            assert len(managers) == 3
            unknown_time = await power()
            assert unknown_time.route.connection_id == "connection_main"
            assert unknown_time.route.unit_id == 7
            assert unknown_time.decoded_value == 7
            assert not unknown_time.measurement.value.valid
            assert unknown_time.measurement.value.oldest_measurement is None
            assert "synthetic-meter-channel: missing_time" in unknown_time.measurement.value.issues
            measured = synthetic_now - timedelta(seconds=2)
            bound = (await power(measured_at=measured)).measurement
            assert bound.value.valid and isclose(bound.value.power_kw, -0.0035)
            assert bound.raw_unit == "W" and bound.scale == 0.5 and bound.polarity == -1
            assert bound.value.sources == ("synthetic-meter-channel",)
            assert bound.value.oldest_measurement == measured and bound.received_at == synthetic_now
            assert managers[-1].calls == [("connection_main", {
                "unit_id": 7, "address": 100, "count": 1, "function_code": 4})] * 2
            assert len(managers) == 4 and store.export() == saved_before_read
            managers[-1].read_started.clear()
            managers[-1].read_release.clear()
            pending = asyncio.create_task(power(measured_at=measured))
            await managers[-1].read_started.wait()
            project["name"] = "Changed during synthetic power read"
            await store.async_import(json.dumps(project), expected_revision=store.revision)
            managers[-1].read_release.set()
            await expect(ProjectConflictError, pending)
            await runtime.async_stop()


async def module_context_registration_checks(hass):
    """Explicit module/context composition with real HA SQLite, synthetic handlers."""
    from custom_components.pohl_solutions_energiemanager.base_runtime import BaseRuntime
    from custom_components.pohl_solutions_energiemanager.core.modules import ModuleDependency, ModuleManifest, ModuleUnavailable, ModuleVersion
    from custom_components.pohl_solutions_energiemanager.project_store import ProjectStore

    def manifest(key):
        return ModuleManifest(key, "Synthetic context module", ModuleVersion(1, 0, 0), 1, (
            ModuleDependency("storage", ModuleVersion(0, 1, 0), ModuleVersion(0, 2, 0)),))

    async def expect(error, operation):
        try:
            await operation
        except error:
            return
        raise AssertionError(f"Expected {error.__name__}")

    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))):
            store = ProjectStore(hass)
            await store.async_load()
            await store.async_ensure_project("Synthetic modules", "module-context-a")
            runtime = BaseRuntime(store)
            await runtime.async_start()
            calls, started, release = [], asyncio.Event(), asyncio.Event()

            async def handler(context, request):
                calls.append((context.project_id, request))
                if request == "wait":
                    started.set()
                    await release.wait()
                return (await context.storage.async_get("settings")).data

            with patch.object(store, "async_module_context", new=AsyncMock(side_effect=AssertionError("Invalid registration touched storage"))):
                await expect(ValueError, runtime.async_register_module(manifest("invalid_handler"), lambda c, r: r, schema_version=1))
                missing_dependency = ModuleManifest("missing_storage", "Synthetic", ModuleVersion(1, 0, 0), 1)
                await expect(ValueError, runtime.async_register_module(missing_dependency, handler, schema_version=1))
            context = await runtime.async_register_module(manifest("synthetic_context"), handler, schema_version=1)
            assert context.project_id == store.project_id == "module-context-a"
            assert calls == []
            await runtime.async_system_status()
            assert calls == []
            await context.storage.async_put("settings", {"value": 42}, expected_revision=None)
            assert await runtime.registry.async_call("synthetic_context", "peek") == {"value": 42}
            with patch.object(store, "async_module_context", new=AsyncMock(side_effect=AssertionError("Duplicate registration touched storage"))):
                await expect(ValueError, runtime.async_register_module(manifest("synthetic_context"), handler, schema_version=1))
            project = json.loads(store.export()["project_json"])
            project["name"] = "Same project, changed name"
            await store.async_import(json.dumps(project), expected_revision=store.revision)
            assert await runtime.registry.async_call("synthetic_context", "peek") == {"value": 42}
            pending = asyncio.create_task(runtime.registry.async_call("synthetic_context", "wait"))
            await started.wait()
            project["name"] = "Changed during module request"
            await store.async_import(json.dumps(project), expected_revision=store.revision)
            release.set()
            await expect(ModuleUnavailable, pending)
            assert runtime.registry.states()["synthetic_context"].status == "disabled"
            runtime.registry.set_enabled("synthetic_context", True)
            assert await runtime.registry.async_call("synthetic_context", "peek") == {"value": 42}
            before_switch = len(calls)
            project["id"] = "module-context-b"
            await store.async_import(json.dumps(project), expected_revision=store.revision)
            await expect(ModuleUnavailable, runtime.registry.async_call("synthetic_context", "peek"))
            assert len(calls) == before_switch
            assert (await context.storage.async_get("settings")).data == {"value": 42}
            other_context = await store.async_module_context(manifest("synthetic_context"), schema_version=1)
            assert other_context.project_id == "module-context-b"
            assert await other_context.storage.async_get("settings") is None
            await runtime.async_stop()

            # Stop owns the registration lock too; an in-flight preparation
            # cannot publish a live handler after shutdown has begun.
            runtime = BaseRuntime(store)
            await runtime.async_start()
            prepared, finish = asyncio.Event(), asyncio.Event()
            original_open = store.async_module_context

            async def delayed_open(*args, **kwargs):
                result = await original_open(*args, **kwargs)
                prepared.set()
                await finish.wait()
                return result

            with patch.object(store, "async_module_context", side_effect=delayed_open):
                pending = asyncio.create_task(runtime.async_register_module(manifest("delayed_context"), handler, schema_version=1))
                await prepared.wait()
                stopping = asyncio.create_task(runtime.async_stop())
                await asyncio.sleep(0)
                stopping.cancel()
                await asyncio.sleep(0)
                assert not stopping.done()
                finish.set()
                await expect(ModuleUnavailable, pending)
                await expect(asyncio.CancelledError, stopping)
            assert "delayed_context" not in runtime.registry.states()
            await runtime.async_stop()

            runtime = BaseRuntime(store)
            await runtime.async_start()
            prepared, finish = asyncio.Event(), asyncio.Event()
            with patch.object(store, "async_module_context", side_effect=delayed_open):
                pending = asyncio.create_task(runtime.async_register_module(manifest("changed_context"), handler, schema_version=1))
                await prepared.wait()
                project["name"] = "Changed while preparing context"
                await store.async_import(json.dumps(project), expected_revision=store.revision)
                finish.set()
                await expect(ModuleUnavailable, pending)
            assert "changed_context" not in runtime.registry.states()
            await runtime.async_stop()


async def load_forecast_module_runtime_checks(hass):
    """Exercise the actual feature through HA runtime; supplied synthetic data only."""
    from threading import get_ident
    from custom_components.pohl_solutions_energiemanager.base_runtime import BaseRuntime
    from custom_components.pohl_solutions_energiemanager.core.modules import ModuleExecutionError, ModuleUnavailable
    from custom_components.pohl_solutions_energiemanager.forecasting import LoadObservation
    from custom_components.pohl_solutions_energiemanager.load_forecast_module import CONFIG_SCHEMA_VERSION, MANIFEST, LoadForecastModule, LoadForecastRequest
    from custom_components.pohl_solutions_energiemanager.project_store import ProjectStore

    async def expect(error, operation):
        try:
            await operation
        except error:
            return
        raise AssertionError(f"Expected {error.__name__}")

    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))):
            store = ProjectStore(hass)
            await store.async_load()
            await store.async_ensure_project("Synthetic forecast module", "forecast-runtime")
            runtime = BaseRuntime(store)
            await runtime.async_start()
            calls, worker_threads = [], []
            entered, release = asyncio.Event(), asyncio.Event()
            release.set()
            loop_thread = get_ident()

            async def executor(operation):
                calls.append(True)
                entered.set()
                await release.wait()
                def work():
                    worker_threads.append(get_ident())
                    return operation()
                return await hass.async_add_executor_job(work)

            pending = None
            try:
                context = await runtime.async_register_module(
                    MANIFEST, LoadForecastModule(executor), schema_version=CONFIG_SCHEMA_VERSION)
                await runtime.async_system_status()
                assert not calls
                assert await context.storage.async_get("settings") is None
                now = datetime(2026, 11, 25, tzinfo=timezone.utc)
                request = LoadForecastRequest([LoadObservation(now - timedelta(days=1), 12)],
                                              [now], now, timezone.utc)
                await context.storage.async_put("settings", {"min_sample_days": 1}, expected_revision=None)
                result = await runtime.registry.async_call(MANIFEST.module_id, request)
                assert result[0].p50_kw == 12 and all(t != loop_thread for t in worker_threads)
                await context.storage.async_put("settings", {"invalid": True}, expected_revision=1)
                await expect(ModuleExecutionError, runtime.registry.async_call(MANIFEST.module_id, request))
                assert runtime.registry.states()[MANIFEST.module_id].status == "failed"
                assert (await runtime.registry.async_call("core"))["planning_only"] is True
                await runtime.async_system_status()
                assert runtime.registry.states()[MANIFEST.module_id].status == "failed"
                await context.storage.async_put("settings", {"min_sample_days": 1}, expected_revision=2)
                runtime.registry.reset_failure(MANIFEST.module_id)
                assert (await runtime.registry.async_call(MANIFEST.module_id, request))[0].p50_kw == 12
                entered.clear()
                release.clear()
                pending = asyncio.create_task(runtime.registry.async_call(MANIFEST.module_id, request))
                await asyncio.wait_for(entered.wait(), timeout=5)
                await context.storage.async_put('settings', {'min_sample_days': 1, 'half_life_days': 1}, expected_revision=3)
                release.set()
                await expect(ModuleUnavailable, pending)
                assert runtime.registry.states()[MANIFEST.module_id].status == 'ready'
                assert (await runtime.registry.async_call(MANIFEST.module_id, request))[0].p50_kw == 12
                entered.clear()
                release.clear()
                pending = asyncio.create_task(runtime.registry.async_call(MANIFEST.module_id, request))
                await asyncio.wait_for(entered.wait(), timeout=5)
                project = json.loads(store.export()["project_json"])
                project["name"] = "Synthetic revision change during forecast"
                await store.async_import(json.dumps(project), expected_revision=store.revision)
                release.set()
                await expect(ModuleUnavailable, pending)
                assert runtime.registry.states()[MANIFEST.module_id].status == "disabled"
                assert (await context.storage.async_get("settings")).revision == 4
            finally:
                release.set()
                if pending is not None:
                    await asyncio.gather(pending, return_exceptions=True)
                await runtime.async_stop()
            before = len(calls)
            await expect(ModuleUnavailable, runtime.registry.async_call(MANIFEST.module_id, request))
            await expect(ModuleUnavailable, runtime.registry.async_call("core"))
            assert len(calls) == before


async def unload_shared_cleanup_checks(hass, entry, sibling, admin_ws):
    """Cleanup registrations after injected post-shutdown errors/abort signals."""
    from homeassistant.components import frontend
    from custom_components.pohl_solutions_energiemanager import async_setup_entry, async_unload_entry
    from custom_components.pohl_solutions_energiemanager.base_runtime import DATA_BASE_RUNTIME
    from custom_components.pohl_solutions_energiemanager.const import DOMAIN
    from custom_components.pohl_solutions_energiemanager.panel import PANEL_URL
    from custom_components.pohl_solutions_energiemanager.project_store import DATA_PROJECT_STORE

    async def expect(error, operation):
        try:
            await operation
        except error:
            return
        raise AssertionError(f"Expected {error.__name__}")

    async def assert_unloaded():
        assert DOMAIN not in hass.data
        assert DATA_BASE_RUNTIME not in hass.data and DATA_PROJECT_STORE not in hass.data
        for service in ("replan", "import_project", "export_project", "project_status"):
            assert not hass.services.has_service(DOMAIN, service)
        assert PANEL_URL not in hass.data[frontend.DATA_PANELS]
        response = await admin_ws("pohl_energy/project/get")
        assert response["error"]["code"] == "not_loaded"

    for target in ("runtime", "coordinator"):
        for error in (OSError, asyncio.CancelledError):
            assert await async_setup_entry(hass, entry)
            owner = hass.data[DATA_BASE_RUNTIME] if target == "runtime" else hass.data[DOMAIN][entry.entry_id]
            method = "async_stop" if target == "runtime" else "async_shutdown"
            original = getattr(owner, method)

            async def fail_after_cleanup():
                await original()
                raise error("Synthetic shutdown signal after owned work")

            with patch.object(owner, method, side_effect=fail_after_cleanup):
                await expect(error, async_unload_entry(hass, entry))
            await assert_unloaded()

    # A failed non-last coordinator must not remove the shared resources used
    # by the sibling. Then the sibling can still unload them normally.
    assert await async_setup_entry(hass, entry)
    assert await async_setup_entry(hass, sibling)
    shared_runtime = hass.data[DATA_BASE_RUNTIME]
    shared_store = hass.data[DATA_PROJECT_STORE]
    coordinator = hass.data[DOMAIN][entry.entry_id]
    original = coordinator.async_shutdown

    async def non_last_failure():
        await original()
        raise OSError("Synthetic non-last coordinator shutdown signal")

    with patch.object(coordinator, "async_shutdown", side_effect=non_last_failure):
        await expect(OSError, async_unload_entry(hass, entry))
    assert hass.data[DATA_BASE_RUNTIME] is shared_runtime
    assert hass.data[DATA_PROJECT_STORE] is shared_store
    assert set(hass.data[DOMAIN]) == {sibling.entry_id}
    assert PANEL_URL in hass.data[frontend.DATA_PANELS]
    assert hass.services.has_service(DOMAIN, "project_status")
    assert (await admin_ws("pohl_energy/project/get"))["success"]
    assert await async_unload_entry(hass, sibling)
    await assert_unloaded()


async def fresh_project_creation_checks(hass):
    from threading import Event

    from custom_components.pohl_solutions_energiemanager.core.storage import ModuleStorage
    from custom_components.pohl_solutions_energiemanager.project_store import ProjectConflictError, ProjectStore

    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))):
            store = ProjectStore(hass)
            await store.async_load()
            with patch.object(ModuleStorage, "migrate", side_effect=sqlite3.OperationalError("CI failed creation")):
                try:
                    await store.async_ensure_project("Failed", "failed")
                except OSError:
                    pass
                else:
                    raise AssertionError("Failed project creation was accepted")
            assert store.export()["project_json"] is None
            peer = ProjectStore(hass)
            await peer.async_load()
            await store.async_ensure_project("Fresh CI", "fresh")
            assert json.loads(store.export()["project_json"])["schema_version"] == 2
            assert (await store.async_storage_health())["schema_version"] == 2
            try:
                await peer.async_ensure_project("Other name", "other")
            except ProjectConflictError:
                pass
            else:
                raise AssertionError("Competing creation overwrote the project")
            assert peer.snapshot() == store.snapshot()
            restarted = ProjectStore(hass)
            await restarted.async_load()
            await restarted.async_ensure_project("Ignored name", "ignored")
            assert restarted.snapshot() == store.snapshot()

    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))):
            store = ProjectStore(hass)
            await store.async_load()
            started, release = Event(), Event()
            create = store._sync_create_project

            def delayed_create(*args):
                started.set()
                if not release.wait(5):
                    raise OSError("CI creation release timeout")
                return create(*args)

            with patch.object(store, "_sync_create_project", side_effect=delayed_create):
                task = asyncio.create_task(store.async_ensure_project("Cancelled create", "cancelled"))
                try:
                    assert await hass.async_add_executor_job(started.wait, 5)
                    task.cancel()
                    await asyncio.sleep(0)
                    assert not task.done()
                finally:
                    release.set()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                else:
                    raise AssertionError("Creation swallowed cancellation")
            restarted = ProjectStore(hass)
            await restarted.async_load()
            assert restarted.snapshot() == store.snapshot()
            assert json.loads(restarted.export()["project_json"])["schema_version"] == 2


async def fresh_runtime_project_checks(hass, admin_ws):
    from homeassistant.config_entries import ConfigEntry, ConfigEntryState

    from custom_components.pohl_solutions_energiemanager import async_setup_entry, async_unload_entry
    from custom_components.pohl_solutions_energiemanager.const import DOMAIN

    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))):
            entry = ConfigEntry(
                version=1, minor_version=1, domain=DOMAIN, title="Fresh runtime CI",
                data={"name": "Fresh runtime CI", "project_only": True}, options={}, source="user",
                unique_id=None, discovery_keys=MappingProxyType({}), subentries_data=(),
                state=ConfigEntryState.SETUP_IN_PROGRESS,
            )
            with patch.object(hass.config_entries, "async_setup", new=AsyncMock(return_value=True)):
                await hass.config_entries.async_add(entry)
            assert await async_setup_entry(hass, entry)
            try:
                initial = (await admin_ws("pohl_energy/project/get"))["result"]
                project = json.loads(initial["project_json"])
                assert project["schema_version"] == 2 and project["plants"] == []
                assert project["name"] == "Fresh runtime CI"
                project["plants"] = [{"id": "plant", "name": "CI Anlage", "grid_ids": []}]
                response = await admin_ws("pohl_energy/project/set", project_json=json.dumps(project),
                                          expected_revision=initial["revision"])
                assert response["success"], response
                saved = response["result"]
                assert saved["summary"]["counts"]["plants"] == 1
            finally:
                assert await async_unload_entry(hass, entry)
            assert await async_setup_entry(hass, entry)
            try:
                assert (await admin_ws("pohl_energy/project/get"))["result"] == saved
            finally:
                assert await async_unload_entry(hass, entry)


async def sqlite_project_version_checks(hass):
    """Exercise v1 and v2 ProjectStore persistence without migrating on setup."""
    from custom_components.pohl_solutions_energiemanager.const import DOMAIN
    from custom_components.pohl_solutions_energiemanager.core.project_migration import (
        commit_project_v2,
        preview_project_v2,
    )
    from custom_components.pohl_solutions_energiemanager.core.project_v2 import migrate_project_v1_to_v2
    from custom_components.pohl_solutions_energiemanager.core.storage import SQLiteStorage, StorageSchemaError
    from custom_components.pohl_solutions_energiemanager.project_store import ProjectConflictError, ProjectStore

    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))):
            await seed_v1_project(hass, "CI Versionspruefung", "version_fixture")
            first = ProjectStore(hass)
            await first.async_load()
            await first.async_ensure_project("Must preserve v1", "another_fixture")
            original = first.export()["project_json"]
            source = json.loads(original)
            assert source["schema_version"] == 1
            old_revision = first.revision
            draft = migrate_project_v1_to_v2(source)
            try:
                await first.async_import(json.dumps(draft), expected_revision=old_revision)
            except ValueError:
                pass
            else:
                raise AssertionError("A v2 import implicitly migrated v1 storage")

            stale = ProjectStore(hass)
            await stale.async_load()
            assert stale.snapshot() == first.snapshot()
            assert (await stale.async_storage_health())["schema_version"] == 1
            assert stale.revision == old_revision

            def explicit_migration():
                repository = SQLiteStorage(root / ".storage" / f"{DOMAIN}.sqlite3")
                namespace = repository.for_module("global", "project", schema_version=1)
                assert namespace.get("original_v1") is None
                preview = preview_project_v2(namespace)
                commit_project_v2(namespace, expected_revision=preview.source_revision,
                                  expected_sha256=preview.source_sha256)

            await hass.async_add_executor_job(explicit_migration)
            reopened = ProjectStore(hass)
            await reopened.async_load()
            assert (await reopened.async_storage_health())["schema_version"] == 2
            assert json.loads(reopened.export()["project_json"]) == draft

            try:
                await stale.async_import(original, expected_revision=old_revision)
            except ProjectConflictError:
                pass
            else:
                raise AssertionError("A stale v1 writer overwrote the migrated project")
            assert stale.snapshot() == reopened.snapshot()
            assert (await stale.async_storage_health())["schema_version"] == 2

            before = reopened.snapshot()
            revision = reopened.revision
            exported = reopened.export()["project_json"]
            assert exported == json.dumps(json.loads(exported), ensure_ascii=False, separators=(",", ":"))
            duplicate = exported.replace('"schema_version":2', '"schema_version":1,"schema_version":2', 1)
            assert duplicate != exported
            for invalid in (original, duplicate):
                try:
                    await reopened.async_import(invalid, expected_revision=revision)
                except ValueError:
                    pass
                else:
                    raise AssertionError("A wrong-version or malformed v2 import was accepted")
                assert reopened.snapshot() == before

            await reopened.async_import(exported, expected_revision=revision)
            assert reopened.snapshot() == before
            edited = {
                **draft, "name": "Anlagenprojekt \u00e4",
                "plants": [{"id": "plant", "name": "CI Anlage", "grid_ids": ["grid"]}],
                "grids": [{"id": "grid", "name": "CI Netzanschluss"}],
                "nodes": [{"id": "root", "name": "CI HAK", "grid_id": "grid", "parent_id": None}],
            }
            await reopened.async_import(json.dumps(edited), expected_revision=revision)
            try:
                await reopened.async_import(exported, expected_revision=revision)
            except ProjectConflictError:
                pass
            else:
                raise AssertionError("A stale v2 content revision overwrote a newer edit")
            after_edit = ProjectStore(hass)
            await after_edit.async_load()
            assert after_edit.snapshot() == reopened.snapshot()
            assert json.loads(after_edit.export()["project_json"]) == edited
            summary = after_edit.status()["summary"]
            assert summary["schema_version"] == 2 and summary["counts"]["plants"] == 1
            assert summary["issues"] == [{"code": "grid_measurement_missing", "grid_id": "grid"}]

    # A broken v2 namespace must not restore legacy data over the active schema.
    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))):
            legacy = root / ".storage" / f"{DOMAIN}.project"
            legacy.parent.mkdir()
            raw = json.dumps({"version": 1, "key": f"{DOMAIN}.project", "data": source}).encode("utf-8")
            legacy.write_bytes(raw)
            repository = SQLiteStorage(root / ".storage" / f"{DOMAIN}.sqlite3")
            await hass.async_add_executor_job(repository.initialize)
            namespace = await hass.async_add_executor_job(
                lambda: repository.for_module("global", "project", schema_version=2))
            invalid_store = ProjectStore(hass)
            try:
                await invalid_store.async_load()
            except StorageSchemaError:
                pass
            else:
                raise AssertionError("A broken v2 namespace silently restored the legacy project")
            assert invalid_store.export()["project_json"] is None
            assert await hass.async_add_executor_job(namespace.get, "active") is None
            assert legacy.read_bytes() == raw


async def websocket_history_read_checks(hass, admin_ws, non_admin_ws):
    """Separate explicit admin preparation from read-only, synthetic history pages."""
    from dataclasses import fields

    from custom_components.pohl_solutions_energiemanager.base_runtime import BaseRuntime, DATA_BASE_RUNTIME
    from custom_components.pohl_solutions_energiemanager.const import DOMAIN
    from custom_components.pohl_solutions_energiemanager.core.history import PowerHistorySample
    from custom_components.pohl_solutions_energiemanager.core.history_storage import PowerHistoryStorage
    from custom_components.pohl_solutions_energiemanager.core.project_v2 import migrate_project_v1_to_v2
    from custom_components.pohl_solutions_energiemanager.project_store import DATA_PROJECT_STORE, ProjectStore

    command = "pohl_energy/history/read"
    prepare_command = "pohl_energy/history/prepare"
    now = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
    args = {"expected_revision": "0" * 64, "grid_id": "grid_main", "channel_id": "power_grid",
            "start": now.isoformat(), "end": (now + timedelta(seconds=2)).isoformat()}
    missing = await admin_ws(command, **args)
    assert missing["error"]["code"] == "not_loaded", missing
    missing = await admin_ws(prepare_command, expected_revision=args["expected_revision"])
    assert missing["error"]["code"] == "not_loaded", missing
    sentinel = object()
    keys = (DOMAIN, DATA_PROJECT_STORE, DATA_BASE_RUNTIME)
    previous = {key: hass.data.get(key, sentinel) for key in keys}
    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))), patch.object(
                type(hass.states), "get", side_effect=AssertionError("History WS fetched HA state")), patch(
                "custom_components.pohl_solutions_energiemanager.base_runtime.ReadOnlyConnectionManager",
                side_effect=AssertionError("History WS constructed a device connection manager")):
            store = ProjectStore(hass)
            await store.async_load()
            await store.async_ensure_project("Synthetic websocket history", "ws-history-fixture")
            project = migrate_project_v1_to_v2(json.loads(
                (ROOT / "examples/simple-project.json").read_text(encoding="utf-8")))
            await store.async_import(json.dumps(project), expected_revision=store.revision)
            runtime = BaseRuntime(store)
            await runtime.async_start()
            hass.data[DOMAIN] = {"synthetic_history_entry": object()}
            hass.data[DATA_PROJECT_STORE] = store
            hass.data[DATA_BASE_RUNTIME] = runtime
            args["expected_revision"] = store.revision
            before = store.snapshot()

            def no_history_schema():
                with sqlite3.connect(store._repository.path) as connection:
                    return connection.execute(
                        "SELECT name FROM sqlite_master WHERE name LIKE 'power_history_%'").fetchall() == []

            def prepared_database():
                with sqlite3.connect(store._repository.path) as connection:
                    marker = connection.execute("SELECT singleton,schema_version FROM power_history_meta").fetchall()
                    archives = [(project_id, revision, json.loads(body)) for project_id, revision, body in connection.execute(
                        "SELECT project_id,project_revision,body FROM power_history_revisions")]
                    count = connection.execute("SELECT COUNT(*) FROM power_history_samples").fetchone()[0]
                return marker, archives, count

            try:
                with patch.object(runtime, "async_read_history", new=AsyncMock(
                        side_effect=AssertionError("Non-admin entered history runtime"))):
                    denied = await non_admin_ws(command, **args)
                    assert denied["error"]["code"] == "unauthorized", denied
                with patch.object(runtime, "async_prepare_history", new=AsyncMock(
                        side_effect=AssertionError("Non-admin entered history preparation"))):
                    denied = await non_admin_ws(prepare_command, expected_revision=store.revision)
                    assert denied["error"]["code"] == "unauthorized", denied
                assert await hass.async_add_executor_job(no_history_schema)
                stale = await admin_ws(prepare_command, expected_revision="0" * 64)
                assert stale["error"]["code"] == "conflict", stale
                assert await hass.async_add_executor_job(no_history_schema)
                unprepared = await admin_ws(command, **args)
                assert unprepared["error"]["code"] == "invalid_history_request", unprepared
                assert await hass.async_add_executor_job(no_history_schema)
                for failure in (OSError("synthetic secret prepare path"), sqlite3.OperationalError("synthetic secret prepare SQL")):
                    with patch.object(runtime, "async_prepare_history", new=AsyncMock(side_effect=failure)):
                        failed = await admin_ws(prepare_command, expected_revision=store.revision)
                        assert failed["error"]["code"] == "storage_error", failed
                        assert "synthetic secret" not in json.dumps(failed)
                assert await hass.async_add_executor_job(no_history_schema)
                prepared = await admin_ws(prepare_command, expected_revision=store.revision)
                assert prepared["success"] and prepared["result"] == {
                    "project_id": project["id"], "revision": store.revision}, prepared
                expected_database = ([(1, 1)], [(project["id"], store.revision, project)], 0)
                assert await hass.async_add_executor_job(prepared_database) == expected_database
                empty = await admin_ws(command, **args)
                assert empty["success"] and empty["result"] == {
                    "schema_version": 1, "project_id": project["id"], "revision": store.revision,
                    "unit": "kW", "time_basis": "recorded_at", "samples": [], "next_after": None}, empty
                repeated = await admin_ws(prepare_command, expected_revision=store.revision)
                assert repeated["success"] and repeated["result"] == prepared["result"], repeated
                assert await hass.async_add_executor_job(prepared_database) == expected_database
                assert store.snapshot() == before
                samples = tuple(PowerHistorySample(
                    record_id, project["id"], "grid_main", "grid_primary", "power_grid", "synthetic:ws-source",
                    store.revision, now, None, now, None, ("source_unconfigured",))
                    for record_id in ("quality_a", "quality_b"))
                await runtime.async_append_history(samples, expected_revision=store.revision)

                def serialized(sample):
                    values = {field.name: getattr(sample, field.name) for field in fields(sample)}
                    for key in ("recorded_at", "measured_at", "received_at"):
                        values[key] = values[key].isoformat(timespec="microseconds") if values[key] is not None else None
                    values["issues"] = list(sample.issues)
                    return values

                first = await admin_ws(command, **args, limit=1)
                assert first["success"], first
                page = first["result"]
                assert page == {"schema_version": 1, "project_id": project["id"], "revision": store.revision,
                    "unit": "kW", "time_basis": "recorded_at", "samples": [serialized(samples[0])],
                    "next_after": {"recorded_at": now.isoformat(timespec="microseconds"), "record_id": "quality_a"}}
                second = await admin_ws(command, **args, limit=1, after=page["next_after"])
                assert second["success"] and second["result"]["samples"] == [serialized(samples[1])], second
                last = await admin_ws(command, **args, limit=1, after=second["result"]["next_after"])
                assert last["success"] and last["result"]["samples"] == [] and last["result"]["next_after"] is None, last
                complete = await admin_ws(command, **args)
                assert complete["success"] and complete["result"]["samples"] == [serialized(p) for p in samples], complete
                assert complete["result"]["next_after"] is None
                with patch.object(PowerHistoryStorage, "read_samples", side_effect=AssertionError("Invalid request reached SQL")):
                    for change in ({"start": now.replace(tzinfo=None).isoformat()},
                                   {"limit": True},
                                   {"end": args["start"]}, {"end": (now + timedelta(days=32)).isoformat()},
                                   {"after": {"recorded_at": now.replace(tzinfo=None).isoformat(), "record_id": "quality_a"}},
                                   {"after": {"recorded_at": (now - timedelta(seconds=1)).isoformat(), "record_id": "quality_a"}}):
                        invalid = await admin_ws(command, **{**args, **change})
                        assert invalid["error"]["code"] == "invalid_history_request", invalid
                    for change in ({"grid_id": "../other"}, {"after": {"recorded_at": args["start"]}}):
                        invalid = await admin_ws(command, **{**args, **change})
                        assert invalid["error"]["code"] == "invalid_format", invalid
                    conflict = await admin_ws(command, **{**args, "expected_revision": "0" * 64})
                    assert conflict["error"]["code"] == "conflict", conflict
                for failure in (OSError("synthetic secret path"), sqlite3.OperationalError("synthetic secret SQL")):
                    with patch.object(PowerHistoryStorage, "read_samples", side_effect=failure):
                        failed = await admin_ws(command, **args)
                        assert failed["error"]["code"] == "storage_error", failed
                        assert "synthetic secret" not in json.dumps(failed)
                assert store.snapshot() == before
                hass.data.pop(DATA_BASE_RUNTIME)
                unloaded = await admin_ws(command, **args)
                assert unloaded["error"]["code"] == "not_loaded", unloaded
                unloaded = await admin_ws(prepare_command, expected_revision=store.revision)
                assert unloaded["error"]["code"] == "not_loaded", unloaded
            finally:
                try:
                    await runtime.async_stop()
                finally:
                    for key, value in previous.items():
                        if value is sentinel:
                            hass.data.pop(key, None)
                        else:
                            hass.data[key] = value


async def websocket_project_migration_checks(hass, admin_ws, non_admin_ws, original):
    from custom_components.pohl_solutions_energiemanager.const import DOMAIN
    from custom_components.pohl_solutions_energiemanager.core.storage import SQLiteStorage

    preview_command = "pohl_energy/project/migration_preview"
    commit_command = "pohl_energy/project/migrate"
    revision = original["revision"]
    expected = {"expected_revision": revision}
    for command, args in ((preview_command, expected), (commit_command, {**expected, "source_revision": 1})):
        denied = await non_admin_ws(command, **args)
        assert denied["error"]["code"] == "unauthorized", denied
    stale_preview = await admin_ws(preview_command, expected_revision="0" * 64)
    assert stale_preview["error"]["code"] == "conflict", stale_preview

    response = await admin_ws(preview_command, **expected)
    assert response["success"], response
    preview = response["result"]
    assert preview["revision"] == revision
    assert type(preview["source_revision"]) is int and preview["source_revision"] > 0
    source = json.loads(original["project_json"])
    draft = json.loads(preview["project_json"])
    assert draft == {**source, "schema_version": 2, "plants": []}
    assert preview["project_json"] == json.dumps(draft, ensure_ascii=False, separators=(",", ":"))
    assert (await admin_ws("pohl_energy/project/get"))["result"] == original

    # Even an identical save changes SQLite's revision. The old preview cannot
    # be used to authorize migration merely because the content SHA stayed equal.
    saved = await admin_ws("pohl_energy/project/set", project_json=original["project_json"], **expected)
    assert saved["success"] and saved["result"] == original, saved
    stale = await admin_ws(commit_command, source_revision=preview["source_revision"], **expected)
    assert stale["error"]["code"] == "conflict", stale
    assert (await admin_ws("pohl_energy/project/get"))["result"] == original

    refreshed = (await admin_ws(preview_command, **expected))["result"]
    assert refreshed["source_revision"] == preview["source_revision"] + 1
    migrated = await admin_ws(commit_command, source_revision=refreshed["source_revision"], **expected)
    assert migrated["success"], migrated
    snapshot = migrated["result"]
    assert snapshot["revision"] != revision
    assert json.loads(snapshot["project_json"]) == json.loads(refreshed["project_json"])
    assert snapshot["summary"]["schema_version"] == 2
    assert (await admin_ws("pohl_energy/project/get"))["result"] == snapshot
    system = (await admin_ws("pohl_energy/system/get"))["result"]
    assert system["database"]["schema_version"] == 2
    repeated = await admin_ws(commit_command, source_revision=refreshed["source_revision"], **expected)
    assert repeated["error"]["code"] == "conflict", repeated

    def read_backup():
        repository = SQLiteStorage(hass.config.path(".storage", f"{DOMAIN}.sqlite3"))
        namespace = repository.for_module("global", "project", schema_version=2)
        return namespace.get("original_v1").data

    assert await hass.async_add_executor_job(read_backup) == source
    return snapshot


async def cancelled_project_migration_check(hass):
    from threading import Event

    from custom_components.pohl_solutions_energiemanager.project_store import ProjectStore

    with tempfile.TemporaryDirectory() as isolated:
        root = Path(isolated)
        with patch.object(hass.config, "path", side_effect=lambda *parts: str(root.joinpath(*parts))):
            await seed_v1_project(hass, "CI Migrationsabbruch", "cancel_fixture")
            store = ProjectStore(hass)
            await store.async_load()
            await store.async_ensure_project("Must preserve v1", "another_fixture")
            preview = await store.async_migration_preview(store.revision)
            started, release = Event(), Event()
            commit = store._sync_migrate_project

            def delayed_commit(*args):
                started.set()
                if not release.wait(5):
                    raise OSError("CI migration release timeout")
                return commit(*args)

            with patch.object(store, "_sync_migrate_project", side_effect=delayed_commit):
                task = asyncio.create_task(store.async_migrate_project(preview["revision"], preview["source_revision"]))
                try:
                    assert await hass.async_add_executor_job(started.wait, 5)
                    task.cancel()
                    await asyncio.sleep(0)
                    assert not task.done()
                finally:
                    release.set()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                else:
                    raise AssertionError("Migration swallowed cancellation")
            reloaded = ProjectStore(hass)
            await reloaded.async_load()
            assert reloaded.snapshot() == store.snapshot()
            assert_cached_project_revision(store)
            assert_cached_project_revision(reloaded)
            assert json.loads(reloaded.export()["project_json"]) == json.loads(preview["project_json"])


async def websocket_measurement_simulation_checks(hass, admin_ws, non_admin_ws, active):
    from custom_components.pohl_solutions_energiemanager.const import DOMAIN
    from custom_components.pohl_solutions_energiemanager.core.project_v2 import migrate_project_v1_to_v2
    from custom_components.pohl_solutions_energiemanager.project_store import ProjectStore

    fixture = json.loads((ROOT / "examples" / "simple-project.json").read_text(encoding="utf-8"))
    project = migrate_project_v1_to_v2(fixture)
    command = "pohl_energy/project/simulate_measurement"
    saved = await admin_ws("pohl_energy/project/set", project_json=json.dumps(project),
                           expected_revision=active["revision"])
    assert saved["success"], saved
    args = {"measurement_id": "grid_primary", "raw_value": 2500, "polarity": -1,
            "expected_revision": saved["result"]["revision"]}
    denied = await non_admin_ws(command, **args)
    assert denied["error"]["code"] == "unauthorized", denied
    unconfigured = await admin_ws(command, **args)
    assert unconfigured["error"]["code"] == "invalid_project", unconfigured

    project["channels"][0].update(unit="W", source={"kind": "modbus", "address": 0,
                                                   "function_code": 4, "data_type": "s32", "scale": 0.5})
    project["devices"][0].update(connection_id="connection_main", unit_id=2)
    saved = await admin_ws("pohl_energy/project/set", project_json=json.dumps(project),
                           expected_revision=args["expected_revision"])
    assert saved["success"], saved
    snapshot = saved["result"]
    args["expected_revision"] = snapshot["revision"]
    database = Path(hass.config.path(".storage", f"{DOMAIN}.sqlite3"))
    before = await hass.async_add_executor_job(database.read_bytes)
    response = await admin_ws(command, **args)
    assert response["success"], response
    assert response["result"] == {
        "simulated": True, "measurement_id": "grid_primary", "channel_id": "power_grid",
        "raw_unit": "W", "scale": 0.5, "polarity": -1, "kw": -1.25, "source_kind": "modbus",
    }
    for changes in ({"measurement_id": "missing"}, {"raw_value": True}, {"polarity": True}):
        invalid = await admin_ws(command, **{**args, **changes})
        assert invalid["error"]["code"] == "invalid_project", invalid
    stale = await admin_ws(command, **{**args, "expected_revision": "0" * 64})
    assert stale["error"]["code"] == "conflict", stale
    assert (await admin_ws("pohl_energy/project/get"))["result"] == snapshot
    assert await hass.async_add_executor_job(database.read_bytes) == before

    register_args = {"expected_revision": snapshot["revision"], "measurement_id": "grid_primary",
                     "registers": [0, 2500], "byte_order": "big", "word_order": "big", "polarity": -1}
    denied = await non_admin_ws(command, **register_args)
    assert denied["error"]["code"] == "unauthorized", denied
    with patch("asyncio.open_connection", new=AsyncMock(side_effect=AssertionError("Register simulation opened a connection"))) as connect:
        simulated = await admin_ws(command, **register_args)
        assert simulated["success"], simulated
        assert simulated["result"] == {**response["result"], "registers": [0, 2500],
            "decoded_value": 2500, "connection_id": "connection_main", "unit_id": 2,
            "byte_order": "big", "word_order": "big"}
        for changes in ({"raw_value": 2500}, {"registers": [1]}, {"registers": []},
                        {"registers": [True, 0]}, {"registers": [65536, 0]},
                        {"registers": [0, 0, 0]}, {"byte_order": "auto"}):
            rejected = await admin_ws(command, **{**register_args, **changes})
            assert not rejected["success"], rejected
        missing_order = {key: value for key, value in register_args.items() if key != "word_order"}
        assert not (await admin_ws(command, **missing_order))["success"]
        stale_registers = await admin_ws(command, **{**register_args, "expected_revision": "0" * 64})
        assert stale_registers["error"]["code"] == "conflict", stale_registers
        connect.assert_not_called()
    assert (await admin_ws("pohl_energy/project/get"))["result"] == snapshot
    assert await hass.async_add_executor_job(database.read_bytes) == before

    # An identical save advances the SQLite revision, but the mapping is still
    # the one the caller confirmed. A changed SHA instead requires a new preview.
    peer = ProjectStore(hass)
    await peer.async_load()
    await peer.async_import(snapshot["project_json"], expected_revision=snapshot["revision"])
    before = await hass.async_add_executor_job(database.read_bytes)
    assert (await admin_ws(command, **args))["result"] == response["result"]
    assert await hass.async_add_executor_job(database.read_bytes) == before

    project["channels"][0]["source"]["scale"] = 1.0
    await peer.async_import(json.dumps(project), expected_revision=snapshot["revision"])
    before = await hass.async_add_executor_job(database.read_bytes)
    conflict = await admin_ws(command, **args)
    assert conflict["error"]["code"] == "conflict", conflict
    refreshed = (await admin_ws("pohl_energy/project/get"))["result"]
    assert refreshed == peer.snapshot()
    assert refreshed["revision"] != snapshot["revision"]
    register_conflict = await admin_ws(command, **register_args)
    assert register_conflict["error"]["code"] == "conflict", register_conflict
    retried = await admin_ws(command, **{**args, "expected_revision": refreshed["revision"]})
    assert retried["result"] == {**response["result"], "scale": 1.0, "kw": -2.5}
    assert await hass.async_add_executor_job(database.read_bytes) == before


async def main() -> None:
    from aiohttp import web
    from homeassistant.auth import auth_manager_from_config
    from homeassistant.components import frontend, panel_custom
    from homeassistant.components.network import async_get_adapters
    from homeassistant.components.websocket_api.connection import ActiveConnection
    from homeassistant.components.websocket_api.http import WebSocketAdapter
    from homeassistant.config_entries import ConfigEntries, ConfigEntry, ConfigEntryState
    from homeassistant.core import Context, HomeAssistant
    from homeassistant.exceptions import ServiceValidationError
    from homeassistant.helpers import device_registry, entity_registry
    from homeassistant.helpers.storage import get_internal_store_manager

    from custom_components.pohl_solutions_energiemanager import async_setup_entry, async_unload_entry
    from custom_components.pohl_solutions_energiemanager.config_flow import (
        PohlSolutionsConfigFlow,
        PohlSolutionsOptionsFlow,
    )
    from custom_components.pohl_solutions_energiemanager.base_runtime import DATA_BASE_RUNTIME
    from custom_components.pohl_solutions_energiemanager.const import BATTERY_DEFAULTS, DOMAIN, VERSION
    from custom_components.pohl_solutions_energiemanager.coordinator import PohlEnergyCoordinator
    from custom_components.pohl_solutions_energiemanager.price_sources import PriceSourceLoader
    from custom_components.pohl_solutions_energiemanager.panel import PANEL_URL
    from custom_components.pohl_solutions_energiemanager.project_store import DATA_PROJECT_STORE, ProjectStore
    from custom_components.pohl_solutions_energiemanager.sensor import DESCRIPTIONS, PohlEnergySensor
    from custom_components.pohl_solutions_energiemanager.sensor import async_setup_entry as async_setup_sensors

    with tempfile.TemporaryDirectory() as folder:
        hass = HomeAssistant(folder)
        # HomeAssistant() alone has no ConfigEntries manager. Mirror the relevant
        # HA bootstrap prerequisites before exercising integration lifecycle and
        # persistence; retain real managers rather than a fake service container.
        hass.config_entries = ConfigEntries(hass, {})
        await get_internal_store_manager(hass).async_initialize()
        await hass.config_entries.async_initialize()
        await device_registry.async_load(hass)
        await entity_registry.async_load(hass)
        hass.auth = await auth_manager_from_config(hass, [], [])
        admin = await hass.auth.async_create_user("CI admin")
        non_admin = await hass.auth.async_create_user("CI non-admin")
        assert admin.is_admin and not non_admin.is_admin

        class StaticHTTPHarness:
            """Only static HTTP registration is isolated; HA panel/WS stay real."""

            def __init__(self):
                self.paths = []

            async def async_register_static_paths(self, configs):
                self.paths.extend(configs)

        hass.http = static_http = StaticHTTPHarness()

        async def ws_client(user):
            queue = asyncio.Queue()
            token = await hass.auth.async_create_refresh_token(user, client_id="https://ci.invalid")
            connection = ActiveConnection(
                WebSocketAdapter(logging.getLogger("pohl.ha_smoke.ws"), {"connid": user.id}),
                hass, queue.put_nowait, user, token,
            )

            async def request(command, **kwargs):
                connection.async_handle({"id": connection.last_id + 1, "type": command, **kwargs})
                response = await asyncio.wait_for(queue.get(), timeout=5)
                return json.loads(response) if isinstance(response, (str, bytes)) else response

            return request
        # Normal HA bootstrap loads network before shared HTTP is used.
        await async_get_adapters(hass)
        coordinator = None
        extra_coordinators = []
        runner = None
        try:
            await revision_cache_checks(hass)
            await project_history_context_checks(hass)
            await runtime_history_lifecycle_checks(hass)
            await runtime_history_record_checks(hass)
            await runtime_ha_history_state_checks(hass)
            await runtime_history_prune_checks(hass)
            await module_history_optin_checks(hass)
            await sqlite_migration_checks(hass)
            await connection_lifecycle_checks(hass)
            await module_context_registration_checks(hass)
            await load_forecast_module_runtime_checks(hass)
            await fresh_project_creation_checks(hass)
            await sqlite_project_version_checks(hass)
            await cancelled_project_migration_check(hass)
            now = datetime.now(timezone.utc)
            start = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0)
            rows = [{
                "start": (start + timedelta(minutes=15 * i)).isoformat(),
                "duration_hours": .25, "pv_kw": 80.0 if i < 8 else 0.0,
                "load_kw": 20.0, "import_price_eur_kwh": .3,
                "export_price_eur_kwh": .05,
            } for i in range(16)]
            hass.states.async_set("sensor.pohl_test_forecast", "ready", {"slots": rows})
            hass.states.async_set("sensor.pohl_test_soc", "50", {"unit_of_measurement": "%"})
            entry = ConfigEntry(
                version=1, minor_version=1, domain=DOMAIN, title="CI test only",
                data={"forecast_entity": "sensor.pohl_test_forecast",
                      "soc_entity": "sensor.pohl_test_soc"},
                options={}, source="user", unique_id=None,
                discovery_keys=MappingProxyType({}), subentries_data=(),
            )
            project_flow = PohlSolutionsConfigFlow()
            project_flow.hass = hass
            form = await project_flow.async_step_user()
            assert form["type"] == "form" and form["step_id"] == "user"
            assert {key.schema for key in form["data_schema"].schema} == {"name"}
            invalid_name = await project_flow.async_step_user({"name": "   "})
            assert invalid_name["errors"] == {"name": "invalid_name"}
            project_created = await project_flow.async_step_user({"name": "  Project CI  "})
            assert project_created["type"] == "create_entry"
            assert project_created["title"] == "Project CI"
            assert project_created["data"] == {"name": "Project CI", "project_only": True}
            # Existing simulation remains available in options, never first setup.
            flow = PohlSolutionsOptionsFlow()
            flow.hass = hass
            flow.handler = entry.entry_id
            with patch.object(hass.config_entries, "async_get_known_entry", return_value=entry):
                menu = await flow.async_step_init()
                assert menu["type"] == "menu" and menu["menu_options"] == ["project", "simulation"]
                missing = await flow.async_step_simulation({})
                assert missing["errors"] == {"forecast_entity": "required_source", "soc_entity": "required_source"}
                mode_form = await flow.async_step_simulation({"forecast_entity": "sensor.pohl_test_forecast", "soc_entity": "sensor.pohl_test_soc"})
                assert mode_form["step_id"] == "prices"
                details_form = await flow.async_step_prices({"import_price_mode": "fixed", "export_price_mode": "entity"})
                assert details_form["step_id"] == "price_details"
                battery_form = await flow.async_step_price_details({
                    "import_price_unit": "ct_kwh", "import_fixed_price": 30.0,
                    "import_price_multiplier": 1.0, "import_price_adder_eur_kwh": 0.0,
                    "export_price_entity": "sensor.pohl_test_prices", "export_price_unit": "eur_mwh",
                    "export_price_multiplier": 1.0, "export_price_adder_eur_kwh": 0.0,
                })
                assert battery_form["step_id"] == "battery"
                created = await flow.async_step_battery(BATTERY_DEFAULTS)
                assert created["type"] == "create_entry"
                assert created["data"]["import_price_mode"] == "fixed"
                assert created["data"]["project_only"] is False
                unchanged_flow = PohlSolutionsOptionsFlow()
                unchanged_flow.hass = hass
                unchanged_flow.handler = entry.entry_id
                await unchanged_flow.async_step_simulation({"forecast_entity": "sensor.pohl_test_forecast", "soc_entity": "sensor.pohl_test_soc"})
                no_details = await unchanged_flow.async_step_prices({"import_price_mode": "forecast", "export_price_mode": "forecast"})
                assert no_details["step_id"] == "battery"
                project_option = await flow.async_step_project({})
                assert project_option["data"] == {"project_only": True}
            project_entry = ConfigEntry(
                version=1, minor_version=1, domain=DOMAIN, title="Project CI",
                data=project_created["data"], options={}, source="user", unique_id=None,
                discovery_keys=MappingProxyType({}), subentries_data=(),
                state=ConfigEntryState.SETUP_IN_PROGRESS,
            )
            await seed_v1_project(hass, "Project CI", project_entry.entry_id)
            # Register the fixture with the real manager before creating legacy
            # entity-registry rows; lifecycle calls remain explicit below.
            with patch.object(hass.config_entries, "async_setup", new=AsyncMock(return_value=True)):
                await hass.config_entries.async_add(project_entry)
            project_coordinator = PohlEnergyCoordinator(hass, project_entry)
            extra_coordinators.append(project_coordinator)
            project_result = await project_coordinator._async_update_data()
            assert project_result["status"] == "project_only" and not project_result["valid"]
            project_coordinator.async_set_updated_data(project_result)
            assert PohlEnergySensor(project_coordinator, project_entry, DESCRIPTIONS[0]).native_value == "project_only"

            # Run integration service lifecycle, isolating only HA platform forwarding.
            with patch.object(hass.config_entries, "async_forward_entry_setups", new=AsyncMock()), patch.object(
                hass.config_entries, "async_unload_platforms", new=AsyncMock(return_value=True),
            ):
                with patch.object(hass.config_entries, "async_forward_entry_setups", new=AsyncMock(side_effect=asyncio.CancelledError)):
                    try:
                        await async_setup_entry(hass, project_entry)
                    except asyncio.CancelledError:
                        pass
                    else:
                        raise AssertionError("Setup cancellation was swallowed")
                assert DATA_PROJECT_STORE not in hass.data and DOMAIN not in hass.data
                assert PANEL_URL not in hass.data.get(frontend.DATA_PANELS, {})
                original_register_panel = panel_custom.async_register_panel

                async def partially_register_then_fail(*args, **kwargs):
                    await original_register_panel(*args, **kwargs)
                    raise RuntimeError("CI partial panel registration failure")

                with patch.object(panel_custom, "async_register_panel", new=partially_register_then_fail):
                    try:
                        await async_setup_entry(hass, project_entry)
                    except RuntimeError:
                        pass
                    else:
                        raise AssertionError("Partial panel registration failure was swallowed")
                assert DATA_PROJECT_STORE not in hass.data and DOMAIN not in hass.data
                assert PANEL_URL not in hass.data.get(frontend.DATA_PANELS, {})
                # A conflicting real registry entry forces panel registration
                # failure. Cleanup must preserve that foreign panel and remove
                # this integration's partially created runtime resources.
                frontend.async_register_built_in_panel(
                    hass, component_name="custom", frontend_url_path=PANEL_URL,
                    sidebar_title="Existing foreign panel",
                )
                try:
                    await async_setup_entry(hass, project_entry)
                except ValueError:
                    pass
                else:
                    raise AssertionError("Conflicting panel registration was accepted")
                assert frontend.DATA_PANELS in hass.data
                assert hass.data[frontend.DATA_PANELS][PANEL_URL].sidebar_title == "Existing foreign panel"
                assert DATA_PROJECT_STORE not in hass.data and DOMAIN not in hass.data
                assert not hass.services.has_service(DOMAIN, "import_project")
                admin_ws = await ws_client(admin)
                non_admin_ws = await ws_client(non_admin)
                await websocket_history_read_checks(hass, admin_ws, non_admin_ws)
                before_loaded = await admin_ws("pohl_energy/project/get")
                assert before_loaded["error"]["code"] == "not_loaded"
                frontend.async_remove_panel(hass, PANEL_URL)
                assert await async_setup_entry(hass, project_entry)
                try:
                    panel = hass.data[frontend.DATA_PANELS][PANEL_URL]
                    assert panel.sidebar_title == "Energiemanager" and panel.require_admin is True
                    assert panel.config["_panel_custom"]["name"] == "pohl-energy-manager-panel"
                    assert panel.config["_panel_custom"]["module_url"].startswith("/pohl-energy-assets/pohl-panel.js?v=")
                    assert len(static_http.paths) == 1
                    registry = entity_registry.async_get(hass)
                    legacy_rows = {}
                    for description, disabled_by in zip(
                        DESCRIPTIONS[1:],
                        (None, entity_registry.RegistryEntryDisabler.USER,
                         entity_registry.RegistryEntryDisabler.DEVICE,
                         entity_registry.RegistryEntryDisabler.INTEGRATION),
                        strict=True,
                    ):
                        registered = registry.async_get_or_create(
                            "sensor", DOMAIN, f"{project_entry.entry_id}_{description.key}",
                            config_entry=project_entry, suggested_object_id=f"legacy_{description.key}",
                            disabled_by=disabled_by,
                        )
                        registry.async_update_entity(registered.entity_id, name=f"My {description.key}")
                        legacy_rows[description.key] = registered.entity_id
                    sensor_entities = []
                    await async_setup_sensors(hass, project_entry, lambda entities: sensor_entities.extend(entities))
                    assert len(sensor_entities) == 1 and sensor_entities[0].entity_description.key == "status"
                    assert registry.async_get(legacy_rows["schedule"]).disabled_by == entity_registry.RegistryEntryDisabler.INTEGRATION
                    assert registry.async_get(legacy_rows["current_power"]).disabled_by == entity_registry.RegistryEntryDisabler.USER
                    assert registry.async_get(legacy_rows["next_power"]).disabled_by == entity_registry.RegistryEntryDisabler.DEVICE
                    assert registry.async_get(legacy_rows["savings_eur"]).disabled_by == entity_registry.RegistryEntryDisabler.INTEGRATION
                    simulation_entry = ConfigEntry(
                        version=1, minor_version=1, domain=DOMAIN, title="Existing simulation",
                        entry_id=project_entry.entry_id, data={"project_only": False},
                        options={}, source="user", unique_id=None,
                        discovery_keys=MappingProxyType({}), subentries_data=(),
                    )
                    simulation_entities = []
                    await async_setup_sensors(hass, simulation_entry, lambda entities: simulation_entities.extend(entities))
                    assert len(simulation_entities) == len(DESCRIPTIONS)
                    assert registry.async_get(legacy_rows["schedule"]).disabled_by is None
                    assert registry.async_get(legacy_rows["savings_eur"]).disabled_by is None
                    assert registry.async_get(legacy_rows["current_power"]).disabled_by == entity_registry.RegistryEntryDisabler.USER
                    assert registry.async_get(legacy_rows["next_power"]).disabled_by == entity_registry.RegistryEntryDisabler.DEVICE
                    for key, entity_id in legacy_rows.items():
                        assert registry.async_get(entity_id).name == f"My {key}"
                        assert registry.async_get_entity_id("sensor", DOMAIN, f"{project_entry.entry_id}_{key}") == entity_id
                    await async_setup_sensors(hass, project_entry, lambda entities: list(entities))
                    assert registry.async_get(legacy_rows["schedule"]).disabled_by == entity_registry.RegistryEntryDisabler.INTEGRATION
                    for command, args in (
                        ("pohl_energy/system/get", {}),
                        ("pohl_energy/project/get", {}),
                        ("pohl_energy/project/set", {"project_json": "{}", "expected_revision": "irrelevant"}),
                    ):
                        denied = await non_admin_ws(command, **args)
                        assert denied["error"]["code"] == "unauthorized", denied
                    for service, args in (("export_project", {}), ("project_status", {}), ("import_project", {"project_json": "{}"})):
                        try:
                            await hass.services.async_call(
                                DOMAIN, service, args, blocking=True, return_response=True,
                                context=Context(user_id=non_admin.id),
                            )
                        except ServiceValidationError:
                            pass
                        else:
                            raise AssertionError(f"Non-admin accessed {service}")
                    system = (await admin_ws("pohl_energy/system/get"))["result"]
                    assert system["product_version"] == VERSION and system["planning_only"] is True
                    assert system["database"]["backend"] == "sqlite" and system["database"]["project_persisted"] is True
                    assert {module["id"] for module in system["modules"]} == {"core", "storage", "project"}
                    assert {module["id"]: module["version"] for module in system["modules"]} == {
                        "core": "0.1.11", "storage": "0.1.0", "project": "0.1.4"}
                    assert all(module["status"] == "ready" for module in system["modules"])
                    assert DATA_BASE_RUNTIME in hass.data
                    empty = await hass.services.async_call(DOMAIN, "project_status", {}, blocking=True, return_response=True)
                    assert empty["has_project"] is True
                    assert empty["summary"]["name"] == "Project CI"
                    assert all(count == 0 for count in empty["summary"]["counts"].values())
                    fixture = {
                        "format": "pohl-energy-project", "schema_version": 1,
                        "id": "ci-project", "name": "CI project", "mode": "planning_only",
                        "grids": [], "areas": [], "nodes": [], "connections": [],
                        "devices": [], "channels": [], "measurements": [], "settings": {},
                    }
                    imported = await hass.services.async_call(
                        DOMAIN, "import_project", {"project_json": json.dumps(fixture)}, blocking=True, return_response=True,
                    )
                    assert imported["has_project"] is True and imported["planning_only"] is True
                    exported = await hass.services.async_call(DOMAIN, "export_project", {}, blocking=True, return_response=True)
                    assert json.loads(exported["project_json"]) == fixture
                    snapshot = (await admin_ws("pohl_energy/project/get"))["result"]
                    assert snapshot["project_json"] == exported["project_json"]
                    assert snapshot["revision"] == exported["revision"] and snapshot["planning_only"] is True
                    changed = {**fixture, "name": "Changed through native HA panel"}
                    saved = await admin_ws(
                        "pohl_energy/project/set", project_json=json.dumps(changed), expected_revision=snapshot["revision"],
                    )
                    assert saved["success"] and saved["result"]["revision"] != snapshot["revision"]
                    stale = await admin_ws(
                        "pohl_energy/project/set", project_json=json.dumps(fixture), expected_revision=snapshot["revision"],
                    )
                    assert stale["error"]["code"] == "conflict"
                    invalid_ws = await admin_ws(
                        "pohl_energy/project/set", project_json="{}", expected_revision=saved["result"]["revision"],
                    )
                    assert invalid_ws["error"]["code"] == "invalid_project"
                    assert (await admin_ws("pohl_energy/project/get"))["result"] == saved["result"]
                    restored = await admin_ws(
                        "pohl_energy/project/set", project_json=json.dumps(fixture), expected_revision=saved["result"]["revision"],
                    )
                    assert restored["success"] and restored["result"]["revision"] == exported["revision"]
                    await hass.data[DATA_PROJECT_STORE].async_ensure_project("Must not overwrite", "another_entry")
                    assert hass.data[DATA_PROJECT_STORE].export() == exported
                    reloaded_store = ProjectStore(hass)
                    await reloaded_store.async_load()
                    assert reloaded_store.export() == exported
                    try:
                        await hass.services.async_call(
                            DOMAIN, "import_project", {"project_json": '{"invalid":true}'}, blocking=True,
                        )
                    except ServiceValidationError:
                        pass
                    else:
                        raise AssertionError("Invalid import was accepted")
                    assert hass.data[DATA_PROJECT_STORE].export() == exported
                    altered = {**fixture, "name": "Must not become active"}
                    # SQLite errors must preserve the previously active project.
                    with patch.object(hass.data[DATA_PROJECT_STORE], "_sync_commit", side_effect=sqlite3.OperationalError("CI simulated database write failure")):
                        try:
                            await hass.data[DATA_PROJECT_STORE].async_import(json.dumps(altered))
                        except OSError:
                            pass
                        else:
                            raise AssertionError("SQLite write failure was ignored")
                    assert hass.data[DATA_PROJECT_STORE].export() == exported
                    disk_check = ProjectStore(hass)
                    await disk_check.async_load()
                    assert disk_check.export() == exported
                    # Read-back must confirm a successful transaction before activation.
                    with patch.object(hass.data[DATA_PROJECT_STORE], "_sync_commit", side_effect=OSError("CI simulated verification failure")):
                        try:
                            await hass.data[DATA_PROJECT_STORE].async_import(json.dumps(altered))
                        except OSError:
                            pass
                        else:
                            raise AssertionError("Verification failure was ignored")
                    assert hass.data[DATA_PROJECT_STORE].export() == exported
                    # An additional entry shares the same panel and project.
                    other_entry = ConfigEntry(
                        version=1, minor_version=1, domain=DOMAIN, title="Other CI entry",
                        data={"project_only": True}, options={}, source="user", unique_id=None,
                        discovery_keys=MappingProxyType({}), subentries_data=(),
                        state=ConfigEntryState.SETUP_IN_PROGRESS,
                    )
                    assert await async_setup_entry(hass, other_entry)
                    assert hass.data[DATA_PROJECT_STORE].export() == exported
                    assert await async_unload_entry(hass, other_entry)
                    assert PANEL_URL in hass.data[frontend.DATA_PANELS]
                finally:
                    assert await async_unload_entry(hass, project_entry)
                assert DATA_PROJECT_STORE not in hass.data
                assert DATA_BASE_RUNTIME not in hass.data
                assert not hass.services.has_service(DOMAIN, "import_project")
                assert not hass.services.has_service(DOMAIN, "export_project")
                assert not hass.services.has_service(DOMAIN, "project_status")
                assert not hass.services.has_service(DOMAIN, "replan")
                assert PANEL_URL not in hass.data[frontend.DATA_PANELS]
                unloaded_system = await admin_ws("pohl_energy/system/get")
                assert unloaded_system["error"]["code"] == "not_loaded"
                assert DATA_BASE_RUNTIME not in hass.data
                unloaded = await admin_ws("pohl_energy/project/get")
                assert unloaded["error"]["code"] == "not_loaded"
                unloaded_set = await admin_ws(
                    "pohl_energy/project/set", project_json="{}", expected_revision="unused",
                )
                assert unloaded_set["error"]["code"] == "not_loaded"
                assert await async_setup_entry(hass, project_entry)
                try:
                    assert len(static_http.paths) == 1
                    after_reload = (await admin_ws("pohl_energy/project/get"))["result"]
                    assert after_reload["project_json"] == exported["project_json"]
                    assert after_reload["revision"] == exported["revision"]
                    migrated_snapshot = await websocket_project_migration_checks(hass, admin_ws, non_admin_ws, after_reload)
                finally:
                    assert await async_unload_entry(hass, project_entry)
                assert await async_setup_entry(hass, project_entry)
                try:
                    assert (await admin_ws("pohl_energy/project/get"))["result"] == migrated_snapshot
                    await websocket_measurement_simulation_checks(hass, admin_ws, non_admin_ws, migrated_snapshot)
                finally:
                    assert await async_unload_entry(hass, project_entry)
                await unload_shared_cleanup_checks(hass, project_entry, other_entry, admin_ws)
                await fresh_runtime_project_checks(hass, admin_ws)
            coordinator = PohlEnergyCoordinator(hass, entry)
            result = await coordinator._async_update_data()
            assert result["valid"], result
            assert result["planning_only"] is True
            assert len(result["slots"]) == 16
            coordinator.async_set_updated_data(result)
            sensors = [PohlEnergySensor(coordinator, entry, desc) for desc in DESCRIPTIONS]
            assert sensors[0].native_value == "ready"
            assert sensors[1].native_value == 16
            assert isinstance(sensors[2].native_value, (int, float))
            # External price sources must work without embedded price fields.
            external_rows = [{key: value for key, value in row.items() if "price" not in key} for row in rows]
            price_rows = [{"start": row["start"], "duration_hours": .25, "value": -20.0} for row in rows]
            hass.states.async_set("sensor.pohl_test_forecast", "ready", {"slots": external_rows})
            hass.states.async_set("sensor.pohl_test_prices", "ready", {"prices": price_rows})
            external_entry = ConfigEntry(
                version=1, minor_version=1, domain=DOMAIN, title="External CI test",
                data=created["data"], options={}, source="user", unique_id=None,
                discovery_keys=MappingProxyType({}), subentries_data=(),
            )
            external_coordinator = PohlEnergyCoordinator(hass, external_entry)
            extra_coordinators.append(external_coordinator)
            external_result = await external_coordinator._async_update_data()
            assert external_result["valid"], external_result
            assert external_result["slots"][0]["import_price_eur_kwh"] == .3
            # The first slot can be partial. Duration weighting can differ by
            # a floating-point rounding step even for a constant price.
            assert isclose(external_result["slots"][0]["export_price_eur_kwh"], -.02, abs_tol=1e-12)

            # Exercise real async HTTP against a temporary local JSON server.
            app = web.Application()
            week_start = datetime(2026, 11, 2, tzinfo=timezone.utc)
            week_0 = int(week_start.timestamp() * 1000)
            week_1 = int((week_start + timedelta(days=7)).timestamp() * 1000)
            boundary = week_start + timedelta(days=6, hours=23, minutes=45)
            boundary_stamp = int(boundary.timestamp() * 1000)
            blocks_requested = []
            ambiguous_requests = []

            async def ambiguous_response(request):
                ambiguous_requests.append(True)
                if len(ambiguous_requests) == 1:
                    return web.Response(text='{"prices":[],"prices":[],"private":"synthetic-private"}',
                                        content_type='application/json')
                return web.json_response({"prices": price_rows})

            async def prices_response(request):
                return web.json_response({"prices": price_rows})

            async def smard_index(request):
                return web.json_response({"timestamps": [week_0, week_1]})

            async def smard_block(request):
                stamp = int(request.match_info["stamp"])
                blocks_requested.append(stamp)
                series = ([[week_0, None], [boundary_stamp, 100.0]] if stamp == week_0
                          else [[week_1, 200.0], [week_1 + 900000, 300.0]])
                return web.json_response({"series": series})

            app.router.add_get("/prices", prices_response)
            app.router.add_get("/ambiguous", ambiguous_response)
            app.router.add_get("/smard/index_quarterhour.json", smard_index)
            app.router.add_get("/smard/4169_DE_quarterhour_{stamp}.json", smard_block)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            boundary_loader = PriceSourceLoader(hass)
            ambiguous_url = f"http://127.0.0.1:{port}/ambiguous"
            try:
                await boundary_loader._json(ambiguous_url)
                raise AssertionError("Ambiguous price response accepted")
            except ValueError as error:
                assert str(error) == "Price source is unavailable or did not return valid JSON"
                assert error.__cause__ is None
            assert await boundary_loader._json(ambiguous_url) == {"prices": price_rows}
            assert await boundary_loader._json(ambiguous_url) == {"prices": price_rows}
            assert len(ambiguous_requests) == 2  # Failed payload was not cached; valid retry is cached.
            with patch("custom_components.pohl_solutions_energiemanager.price_sources.SMARD_BASE", f"http://127.0.0.1:{port}/smard"):
                loader = PriceSourceLoader(hass)
                periods = await loader._smard([
                    {"start": boundary, "duration_hours": .25},
                    {"start": boundary + timedelta(minutes=15), "duration_hours": .25},
                    {"start": boundary + timedelta(minutes=30), "duration_hours": .25},
                ])
                assert blocks_requested == [week_0, week_1]
                assert [period.price_eur_kwh for period in periods] == [.1, .2, .3]
            http_data = {**created["data"], "import_price_mode": "url",
                         "import_price_url": f"http://127.0.0.1:{port}/prices",
                         "import_price_unit": "eur_mwh", "export_price_mode": "fixed",
                         "export_fixed_price": 5.0, "export_price_unit": "ct_kwh"}
            http_entry = ConfigEntry(
                version=1, minor_version=1, domain=DOMAIN, title="HTTP CI test",
                data=http_data, options={}, source="user", unique_id=None,
                discovery_keys=MappingProxyType({}), subentries_data=(),
            )
            http_coordinator = PohlEnergyCoordinator(hass, http_entry)
            extra_coordinators.append(http_coordinator)
            http_result = await http_coordinator._async_update_data()
            assert http_result["valid"], http_result
            assert isclose(http_result["slots"][0]["import_price_eur_kwh"], -.02, abs_tol=1e-12)
            assert http_result["slots"][0]["export_price_eur_kwh"] == .05
            # No stale price data or forecast fallback after a selected source fails.
            hass.states.async_set("sensor.pohl_test_prices", "unavailable")
            failed_price = await external_coordinator._async_update_data()
            assert not failed_price["valid"] and failed_price["slots"] == []
            hass.states.async_set("sensor.pohl_test_forecast", "ready", {"slots": rows})
            hass.states.async_set("sensor.pohl_test_soc", "unavailable")
            invalid = await coordinator._async_update_data()
            assert not invalid["valid"] and invalid["slots"] == []
            assert "SOC" in invalid["error"], invalid
        finally:
            for extra in extra_coordinators:
                await extra.async_shutdown()
            if coordinator is not None:
                await coordinator.async_shutdown()
            if runner is not None:
                await runner.cleanup()
            # HA owns the shared HTTP session and closes it on its close event.
            await hass.async_stop(force=True)
        print("Real HA smoke passed: project-only setup, versioned project migration/persistence/services/unload, config flow, forecast migration, fixed/entity/HTTP prices, sensors, missing source/SOC; planning only.")


if __name__ == "__main__":
    asyncio.run(main())
