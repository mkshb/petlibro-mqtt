"""Base entity."""

from __future__ import annotations

from datetime import datetime

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN, MANUFACTURER
from .coordinator import PetlibroCoordinator


def day_start() -> datetime:
    """Start of the local day: when the counts "today" started.

    Daily counts can go down within a day (late findings correct them, an
    unassigned visit is taken back), so they are state class TOTAL with this
    last_reset, not TOTAL_INCREASING (where any drop counts as a new cycle
    and its value is added again).
    """
    return dt_util.start_of_local_day()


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
