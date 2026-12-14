"""State shared by all config entries of the integration.

Every PETLIBRO device has its own config entry. A few things span devices:

- pets: the same cat can use several devices; the "Pets" entry shows one
  Home Assistant device per pet with data from every device that knows it;
- the cloud's broadcast to all devices of a model: with several cloud relays
  it arrives once per relay but must reach the local broker only once.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from typing import TYPE_CHECKING

from homeassistant.config_entries import SOURCE_INTEGRATION_DISCOVERY
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import discovery_flow

from .const import CONF_ENTRY_TYPE, DOMAIN, ENTRY_TYPE_PETS
from .protocol import Pet

# Broadcasts are rare; remember the last few to drop the copies other relays
# receive.
_BROADCAST_MEMORY = 64

if TYPE_CHECKING:
    from .coordinator import PetlibroCoordinator


class PetlibroHub:
    """Registry of the loaded device coordinators, plus shared helpers."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Create the hub (once per Home Assistant instance)."""
        self.hass = hass
        self.coordinators: dict[str, PetlibroCoordinator] = {}
        self._listeners: list[Callable[[], None]] = []
        self._unsubscribe: dict[str, CALLBACK_TYPE] = {}
        self._broadcasts: OrderedDict[tuple[str, bytes], None] = OrderedDict()

    @callback
    def async_register(self, coordinator: PetlibroCoordinator) -> CALLBACK_TYPE:
        """Add a device coordinator. Returns the function that removes it."""
        entry_id = coordinator.config_entry.entry_id
        self.coordinators[entry_id] = coordinator
        self._unsubscribe[entry_id] = coordinator.async_add_listener(
            self._async_coordinator_updated
        )
        self._async_coordinator_updated()

        @callback
        def unregister() -> None:
            self.coordinators.pop(entry_id, None)
            if unsubscribe := self._unsubscribe.pop(entry_id, None):
                unsubscribe()
            self._async_notify()

        return unregister

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call listener when any device's data changes."""
        self._listeners.append(listener)

        @callback
        def remove() -> None:
            self._listeners.remove(listener)

        return remove

    @callback
    def _async_coordinator_updated(self) -> None:
        if any(c.data.pets for c in self.coordinators.values()):
            self._async_offer_pets_entry()
        self._async_notify()

    @callback
    def _async_notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    @callback
    def _async_offer_pets_entry(self) -> None:
        """Offer the Pets entry once a device knows a pet.

        A discovery flow: the user confirms once, and can ignore it.
        """
        for entry in self.hass.config_entries.async_entries(
            DOMAIN, include_ignore=True, include_disabled=True
        ):
            if entry.unique_id == ENTRY_TYPE_PETS:
                return
        discovery_flow.async_create_flow(
            self.hass,
            DOMAIN,
            context={"source": SOURCE_INTEGRATION_DISCOVERY},
            data={CONF_ENTRY_TYPE: ENTRY_TYPE_PETS},
        )

    def pets(self) -> dict[int, Pet]:
        """Every pet any loaded device knows, by ID."""
        pets: dict[int, Pet] = {}
        for coordinator in self.coordinators.values():
            for pet in coordinator.data.pets or ():
                pets.setdefault(pet.id, pet)
        return pets

    def sources(self, pet_id: int) -> list[PetlibroCoordinator]:
        """The loaded devices that have this pet bound."""
        return [
            coordinator
            for coordinator in self.coordinators.values()
            if any(pet.id == pet_id for pet in coordinator.data.pets or ())
        ]

    def all_device_lists_known(self) -> bool:
        """True if every enabled device entry is loaded and knows its pets.

        Only then may a pet that no device knows be removed: a device that
        has not started yet must not cost its pets their history.
        """
        for entry in self.hass.config_entries.async_entries(
            DOMAIN, include_ignore=False, include_disabled=False
        ):
            if entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_PETS:
                continue
            coordinator = self.coordinators.get(entry.entry_id)
            if coordinator is None or coordinator.data.pets is None:
                return False
        return True

    def is_new_broadcast(self, topic: str, payload: bytes) -> bool:
        """True the first time a cloud broadcast is seen (across all relays).

        Every relay of the model gets the same message from the cloud; its
        payload (with msgId and timestamp) is the same, so topic plus payload
        identifies it.
        """
        key = (topic, payload)
        if key in self._broadcasts:
            return False
        self._broadcasts[key] = None
        while len(self._broadcasts) > _BROADCAST_MEMORY:
            self._broadcasts.popitem(last=False)
        return True


@callback
def async_get_hub(hass: HomeAssistant) -> PetlibroHub:
    """The hub, created on first use."""
    hub: PetlibroHub | None = hass.data.get(DOMAIN)
    if hub is None:
        hub = hass.data[DOMAIN] = PetlibroHub(hass)
    return hub
