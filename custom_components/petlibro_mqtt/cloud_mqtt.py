"""MQTT connection to the PETLIBRO cloud, as the device.

No Home Assistant imports. Uses paho-mqtt, which Home Assistant's MQTT
integration already brings along.

The cloud broker presents only its leaf certificate, signed by a CA that is
not public. The connection is checked against a pinned public key (SHA-256
of the SubjectPublicKeyInfo, base64) before any credentials are sent.
"""

from __future__ import annotations

import base64
from collections.abc import Callable, Iterable
from enum import StrEnum
import hashlib
import ipaddress
import logging
import socket
import ssl
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from paho.mqtt.client import Client, ConnectFlags, DisconnectFlags, MQTTMessage
from paho.mqtt.enums import CallbackAPIVersion, MQTTProtocolVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

_LOGGER = logging.getLogger(__name__)

CLOUD_HOST = "mqtt.us.petlibro.com"
CLOUD_PORT = 8883

# Static anycast addresses of the cloud broker (AWS Global Accelerator). Used
# when DNS gives no public address, e.g. because a local DNS override points
# the host name at Home Assistant itself.
CLOUD_ADDRESSES = (
    "3.33.173.119",
    "3.33.242.89",
    "13.248.160.32",
    "52.223.6.18",
    "52.223.12.16",
    "75.2.29.52",
    "76.223.52.87",
    "76.223.107.87",
    "99.83.198.106",
    "166.117.63.41",
    "166.117.90.39",
    "166.117.135.73",
)

# Public key of the cloud broker's certificate (CN=PetLibro, issuer
# PetlibroCA, valid until 2028-05-30). A renewed certificate often keeps the
# key; if not, the new pin can be entered in the options.
CLOUD_KEY_PINS = ("e+9asAun0ExCILkD6MOE2K82Q6bY/35s9lo+ez7TZ/Q=",)

KEEPALIVE = 100  # seconds, like the device
CONNECT_TIMEOUT = 10  # seconds
RECONNECT_MIN_DELAY = 1  # seconds
# Device messages paho may hold for the cloud while it waits for acks; more
# are dropped (counted by the relay) instead of piling up.
MAX_QUEUED_MESSAGES = 200
RECONNECT_MAX_DELAY = 120  # seconds

# Refusals that do not go away by retrying. paho maps the MQTT 3.1.1 CONNACK
# codes 4 and 5 to these reason codes.
_LOGIN_REFUSED = (
    0x86,  # bad user name or password
    0x87,  # not authorized
)


class CloudStatus(StrEnum):
    """State of the cloud connection."""

    CONNECTING = "connecting"
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    AUTH_FAILED = "auth_failed"
    CERTIFICATE_MISMATCH = "certificate_mismatch"


class CertificateMismatchError(ssl.SSLError):
    """The server's certificate does not match the pinned key or host name."""


def key_pin(der: bytes) -> str:
    """Pin of a DER certificate: base64 SHA-256 of its SubjectPublicKeyInfo."""
    cert = x509.load_der_x509_certificate(der)
    spki = cert.public_key().public_bytes(
        Encoding.DER, PublicFormat.SubjectPublicKeyInfo
    )
    return base64.b64encode(hashlib.sha256(spki).digest()).decode()


def check_certificate(der: bytes | None, pins: Iterable[str], hostname: str) -> None:
    """Raise CertificateMismatchError unless the certificate matches.

    The key must match one of the pins and the host name must be in the
    certificate's DNS names. Validity dates are not checked: the pinned key is
    what proves the server's identity.
    """
    if not der:
        raise CertificateMismatchError("server sent no certificate")
    try:
        pin = key_pin(der)
        cert = x509.load_der_x509_certificate(der)
    except ValueError as err:
        raise CertificateMismatchError(f"unreadable certificate: {err}") from err
    if pin not in set(pins):
        raise CertificateMismatchError(f"unknown server key {pin}")
    try:
        names = cert.extensions.get_extension_for_class(
            x509.SubjectAlternativeName
        ).value.get_values_for_type(x509.DNSName)
    except x509.ExtensionNotFound:
        names = []
    if hostname.lower() not in (name.lower() for name in names):
        raise CertificateMismatchError(f"certificate is not for {hostname}")


def candidate_addresses(
    host: str,
    resolve: Callable[[str], list[str]],
) -> list[str]:
    """Addresses to try, in order.

    For the default host: its public addresses from DNS, then the shipped
    anycast addresses. Private or local answers are dropped, so a DNS override
    that points the host at the local network is ignored. For any other host:
    whatever DNS returns.
    """
    try:
        resolved = resolve(host)
    except OSError as err:
        _LOGGER.debug("Could not resolve %s: %s", host, err)
        resolved = []
    if host != CLOUD_HOST:
        return list(dict.fromkeys(resolved))
    public = [address for address in resolved if _is_public(address)]
    return list(dict.fromkeys([*public, *CLOUD_ADDRESSES]))


def _is_public(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_global
    except ValueError:
        return False


def _resolve(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, CLOUD_PORT, socket.AF_INET, socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


class _PinnedClient(Client):
    """paho client that picks the address itself and checks the pinned key.

    paho has no hook for checking the server before CONNECT is sent, so the
    socket setup is replaced. The TLS context still goes in through
    tls_set_context so the rest of paho treats the connection as TLS.
    """

    def __init__(
        self, client_id: str, host: str, pins: tuple[str, ...], **kwargs: Any
    ) -> None:
        super().__init__(
            CallbackAPIVersion.VERSION2,
            client_id=client_id,
            clean_session=False,
            protocol=MQTTProtocolVersion.MQTTv311,
            **kwargs,
        )
        self.cloud_host = host
        self.pins = pins
        self.address: str | None = None
        self.last_error: str | None = None
        self.certificate_mismatch = False
        self._next_address = 0
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        # The CA is not public. check_certificate() does the verification.
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        self._context = context
        self.tls_set_context(context)

    def _create_socket(self) -> ssl.SSLSocket:  # type: ignore[override]
        """Connect to the next address, do the TLS handshake, check the key."""
        addresses = candidate_addresses(self.cloud_host, _resolve)
        if not addresses:
            self.last_error = f"no address for {self.cloud_host}"
            raise OSError(self.last_error)
        address = addresses[self._next_address % len(addresses)]
        self.address = address
        try:
            sock = socket.create_connection(
                (address, CLOUD_PORT), timeout=CONNECT_TIMEOUT
            )
            try:
                tls = self._context.wrap_socket(sock, server_hostname=self.cloud_host)
                tls.settimeout(KEEPALIVE)
                check_certificate(
                    tls.getpeercert(binary_form=True), self.pins, self.cloud_host
                )
            except BaseException:
                sock.close()
                raise
        except CertificateMismatchError as err:
            self._next_address += 1
            self.certificate_mismatch = True
            self.last_error = f"{address}: {err}"
            _LOGGER.warning("Cloud broker at %s rejected: %s", address, err)
            raise
        except OSError as err:
            self._next_address += 1
            self.last_error = f"{address}: {err}"
            _LOGGER.debug("Could not connect to %s: %s", address, err)
            raise
        self.certificate_mismatch = False
        return tls


class CloudConnection:
    """One device's connection to the cloud broker.

    Runs paho's network loop in its own thread. All callbacks given here are
    called from that thread; the caller hands them over to its event loop.
    """

    def __init__(
        self,
        *,
        client_id: str,
        username: str,
        password: str,
        subscriptions: list[str],
        unsubscriptions: list[str],
        on_message: Callable[[str, bytes], None],
        on_status: Callable[[CloudStatus], None],
        host: str = CLOUD_HOST,
        pins: Iterable[str] = CLOUD_KEY_PINS,
    ) -> None:
        """Prepare the client. Nothing connects before start()."""
        self._subscriptions = subscriptions
        self._unsubscriptions = unsubscriptions
        self._on_message = on_message
        self._on_status = on_status
        self.status = CloudStatus.DISCONNECTED
        self._stopped = False
        client = _PinnedClient(client_id, host, tuple(pins))
        client.username_pw_set(username, password)
        client.reconnect_delay_set(RECONNECT_MIN_DELAY, RECONNECT_MAX_DELAY)
        client.max_queued_messages_set(MAX_QUEUED_MESSAGES)
        client.enable_logger(_LOGGER)
        client.on_connect = self._handle_connect
        client.on_connect_fail = self._handle_connect_fail
        client.on_disconnect = self._handle_disconnect
        client.on_message = self._handle_message
        client.on_subscribe = self._handle_subscribe
        self._client = client
        self.refused_subscriptions: list[str] = []
        self._subscribe_mid: int | None = None

    @property
    def address(self) -> str | None:
        """Address of the current or last connection attempt."""
        return self._client.address

    @property
    def last_error(self) -> str | None:
        """The last connection error, if any."""
        return self._client.last_error

    def start(self) -> None:
        """Start connecting in the background. Does not block."""
        self._set_status(CloudStatus.CONNECTING)
        self._client.connect_async(self._client.cloud_host, CLOUD_PORT, KEEPALIVE)
        self._client.loop_start()

    def stop(self) -> None:
        """Disconnect and end the network thread. Blocks briefly."""
        self._stopped = True
        self._client.disconnect()
        self._client.loop_stop()

    def publish(self, topic: str, payload: bytes) -> bool:
        """Send a message (QoS 1). False if not connected; nothing is queued."""
        if self.status is not CloudStatus.CONNECTED:
            return False
        info = self._client.publish(topic, payload, qos=1)
        return info.rc == 0

    def _set_status(self, status: CloudStatus) -> None:
        if self._stopped and status is not CloudStatus.DISCONNECTED:
            return
        if status is not self.status:
            self.status = status
            self._on_status(status)

    def _handle_connect(
        self,
        client: Client,
        _userdata: Any,
        _flags: ConnectFlags,
        reason: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        if self._stopped:
            return
        if reason.is_failure:
            self._client.last_error = f"connection refused: {reason}"
            if reason.value in _LOGIN_REFUSED:
                # Retrying with the same credentials does not help and could
                # get the account blocked. Stop until the options change.
                _LOGGER.warning("Cloud broker refused the login: %s", reason)
                self._set_status(CloudStatus.AUTH_FAILED)
                client.disconnect()
            else:
                _LOGGER.debug("Cloud broker refused the connection: %s", reason)
            return
        self._client.last_error = None
        _LOGGER.info("Connected to the cloud broker at %s", self._client.address)
        for topic in self._unsubscriptions:
            client.unsubscribe(topic)
        result = client.subscribe([(topic, 1) for topic in self._subscriptions])
        # paho returns (rc, mid); the SUBACK carries the same mid.
        self._subscribe_mid = result[1] if isinstance(result, tuple) else None
        self._set_status(CloudStatus.CONNECTED)

    def _handle_subscribe(
        self,
        _client: Client,
        _userdata: Any,
        mid: int,
        reason_codes: list[ReasonCode],
        _properties: Properties | None,
    ) -> None:
        """Note subscriptions the cloud refused (SUBACK 0x80): their messages
        never arrive, though the connection is up."""
        if self._stopped or mid != self._subscribe_mid:
            return
        refused = [
            topic
            for topic, code in zip(self._subscriptions, reason_codes, strict=False)
            if code.is_failure
        ]
        self.refused_subscriptions = refused
        if refused:
            self._client.last_error = f"subscriptions refused: {', '.join(refused)}"
            _LOGGER.warning("Cloud broker refused subscriptions: %s", refused)

    def _handle_connect_fail(self, _client: Client, _userdata: Any) -> None:
        if self._stopped:
            return
        if self._client.certificate_mismatch:
            self._set_status(CloudStatus.CERTIFICATE_MISMATCH)
        else:
            self._set_status(CloudStatus.CONNECTING)

    def _handle_disconnect(
        self,
        _client: Client,
        _userdata: Any,
        _flags: DisconnectFlags,
        reason: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        if self._stopped or self.status is CloudStatus.AUTH_FAILED:
            return
        _LOGGER.info("Disconnected from the cloud broker: %s", reason)
        # paho reconnects by itself.
        self._set_status(CloudStatus.CONNECTING)

    def _handle_message(
        self, _client: Client, _userdata: Any, message: MQTTMessage
    ) -> None:
        if self._stopped:
            return
        self._on_message(message.topic, bytes(message.payload))
