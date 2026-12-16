"""Base entity."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import PetlibroCoordinator


class PetlibroEntity(CoordinatorEntity[PetlibroCoordinator]):
    """An entity of one PETLIBRO device."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: PetlibroCoordinator, description: EntityDescription
    ) -> None:
        """Set up the entity."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.serial}_{description.key}"
        model = coordinator.model
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.serial)},
            manufacturer=MANUFACTURER,
            model=model.name,
            model_id=model.model,
            name=coordinator.device_name,
            serial_number=coordinator.serial,
            sw_version=coordinator.data.firmware,
            hw_version=coordinator.data.hardware,
        )

    @property
    def available(self) -> bool:
        """Unavailable while the device is offline, except values that stay
        true then (a past event, a date)."""
        return self.coordinator.online or getattr(
            self.entity_description, "available_offline", False
        )
