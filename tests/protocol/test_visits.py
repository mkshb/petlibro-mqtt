"""Visits per pet from PET_POTTY_EVENT."""

import json

from custom_components.petlibro_mqtt.protocol import DeviceState, parse_message
from custom_components.petlibro_mqtt.protocol.visits import (
    DEFECATION,
    URINATION,
    PetVisits,
    UnassignedVisits,
    VisitRecord,
    WeightLog,
    kind_of,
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


def test_too_light_for_a_cat_is_no_weight() -> None:
    log = WeightLog()
    log.add_detections({"ts": START + 1000, "results": [{"obsWeight": 258.0}]})
    assert log.during(START, 12) is None
    # The whole cat counts, without the values of climbing in.
    log.add_detections({"ts": START + 5000, "results": [{"obsWeight": 1808.0}]})
    assert log.during(START, 12) == 1808.0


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
    assert state.visits[7] == PetVisits(
        last_start=START,
        last_duration=11,
        last_weight=552.3,
        day="D1",
        count=1,
        recent=[START],
    )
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


def test_kind_of() -> None:
    assert kind_of("urination") == URINATION
    assert kind_of("soft_stool") == DEFECATION
    assert kind_of("watery_poop") == DEFECATION
    assert kind_of("bloody_pee") == URINATION
    assert kind_of("cat") is None


def test_findings_and_waste_of_a_visit() -> None:
    """Urine during the visit, soft stool in the same ms as the event."""
    state = DeviceState()
    state.wall_clock = lambda: START / 1000
    state.day_of = lambda ms: "D1"

    def series(first: int, values: list[int], tare: float, msg_id: str) -> None:
        state.apply(
            _message(
                {
                    "cmd": "DEVICE_WEIGHT_EVENT",
                    "execTime": first,
                    "ts": first + 18_000,
                    "tareValue": tare,
                    "content": [{"weight": v} for v in values],
                },
                msg_id,
            )
        )

    def detection(ts: int, kinds: list[str], msg_id: str) -> None:
        state.apply(
            _message(
                {
                    "cmd": "AI_DETECTION_EVENTS",
                    "ts": ts,
                    "results": [{"type": k, "obsWeight": 0} for k in kinds],
                },
                msg_id,
            )
        )

    series(START - 40_000, [45] * 15, 45.3, "w0")  # empty before
    series(START - 20_000, [45] * 14 + [4545], 45.3, "w1")
    detection(START + 5000, ["cat", "urination"], "a1")
    potty = {"cmd": "PET_POTTY_EVENT", "startTime": START, "duration": 20, "petId": 7}
    state.apply(_message(potty, "p"))
    visits = state.visits[7]
    assert visits.last_findings == ["urination"]
    assert (visits.urinations, visits.defecations) == (1, 0)
    assert visits.last_waste is None  # no series after the visit yet
    # Late: a finding in the same ms as the event, then the empty drum with
    # 32 g more tare.
    detection(START + 20_000, ["cat", "soft_stool"], "a2")
    assert visits.last_findings == ["urination", "soft_stool"]
    assert (visits.urinations, visits.defecations) == (1, 1)
    series(START + 21_000, [77] * 15, 77.3, "w2")
    assert visits.last_waste == 32.0
    assert state.visits_today(7, "urinations") == 1
    assert state.visits_today(7, "defecations") == 1
    # A second visit the same day, nothing found.
    state.apply(_message({**potty, "startTime": START + 600_000}, "p2"))
    assert visits.count == 2 and visits.last_findings == []
    assert (visits.urinations, visits.defecations) == (1, 1)
    restored = DeviceState.from_dict(json.loads(json.dumps(state.as_dict())))
    assert restored.visits == state.visits


def test_waste_outside_the_plausible_range_is_unknown() -> None:
    """A toy that lay still was tared in: the tare jumped by 2.6 kg."""
    log = WeightLog()

    def series(first: int, tare: float) -> None:
        log.add_scale(
            {
                "execTime": first,
                "ts": first + 18_000,
                "tareValue": tare,
                "content": [{"weight": round(tare)}] * 15,
            }
        )

    series(START - 40_000, 47.2)
    series(START + 30_000, 2607.7)
    assert log.waste(START, START + 8000) is None
    # Taken out again: the tare drops by as much.
    series(START + 100_000, 62.0)
    assert log.waste(START + 60_000, START + 70_000) is None
    # A few grams of noise below zero stay as they are.
    series(START + 200_000, 55.0)
    assert log.waste(START + 150_000, START + 160_000) == -7.0


def _presence(state: DeviceState, present: bool, ts: int, msg_id: str) -> None:
    state.apply(
        _message(
            {"cmd": "ATTR_PUSH_EVENT", "weightPottyPetState": present, "ts": ts},
            msg_id,
        )
    )


def _potty(state: DeviceState, start: int, duration: int, msg_id: str) -> None:
    state.apply(
        _message(
            {
                "cmd": "PET_POTTY_EVENT",
                "startTime": start,
                "duration": duration,
                "petId": 7,
                "ts": start + duration * 1000,
            },
            msg_id,
        )
    )


def _idle_state() -> DeviceState:
    state = DeviceState(attributes={"deviceExecState": "NORMAL"})
    state.day_of = lambda ms: "D1" if ms < START + 3_600_000 else "D2"
    state.wall_clock = lambda: START / 1000
    return state


def test_visit_without_potty_event_is_unassigned() -> None:
    # 2026-12-16: 9 s on the scale, the camera matched the cat, the device
    # sent no PET_POTTY_EVENT (the app shows "Pet activity").
    state = _idle_state()
    _presence(state, True, START, "p1")
    _presence(state, False, START + 9000, "p2")
    assert state.unassigned == UnassignedVisits(
        last_start=START, last_duration=9, day="D1", count=1
    )
    assert state.unassigned_today() == 1
    assert state.visits == {}
    # Restored after a restart.
    restored = DeviceState.from_dict(state.as_dict())
    assert restored.unassigned == state.unassigned
    # Another day: 0 until the next one.
    state.wall_clock = lambda: (START + 7_200_000) / 1000
    assert state.unassigned_today() == 0


def test_visit_with_potty_event_is_not_unassigned() -> None:
    state = _idle_state()
    _presence(state, True, START, "p1")
    # The event comes up to 8 s before the scale reports the cat gone.
    _potty(state, START + 1000, 11, "e1")
    _presence(state, False, START + 31_000, "p2")
    assert state.unassigned.count == 0
    assert state.visits_today(7) == 1


def test_late_potty_event_takes_an_unassigned_visit_back() -> None:
    state = _idle_state()
    _presence(state, True, START - 60_000, "p0")
    _presence(state, False, START - 50_000, "p1")
    assert state.unassigned.count == 1
    _presence(state, True, START, "p2")
    _presence(state, False, START + 25_000, "p3")
    assert state.unassigned.count == 2
    _potty(state, START + 500, 24, "e1")
    assert state.unassigned == UnassignedVisits(
        last_start=START - 60_000, last_duration=10, day="D1", count=1
    )
    assert state.visits_today(7) == 1


def test_short_presence_or_working_device_is_no_visit() -> None:
    state = _idle_state()
    # A paw for 3 s.
    _presence(state, True, START, "p1")
    _presence(state, False, START + 3000, "p2")
    # The drum on its way home after a clean.
    state.attributes["deviceExecState"] = "ENDING"
    _presence(state, True, START + 10_000, "p3")
    state.attributes["deviceExecState"] = "NORMAL"
    _presence(state, False, START + 20_000, "p4")
    # Off without on (after a restart): nothing to measure.
    _presence(state, False, START + 30_000, "p5")
    assert state.unassigned.count == 0


def test_late_visit_counted_once_and_not_the_last() -> None:
    """A visit queued while disconnected comes after a newer one."""
    state = DeviceState()
    state.day_of = lambda ms: "D1"
    state.wall_clock = lambda: START / 1000

    def visit(start: int, msg_id: str) -> None:
        state.apply(
            _message(
                {
                    "cmd": "PET_POTTY_EVENT",
                    "startTime": start,
                    "duration": 20,
                    "petId": 7,
                },
                msg_id,
            )
        )

    visit(START + 60_000, "newer")
    visit(START, "older")
    assert state.visits_today(7) == 2
    assert state.visits[7].last_start == START + 60_000
    # Both again (redelivery): no more counts.
    visit(START, "older-again")
    visit(START + 60_000, "newer-again")
    assert state.visits_today(7) == 2
    # Saved and restored: still counted once.
    restored = DeviceState.from_dict(state.as_dict())
    restored.day_of, restored.wall_clock = state.day_of, state.wall_clock
    restored.apply(
        _message(
            {"cmd": "PET_POTTY_EVENT", "startTime": START, "duration": 20, "petId": 7},
            "after-restart",
        )
    )
    assert restored.visits_today(7) == 2


def test_visits_saved_before_recent_existed() -> None:
    old = {"last_start": START, "count": 3, "day": "D1"}
    visits = PetVisits.from_dict(old)
    assert visits is not None
    assert visits.counted(START)
    assert not visits.counted(START + 1)


def test_user_gives_an_unassigned_visit_to_a_pet() -> None:
    state = _idle_state()
    _presence(state, True, START, "p1")
    _presence(state, False, START + 9000, "p2")
    window = (START - 5000, START + 20_000)
    visit = VisitRecord(START, 9, 1700.0, ["urination"], 12.0)
    state.assign_visit(7, *window, visit)
    assert state.unassigned_today() == 0
    assert state.unassigned.last_start is None
    assert state.visits_today(7) == state.visits_today(7, "urinations") == 1
    assert state.visits[7].last_weight == 1700.0
    # Saying it twice changes nothing.
    state.assign_visit(7, *window, visit)
    assert state.visits_today(7) == 1
    # It was the other cat after all; also after a restart.
    state = _restored(state)
    state.assign_visit(8, *window, visit)
    assert state.visits_today(7) == state.visits_today(7, "urinations") == 0
    assert state.visits[7].last_start is None
    assert state.visits_today(8) == state.visits_today(8, "urinations") == 1
    # Nobody: unassigned again.
    state.assign_visit(None, *window, visit)
    assert state.visits_today(8) == 0
    assert state.unassigned_today() == 1


def test_user_corrects_the_devices_verdict() -> None:
    state = _idle_state()
    _potty(state, START - 600_000, 20, "e0")
    _potty(state, START, 30, "e1")
    assert state.visits_today(7) == 2
    window = (START - 5000, START + 40_000)
    state.assign_visit(8, *window, VisitRecord(START + 400, 28))
    # The visit the device counted moves, the one before is the last again.
    assert state.visits_today(7) == 1
    assert state.visits[7].last_start == START - 600_000
    assert state.visits_today(8) == 1
    assert state.visits[8].last_start == START
    assert state.visits[8].last_duration == 30
    # The device says it again, even as another time of the same visit.
    _potty(state, START, 30, "e2")
    _potty(state, START + 300, 30, "e3")
    state = _restored(state)
    _potty(state, START + 600, 30, "e4")
    assert state.visits_today(7) == state.visits_today(8) == 1


def test_assigning_an_old_visit_keeps_today() -> None:
    state = _idle_state()
    _potty(state, START + 3_600_000, 20, "e1")
    state.wall_clock = lambda: (START + 3_600_000) / 1000
    state.assign_visit(7, START - 5000, START + 9000, VisitRecord(START, 9))
    assert state.visits_today(7) == 1
    assert state.visits[7].last_start == START + 3_600_000


def test_late_data_follows_the_assigned_visit() -> None:
    state = _idle_state()
    _potty(state, START, 20, "e1")
    state.assign_visit(8, START - 5000, START + 30_000, None)
    state.apply(
        _message(
            {
                "cmd": "AI_DETECTION_EVENTS",
                "ts": START + 21_000,
                "results": [{"type": "urination"}],
            },
            "a1",
        )
    )
    assert state.visits[8].last_findings == ["urination"]
    assert state.visits_today(8, "urinations") == 1
    assert state.visits_today(7, "urinations") == 0


def test_visits_saved_before_records_can_move() -> None:
    state = _idle_state()
    _potty(state, START, 20, "e1")
    data = json.loads(json.dumps(state.as_dict()))
    del data["visits"]["7"]["records"], data["unassigned"]["recent"], data["assigned"]
    restored = DeviceState.from_dict(data)
    restored.day_of, restored.wall_clock = state.day_of, state.wall_clock
    restored.assign_visit(8, START - 5000, START + 30_000, None)
    assert restored.visits_today(7) == 0
    assert restored.visits_today(8) == 1


def _restored(state: DeviceState) -> DeviceState:
    restored = DeviceState.from_dict(json.loads(json.dumps(state.as_dict())))
    restored.day_of, restored.wall_clock = state.day_of, state.wall_clock
    return restored
