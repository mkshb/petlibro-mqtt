"""Build commands for a device (cloud -> device, service/sub).

Pure Python, no Home Assistant imports.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
import time
from typing import Any
import uuid

from .messages import Direction, Message, device_topic

CMD_ATTR_GET = "ATTR_GET_SERVICE"
CMD_EXECUTE = "DEVICE_EXECUTE_SERVICE"
CMD_ATTR_SET = "ATTR_SET_SERVICE"

# Actions of DEVICE_EXECUTE_SERVICE (Luma). There is no plain STOP (refused
# with code 1001) and no PURIFY/VACUUM.
ACTION_CLEAN = "CLEAN"
ACTION_LEVELING = "LEVELING"
ACTION_EMPTY = "EMPTY"
STOP_PREFIX = "STOP_"
STOPPABLE_ACTIONS = (ACTION_CLEAN, ACTION_EMPTY, ACTION_LEVELING)
# Actions that start the drum.
START_ACTIONS = frozenset({ACTION_CLEAN, ACTION_EMPTY, ACTION_LEVELING})


@dataclass(frozen=True, slots=True)
class Command:
    """A command ready to publish."""

    topic: str
    msg_id: str
    payload: dict[str, Any]

    @property
    def cmd(self) -> str:
        """The command name."""
        return str(self.payload["cmd"])

    def encode(self) -> str:
        """JSON payload."""
        return json.dumps(self.payload, separators=(",", ":"))


def build_command(
    model: str, serial: str, cmd: str, fields: dict[str, Any] | None = None
) -> Command:
    """Build a command with a fresh msgId, like the cloud does."""
    msg_id = uuid.uuid4().hex
    payload: dict[str, Any] = {"cmd": cmd, **(fields or {})}
    payload["ts"] = int(time.time() * 1000)
    payload["msgId"] = msg_id
    return Command(
        topic=device_topic(model, serial, "service", Direction.CLOUD),
        msg_id=msg_id,
        payload=payload,
    )


def attr_get(model: str, serial: str) -> Command:
    """Ask for the full attribute set.

    The device answers with a full ATTR_PUSH_EVENT on event/post that reuses
    the msgId; there is no reply on service/post.
    """
    return build_command(model, serial, CMD_ATTR_GET)


def execute(model: str, serial: str, action: str) -> Command:
    """Start or stop an operation (CLEAN, LEVELING, EMPTY, STOP_CLEAN, ...)."""
    return build_command(model, serial, CMD_EXECUTE, {"action": action})


def attr_set(model: str, serial: str, fields: dict[str, Any]) -> Command:
    """Change settings. Field names are those of ATTR_PUSH_EVENT.

    The app always sends a bundle (time windows plus the changed field); only
    the changed fields are sent here. The device replies on service/post and
    pushes some changes (not all) as ATTR_PUSH_EVENT.
    """
    return build_command(model, serial, CMD_ATTR_SET, fields)


@dataclass(frozen=True, slots=True)
class Reply:
    """The device's answer to a command (service/post)."""

    msg_id: str
    cmd: str | None
    code: int | None
    message: str | None

    @property
    def ok(self) -> bool:
        """True if the device accepted the command."""
        return self.code == 0


# Payload keys that are not settings.
_NOT_SETTINGS = frozenset({"cmd", "ts", "msgId", "seq", "code", "msg", "linkId"})


def settings_from_command(message: Message) -> dict[str, Any] | None:
    """The fields of an ATTR_SET_SERVICE someone else sent (the app via cloud).

    They only count once the device answers the msgId with code 0.
    """
    topic = message.topic
    if (
        topic.direction is not Direction.CLOUD
        or topic.channel != "service"
        or message.cmd != CMD_ATTR_SET
        or message.msg_id is None
    ):
        return None
    return {k: v for k, v in message.payload.items() if k not in _NOT_SETTINGS}


CMD_CONFIG_SYNC = "DEVICE_CONFIG_SYNC"
# Fields of DEVICE_CONFIG_SYNC the device acts on. lackWater is the fountain's
# pump-stop threshold. Its lowWater is not one of them: the fountain keeps the
# threshold set in the app (docs/protocol-fountain.md).
_CONFIG_SYNC_FIELDS = ("lackWater",)


def config_from_sync(message: Message) -> dict[str, Any] | None:
    """Settings the cloud gives the device in DEVICE_CONFIG_SYNC on connect."""
    topic = message.topic
    if (
        topic.direction is not Direction.CLOUD
        or topic.channel != "service"
        or message.cmd != CMD_CONFIG_SYNC
    ):
        return None
    fields = {
        key: message.payload[key]
        for key in _CONFIG_SYNC_FIELDS
        if key in message.payload
    }
    return fields or None


def action_age(message: Message, now_ms: int) -> float | None:
    """Age in seconds of an action sent to the device, None for anything else.

    Actions are DEVICE_EXECUTE_SERVICE (clean, empty, level, stop). The cloud
    keeps messages for an offline session and delivers them on the next
    connect, so an action from the app can arrive hours late.
    """
    topic = message.topic
    if (
        topic.direction is not Direction.CLOUD
        or topic.channel != "service"
        or message.cmd != CMD_EXECUTE
    ):
        return None
    sent = message.payload.get("ts")
    if not isinstance(sent, int | float) or isinstance(sent, bool):
        return None
    return (now_ms - sent) / 1000


def stale_action(
    message: Message, now_ms: int, max_age: float, max_ahead: float
) -> str | None:
    """Why an action from the cloud must not reach the device, None if it may.

    For DEVICE_EXECUTE_SERVICE on any channel (also the model broadcast).
    The cloud keeps messages for an offline session and delivers them later.
    A start (anything but STOP_*) needs a valid send time (`ts`, ms) at most
    `max_age` seconds old and at most `max_ahead` seconds ahead (clock skew);
    without one its age is unknown and it is dropped. A stop is dropped only
    when it is known to be older than `max_age`: stopping is the safe side.
    The app's actions arrived 0.05 s after their `ts` in the captures.
    """
    if message.topic.direction is not Direction.CLOUD or message.cmd != CMD_EXECUTE:
        return None
    action = message.payload.get("action")
    stop = isinstance(action, str) and action.startswith(STOP_PREFIX)
    sent = message.payload.get("ts")
    if (
        not isinstance(sent, int | float)
        or isinstance(sent, bool)
        or not math.isfinite(sent)
    ):
        return None if stop else "no valid send time"
    age = (now_ms - sent) / 1000
    if age > max_age:
        return f"sent {age:.0f} s ago"
    if age < -max_ahead and not stop:
        return f"sent {-age:.0f} s in the future"
    return None


def parse_reply(message: Message) -> Reply | None:
    """Return the reply if this message answers a command.

    Replies come on service/post with the msgId of the command. The device can
    answer one command twice (seen: code 0, then 2058 during its short pause
    at the start of a clean). Only the first reply counts; the caller drops
    later ones because the msgId is no longer pending.
    """
    topic = message.topic
    if topic.direction is not Direction.DEVICE or topic.channel != "service":
        return None
    if message.msg_id is None:
        return None
    code = message.payload.get("code")
    text = message.payload.get("msg")
    return Reply(
        msg_id=message.msg_id,
        cmd=message.cmd,
        code=code if isinstance(code, int) and not isinstance(code, bool) else None,
        message=text if isinstance(text, str) else None,
    )
