"""Cliente HTTP do add-on (servidor interno do PureHome Agent)."""
from __future__ import annotations

import asyncio
import base64
from typing import Any

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import TIMEOUT_NUVEM_S, TIMEOUT_S


class ErroConexao(Exception):
    """Add-on fora do ar ou resposta inválida."""


class ErroAutenticacao(Exception):
    """Token recusado."""


class ClienteWalter:
    def __init__(self, hass: HomeAssistant, url: str, token: str) -> None:
        self._session = async_get_clientsession(hass)
        self.url = url.rstrip("/")
        self._token = token

    async def _req(self, metodo: str, caminho: str, corpo: dict[str, Any] | None = None,
                   timeout: float = TIMEOUT_S) -> dict[str, Any]:
        try:
            async with self._session.request(
                metodo, f"{self.url}{caminho}", json=corpo,
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                if resp.status == 401:
                    raise ErroAutenticacao
                if resp.status >= 400:
                    raise ErroConexao(f"HTTP {resp.status}")
                dados = await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            raise ErroConexao(str(e) or type(e).__name__) from e
        if not isinstance(dados, dict):
            raise ErroConexao("resposta inválida")
        return dados

    async def saude(self) -> dict[str, Any]:
        return await self._req("GET", "/v1/saude")

    async def conversar(self, conversa_id: str, texto: str, ferramentas: list[dict[str, Any]], prompt_ha: str,
                        usuario: dict[str, Any] | None = None, dispositivo: dict[str, Any] | None = None,
                        voz_token: str | None = None) -> dict[str, Any]:
        return await self._req("POST", "/v1/conversa", {
            "conversa_id": conversa_id, "texto": texto, "ferramentas": ferramentas, "prompt_ha": prompt_ha,
            "usuario": usuario, "dispositivo": dispositivo, "voz_token": voz_token,
        })

    async def voz_audio(self, audio: bytes, taxa: int, canais: int) -> str | None:
        """Cópia do áudio do pedido -> token da assinatura de voz (None se o reconhecimento estiver desligado)."""
        r = await self._req("POST", "/v1/voz/audio", {"audio": base64.b64encode(audio).decode(), "taxa": taxa,
                                                      "canais": canais})
        return str(r.get("token") or "") or None

    async def voz_texto(self, audio: bytes, taxa: int, canais: int) -> str:
        """Fala na nuvem (1.9.0): áudio PCM do pedido -> texto. Qualquer falha vira ErroConexao."""
        r = await self._req("POST", "/v1/voz/texto", {"audio": base64.b64encode(audio).decode(), "taxa": taxa,
                                                      "canais": canais}, timeout=TIMEOUT_NUVEM_S)
        return str(r.get("texto") or "").strip()

    async def continuar(self, rodada: str, resultados: list[dict[str, Any]]) -> dict[str, Any]:
        return await self._req("POST", "/v1/continuar", {"rodada": rodada, "resultados": resultados})
