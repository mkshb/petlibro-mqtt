"""Visits per pet from PET_POTTY_EVENT."""

import json

from custom_components.petlibro_mqtt.protocol import DeviceState, parse_message
from custom_components.petlibro_mqtt.protocol.visits import (
    PetVisits,
    WeightLog,
    potty_event,
)
from tests.replay import MODEL, SERIAL

EVENT_POST = f"dl/{MODEL}/{SERIAL}/device/event/post"
# 2026-12-15 20:59:52 UTC
START = 1797368392767


def _message(payload: dict, msg_id: str = "m"):
    return parse_message(EVENT_POST, json.dumps({**payload, "msgId": msg_id}))


def test_potty_event_fields() -> None:
    assert potty_event({"petId": 7, "startTime": START, "duration": 11}) == (
        7,
        START,
        11,
    )
    assert potty_event({"petId": 7, "startTime": START}) == (7, START, 0)
    assert potty_event({"petId": 0, "startTime": START, "duration": 3}) is None
    assert potty_event({"petId": True, "startTime": START}) is None
    assert potty_event({"petId": 7, "startTime": "x"}) is None


def test_weight_during_visit() -> None:
    log = WeightLog()
    log.add_detections({"ts": START - 1000, "results": [{"obsWeight": 5.99}]})
    log.add_detections({"ts": START + 1000, "results": [{"obsWeight": 2548.4}]})
    log.add_detections({"ts": START + 9000, "results": [{"obsWeight": 2549.0}]})
    log.add_detections({"ts": START + 15000, "results": [{"obsWeight": 2700.0}]})
    log.add_detections({"ts": START + 60000, "results": [{"obsWeight": 9999.0}]})
    log.add_detections({"results": [{"obsWeight": 3000.0}]})  # no time stamp
    # 11 s visit + 5 s slack: the first three heavy ones count.
    assert log.during(START, 11) == 2549.0
    assert log.during(START + 100_000, 11) is None


def test_state_counts_visits_per_local_day() -> None:
    state = DeviceState()
    state.day_of = lambda ms: "D1" if ms < START + 3_600_000 else "D2"
    state.wall_clock = lambda: START / 1000
    state.apply(
        _message(
            {
                "cmd": "AI_DETECTION_EVENTS",
                "ts": START + 2000,
                "results": [{"obsWeight": 552.3}],
            },
            "a",
        )
    )
    assert state.apply(
        _message(
            {"cmd": "PET_POTTY_EVENT", "startTime": START, "duration": 11, "petId": 7},
            "b",
        )
    )
    assert state.visits[7] == PetVisits(START, 11, 552.3, "D1", 1)
    assert state.visits_today(7) == 1
    # Resent: not counted again.
    assert not state.apply(
        _message(
            {"cmd": "PET_POTTY_EVENT", "startTime": START, "duration": 11, "petId": 7},
            "c",
        )
    )
    # Next day.
    state.apply(
        _message(
            {
                "cmd": "PET_POTTY_EVENT",
                "startTime": START + 7_200_000,
                "duration": 30,
                "petId": 7,
            },
            "d",
        )
    )
    assert state.visits[7].count == 1 and state.visits[7].day == "D2"
    assert state.visits[7].last_weight is None
    # Today is still D1 by the wall clock: no visit "today".
    assert state.visits_today(7) == 0
    assert state.visits_today(8) == 0

    restored = DeviceState.from_dict(json.loads(json.dumps(state.as_dict())))
    assert restored.visits == state.visits
    broken = DeviceState.from_dict({"visits": {"x": {}, "9": "nope", "7": {}}})
    assert list(broken.visits) == [7]


def test_weight_from_the_scale_also_when_late() -> None:
    """The AI reported 0; the scale's last series came after the event."""
    state = DeviceState()
    state.wall_clock = lambda: START / 1000

    def series(first: int, values: list[int], msg_id: str) -> None:
        state.apply(
            _message(
                {
                    "cmd": "DEVICE_WEIGHT_EVENT",
                    "execTime": first,
                    "ts": first + 18_000,
                    "tareValue": 45.9,
                    "content": [{"weight": v} for v in values],
                },
                msg_id,
            )
        )

    state.apply(
        _message(
            {
                "cmd": "AI_DETECTION_EVENTS",
                "ts": START + 7000,
                "results": [{"obsWeight": 0}],
            },
            "a",
        )
    )
    # The cat steps in at the end of this series.
    series(START - 17_000, [45] * 14 + [2592], "w1")
    state.apply(
        _message(
            {"cmd": "PET_POTTY_EVENT", "startTime": START, "duration": 23, "petId": 7},
            "p",
        )
    )
    assert state.visits[7].last_weight == 2546.1
    # Late: the rest of the visit, then the drum is empty again.
    series(START + 19_000, [2600] * 3 + [46] * 12, "w3")
    assert state.visits[7].last_weight == 2554.1
    # Much later: does not change the visit any more.
    series(START + 300_000, [3000] * 15, "w4")
    assert state.visits[7].last_weight == 2554.1
