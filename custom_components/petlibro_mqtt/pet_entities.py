"""The Pets entry: one Home Assistant device per pet, across all devices.

Since Home Assistant 2026.10 a device belongs to exactly one config entry. A
cat that uses two litter boxes and a fountain must still be one device, so the
pet devices belong to a separate "Pets" entry. It reads the device entries'
data through the hub and shows, per pet:

- per device that knows the pet: that device's pet sensors (from the model's
  `pet_sensors`), named after the device, e.g. "Last visit (Luma)";
- across devices: summaries, e.g. visits today over all litter boxes.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import (
    DeviceEntry,
    DeviceInfo,
    EventDeviceRegistryUpdatedData,
)
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_device_registry_updated_event
from homeassistant.helpers.typing import StateType

from .const import CONF_ENTRY_TYPE, DOMAIN, ENTRY_TYPE_PETS
from .coordinator import PetlibroCoordinator
from .descriptions import PetlibroPetSensorDescription
from .entity import day_start
from .hub import PetlibroHub
from .protocol import Pet

PET_PREFIX = "pet_"


@dataclass(frozen=True, kw_only=True)
class PetSummaryDescription(SensorEntityDescription):
    """A pet sensor combined over every device that knows the pet.

    Takes the values of the devices' pet sensors with `source_key` and
    combines the known ones; unknown if no device has a value.
    """

    source_key: str
    combine: Callable[[list[Any]], StateType | datetime]
    available_offline: bool = False


PET_SUMMARY_SENSORS: tuple[PetSummaryDescription, ...] = (
    PetSummaryDescription(
        key="last_visit",
        translation_key="pet_summary_last_visit",
        device_class=SensorDeviceClass.TIMESTAMP,
        source_key="last_visit",
        combine=max,
        available_offline=True,
    ),
    PetSummaryDescription(
        key="visits_today",
        translation_key="pet_summary_visits_today",
        state_class=SensorStateClass.TOTAL,
        source_key="visits_today",
        combine=sum,
    ),
    PetSummaryDescription(
        key="urinations_today",
        translation_key="pet_summary_urinations_today",
        state_class=SensorStateClass.TOTAL,
        source_key="urinations_today",
        combine=sum,
    ),
    PetSummaryDescription(
        key="defecations_today",
        translation_key="pet_summary_defecations_today",
        state_class=SensorStateClass.TOTAL,
        source_key="defecations_today",
        combine=sum,
    ),
)


def is_pets_entry(entry: ConfigEntry) -> bool:
    """True for the Pets entry, False for a device entry."""
    return entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_PETS


def pet_identifier(pet_id: int) -> tuple[str, str]:
    """Device registry identifier of a pet."""
    return (DOMAIN, f"{PET_PREFIX}{pet_id}")


def pet_id_of(device: DeviceEntry) -> int | None:
    """The pet ID if the device is a pet, else None."""
    for domain, identifier in device.identifiers:
        if domain == DOMAIN and identifier.startswith(PET_PREFIX):
            try:
                return int(identifier.removeprefix(PET_PREFIX))
            except ValueError:
                return None
    return None


def source_unique_id_prefix(pet_id: int, serial: str) -> str:
    """Start of the unique IDs of one device's sensors about one pet."""
    return f"{PET_PREFIX}{pet_id}_{serial}_"


async def async_setup_pet_sensors(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Follow the pets of all devices: add, remove, rename."""
    hub: PetlibroHub = entry.runtime_data
    summaries: set[int] = set()
    sources: set[tuple[int, str]] = set()
    last_seen: list[Any] = [None]

    @callback
    def sync() -> None:
        # The hub reports every device message; only pet lists matter here.
        fingerprint = (
            sorted(
                (coordinator.serial, coordinator.data.pets)
                for coordinator in hub.coordinators.values()
            ),
            hub.all_device_lists_known(),
        )
        if fingerprint == last_seen[0]:
            return
        last_seen[0] = fingerprint
        pets = hub.pets()
        new_entities: list[SensorEntity] = []
        for pet_id, pet in pets.items():
            if pet_id not in summaries:
                summaries.add(pet_id)
                new_entities.extend(
                    PetSummarySensor(hub, description, pet)
                    for description in PET_SUMMARY_SENSORS
                )
        for coordinator in hub.coordinators.values():
            for pet in coordinator.data.pets or ():
                if (pet.id, coordinator.serial) not in sources:
                    sources.add((pet.id, coordinator.serial))
                    new_entities.extend(
                        PetSourceSensor(hub, description, pet, coordinator)
                        for description in coordinator.model.pet_sensors
                    )
        _async_remove_unbound_sources(hass, entry, hub, sources)
        if new_entities:
            async_add_entities(new_entities)
        _async_sync_devices(hass, entry, hub, pets, summaries, sources)

    sync()
    entry.async_on_unload(hub.async_add_listener(sync))


@callback
def _async_remove_entities(
    hass: HomeAssistant, entry: ConfigEntry, prefix: str
) -> None:
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.unique_id.startswith(prefix):
            registry.async_remove(entity.entity_id)


@callback
def _async_remove_unbound_sources(
    hass: HomeAssistant,
    entry: ConfigEntry,
    hub: PetlibroHub,
    sources: set[tuple[int, str]],
) -> None:
    """Remove a device's sensors for pets it no longer has bound.

    Works from the entity registry, so sensors left over from before a
    restart are found too. Devices that are not loaded or have not sent their
    list yet are left alone.
    """
    bound = {
        coordinator.serial: {pet.id for pet in coordinator.data.pets}
        for coordinator in hub.coordinators.values()
        if coordinator.data.pets is not None
    }
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        for serial, pet_ids in bound.items():
            marker = f"_{serial}_"
            if marker not in entity.unique_id:
                continue
            pet_id = _pet_id_of_unique_id(entity.unique_id)
            if pet_id is not None and pet_id not in pet_ids:
                sources.discard((pet_id, serial))
                registry.async_remove(entity.entity_id)


def _pet_id_of_unique_id(unique_id: str) -> int | None:
    head = unique_id.removeprefix(PET_PREFIX).split("_", 1)[0]
    return int(head) if unique_id.startswith(PET_PREFIX) and head.isdigit() else None


@callback
def _async_sync_devices(
    hass: HomeAssistant,
    entry: ConfigEntry,
    hub: PetlibroHub,
    pets: dict[int, Pet],
    summaries: set[int],
    sources: set[tuple[int, str]],
) -> None:
    """Follow renames; remove pets no device knows any more.

    Removing waits until every device entry is loaded and knows its pets, so
    a device that starts late does not cost its pets their history.
    """
    registry = dr.async_get(hass)
    remove_unknown = hub.all_device_lists_known()
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        if (pet_id := pet_id_of(device)) is None:
            continue
        if (pet := pets.get(pet_id)) is not None:
            if device.name != pet.name:
                registry.async_update_device(device.id, name=pet.name)
        elif remove_unknown:
            summaries.discard(pet_id)
            sources.difference_update({s for s in sources if s[0] == pet_id})
            _async_remove_entities(hass, entry, f"{PET_PREFIX}{pet_id}_")
            registry.async_remove_device(device.id)


class PetEntity(SensorEntity):
    """Base for the Pets entry's sensors: on the pet's device, fed by the hub."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    @property
    def last_reset(self) -> datetime | None:
        """Start of the local day for daily counts (state class TOTAL)."""
        if self.entity_description.state_class is SensorStateClass.TOTAL:
            return day_start()
        return None

    def __init__(self, hub: PetlibroHub, pet: Pet) -> None:
        """Set up for one pet."""
        self.hub = hub
        self.pet_id = pet.id
        self._attr_device_info = DeviceInfo(
            identifiers={pet_identifier(pet.id)}, name=pet.name
        )

    async def async_added_to_hass(self) -> None:
        """Follow the hub."""
        self.async_on_remove(self.hub.async_add_listener(self.async_write_ha_state))

    def _pet_in(self, coordinator: PetlibroCoordinator) -> Pet | None:
        for pet in coordinator.data.pets or ():
            if pet.id == self.pet_id:
                return pet
        return None


class PetSourceSensor(PetEntity):
    """One device's sensor about one pet."""

    entity_description: PetlibroPetSensorDescription

    def __init__(
        self,
        hub: PetlibroHub,
        description: PetlibroPetSensorDescription,
        pet: Pet,
        coordinator: PetlibroCoordinator,
    ) -> None:
        """Set up the sensor."""
        super().__init__(hub, pet)
        self.entity_description = description
        self._entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = (
            source_unique_id_prefix(pet.id, coordinator.serial) + description.key
        )
        self._serial = coordinator.serial
        self._device_label = coordinator.display_name
        self._attr_translation_placeholders = {"device": self._device_label}

    async def async_added_to_hass(self) -> None:
        """Also follow renames of the source device."""
        await super().async_added_to_hass()
        if (source := self._source) and (device_id := source[0].device_id):
            self.async_on_remove(
                async_track_device_registry_updated_event(
                    self.hass, device_id, self._async_device_updated
                )
            )

    @callback
    def _async_device_updated(
        self, _event: Event[EventDeviceRegistryUpdatedData]
    ) -> None:
        """The source device was renamed: put the new name into ours."""
        if (source := self._source) is None:
            return
        label = source[0].display_name
        if label == self._device_label:
            return
        self._device_label = label
        self._attr_translation_placeholders = {"device": label}
        key = (
            f"component.{DOMAIN}.entity.sensor."
            f"{self.entity_description.translation_key}.name"
        )
        if self.platform_data and (
            template := self.platform_data.platform_translations.get(key)
        ):
            # The translated name is cached; setting it replaces the cache.
            self._attr_name = template.format(device=label)
        self.async_write_ha_state()

    @property
    def _source(self) -> tuple[PetlibroCoordinator, Pet] | None:
        coordinator = self.hub.coordinators.get(self._entry_id)
        if coordinator is None or (pet := self._pet_in(coordinator)) is None:
            return None
        return coordinator, pet

    @property
    def available(self) -> bool:
        """Available while the device is loaded and knows the pet, and is
        online unless the value stays true offline (the last visit)."""
        source = self._source
        return source is not None and (
            source[0].online or self.entity_description.available_offline
        )

    @property
    def native_value(self) -> StateType | datetime:
        """Current value."""
        if (source := self._source) is None:
            return None
        coordinator, pet = source
        return self.entity_description.value_fn(coordinator.data, pet)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """The litter box this value comes from (its device ID): cards match
        the sensors of one device by it, not by names, which users change."""
        coordinator = self.hub.coordinators.get(self._entry_id)
        if coordinator is None:
            return None
        return {"source_device_id": coordinator.device_id}


class PetSummarySensor(PetEntity):
    """A pet sensor combined over every device that knows the pet."""

    entity_description: PetSummaryDescription

    def __init__(
        self, hub: PetlibroHub, description: PetSummaryDescription, pet: Pet
    ) -> None:
        """Set up the sensor."""
        super().__init__(hub, pet)
        self.entity_description = description
        self._attr_unique_id = f"{PET_PREFIX}{pet.id}_{description.key}"

    @property
    def available(self) -> bool:
        """Available while a device that knows the pet is online (or loaded,
        for values that stay true offline)."""
        sources = list(self.hub.sources(self.pet_id))
        if self.entity_description.available_offline:
            return bool(sources)
        return any(source.online for source in sources)

    @property
    def native_value(self) -> StateType | datetime:
        """Combined value of the devices that have one."""
        values = []
        for coordinator in self.hub.sources(self.pet_id):
            if (pet := self._pet_in(coordinator)) is None:
                continue
            for description in coordinator.model.pet_sensors:
                if description.key != self.entity_description.source_key:
                    continue
                if (value := description.value_fn(coordinator.data, pet)) is not None:
                    values.append(value)
        return self.entity_description.combine(values) if values else None
