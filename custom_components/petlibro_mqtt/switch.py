"""Switches for boolean settings."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import PetlibroConfigEntry, PetlibroCoordinator
from .descriptions import PetlibroSwitchDescription
from .entity import PetlibroEntity
from .protocol import settings_payload

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PetlibroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the model's switches."""
    coordinator = entry.runtime_data
    async_add_entities(
        PetlibroSwitch(coordinator, description)
        for description in coordinator.model.switches
    )


class PetlibroSwitch(PetlibroEntity, SwitchEntity):
    """A boolean setting."""

    entity_description: PetlibroSwitchDescription

    def __init__(
        self, coordinator: PetlibroCoordinator, description: PetlibroSwitchDescription
    ) -> None:
        """Set up the switch."""
        super().__init__(coordinator, description)

    @property
    def is_on(self) -> bool | None:
        """Current setting."""
        if self.entity_description.value_fn is not None:
            return self.entity_description.value_fn(self.coordinator.data)
        value = self.coordinator.data.get_field(self.entity_description.field)
        return value if isinstance(value, bool) else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the setting on."""
        await self.coordinator.async_set(self._payload(True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the setting off."""
        await self.coordinator.async_set(self._payload(False))

    def _payload(self, on: bool) -> dict[str, Any]:
        description = self.entity_description
        if description.payload_fn is not None:
            return description.payload_fn(self.coordinator.data, on)
        return settings_payload(description.field, on)
