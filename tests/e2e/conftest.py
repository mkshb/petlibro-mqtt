"""Fixtures of the end-to-end tests: a real broker and Home Assistant's MQTT."""

from collections.abc import AsyncGenerator, Generator
from unittest.mock import patch

import pytest

pytest.importorskip("amqtt", reason="the end-to-end tests need amqtt")

from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

from homeassistant.components import mqtt  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402

from custom_components.petlibro_mqtt.const import DOMAIN  # noqa: E402
from tests.e2e.harness import LocalBroker  # noqa: E402


@pytest.fixture
async def broker(socket_enabled: None) -> AsyncGenerator[LocalBroker]:
    """The local broker the device and Home Assistant use. Sockets stay
    limited to localhost."""
    local = LocalBroker()
    await local.start()
    yield local
    await local.stop()


@pytest.fixture
def no_yaml() -> Generator[None]:
    """No configuration.yaml in the test config folder: no MQTT YAML items."""
    with patch(
        "homeassistant.components.mqtt.conf_util.async_hass_config_yaml",
        return_value={},
    ):
        yield


@pytest.fixture
async def mqtt_entry(
    hass: HomeAssistant, broker: LocalBroker, no_yaml: None
) -> AsyncGenerator[MockConfigEntry]:
    """Home Assistant's MQTT integration, connected to the local broker."""
    entry = MockConfigEntry(
        domain=mqtt.DOMAIN,
        data={"broker": "127.0.0.1", "port": broker.port},
        # No birth and will messages: after the broker-loss test the birth
        # message would still be on its way while the test ends.
        options={"birth_message": {}, "will_message": {}},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await mqtt.async_wait_for_mqtt_client(hass)
    yield entry
    # Before the broker stops: everything unsubscribes while it is there.
    for loaded in hass.config_entries.async_loaded_entries(DOMAIN):
        await hass.config_entries.async_unload(loaded.entry_id)
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
