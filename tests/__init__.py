"""Tests for the IQtec integration."""

from pytest_homeassistant.common import MockConfigEntry

from custom_components.iqtec.const import DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er


def entity_id(hass: HomeAssistant, domain: str, entry: MockConfigEntry, idx: str) -> str:
    """The entity id Home Assistant gave one of the entry's entities.

    Looked up by unique id, which the integration decides. The entity id is
    Home Assistant's to make up from the device and entity names, and how it
    does so has changed between releases.
    """
    found = er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{entry.entry_id}-{idx}")
    assert found, f"no {domain} entity for {idx}"
    return found
