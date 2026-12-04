"""REST do Home Assistant Core pelo proxy do Supervisor (http://supervisor/core/api) e lista de compras (todo)."""
from __future__ import annotations

import os
from typing import Any, Protocol

import aiohttp


class HAErro(Exception):
    pass


class HACore(Protocol):
    async def estados(self) -> list[dict[str, Any]]: ...
    async def servico(self, dominio: str, servico: str, dados: dict[str, Any], resposta: bool = False) -> Any: ...


class HACoreREST:
    def __init__(self, session: aiohttp.ClientSession, base: str | None = None, token: str | None = None) -> None:
        self.session = session
        self.base = (base or os.environ.get("SUPERVISOR_URL", "http://supervisor")).rstrip("/") + "/core/api"
        self.token = token if token is not None else os.environ.get("SUPERVISOR_TOKEN", "")

    async def _req(self, metodo: str, caminho: str, corpo: dict[str, Any] | None = None) -> Any:
        try:
            async with self.session.request(
                metodo, f"{self.base}{caminho}", json=corpo,
                headers={"Authorization": f"Bearer {self.token}"},
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                if resp.status >= 400:
                    raise HAErro(f"{metodo} {caminho}: HTTP {resp.status} {(await resp.text())[:200]}")
                return await resp.json(content_type=None)
        except aiohttp.ClientError as e:
            raise HAErro(f"{metodo} {caminho}: {type(e).__name__} {e}") from e

    async def estados(self) -> list[dict[str, Any]]:
        return await self._req("GET", "/states")

    async def servico(self, dominio: str, servico: str, dados: dict[str, Any], resposta: bool = False) -> Any:
        sufixo = "?return_response" if resposta else ""
        return await self._req("POST", f"/services/{dominio}/{servico}{sufixo}", dados)


class ListaCompras:
    """Lista de compras nativa do HA (entidade todo). Se `entidade` vier vazia, procura uma lista com 'compra' no nome."""

    def __init__(self, ha: HACore, entidade: str = "") -> None:
        self.ha = ha
        self.entidade = entidade.strip()

    async def _entidade(self) -> str:
        if self.entidade:
            return self.entidade
        todos = [e for e in await self.ha.estados() if str(e.get("entity_id", "")).startswith("todo.")]
        for e in todos:
            nome = str((e.get("attributes") or {}).get("friendly_name") or e["entity_id"]).lower()
            if "compra" in nome or "shopping" in nome:
                self.entidade = e["entity_id"]
                return self.entidade
        if any(e["entity_id"] == "todo.shopping_list" for e in todos):
            self.entidade = "todo.shopping_list"
            return self.entidade
        raise HAErro("Não achei a lista de compras no Home Assistant. Adicione a integração 'Lista de compras' "
                     "ou informe a entidade na configuração do add-on.")

    async def ler(self) -> list[str]:
        ent = await self._entidade()
        resp = await self.ha.servico("todo", "get_items", {"entity_id": ent, "status": "needs_action"}, resposta=True)
        itens = (((resp or {}).get("service_response") or {}).get(ent) or {}).get("items") or []
        return [str(i.get("summary")) for i in itens if i.get("summary")]

    async def adicionar(self, itens: list[str]) -> list[str]:
        ent = await self._entidade()
        ja = {i.lower() for i in await self.ler()}
        novos = []
        for item in itens:
            item = " ".join(str(item).split())
            if item and item.lower() not in ja:
                await self.ha.servico("todo", "add_item", {"entity_id": ent, "item": item})
                ja.add(item.lower())
                novos.append(item)
        return novos

    async def remover(self, itens: list[str]) -> tuple[list[str], list[str]]:
        """Remove pelo nome (sem diferenciar maiúsculas). Devolve (removidos, não encontrados)."""
        ent = await self._entidade()
        atuais = {i.lower(): i for i in await self.ler()}
        removidos, faltando = [], []
        for item in itens:
            nome = atuais.get(" ".join(str(item).split()).lower())
            if nome:
                await self.ha.servico("todo", "remove_item", {"entity_id": ent, "item": nome})
                removidos.append(nome)
            else:
                faltando.append(str(item))
        return removidos, faltando
