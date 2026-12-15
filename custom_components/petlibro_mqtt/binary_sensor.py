"""Binary sensors."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import PetlibroConfigEntry, PetlibroCoordinator
from .descriptions import PetlibroBinarySensorDescription
from .entity import PetlibroEntity
from .recording_entities import recording_binary_sensors

PARALLEL_UPDATES = 0

ONLINE_DESCRIPTION = BinarySensorEntityDescription(
    key="online",
    device_class=BinarySensorDeviceClass.CONNECTIVITY,
    entity_category=EntityCategory.DIAGNOSTIC,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PetlibroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the model's binary sensors and the connectivity sensor."""
    coordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = [
        PetlibroOnlineSensor(coordinator, ONLINE_DESCRIPTION)
    ]
    entities.extend(
        PetlibroBinarySensor(coordinator, description)
        for description in coordinator.model.binary_sensors
    )
    entities.extend(recording_binary_sensors(coordinator))
    async_add_entities(entities)


class PetlibroBinarySensor(PetlibroEntity, BinarySensorEntity):
    """A binary sensor read from the device state."""

    entity_description: PetlibroBinarySensorDescription

    def __init__(
        self,
        coordinator: PetlibroCoordinator,
        description: PetlibroBinarySensorDescription,
    ) -> None:
        """Set up the binary sensor."""
        super().__init__(coordinator, description)

    @property
    def is_on(self) -> bool | None:
        """Current value."""
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Extra attributes, if the description defines them."""
        if self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(self.coordinator.data)


class PetlibroOnlineSensor(PetlibroEntity, BinarySensorEntity):
    """Whether the device was heard from recently. Always available."""

    @property
    def available(self) -> bool:
        """Always available, it reports the connection itself."""
        return True

    @property
    def is_on(self) -> bool:
        """True while the device is online."""
        return self.coordinator.online
