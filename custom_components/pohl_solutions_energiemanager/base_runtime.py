"""Actual in-process base modules backed by the active SQLite project store."""

import asyncio
from dataclasses import replace
import json
from typing import Any

from .adapters.connections import ReadOnlyConnectionManager
from .adapters.ha_measurement import prepare_ha_power_history_sample
from .adapters.modbus_measurement import read_modbus_power_measurement
from .const import NAME, VERSION
from .core.history_capture import prepare_power_history_sample
from .core.history_storage import (_archive_key, _prepare_history_append,
                                   _prepare_history_prune, _prepare_history_query)
from .core.history_reader import ModuleHistoryReader
from .core.modules import (
    ModuleDependency,
    ModuleExecutionError,
    ModuleManifest,
    ModuleRegistry,
    ModuleUnavailable,
    ModuleVersion,
)
from .project_store import ProjectConflictError, ProjectStore

DATA_BASE_RUNTIME = "pohl_solutions_energiemanager_base_runtime"
CORE_MODULE_VERSION = "0.1.11"
STORAGE_MODULE_VERSION = "0.1.0"
PROJECT_MODULE_VERSION = "0.1.4"


async def _async_drain(job):
    """Complete owned cleanup, including lock waits, before propagating abort."""
    cancelled = False
    while not job.done():
        try:
            await asyncio.shield(job)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            break
    if cancelled:
        if not job.cancelled():
            job.exception()
        raise asyncio.CancelledError
    return job.result()


class BaseRuntime:
    """Base services own lazy read-only transport; setup never reads devices."""

    def __init__(self, store: ProjectStore) -> None:
        self._store = store
        self.registry = ModuleRegistry()
        self._loaded = False
        self._stop_task = None
        self._stopped = False
        self._module_lock = asyncio.Lock()
        self._connection_lock = asyncio.Lock()
        self._history_lock = asyncio.Lock()
        self._history = None
        self._history_revision = None
        self._connections = None
        self._connection_revision = None
        core_version = ModuleVersion.parse(CORE_MODULE_VERSION)
        storage_version = ModuleVersion.parse(STORAGE_MODULE_VERSION)
        project_version = ModuleVersion.parse(PROJECT_MODULE_VERSION)
        compatible_minimum, compatible_upper = ModuleVersion(0, 1, 0), ModuleVersion(0, 2, 0)
        core_dependency = ModuleDependency("core", compatible_minimum, compatible_upper)
        storage_dependency = ModuleDependency("storage", compatible_minimum, compatible_upper)
        self.registry.register(ModuleManifest("core", "Grundmodul", core_version, 1), self._core)
        self.registry.register(ModuleManifest("storage", "Konfigurationsspeicher", storage_version, 1,
                                              (core_dependency,)), self._storage)
        self.registry.register(ModuleManifest("project", "Projektverwaltung", project_version, 1,
                                              (core_dependency, storage_dependency)), self._project)

    async def _core(self, request):
        return {"name": NAME, "product_version": VERSION, "planning_only": True}

    async def _storage(self, request):
        return await self._store.async_storage_health()

    async def _project(self, request):
        return self._store.snapshot()

    async def async_start(self) -> None:
        if self._stopped:
            raise RuntimeError("Stopped base runtime cannot restart; create a new runtime")
        self._loaded = True
        await self.async_system_status()

    async def _async_close_connections(self):
        if self._connections is None:
            return
        await _async_drain(asyncio.create_task(self._connections.async_close()))
        self._connections = None
        self._connection_revision = None

    async def async_stop(self) -> None:
        self._loaded = False
        self._stopped = True
        for manifest in self.registry.manifests():
            self.registry.set_enabled(manifest.module_id, False)
        if self._stop_task is None:
            self._stop_task = asyncio.create_task(self._async_stop_connections())
        await _async_drain(self._stop_task)

    async def _async_stop_connections(self):
        async with self._module_lock:
            async with self._history_lock:
                # All accepted history work drains before releasing this lock.
                self._history = None
                self._history_revision = None
            async with self._connection_lock:
                await self._async_close_connections()

    def _check_history_revision(self, expected_revision):
        if not self._loaded:
            raise RuntimeError('Base runtime is not loaded')
        if not isinstance(expected_revision, str) or expected_revision != self._store.revision:
            raise ProjectConflictError('Projektstand vor der Historienoperation aktualisieren.')

    def _history_for(self, expected_revision):
        self._check_history_revision(expected_revision)
        if (self._history is None or self._history_revision != expected_revision
                or self._history.project_id != self._store.project_id):
            raise ValueError('History must be explicitly prepared for this project revision')
        return self._history

    def _check_history_result(self, expected_revision, context):
        if (not self._loaded or expected_revision != self._store.revision
                or context.project_id != self._store.project_id or context is not self._history):
            raise ProjectConflictError('Historienergebnis gehört zu einem überholten Projektstand.')

    async def async_prepare_history(self, *, expected_revision):
        """Explicitly install/archive the current project; never called by status.

        Preparation may persist before cancellation/project changes are noticed.
        Do not expose the unguarded context outside this runtime owner.
        """
        self._check_history_revision(expected_revision)
        async with self._history_lock:
            self._check_history_revision(expected_revision)
            context = await self._store.async_history_context(expected_revision=expected_revision)
            if (not self._loaded or expected_revision != self._store.revision
                    or context.project_id != self._store.project_id):
                raise ProjectConflictError('Projektstand während der Historienvorbereitung geändert.')
            self._history = context
            self._history_revision = expected_revision
            return {'project_id': context.project_id, 'revision': expected_revision}

    async def async_append_history(self, records, *, expected_revision):
        self._check_history_revision(expected_revision)
        samples = _prepare_history_append(self._store.project_id, expected_revision, records)
        async with self._history_lock:
            context = self._history_for(expected_revision)
            result = await context.async_append_samples(expected_revision, samples)
            self._check_history_result(expected_revision, context)
            return result

    async def async_record_history_measurement(self, measurement_id, reading, *, expected_revision,
                                               record_id, polarity, recorded_at, max_age, max_skew):
        """Explicitly record a supplied decoded reading, never fetch a device.

        Prepare from the current project before any lock wait, then use the
        normal guarded append path. No implicit archive or clock is supplied.
        Stable IDs and identical inputs permit replay after ambiguous aborts.
        """
        self._check_history_revision(expected_revision)
        raw = self._store.export()['project_json']
        if raw is None:
            raise ValueError('A saved project is required for history recording')
        point = prepare_power_history_sample(
            json.loads(raw), measurement_id, reading, record_id=record_id, polarity=polarity,
            recorded_at=recorded_at, max_age=max_age, max_skew=max_skew)
        if point.project_revision != expected_revision:
            raise ProjectConflictError('Messwert gehört zu einem überholten Projektstand.')
        return await self.async_append_history((point,), expected_revision=expected_revision)

    async def async_record_ha_history_state(
        self, measurement_id, *, expected_revision, record_id, entity_id, state, unit,
        source_id, received_at, recorded_at, max_age, polarity, measured_at=None,
    ):
        """Record one explicitly delivered HA state, without querying HA.

        The source adapter performs unit/identity checks and freezes known
        times before the existing guarded append path waits for ownership.
        No automatic preparation, subscription or device access is enabled.
        """
        self._check_history_revision(expected_revision)
        raw = self._store.export()['project_json']
        if raw is None:
            raise ValueError('A saved project is required for history recording')
        point = prepare_ha_power_history_sample(
            json.loads(raw), measurement_id, record_id=record_id, entity_id=entity_id,
            state=state, unit=unit, source_id=source_id, received_at=received_at,
            recorded_at=recorded_at, max_age=max_age, polarity=polarity, measured_at=measured_at)
        if point.project_revision != expected_revision:
            raise ProjectConflictError('Messwert gehört zu einem überholten Projektstand.')
        return await self.async_append_history((point,), expected_revision=expected_revision)

    async def async_read_history(self, grid_id, channel_id, *, expected_revision,
                                 start, end, limit=256, after=None):
        self._check_history_revision(expected_revision)
        start, end, after = _prepare_history_query(
            self._store.project_id, grid_id, channel_id,
            start=start, end=end, limit=limit, after=after)
        async with self._history_lock:
            context = self._history_for(expected_revision)
            result = await context.async_read_samples(
                grid_id, channel_id, start=start, end=end, limit=limit, after=after)
            self._check_history_result(expected_revision, context)
            return result

    async def async_prune_history(self, grid_id, channel_id, *, expected_revision, before, limit=256):
        """Explicit core maintenance guarded by revision and runtime lifetime.

        A committed deletion survives cancellation or an obsolete result.
        Retrying may remove the next batch; read back instead of auto-retrying.
        """
        self._check_history_revision(expected_revision)
        before = _prepare_history_prune(
            self._store.project_id, grid_id, channel_id, before=before, limit=limit)
        async with self._history_lock:
            context = self._history_for(expected_revision)
            result = await context.async_prune_samples(grid_id, channel_id, before=before, limit=limit)
            self._check_history_result(expected_revision, context)
            return result

    async def async_get_history_project(self, project_revision, *, expected_revision):
        self._check_history_revision(expected_revision)
        _archive_key(self._store.project_id, project_revision)
        async with self._history_lock:
            context = self._history_for(expected_revision)
            result = await context.async_get_project(project_revision)
            self._check_history_result(expected_revision, context)
            return result

    async def async_register_module(self, manifest, handler, *, schema_version,
                                    compatible_versions=(), history_access=False):
        """Explicit trusted-code registration with the shared configuration scope.

        Registration never invokes the handler. The handler receives (context,
        request); no module is downloaded, discovered or started automatically.
        """
        if type(history_access) is not bool:
            raise ValueError('History access must be an explicit boolean')
        async with self._module_lock:
            if not self._loaded:
                raise RuntimeError("Base runtime is not loaded")
            self.registry.validate_registration(manifest, handler)
            if manifest.api_major != self.registry.API_MAJOR:
                raise ValueError("Module requires an unsupported context API")
            dependency = next((d for d in manifest.dependencies if d.module_id == "storage"), None)
            version = ModuleVersion.parse(STORAGE_MODULE_VERSION)
            if dependency is None or not dependency.minimum <= version < dependency.maximum_exclusive:
                raise ValueError("A compatible explicit storage dependency is required")
            project_id, revision = self._store.project_id, self._store.revision
            if history_access:
                core = next((d for d in manifest.dependencies if d.module_id == 'core'), None)
                current = ModuleVersion.parse(CORE_MODULE_VERSION)
                if (core is None or core.minimum < ModuleVersion(0, 1, 8)
                        or not core.minimum <= current < core.maximum_exclusive):
                    raise ValueError('History access requires an explicit compatible core dependency from 0.1.8')
                self._history_for(revision)
            context = await self._store.async_module_context(
                manifest, schema_version=schema_version,
                compatible_versions=compatible_versions)
            if (not self._loaded or self._store.project_id != project_id
                    or self._store.revision != revision):
                raise ModuleUnavailable("Project changed while preparing module context")
            if history_access:
                self._history_for(revision)

            def check_scope(expected_revision=None):
                if (not self._loaded or self._store.project_id != project_id
                        or (expected_revision is not None and self._store.revision != expected_revision)):
                    self.registry.set_enabled(manifest.module_id, False)
                    raise ModuleUnavailable("Module context or result is no longer current")

            if history_access:
                async def history_call(operation, *args, **kwargs):
                    check_scope()
                    entry = self.registry._entry(manifest.module_id)
                    if entry.state.status != 'ready':
                        raise ModuleUnavailable('Module history access is unavailable')
                    generation, call_revision = entry.generation, self._store.revision
                    try:
                        self._history_for(call_revision)
                    except ValueError:
                        # Same-project edits require explicit re-preparation,
                        # not a permanent failure of a healthy consumer module.
                        raise ModuleUnavailable('Module history requires preparation') from None
                    try:
                        result = await operation(*args, expected_revision=call_revision, **kwargs)
                    except Exception:
                        check_scope(call_revision)
                        if entry.generation != generation or entry.state.status != 'ready':
                            raise ModuleUnavailable('Module history access changed') from None
                        raise
                    check_scope(call_revision)
                    if entry.generation != generation or entry.state.status != 'ready':
                        raise ModuleUnavailable('Module history access changed')
                    return result

                async def read_history(*args, **kwargs):
                    return await history_call(self.async_read_history, *args, **kwargs)

                async def get_history_project(project_revision):
                    return await history_call(self.async_get_history_project, project_revision)

                context = replace(context, history=ModuleHistoryReader(
                    project_id, read_history, get_history_project))

            async def contextual(request):
                check_scope()
                call_revision = self._store.revision
                try:
                    result = await handler(context, request)
                except Exception:
                    check_scope(call_revision)
                    raise
                check_scope(call_revision)
                return result

            # Recheck duplicate/limit after awaited preparation as the public
            # registry may also have been changed by trusted code meanwhile.
            self.registry.register(manifest, contextual)
            return context

    async def async_read_registers(self, connection_id, *, expected_revision,
                                   unit_id, address, count, function_code=3):
        """Explicit internal read API; no service, polling or automatic activation.

        Bind to the local ProjectStore revision. Configuration changes drain the
        old owner before creating a new one; results from obsolete owners fail.
        This does not certify freshness of external edits or device measurements.
        """
        async with self._connection_lock:
            if not self._loaded:
                raise RuntimeError("Base runtime is not loaded")
            if not isinstance(expected_revision, str) or expected_revision != self._store.revision:
                raise ProjectConflictError("Projektstand vor dem Lesen aktualisieren.")
            if self._connection_revision != expected_revision:
                await self._async_close_connections()
                if not self._loaded or expected_revision != self._store.revision:
                    raise ProjectConflictError("Projektstand während des Verbindungswechsels geändert.")
                raw = self._store.export()["project_json"]
                if raw is None:
                    raise ValueError("A saved project is required before reading")
                project = json.loads(raw)
                self._connections = ReadOnlyConnectionManager(project["connections"])
                self._connection_revision = expected_revision
            manager = self._connections
        result = await manager.read_registers(connection_id, unit_id=unit_id,
                                              address=address, count=count,
                                              function_code=function_code)
        if (not self._loaded or manager is not self._connections
                or expected_revision != self._store.revision):
            raise ProjectConflictError("Leseergebnis gehört zu einem überholten Projektstand.")
        return result

    async def async_read_power_measurement(
        self, measurement_id, *, expected_revision, source_id, byte_order,
        word_order, polarity, max_age, measured_at=None, receipt_clock=None,
    ):
        """Explicitly read and bind one saved Modbus power mapping; no persistence.

        The adapter preserves verified caller-supplied source/time metadata.
        A transport reply alone never supplies a device measurement timestamp.
        """
        if not self._loaded:
            raise RuntimeError("Base runtime is not loaded")
        if not isinstance(expected_revision, str) or expected_revision != self._store.revision:
            raise ProjectConflictError("Projektstand vor dem Lesen aktualisieren.")
        raw = self._store.export()["project_json"]
        if raw is None:
            raise ValueError("A saved project is required before reading")
        project = json.loads(raw)
        runtime = self

        class Reader:
            def __init__(self, connection_id):
                self.connection_id = connection_id

            async def read_registers(self, *, unit_id, address, count, function_code=3):
                return await runtime.async_read_registers(
                    self.connection_id, expected_revision=expected_revision,
                    unit_id=unit_id, address=address, count=count,
                    function_code=function_code)

        result = await read_modbus_power_measurement(
            project, measurement_id, reader_for_connection=Reader,
            source_id=source_id, byte_order=byte_order, word_order=word_order,
            polarity=polarity, max_age=max_age, measured_at=measured_at,
            receipt_clock=receipt_clock)
        if not self._loaded or expected_revision != self._store.revision:
            raise ProjectConflictError("Leseergebnis gehört zu einem überholten Projektstand.")
        return result

    async def async_system_status(self) -> dict[str, Any]:
        if not self._loaded:
            raise RuntimeError("Base runtime is not loaded")
        database = {"backend": "sqlite", "schema_version": 1, "project_persisted": False}
        # Only these built-in handlers are diagnostic reads. Registered feature
        # handlers may perform work; opening status must not call or retry them.
        for module_id in ("core", "storage", "project"):
            if self.registry.states()[module_id].status == "failed":
                self.registry.reset_failure(module_id)
            try:
                result = await self.registry.async_call(module_id)
            except (ModuleExecutionError, ModuleUnavailable):
                continue
            if module_id == "storage":
                database = result
        states = self.registry.states()
        return {
            "product_version": VERSION,
            "database": database,
            "modules": [{"id": manifest.module_id, "name": manifest.name,
                         "version": str(manifest.version),
                         "status": states[manifest.module_id].status,
                         "reasons": list(states[manifest.module_id].reasons)}
                        for manifest in self.registry.manifests()],
            "planning_only": True,
        }
