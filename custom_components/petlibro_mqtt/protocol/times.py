"""Time-of-day settings: the device keeps "HH:MM" in UTC.

Pure Python, no Home Assistant imports.

The state carries only the UTC field (sleepStartTimeUtc). The app sends the
local and the UTC value together (sleepStartTime + sleepStartTimeUtc),
converted with the UTC offset of the day the setting is made.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, tzinfo
from typing import Any


def parse_hhmm(value: Any) -> time | None:
    """Parse "HH:MM", None if the value is not a valid time."""
    if not isinstance(value, str):
        return None
    try:
        hours, minutes = value.split(":")
        return time(int(hours), int(minutes))
    except ValueError:
        return None


def format_hhmm(value: time) -> str:
    """Format as "HH:MM"."""
    return f"{value.hour:02d}:{value.minute:02d}"


def utc_to_local(value: Any, tz: tzinfo, day: date) -> time | None:
    """A UTC "HH:MM" as local time of day, with the offset of `day`."""
    utc = parse_hhmm(value)
    if utc is None:
        return None
    return datetime.combine(day, utc, UTC).astimezone(tz).time()


def time_fields(
    local: time, tz: tzinfo, day: date, local_field: str, utc_field: str
) -> dict[str, str]:
    """ATTR_SET_SERVICE fields for a local time of day on `day`."""
    local_dt = datetime.combine(day, local.replace(second=0, microsecond=0), tz)
    utc = local_dt.astimezone(UTC).time()
    return {local_field: format_hhmm(local), utc_field: format_hhmm(utc)}
