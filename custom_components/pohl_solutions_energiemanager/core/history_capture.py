"""Prepare one supplied primary reading for history, without capture or I/O."""

from hashlib import sha256

from .history import PowerHistorySample, _utc
from .measurement_binding import RawPowerReading, bind_power_measurement
from .project_v2 import validate_project_document
from .storage import _encode


def prepare_power_history_sample(project, measurement_id, reading, *, record_id,
                                 polarity, recorded_at, max_age, max_skew) -> PowerHistorySample:
    """Use the normal channel binder and derive scope/revision from its project.

    All input is explicitly supplied. No device/state fetch, subscription,
    archive creation, database write, clock or retry is performed. The source
    ID is caller-supplied provenance, not authenticated device identity. A
    missing reading uses the binder's channel-ID fallback and stays invalid.
    Point samples are not complete interval means or energy quantities.
    """
    if reading is not None and not isinstance(reading, RawPowerReading):
        raise ValueError('A supplied raw power reading or None is required')
    snapshot = validate_project_document(project)
    revision = sha256(_encode(snapshot).encode('utf-8')).hexdigest()
    recorded_at = _utc(recorded_at)
    bound = bind_power_measurement(snapshot, measurement_id, reading, polarity=polarity,
                                   now=recorded_at, max_age=max_age, max_skew=max_skew)
    return PowerHistorySample(
        record_id, snapshot['id'], bound.value.grid_id, bound.measurement_id,
        bound.channel_id, bound.value.sources[0], revision, recorded_at,
        bound.value.oldest_measurement, bound.received_at, bound.value.power_kw,
        bound.value.issues)
