"""Cliente HTTP da API do agente no portal (/api/agent/*)."""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

import aiohttp

log = logging.getLogger("purehome")


# ligado pelo heartbeat quando o portal tem mudança de cômodo ou nome esperando; o Walter acorda e busca
casa_pendente = asyncio.Event()


class PortalError(Exception):
    """Erro do portal. `retry` indica se vale tentar de novo (rede, 5xx, 429)."""

    def __init__(self, message: str, status: int | None = None, retry: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.retry = retry


class Revoked(PortalError):
    """401: token inválido ou revogado no portal."""


class PortalClient:
    def __init__(self, session: aiohttp.ClientSession, base_url: str, token: str | None = None, bypass: str | None = None) -> None:
        self.session = session
        self.base = base_url.rstrip("/")
        self.token = token
        # chave "Protection Bypass for Automation" da Vercel: só para testar contra um preview protegido
        self.bypass = bypass or os.environ.get("VERCEL_BYPASS") or None

    def _headers(self) -> dict[str, str]:
        h = {"Accept": "application/json", "User-Agent": "PureHomeAgent"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        if self.bypass:
            h["x-vercel-protection-bypass"] = self.bypass
        return h

    async def _request(self, method: str, path: str, body: dict | None = None, timeout: float = 30) -> dict[str, Any]:
        url = f"{self.base}{path}"
        try:
            async with self.session.request(
                method, url, json=body, headers=self._headers(), timeout=aiohttp.ClientTimeout(total=timeout)
            ) as resp:
                try:
                    data = await resp.json(content_type=None)
                except (ValueError, aiohttp.ContentTypeError):
                    data = {}
                if not isinstance(data, dict):
                    data = {}
                erro = data.get("error")
                # a API do portal sempre responde {"error": "texto"}; outro formato vem de fora (ex.: proteção da Vercel)
                do_portal = isinstance(erro, str)
                if resp.status == 401 and do_portal:
                    raise Revoked(erro, 401)
                if resp.status in (401, 403) and not do_portal:
                    raise PortalError(
                        "Acesso bloqueado antes de chegar ao portal (proteção da Vercel?). "
                        "Confira o Endereço do portal e a chave de teste do preview.", resp.status, retry=True)
                if resp.status >= 400:
                    msg = erro if do_portal else f"HTTP {resp.status}"
                    raise PortalError(msg, resp.status, retry=resp.status >= 500 or resp.status == 429)
                return data
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise PortalError(f"Portal inacessível ({type(e).__name__})", retry=True) from e

    async def register(self, code: str, info: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/api/agent/register", {"activation_code": code, **info})

    async def heartbeat(self, metrics: dict[str, Any]) -> None:
        data = await self._request("POST", "/api/agent/heartbeat", metrics)
        if isinstance(data, dict) and data.get("casa_pendente"):  # mudança feita no portal: o Walter busca já
            casa_pendente.set()

    async def tasks(self) -> list[dict[str, Any]]:
        data = await self._request("GET", "/api/agent/tasks")
        return list(data.get("tasks") or [])

    async def result(self, task_id: int, status: str, text: str, result: dict | None = None) -> None:
        await self._request(
            "POST", f"/api/agent/tasks/{task_id}/result", {"status": status, "result_text": text[:4000], "result": result}
        )


    async def rapido(self, sistema: str, pedido: str) -> str:
        """Caminho rápido (1.12.0): regras + catálogo e o pedido -> JSON da decisão do modelo rápido."""
        data = await self._request("POST", "/api/agent/rapido", {"sistema": sistema, "pedido": pedido}, timeout=5)
        return str(data.get("text") or "")

    async def conversas(self, itens: list[dict[str, Any]]) -> None:
        """Histórico dos pedidos ao Walter (1.16.3): o que ele ouviu, o que fez e o que respondeu."""
        await self._request("POST", "/api/agent/conversas", {"itens": itens})

    async def casa(self, aparelhos: list[dict[str, Any]], comodos: list[str] | None = None,
                   resultados: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Mapa da casa: manda os aparelhos, os cômodos e o resultado das mudanças já aplicadas; recebe os apelidos
        cadastrados no portal (por entity_id) e as mudanças de cômodo e nome pedidas lá (1.16.0)."""
        data = await self._request("POST", "/api/agent/casa", {"aparelhos": aparelhos, "comodos": comodos or [],
                                                               "resultados": resultados or []})
        ap, pedidos = data.get("apelidos"), data.get("pedidos")
        return {"apelidos": {str(k): [str(x) for x in v] for k, v in ap.items() if isinstance(v, list)}
                if isinstance(ap, dict) else {},
                "pedidos": [p for p in pedidos if isinstance(p, dict)] if isinstance(pedidos, list) else []}

    async def transcrever(self, wav: bytes) -> str:
        """Fala na nuvem (1.9.0): WAV do pedido -> texto. O portal repassa à Groq; erro vira PortalError."""
        try:
            async with self.session.post(
                f"{self.base}/api/agent/stt", data=wav, headers={**self._headers(), "Content-Type": "audio/wav"},
                timeout=aiohttp.ClientTimeout(total=12),
            ) as resp:
                try:
                    data = await resp.json(content_type=None)
                except (ValueError, aiohttp.ContentTypeError):
                    data = {}
                if not isinstance(data, dict):
                    data = {}
                if resp.status >= 400:
                    raise PortalError(str(data.get("error") or f"HTTP {resp.status}"), resp.status)
                return str(data.get("text") or "").strip()
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise PortalError(f"Portal inacessível ({type(e).__name__})", retry=True) from e


class Backoff:
    """Backoff exponencial: 5 s, 10 s, 20 s... até 5 min."""

    def __init__(self, start: float = 5, maximum: float = 300) -> None:
        self.start, self.maximum, self.current = start, maximum, start

    def next(self) -> float:
        d = self.current
        self.current = min(self.current * 2, self.maximum)
        return d

    def reset(self) -> None:
        self.current = self.start
