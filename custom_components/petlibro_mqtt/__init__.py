"""PETLIBRO devices over the local MQTT broker."""

from __future__ import annotations

import logging

from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.helpers.device_registry import DeviceEntry

from .card import async_setup_cards
from .const import CONF_CLOUD_RELAY, CONF_MODEL, CONF_SERIAL, DOMAIN
from .coordinator import PetlibroCoordinator
from .hub import async_get_hub
from .kalay.stream import CameraStream
from .models import MODELS
from .pet_entities import PET_PREFIX, is_pets_entry, pet_id_of
from .recorder import Recorder
from .recordings_api import async_setup_recordings_api
from .relay import CloudRelay
from .reminders import Reminders
from .repairs import CAMERA_ADDRESS_ISSUE, camera_address_issue_id

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]
PETS_PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up one device, or the Pets entry."""
    await async_setup_cards(hass)
    async_setup_recordings_api(hass)
    hub = async_get_hub(hass)
    if is_pets_entry(entry):
        entry.runtime_data = hub
        await hass.config_entries.async_forward_entry_setups(entry, PETS_PLATFORMS)
        return True

    if entry.data[CONF_MODEL] not in MODELS:
        _LOGGER.error("Unsupported model %s", entry.data[CONF_MODEL])
        return False
    if not await mqtt.async_wait_for_mqtt_client(hass):
        raise ConfigEntryNotReady("MQTT integration is not available")

    coordinator = PetlibroCoordinator(hass, entry)
    await coordinator.async_start()
    entry.runtime_data = coordinator
    entry.async_on_unload(coordinator.async_stop)
    reminders = Reminders(coordinator)
    reminders.async_start()
    entry.async_on_unload(reminders.async_stop)
    if coordinator.model.has_camera:
        stream = CameraStream(
            coordinator.display_name,
            lambda: coordinator.camera_host,
            lambda: coordinator.data.camera_uid,
        )
        coordinator.camera_stream = stream
        entry.async_on_unload(stream.async_stop)
        recorder = Recorder(hass, coordinator)
        coordinator.recorder = recorder
        await recorder.async_start()
        entry.async_on_unload(recorder.async_stop)
        _async_camera_address_issue(hass, entry, coordinator)
    if entry.options.get(CONF_CLOUD_RELAY):
        relay = CloudRelay(
            hass,
            entry,
            coordinator.model.model,
            coordinator.serial,
            coordinator.async_update_listeners,
            coordinator.time_answers,
            coordinator.is_own_state_request,
        )
        coordinator.relay = relay
        await relay.async_start()
        entry.async_on_unload(relay.async_stop)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(hub.async_register(coordinator))
    return True


def _async_camera_address_issue(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: PetlibroCoordinator
) -> None:
    """Without an address the camera stays silent: say so, until one is set.

    The options flow reloads the entry, so the check runs again then.
    """
    issue_id = camera_address_issue_id(entry.entry_id)
    if coordinator.camera_host:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key=CAMERA_ADDRESS_ISSUE,
        translation_placeholders={"name": coordinator.display_name},
        data={"entry_id": entry.entry_id, "kind": CAMERA_ADDRESS_ISSUE},
    )
    entry.async_on_unload(lambda: ir.async_delete_issue(hass, DOMAIN, issue_id))


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a device or the Pets entry."""
    platforms = PETS_PLATFORMS if is_pets_entry(entry) else PLATFORMS
    return await hass.config_entries.async_unload_platforms(entry, platforms)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """A device entry was deleted: drop its sensors from the pets."""
    if is_pets_entry(entry):
        return
    marker = f"_{entry.data[CONF_SERIAL]}_"
    registry = er.async_get(hass)
    for pets_entry in hass.config_entries.async_entries(DOMAIN):
        if not is_pets_entry(pets_entry):
            continue
        for entity in er.async_entries_for_config_entry(registry, pets_entry.entry_id):
            if entity.unique_id.startswith(PET_PREFIX) and marker in entity.unique_id:
                registry.async_remove(entity.entity_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: ConfigEntry, device: DeviceEntry
) -> bool:
    """Allow removing a pet device that no loaded device knows."""
    if not is_pets_entry(entry) or (pet_id := pet_id_of(device)) is None:
        return False
    return pet_id not in async_get_hub(hass).pets()
