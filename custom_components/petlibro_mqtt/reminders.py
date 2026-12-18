"""Repair issues for due dates that have passed (the fountain's filter)."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .descriptions import PetlibroReminderDescription

if TYPE_CHECKING:
    from .coordinator import PetlibroCoordinator


def issue_id(entry_id: str, reminder: PetlibroReminderDescription) -> str:
    """One issue per device and reminder."""
    return f"{reminder.key}_{entry_id}"


def interval_days(
    coordinator: PetlibroCoordinator, reminder: PetlibroReminderDescription
) -> int:
    """The interval kept in Home Assistant, or its default."""
    days = coordinator.local_settings.get(reminder.interval_key)
    if isinstance(days, int | float) and not isinstance(days, bool):
        return int(days)
    return reminder.default_interval


class Reminders:
    """Raises an issue once a due date has passed, drops it after a reset.

    Checked whenever the state or a local setting changes, and at the next
    due date.
    """

    def __init__(self, coordinator: PetlibroCoordinator) -> None:
        """Set up for one device."""
        self._coordinator = coordinator
        self._entry_id = coordinator.config_entry.entry_id
        self._raised: dict[str, dict[str, str]] = {}
        self._remove_listener: CALLBACK_TYPE | None = None
        self._cancel_timer: CALLBACK_TYPE | None = None

    @callback
    def async_start(self) -> None:
        """Check now and after every change."""
        if not self._coordinator.model.reminders:
            return
        self._remove_listener = self._coordinator.async_add_listener(self._async_check)
        self._async_check()

    @callback
    def async_stop(self) -> None:
        """Stop checking and drop the issues; a new start raises them again."""
        if self._remove_listener:
            self._remove_listener()
            self._remove_listener = None
        if self._cancel_timer:
            self._cancel_timer()
            self._cancel_timer = None
        for reminder in self._coordinator.model.reminders:
            ir.async_delete_issue(
                self._coordinator.hass, DOMAIN, issue_id(self._entry_id, reminder)
            )
        self._raised.clear()

    @callback
    def _async_check(self, _now: datetime | None = None) -> None:
        coordinator = self._coordinator
        hass = coordinator.hass
        now = dt_util.utcnow()
        next_due: datetime | None = None
        for reminder in coordinator.model.reminders:
            due = reminder.due_fn(coordinator)
            key = issue_id(self._entry_id, reminder)
            if due is None or due > now:
                if due is not None and (next_due is None or due < next_due):
                    next_due = due
                if self._raised.pop(key, None) is not None:
                    ir.async_delete_issue(hass, DOMAIN, key)
                continue
            placeholders = {
                "name": coordinator.display_name,
                "date": dt_util.as_local(due).date().isoformat(),
                "days": str(interval_days(coordinator, reminder)),
            }
            if self._raised.get(key) == placeholders:
                continue
            self._raised[key] = placeholders
            ir.async_create_issue(
                hass,
                DOMAIN,
                key,
                is_fixable=True,
                is_persistent=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=reminder.key,
                translation_placeholders=placeholders,
                data={"entry_id": self._entry_id, "reminder": reminder.key},
            )
        if self._cancel_timer:
            self._cancel_timer()
            self._cancel_timer = None
        if next_due is not None:
            self._cancel_timer = async_track_point_in_utc_time(
                hass, self._async_due, next_due
            )

    @callback
    def _async_due(self, now: datetime) -> None:
        self._cancel_timer = None
        self._async_check()
