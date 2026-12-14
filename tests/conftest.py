"""Shared fixtures."""

from collections.abc import Generator

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant

from custom_components.petlibro_mqtt.const import CONF_MODEL, CONF_SERIAL, DOMAIN
from tests.replay import MODEL, SERIAL


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(
    enable_custom_integrations: None,
) -> Generator[None]:
    """Load the integration from custom_components in every test."""
    yield


@pytest.fixture
def expected_lingering_timers() -> bool:
    """The MQTT test client leaves its periodic housekeeping timer behind."""
    return True


@pytest.fixture
def config_entry(hass: HomeAssistant) -> MockConfigEntry:
    """A config entry for the Luma of the capture."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Luma BEEF",
        unique_id=SERIAL,
        data={CONF_MODEL: MODEL, CONF_SERIAL: SERIAL},
    )
    entry.add_to_hass(hass)
    return entry
