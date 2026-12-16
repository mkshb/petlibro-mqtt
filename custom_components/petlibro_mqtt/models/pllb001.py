"""PETLIBRO Luma smart litter box (PLLB001)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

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

from ..descriptions import (
    ModelDefinition,
    PetlibroBinarySensorDescription,
    PetlibroButtonDescription,
    PetlibroNumberDescription,
    PetlibroPetSensorDescription,
    PetlibroSelectDescription,
    PetlibroSensorDescription,
    PetlibroSwitchDescription,
    PetlibroTimeDescription,
)
from ..protocol import (
    ACTION_CLEAN,
    ACTION_EMPTY,
    ACTION_LEVELING,
    Activity,
    DeviceState,
)

ODOR_TRIGGERS = ["smart", "period", "manual"]


def _ms_to_datetime(value: Any) -> datetime | None:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        return None
    return datetime.fromtimestamp(value / 1000, tz=UTC)


def _bool(key: str) -> Callable[[DeviceState], bool | None]:
    def value(state: DeviceState) -> bool | None:
        raw = state.attributes.get(key)
        return raw if isinstance(raw, bool) else None

    return value


def _equals(key: str, expected: str) -> Callable[[DeviceState], bool | None]:
    def value(state: DeviceState) -> bool | None:
        raw = state.attributes.get(key)
        return raw == expected if isinstance(raw, str) else None

    return value


def _waste_bin_missing(state: DeviceState) -> bool | None:
    raw = state.attributes.get("rubbishInplaceState")
    return not raw if isinstance(raw, bool) else None


def _odor_trigger(state: DeviceState) -> str | None:
    raw = state.attributes.get("actDeodorizationMode")
    if not isinstance(raw, str) or raw.lower() not in ODOR_TRIGGERS:
        return None
    return raw.lower()


def _unassigned_attributes(state: DeviceState) -> dict[str, Any] | None:
    visits = state.unassigned
    if visits.last_start is None:
        return None
    return {
        "last_visit": _ms_to_datetime(visits.last_start),
        "last_duration": visits.last_duration,
    }


def _pets_attributes(state: DeviceState) -> dict[str, Any] | None:
    if state.pets is None:
        return None
    return {
        "pets": [
            {"id": pet.id, "name": pet.name, "reference_features": pet.embeddings}
            for pet in state.pets
        ]
    }


def _manual_odor_control_running(state: DeviceState) -> bool | None:
    running = state.attributes.get("deodorizationStateOn")
    if not isinstance(running, bool):
        return None
    return running and state.attributes.get("actDeodorizationMode") == "MANUAL"


def _pause_reasons(state: DeviceState) -> dict[str, Any] | None:
    reasons = state.attributes.get("devicePausedReasonList")
    return {"reason_codes": reasons} if isinstance(reasons, list) else None


SENSORS: tuple[PetlibroSensorDescription, ...] = (
    PetlibroSensorDescription(
        key="activity",
        translation_key="activity",
        device_class=SensorDeviceClass.ENUM,
        options=[activity.value for activity in Activity],
        value_fn=lambda state: (
            activity.value if (activity := state.stable_activity()) else None
        ),
    ),
    PetlibroSensorDescription(
        key="last_clean",
        translation_key="last_clean",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda state: _ms_to_datetime(state.last_clean),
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
        key="odor_control_trigger",
        translation_key="odor_control_trigger",
        device_class=SensorDeviceClass.ENUM,
        options=ODOR_TRIGGERS,
        value_fn=_odor_trigger,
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
    PetlibroSensorDescription(
        key="pets",
        translation_key="pets",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda state: None if state.pets is None else len(state.pets),
        attributes_fn=_pets_attributes,
        available_offline=True,
    ),
    # Visits the device gave to no pet; the app shows them as "Pet activity".
    PetlibroSensorDescription(
        key="unassigned_visits_today",
        translation_key="unassigned_visits_today",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda state: state.unassigned_today(),
        attributes_fn=_unassigned_attributes,
    ),
)


def _last_visit(state: DeviceState, pet_id: int) -> datetime | None:
    visits = state.visits.get(pet_id)
    if visits is None or visits.last_start is None:
        return None
    return datetime.fromtimestamp(visits.last_start / 1000, tz=UTC)


def _visit_value(state: DeviceState, pet_id: int, name: str) -> Any:
    visits = state.visits.get(pet_id)
    return getattr(visits, name) if visits else None


def _waste(state: DeviceState, pet_id: int) -> float | None:
    """Grams left by the last visit; the tare drifts, so never below 0."""
    grams = _visit_value(state, pet_id, "last_waste")
    return None if grams is None else max(0.0, grams)


def _weight_kg(state: DeviceState, pet_id: int) -> float | None:
    grams = _visit_value(state, pet_id, "last_weight")
    return round(grams / 1000, 3) if grams else None


# On each pet's own device: from the device's own verdict on each visit
# (PET_POTTY_EVENT, sent when a recognised cat left), the scale and the AI's
# findings during the visit (see protocol/visits.py).
PET_SENSORS: tuple[PetlibroPetSensorDescription, ...] = (
    PetlibroPetSensorDescription(
        key="last_visit",
        translation_key="pet_last_visit",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda state, pet: _last_visit(state, pet.id),
        available_offline=True,
    ),
    PetlibroPetSensorDescription(
        key="visits_today",
        translation_key="pet_visits_today",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda state, pet: state.visits_today(pet.id),
    ),
    PetlibroPetSensorDescription(
        key="urinations_today",
        translation_key="pet_urinations_today",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda state, pet: state.visits_today(pet.id, "urinations"),
    ),
    PetlibroPetSensorDescription(
        key="defecations_today",
        translation_key="pet_defecations_today",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda state, pet: state.visits_today(pet.id, "defecations"),
    ),
    PetlibroPetSensorDescription(
        key="last_visit_waste",
        translation_key="pet_last_visit_waste",
        device_class=SensorDeviceClass.WEIGHT,
        native_unit_of_measurement=UnitOfMass.GRAMS,
        suggested_display_precision=0,
        value_fn=lambda state, pet: _waste(state, pet.id),
        available_offline=True,
    ),
    PetlibroPetSensorDescription(
        key="last_visit_duration",
        translation_key="pet_last_visit_duration",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        value_fn=lambda state, pet: _visit_value(state, pet.id, "last_duration"),
        available_offline=True,
    ),
    PetlibroPetSensorDescription(
        key="weight",
        translation_key="pet_weight",
        device_class=SensorDeviceClass.WEIGHT,
        native_unit_of_measurement=UnitOfMass.KILOGRAMS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=lambda state, pet: _weight_kg(state, pet.id),
        available_offline=True,
    ),
    PetlibroPetSensorDescription(
        key="recognition_features",
        translation_key="pet_recognition_features",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda state, pet: pet.embeddings,
        available_offline=True,
    ),
)

BINARY_SENSORS: tuple[PetlibroBinarySensorDescription, ...] = (
    PetlibroBinarySensorDescription(
        key="cat_inside",
        translation_key="cat_inside",
        device_class=BinarySensorDeviceClass.OCCUPANCY,
        value_fn=_bool("weightPottyPetState"),
    ),
    PetlibroBinarySensorDescription(
        key="cat_nearby",
        translation_key="cat_nearby",
        device_class=BinarySensorDeviceClass.PRESENCE,
        value_fn=_bool("petCloseState"),
    ),
    PetlibroBinarySensorDescription(
        key="cat_detected",
        translation_key="cat_detected",
        device_class=BinarySensorDeviceClass.OCCUPANCY,
        value_fn=_bool("aiPetState"),
    ),
    PetlibroBinarySensorDescription(
        key="door",
        translation_key="door",
        device_class=BinarySensorDeviceClass.DOOR,
        value_fn=_equals("doorState", "OPEN"),
    ),
    PetlibroBinarySensorDescription(
        key="waste_bin_full",
        translation_key="waste_bin_full",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=_bool("rubbishFullState"),
    ),
    PetlibroBinarySensorDescription(
        key="waste_bin_missing",
        translation_key="waste_bin_missing",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=_waste_bin_missing,
    ),
    PetlibroBinarySensorDescription(
        key="low_litter",
        translation_key="low_litter",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda state: state.low_litter,
    ),
    PetlibroBinarySensorDescription(
        key="odor_control",
        translation_key="odor_control",
        device_class=BinarySensorDeviceClass.RUNNING,
        value_fn=_bool("deodorizationStateOn"),
    ),
    PetlibroBinarySensorDescription(
        key="auto_clean_paused",
        translation_key="auto_clean_paused",
        value_fn=_bool("devicePausedWorking"),
        attributes_fn=_pause_reasons,
    ),
    PetlibroBinarySensorDescription(
        key="weight_sensor_error",
        translation_key="weight_sensor_error",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_bool("weightSensorError"),
    ),
    PetlibroBinarySensorDescription(
        key="weight_abnormal",
        translation_key="weight_abnormal",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_bool("weightAbnormal"),
    ),
    PetlibroBinarySensorDescription(
        key="door_motor_stuck",
        translation_key="door_motor_stuck",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_bool("doorMotorStuck"),
    ),
    PetlibroBinarySensorDescription(
        key="cleaning_interrupted",
        translation_key="cleaning_interrupted",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_bool("cleaningInterrupted"),
    ),
)

BUTTONS: tuple[PetlibroButtonDescription, ...] = (
    PetlibroButtonDescription(
        key="clean",
        translation_key="clean",
        press_fn=lambda coordinator: coordinator.async_execute(ACTION_CLEAN),
    ),
    PetlibroButtonDescription(
        key="level",
        translation_key="level",
        press_fn=lambda coordinator: coordinator.async_execute(ACTION_LEVELING),
    ),
    PetlibroButtonDescription(
        key="empty",
        translation_key="empty",
        press_fn=lambda coordinator: coordinator.async_execute(ACTION_EMPTY),
    ),
    PetlibroButtonDescription(
        key="cancel",
        translation_key="cancel",
        press_fn=lambda coordinator: coordinator.async_cancel(),
    ),
)

# key, field. All are settings (entity category config) except manual odor
# control, which starts and stops the fan.
_SWITCHES = (
    ("auto_clean", "cleanModeEnable"),
    ("avoid_repeat_clean", "avoidRepeatClean"),
    ("waste_cover_assist", "enableAdsorption"),
    ("odor_control_auto", "deodorizationModeSwitch"),
    ("odor_control_timer_off", "deodorizationTimerOffSwitch"),
    ("odor_control_after_use", "afterDeodorizationSwitch"),
    ("indicator_lights", "lightSwitch"),
    ("sound", "soundSwitch"),
    ("child_lock", "disableHardwareButton"),
    ("sleep_mode", "enableSleepMode"),
    ("sleep_mode_clean", "enableAutoCleanInSleepMode"),
    ("sleep_mode_odor_control", "enableDeodorizationInSleepMode"),
    ("camera", "cameraSwitch"),
    ("fill_light", "enableFillLight"),
    ("audio_recording", "enableAudioRecording"),
    ("pet_detection", "petDetectionSwitch"),
)

SWITCHES: tuple[PetlibroSwitchDescription, ...] = (
    PetlibroSwitchDescription(
        key="odor_control_manual",
        translation_key="odor_control_manual",
        field="manualDeodorizationSwitch",
        # manualDeodorizationSwitch only comes in full snapshots. When the
        # timed shut-off ends the run, the device pushes deodorizationStateOn
        # false at once, so follow the run itself.
        value_fn=_manual_odor_control_running,
        entity_category=None,
    ),
    *(
        PetlibroSwitchDescription(key=key, translation_key=key, field=field)
        for key, field in _SWITCHES
    ),
)

_FAN_SPEEDS = {"low": "LOW", "high": "HIGH"}

SELECTS: tuple[PetlibroSelectDescription, ...] = (
    PetlibroSelectDescription(
        key="clean_mode",
        translation_key="clean_mode",
        field="cleanMode",
        values={"auto": "AUTO", "schedule": "PLAN"},
    ),
    PetlibroSelectDescription(
        key="odor_control_mode",
        translation_key="odor_control_mode",
        field="deodorizationMode",
        values={"smart": "SMART", "schedule": "PERIOD"},
    ),
    PetlibroSelectDescription(
        key="odor_control_fan_speed",
        translation_key="odor_control_fan_speed",
        field="deodorizationWindSpeed",
        values=_FAN_SPEEDS,
    ),
    PetlibroSelectDescription(
        key="odor_control_manual_fan_speed",
        translation_key="odor_control_manual_fan_speed",
        field="manualDeodorizationWindSpeed",
        values=_FAN_SPEEDS,
    ),
    PetlibroSelectDescription(
        key="odor_control_timer_off_interval",
        translation_key="odor_control_timer_off_interval",
        field="deodorizationTimerOffInterval",
        values={str(minutes): minutes for minutes in (5, 10, 15, 30, 60, 120)},
    ),
    PetlibroSelectDescription(
        key="night_vision",
        translation_key="night_vision",
        field="nightVisionMode",
        values={"black_white": "AUTO_BLACK_WHITE", "full_color": "AUTO_FULL_COLOR"},
    ),
    PetlibroSelectDescription(
        key="sleep_mode_hours",
        translation_key="sleep_mode_hours",
        field="sleepModeType",
        values={"all_day": 1, "custom": 2},
    ),
    PetlibroSelectDescription(
        key="camera_active_hours",
        translation_key="camera_active_hours",
        field="cameraAgingType",
        values={"all_day": 1, "custom": 2},
    ),
    PetlibroSelectDescription(
        key="pet_recognition",
        translation_key="pet_recognition",
        field="petAlgo.reidThreshold",
        values={"low": 0.75, "medium": 0.65, "high": 0.55},
    ),
)

NUMBERS: tuple[PetlibroNumberDescription, ...] = (
    PetlibroNumberDescription(
        key="clean_delay",
        translation_key="clean_delay",
        field="autoDelaySec",
        scale=60,
        native_min_value=1,
        native_max_value=60,
        native_step=1,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        mode=NumberMode.BOX,
    ),
    # "Keep running after cleaning" in the app; the app offers 1 to 5 minutes.
    PetlibroNumberDescription(
        key="odor_control_after_cleaning_duration",
        translation_key="odor_control_after_cleaning_duration",
        field="durationAfterDeodorization",
        native_min_value=1,
        native_max_value=5,
        native_step=1,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        mode=NumberMode.SLIDER,
    ),
    PetlibroNumberDescription(
        key="volume",
        translation_key="volume",
        field="volume",
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        native_unit_of_measurement=PERCENTAGE,
        mode=NumberMode.SLIDER,
    ),
)

# key, field prefix: <prefix>StartTime(+Utc) and <prefix>EndTime(+Utc).
_TIME_WINDOWS = (
    ("sleep_mode", "sleep"),
    ("odor_control_schedule", "deodorization"),
    ("camera", "camera"),
)

TIMES: tuple[PetlibroTimeDescription, ...] = tuple(
    PetlibroTimeDescription(
        key=f"{key}_{edge}",
        translation_key=f"{key}_{edge}",
        local_field=f"{prefix}{edge.capitalize()}Time",
        utc_field=f"{prefix}{edge.capitalize()}TimeUtc",
    )
    for key, prefix in _TIME_WINDOWS
    for edge in ("start", "end")
)

PLLB001 = ModelDefinition(
    model="PLLB001",
    name="Luma Smart Litter Box",
    default_name="Luma",
    sensors=SENSORS,
    pet_sensors=PET_SENSORS,
    binary_sensors=BINARY_SENSORS,
    buttons=BUTTONS,
    switches=SWITCHES,
    selects=SELECTS,
    numbers=NUMBERS,
    times=TIMES,
    has_camera=True,
)
