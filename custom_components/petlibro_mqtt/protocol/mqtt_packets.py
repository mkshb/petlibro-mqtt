"""Just enough MQTT 3.1.1 to read a device's login.

Used to capture the user name and password a device sends in its CONNECT
packet, and the model from its first SUBSCRIBE. Pure Python, no Home
Assistant imports.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

CONNECT = 1
CONNACK = 2
SUBSCRIBE = 8
SUBACK = 9

# Packets the capture accepts. A CONNECT is a few hundred bytes; anything
# much larger is not a device login.
MAX_PACKET = 4096

_FLAG_USERNAME = 0x80
_FLAG_PASSWORD = 0x40
_FLAG_WILL_RETAIN = 0x20
_FLAG_WILL = 0x04


class PacketError(ValueError):
    """The bytes are not the expected MQTT packet."""


@dataclass(frozen=True, slots=True)
class ConnectPacket:
    """The parts of a CONNECT that matter here."""

    protocol_level: int
    client_id: str
    username: str | None
    password: str | None
    keepalive: int


@dataclass(frozen=True, slots=True)
class SubscribePacket:
    """A SUBSCRIBE: packet id and topic filters."""

    packet_id: int
    topics: tuple[str, ...]


async def read_packet(reader: asyncio.StreamReader) -> tuple[int, int, bytes]:
    """Read one packet: (type, flags, body). Raises PacketError if too big."""
    first = (await reader.readexactly(1))[0]
    length = 0
    for shift in range(0, 28, 7):
        byte = (await reader.readexactly(1))[0]
        length |= (byte & 0x7F) << shift
        if not byte & 0x80:
            break
    else:
        raise PacketError("remaining length too long")
    if length > MAX_PACKET:
        raise PacketError(f"packet of {length} bytes")
    return first >> 4, first & 0x0F, await reader.readexactly(length)


class _Body:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def byte(self) -> int:
        if self.pos >= len(self.data):
            raise PacketError("packet too short")
        value = self.data[self.pos]
        self.pos += 1
        return value

    def uint16(self) -> int:
        return (self.byte() << 8) | self.byte()

    def blob(self) -> bytes:
        size = self.uint16()
        if self.pos + size > len(self.data):
            raise PacketError("packet too short")
        value = self.data[self.pos : self.pos + size]
        self.pos += size
        return value

    def text(self) -> str:
        try:
            return self.blob().decode("utf-8")
        except UnicodeDecodeError as err:
            raise PacketError("text is not UTF-8") from err

    @property
    def left(self) -> int:
        return len(self.data) - self.pos


def parse_connect(body: bytes) -> ConnectPacket:
    """Parse the body of a CONNECT packet (MQTT 3.1 or 3.1.1)."""
    data = _Body(body)
    protocol = data.text()
    if protocol not in ("MQTT", "MQIsdp"):
        raise PacketError(f"protocol {protocol!r}")
    level = data.byte()
    flags = data.byte()
    keepalive = data.uint16()
    client_id = data.text()
    if flags & _FLAG_WILL:
        data.text()  # will topic
        data.blob()  # will message
    elif flags & _FLAG_WILL_RETAIN:
        raise PacketError("will retain without will")
    username = data.text() if flags & _FLAG_USERNAME else None
    password = None
    if flags & _FLAG_PASSWORD:
        try:
            password = data.blob().decode("utf-8")
        except UnicodeDecodeError as err:
            raise PacketError("password is not UTF-8") from err
    return ConnectPacket(level, client_id, username, password, keepalive)


def parse_subscribe(body: bytes) -> SubscribePacket:
    """Parse the body of a SUBSCRIBE packet."""
    data = _Body(body)
    packet_id = data.uint16()
    topics: list[str] = []
    while data.left:
        topics.append(data.text())
        data.byte()  # requested QoS
    if not topics:
        raise PacketError("subscribe without topics")
    return SubscribePacket(packet_id, tuple(topics))


def connack(return_code: int = 0) -> bytes:
    """A CONNACK packet (no session present)."""
    return bytes([CONNACK << 4, 2, 0, return_code])


def suback(packet_id: int, count: int) -> bytes:
    """A SUBACK granting QoS 0 to each of `count` filters."""
    return bytes([SUBACK << 4, 2 + count, packet_id >> 8, packet_id & 0xFF]) + bytes(
        count
    )


def model_from_topics(topics: tuple[str, ...], serial: str) -> str | None:
    """The model code from a device's topic filters (dl/<model>/<serial>/...)."""
    for topic in topics:
        parts = topic.split("/")
        if len(parts) > 2 and parts[0] == "dl" and parts[2] == serial and parts[1]:
            return parts[1]
    return None
