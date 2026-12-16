"""Tests for the merged device state, replayed from the capture."""

import json
from typing import Any

from custom_components.petlibro_mqtt.protocol import (
    Activity,
    DeviceState,
    Message,
    parse_message,
    settings_payload,
)
from tests.replay import (
    FIXTURE_CLEANS,
    FIXTURE_COMMANDS,
    MODEL,
    SERIAL,
    device_messages,
    load_capture,
)


def _msg(channel: str, payload: dict[str, Any], direction: str = "post") -> Message:
    msg = parse_message(
        f"dl/{MODEL}/{SERIAL}/device/{channel}/{direction}", json.dumps(payload)
    )
    assert msg is not None
    return msg


def _replay() -> DeviceState:
    state = DeviceState()
    for _, topic, payload in device_messages():
        msg = parse_message(topic, payload)
        assert msg is not None
        state.apply(msg)
    return state


def test_replay_final_state() -> None:
    state = _replay()
    assert state.has_snapshot
    assert state.activity is Activity.IDLE
    assert "deviceAction" not in state.attributes
    assert state.firmware == "1.0.21"
    assert state.hardware == "0.9"
    assert state.rssi is not None and state.rssi < 0
    assert state.low_litter is True
    assert state.attributes["doorState"] == "CLOSE"
    assert state.attributes["rubbishInplaceState"] is True
    assert state.attributes["volume"] == 39
    # Keys that only arrive incrementally survive later full snapshots.
    assert state.attributes["devicePausedWorking"] is False
    assert state.attributes["deodorizationStateOn"] is False
    # The capture ends with an EMPTY; the last CLEAN finished before it.
    assert state.last_action == "EMPTY"
    assert state.last_clean is not None
    assert state.last_action_end is not None
    assert state.last_clean < state.last_action_end


def test_replay_activity_sequence() -> None:
    """Every operation in the capture starts and ends."""
    state = DeviceState()
    sequence: list[Activity | None] = []
    for _, topic, payload in device_messages():
        msg = parse_message(topic, payload)
        assert msg is not None
        state.apply(msg)
        if not sequence or sequence[-1] != state.activity:
            sequence.append(state.activity)
    assert sequence == [
        None,
        Activity.CLEANING,  # snapshot taken during a clean
        Activity.IDLE,
        Activity.CLEANING,
        Activity.IDLE,
        Activity.LEVELING,
        Activity.IDLE,
        Activity.EMPTYING,
        Activity.IDLE,
    ]


def test_replay_cleans_with_device_pauses() -> None:
    """Second capture: two cleans, each paused for ~0.1 s by the device.

    The first clean was already running when the capture started.
    """
    state = DeviceState()
    sequence: list[Activity | None] = []
    for _, topic, payload in device_messages(FIXTURE_CLEANS):
        msg = parse_message(topic, payload)
        assert msg is not None
        state.apply(msg)
        if not sequence or sequence[-1] != state.activity:
            sequence.append(state.activity)
    assert sequence == [
        None,
        Activity.CLEANING,  # first snapshot, clean in progress
        Activity.IDLE,
        Activity.CLEANING,
        Activity.PAUSED,  # EXECUTE_SUSPEND errorCode 8192 right after start
        Activity.CLEANING,
        Activity.PAUSED,  # EXECUTE_SUSPEND errorCode 256, drum rotor locked
        Activity.CLEANING,
        Activity.IDLE,
    ]
    assert state.last_action == "CLEAN"
    assert state.last_clean is not None


def test_cloud_messages_are_ignored() -> None:
    """Pushes the bridge echoes from the cloud side do not change state."""
    state = DeviceState()
    changed = [
        state.apply(msg)
        for _, topic, payload in load_capture()
        if (msg := parse_message(topic, payload)) is not None and topic.endswith("/sub")
    ]
    assert not any(changed)
    assert state.attributes == {}


def test_partial_push_merges() -> None:
    state = DeviceState()
    assert state.apply(_msg("event", {"cmd": "ATTR_PUSH_EVENT", "doorState": "OPEN"}))
    assert state.apply(_msg("event", {"cmd": "ATTR_PUSH_EVENT", "volume": 10}))
    assert state.attributes == {"doorState": "OPEN", "volume": 10}
    assert not state.has_snapshot


def test_unchanged_push_reports_no_change() -> None:
    state = DeviceState()
    push = {"cmd": "ATTR_PUSH_EVENT", "doorState": "OPEN", "msgId": "1", "ts": 1}
    assert state.apply(_msg("event", push))
    assert not state.apply(_msg("event", push | {"msgId": "2", "ts": 2}))


def test_full_push_drops_missing_snapshot_keys() -> None:
    base = {f"field{i}": i for i in range(60)}
    state = DeviceState()
    state.apply(
        _msg(
            "event",
            {
                "cmd": "ATTR_PUSH_EVENT",
                "deviceExecState": "EXEC",
                "deviceAction": "CLEAN",
            }
            | base,
        )
    )
    state.apply(_msg("event", {"cmd": "ATTR_PUSH_EVENT", "devicePausedWorking": False}))
    state.apply(
        _msg("event", {"cmd": "ATTR_PUSH_EVENT", "deviceExecState": "NORMAL"} | base)
    )
    assert "deviceAction" not in state.attributes
    assert state.attributes["devicePausedWorking"] is False
    assert state.activity is Activity.IDLE


def test_execute_suspend_resume_end() -> None:
    state = DeviceState()
    event = {"cmd": "DEVICE_EXECUTE_EVENT", "action": "CLEAN", "deviceAction": "CLEAN"}
    state.apply(_msg("event", event | {"execStep": "EXECUTE_START", "execTime": 1}))
    assert state.activity is Activity.CLEANING
    state.apply(_msg("event", event | {"execStep": "EXECUTE_SUSPEND", "execTime": 2}))
    assert state.activity is Activity.PAUSED
    state.apply(_msg("event", event | {"execStep": "EXECUTE_RESUME", "execTime": 3}))
    assert state.activity is Activity.CLEANING
    state.apply(_msg("event", event | {"execStep": "EXECUTE_END", "execTime": 4}))
    assert state.activity is Activity.IDLE
    assert state.last_clean == 4
    assert state.last_action == "CLEAN"


def test_clean_up_point_zero_ends_operation() -> None:
    state = DeviceState()
    state.apply(
        _msg(
            "event",
            {
                "cmd": "DEVICE_EXECUTE_EVENT",
                "execStep": "EXECUTE_START",
                "action": "EMPTY",
                "deviceAction": "EMPTY",
            },
        )
    )
    assert state.activity is Activity.EMPTYING
    state.apply(_msg("event", {"cmd": "ATTR_PUSH_EVENT", "cleanUpPoint": 0, "ts": 9}))
    assert state.activity is Activity.IDLE
    assert state.last_action == "EMPTY"
    assert state.last_action_end == 9
    assert state.last_clean is None


def test_clean_up_point_zero_when_idle_is_plain_update() -> None:
    state = DeviceState()
    state.apply(_msg("event", {"cmd": "ATTR_PUSH_EVENT", "cleanUpPoint": 0, "ts": 9}))
    assert state.activity is None
    assert state.last_action_end is None


def test_unknown_action_is_working() -> None:
    state = DeviceState()
    state.apply(
        _msg(
            "event",
            {"cmd": "DEVICE_EXECUTE_EVENT", "execStep": "EXECUTE_START", "action": "X"},
        )
    )
    assert state.activity is Activity.WORKING


def test_heartbeat_and_low_litter() -> None:
    state = DeviceState()
    assert state.apply(_msg("heart", {"cmd": "HEARTBEAT", "rssi": -60}))
    assert state.rssi == -60
    assert state.apply(_msg("event", {"cmd": "LOW_LITTER_STATE", "currentState": True}))
    assert state.low_litter is True
    assert state.apply(
        _msg("event", {"cmd": "AI_DETECTION_EVENTS", "lowLitterStatus": False})
    )
    assert state.low_litter is False


def test_storage_round_trip() -> None:
    state = _replay()
    data = json.loads(json.dumps(state.as_dict()))
    restored = DeviceState.from_dict(data)
    assert restored.attributes == state.attributes
    assert restored.full_keys == state.full_keys
    assert restored.firmware == state.firmware
    assert restored.last_clean == state.last_clean
    assert restored.activity is state.activity
    # RSSI is live data and is not restored.
    assert restored.rssi is None


def test_from_dict_tolerates_garbage() -> None:
    restored = DeviceState.from_dict({"attributes": [1], "full_keys": "x"})
    assert restored.attributes == {}
    assert restored.full_keys == set()


def _paused_state(now: list[float]) -> DeviceState:
    state = DeviceState(clock=lambda: now[0])
    event = {"cmd": "DEVICE_EXECUTE_EVENT", "action": "CLEAN", "deviceAction": "CLEAN"}
    state.apply(_msg("event", event | {"execStep": "EXECUTE_START"}))
    state.apply(
        _msg("event", event | {"execStep": "EXECUTE_SUSPEND", "errorCode": 8192})
    )
    return state


def test_short_pause_is_hidden() -> None:
    now = [100.0]
    state = _paused_state(now)
    assert state.activity is Activity.PAUSED
    assert state.stable_activity() is Activity.CLEANING
    assert state.grace_remaining() == 2.0
    now[0] = 100.15
    state.apply(
        _msg(
            "event",
            {
                "cmd": "DEVICE_EXECUTE_EVENT",
                "execStep": "EXECUTE_RESUME",
                "deviceAction": "CLEAN",
            },
        )
    )
    assert state.stable_activity() is Activity.CLEANING
    assert state.grace_remaining() is None


def test_long_pause_is_shown() -> None:
    now = [100.0]
    state = _paused_state(now)
    now[0] = 101.9
    assert state.stable_activity() is Activity.CLEANING
    now[0] = 102.0
    assert state.stable_activity() is Activity.PAUSED
    assert state.grace_remaining() is None
    # Further messages during the pause do not restart the grace period.
    state.apply(_msg("event", {"cmd": "ATTR_PUSH_EVENT", "doorState": "OPEN"}))
    assert state.stable_activity() is Activity.PAUSED


def test_restored_pause_is_shown_at_once() -> None:
    now = [100.0]
    state = _paused_state(now)
    restored = DeviceState.from_dict(json.loads(json.dumps(state.as_dict())))
    assert restored.activity is Activity.PAUSED
    assert restored.stable_activity() is Activity.PAUSED
    restored.apply(_msg("event", {"cmd": "ATTR_PUSH_EVENT", "doorState": "OPEN"}))
    assert restored.stable_activity() is Activity.PAUSED


def _replay_stable(
    *, note_own_stops: bool
) -> tuple[DeviceState, list[Activity | None]]:
    """Replay the command capture with the capture's own clock."""
    now = [0.0]
    state = DeviceState(clock=lambda: now[0])
    sequence: list[Activity | None] = []
    for ts, topic, payload in load_capture(FIXTURE_COMMANDS):
        now[0] = ts
        msg = parse_message(topic, payload)
        if msg is None:
            continue
        action = msg.payload.get("action", "")
        if note_own_stops and topic.endswith("/sub") and action.startswith("STOP_"):
            state.note_stop_requested()
        state.apply(msg)
        activity = state.stable_activity()
        if not sequence or sequence[-1] != activity:
            sequence.append(activity)
    return state, sequence


def test_replay_commands_cancelled_from_ha() -> None:
    """CLEAN and LEVELING from HA, each cancelled; the drum then returns."""
    state, sequence = _replay_stable(note_own_stops=True)
    assert sequence == [
        None,
        Activity.IDLE,
        Activity.CLEANING,
        Activity.STOPPING,  # gap after STOP_CLEAN, then the return phase
        Activity.IDLE,
        Activity.LEVELING,
        Activity.STOPPING,
        Activity.IDLE,
    ]
    assert state.last_clean is None  # the clean was cancelled
    assert state.last_action == "STOP_LEVELING"


def test_replay_commands_cancelled_from_app() -> None:
    """Without knowing about the stop, a short idle blip shows before STOPPING."""
    state, sequence = _replay_stable(note_own_stops=False)
    assert sequence == [
        None,
        Activity.IDLE,
        Activity.CLEANING,
        Activity.IDLE,  # cleanUpPoint 0, 25 ms before EXECUTE_END STOP_CLEAN
        Activity.STOPPING,
        Activity.IDLE,
        Activity.LEVELING,
        Activity.IDLE,  # 127 ms before EXECUTE_END STOP_LEVELING
        Activity.STOPPING,
        Activity.IDLE,
    ]
    assert state.last_clean is None


def test_settings_payload() -> None:
    assert settings_payload("volume", 10) == {"volume": 10}
    assert settings_payload("petAlgo.reidThreshold", 0.55) == {
        "petAlgo": {"reidThreshold": 0.55}
    }


def test_get_field_and_apply_settings() -> None:
    state = DeviceState(
        attributes={
            "volume": 39,
            "petAlgo": {"detThreshold": 0.4, "reidThreshold": 0.75},
        }
    )
    assert state.get_field("petAlgo.reidThreshold") == 0.75
    assert state.get_field("petAlgo.missing") is None
    assert state.get_field("volume.x") is None
    state.apply_settings({"volume": 50, "petAlgo": {"reidThreshold": 0.55}})
    assert state.attributes == {
        "volume": 50,
        "petAlgo": {"detThreshold": 0.4, "reidThreshold": 0.55},
    }


def test_camera_uid_from_start_event() -> None:
    state = DeviceState()
    state.apply(
        _msg("event", {"cmd": "DEVICE_START_EVENT", "uuid": "ABCDEFGHJKLMNPRSTUVW"})
    )
    assert state.camera_uid == "ABCDEFGHJKLMNPRSTUVW"
    assert DeviceState.from_dict(state.as_dict()).camera_uid == "ABCDEFGHJKLMNPRSTUVW"
    # Anything that is not a 20-character UID is ignored.
    for bad in ("short", "ABCDEFGHJKLMNPRSTUV!", 12345):
        state.apply(_msg("event", {"cmd": "DEVICE_START_EVENT", "uuid": bad}))
    assert state.camera_uid == "ABCDEFGHJKLMNPRSTUVW"


def test_start_blocker() -> None:
    state = DeviceState(attributes={"deviceExecState": "NORMAL"})
    assert state.start_blocker("CLEAN") is None
    # Unknown presence does not block (it comes only as a change).
    state.attributes["weightPottyPetState"] = True
    assert state.start_blocker("LEVELING") == "cat_inside"
    state.attributes["weightPottyPetState"] = False
    state.attributes["rubbishInplaceState"] = False
    assert state.start_blocker("CLEAN") == "waste_bin_missing"
    assert state.start_blocker("EMPTY") == "waste_bin_missing"
    assert state.start_blocker("LEVELING") is None
    state.attributes["rubbishInplaceState"] = True
    state.attributes.update(deviceExecState="EXEC", deviceAction="CLEAN")
    assert state.start_blocker("EMPTY") == "operation_running"
    assert DeviceState().start_blocker("CLEAN") == "state_unknown"


def _full(sent: int, **fields: Any) -> dict[str, Any]:
    """A full ATTR_PUSH_EVENT (enough fields to count as a snapshot)."""
    snapshot = {f"field{i}": i for i in range(60)}
    snapshot.update(cmd="ATTR_PUSH_EVENT", ts=sent, deviceExecState="NORMAL")
    snapshot.update(fields)
    return snapshot


def test_late_snapshot_does_not_turn_back_newer_values() -> None:
    """2026-12-14: after a reconnect queued snapshots came after newer ones."""
    state = DeviceState()
    state.apply(_msg("event", _full(1_000, enableSound=True, onlyOld=1)))
    state.apply(
        _msg("event", {"cmd": "ATTR_PUSH_EVENT", "ts": 2_000, "enableSound": False})
    )
    # Queued while disconnected, sent after the newer push.
    state.apply(_msg("event", _full(1_500, enableSound=True, lateField=7)))
    assert state.attributes["enableSound"] is False
    # Fields the late snapshot has newer values for are taken.
    assert state.attributes["lateField"] == 7
    # A late snapshot does not remove fields either.
    assert state.attributes["onlyOld"] == 1


def test_late_execute_event_does_not_restart_an_operation() -> None:
    state = DeviceState(attributes={"deviceExecState": "NORMAL"})
    start = {
        "cmd": "DEVICE_EXECUTE_EVENT",
        "execStep": "EXECUTE_START",
        "action": "CLEAN",
    }
    end = {"cmd": "DEVICE_EXECUTE_EVENT", "execStep": "EXECUTE_END", "action": "CLEAN"}
    state.apply(_msg("event", {**start, "ts": 1_000}))
    state.apply(_msg("event", {**end, "ts": 2_000, "execTime": 2_000}))
    assert state.activity is Activity.IDLE
    state.apply(_msg("event", {**start, "ts": 1_000, "msgId": "again"}))
    assert state.activity is Activity.IDLE


def test_boot_and_clock_correction_start_the_times_over() -> None:
    state = DeviceState()
    push = {"cmd": "ATTR_PUSH_EVENT"}
    state.apply(_msg("event", {**push, "ts": 5_000_000_000_000, "volume": 1}))
    # Older, but from a new boot.
    state.apply(_msg("event", {"cmd": "DEVICE_START_EVENT", "ts": 4_000_000_000_000}))
    state.apply(_msg("event", {**push, "ts": 4_000_000_000_001, "volume": 2}))
    assert state.attributes["volume"] == 2
    # More than a day back without a boot: a corrected clock, taken.
    state.apply(_msg("event", {**push, "ts": 3_000_000_000_000, "volume": 3}))
    assert state.attributes["volume"] == 3
    # Without a time stamp: taken.
    state.apply(_msg("event", {**push, "volume": 4}))
    assert state.attributes["volume"] == 4


def test_stop_request_belongs_to_the_running_operation() -> None:
    state = DeviceState(attributes={"deviceExecState": "NORMAL"})
    start = {"cmd": "DEVICE_EXECUTE_EVENT", "execStep": "EXECUTE_START"}
    end = {"cmd": "DEVICE_EXECUTE_EVENT", "execStep": "EXECUTE_END"}
    state.apply(_msg("event", {**start, "action": "LEVELING", "msgId": "1"}))
    state.note_stop_requested()
    # The leveling ends on its own (the stop came too late), then a clean
    # starts: the old stop request is not meant for it.
    state.apply(_msg("event", {**end, "action": "LEVELING", "msgId": "2"}))
    state.note_stop_requested()  # a stop that then failed, left behind
    state.apply(_msg("event", {**start, "action": "CLEAN", "msgId": "3"}))
    state.apply(
        _msg("event", {**end, "action": "CLEAN", "execTime": 1_000, "msgId": "4"})
    )
    assert state.last_clean == 1_000
