"""PETLIBRO Dockstream 2 Cordless fountain (PLWF116).

Seen on firmware 0.3.29 and 0.3.62 (docs/protocol.md, "Fountains"). The
device answers ATTR_SET_SERVICE with code 0 and pushes the changed state.
Settings are sent the way the app sends them: some come with related fields
(the light window with its length, the pump mode with its timings).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.number import NumberMode
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfMass,
    UnitOfTime,
)
from homeassistant.util import dt as dt_util

from ..descriptions import (
    ModelDefinition,
    PetlibroBinarySensorDescription,
    PetlibroButtonDescription,
    PetlibroLocalNumberDescription,
    PetlibroNumberDescription,
    PetlibroReminderDescription,
    PetlibroSelectDescription,
    PetlibroSensorDescription,
    PetlibroSwitchDescription,
    PetlibroTimeDescription,
)
from ..protocol import DeviceState
from ..protocol.times import format_hhmm, parse_hhmm, utc_to_local

if TYPE_CHECKING:
    from ..coordinator import PetlibroCoordinator

# powerType: 2 on battery, 3 on the dock (mains).
POWER_BATTERY = 2
POWER_MAINS = 3

# batteryState -> sensor state.
_BATTERY_STATES = {
    "CHARGED": "charged",
    "CHARGING": "charging",
    "USING": "discharging",
}

# useWaterType. The app offers these two for this model.
_PUMP_MODES = {"continuous": 0, "pet_sensing": 2}
# Sent with the pump mode, as the app does.
_PUMP_TIMINGS = ("useWaterInterval", "useWaterDuration", "sensingWaterDuration")

# lightAgingType: 1 always (while the light is on), 2 within the window.
_LIGHT_ALWAYS = 1
_LIGHT_SCHEDULE = 2
_LIGHT_EDGES = ("lightingStartTime", "lightingEndTime")
_DAY_MINUTES = 24 * 60

# The filter interval is kept in the cloud by the app (1 to 60 days, the
# same for cleaning); the fountain only gets the due date. 10 days matches
# the capture.
FILTER_INTERVAL = "filter_interval"
_FILTER_DAYS_MIN = 1
_FILTER_DAYS_MAX = 60
_FILTER_DAYS_DEFAULT = 10
# The cleaning reminder lives only in the cloud: nothing of it reaches the
# fountain. Home Assistant keeps its own, with the app's range.
CLEANING_INTERVAL = "cleaning_interval"
CLEANING_DUE = "cleaning_due"
_CLEANING_DAYS_DEFAULT = 7


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _ms_to_datetime(value: Any) -> datetime | None:
    value = _int(value)
    if value is None or value <= 0:
        return None
    return datetime.fromtimestamp(value / 1000, tz=UTC)


def _flag(key: str, inverted: bool = False) -> Callable[[DeviceState], bool | None]:
    """A switch the device reports as bool or as 0/1."""

    def value(state: DeviceState) -> bool | None:
        raw = state.attributes.get(key)
        if isinstance(raw, bool):
            on = raw
        elif raw in (0, 1):
            on = raw == 1
        else:
            return None
        return not on if inverted else on

    return value


def _battery_state(state: DeviceState) -> str | None:
    raw = state.attributes.get("batteryState")
    return _BATTERY_STATES.get(raw) if isinstance(raw, str) else None


def _plugged_in(state: DeviceState) -> bool | None:
    power = _int(state.attributes.get("powerType"))
    if power == POWER_MAINS:
        return True
    if power == POWER_BATTERY:
        return False
    return None


# The fountain's own rule (measured, docs/protocol-fountain.md): water = scale
# minus about 628 g for the container; from lowWater on all is well, from
# lackWater on the water is low, below it the pump stops (red light).
CONTAINER_G = 628
# lackWater as the cloud sends it in DEVICE_CONFIG_SYNC, for when it was not
# seen (no relay).
DEFAULT_LACK_WATER_G = 850
WATER_OK = "ok"
WATER_LOW = "low"
WATER_TOO_LOW = "too_low"


def water_amount(state: DeviceState) -> int | None:
    """Grams of water in the container, as the fountain counts them.

    Unknown while the container is off the scale.
    """
    weight = state.water.weight
    if weight is None or state.water.container_removed:
        return None
    return max(weight - CONTAINER_G, 0)


def water_level(state: DeviceState) -> str | None:
    """The fountain's water state: ok, low, or too low (pump stopped)."""
    water = water_amount(state)
    low = _int(state.attributes.get("lowWater"))
    if water is None or low is None:
        return None
    lack = _int(state.attributes.get("lackWater"))
    if water < (lack if lack is not None else DEFAULT_LACK_WATER_G):
        return WATER_TOO_LOW
    return WATER_LOW if water < low else WATER_OK


def _water_low(state: DeviceState) -> bool | None:
    level = water_level(state)
    return None if level is None else level != WATER_OK


def _water_thresholds(state: DeviceState) -> dict[str, Any]:
    lack = _int(state.attributes.get("lackWater"))
    return {
        "low_water": _int(state.attributes.get("lowWater")),
        "pump_stop": lack if lack is not None else DEFAULT_LACK_WATER_G,
    }


def filter_due(today: date, days: int) -> datetime:
    """When a filter replaced today is due, as the app computes it: the
    midnight after the last day (replaced on 16 Dec with 10 days: due
    27 Dec 00:00 local time)."""
    return dt_util.start_of_local_day(today + timedelta(days=days + 1))


def _due_ms(coordinator: PetlibroCoordinator, interval_key: str, default: int) -> int:
    """Due date in ms for a reset now, with the interval kept in Home Assistant."""
    days = coordinator.local_settings.get(interval_key)
    if not isinstance(days, int | float) or isinstance(days, bool):
        days = default
    days = min(max(int(days), _FILTER_DAYS_MIN), _FILTER_DAYS_MAX)
    return int(filter_due(dt_util.now().date(), days).timestamp()) * 1000


async def _reset_filter(coordinator: PetlibroCoordinator) -> None:
    due = _due_ms(coordinator, FILTER_INTERVAL, _FILTER_DAYS_DEFAULT)
    await coordinator.async_set({"filterNextReplacementTimestamp": due})


async def _reset_cleaning(coordinator: PetlibroCoordinator) -> None:
    due = _due_ms(coordinator, CLEANING_INTERVAL, _CLEANING_DAYS_DEFAULT)
    coordinator.async_set_local_setting(CLEANING_DUE, due)


def _cleaning_due(settings: dict[str, Any]) -> datetime | None:
    return _ms_to_datetime(settings.get(CLEANING_DUE))


REMINDERS: tuple[PetlibroReminderDescription, ...] = (
    PetlibroReminderDescription(
        key="filter_due",
        due_fn=lambda coordinator: _ms_to_datetime(
            coordinator.data.attributes.get("filterNextReplacementTimestamp")
        ),
        reset_fn=_reset_filter,
        interval_key=FILTER_INTERVAL,
        default_interval=_FILTER_DAYS_DEFAULT,
    ),
    PetlibroReminderDescription(
        key="cleaning_due",
        due_fn=lambda coordinator: _cleaning_due(coordinator.local_settings),
        reset_fn=_reset_cleaning,
        interval_key=CLEANING_INTERVAL,
        default_interval=_CLEANING_DAYS_DEFAULT,
    ),
)


def _pump_payload(state: DeviceState, on: bool) -> dict[str, Any]:
    # waterStopSwitch stops the pump: on means not stopped.
    return {"waterStopSwitch": not on}


def _window_minutes(start_utc: Any, end_utc: Any) -> int | None:
    """Length of the light window in minutes (lightingTimes)."""
    start, end = parse_hhmm(start_utc), parse_hhmm(end_utc)
    if start is None or end is None:
        return None
    minutes = (end.hour * 60 + end.minute - start.hour * 60 - start.minute) % (
        _DAY_MINUTES
    )
    return minutes or _DAY_MINUTES


def _light_window(state: DeviceState, tz: tzinfo, day: date) -> dict[str, Any]:
    """The light window as the app sends it: local and UTC of both ends."""
    fields: dict[str, Any] = {}
    for edge in _LIGHT_EDGES:
        utc = state.attributes.get(f"{edge}Utc")
        local = utc_to_local(utc, tz, day)
        if local is not None:
            fields[edge] = format_hhmm(local)
            fields[f"{edge}Utc"] = utc
    return fields


def _with_length(fields: dict[str, Any]) -> dict[str, Any]:
    minutes = _window_minutes(
        fields.get("lightingStartTimeUtc"), fields.get("lightingEndTimeUtc")
    )
    if minutes is not None:
        fields["lightingTimes"] = minutes
    return fields


def _light_mode_payload(
    state: DeviceState, value: Any, tz: tzinfo, day: date
) -> dict[str, Any]:
    # Switching the window off takes the times along; the type alone does
    # nothing (smcneece/petlibro-local, fountains).
    fields: dict[str, Any] = {"lightAgingType": value}
    if isinstance(light := state.attributes.get("lightSwitch"), bool):
        fields["lightSwitch"] = light
    fields.update(_light_window(state, tz, day))
    if value == _LIGHT_SCHEDULE:
        _with_length(fields)
    return fields


def _light_time_payload(
    state: DeviceState, changed: dict[str, str], tz: tzinfo, day: date
) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    if (aging := _int(state.attributes.get("lightAgingType"))) is not None:
        fields["lightAgingType"] = aging
    fields.update(_light_window(state, tz, day))
    fields.update(changed)
    return _with_length(fields)


def _pump_mode_payload(
    state: DeviceState, value: Any, tz: tzinfo, day: date
) -> dict[str, Any]:
    fields: dict[str, Any] = {"useWaterType": value}
    for key in _PUMP_TIMINGS:
        if (known := _int(state.attributes.get(key))) is not None:
            fields[key] = known
    return fields


SENSORS: tuple[PetlibroSensorDescription, ...] = (
    PetlibroSensorDescription(
        key="water_weight",
        translation_key="water_weight",
        device_class=SensorDeviceClass.WEIGHT,
        native_unit_of_measurement=UnitOfMass.GRAMS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda state: state.water.weight,
    ),
    PetlibroSensorDescription(
        key="water_amount",
        translation_key="water_amount",
        device_class=SensorDeviceClass.WEIGHT,
        native_unit_of_measurement=UnitOfMass.GRAMS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=water_amount,
    ),
    PetlibroSensorDescription(
        key="water_level",
        translation_key="water_level",
        device_class=SensorDeviceClass.ENUM,
        options=[WATER_OK, WATER_LOW, WATER_TOO_LOW],
        value_fn=water_level,
        attributes_fn=_water_thresholds,
    ),
    PetlibroSensorDescription(
        key="battery",
        translation_key="battery",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda state: _int(state.attributes.get("electricQuantity")),
    ),
    PetlibroSensorDescription(
        key="battery_state",
        translation_key="battery_state",
        device_class=SensorDeviceClass.ENUM,
        options=list(_BATTERY_STATES.values()),
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_battery_state,
    ),
    PetlibroSensorDescription(
        key="last_presence",
        translation_key="last_presence",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda state: _ms_to_datetime(state.water.last_presence),
        available_offline=True,
    ),
    PetlibroSensorDescription(
        key="filter_replacement",
        translation_key="filter_replacement",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda state: _ms_to_datetime(
            state.attributes.get("filterNextReplacementTimestamp")
        ),
        available_offline=True,
    ),
    PetlibroSensorDescription(
        key=CLEANING_DUE,
        translation_key=CLEANING_DUE,
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda state: None,
        local_value_fn=_cleaning_due,
        available_offline=True,
    ),
    PetlibroSensorDescription(
        key="wifi_signal",
        translation_key="wifi_signal",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda state: state.rssi,
    ),
)

BINARY_SENSORS: tuple[PetlibroBinarySensorDescription, ...] = (
    PetlibroBinarySensorDescription(
        key="water_container_removed",
        translation_key="water_container_removed",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda state: state.water.container_removed,
    ),
    PetlibroBinarySensorDescription(
        key="water_low",
        translation_key="water_low",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=_water_low,
        attributes_fn=_water_thresholds,
    ),
    PetlibroBinarySensorDescription(
        key="plugged_in",
        translation_key="plugged_in",
        device_class=BinarySensorDeviceClass.PLUG,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_plugged_in,
    ),
)

BUTTONS: tuple[PetlibroButtonDescription, ...] = (
    PetlibroButtonDescription(
        key="filter_reset",
        translation_key="filter_reset",
        entity_category=EntityCategory.CONFIG,
        press_fn=_reset_filter,
    ),
    PetlibroButtonDescription(
        key="cleaning_reset",
        translation_key="cleaning_reset",
        entity_category=EntityCategory.CONFIG,
        press_fn=_reset_cleaning,
        available_offline=True,
    ),
)

NUMBERS: tuple[PetlibroNumberDescription, ...] = (
    # The app's range. Below it the app shows "low water", below its
    # "almost empty" threshold (650 g, never sent to the fountain in the
    # captures) "almost empty". Kept by the fountain across restarts, even
    # though the cloud sends 1100 in DEVICE_CONFIG_SYNC on every connect.
    PetlibroNumberDescription(
        key="low_water_threshold",
        translation_key="low_water_threshold",
        field="lowWater",
        native_min_value=0,
        native_max_value=3000,
        native_step=1,
        native_unit_of_measurement=UnitOfMass.GRAMS,
        mode=NumberMode.BOX,
    ),
)

LOCAL_NUMBERS: tuple[PetlibroLocalNumberDescription, ...] = (
    PetlibroLocalNumberDescription(
        key=FILTER_INTERVAL,
        translation_key=FILTER_INTERVAL,
        native_min_value=_FILTER_DAYS_MIN,
        native_max_value=_FILTER_DAYS_MAX,
        native_step=1,
        native_unit_of_measurement=UnitOfTime.DAYS,
        mode=NumberMode.BOX,
        default=_FILTER_DAYS_DEFAULT,
    ),
    PetlibroLocalNumberDescription(
        key=CLEANING_INTERVAL,
        translation_key=CLEANING_INTERVAL,
        native_min_value=_FILTER_DAYS_MIN,
        native_max_value=_FILTER_DAYS_MAX,
        native_step=1,
        native_unit_of_measurement=UnitOfTime.DAYS,
        mode=NumberMode.BOX,
        default=_CLEANING_DAYS_DEFAULT,
    ),
)

SWITCHES: tuple[PetlibroSwitchDescription, ...] = (
    PetlibroSwitchDescription(
        key="pump",
        translation_key="pump",
        field="waterStopSwitch",
        value_fn=_flag("waterStopSwitch", inverted=True),
        payload_fn=_pump_payload,
        entity_category=None,
    ),
    PetlibroSwitchDescription(
        key="light",
        translation_key="light",
        field="lightSwitch",
        value_fn=_flag("lightSwitch"),
        entity_category=None,
    ),
    PetlibroSwitchDescription(
        key="filter_reminder",
        translation_key="filter_reminder",
        field="filterLedSwitch",
        value_fn=_flag("filterLedSwitch"),
    ),
)

SELECTS: tuple[PetlibroSelectDescription, ...] = (
    PetlibroSelectDescription(
        key="pump_mode",
        translation_key="pump_mode",
        field="useWaterType",
        values=_PUMP_MODES,
        payload_fn=_pump_mode_payload,
    ),
    PetlibroSelectDescription(
        key="light_mode",
        translation_key="light_mode",
        field="lightAgingType",
        values={"always": _LIGHT_ALWAYS, "schedule": _LIGHT_SCHEDULE},
        payload_fn=_light_mode_payload,
    ),
)

TIMES: tuple[PetlibroTimeDescription, ...] = tuple(
    PetlibroTimeDescription(
        key=f"light_{edge}",
        translation_key=f"light_{edge}",
        local_field=f"lighting{edge.capitalize()}Time",
        utc_field=f"lighting{edge.capitalize()}TimeUtc",
        payload_fn=_light_time_payload,
    )
    for edge in ("start", "end")
)

PLWF116 = ModelDefinition(
    model="PLWF116",
    name="Dockstream 2 Cordless Smart Fountain",
    default_name="Dockstream",
    sensors=SENSORS,
    binary_sensors=BINARY_SENSORS,
    buttons=BUTTONS,
    switches=SWITCHES,
    selects=SELECTS,
    numbers=NUMBERS,
    times=TIMES,
    local_numbers=LOCAL_NUMBERS,
    reminders=REMINDERS,
)
