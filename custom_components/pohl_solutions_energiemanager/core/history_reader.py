"""Read-only project history port; callbacks are supplied explicitly by owner."""

from dataclasses import dataclass

from .history import _identity
from .history_storage import _archive_key, _prepare_history_query


@dataclass(frozen=True, slots=True)
class ModuleHistoryReader:
    """No SQL, initialization, archive or write interface; construction is inert.

    Runtime callbacks enforce the captured project and module lifecycle. This
    port alone does not authenticate data or define active-project ownership.
    """

    project_id: str
    _read: object
    _get_project: object

    def __post_init__(self):
        _identity(self.project_id)
        if not callable(self._read) or not callable(self._get_project):
            raise ValueError('Explicit async history callbacks are required')

    async def async_read_samples(self, grid_id, channel_id, *, start, end, limit=256, after=None):
        start, end, after = _prepare_history_query(
            self.project_id, grid_id, channel_id, start=start, end=end, limit=limit, after=after)
        return await self._read(grid_id, channel_id, start=start, end=end, limit=limit, after=after)

    async def async_get_project(self, project_revision):
        _archive_key(self.project_id, project_revision)
        return await self._get_project(project_revision)
