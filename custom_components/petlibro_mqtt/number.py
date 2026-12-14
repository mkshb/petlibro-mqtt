"""Numbers for numeric settings."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import PetlibroConfigEntry, PetlibroCoordinator
from .descriptions import PetlibroNumberDescription
from .entity import PetlibroEntity
from .protocol import settings_payload

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PetlibroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the model's numbers."""
    coordinator = entry.runtime_data
    async_add_entities(
        PetlibroNumber(coordinator, description)
        for description in coordinator.model.numbers
    )


class PetlibroNumber(PetlibroEntity, NumberEntity):
    """A numeric setting."""

    entity_description: PetlibroNumberDescription

    def __init__(
        self, coordinator: PetlibroCoordinator, description: PetlibroNumberDescription
    ) -> None:
        """Set up the number."""
        super().__init__(coordinator, description)

    @property
    def native_value(self) -> float | None:
        """Current setting in the shown unit."""
        value = self.coordinator.data.get_field(self.entity_description.field)
        if not isinstance(value, int | float) or isinstance(value, bool):
            return None
        return value / self.entity_description.scale

    async def async_set_native_value(self, value: float) -> None:
        """Send the new value."""
        await self.coordinator.async_set(
            settings_payload(
                self.entity_description.field,
                round(value * self.entity_description.scale),
            )
        )
