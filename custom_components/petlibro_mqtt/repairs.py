"""Fix flows for repair issues: a passed due date is reset from the issue."""

from __future__ import annotations

from typing import Any

from homeassistant import data_entry_flow
from homeassistant.components.repairs import RepairsFlow
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .coordinator import PetlibroCoordinator
from .descriptions import PetlibroReminderDescription
from .reminders import interval_days


class ReminderResetFlow(RepairsFlow):
    """Confirm that the filter was changed (or the fountain cleaned)."""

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
        placeholders = {
            "name": coordinator.display_name,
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


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    """The fix flow of a reminder issue."""
    data = data or {}
    return ReminderResetFlow(str(data.get("entry_id")), str(data.get("reminder")))
