"""Time-of-day settings, shown in local time."""

from __future__ import annotations

from datetime import time

from homeassistant.components.time import TimeEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import PetlibroConfigEntry, PetlibroCoordinator
from .descriptions import PetlibroTimeDescription
from .entity import PetlibroEntity
from .protocol.times import time_fields, utc_to_local

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PetlibroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the model's time entities."""
    coordinator = entry.runtime_data
    async_add_entities(
        PetlibroTime(coordinator, description)
        for description in coordinator.model.times
    )


class PetlibroTime(PetlibroEntity, TimeEntity):
    """A time of day the device keeps in UTC."""

    entity_description: PetlibroTimeDescription

    def __init__(
        self, coordinator: PetlibroCoordinator, description: PetlibroTimeDescription
    ) -> None:
        """Set up the time entity."""
        super().__init__(coordinator, description)

    @property
    def native_value(self) -> time | None:
        """The setting in local time, with today's UTC offset."""
        return utc_to_local(
            self.coordinator.data.get_field(self.entity_description.utc_field),
            dt_util.get_default_time_zone(),
            dt_util.now().date(),
        )

    async def async_set_value(self, value: time) -> None:
        """Send local and UTC time, as the app does."""
        description = self.entity_description
        tz = dt_util.get_default_time_zone()
        day = dt_util.now().date()
        fields = time_fields(
            value, tz, day, description.local_field, description.utc_field
        )
        if description.payload_fn is not None:
            await self.coordinator.async_set(
                description.payload_fn(self.coordinator.data, fields, tz, day)
            )
            return
        await self.coordinator.async_set(fields)
