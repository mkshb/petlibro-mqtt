"""Sensors."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from .cloud_mqtt import CloudStatus
from .coordinator import PetlibroConfigEntry, PetlibroCoordinator
from .descriptions import PetlibroSensorDescription
from .entity import PetlibroEntity, day_start
from .pet_entities import async_setup_pet_sensors, is_pets_entry
from .recording_entities import recording_sensors

PARALLEL_UPDATES = 0

# State of the relay sensor while the relay is switched off.
RELAY_OFF = "off"

CLOUD_RELAY = SensorEntityDescription(
    key="cloud_relay",
    translation_key="cloud_relay",
    device_class=SensorDeviceClass.ENUM,
    options=[RELAY_OFF, *(status.value for status in CloudStatus)],
    entity_category=EntityCategory.DIAGNOSTIC,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PetlibroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the model's sensors, or the pet sensors of the Pets entry."""
    if is_pets_entry(entry):
        await async_setup_pet_sensors(hass, entry, async_add_entities)
        return
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [
        PetlibroSensor(coordinator, description)
        for description in coordinator.model.sensors
    ]
    entities.append(PetlibroCloudRelaySensor(coordinator, CLOUD_RELAY))
    entities.extend(recording_sensors(coordinator))
    async_add_entities(entities)


class PetlibroSensor(PetlibroEntity, SensorEntity):
    """A sensor read from the device state."""

    entity_description: PetlibroSensorDescription

    def __init__(
        self, coordinator: PetlibroCoordinator, description: PetlibroSensorDescription
    ) -> None:
        """Set up the sensor."""
        super().__init__(coordinator, description)

    @property
    def native_value(self) -> StateType | datetime:
        """Current value."""
        description = self.entity_description
        if description.local_value_fn is not None:
            return description.local_value_fn(self.coordinator.local_settings)
        return description.value_fn(self.coordinator.data)

    @property
    def last_reset(self) -> datetime | None:
        """Start of the local day for daily counts (state class TOTAL)."""
        if self.entity_description.state_class is SensorStateClass.TOTAL:
            return day_start()
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Extra attributes, if the description defines them."""
        if self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(self.coordinator.data)


class PetlibroCloudRelaySensor(PetlibroEntity, SensorEntity):
    """State of the cloud relay, "off" while it is switched off."""

    @property
    def available(self) -> bool:
        """The relay has a state even while the device is offline."""
        return True

    @property
    def native_value(self) -> str:
        """Relay status."""
        relay = self.coordinator.relay
        return relay.status.value if relay else RELAY_OFF
