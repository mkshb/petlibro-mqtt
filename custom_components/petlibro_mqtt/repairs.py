"""Fix flows for repair issues: a passed due date is reset from the issue,
a missing camera address is entered there."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import data_entry_flow
from homeassistant.components.repairs import RepairsFlow
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .const import CONF_CAMERA_HOST
from .coordinator import PetlibroCoordinator
from .descriptions import PetlibroReminderDescription
from .reminders import interval_days

CAMERA_ADDRESS_ISSUE = "camera_address_missing"


def camera_address_issue_id(entry_id: str) -> str:
    """The issue of one device without a camera address."""
    return f"{CAMERA_ADDRESS_ISSUE}_{entry_id}"


class ReminderResetFlow(RepairsFlow):
    """Confirm that the filter was changed."""

    def __init__(self, entry_id: str, reminder: str) -> None:
        """Set up for one device and reminder."""
        self._entry_id = entry_id
        self._reminder = reminder

    def _target(
        self,
    ) -> tuple[PetlibroCoordinator, PetlibroReminderDescription] | None:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or entry.state is not ConfigEntryState.LOADED:
            return None
        coordinator: PetlibroCoordinator = entry.runtime_data
        for reminder in coordinator.model.reminders:
            if reminder.key == self._reminder:
                return coordinator, reminder
        return None

    async def async_step_init(
        self, user_input: dict[str, str] | None = None
    ) -> data_entry_flow.FlowResult:
        """Start with the confirmation."""
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> data_entry_flow.FlowResult:
        """Reset the due date once confirmed."""
        target = self._target()
        if target is None:
            return self.async_abort(reason="not_loaded")
        coordinator, reminder = target
        due = reminder.due_fn(coordinator)
        placeholders = {
            "name": coordinator.display_name,
            "date": dt_util.as_local(due).date().isoformat() if due else "?",
            "days": str(interval_days(coordinator, reminder)),
        }
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                await reminder.reset_fn(coordinator)
            except HomeAssistantError:
                errors["base"] = "reset_failed"
            else:
                return self.async_create_entry(data={})
        return self.async_show_form(
            step_id="confirm",
            description_placeholders=placeholders,
            errors=errors,
        )


class CameraAddressFlow(RepairsFlow):
    """Enter the device's address for its camera."""

    def __init__(self, entry_id: str) -> None:
        """Set up for one device."""
        self._entry_id = entry_id

    def _entry(self) -> ConfigEntry | None:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or entry.state is not ConfigEntryState.LOADED:
            return None
        return entry

    async def async_step_init(
        self, user_input: dict[str, str] | None = None
    ) -> data_entry_flow.FlowResult:
        """Ask for the address; save it in the options and reload."""
        entry = self._entry()
        if entry is None:
            return self.async_abort(reason="not_loaded")
        coordinator: PetlibroCoordinator = entry.runtime_data
        errors: dict[str, str] = {}
        if user_input is not None:
            host = str(user_input.get(CONF_CAMERA_HOST, "")).strip()
            if host:
                self.hass.config_entries.async_update_entry(
                    entry, options={**entry.options, CONF_CAMERA_HOST: host}
                )
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return self.async_create_entry(data={})
            errors["base"] = "address_required"
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({vol.Required(CONF_CAMERA_HOST): str}),
            description_placeholders={"name": coordinator.display_name},
            errors=errors,
        )


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    """The fix flow of a reminder or camera address issue."""
    data = data or {}
    if data.get("kind") == CAMERA_ADDRESS_ISSUE:
        return CameraAddressFlow(str(data.get("entry_id")))
    return ReminderResetFlow(str(data.get("entry_id")), str(data.get("reminder")))
