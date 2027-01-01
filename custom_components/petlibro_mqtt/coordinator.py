"""State of one device, fed by MQTT pushes."""

from __future__ import annotations

import asyncio
from collections import OrderedDict, deque
from collections.abc import Callable
from datetime import datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.helpers.event import (
    async_call_later,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    COMMAND_TIMEOUT,
    CONF_CAMERA_HOST,
    CONF_MODEL,
    CONF_SERIAL,
    DOMAIN,
    NETWORK_GUIDE_URL,
    OFFLINE_AFTER,
    ONLINE_CHECK_INTERVAL,
    SILENT_AFTER,
    STATE_REQUEST_MIN_INTERVAL,
    STORAGE_SAVE_DELAY,
    STORAGE_VERSION,
)
from .descriptions import ModelDefinition
from .models import MODELS
from .protocol import (
    START_ACTIONS,
    STOP_PREFIX,
    STOPPABLE_ACTIONS,
    Activity,
    Command,
    Deduplicator,
    DeviceState,
    Direction,
    Message,
    Reply,
    TimeAnswerer,
    TimeAnswers,
    attr_get,
    attr_set,
    build_command,
    config_from_sync,
    device_topic,
    device_uplink_filter,
    execute,
    is_time_request,
    parse_message,
    parse_reply,
    pets_from_profile,
    settings_from_command,
    time_reply,
)

if TYPE_CHECKING:
    from .kalay.stream import CameraStream
    from .protocol.visits import VisitRecord
    from .recorder import Recorder
    from .relay import CloudRelay

# Settings sent by others (the app through the cloud), waiting for the
# device's reply. Replies come within a second; keep only a few.
_MAX_EXTERNAL_SETS = 32
# Network errors the device reported, kept for the diagnostics.
DEVICE_LOG_SIZE = 20

# With the relay connected the cloud answers the time request (0.1-0.3 s in
# the captures). Without its answer by then, the integration answers; the
# device drops its connection after about 30 s without one.
TIME_ANSWER_FALLBACK = 5.0

# QoS (docs/architecture.md, "MQTT QoS"): what the device sends is
# subscribed with QoS 1, so a short hiccup between Home Assistant and the
# broker loses no event (duplicates are dropped by the Deduplicator). What
# Home Assistant sends goes with QoS 0: paho keeps QoS 1 messages it could
# not deliver and sends them after a reconnect, so a command the user saw
# fail could run minutes later. The device's reply is the acknowledgement.
SUBSCRIBE_QOS = 1
PUBLISH_QOS = 0

_LOGGER = logging.getLogger(__name__)

type PetlibroConfigEntry = ConfigEntry[PetlibroCoordinator]


class PetlibroCoordinator(DataUpdateCoordinator[DeviceState]):
    """Receives a device's MQTT messages and keeps its state.

    Nothing is polled. The full state is requested once at start, after an
    MQTT reconnect and when the device comes back online; after that the
    device pushes every change. The state is also saved so entities have
    values right after a restart.
    """

    config_entry: PetlibroConfigEntry

    def __init__(self, hass: HomeAssistant, entry: PetlibroConfigEntry) -> None:
        """Set up for one config entry."""
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN)
        self.serial: str = entry.data[CONF_SERIAL]
        self.model: ModelDefinition = MODELS[entry.data[CONF_MODEL]]
        self.data = self._new_state(DeviceState())
        self.last_seen: datetime | None = None
        # Settings kept in Home Assistant, not on the device (see
        # PetlibroLocalNumberDescription).
        self.local_settings: dict[str, Any] = {}
        self._online = False
        self._dedup = Deduplicator()
        # The newest network errors the device reported (diagnostics).
        self.device_log: deque[dict[str, Any]] = deque(maxlen=DEVICE_LOG_SIZE)
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self._unsubscribe: list[CALLBACK_TYPE] = []
        self._cancel_pause_check: CALLBACK_TYPE | None = None
        self._pending: dict[str, asyncio.Future[Reply]] = {}
        self._last_state_request: datetime | None = None
        # msgIds of our own state requests, for the relay (see
        # is_own_state_request).
        self._own_state_requests: deque[str] = deque(maxlen=16)
        # The state is live once the device was heard since this start; until
        # then it is the saved one, possibly old.
        self._live = False
        self._mqtt_connected = True
        self._bad_message_logged: dict[str | None, datetime] = {}
        self._pending_cmd: dict[str, str] = {}
        # One start action at a time; stops never wait for it.
        self._start_lock = asyncio.Lock()
        self._external_sets: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.relay: CloudRelay | None = None
        # One answer per time request, from the cloud (relay) or from here.
        self.time_answers = TimeAnswers()
        self._time_fallbacks: dict[str, CALLBACK_TYPE] = {}
        # Shared by the camera entity and the recorder (models with a camera).
        self.camera_stream: CameraStream | None = None
        self.recorder: Recorder | None = None
        self._message_listeners: list[Callable[[Message], None]] = []
        self.device_name = self._initial_device_name(hass, entry)
        # When each channel last carried a message from the device.
        self.last_message: dict[str, datetime] = {}
        self._started_at = dt_util.utcnow()
        self._silent_issue = False

    def _initial_device_name(self, hass: HomeAssistant, entry: ConfigEntry) -> str:
        """Name for a new device: the model's short name.

        If another device of the same model is already set up, the end of the
        serial number is added ("Luma 7F47"), so entity IDs stay readable.
        Only used when the device is created; renames in HA are kept.
        """
        name = self.model.default_name
        for other in hass.config_entries.async_entries(DOMAIN):
            if (
                other.entry_id != entry.entry_id
                and other.data.get(CONF_MODEL) == self.model.model
                and (other.created_at, other.entry_id)
                < (entry.created_at, entry.entry_id)
            ):
                return f"{name} {self.serial[-4:]}"
        return name

    def _device_entry(self) -> dr.DeviceEntry | None:
        registry = dr.async_get(self.hass)
        identifier = (DOMAIN, self.serial)
        if hasattr(registry, "async_get_device_by_identifier"):
            return registry.async_get_device_by_identifier(
                identifier, self.config_entry.entry_id
            )
        # Home Assistant before 2026.10
        return registry.async_get_device(identifiers={identifier})

    @property
    def device_id(self) -> str | None:
        """Device registry ID of this device, once it exists."""
        device = self._device_entry()
        return device.id if device else None

    @property
    def display_name(self) -> str:
        """The device's name as shown in Home Assistant."""
        device = self._device_entry()
        if device is None:
            return self.device_name
        return device.name_by_user or device.name or self.device_name

    @property
    def camera_host(self) -> str | None:
        """The device's IP address for its camera (option)."""
        return self.config_entry.options.get(CONF_CAMERA_HOST) or None

    @callback
    def async_add_message_listener(
        self, listener: Callable[[Message], None]
    ) -> CALLBACK_TYPE:
        """Call `listener` with every message the device sends."""
        self._message_listeners.append(listener)

        @callback
        def remove() -> None:
            if listener in self._message_listeners:
                self._message_listeners.remove(listener)

        return remove

    def is_own_state_request(self, msg_id: Any) -> bool:
        """True if Home Assistant sent the state request with this msgId."""
        return isinstance(msg_id, str) and msg_id in self._own_state_requests

    @property
    def online(self) -> bool:
        """True if the device was heard from recently."""
        return self._online

    async def async_start(self) -> None:
        """Restore saved state and subscribe to the device's topics."""
        if stored := await self._store.async_load():
            self.data = self._new_state(
                DeviceState.from_dict(stored.get("state") or {})
            )
            if last_seen := stored.get("last_seen"):
                self.last_seen = dt_util.parse_datetime(last_seen)
            if isinstance(local := stored.get("local_settings"), dict):
                self.local_settings = local
            self._online = self._compute_online()
        self._unsubscribe.append(
            await mqtt.async_subscribe(
                self.hass,
                device_uplink_filter(self.model.model, self.serial),
                self._async_message_received,
                qos=SUBSCRIBE_QOS,
            )
        )
        # Commands to the device (from the cloud, i.e. the app): settings
        # changed in the app show up at once, because the device pushes only
        # some of them.
        self._unsubscribe.append(
            await mqtt.async_subscribe(
                self.hass,
                device_topic(self.model.model, self.serial, "service", Direction.CLOUD),
                self._async_message_received,
                qos=SUBSCRIBE_QOS,
            )
        )
        self._unsubscribe.append(
            async_track_time_interval(
                self.hass, self._async_check_online, ONLINE_CHECK_INTERVAL
            )
        )
        # "Visits today" starts again at midnight.
        self._unsubscribe.append(
            async_track_time_change(
                self.hass, self._async_new_day, hour=0, minute=0, second=1
            )
        )
        self._unsubscribe.append(
            mqtt.async_subscribe_connection_status(
                self.hass, self._async_mqtt_connection_changed
            )
        )
        self._mqtt_connected = mqtt.is_connected(self.hass)
        if self._mqtt_connected:
            self._async_request_state()

    async def async_stop(self) -> None:
        """Unsubscribe and save the state."""
        self._async_set_silent_issue(False)
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe.clear()
        if self._cancel_pause_check:
            self._cancel_pause_check()
            self._cancel_pause_check = None
        for cancel in self._time_fallbacks.values():
            cancel()
        self._time_fallbacks.clear()
        for future in self._pending.values():
            future.cancel()
        self._pending.clear()
        await self._store.async_save(self._stored_data())

    async def async_send(self, command: Command) -> Reply:
        """Publish a command and wait for the device's reply.

        Raises HomeAssistantError if the device does not answer in time.
        A rejection (code != 0) is returned, not raised.
        """
        if not self._mqtt_connected:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="broker_disconnected",
                translation_placeholders={"command": _describe(command)},
            )
        future: asyncio.Future[Reply] = self.hass.loop.create_future()
        self._pending[command.msg_id] = future
        self._pending_cmd[command.msg_id] = command.cmd
        try:
            await mqtt.async_publish(
                self.hass, command.topic, command.encode(), qos=PUBLISH_QOS
            )
            async with asyncio.timeout(COMMAND_TIMEOUT):
                reply = await future
        except TimeoutError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="no_reply",
                translation_placeholders={"command": _describe(command)},
            ) from err
        finally:
            self._pending.pop(command.msg_id, None)
            self._pending_cmd.pop(command.msg_id, None)
        _LOGGER.debug("%s answered with code %s", _describe(command), reply.code)
        return reply

    @property
    def live(self) -> bool:
        """True if the state is current: online and heard since this start."""
        return self._live and self._online

    async def async_execute(self, action: str) -> None:
        """Run an action (CLEAN, LEVELING, EMPTY, ...).

        Actions that start the drum need a current state that does not speak
        against them (see DeviceState.start_blocker), and run one at a time.
        """
        if action not in START_ACTIONS:
            await self._async_execute(action)
            return
        if self._start_lock.locked():
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_pending"
            )
        async with self._start_lock:
            reason = "state_unknown" if not self.live else self.data.start_blocker()
            if reason is not None:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key=reason,
                    translation_placeholders={"action": action},
                )
            await self._async_execute(action)

    async def _async_execute(self, action: str) -> None:
        command = execute(self.model.model, self.serial, action)
        reply = await self.async_send(command)
        if not reply.ok:
            raise _rejected(command, reply)

    async def async_command(self, cmd: str, fields: dict[str, Any]) -> None:
        """Send any other command and raise unless the device accepts it."""
        command = build_command(self.model.model, self.serial, cmd, fields)
        reply = await self.async_send(command)
        if not reply.ok:
            raise _rejected(command, reply)

    async def async_set(self, fields: dict[str, Any]) -> None:
        """Change settings, then read the full state back.

        The accepted values are shown at once. The device does not push every
        change, so the full state is requested to confirm them; if the device
        ignored a field, that corrects the shown value.
        """
        command = attr_set(self.model.model, self.serial, fields)
        reply = await self.async_send(command)
        if not reply.ok:
            raise _rejected(command, reply)
        self.data.apply_settings(fields)
        self.async_set_updated_data(self.data)
        self._async_request_state(force=True)

    @callback
    def async_set_local_setting(self, key: str, value: Any) -> None:
        """Change a setting kept in Home Assistant and save it."""
        self.local_settings[key] = value
        self._store.async_delay_save(self._stored_data, STORAGE_SAVE_DELAY)
        self.async_update_listeners()

    async def async_cancel(self) -> None:
        """Stop the running operation.

        The Luma accepts STOP_<action> only while something runs. If the
        running action is unknown, every STOP_* is tried in turn.
        """
        activity = self.data.stable_activity()
        if self.live and activity is Activity.IDLE:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="nothing_to_cancel"
            )
        # Without a current state (saved state after a restart) the saved
        # action may be wrong: try every STOP_*.
        action = self.data.attributes.get("deviceAction") if self.live else None
        self.data.note_stop_requested()
        candidates = (
            [action] if action in STOPPABLE_ACTIONS else list(STOPPABLE_ACTIONS)
        )
        try:
            for candidate in candidates:
                command = execute(
                    self.model.model, self.serial, STOP_PREFIX + candidate
                )
                reply = await self.async_send(command)
                if reply.ok:
                    return
        except BaseException:
            self.data.clear_stop_request()
            raise
        self.data.clear_stop_request()
        raise _rejected(command, reply)

    @callback
    def _async_request_state(self, force: bool = False) -> None:
        """Ask the device for its full state (answer comes as a push)."""
        now = dt_util.utcnow()
        if (
            not force
            and self._last_state_request is not None
            and now - self._last_state_request < STATE_REQUEST_MIN_INTERVAL
        ):
            return
        self._last_state_request = now
        command = attr_get(self.model.model, self.serial)
        self._own_state_requests.append(command.msg_id)
        self.config_entry.async_create_background_task(
            self.hass, self._async_publish(command), f"{DOMAIN} state request"
        )

    @callback
    def _async_handle_time_request(self, message: Message) -> None:
        """Make sure the time request gets one answer.

        Without an answer the device drops its connection after about 30 s
        and connects again, over and over. With the relay connected the
        cloud answers; if it does not within TIME_ANSWER_FALLBACK, or the
        relay is not connected (cloud down, login refused, certificate
        mismatch, still connecting), the integration answers.
        """
        relay = self.relay
        msg_id = str(message.msg_id) if message.msg_id else ""
        if relay is None or not relay.cloud_connected or not msg_id:
            self._async_answer_time_request(message)
            return
        if cancel := self._time_fallbacks.pop(msg_id, None):
            cancel()

        @callback
        def _fallback(_now: datetime) -> None:
            self._time_fallbacks.pop(msg_id, None)
            if self.time_answers.answered_by(msg_id) is None:
                _LOGGER.debug(
                    "%s: no time answer from the cloud, answering it here",
                    self.display_name,
                )
            self._async_answer_time_request(message)

        self._time_fallbacks[msg_id] = async_call_later(
            self.hass, TIME_ANSWER_FALLBACK, _fallback
        )

    @callback
    def _async_answer_time_request(self, message: Message) -> None:
        """Answer the time request as the cloud would, unless it already has."""
        msg_id = str(message.msg_id) if message.msg_id else None
        if not self.time_answers.claim(msg_id, TimeAnswerer.LOCAL):
            return
        command = time_reply(message, dt_util.get_default_time_zone(), dt_util.utcnow())
        self.config_entry.async_create_background_task(
            self.hass, self._async_publish(command), f"{DOMAIN} time answer"
        )

    async def _async_publish(self, command: Command) -> None:
        try:
            await mqtt.async_publish(
                self.hass, command.topic, command.encode(), qos=PUBLISH_QOS
            )
        except HomeAssistantError as err:
            _LOGGER.debug("Could not send %s: %s", command.cmd, err)

    @callback
    def _async_log_bad_message(self, message: Message) -> None:
        """Log a message the state could not take, at most once an hour per
        command (without the payload: it can hold private data)."""
        now = dt_util.utcnow()
        last = self._bad_message_logged.get(message.cmd)
        if last is not None and now - last < timedelta(hours=1):
            return
        self._bad_message_logged[message.cmd] = now
        _LOGGER.warning(
            "%s: could not use a %s message on %s; please report it",
            self.display_name,
            message.cmd,
            message.topic.channel,
            exc_info=True,
        )

    @callback
    def _async_mqtt_connection_changed(self, connected: bool) -> None:
        was_connected, self._mqtt_connected = self._mqtt_connected, connected
        if connected:
            # After an outage the state may be old: ask now, not throttled.
            self._async_request_state(force=not was_connected)
            return
        # Without the broker nothing from the device can arrive: offline now,
        # not after OFFLINE_AFTER, and live only after the next message.
        self._live = False
        if self._online:
            _LOGGER.info("%s: MQTT broker connection lost", self.display_name)
            self._online = False
            self.async_update_listeners()

    @callback
    def _async_message_received(self, msg: mqtt.ReceiveMessage) -> None:
        if msg.retain:
            # A broker sets retain only for stored messages it hands to a new
            # subscription, never for live ones: old by definition. It must
            # not make the device look online.
            _LOGGER.debug("%s: ignoring retained %s", self.display_name, msg.topic)
            return
        message = parse_message(msg.topic, msg.payload)
        if message is None or message.topic.serial != self.serial:
            return
        if self._dedup.is_duplicate(message):
            return
        if message.topic.direction is Direction.CLOUD:
            if (pets := pets_from_profile(message)) is not None:
                # The cloud's list is what the app shows; take it as sent.
                if pets != self.data.pets:
                    self.data.pets = pets
                    self._store.async_delay_save(self._stored_data, STORAGE_SAVE_DELAY)
                    self.async_set_updated_data(self.data)
                return
            if (config := config_from_sync(message)) is not None:
                # Not answered by every firmware, and never pushed back:
                # taken as sent.
                if any(self.data.attributes.get(k) != v for k, v in config.items()):
                    self.data.attributes.update(config)
                    self._store.async_delay_save(self._stored_data, STORAGE_SAVE_DELAY)
                    self.async_set_updated_data(self.data)
                return
            if (fields := settings_from_command(message)) and (
                message.msg_id not in self._pending
            ):
                self._external_sets[message.msg_id] = fields
                while len(self._external_sets) > _MAX_EXTERNAL_SETS:
                    self._external_sets.popitem(last=False)
            return
        self.last_seen = dt_util.utcnow()
        self._live = True
        self.last_message[message.topic.channel] = self.last_seen
        if is_time_request(message):
            self._async_handle_time_request(message)
        self._async_set_silent_issue(False)
        was_online = self._online
        self._online = True
        if not was_online:
            _LOGGER.debug("%s: online", self.display_name)
            self._async_request_state()
        # Only the first reply to a command counts (see parse_reply).
        if (
            (reply := parse_reply(message))
            # Matched by msgId and command: a reply to something else with
            # the same msgId (e.g. a cloud command) does not count.
            and self._pending_cmd.get(reply.msg_id) in (reply.cmd, None)
            and (future := self._pending.pop(reply.msg_id, None))
            and not future.done()
        ):
            future.set_result(reply)
        external = self._external_sets.pop(reply.msg_id, None) if reply else None
        firmware = self.data.firmware
        if message.cmd == "DEVICE_LOG_REPORT_EVENT":
            self._async_note_device_log(message.payload)
        try:
            changed = self.data.apply(message)
        except Exception:  # noqa: BLE001 - one odd message must not stop the rest
            self._async_log_bad_message(message)
            changed = False
        if external and reply and reply.ok:
            self.data.apply_settings(external)
            changed = True
        if firmware != self.data.firmware:
            self._async_update_device_registry()
        self._store.async_delay_save(self._stored_data, STORAGE_SAVE_DELAY)
        self._async_schedule_pause_check()
        if changed or not was_online:
            self.async_set_updated_data(self.data)
        for listener in list(self._message_listeners):
            listener(message)

    @callback
    def async_assign_visit(
        self, pet_id: int | None, first: int, last: int, visit: VisitRecord | None
    ) -> None:
        """Give a visit to a pet or to none (see DeviceState.assign_visit)."""
        self.data.assign_visit(pet_id, first, last, visit)
        self._store.async_delay_save(self._stored_data, STORAGE_SAVE_DELAY)
        self.async_update_listeners()

    @callback
    def _async_schedule_pause_check(self) -> None:
        """Update entities when a hidden transition outlasts the grace period."""
        if self._cancel_pause_check:
            self._cancel_pause_check()
            self._cancel_pause_check = None
        if (remaining := self.data.grace_remaining()) is not None:
            self._cancel_pause_check = async_call_later(
                self.hass, remaining + 0.1, self._async_pause_check
            )

    @callback
    def _async_pause_check(self, _now: datetime) -> None:
        self._cancel_pause_check = None
        self.async_update_listeners()

    @callback
    def _async_new_day(self, _now: datetime) -> None:
        if self.data.visits or self.data.unassigned.count:
            self.async_update_listeners()

    @callback
    def _async_check_online(self, _now: datetime) -> None:
        online = self._compute_online()
        if online != self._online:
            if not online:
                _LOGGER.info(
                    "%s: offline, not heard from for %d s",
                    self.display_name,
                    OFFLINE_AFTER.total_seconds(),
                )
            self._online = online
            self.async_update_listeners()
        heard = max(self.last_seen or self._started_at, self._started_at)
        if dt_util.utcnow() - heard > SILENT_AFTER:
            self._async_set_silent_issue(True)

    @callback
    def _async_note_device_log(self, payload: dict[str, Any]) -> None:
        """Keep the network errors the device reports after a reconnect.

        The fountain sends DEVICE_LOG_REPORT_EVENT with what went wrong while
        it was away (NET_CONNECT_ERR: WIFI_CONNECT_ERR, MQTT_WAIT_WIFI_ERR
        with a reason code). Shown in the diagnostics.
        """
        logs = payload.get("logs")
        if not isinstance(logs, list):
            return
        for entry in logs:
            if not isinstance(entry, dict):
                continue
            content = entry.get("content")
            content = content if isinstance(content, dict) else {}
            at = entry.get("time")
            note = {
                "time": dt_util.utc_from_timestamp(at / 1000).isoformat()
                if isinstance(at, int) and at > 0
                else None,
                "type": entry.get("type"),
                "event": content.get("type"),
                "reason": content.get("reason"),
            }
            self.device_log.append(note)
            _LOGGER.debug("%s reported %s", self.display_name, note)

    @callback
    def _async_set_silent_issue(self, silent: bool) -> None:
        """Point at the network setup when the device stays silent.

        Counted from setup at the earliest: after a long Home Assistant
        downtime the device gets the same time as after a restart.
        """
        if silent == self._silent_issue:
            return
        self._silent_issue = silent
        issue_id = f"device_silent_{self.config_entry.entry_id}"
        if not silent:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            learn_more_url=NETWORK_GUIDE_URL,
            translation_key="device_silent",
            translation_placeholders={
                "name": self.config_entry.title,
                "minutes": str(int(SILENT_AFTER.total_seconds() // 60)),
                "topic": device_uplink_filter(self.model.model, self.serial),
            },
        )

    def _compute_online(self) -> bool:
        """Heard from recently, since this start and since the broker came
        back: a saved last_seen alone does not make the device online."""
        return (
            self._live
            and self._mqtt_connected
            and self.last_seen is not None
            and dt_util.utcnow() - self.last_seen < OFFLINE_AFTER
        )

    @callback
    def _async_update_device_registry(self) -> None:
        if device := self._device_entry():
            dr.async_get(self.hass).async_update_device(
                device.id,
                sw_version=self.data.firmware,
                hw_version=self.data.hardware,
            )

    @staticmethod
    def _new_state(state: DeviceState) -> DeviceState:
        # Use HA's clock so the pause grace period follows it (and tests can
        # move it).
        state.clock = lambda: dt_util.utcnow().timestamp()
        state.wall_clock = lambda: dt_util.utcnow().timestamp()
        state.day_of = lambda ms: (
            dt_util.as_local(dt_util.utc_from_timestamp(ms / 1000)).date().isoformat()
        )
        return state

    def _stored_data(self) -> dict[str, Any]:
        return {
            "state": self.data.as_dict(),
            "last_seen": self.last_seen.isoformat() if self.last_seen else None,
            "local_settings": self.local_settings,
        }


def _describe(command: Command) -> str:
    """The action (LEVELING, ...) of an action command, else the command."""
    action = command.payload.get("action")
    return str(action) if action else command.cmd


def _rejected(command: Command, reply: Reply) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="command_rejected",
        translation_placeholders={
            "command": _describe(command),
            "code": str(reply.code),
            # The device sends no text with its codes so far.
            "detail": f": {reply.message}" if reply.message else "",
        },
    )
