"""Tests for command building and reply parsing."""

import json

from custom_components.petlibro_mqtt.protocol import (
    action_age,
    attr_get,
    execute,
    parse_broadcast,
    parse_message,
    parse_reply,
    settings_from_command,
    stale_action,
)
from tests.replay import FIXTURE_CLEANS, MODEL, SERIAL, load_capture


def test_attr_get() -> None:
    command = attr_get(MODEL, SERIAL)
    assert command.topic == f"dl/{MODEL}/{SERIAL}/device/service/sub"
    payload = json.loads(command.encode())
    assert payload["cmd"] == "ATTR_GET_SERVICE"
    assert payload["msgId"] == command.msg_id
    assert isinstance(payload["ts"], int) and payload["ts"] > 1_700_000_000_000


def test_execute() -> None:
    command = execute(MODEL, SERIAL, "STOP_LEVELING")
    payload = json.loads(command.encode())
    assert payload["cmd"] == "DEVICE_EXECUTE_SERVICE"
    assert payload["action"] == "STOP_LEVELING"
    assert command.cmd == "DEVICE_EXECUTE_SERVICE"


def test_msg_ids_are_unique() -> None:
    assert attr_get(MODEL, SERIAL).msg_id != attr_get(MODEL, SERIAL).msg_id


def _message(topic: str, payload: dict) -> object:
    msg = parse_message(topic, json.dumps(payload))
    assert msg is not None
    return msg


def test_parse_reply_ok_and_rejected() -> None:
    topic = f"dl/{MODEL}/{SERIAL}/device/service/post"
    ok = parse_reply(
        _message(topic, {"cmd": "DEVICE_EXECUTE_SERVICE", "msgId": "m", "code": 0})
    )
    assert ok is not None and ok.ok and ok.msg_id == "m"
    refused = parse_reply(
        _message(
            topic,
            {"cmd": "DEVICE_EXECUTE_SERVICE", "msgId": "m", "code": 1001, "msg": "x"},
        )
    )
    assert refused is not None and not refused.ok
    assert refused.code == 1001 and refused.message == "x"


def test_parse_reply_ignores_other_channels() -> None:
    assert (
        parse_reply(
            _message(
                f"dl/{MODEL}/{SERIAL}/device/event/post",
                {"cmd": "ATTR_PUSH_EVENT", "msgId": "m"},
            )
        )
        is None
    )
    assert (
        parse_reply(
            _message(
                f"dl/{MODEL}/{SERIAL}/device/service/sub",
                {"cmd": "DEVICE_EXECUTE_SERVICE", "msgId": "m", "action": "CLEAN"},
            )
        )
        is None
    )


def test_capture_double_reply() -> None:
    """The Luma answered one CLEAN with code 0 and then with code 2058."""
    replies = [
        reply
        for _, topic, payload in load_capture(FIXTURE_CLEANS)
        if (msg := parse_message(topic, payload)) is not None
        and (reply := parse_reply(msg)) is not None
        and reply.cmd == "DEVICE_EXECUTE_SERVICE"
    ]
    assert [reply.code for reply in replies] == [0, 2058]
    assert replies[0].msg_id == replies[1].msg_id


def test_settings_from_command() -> None:
    sub = f"dl/{MODEL}/{SERIAL}/device/service/sub"
    fields = settings_from_command(
        _message(
            sub,
            {
                "cmd": "ATTR_SET_SERVICE",
                "sleepModeType": 1,
                "code": 0,
                "ts": 1,
                "msgId": "m",
                "linkId": "l",
            },
        )
    )
    assert fields == {"sleepModeType": 1}
    assert (
        settings_from_command(_message(sub, {"cmd": "ATTR_GET_SERVICE", "msgId": "m"}))
        is None
    )
    post = f"dl/{MODEL}/{SERIAL}/device/service/post"
    assert (
        settings_from_command(_message(post, {"cmd": "ATTR_SET_SERVICE", "msgId": "m"}))
        is None
    )


def test_action_age() -> None:
    topic = f"dl/{MODEL}/{SERIAL}/device/service/sub"
    now = 1_797_250_000_000

    def message(cmd: str, ts: object, channel_topic: str = topic):
        payload = {"cmd": cmd, "action": "CLEAN", "ts": ts, "msgId": "m"}
        return parse_message(channel_topic, json.dumps(payload))

    assert action_age(message("DEVICE_EXECUTE_SERVICE", now - 150_000), now) == 150
    assert action_age(message("DEVICE_EXECUTE_SERVICE", now), now) == 0
    # Settings and other commands are not actions.
    assert action_age(message("ATTR_SET_SERVICE", now - 150_000), now) is None
    # Only commands to the device count.
    post = f"dl/{MODEL}/{SERIAL}/device/service/post"
    assert action_age(message("DEVICE_EXECUTE_SERVICE", 0, post), now) is None
    # No usable timestamp: no age.
    assert action_age(message("DEVICE_EXECUTE_SERVICE", "x"), now) is None
    assert action_age(message("DEVICE_EXECUTE_SERVICE", True), now) is None


def test_stale_action() -> None:
    service = f"dl/{MODEL}/{SERIAL}/device/service/sub"
    broadcast = f"dl/{MODEL}/device/broadcast/sub"
    now = 1_797_250_000_000

    def verdict(action: str, ts: object = None, topic: str = service, **extra):
        payload = {"cmd": "DEVICE_EXECUTE_SERVICE", "action": action, "msgId": "m"}
        if ts is not None:
            payload["ts"] = ts
        parse = parse_broadcast if topic == broadcast else parse_message
        message = parse(topic, json.dumps({**payload, **extra}))
        assert message is not None
        return stale_action(message, now, 120, 30)

    # Current starts and stops pass.
    assert verdict("CLEAN", now - 5_000) is None
    assert verdict("STOP_CLEAN", now - 5_000) is None
    # Old: dropped, starts and stops.
    assert verdict("CLEAN", now - 1_482_000) == "sent 1482 s ago"
    assert verdict("STOP_CLEAN", now - 1_482_000) == "sent 1482 s ago"
    # A start without a valid time is dropped; a stop goes through.
    for bad in (None, "x", True):
        assert verdict("EMPTY", bad) == "no valid send time"
        assert verdict("STOP_EMPTY", bad) is None
    # Far ahead (clock or forged): a start is dropped, a stop passes.
    assert verdict("LEVELING", now + 60_000) == "sent 60 s in the future"
    assert verdict("LEVELING", now + 10_000) is None
    assert verdict("STOP_LEVELING", now + 60_000) is None
    # Also through the model broadcast.
    assert verdict("CLEAN", None, broadcast) == "no valid send time"
    # Settings are not actions.
    message = parse_message(
        service, json.dumps({"cmd": "ATTR_SET_SERVICE", "msgId": "s"})
    )
    assert message is not None
    assert stale_action(message, now, 120, 30) is None
