"""Walter PureHome: agente de conversa cujo cérebro roda no add-on PureHome Agent."""
from __future__ import annotations

import asyncio
import re
import unicodedata
from dataclasses import dataclass

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import youtube
from .cliente import ClienteWalter
from .const import CONF_TOKEN, CONF_URL, DOMAIN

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
    if not hass.services.has_service(DOMAIN, "buscar_youtube"):
        hass.services.async_register(DOMAIN, "buscar_youtube", _buscar_youtube, schema=ESQUEMA_BUSCA,
                                     supports_response=SupportsResponse.ONLY)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


ESQUEMA_BUSCA = vol.Schema({
    vol.Required("termo"): vol.All(cv.string, vol.Length(min=1, max=200)),
    vol.Optional("limite", default=8): vol.All(vol.Coerce(int), vol.Range(min=1, max=20)),
})


async def _buscar_youtube(call: ServiceCall) -> ServiceResponse:
    """Cartão do telão: lista de vídeos do YouTube para o termo (sem chave de API)."""
    try:
        videos = await youtube.buscar(async_get_clientsession(call.hass), call.data["termo"], call.data["limite"])
    except youtube.ErroBusca as e:
        raise HomeAssistantError(f"Busca do YouTube: {e}") from e
    return {"videos": videos}


async def _opcoes_mudaram(hass: HomeAssistant, entry: WalterConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: WalterConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
