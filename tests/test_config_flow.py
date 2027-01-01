"""Config flow tests."""

from collections.abc import Generator
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.mqtt import MqttServiceInfo

from custom_components.petlibro_mqtt.const import (
    CONF_ADVANCED,
    CONF_CLOUD_HOST,
    CONF_CLOUD_KEY_PINS,
    CONF_CLOUD_RELAY,
    CONF_DEVICE_PASSWORD,
    CONF_DEVICE_USERNAME,
    CONF_MODEL,
    CONF_RECORD_ALL,
    CONF_RECORD_VISITS,
    CONF_RECORDING,
    CONF_RECORDING_FOLDER,
    CONF_RECORDING_KEEP_DAYS,
    CONF_RECORDING_MAX_GB,
    CONF_SERIAL,
    DOMAIN,
)
from tests.replay import MODEL, SERIAL


@pytest.fixture(autouse=True)
def mock_setup_entry() -> Generator[None]:
    """Do not set up the entry the flow creates."""
    with patch("custom_components.petlibro_mqtt.async_setup_entry", return_value=True):
        yield


HEARTBEAT = b'{"cmd":"HEARTBEAT","rssi":-47,"wifiType":1,"count":1,"msgId":"x","ts":1}'


def _discovery(topic: str) -> MqttServiceInfo:
    return MqttServiceInfo(
        topic=topic,
        payload=HEARTBEAT,
        qos=0,
        retain=False,
        subscribed_topic="dl/+/+/device/heart/post",
        timestamp=0,
    )


async def test_discovery(hass: HomeAssistant, mqtt_mock: MqttMockHAClient) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_MQTT},
        data=_discovery(f"dl/{MODEL}/{SERIAL}/device/heart/post"),
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Luma BEEF"
    assert result["data"] == {CONF_MODEL: MODEL, CONF_SERIAL: SERIAL}
    assert result["result"].unique_id == SERIAL


async def test_discovery_by_time_request(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    """A Luma nobody answers sends no heartbeat, only its time request."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_MQTT},
        data=_discovery(f"dl/{MODEL}/{SERIAL}/device/ntp/post"),
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"


async def test_discovery_unsupported_model(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_MQTT},
        data=_discovery(f"dl/PLAF999/{SERIAL}/device/heart/post"),
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_discovery_invalid_topic(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_MQTT},
        data=_discovery(f"dl/{MODEL}/{SERIAL}/device/heart/sub"),
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "invalid_discovery_info"


async def test_discovery_already_configured(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_MQTT},
        data=_discovery(f"dl/{MODEL}/{SERIAL}/device/heart/post"),
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def _manual(hass: HomeAssistant) -> dict:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["manual", "capture"]
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "manual"}
    )


async def test_user(hass: HomeAssistant, mqtt_mock: MqttMockHAClient) -> None:
    result = await _manual(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "manual"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_MODEL: MODEL, CONF_SERIAL: "bad serial!"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_SERIAL: "invalid_serial"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_MODEL: MODEL, CONF_SERIAL: f" {SERIAL.lower()} "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_MODEL: MODEL, CONF_SERIAL: SERIAL}


async def test_user_already_configured(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    result = await _manual(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_MODEL: MODEL, CONF_SERIAL: SERIAL}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_user_without_mqtt(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "mqtt_not_available"


async def test_options_relay_needs_credentials(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_CLOUD_RELAY: True,
            CONF_DEVICE_USERNAME: " ",
            CONF_RECORDING: {},
            CONF_ADVANCED: {},
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "credentials_required"}


async def test_options_relay_saved(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_CLOUD_RELAY: True,
            CONF_DEVICE_USERNAME: " user ",
            CONF_DEVICE_PASSWORD: "pass",
            CONF_RECORDING: {},
            CONF_ADVANCED: {CONF_CLOUD_HOST: "", CONF_CLOUD_KEY_PINS: "pin"},
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == {
        CONF_CLOUD_RELAY: True,
        CONF_DEVICE_USERNAME: "user",
        CONF_DEVICE_PASSWORD: "pass",
        CONF_RECORDING: RECORDING_DEFAULTS,
        CONF_ADVANCED: {CONF_CLOUD_KEY_PINS: "pin"},
    }


async def test_options_relay_off_without_credentials(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_CLOUD_RELAY: False, CONF_RECORDING: {}, CONF_ADVANCED: {}},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == {
        CONF_CLOUD_RELAY: False,
        CONF_RECORDING: RECORDING_DEFAULTS,
        CONF_ADVANCED: {},
    }


RECORDING_DEFAULTS = {
    CONF_RECORD_VISITS: False,
    CONF_RECORD_ALL: False,
    CONF_RECORDING_KEEP_DAYS: 30,
    CONF_RECORDING_MAX_GB: 0,
}


async def test_options_recording(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    hass.config.media_dirs = {"local": "/media"}
    hass.config.allowlist_external_dirs = {"/media"}
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["description_placeholders"]["default_folder"] == "/media/petlibro"
    recording = {
        CONF_RECORD_VISITS: True,
        CONF_RECORDING_FOLDER: "/etc/petlibro",
        CONF_RECORD_ALL: True,
        CONF_RECORDING_KEEP_DAYS: 7,
        CONF_RECORDING_MAX_GB: 2.5,
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_CLOUD_RELAY: False, CONF_RECORDING: recording, CONF_ADVANCED: {}},
    )
    assert result["errors"] == {"base": "folder_not_allowed"}
    recording[CONF_RECORDING_FOLDER] = " /media/nas/cats "
    # The NAS is not mounted: refused before the first visit fails.
    with patch(
        "custom_components.petlibro_mqtt.config_flow._writable", return_value=False
    ):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {CONF_CLOUD_RELAY: False, CONF_RECORDING: recording, CONF_ADVANCED: {}},
        )
    assert result["errors"] == {"base": "folder_not_writable"}
    with patch(
        "custom_components.petlibro_mqtt.config_flow._writable", return_value=True
    ):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {CONF_CLOUD_RELAY: False, CONF_RECORDING: recording, CONF_ADVANCED: {}},
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options[CONF_RECORDING] == {
        **recording,
        CONF_RECORDING_FOLDER: "/media/nas/cats",
    }


def test_writable_folder(tmp_path) -> None:
    from custom_components.petlibro_mqtt.config_flow import _writable  # noqa: PLC0415

    assert _writable(str(tmp_path / "new" / "folder"))
    assert list((tmp_path / "new" / "folder").iterdir()) == []
    blocked = tmp_path / "file"
    blocked.write_text("not a folder")
    assert not _writable(str(blocked / "sub"))


async def test_reauth_saves_the_new_login(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Luma BEEF",
        unique_id=SERIAL,
        data={CONF_MODEL: MODEL, CONF_SERIAL: SERIAL},
        options={
            CONF_CLOUD_RELAY: True,
            CONF_DEVICE_USERNAME: "old-user",
            CONF_DEVICE_PASSWORD: "old-pass",
        },
    )
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_DEVICE_USERNAME: "new-user", CONF_DEVICE_PASSWORD: " "},
    )
    assert result["errors"] == {"base": "credentials_required"}
    with patch("custom_components.petlibro_mqtt.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_DEVICE_USERNAME: "new-user", CONF_DEVICE_PASSWORD: "new-pass"},
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.options[CONF_DEVICE_USERNAME] == "new-user"
    assert entry.options[CONF_DEVICE_PASSWORD] == "new-pass"
    assert entry.options[CONF_CLOUD_RELAY] is True
