"""Buttons that send commands."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import PetlibroConfigEntry, PetlibroCoordinator
from .descriptions import PetlibroButtonDescription
from .entity import PetlibroEntity
from .recording_entities import recording_buttons

# No platform-wide queue: a cancel must not wait behind a running press.
# The coordinator runs start actions one at a time itself.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PetlibroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the model's buttons."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            *(
                PetlibroButton(coordinator, description)
                for description in coordinator.model.buttons
            ),
            *recording_buttons(coordinator),
        ]
    )


class PetlibroButton(PetlibroEntity, ButtonEntity):
    """Sends a command when pressed."""

    entity_description: PetlibroButtonDescription

    def __init__(
        self, coordinator: PetlibroCoordinator, description: PetlibroButtonDescription
    ) -> None:
        """Set up the button."""
        super().__init__(coordinator, description)

    async def async_press(self) -> None:
        """Send the command and wait for the device's answer."""
        await self.entity_description.press_fn(self.coordinator)
