"""Explicit project-bound async history access, without automatic activation."""

from dataclasses import dataclass
from functools import partial

from .history import _identity
from .history_storage import (PowerHistoryStorage, _archive_key, _prepare_history_append,
                              _prepare_history_prune, _prepare_history_query)
from .module_context import _async_complete
from .project_v2 import validate_project_document
from .storage import _encode


@dataclass(frozen=True, slots=True)
class AsyncPowerHistory:
    """Fixed project scope, not proof of the active project's current revision.

    Trusted core code supplies the already owned history handle and executor.
    Construction does no I/O. No SQL, schema installation, implicit archive,
    device access or active-project switching is exposed through these methods.
    """

    project_id: str
    _handle: PowerHistoryStorage
    _executor: object

    def __post_init__(self):
        _identity(self.project_id)
        if not isinstance(self._handle, PowerHistoryStorage) or not callable(self._executor):
            raise ValueError('An explicit history owner and async executor are required')

    async def async_archive_project(self, project):
        snapshot = validate_project_document(project)
        if snapshot['id'] != self.project_id:
            raise ValueError('Project does not match the fixed history scope')
        _encode(snapshot)  # Enforce the stored-body bound before scheduling.
        return await _async_complete(self._executor, partial(self._handle.archive_project, snapshot))

    async def async_get_project(self, project_revision):
        _archive_key(self.project_id, project_revision)
        return await _async_complete(self._executor,
                                     partial(self._handle.get_project, self.project_id, project_revision))

    async def async_append_samples(self, project_revision, records):
        samples = _prepare_history_append(self.project_id, project_revision, records)
        return await _async_complete(self._executor,
                                     partial(self._handle.append_samples, self.project_id,
                                             project_revision, samples))

    async def async_read_samples(self, grid_id, channel_id, *, start, end, limit=256, after=None):
        start, end, after = _prepare_history_query(
            self.project_id, grid_id, channel_id, start=start, end=end, limit=limit, after=after)
        return await _async_complete(self._executor, partial(
            self._handle.read_samples, self.project_id, grid_id, channel_id,
            start=start, end=end, limit=limit, after=after))

    async def async_prune_samples(self, grid_id, channel_id, *, before, limit=256):
        """Explicit core maintenance; cancellation may follow a committed batch.

        Repeating this request may delete another batch, unlike append retries.
        No clock, policy, runtime grant or module permission is inferred.
        """
        before = _prepare_history_prune(self.project_id, grid_id, channel_id, before=before, limit=limit)
        return await _async_complete(self._executor, partial(
            self._handle.prune_samples, self.project_id, grid_id, channel_id, before=before, limit=limit))
