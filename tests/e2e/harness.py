"""End-to-end harness: a real MQTT broker, a fake device and a fake cloud.

Home Assistant runs its real MQTT integration against a local broker
(amqtt, pure Python, in the test's event loop). The fake device connects
like the real one, plays a sanitized capture and answers commands the way
the device did in the captures. The fake cloud is a second broker with TLS,
for the integration's relay.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
from dataclasses import dataclass, field
import datetime as dt
import ipaddress
import json
from pathlib import Path
import socket
import tempfile
from typing import Any

from amqtt.broker import Broker
from amqtt.client import MQTTClient
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from custom_components.petlibro_mqtt.cloud_mqtt import key_pin
from tests.replay import load_capture

QOS_0 = 0
# How long to wait for a message before a test fails.
TIMEOUT = 10.0


def free_port() -> int:
    """A TCP port on localhost nobody listens on."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class LocalBroker:
    """An MQTT broker on localhost, plain or with TLS."""

    def __init__(self, port: int | None = None, tls: TlsFiles | None = None) -> None:
        """Set up; start() opens the port."""
        self.port = port or free_port()
        self.tls = tls
        self._broker: Broker | None = None

    async def start(self) -> None:
        """Listen on the port."""
        listener: dict[str, Any] = {"type": "tcp", "bind": f"127.0.0.1:{self.port}"}
        if self.tls:
            listener |= {
                "ssl": True,
                "certfile": str(self.tls.cert),
                "keyfile": str(self.tls.key),
            }
        self._broker = Broker(
            {
                "listeners": {"default": listener},
                "plugins": {
                    "amqtt.plugins.authentication.AnonymousAuthPlugin": {
                        "allow_anonymous": True
                    },
                },
            }
        )
        await self._broker.start()

    async def stop(self) -> None:
        """Close the port and drop every client."""
        if self._broker is not None:
            await self._broker.shutdown()
            self._broker = None


@dataclass
class TlsFiles:
    """A self-signed certificate for localhost, and its key pin."""

    cert: Path
    key: Path
    pin: str


def make_tls(folder: Path) -> TlsFiles:
    """Write a certificate for localhost, as the cloud broker has one."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "PetLibro")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.DNSName("localhost"),
                    x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                ]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path = folder / "cloud.crt"
    key_path = folder / "cloud.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return TlsFiles(
        cert_path, key_path, key_pin(cert.public_bytes(serialization.Encoding.DER))
    )


@contextlib.contextmanager
def temp_folder() -> Any:
    """A folder removed afterwards."""
    with tempfile.TemporaryDirectory() as name:
        yield Path(name)


@dataclass
class MqttPeer:
    """A client that records what it receives (device or cloud)."""

    port: int
    client_id: str
    subscriptions: list[str]
    cafile: Path | None = None
    received: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    _client: MQTTClient | None = None
    _task: asyncio.Task[None] | None = None

    async def connect(self) -> None:
        """Connect and subscribe."""
        self._client = MQTTClient(
            client_id=self.client_id, config={"auto_reconnect": False}
        )
        if self.cafile is not None:
            # The cloud's own certificate is its CA (self-signed).
            await self._client.connect(
                f"mqtts://127.0.0.1:{self.port}/", cafile=str(self.cafile)
            )
        else:
            await self._client.connect(f"mqtt://127.0.0.1:{self.port}/")
        await self._client.subscribe([(topic, QOS_0) for topic in self.subscriptions])
        self._task = asyncio.create_task(self._receive())

    async def disconnect(self) -> None:
        """Stop receiving and disconnect."""
        if self._task:
            self._task.cancel()
            # It may have ended already, when the broker went away.
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None
        if self._client:
            with contextlib.suppress(Exception):
                await self._client.disconnect()
            self._client = None

    async def publish(self, topic: str, payload: dict[str, Any] | str) -> None:
        """Publish JSON (or raw text) with QoS 0."""
        assert self._client is not None
        data = payload if isinstance(payload, str) else json.dumps(payload)
        await self._client.publish(topic, data.encode(), qos=QOS_0)

    async def _receive(self) -> None:
        assert self._client is not None
        while True:
            try:
                message = await self._client.deliver_message()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - the broker went away
                return
            if message is None:
                continue
            try:
                payload = json.loads(bytes(message.data))
            except ValueError:
                continue
            self.received.append((message.topic, payload))
            await self.on_message(message.topic, payload)

    async def on_message(self, topic: str, payload: dict[str, Any]) -> None:
        """Hook for subclasses."""

    async def wait_for(
        self, match: Callable[[str, dict[str, Any]], bool], timeout: float = TIMEOUT
    ) -> tuple[str, dict[str, Any]]:
        """The first received message (already or later) that matches."""
        async with asyncio.timeout(timeout):
            seen = 0
            while True:
                for topic, payload in self.received[seen:]:
                    if match(topic, payload):
                        return topic, payload
                seen = len(self.received)
                await asyncio.sleep(0.02)


class FakeDevice(MqttPeer):
    """The device: plays a capture, answers commands as it did in them."""

    def __init__(self, port: int, model: str, serial: str) -> None:
        """Set up for one device; connect() logs in."""
        super().__init__(
            port=port,
            client_id=serial,
            subscriptions=[f"dl/{model}/{serial}/device/+/sub"],
        )
        self.model = model
        self.serial = serial
        # Merged state of the pushes played so far, for state requests.
        self.state: dict[str, Any] = {}
        # Code for the next answers (default 0, accepted).
        self.codes: list[int] = []

    def topic(self, channel: str, direction: str = "post") -> str:
        """A topic of this device."""
        return f"dl/{self.model}/{self.serial}/device/{channel}/{direction}"

    async def heartbeat(self) -> None:
        """A heartbeat, as the device sends every 90 s."""
        await self.publish(
            self.topic("heart"), {"cmd": "HEARTBEAT", "count": 1, "rssi": -50}
        )

    async def play(self, fixture: Path) -> None:
        """Publish what the device published in a capture, in order."""
        for _, topic, raw in load_capture(fixture):
            if not (topic.startswith("dl/") and topic.endswith("/post")):
                continue
            payload = json.loads(raw)
            if payload.get("cmd") == "ATTR_PUSH_EVENT":
                self.state |= {
                    k: v for k, v in payload.items() if k not in ("cmd", "msgId", "ts")
                }
            await self.publish(topic, payload)
        await asyncio.sleep(0.2)

    def commands(self, cmd: str) -> list[dict[str, Any]]:
        """Received commands of one kind, without cmd, ts and msgId."""
        return [
            {k: v for k, v in payload.items() if k not in ("cmd", "ts", "msgId")}
            for topic, payload in self.received
            if topic.endswith("/service/sub") and payload.get("cmd") == cmd
        ]

    async def on_message(self, topic: str, payload: dict[str, Any]) -> None:
        """Answer like the device: code 0, then the changed state."""
        if not topic.endswith("/service/sub"):
            return
        cmd = payload.get("cmd")
        msg_id = payload.get("msgId")
        if cmd == "ATTR_GET_SERVICE":
            # The fountain answers on event/post with the request's command,
            # the Luma with a full ATTR_PUSH_EVENT.
            answer = (
                "ATTR_GET_SERVICE" if self.model == "PLWF116" else "ATTR_PUSH_EVENT"
            )
            await self.publish(
                self.topic("event"),
                {"cmd": answer, "msgId": msg_id, "code": 0, **self.state},
            )
            return
        if cmd not in (
            "ATTR_SET_SERVICE",
            "DEVICE_EXECUTE_SERVICE",
            "WEIGHT_CLR_SERVICE",
        ):
            return
        code = self.codes.pop(0) if self.codes else 0
        await self.publish(
            self.topic("service"), {"cmd": cmd, "msgId": msg_id, "code": code}
        )
        if code == 0 and cmd == "ATTR_SET_SERVICE":
            fields = {
                k: v for k, v in payload.items() if k not in ("cmd", "msgId", "ts")
            }
            self.state |= fields
            await self.publish(
                self.topic("event"),
                {"cmd": "ATTR_PUSH_EVENT", "msgId": msg_id, **fields},
            )


async def until(
    check: Callable[[], bool],
    timeout: float = TIMEOUT,
    every: Callable[[], Any] | None = None,
) -> None:
    """Wait until `check()` holds; call `every()` (a coroutine function, e.g.
    a heartbeat) every half second meanwhile."""
    async with asyncio.timeout(timeout):
        while not check():
            if every is not None:
                await every()
            await asyncio.sleep(0.5 if every is not None else 0.05)
