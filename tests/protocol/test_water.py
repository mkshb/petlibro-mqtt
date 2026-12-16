"""Scale and radar of a fountain (WATER_CAP_EVENT)."""

from datetime import UTC, datetime
import json
from typing import Any

from custom_components.petlibro_mqtt.protocol import (
    DeviceState,
    WaterScale,
    parse_message,
)
from tests.replay import (
    FIXTURE_FOUNTAIN,
    FIXTURE_FOUNTAIN_UPDATE,
    FOUNTAIN_MODEL,
    FOUNTAIN_SERIAL,
    device_messages,
)


def _replay(*fixtures: Any) -> DeviceState:
    state = DeviceState()
    for fixture in fixtures:
        for _, topic, payload in device_messages(fixture):
            msg = parse_message(topic, payload)
            assert msg is not None
            state.apply(msg)
    return state


def _hms(ms: int | None) -> str:
    assert ms is not None
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%H:%M:%S")


def _sample(ts: int, weight: int, radar: bool = False) -> dict[str, Any]:
    return {"weightPercent": 60, "weight": weight, "radarDetected": radar, "ts": ts}


def test_capture_on_firmware_0_3_29() -> None:
    state = _replay(FIXTURE_FOUNTAIN)
    assert state.firmware == "0.3.29"
    assert state.hardware == "1.0.0"
    # Last batch: 39 g taken out with a cup while on battery.
    assert state.water.weight == 1790
    assert state.water.percent == 60
    assert state.water.container_removed is False
    # The hand in front of the radar while taking the water out (UTC).
    assert _hms(state.water.last_presence) == "18:15:25"
    attrs = state.attributes
    assert attrs["powerType"] == 2
    assert attrs["batteryState"] == "USING"
    assert attrs["electricQuantity"] == 100
    assert attrs["useWaterType"] == 2
    assert attrs["filterNextReplacementTimestamp"] == 1798326000000
    assert attrs["lightSwitch"] is True
    assert attrs["waterStopSwitch"] == 0
    assert not state.has_snapshot  # no Luma-style full snapshot


def test_update_to_0_3_62() -> None:
    state = _replay(FIXTURE_FOUNTAIN, FIXTURE_FOUNTAIN_UPDATE)
    assert state.firmware == "0.3.62"
    assert state.attributes["powerType"] == 3
    assert state.attributes["coolingEnable"] == 1
    assert state.water.container_removed is False


def test_container_lifted_is_sent_at_once() -> None:
    """Firmware 0.3.62 sends a one-sample batch when the container is lifted."""
    state = _replay(FIXTURE_FOUNTAIN_UPDATE)
    removed = [
        json.loads(payload)
        for _, _, payload in device_messages(FIXTURE_FOUNTAIN_UPDATE)
        if '"weight": 0,' in payload
    ]
    assert removed and len(removed[0]["content"]) == 1
    scale = WaterScale()
    scale.add(removed[0]["content"])
    assert scale.container_removed is True
    assert scale.percent == 10
    assert state.water.weight and state.water.weight > 1000


def test_older_samples_do_not_replace_newer_ones() -> None:
    scale = WaterScale()
    scale.add([_sample(2000, 1800)])
    scale.add([_sample(1000, 1500, radar=True)])
    assert scale.weight == 1800
    assert scale.sample_ts == 2000
    # The radar sighting still counts: it happened.
    assert scale.last_presence == 1000
    scale.add([_sample(3000, 1700), _sample(2500, 1750, radar=True)])
    assert (scale.weight, scale.last_presence) == (1700, 2500)


def test_broken_samples_are_skipped() -> None:
    scale = WaterScale()
    scale.add("nonsense")
    scale.add([None, {"ts": "x", "weight": 1}, {"ts": 5, "weight": True}])
    assert scale == WaterScale(last_presence=None)
    assert scale.container_removed is None


def test_saved_and_restored() -> None:
    state = _replay(FIXTURE_FOUNTAIN)
    restored = DeviceState.from_dict(json.loads(json.dumps(state.as_dict())))
    assert restored.water == state.water
    assert DeviceState.from_dict({"water": "broken"}).water == WaterScale()


def test_apply_reports_a_change() -> None:
    msg = parse_message(
        f"dl/{FOUNTAIN_MODEL}/{FOUNTAIN_SERIAL}/device/event/post",
        json.dumps({"cmd": "WATER_CAP_EVENT", "content": [_sample(9, 1234)]}),
    )
    assert msg is not None
    state = DeviceState()
    assert state.apply(msg) is True
    assert state.water.weight == 1234


def test_state_request_answered_with_the_state() -> None:
    """The fountain answers ATTR_GET_SERVICE on event/post with its state
    (seen on firmware 0.3.62, 2026-12-16)."""
    msg = parse_message(
        f"dl/{FOUNTAIN_MODEL}/{FOUNTAIN_SERIAL}/device/event/post",
        json.dumps(
            {
                "cmd": "ATTR_GET_SERVICE",
                "msgId": "get1",
                "code": 0,
                "ts": 1797447168000,
                "powerType": 3,
                "electricQuantity": 100,
                "batteryState": "CHARGING",
                "lightSwitch": True,
                "lightAgingType": 1,
            }
        ),
    )
    assert msg is not None
    state = DeviceState()
    assert state.apply(msg) is True
    assert state.attributes["electricQuantity"] == 100
    assert state.attributes["lightAgingType"] == 1
    assert "code" not in state.attributes
