"""Numbers for numeric settings."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import PetlibroConfigEntry, PetlibroCoordinator
from .descriptions import PetlibroLocalNumberDescription, PetlibroNumberDescription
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
        [
            *(
                PetlibroNumber(coordinator, description)
                for description in coordinator.model.numbers
            ),
            *(
                PetlibroLocalNumber(coordinator, description)
                for description in coordinator.model.local_numbers
            ),
        ]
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


class PetlibroLocalNumber(PetlibroEntity, NumberEntity):
    """A numeric setting kept in Home Assistant, not on the device."""

    entity_description: PetlibroLocalNumberDescription

    def __init__(
        self,
        coordinator: PetlibroCoordinator,
        description: PetlibroLocalNumberDescription,
    ) -> None:
        """Set up the number."""
        super().__init__(coordinator, description)

    @property
    def available(self) -> bool:
        """Always available: the device is not involved."""
        return True

    @property
    def native_value(self) -> float:
        """The saved value, or the default."""
        value = self.coordinator.local_settings.get(self.entity_description.key)
        if not isinstance(value, int | float) or isinstance(value, bool):
            return self.entity_description.default
        return value

    async def async_set_native_value(self, value: float) -> None:
        """Save the new value (whole numbers as int: 21, not 21.0)."""
        self.coordinator.async_set_local_setting(
            self.entity_description.key, int(value) if value.is_integer() else value
        )
