"""Selects for settings with fixed values."""

from __future__ import annotations

import math
from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import PetlibroConfigEntry, PetlibroCoordinator
from .descriptions import PetlibroSelectDescription
from .entity import PetlibroEntity
from .protocol import settings_payload

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PetlibroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the model's selects."""
    coordinator = entry.runtime_data
    async_add_entities(
        PetlibroSelect(coordinator, description)
        for description in coordinator.model.selects
    )


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        return (
            isinstance(a, int | float)
            and isinstance(b, int | float)
            and math.isclose(a, b, abs_tol=1e-6)
        )
    return a == b


class PetlibroSelect(PetlibroEntity, SelectEntity):
    """A setting with fixed values."""

    entity_description: PetlibroSelectDescription

    def __init__(
        self, coordinator: PetlibroCoordinator, description: PetlibroSelectDescription
    ) -> None:
        """Set up the select."""
        super().__init__(coordinator, description)
        self._attr_options = list(description.values)

    @property
    def current_option(self) -> str | None:
        """The option matching the device value, None if it has none."""
        value = self.coordinator.data.get_field(self.entity_description.field)
        for option, device_value in self.entity_description.values.items():
            if _same(value, device_value):
                return option
        return None

    async def async_select_option(self, option: str) -> None:
        """Send the chosen value."""
        description = self.entity_description
        value = description.values[option]
        if description.payload_fn is not None:
            payload = description.payload_fn(
                self.coordinator.data,
                value,
                dt_util.get_default_time_zone(),
                dt_util.now().date(),
            )
        else:
            payload = settings_payload(description.field, value)
        await self.coordinator.async_set(payload)
