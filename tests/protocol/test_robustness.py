"""Odd payloads: the parsers and the state take them without exceptions."""

import json
import math
import random
from typing import Any

import pytest

from custom_components.petlibro_mqtt.protocol import (
    Activity,
    DeviceState,
    parse_message,
    parse_reply,
    pets_from_profile,
    settings_from_command,
    stale_action,
)
from custom_components.petlibro_mqtt.protocol.messages import MAX_PAYLOAD_BYTES
from custom_components.petlibro_mqtt.protocol.visits import WeightLog, scale_samples
from tests.replay import MODEL, SERIAL, device_messages

EVENT_POST = f"dl/{MODEL}/{SERIAL}/device/event/post"


def _apply(payload: dict[str, Any] | bytes) -> DeviceState:
    raw = payload if isinstance(payload, bytes) else json.dumps(payload)
    state = DeviceState()
    message = parse_message(EVENT_POST, raw)
    if message is not None:
        state.apply(message)
    return state


@pytest.mark.parametrize(
    "payload",
    [
        # Found by fuzzing: lists and numbers where lists of objects belong.
        {"cmd": "DEVICE_WEIGHT_EVENT", "execTime": 1, "ts": 2, "content": 1.5},
        {"cmd": "AI_DETECTION_EVENTS", "ts": 1, "results": 7},
        {"cmd": "ATTR_PUSH_EVENT", "deviceExecState": "EXEC", "deviceAction": [1]},
        {"cmd": "DEVICE_EXECUTE_EVENT", "execStep": ["EXECUTE_START"]},
        {"cmd": "DEVICE_EXECUTE_EVENT", "execStep": "EXECUTE_END", "action": {}},
        {"cmd": "PET_POTTY_EVENT", "petId": [7], "startTime": {}, "duration": "x"},
        {"cmd": "ATTR_PUSH_EVENT", "weightPottyPetState": [], "ts": "now"},
    ],
)
def test_wrong_types_are_ignored(payload: dict[str, Any]) -> None:
    state = _apply(payload)
    assert state.activity in (None, *Activity)


def test_non_finite_numbers_are_no_weights() -> None:
    log = WeightLog()
    log.add_detections({"ts": 1000, "results": [{"obsWeight": math.inf}]})
    log.add_detections({"ts": 2000, "results": [{"obsWeight": math.nan}]})
    assert log.during(0, 10) is None
    payload = {
        "execTime": 1,
        "ts": 2,
        "tareValue": math.nan,
        "content": [{"weight": 5}],
    }
    assert scale_samples(payload) == []


def test_huge_or_deep_payloads_are_dropped() -> None:
    assert parse_message(EVENT_POST, b"[" * 100_000 + b"]" * 100_000) is None
    big = json.dumps({"cmd": "X", "pad": "x" * MAX_PAYLOAD_BYTES})
    assert parse_message(EVENT_POST, big) is None
    assert parse_message(EVENT_POST, b"\xff\xfe") is None
    assert parse_message(EVENT_POST, b"[1, 2]") is None


_WEIRD: list[Any] = [
    None,
    True,
    0,
    -1,
    2**70,
    1.5,
    math.nan,
    math.inf,
    "",
    "x",
    [],
    {},
    [1, "a"],
]


def _mutate(value: Any, rng: random.Random) -> Any:
    if isinstance(value, dict):
        return {
            key: rng.choice(_WEIRD) if rng.random() < 0.3 else _mutate(item, rng)
            for key, item in value.items()
        }
    if isinstance(value, list):
        if rng.random() < 0.3:
            return rng.choice(_WEIRD)
        return [_mutate(item, rng) for item in value]
    return value


def test_mutated_real_payloads_do_not_raise() -> None:
    """Real messages with fields replaced by odd values (seeded, repeatable)."""
    rng = random.Random(20261216)
    real = [(topic, json.loads(payload)) for _, topic, payload in device_messages()]
    for _ in range(1500):
        topic, payload = rng.choice(real)
        message = parse_message(topic, json.dumps(_mutate(payload, rng)))
        if message is None:
            continue
        state = DeviceState()
        state.apply(message)
        pets_from_profile(message)
        parse_reply(message)
        settings_from_command(message)
        stale_action(message, 1, 120, 30)
        state.activity  # noqa: B018 - reading it must not raise
        DeviceState.from_dict(json.loads(json.dumps(state.as_dict(), default=str)))
