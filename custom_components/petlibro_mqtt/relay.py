"""Relay between the local broker and the PETLIBRO cloud.

Replaces a Mosquitto bridge: the device talks to the local broker only, and
this relay keeps the cloud (and so the app) in the loop. It logs in to the
cloud as the device, so the cloud must not see a second connection with the
same serial number (the device itself, or another bridge).
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta
import json
import logging
from typing import Any

from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from .cloud_mqtt import CLOUD_HOST, CLOUD_KEY_PINS, CloudConnection, CloudStatus
from .const import (
    ACTION_CLOCK_SKEW,
    BLOCKED_DOWNLINK_CHANNELS,
    CONF_ADVANCED,
    CONF_CLOUD_HOST,
    CONF_CLOUD_KEY_PINS,
    CONF_DEVICE_PASSWORD,
    CONF_DEVICE_USERNAME,
    DOMAIN,
    DOWNLINK_CHANNELS,
    NETWORK_GUIDE_URL,
    STALE_ACTION_AGE,
)
from .hub import async_get_hub
from .protocol import (
    Direction,
    TimeAnswerer,
    TimeAnswers,
    broadcast_topic,
    device_topic,
    device_uplink_filter,
    is_time_reply,
    parse_broadcast,
    parse_message,
    stale_action,
)
from .protocol.ntp import NTP_CHANNEL

_LOGGER = logging.getLogger(__name__)

# Statuses that need the user, each with its repair issue.
_ISSUES = {
    CloudStatus.AUTH_FAILED: "cloud_auth_failed",
    CloudStatus.CERTIFICATE_MISMATCH: "cloud_certificate_mismatch",
}

# The cloud accepts one connection per serial number and drops the older one.
# If a connection ends this soon after it came up, something else (the device
# itself, or another bridge) probably took the session. This many of those
# within the window raise a repair issue; a connection that lasts STABLE_AFTER
# clears it.
SHORT_CONNECTION = timedelta(seconds=60)
CONFLICT_COUNT = 3
CONFLICT_WINDOW = timedelta(minutes=15)
STABLE_AFTER = timedelta(minutes=10)
_CONFLICT_ISSUE = "cloud_session_conflict"


def _session_wildcards(model: str, serial: str) -> list[str]:
    """Filters the device may have left in its persistent cloud session.

    The session (client id = serial) is shared with the device. If the device
    subscribed with a wildcard while it was connected directly, the cloud
    delivers matching messages once per filter: once for the wildcard and once
    for the relay's own subscription, so the device gets them twice. It also
    receives device/ota/sub through such a wildcard. Unsubscribing a filter
    that does not exist does nothing.
    """
    base = f"dl/{model}/{serial}"
    return [f"{base}/device/+/sub", f"{base}/device/#", f"{base}/#"]


def parse_pins(value: str | None) -> tuple[str, ...]:
    """Pins from the options (comma or space separated), else the built-in ones."""
    pins = tuple(pin for pin in (value or "").replace(",", " ").split() if pin)
    return pins or CLOUD_KEY_PINS


class CloudRelay:
    """Forwards one device's messages between the local broker and the cloud."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        model: str,
        serial: str,
        on_change: Callable[[], None],
        time_answers: TimeAnswers | None = None,
        own_state_request: Callable[[Any], bool] | None = None,
    ) -> None:
        """Prepare the relay. Nothing connects before async_start().

        `time_answers` is shared with the coordinator: the cloud's answer to
        a time request is passed on only if the integration has not answered
        it already. `own_state_request` tells whether Home Assistant sent the
        state request with a given msgId: the answer to it stays local.
        """
        self.hass = hass
        self._entry = entry
        self._model = model
        self._serial = serial
        self._on_change = on_change
        self._time_answers = time_answers or TimeAnswers()
        self._own_state_request = own_state_request
        self._time_topic = device_topic(model, serial, NTP_CHANNEL, Direction.CLOUD)
        self._connection: CloudConnection | None = None
        self._unsubscribe: CALLBACK_TYPE | None = None
        self._downlink = {
            *(
                device_topic(model, serial, channel, Direction.CLOUD)
                for channel in DOWNLINK_CHANNELS
            ),
            broadcast_topic(model),
        }
        self._broadcast = broadcast_topic(model)
        self.status = CloudStatus.DISCONNECTED
        self.connected_since: datetime | None = None
        self.uplink_count = 0
        self.downlink_count = 0
        self.dropped_count = 0
        self.stale_action_count = 0
        self._short_connections: deque[datetime] = deque()
        self._conflict_issue = False
        self._cancel_stable_check: CALLBACK_TYPE | None = None
        self._stopped = False

    @property
    def cloud_connected(self) -> bool:
        """True while the connection to the cloud is up."""
        return self.status is CloudStatus.CONNECTED

    @property
    def address(self) -> str | None:
        """Cloud address of the current or last connection attempt."""
        return self._connection.address if self._connection else None

    @property
    def last_error(self) -> str | None:
        """The last connection error, if any."""
        return self._connection.last_error if self._connection else None

    async def async_start(self) -> None:
        """Subscribe locally and start connecting to the cloud."""
        options = self._entry.options
        advanced: dict[str, Any] = options.get(CONF_ADVANCED) or {}
        self._connection = CloudConnection(
            client_id=self._serial,
            username=options[CONF_DEVICE_USERNAME],
            password=options[CONF_DEVICE_PASSWORD],
            subscriptions=sorted(self._downlink),
            unsubscriptions=[
                device_topic(self._model, self._serial, channel, Direction.CLOUD)
                for channel in BLOCKED_DOWNLINK_CHANNELS
            ]
            + _session_wildcards(self._model, self._serial),
            on_message=self._message_from_cloud,
            on_status=self._status_from_cloud,
            host=advanced.get(CONF_CLOUD_HOST) or CLOUD_HOST,
            pins=parse_pins(advanced.get(CONF_CLOUD_KEY_PINS)),
        )
        # Raw bytes, so the cloud gets exactly what the device sent.
        self._unsubscribe = await mqtt.async_subscribe(
            self.hass,
            device_uplink_filter(self._model, self._serial),
            self._async_message_from_device,
            qos=1,
            encoding=None,
        )
        # Set before the entities are added, so they never show "disconnected"
        # while the first connection attempt is still being scheduled.
        self.status = CloudStatus.CONNECTING
        self._connection.start()

    async def async_stop(self) -> None:
        """Stop forwarding and disconnect from the cloud."""
        # From here nothing paho's thread still hands over is acted on.
        self._stopped = True
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None
        if self._connection:
            await self.hass.async_add_executor_job(self._connection.stop)
        if self._cancel_stable_check:
            self._cancel_stable_check()
            self._cancel_stable_check = None
        for issue_id in (*_ISSUES.values(), _CONFLICT_ISSUE):
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id(issue_id))

    @callback
    def _async_message_from_device(self, msg: mqtt.ReceiveMessage) -> None:
        assert self._connection is not None
        if msg.retain:
            # Stored on the broker, not sent by the device now (see the
            # coordinator): never pass it to the cloud as the device.
            self.dropped_count += 1
            return
        payload = msg.payload
        if isinstance(payload, str):
            payload = payload.encode()
        if self._is_answer_to_own_state_request(payload):
            self.dropped_count += 1
            return
        if self._connection.publish(msg.topic, payload):
            self.uplink_count += 1
        else:
            self.dropped_count += 1

    def _is_answer_to_own_state_request(self, payload: bytes) -> bool:
        """True for the device's answer to a state request from Home Assistant.

        The fountain answers ATTR_GET_SERVICE on event/post with the request's
        msgId. The cloud, which never sent that request, then sends it back
        to the device, which answers again: up to four answers per request
        (2026-12-16). The Luma answers with ATTR_PUSH_EVENT instead.
        """
        if self._own_state_request is None or b'"ATTR_GET_SERVICE"' not in payload:
            return False
        try:
            message = json.loads(payload)
        except ValueError:
            return False
        return (
            isinstance(message, dict)
            and message.get("cmd") == "ATTR_GET_SERVICE"
            and self._own_state_request(message.get("msgId"))
        )

    def _message_from_cloud(self, topic: str, payload: bytes) -> None:
        """Called from the network thread."""
        if self._stopped:
            return
        if topic not in self._downlink:
            # A persistent session can still carry subscriptions the device
            # made itself, e.g. device/ota/sub. Never pass those on.
            _LOGGER.debug("Not relaying %s", topic)
            return
        self.hass.loop.call_soon_threadsafe(self._async_publish_local, topic, payload)

    @callback
    def _async_publish_local(self, topic: str, payload: bytes) -> None:
        if self._stopped:
            return
        if topic == self._broadcast and not async_get_hub(self.hass).is_new_broadcast(
            topic, payload
        ):
            # Another relay of the same model already passed it on.
            return
        if self._is_stale_action(topic, payload):
            return
        if topic == self._time_topic and self._is_answered_time_request(payload):
            return
        self.downlink_count += 1
        self._entry.async_create_background_task(
            self.hass,
            self._async_publish(topic, payload),
            f"{DOMAIN} relay to device",
        )

    def _is_answered_time_request(self, payload: bytes) -> bool:
        """True for a cloud answer to a time request the integration answered."""
        message = parse_message(self._time_topic, payload)
        if message is None or not is_time_reply(message):
            return False
        msg_id = str(message.msg_id) if message.msg_id else None
        if self._time_answers.claim(msg_id, TimeAnswerer.CLOUD):
            return False
        _LOGGER.debug(
            "Not relaying the cloud's late time answer for %s", self._entry.title
        )
        return True

    def _is_stale_action(self, topic: str, payload: bytes) -> bool:
        message = (
            parse_broadcast(topic, payload)
            if topic == self._broadcast
            else parse_message(topic, payload)
        )
        if message is None:
            return False
        now_ms = int(dt_util.utcnow().timestamp() * 1000)
        reason = stale_action(
            message,
            now_ms,
            STALE_ACTION_AGE.total_seconds(),
            ACTION_CLOCK_SKEW.total_seconds(),
        )
        if reason is None:
            return False
        self.stale_action_count += 1
        _LOGGER.warning(
            "Dropped %s %s from the cloud for %s: %s",
            message.cmd,
            message.payload.get("action"),
            self._entry.title,
            reason,
        )
        return True

    async def _async_publish(self, topic: str, payload: bytes) -> None:
        # QoS 0 like the integration's own commands (coordinator.py): an
        # action the broker could not take now must not run after a
        # reconnect.
        try:
            await mqtt.async_publish(self.hass, topic, payload, qos=0)
        except HomeAssistantError as err:
            self.dropped_count += 1
            _LOGGER.debug("Could not relay %s to the device: %s", topic, err)

    def _status_from_cloud(self, status: CloudStatus) -> None:
        if self._stopped:
            return
        """Called from the network thread (and once from start())."""
        self.hass.loop.call_soon_threadsafe(self._async_set_status, status)

    @callback
    def _async_set_status(self, status: CloudStatus) -> None:
        if self._stopped or status is self.status:
            return
        now = dt_util.utcnow()
        if (
            self.connected_since is not None
            and now - self.connected_since < SHORT_CONNECTION
        ):
            self._async_note_short_connection(now)
        self.status = status
        self.connected_since = now if status is CloudStatus.CONNECTED else None
        if self._cancel_stable_check:
            self._cancel_stable_check()
            self._cancel_stable_check = None
        if status is CloudStatus.CONNECTED:
            self._cancel_stable_check = async_call_later(
                self.hass, STABLE_AFTER, self._async_connection_stable
            )
        for issue_status, issue_id in _ISSUES.items():
            if status is issue_status:
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    self._issue_id(issue_id),
                    is_fixable=False,
                    severity=ir.IssueSeverity.ERROR,
                    translation_key=issue_id,
                    translation_placeholders={"name": self._entry.title},
                )
            elif status is CloudStatus.CONNECTED:
                ir.async_delete_issue(self.hass, DOMAIN, self._issue_id(issue_id))
        if status is CloudStatus.AUTH_FAILED:
            # Home Assistant's own way to ask for the new login.
            self._entry.async_start_reauth(self.hass)
        self._on_change()

    @callback
    def _async_note_short_connection(self, now: datetime) -> None:
        self._short_connections.append(now)
        while self._short_connections and (
            now - self._short_connections[0] > CONFLICT_WINDOW
        ):
            self._short_connections.popleft()
        if len(self._short_connections) >= CONFLICT_COUNT and not (
            self._conflict_issue
        ):
            self._conflict_issue = True
            _LOGGER.warning(
                "The cloud keeps dropping the relay's connection: another "
                "connection probably uses this device's serial number"
            )
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                self._issue_id(_CONFLICT_ISSUE),
                is_fixable=False,
                severity=ir.IssueSeverity.ERROR,
                learn_more_url=NETWORK_GUIDE_URL,
                translation_key=_CONFLICT_ISSUE,
                translation_placeholders={"name": self._entry.title},
            )

    @callback
    def _async_connection_stable(self, _now: datetime) -> None:
        self._cancel_stable_check = None
        self._short_connections.clear()
        if self._conflict_issue:
            self._conflict_issue = False
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id(_CONFLICT_ISSUE))

    def _issue_id(self, issue: str) -> str:
        return f"{issue}_{self._entry.entry_id}"

    def as_diagnostics(self) -> dict[str, Any]:
        """State for the diagnostics download."""
        return {
            "status": self.status,
            "connected_since": self.connected_since.isoformat()
            if self.connected_since
            else None,
            "address": self.address,
            "last_error": self.last_error,
            "uplink_count": self.uplink_count,
            "downlink_count": self.downlink_count,
            "dropped_count": self.dropped_count,
            "stale_action_count": self.stale_action_count,
            "short_connections": len(self._short_connections),
            "refused_subscriptions": len(
                getattr(self._connection, "refused_subscriptions", ()) or ()
            ),
        }
