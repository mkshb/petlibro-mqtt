"""Repair issues for a passed filter or cleaning date, with their fix flow."""

from typing import Any

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.components.repairs import repairs_flow_manager
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component

from custom_components.petlibro_mqtt.const import CONF_MODEL, CONF_SERIAL, DOMAIN
from tests.fake_device import answer_commands, commands
from tests.replay import FIXTURE_FOUNTAIN, FOUNTAIN_MODEL, FOUNTAIN_SERIAL, load_capture

SERVICE_POST = f"dl/{FOUNTAIN_MODEL}/{FOUNTAIN_SERIAL}/device/service/post"
# The capture's fountain has 27 Dec: the filter is due on 30 Dec 00:00 local
# time, as the app counts.
FILTER_DUE = "2026-12-29 23:00:00+00:00"


async def _setup(hass: HomeAssistant, replay: bool = True) -> MockConfigEntry:
    await hass.config.async_set_time_zone("Europe/Berlin")
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Dockstream BEEF",
        unique_id=FOUNTAIN_SERIAL,
        data={CONF_MODEL: FOUNTAIN_MODEL, CONF_SERIAL: FOUNTAIN_SERIAL},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    if replay:
        for _, topic, payload in load_capture(FIXTURE_FOUNTAIN):
            async_fire_mqtt_message(hass, topic, payload)
        await hass.async_block_till_done()
    return entry


def _issue(
    hass: HomeAssistant, key: str, entry: MockConfigEntry
) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, f"{key}_{entry.entry_id}")


async def _fix(hass: HomeAssistant, issue_id: str) -> Any:
    """Open the issue's fix flow, as the repairs panel does, and confirm it."""
    assert await async_setup_component(hass, "repairs", {})
    manager = repairs_flow_manager(hass)
    assert manager is not None
    flow = await manager.async_init(DOMAIN, data={"issue_id": issue_id})
    assert flow["step_id"] == "confirm"
    assert flow["description_placeholders"]["name"] == "Dockstream"
    return await manager.async_configure(flow["flow_id"], {})


async def test_filter_due_raises_an_issue_at_the_due_time(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to("2026-12-20 12:00:00+00:00")
    entry = await _setup(hass)
    assert _issue(hass, "filter_due", entry) is None

    freezer.move_to(FILTER_DUE)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    issue = _issue(hass, "filter_due", entry)
    assert issue is not None
    assert issue.is_fixable
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.translation_placeholders == {
        "name": "Dockstream",
        "date": "2026-12-30",
        "days": "14",
    }


async def test_filter_reset_from_the_issue(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Confirming the fix flow resets the filter on the fountain."""
    freezer.move_to("2026-12-31 09:00:00+00:00")
    entry = await _setup(hass)
    issue = _issue(hass, "filter_due", entry)
    assert issue is not None
    sent = answer_commands(hass, mqtt_mock, iter([0]), SERVICE_POST)

    result = await _fix(hass, issue.issue_id)
    assert result["type"] == "create_entry"
    # 14 days from 31 Dec: due on 14 Jan, the fountain gets 11 Jan 00:00.
    assert commands(sent, "ATTR_SET_SERVICE") == [
        {"filterNextReplacementTimestamp": 1799622000000}
    ]
    await hass.async_block_till_done()
    assert _issue(hass, "filter_due", entry) is None


async def test_filter_reset_refused(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A refused reset keeps the issue and says so in the flow."""
    freezer.move_to("2026-12-31 09:00:00+00:00")
    entry = await _setup(hass)
    issue = _issue(hass, "filter_due", entry)
    assert issue is not None
    answer_commands(hass, mqtt_mock, iter([1]), SERVICE_POST)

    result = await _fix(hass, issue.issue_id)
    assert result["type"] == "form"
    assert result["errors"] == {"base": "reset_failed"}
    assert _issue(hass, "filter_due", entry) is not None


async def test_cleaning_reminder_issue(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Kept in Home Assistant: raised and fixed without the fountain."""
    freezer.move_to("2026-12-18 11:00:00+00:00")
    entry = await _setup(hass, replay=False)
    assert _issue(hass, "cleaning_due", entry) is None
    await hass.services.async_call(
        BUTTON_DOMAIN,
        SERVICE_PRESS,
        {ATTR_ENTITY_ID: "button.dockstream_reset_cleaning"},
        blocking=True,
    )
    assert _issue(hass, "cleaning_due", entry) is None

    # 7 days: due on 25 Dec.
    freezer.move_to("2026-12-24 23:00:00+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    issue = _issue(hass, "cleaning_due", entry)
    assert issue is not None
    assert issue.translation_placeholders["days"] == "7"
    published = mqtt_mock.async_publish.call_count

    result = await _fix(hass, issue.issue_id)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert _issue(hass, "cleaning_due", entry) is None
    assert mqtt_mock.async_publish.call_count == published
    assert hass.states.get("sensor.dockstream_cleaning_due").state == (
        "2026-12-31T23:00:00+00:00"
    )


async def test_issues_go_with_the_entry(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to("2026-12-31 09:00:00+00:00")
    entry = await _setup(hass)
    assert _issue(hass, "filter_due", entry) is not None
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert _issue(hass, "filter_due", entry) is None
