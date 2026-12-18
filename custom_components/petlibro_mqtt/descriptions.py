"""Entity descriptions shared by all models."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import BinarySensorEntityDescription
from homeassistant.components.button import ButtonEntityDescription
from homeassistant.components.number import NumberEntityDescription
from homeassistant.components.select import SelectEntityDescription
from homeassistant.components.sensor import SensorEntityDescription
from homeassistant.components.switch import SwitchEntityDescription
from homeassistant.components.time import TimeEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.helpers.typing import StateType

from .protocol import DeviceState, Pet

if TYPE_CHECKING:
    from .coordinator import PetlibroCoordinator


@dataclass(frozen=True, kw_only=True)
class PetlibroSensorDescription(SensorEntityDescription):
    """A sensor read from the device state."""

    value_fn: Callable[[DeviceState], StateType | datetime]
    attributes_fn: Callable[[DeviceState], dict[str, Any] | None] | None = None
    # A value that stays true while the device is offline (a past event, a
    # date), shown then too; others are live values only.
    available_offline: bool = False
    # Read from the settings kept in Home Assistant instead of the device
    # state (a reminder the device knows nothing of); value_fn is not used.
    local_value_fn: Callable[[dict[str, Any]], StateType | datetime] | None = None


@dataclass(frozen=True, kw_only=True)
class PetlibroPetSensorDescription(SensorEntityDescription):
    """A sensor about one pet, shown on the pet's own device."""

    value_fn: Callable[[DeviceState, Pet], StateType | datetime]
    # See PetlibroSensorDescription.
    available_offline: bool = False


@dataclass(frozen=True, kw_only=True)
class PetlibroBinarySensorDescription(BinarySensorEntityDescription):
    """A binary sensor read from the device state."""

    value_fn: Callable[[DeviceState], bool | None]
    attributes_fn: Callable[[DeviceState], dict[str, Any] | None] | None = None


@dataclass(frozen=True, kw_only=True)
class PetlibroButtonDescription(ButtonEntityDescription):
    """A button that sends a command."""

    press_fn: Callable[[PetlibroCoordinator], Awaitable[None]]
    # Usable while the device is offline: it sends nothing to the device.
    available_offline: bool = False


@dataclass(frozen=True, kw_only=True)
class PetlibroSwitchDescription(SwitchEntityDescription):
    """A boolean setting (ATTR_SET_SERVICE {field: bool}).

    `value_fn` replaces reading `field` when the device reports the effect
    elsewhere or in another form (0/1, inverted). `payload_fn` builds the
    fields to send for on (True) or off, when `{field: bool}` is not enough.
    """

    field: str
    value_fn: Callable[[DeviceState], bool | None] | None = None
    payload_fn: Callable[[DeviceState, bool], dict[str, Any]] | None = None
    entity_category: EntityCategory | None = EntityCategory.CONFIG


@dataclass(frozen=True, kw_only=True)
class PetlibroSelectDescription(SelectEntityDescription):
    """A setting with fixed values. `values` maps option -> device value.

    `payload_fn` builds the fields to send for a device value, when the
    device wants related fields with it (as the app sends them).
    """

    field: str  # dotted path for nested objects, e.g. petAlgo.reidThreshold
    values: dict[str, Any]
    payload_fn: Callable[[DeviceState, Any, tzinfo, date], dict[str, Any]] | None = None
    entity_category: EntityCategory | None = EntityCategory.CONFIG


@dataclass(frozen=True, kw_only=True)
class PetlibroNumberDescription(NumberEntityDescription):
    """A numeric setting. Device value = shown value * scale."""

    field: str
    scale: int = 1
    entity_category: EntityCategory | None = EntityCategory.CONFIG


@dataclass(frozen=True, kw_only=True)
class PetlibroLocalNumberDescription(NumberEntityDescription):
    """A setting kept in Home Assistant, not on the device.

    For settings the app keeps in the cloud (the filter interval): the
    device never sees them, only what is computed from them.
    """

    default: float
    entity_category: EntityCategory | None = EntityCategory.CONFIG


@dataclass(frozen=True, kw_only=True)
class PetlibroTimeDescription(TimeEntityDescription):
    """A time of day. The state has only `utc_field`; both are sent.

    `payload_fn` gets these two fields and returns all fields to send, when
    the device wants related fields with them (the other end of a window).
    """

    local_field: str
    utc_field: str
    payload_fn: (
        Callable[[DeviceState, dict[str, str], tzinfo, date], dict[str, Any]] | None
    ) = None
    entity_category: EntityCategory | None = EntityCategory.CONFIG


@dataclass(frozen=True, kw_only=True)
class PetlibroReminderDescription:
    """A due date that raises a repair issue once it has passed.

    The issue's fix flow runs `reset_fn`, as the reset button does. The
    issue's translation key is `key`; `interval_key` names the local setting
    with the interval in days, shown in the issue.
    """

    key: str
    due_fn: Callable[[PetlibroCoordinator], datetime | None]
    reset_fn: Callable[[PetlibroCoordinator], Awaitable[None]]
    interval_key: str
    default_interval: int


@dataclass(frozen=True, kw_only=True)
class ModelDefinition:
    """Everything the integration knows about one device model."""

    model: str  # model code in the MQTT topic, e.g. PLLB001
    name: str  # product name for the device registry
    default_name: str  # short device name
    sensors: tuple[PetlibroSensorDescription, ...] = ()
    pet_sensors: tuple[PetlibroPetSensorDescription, ...] = ()
    binary_sensors: tuple[PetlibroBinarySensorDescription, ...] = ()
    buttons: tuple[PetlibroButtonDescription, ...] = ()
    switches: tuple[PetlibroSwitchDescription, ...] = ()
    selects: tuple[PetlibroSelectDescription, ...] = ()
    numbers: tuple[PetlibroNumberDescription, ...] = ()
    local_numbers: tuple[PetlibroLocalNumberDescription, ...] = ()
    reminders: tuple[PetlibroReminderDescription, ...] = ()
    times: tuple[PetlibroTimeDescription, ...] = ()
    # A camera reachable on the LAN (Kalay/TUTK, see kalay/).
    has_camera: bool = False
