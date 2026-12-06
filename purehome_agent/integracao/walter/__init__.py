"""Walter PureHome: agente de conversa cujo cérebro roda no add-on PureHome Agent."""
from __future__ import annotations

import asyncio
import re
import unicodedata
from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .cliente import ClienteWalter
from .const import CONF_TOKEN, CONF_URL

PLATFORMS = [Platform.CONVERSATION, Platform.STT]


def normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^\w\s]", " ", t).split())


@dataclass
class VozRecente:
    """Último áudio que passou pela entidade \"Walter (voz)\": o texto transcrito e o token da assinatura (a caminho)."""

    texto: str
    tarefa: asyncio.Task
    quando: float


@dataclass
class DadosWalter:
    cliente: ClienteWalter
    voz: VozRecente | None = None


type WalterConfigEntry = ConfigEntry[DadosWalter]


async def async_setup_entry(hass: HomeAssistant, entry: WalterConfigEntry) -> bool:
    entry.runtime_data = DadosWalter(ClienteWalter(hass, entry.data[CONF_URL], entry.data[CONF_TOKEN]))
    entry.async_on_unload(entry.add_update_listener(_opcoes_mudaram))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _opcoes_mudaram(hass: HomeAssistant, entry: WalterConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: WalterConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
