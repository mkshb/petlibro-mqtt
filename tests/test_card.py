"""The Luma card shipped with the integration."""

import json
from pathlib import Path
import re
from unittest.mock import AsyncMock, Mock, patch

from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

from homeassistant.core import HomeAssistant

from custom_components.petlibro_mqtt import card
from custom_components.petlibro_mqtt.const import DOMAIN

COMPONENT = Path(card.__file__).parent
CARD_JS = COMPONENT / "frontend" / "petlibro-mqtt-luma-card.js"
# The card's source; the shipped file is built from it (frontend-src/).
CARD_TS = COMPONENT.parents[1] / "frontend-src" / "src" / "petlibro-mqtt-luma-card.ts"


def _card_roles() -> dict[str, tuple[str, str]]:
    source = CARD_TS.read_text(encoding="utf-8")
    block = source.split("const ROLES = {", 1)[1].split("};", 1)[0]
    return {
        role: (domain, key)
        for role, domain, key in re.findall(r'(\w+): \["(\w+)", "(\w+)"\]', block)
    }


def test_card_roles_match_entities() -> None:
    """Every entity the card looks for exists under that translation key."""
    entities = json.loads((COMPONENT / "translations" / "en.json").read_text())[
        "entity"
    ]
    roles = _card_roles()
    assert len(roles) > 40
    missing = [
        f"{domain}:{key}"
        for domain, key in roles.values()
        if key not in entities.get(domain, {})
    ]
    assert not missing


async def test_card_served_once(hass: HomeAssistant) -> None:
    register = AsyncMock()
    hass.http = Mock(async_register_static_paths=register)
    await card.async_setup_cards(hass)
    await card.async_setup_cards(hass)
    register.assert_awaited_once()
    (path_config,) = register.await_args.args[0]
    assert path_config.url_path == f"/{DOMAIN}/frontend"
    assert Path(path_config.path) == CARD_JS.parent


async def test_card_added_to_frontend(hass: HomeAssistant) -> None:
    hass.config.components.add("frontend")
    hass.http = Mock(async_register_static_paths=AsyncMock())
    with patch(
        "homeassistant.components.frontend.add_extra_js_url"
    ) as add_extra_js_url:
        await card.async_setup_cards(hass)
    urls = [call.args[1] for call in add_extra_js_url.call_args_list]
    assert len(urls) == 3
    for name, url in zip(("luma", "visits", "pet"), urls, strict=True):
        assert re.fullmatch(
            rf"/{DOMAIN}/frontend/petlibro-mqtt-{name}-card\.js\?v=[0-9a-f]{{12}}",
            url,
        )


async def test_card_skipped_without_http(hass: HomeAssistant) -> None:
    hass.http = None
    await card.async_setup_cards(hass)
    assert hass.data[f"{DOMAIN}_cards_registered"]


async def test_setup_entry_registers_card(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    with patch(
        "custom_components.petlibro_mqtt.async_setup_cards", AsyncMock()
    ) as setup_cards:
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
    setup_cards.assert_awaited_once_with(hass)


def test_card_tabs_use_known_roles() -> None:
    """Every row of the settings tabs names a role the card maps."""
    source = CARD_TS.read_text(encoding="utf-8")
    tabs = re.split(r"const TABS\b[^=]*= \{", source, maxsplit=1)[1].split("\n};", 1)[0]
    rows = re.findall(r'\["(\w+)", "(?:toggle|select|number|time)"', tabs)
    assert len(rows) > 25
    assert set(rows) <= set(_card_roles())
    assert len(rows) == len(set(rows))
