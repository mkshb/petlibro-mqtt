"""Parse PETLIBRO MQTT topics and payloads.

Pure Python, no Home Assistant imports.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from enum import StrEnum
import json
from typing import Any

TOPIC_PREFIX = "dl"


class Direction(StrEnum):
    """Who sent a message."""

    DEVICE = "post"  # device -> cloud
    CLOUD = "sub"  # cloud -> device


@dataclass(frozen=True, slots=True)
class Topic:
    """A parsed device topic: dl/<model>/<serial>/device/<channel>/<post|sub>."""

    model: str
    serial: str
    channel: str
    direction: Direction

    def __str__(self) -> str:
        """The topic string."""
        return device_topic(self.model, self.serial, self.channel, self.direction)

    @classmethod
    def parse(cls, topic: str) -> Topic | None:
        """Parse a topic. Return None for anything that is not a device topic."""
        parts = topic.split("/")
        if len(parts) != 6 or parts[0] != TOPIC_PREFIX or parts[3] != "device":
            return None
        _, model, serial, _, channel, direction = parts
        if not model or not serial or not channel:
            return None
        try:
            return cls(model, serial, channel, Direction(direction))
        except ValueError:
            return None


def device_topic(model: str, serial: str, channel: str, direction: Direction) -> str:
    """Build a device topic."""
    return f"{TOPIC_PREFIX}/{model}/{serial}/device/{channel}/{direction}"


def broadcast_topic(model: str) -> str:
    """Topic the cloud uses to reach all devices of a model."""
    return f"{TOPIC_PREFIX}/{model}/device/broadcast/{Direction.CLOUD}"


def device_uplink_filter(model: str, serial: str) -> str:
    """Subscription filter for everything a device publishes."""
    return device_topic(model, serial, "+", Direction.DEVICE)


@dataclass(frozen=True, slots=True)
class Message:
    """One decoded MQTT message."""

    topic: Topic
    cmd: str | None
    msg_id: str | None
    payload: dict[str, Any]

    @property
    def dedup_key(self) -> tuple[str, str] | None:
        """Key for duplicate detection, None if the message has no msgId.

        The msgId alone is not unique: the device builds it from serial and
        millisecond timestamp and reuses it for different messages sent in the
        same millisecond. A redelivered message is identical, so the key is
        topic plus the whole payload.
        """
        if self.msg_id is None:
            return None
        return (str(self.topic), json.dumps(self.payload, sort_keys=True))


def parse_message(topic: str, payload: str | bytes) -> Message | None:
    """Decode a message. Return None if topic or payload is not usable."""
    parsed_topic = Topic.parse(topic)
    if parsed_topic is None:
        return None
    return _decode(parsed_topic, payload)


def parse_broadcast(topic: str, payload: str | bytes) -> Message | None:
    """Decode a message on a model broadcast (dl/<model>/device/broadcast/sub).

    It has no serial number; the topic gets an empty one and the channel
    "broadcast".
    """
    parts = topic.split("/")
    if (
        len(parts) != 5
        or parts[0] != TOPIC_PREFIX
        or not parts[1]
        or parts[2:] != ["device", "broadcast", str(Direction.CLOUD)]
    ):
        return None
    return _decode(Topic(parts[1], "", "broadcast", Direction.CLOUD), payload)


# The largest payload in the captures had 4.7 KB; anything far beyond that
# is not a PETLIBRO message.
MAX_PAYLOAD_BYTES = 256 * 1024


def _decode(parsed_topic: Topic, payload: str | bytes) -> Message | None:
    if len(payload) > MAX_PAYLOAD_BYTES:
        return None
    try:
        data = json.loads(payload)
    except (ValueError, RecursionError):
        # Not JSON, or nested too deep to decode.
        return None
    if not isinstance(data, dict):
        return None
    cmd = data.get("cmd")
    msg_id = data.get("msgId")
    return Message(
        topic=parsed_topic,
        cmd=cmd if isinstance(cmd, str) else None,
        msg_id=str(msg_id) if msg_id is not None else None,
        payload=data,
    )


class Deduplicator:
    """Remember recent message keys and report repeats.

    Bridges and reconnects can deliver the same message twice.
    """

    def __init__(self, size: int = 256) -> None:
        """Keep at most `size` keys."""
        self._size = size
        self._seen: OrderedDict[tuple[str, str], None] = OrderedDict()

    def is_duplicate(self, message: Message) -> bool:
        """Return True if this message was seen before, and remember it."""
        key = message.dedup_key
        if key is None:
            return False
        if key in self._seen:
            self._seen.move_to_end(key)
            return True
        self._seen[key] = None
        if len(self._seen) > self._size:
            self._seen.popitem(last=False)
        return False
