"""Ship the dashboard cards with the integration.

The cards in ``frontend/`` (built from ``frontend-src/`` in the repository)
are served under ``/petlibro_mqtt/frontend/`` and added as frontend modules
once per Home Assistant start, so no dashboard resource is needed.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

CARD_DIR = Path(__file__).parent / "frontend"
URL_BASE = f"/{DOMAIN}/frontend"
CARDS = (
    "petlibro-mqtt-luma-card.js",
    "petlibro-mqtt-visits-card.js",
    "petlibro-mqtt-pet-card.js",
    "petlibro-mqtt-fountain-card.js",
)
_DATA_KEY = f"{DOMAIN}_cards_registered"


async def async_setup_cards(hass: HomeAssistant) -> None:
    """Serve the cards and register them as frontend modules (once)."""
    if hass.data.get(_DATA_KEY):
        return
    hass.data[_DATA_KEY] = True
    if hass.http is None:
        _LOGGER.debug("HTTP not loaded, PETLIBRO cards not served")
        return
    await hass.http.async_register_static_paths(
        [StaticPathConfig(URL_BASE, str(CARD_DIR), cache_headers=True)]
    )
    if "frontend" not in hass.config.components:
        _LOGGER.debug("Frontend not loaded, PETLIBRO cards not registered")
        return
    from homeassistant.components.frontend import add_extra_js_url

    for card in CARDS:
        # Served with long cache headers: version the URL with the content,
        # so a changed card is loaded even within one integration version.
        digest = await hass.async_add_executor_job(_digest, CARD_DIR / card)
        add_extra_js_url(hass, f"{URL_BASE}/{card}?v={digest}")


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]
