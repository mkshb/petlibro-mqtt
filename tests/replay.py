"""Load the sanitized Luma capture for tests."""

from collections.abc import Iterator
import json
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"
# Settings walk-through: every function toggled once, one clean, one empty.
FIXTURE = FIXTURES / "luma_capture.jsonl"
# Two manual cleans with short device pauses (EXECUTE_SUSPEND/RESUME).
FIXTURE_CLEANS = FIXTURES / "luma_cleans.jsonl"
# Commands from Home Assistant: CLEAN, cancel, LEVELING, cancel.
FIXTURE_COMMANDS = FIXTURES / "luma_commands.jsonl"
# Sleep mode changed in the app (on, times, options, all day) and one end
# time set from Home Assistant.
FIXTURE_APP_SLEEP = FIXTURES / "luma_app_sleep.jsonl"
SERIAL = "LB0102030000DEADBEEF"
MODEL = "PLLB001"


def load_capture(fixture: Path = FIXTURE) -> Iterator[tuple[float, str, str]]:
    """Yield (timestamp, topic, raw JSON payload) for every MQTT message."""
    with fixture.open(encoding="utf-8") as file:
        for line in file:
            record = json.loads(line)
            yield record["ts"], record["topic"], json.dumps(record["payload"])


def device_messages(fixture: Path = FIXTURE) -> Iterator[tuple[float, str, str]]:
    """Only what the device published (dl/.../post)."""
    for ts, topic, payload in load_capture(fixture):
        if topic.startswith("dl/") and topic.endswith("/post"):
            yield ts, topic, payload


# Dockstream 2 Cordless (PLWF116), firmware 0.3.29: every setting in the app,
# filter reset, container lifted, taken off power (restart), water taken out
# on battery.
FIXTURE_FOUNTAIN = FIXTURES / "plwf116_capture.jsonl"
# The same fountain: update to firmware 0.3.62 (OTA_*), restart, scale
# calibration (WEIGHT_CLR_SERVICE), pump mode changed, power cycled.
FIXTURE_FOUNTAIN_UPDATE = FIXTURES / "plwf116_update.jsonl"
# The same fountain on 0.3.62, behind the integration's relay: water taken
# out and poured in step by step while watching its light, the empty
# container on the scale, a scale calibration, the low-water threshold
# changed in the app. See docs/protocol-fountain.md, "Water level".
FIXTURE_FOUNTAIN_WATER = FIXTURES / "plwf116_water.jsonl"
FOUNTAIN_SERIAL = "WF0402030000DEADBEEF"
FOUNTAIN_MODEL = "PLWF116"
