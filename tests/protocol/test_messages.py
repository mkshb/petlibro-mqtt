"""Tests for topic and payload parsing."""

from collections import Counter
import json

import pytest

from custom_components.petlibro_mqtt.protocol import (
    Deduplicator,
    Direction,
    Topic,
    device_topic,
    device_uplink_filter,
    parse_message,
)
from tests.replay import SERIAL, load_capture


def test_topic_parse_device_post() -> None:
    topic = Topic.parse(f"dl/PLLB001/{SERIAL}/device/event/post")
    assert topic == Topic("PLLB001", SERIAL, "event", Direction.DEVICE)


def test_topic_parse_cloud_sub() -> None:
    topic = Topic.parse(f"dl/PLLB001/{SERIAL}/device/service/sub")
    assert topic is not None
    assert topic.direction is Direction.CLOUD
    assert topic.channel == "service"


@pytest.mark.parametrize(
    "raw",
    [
        "dl/PLLB001/device/broadcast/sub",
        "petlibro/bridge/petlibro-cloud/state",
        f"dl/PLLB001/{SERIAL}/device/event/other",
        f"dl/PLLB001/{SERIAL}/foo/event/post",
        "dl//x/device/event/post",
        "",
    ],
)
def test_topic_parse_rejects(raw: str) -> None:
    assert Topic.parse(raw) is None


def test_topic_builders() -> None:
    assert device_topic("PLLB001", SERIAL, "service", Direction.CLOUD) == (
        f"dl/PLLB001/{SERIAL}/device/service/sub"
    )
    assert (
        device_uplink_filter("PLLB001", SERIAL) == f"dl/PLLB001/{SERIAL}/device/+/post"
    )


def test_parse_message() -> None:
    msg = parse_message(
        f"dl/PLLB001/{SERIAL}/device/heart/post",
        b'{"cmd":"HEARTBEAT","rssi":-47,"msgId":"abc","ts":1}',
    )
    assert msg is not None
    assert msg.cmd == "HEARTBEAT"
    assert msg.msg_id == "abc"
    assert msg.payload["rssi"] == -47


@pytest.mark.parametrize("payload", [b"not json", b"[1,2]", b"", b"\xff\xfe"])
def test_parse_message_rejects_payload(payload: bytes) -> None:
    assert parse_message(f"dl/PLLB001/{SERIAL}/device/event/post", payload) is None


def test_parse_message_rejects_topic() -> None:
    assert parse_message("petlibro/bridge/state", b'{"cmd":"x"}') is None


def test_dedup_same_message() -> None:
    raw = json.dumps({"cmd": "ATTR_PUSH_EVENT", "msgId": "m1", "doorState": "OPEN"})
    first = parse_message(f"dl/PLLB001/{SERIAL}/device/event/post", raw)
    second = parse_message(f"dl/PLLB001/{SERIAL}/device/event/post", raw)
    assert first is not None and second is not None
    dedup = Deduplicator()
    assert not dedup.is_duplicate(first)
    assert dedup.is_duplicate(second)


def test_dedup_same_msgid_different_content() -> None:
    """The device reuses a msgId for messages sent in the same millisecond."""
    topic = f"dl/PLLB001/{SERIAL}/device/event/post"
    push = parse_message(topic, '{"cmd":"ATTR_PUSH_EVENT","msgId":"m1","a":1}')
    other = parse_message(topic, '{"cmd":"DEVICE_BENEFITS_EVENT","msgId":"m1"}')
    assert push is not None and other is not None
    dedup = Deduplicator()
    assert not dedup.is_duplicate(push)
    assert not dedup.is_duplicate(other)


def test_dedup_reply_with_same_msgid_is_not_duplicate() -> None:
    """A reply reuses the request's msgId on another topic."""
    request = parse_message(
        f"dl/PLLB001/{SERIAL}/device/service/sub",
        '{"cmd":"ATTR_GET_SERVICE","msgId":"m1"}',
    )
    reply = parse_message(
        f"dl/PLLB001/{SERIAL}/device/event/post",
        '{"cmd":"ATTR_PUSH_EVENT","msgId":"m1"}',
    )
    assert request is not None and reply is not None
    dedup = Deduplicator()
    assert not dedup.is_duplicate(request)
    assert not dedup.is_duplicate(reply)


def test_dedup_without_msgid() -> None:
    msg = parse_message(f"dl/PLLB001/{SERIAL}/device/event/post", '{"cmd":"X"}')
    assert msg is not None
    dedup = Deduplicator()
    assert not dedup.is_duplicate(msg)
    assert not dedup.is_duplicate(msg)


def test_dedup_forgets_oldest() -> None:
    dedup = Deduplicator(size=2)
    msgs = [
        parse_message(f"dl/PLLB001/{SERIAL}/device/event/post", f'{{"msgId":"{i}"}}')
        for i in range(3)
    ]
    for msg in msgs:
        assert msg is not None
        assert not dedup.is_duplicate(msg)
    assert msgs[0] is not None
    assert not dedup.is_duplicate(msgs[0])


def test_capture_keeps_messages_with_shared_msgid() -> None:
    """Three msgIds are shared by two different messages on the same topic.

    None of them may be dropped as a duplicate.
    """
    dedup = Deduplicator()
    msg_ids: Counter[tuple[str, str | None]] = Counter()
    dropped = 0
    for _, topic, payload in load_capture():
        msg = parse_message(topic, payload)
        if msg is None or msg.topic.direction is not Direction.DEVICE:
            continue
        msg_ids[topic, msg.msg_id] += 1
        dropped += dedup.is_duplicate(msg)
    assert sum(1 for count in msg_ids.values() if count > 1) == 3
    assert dropped == 0
