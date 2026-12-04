"""Walter PureHome: agente de conversa cujo cérebro roda no add-on PureHome Agent."""
from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .cliente import ClienteWalter
from .const import CONF_TOKEN, CONF_URL

PLATFORMS = [Platform.CONVERSATION]


@dataclass
class DadosWalter:
    cliente: ClienteWalter


type WalterConfigEntry = ConfigEntry[DadosWalter]


async def async_setup_entry(hass: HomeAssistant, entry: WalterConfigEntry) -> bool:
    entry.runtime_data = DadosWalter(ClienteWalter(hass, entry.data[CONF_URL], entry.data[CONF_TOKEN]))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: WalterConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
