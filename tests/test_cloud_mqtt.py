"""Cloud connection: key pinning, address choice, status handling."""

from collections.abc import Iterator
import datetime
import socket
import ssl
import threading
from unittest.mock import MagicMock

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from paho.mqtt.reasoncodes import ReasonCode
import pytest

from custom_components.petlibro_mqtt import cloud_mqtt
from custom_components.petlibro_mqtt.cloud_mqtt import (
    CLOUD_ADDRESSES,
    CLOUD_HOST,
    MAX_QUEUED_MESSAGES,
    CertificateMismatchError,
    CloudConnection,
    CloudStatus,
    candidate_addresses,
    check_certificate,
    key_pin,
)

HOST = CLOUD_HOST


def _certificate(names: list[str]) -> tuple[bytes, bytes]:
    """A self-signed certificate (DER) and its key (PEM)."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "PetLibro")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(n) for n in names]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return cert.public_bytes(serialization.Encoding.DER), key_pem


def test_check_certificate_accepts_pinned_key() -> None:
    der, _ = _certificate([HOST])
    check_certificate(der, [key_pin(der)], HOST)


def test_check_certificate_rejects_other_key() -> None:
    der, _ = _certificate([HOST])
    other, _ = _certificate([HOST])
    with pytest.raises(CertificateMismatchError, match="unknown server key"):
        check_certificate(der, [key_pin(other)], HOST)


def test_check_certificate_rejects_other_host() -> None:
    der, _ = _certificate(["example.com"])
    with pytest.raises(CertificateMismatchError, match="not for"):
        check_certificate(der, [key_pin(der)], HOST)


def test_check_certificate_rejects_missing_certificate() -> None:
    with pytest.raises(CertificateMismatchError):
        check_certificate(None, ["x"], HOST)
    with pytest.raises(CertificateMismatchError):
        check_certificate(b"not a certificate", ["x"], HOST)


def test_mismatch_is_an_os_error() -> None:
    """paho retries on OSError; a mismatch must not end its network loop."""
    assert issubclass(CertificateMismatchError, OSError)


def test_addresses_public_dns_first_then_shipped() -> None:
    addresses = candidate_addresses(HOST, lambda _: ["8.8.4.4", CLOUD_ADDRESSES[3]])
    assert addresses[0] == "8.8.4.4"
    assert addresses[1] == CLOUD_ADDRESSES[3]
    assert len(addresses) == len(CLOUD_ADDRESSES) + 1


def test_addresses_ignore_local_dns_override() -> None:
    addresses = candidate_addresses(HOST, lambda _: ["192.168.1.10", "127.0.0.1"])
    assert addresses == list(CLOUD_ADDRESSES)


def test_addresses_without_dns() -> None:
    def fail(_: str) -> list[str]:
        raise socket.gaierror("no DNS")

    assert candidate_addresses(HOST, fail) == list(CLOUD_ADDRESSES)


def test_addresses_other_host_uses_dns_only() -> None:
    addresses = candidate_addresses("broker.example", lambda _: ["10.0.0.5"] * 2)
    assert addresses == ["10.0.0.5"]


class _TlsServer:
    """A TLS server on localhost that records what a client sends."""

    def __init__(self, der: bytes, key_pem: bytes, tmp_path) -> None:
        cert_file = tmp_path / "cert.pem"
        key_file = tmp_path / "key.pem"
        cert_file.write_bytes(
            x509.load_der_x509_certificate(der).public_bytes(serialization.Encoding.PEM)
        )
        key_file.write_bytes(key_pem)
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(cert_file, key_file)
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.received = b""
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        conn, _ = self.sock.accept()
        conn.settimeout(2)
        try:
            with self.context.wrap_socket(conn, server_side=True) as tls:
                while data := tls.recv(1024):
                    self.received += data
        except (OSError, ssl.SSLError):
            pass

    def close(self) -> None:
        self.thread.join(5)
        self.sock.close()


@pytest.fixture
def tls_server(
    tmp_path, monkeypatch: pytest.MonkeyPatch, socket_enabled: None
) -> Iterator:
    # socket_enabled first: the server socket opens in this fixture.
    der, key_pem = _certificate([HOST])
    server = _TlsServer(der, key_pem, tmp_path)
    monkeypatch.setattr(cloud_mqtt, "CLOUD_PORT", server.port)
    monkeypatch.setattr(cloud_mqtt, "_resolve", lambda _: ["127.0.0.1"])
    monkeypatch.setattr(cloud_mqtt, "candidate_addresses", lambda host, r: r(host))
    yield server, key_pin(der)
    server.close()


@pytest.mark.enable_socket
@pytest.mark.allow_hosts(["127.0.0.1"])
def test_pinned_socket_connects(tls_server) -> None:
    server, pin = tls_server
    client = cloud_mqtt._PinnedClient("SERIAL", HOST, (pin,))
    sock = client._create_socket()
    assert client.address == "127.0.0.1"
    assert not client.certificate_mismatch
    sock.sendall(b"hello")
    sock.close()
    server.close()
    assert server.received == b"hello"


@pytest.mark.enable_socket
@pytest.mark.allow_hosts(["127.0.0.1"])
def test_wrong_key_sends_nothing(tls_server) -> None:
    """On a mismatch the socket is closed before anything (the login) is sent."""
    server, _ = tls_server
    other, _ = _certificate([HOST])
    client = cloud_mqtt._PinnedClient("SERIAL", HOST, (key_pin(other),))
    with pytest.raises(CertificateMismatchError):
        client._create_socket()
    assert client.certificate_mismatch
    assert "unknown server key" in client.last_error
    server.close()
    assert server.received == b""


def _connection(**kwargs) -> tuple[CloudConnection, list[CloudStatus], MagicMock]:
    statuses: list[CloudStatus] = []
    connection = CloudConnection(
        client_id="SERIAL",
        username="user",
        password="pass",
        subscriptions=["a/sub", "b/sub"],
        unsubscriptions=["ota/sub"],
        on_message=lambda *_: None,
        on_status=statuses.append,
        **kwargs,
    )
    client = MagicMock()
    return connection, statuses, client


def test_connect_subscribes_and_drops_ota() -> None:
    connection, statuses, client = _connection()
    connection._handle_connect(client, None, None, ReasonCode(2, identifier=0), None)
    client.unsubscribe.assert_called_once_with("ota/sub")
    client.subscribe.assert_called_once_with([("a/sub", 1), ("b/sub", 1)])
    assert statuses == [CloudStatus.CONNECTED]
    assert connection.last_error is None


def test_refused_login_stops_retrying() -> None:
    connection, statuses, client = _connection()
    connection._handle_connect(client, None, None, ReasonCode(2, identifier=0x86), None)
    client.disconnect.assert_called_once()
    assert statuses == [CloudStatus.AUTH_FAILED]
    # The disconnect that follows keeps the status.
    connection._handle_disconnect(client, None, None, ReasonCode(2, identifier=0), None)
    assert statuses == [CloudStatus.AUTH_FAILED]


def test_other_refusal_keeps_retrying() -> None:
    connection, statuses, client = _connection()
    connection._handle_connect(client, None, None, ReasonCode(2, identifier=0x88), None)
    client.disconnect.assert_not_called()
    assert statuses == []


def test_lost_connection_reconnects() -> None:
    connection, statuses, client = _connection()
    connection._handle_connect(client, None, None, ReasonCode(2, identifier=0), None)
    connection._handle_disconnect(client, None, None, ReasonCode(2, identifier=0), None)
    assert statuses == [CloudStatus.CONNECTED, CloudStatus.CONNECTING]


def test_publish_only_when_connected() -> None:
    connection, _, client = _connection()
    connection._client = client
    assert connection.publish("t", b"x") is False
    client.publish.assert_not_called()
    connection.status = CloudStatus.CONNECTED
    client.publish.return_value.rc = 0
    assert connection.publish("t", b"x") is True
    client.publish.assert_called_once_with("t", b"x", qos=1)


def test_refused_subscription_is_reported() -> None:
    connection, statuses, client = _connection()
    connection._client = MagicMock()
    client.subscribe.return_value = (0, 42)
    connection._handle_connect(client, None, None, ReasonCode(2, identifier=0), None)
    connection._handle_subscribe(
        client,
        None,
        42,
        [ReasonCode(9, identifier=1), ReasonCode(9, identifier=0x80)],
        None,
    )
    assert connection.refused_subscriptions == ["b/sub"]
    assert connection._client.last_error == "subscriptions refused: b/sub"
    # A SUBACK for something else is not ours.
    connection._handle_subscribe(
        client, None, 7, [ReasonCode(9, identifier=0x80)] * 2, None
    )
    assert connection.refused_subscriptions == ["b/sub"]


def test_nothing_after_stop() -> None:
    """Callbacks paho's thread still makes after stop() change nothing."""
    received: list = []
    connection, statuses, client = _connection()
    connection._on_message = lambda *args: received.append(args)
    connection._client = MagicMock()
    connection.stop()
    connection._handle_connect(client, None, None, ReasonCode(2, identifier=0), None)
    message = MagicMock(topic="a/sub", payload=b"x")
    connection._handle_message(client, None, message)
    connection._handle_connect_fail(client, None)
    assert statuses == [] and received == []
    client.subscribe.assert_not_called()


def test_paho_queue_is_bounded() -> None:
    connection, _, _ = _connection()
    assert connection._client._max_queued_messages == MAX_QUEUED_MESSAGES
