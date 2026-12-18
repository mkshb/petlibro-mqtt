"""Capture a device's MQTT login.

The device logs in with a user name and password that are not shown anywhere.
For a moment the router redirects the device to this listener instead of the
broker; the device connects, sends its login, and the listener reads it, also
takes the model from the device's first subscription, notes the address the
device connected from (a suggestion for the camera address), and hangs up.
The device keeps retrying until the redirect points at the broker again.

No Home Assistant imports. Nothing is forwarded, logged or stored here.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
from dataclasses import dataclass, replace
import ipaddress
import logging

from .protocol.mqtt_packets import (
    CONNECT,
    SUBSCRIBE,
    ConnectPacket,
    PacketError,
    connack,
    model_from_topics,
    parse_connect,
    parse_subscribe,
    read_packet,
    suback,
)

_LOGGER = logging.getLogger(__name__)

CAPTURE_PORT = 18830
CAPTURE_TIMEOUT = 600  # seconds
# How long one connection may take to send its packets.
_PACKET_TIMEOUT = 10
# Connections handled at once; more are closed right away (the device needs
# one, a scan or a flood must not tie up the listener).
MAX_CONNECTIONS = 4
# CONNACK return code for a refused login.
_NOT_AUTHORIZED = 5


@dataclass(frozen=True, slots=True)
class CapturedLogin:
    """What a device sent."""

    serial: str
    username: str
    password: str
    model: str | None
    # Where the connection came from. The device's own address unless
    # something on the way rewrote the sender (masquerade, a port forward).
    address: str | None = None


def device_address(peer: object) -> str | None:
    """The sender's IP address from a socket's peer name, if usable."""
    if not isinstance(peer, tuple) or not peer:
        return None
    try:
        address = ipaddress.ip_address(str(peer[0]).split("%", 1)[0])
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if address.is_loopback or address.is_unspecified:
        return None
    return str(address)


async def capture_login(
    port: int = CAPTURE_PORT,
    timeout: float = CAPTURE_TIMEOUT,
    accept: Callable[[ConnectPacket], bool] | None = None,
    host: str | None = None,
) -> CapturedLogin:
    """Listen until a device logs in; return its login.

    `accept` decides which CONNECTs count (e.g. a plausible serial number as
    client id); others are refused. Raises TimeoutError when nothing came,
    OSError when the port cannot be opened.
    """
    loop = asyncio.get_running_loop()
    result: asyncio.Future[CapturedLogin] = loop.create_future()
    active = 0

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        nonlocal active
        if active >= MAX_CONNECTIONS:
            writer.close()
            return
        active += 1
        address = device_address(writer.get_extra_info("peername"))
        try:
            async with asyncio.timeout(_PACKET_TIMEOUT):
                login = await _read_login(reader, writer, accept)
        except (TimeoutError, PacketError, OSError, asyncio.IncompleteReadError) as err:
            _LOGGER.debug("Login capture: connection without usable login: %s", err)
            login = None
        finally:
            active -= 1
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()
        if login is not None and not result.done():
            result.set_result(replace(login, address=address))

    server = await asyncio.start_server(handle, host=host, port=port)
    try:
        async with asyncio.timeout(timeout):
            return await result
    finally:
        server.close()
        await server.wait_closed()


async def _read_login(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    accept: Callable[[ConnectPacket], bool] | None,
) -> CapturedLogin | None:
    kind, _flags, body = await read_packet(reader)
    if kind != CONNECT:
        raise PacketError(f"first packet has type {kind}")
    packet = parse_connect(body)
    if (
        not packet.username
        or not packet.password
        or (accept is not None and not accept(packet))
    ):
        writer.write(connack(_NOT_AUTHORIZED))
        await writer.drain()
        return None
    # Accept the login so the device sends its subscriptions, which name the
    # model. The connection is closed right after.
    writer.write(connack(0))
    await writer.drain()
    model = None
    with contextlib.suppress(TimeoutError, asyncio.IncompleteReadError, PacketError):
        async with asyncio.timeout(_PACKET_TIMEOUT / 2):
            kind, _flags, body = await read_packet(reader)
            if kind == SUBSCRIBE:
                subscribe = parse_subscribe(body)
                writer.write(suback(subscribe.packet_id, len(subscribe.topics)))
                model = model_from_topics(subscribe.topics, packet.client_id)
    return CapturedLogin(packet.client_id, packet.username, packet.password, model)
