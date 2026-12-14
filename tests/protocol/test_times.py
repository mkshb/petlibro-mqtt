"""Tests for the UTC/local time-of-day conversion."""

from datetime import date, time
from zoneinfo import ZoneInfo

from custom_components.petlibro_mqtt.protocol.times import (
    format_hhmm,
    parse_hhmm,
    time_fields,
    utc_to_local,
)

BERLIN = ZoneInfo("Europe/Berlin")
WINTER = date(2026, 12, 13)
SUMMER = date(2026, 7, 1)


def test_parse_and_format() -> None:
    assert parse_hhmm("07:30") == time(7, 30)
    assert parse_hhmm("7:5") == time(7, 5)
    for bad in (None, "", "25:00", "07", "ab:cd", 730):
        assert parse_hhmm(bad) is None
    assert format_hhmm(time(7, 5)) == "07:05"


def test_utc_to_local() -> None:
    # The capture: sleepStartTimeUtc 02:00 was set as 03:00 in winter.
    assert utc_to_local("02:00", BERLIN, WINTER) == time(3, 0)
    assert utc_to_local("02:00", BERLIN, SUMMER) == time(4, 0)
    assert utc_to_local("23:30", BERLIN, WINTER) == time(0, 30)
    assert utc_to_local(None, BERLIN, WINTER) is None


def test_time_fields() -> None:
    # As the app sent it: cameraStartTime 08:00 + cameraStartTimeUtc 07:00.
    assert time_fields(
        time(8, 0), BERLIN, WINTER, "cameraStartTime", "cameraStartTimeUtc"
    ) == {"cameraStartTime": "08:00", "cameraStartTimeUtc": "07:00"}
    assert time_fields(time(0, 30), BERLIN, SUMMER, "a", "b") == {
        "a": "00:30",
        "b": "22:30",
    }
