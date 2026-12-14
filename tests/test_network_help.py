"""Help with the network setup: repair issues and diagnostics."""

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir

from custom_components.petlibro_mqtt.const import DOMAIN, NETWORK_GUIDE_URL
from custom_components.petlibro_mqtt.diagnostics import (
    async_get_config_entry_diagnostics,
)
from tests.replay import MODEL, SERIAL

HEART_POST = f"dl/{MODEL}/{SERIAL}/device/heart/post"
HEARTBEAT = '{"cmd":"HEARTBEAT","rssi":-47,"wifiType":1,"count":1,"msgId":"x","ts":1}'


async def _advance(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: float
) -> None:
    freezer.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_silent_device_raises_issue(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    config_entry: MockConfigEntry,
    issue_registry: ir.IssueRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    issue_id = f"device_silent_{config_entry.entry_id}"
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    await _advance(hass, freezer, 14)
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None
    await _advance(hass, freezer, 2)
    issue = issue_registry.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.learn_more_url == NETWORK_GUIDE_URL

    # Goes away with the next message.
    async_fire_mqtt_message(hass, HEART_POST, HEARTBEAT)
    await hass.async_block_till_done()
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None

    # Comes back after another silence; removed on unload.
    await _advance(hass, freezer, 16)
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


async def test_diagnostics_show_channels_and_broker(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    async_fire_mqtt_message(hass, HEART_POST, HEARTBEAT)
    await hass.async_block_till_done()
    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)
    assert list(diagnostics["last_message"]) == ["heart"]
    assert set(diagnostics["broker"]) == {"host", "port"}


async def test_manual_setup_links_guide(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    assert result["description_placeholders"] == {"guide_url": NETWORK_GUIDE_URL}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "manual"}
    )
    assert result["description_placeholders"] == {"guide_url": NETWORK_GUIDE_URL}
