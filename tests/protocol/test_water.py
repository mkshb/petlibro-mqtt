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
    FIXTURE_FOUNTAIN_WATER,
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


def _steady(start: int, weight: int, count: int = 6) -> list[dict[str, Any]]:
    """`count` samples a second of one weight."""
    return [_sample(start + i * 1000, weight) for i in range(count)]


DAY = "2026-12-18"


def _day(ms: int) -> str:
    return DAY


def test_water_used_counts_steady_drops() -> None:
    water = WaterScale()
    t = 1797580000000
    water.add(_steady(t, 2000), _day)
    # Scale noise of a gram or two: nothing.
    water.add([*_steady(t + 10_000, 2001), *_steady(t + 20_000, 1999)], _day)
    assert water.used_on(DAY) == 0
    # A cat drank 20 g, then 15 g.
    water.add(_steady(t + 30_000, 1980), _day)
    water.add(_steady(t + 40_000, 1965), _day)
    # Pressed on for a moment: never steady, not counted.
    water.add([_sample(t + 50_000 + i * 1000, 1900 + i * 7) for i in range(4)], _day)
    water.add(_steady(t + 60_000, 1965), _day)
    assert water.used_on(DAY) == 35
    assert water.used_on("2026-12-19") == 0


def test_refills_lifts_and_cups_are_not_counted() -> None:
    water = WaterScale()
    t = 1797580000000
    water.add(_steady(t, 1600), _day)
    # Refilled: a rise.
    water.add(_steady(t + 10_000, 2100), _day)
    # 150 g taken out with a cup at once.
    water.add(_steady(t + 20_000, 1950), _day)
    # Lifted (the scale read 1 once), emptied, put back empty.
    water.add([_sample(t + 30_000, 1)], _day)
    water.add(_steady(t + 40_000, 635), _day)
    assert water.used_on(DAY) == 0
    water.add(_steady(t + 50_000, 625), _day)
    assert water.used_on(DAY) == 10


def test_daily_totals_leave_out_the_first_day() -> None:
    water = WaterScale()
    days = iter(["2026-12-16", "2026-12-16", "2026-12-17", "2026-12-17", "2026-12-18"])
    t = 1797580000000
    for index, weight in enumerate((2000, 1950, 1940, 1880, 1870)):
        day = next(days)
        water.add(_steady(t + index * 10_000, weight), lambda ms, day=day: day)
    # 16 Dec started part way (50 g), 17 Dec 70 g, today so far 10 g.
    assert water.daily_totals("2026-12-18") == {"2026-12-17": 70}
    assert water.used_on("2026-12-18") == 10
    restored = WaterScale.from_dict(json.loads(json.dumps(water.as_dict())))
    assert restored.daily_totals("2026-12-18") == {"2026-12-17": 70}
    assert restored.used_on("2026-12-18") == 10
    # Seven days at most.
    later = WaterScale(history={f"2026-12-{d:02}": d for d in range(1, 16)})
    assert list(later.daily_totals("2026-12-16")) == [
        f"2026-12-{d:02}" for d in range(9, 16)
    ]


def test_water_used_in_the_water_level_capture() -> None:
    """Cups, emptying and refills of the tests are not counted; the 40 g
    taken out step by step are."""
    state = DeviceState(day_of=_day)
    for _, topic, payload in device_messages(FIXTURE_FOUNTAIN_WATER):
        msg = parse_message(topic, payload)
        assert msg is not None
        state.apply(msg)
    assert state.water.used_on(DAY) == 40
    # Taken out while filling it: neither drunk nor evaporated.
    assert state.water.drunk_on(DAY) == state.water.evaporated_on(DAY) == 0


T0 = 1797580000000


def _at(
    second: int, weight: int, count: int = 6, radar: bool = False
) -> list[dict[str, Any]]:
    """`count` samples a second from `second` on."""
    return [_sample(T0 + (second + i) * 1000, weight, radar) for i in range(count)]


def _today(water: WaterScale) -> tuple[int, int, int, int]:
    return (
        water.used_on(DAY),
        water.drunk_on(DAY),
        water.drinks_on(DAY),
        water.evaporated_on(DAY),
    )


def test_drunk_is_what_a_visit_took() -> None:
    water = WaterScale()
    water.add(_at(0, 2000), _day)
    # Evaporated while nobody was there.
    water.add(_at(3600, 1996), _day)
    assert _today(water) == (4, 0, 0, 4)
    # A cat: 20 g, known once the radar has been quiet for 30 s.
    water.add(_at(3610, 1996, 3, radar=True), _day)
    water.add(_at(3620, 1976, 20), _day)
    assert water.drunk_on(DAY) == 0
    assert water.evaporated_on(DAY) == 4
    water.add(_at(3640, 1976, 10), _day)
    assert _today(water) == (24, 20, 1, 4)
    assert (water.last_drink, water.last_drink_amount) == (T0 + 3612_000, 20)
    # Back a minute later: still the same drink.
    water.add([*_at(3670, 1976, 1, radar=True), *_at(3680, 1970, 40)], _day)
    assert _today(water) == (30, 26, 1, 4)
    assert water.last_drink_amount == 26
    # Walking past takes nothing.
    water.add([*_at(4000, 1970, 2, radar=True), *_at(4002, 1970, 40)], _day)
    assert _today(water) == (30, 26, 1, 4)
    # An hour later: another one. Saved and restored on the way.
    water = WaterScale.from_dict(json.loads(json.dumps(water.as_dict())))
    water.add([*_at(7600, 1970), *_at(7606, 1970, 2, radar=True)], _day)
    water.add(_at(7610, 1960, 40), _day)
    assert _today(water) == (40, 36, 2, 4)
    assert water.last_drink_amount == 10
    assert water.drunk_on("2026-12-19") == 0


def test_small_sips_are_drunk_not_evaporated() -> None:
    """Visits that take 2 g each are no drinks, but the water was drunk."""
    water = WaterScale()
    weight = 2000
    water.add(_at(0, weight), _day)
    for hour in range(1, 7):
        # 1 g an hour evaporates.
        weight -= 1
        water.add(_at(hour * 3600, weight), _day)
        water.add(_at(hour * 3600 + 6, weight, 2, radar=True), _day)
        weight -= 2
        water.add(_at(hour * 3600 + 8, weight, 40), _day)
        # Kept over a restart.
        water = WaterScale.from_dict(json.loads(json.dumps(water.as_dict())))
    assert _today(water) == (18, 12, 0, 6)
    assert water.last_drink is None


def test_scale_noise_does_not_add_up() -> None:
    water = WaterScale()
    for index in range(200):
        wobble = index % 2
        water.add(_at(index * 60, 2000 + wobble), _day)
        water.add(_at(index * 60 + 6, 2000, 1, radar=True), _day)
        water.add(_at(index * 60 + 7, 2001 - wobble, 40), _day)
    assert _today(water) == (0, 0, 0, 0)


def test_no_drink_when_filled_lifted_or_scooped() -> None:
    water = WaterScale()
    water.add(_at(0, 1600), _day)
    # Filled by hand, in front of the radar.
    water.add([*_at(10, 1600, 2, radar=True), *_at(15, 2100, 50)], _day)
    # 150 g taken out at once.
    water.add([*_at(100, 2100, 2, radar=True), *_at(105, 1950, 50)], _day)
    # Lifted and put back 20 g lighter.
    water.add([*_at(200, 1950, 2, radar=True), *_at(203, 0, 3)], _day)
    water.add([*_at(210, 1930, 2, radar=True), *_at(212, 1930, 50)], _day)
    assert _today(water) == (0, 0, 0, 0)
    assert water.last_drink is None


def test_drinks_on_battery() -> None:
    """Samples come only for 45 s after the radar saw something; what
    evaporated since the last ones is not drunk."""
    water = WaterScale()
    water.add([*_at(0, 2000, 6, radar=True), *_at(6, 2000, 39)], _day)
    water.add([*_at(7200, 1996, 6, radar=True), *_at(7206, 1981, 39)], _day)
    assert _today(water) == (19, 15, 1, 4)
    # The samples end before the visit does: counted with the next one.
    water.add([*_at(9000, 1981, 6, radar=True), *_at(9006, 1971, 20)], _day)
    assert water.drunk_on(DAY) == 15
    water.add(_at(9600, 1971, 1, radar=True), _day)
    assert water.drunk_on(DAY) == 25
    assert water.last_drink == T0 + 9005_000


def test_restored_from_before_drinks_were_counted() -> None:
    water = WaterScale.from_dict({"day": DAY, "used": 161, "baseline": 2000})
    water.add([*_at(0, 2000), *_at(3600, 1996)], _day)
    assert _today(water) == (165, 0, 0, 4)


def test_new_day_starts_at_zero() -> None:
    water = WaterScale()
    water.add([*_at(0, 2000), *_at(6, 2000, 1, radar=True), *_at(8, 1990, 40)], _day)
    assert water.drunk_on(DAY) == 10
    water.add(_at(50_000, 1985), lambda ms: "2026-12-19")
    assert water.drunk_on(DAY) == water.drinks_on(DAY) == 0
    assert water.drunk_on("2026-12-19") == 0
    assert water.evaporated_on("2026-12-19") == 5
    assert water.last_drink_amount == 10
