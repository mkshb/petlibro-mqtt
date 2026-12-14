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
