"""Tests for the local answer to the device's time request."""

from datetime import UTC, datetime
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from custom_components.petlibro_mqtt.protocol import parse_message
from custom_components.petlibro_mqtt.protocol.ntp import (
    TimeAnswerer,
    TimeAnswers,
    dst_transitions,
    is_time_request,
    time_reply,
)

EXAMPLES = Path(__file__).parents[2] / "docs" / "examples"


def _example(name: str) -> dict:
    return json.loads((EXAMPLES / name).read_text())


def _request():
    example = _example("device_to_cloud__NTP.json")
    return parse_message(example["topic"], json.dumps(example["payload"]))


def test_is_time_request() -> None:
    assert is_time_request(_request())
    answer = _example("cloud_to_device__NTP.json")
    assert not is_time_request(
        parse_message(answer["topic"], json.dumps(answer["payload"]))
    )
    other = _example("device_to_cloud__SERVER_CONFIG_GET.json")
    assert not is_time_request(
        parse_message(other["topic"], json.dumps(other["payload"]))
    )


def test_reply_matches_the_cloud() -> None:
    """Same answer as the cloud gave, apart from the ids."""
    cloud = _example("cloud_to_device__NTP.json")
    request = _request()
    now = datetime.fromtimestamp(cloud["payload"]["ts"] / 1000, UTC)
    reply = time_reply(request, ZoneInfo("Europe/Berlin"), now)
    assert reply.topic == cloud["topic"]
    assert reply.msg_id == request.msg_id
    assert reply.payload["msgId"] == request.msg_id
    assert len(reply.payload["linkId"]) == 32
    ignore = {"msgId", "linkId"}
    assert {k: v for k, v in reply.payload.items() if k not in ignore} == {
        k: v for k, v in cloud["payload"].items() if k not in ignore
    }


def test_dst_transitions_new_york() -> None:
    after = datetime(2026, 12, 13, tzinfo=UTC)
    assert dst_transitions(ZoneInfo("America/New_York"), after) == [
        (datetime(2027, 3, 14, 7, tzinfo=UTC), -4 * 3600),
        (datetime(2027, 11, 7, 6, tzinfo=UTC), -5 * 3600),
    ]


def test_zone_without_dst() -> None:
    now = datetime(2026, 12, 13, tzinfo=UTC)
    payload = time_reply(_request(), ZoneInfo("Asia/Kolkata"), now).payload
    assert payload["timezoneOffsetSeconds"] == 19800
    assert payload["timezone"] == 5.5
    assert payload["nextDSTOffsetSeconds"] == 19800
    assert payload["nextDSTTransitionTs"] == 0
    assert payload["secondNextDSTOffsetSeconds"] == 19800
    assert payload["secondNextDSTTransitionTs"] == 0


def test_one_time_answer_per_request() -> None:
    answers = TimeAnswers(keep=2)
    assert answers.claim("a", TimeAnswerer.CLOUD)
    assert not answers.claim("a", TimeAnswerer.LOCAL)
    assert answers.answered_by("a") is TimeAnswerer.CLOUD
    assert answers.claim("b", TimeAnswerer.LOCAL)
    # Bounded: the oldest is forgotten.
    assert answers.claim("c", TimeAnswerer.LOCAL)
    assert answers.answered_by("a") is None
    # Without msgId nothing can be matched: always answered.
    assert answers.claim(None, TimeAnswerer.LOCAL)
    assert answers.claim("", TimeAnswerer.LOCAL)
