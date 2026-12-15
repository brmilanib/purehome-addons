"""REST do Home Assistant Core pelo proxy do Supervisor (http://supervisor/core/api) e lista de compras (todo)."""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Protocol

import aiohttp

log = logging.getLogger("purehome.walter")


class HAErro(Exception):
    pass


class HACore(Protocol):
    async def estados(self) -> list[dict[str, Any]]: ...
    async def estado(self, entity_id: str) -> dict[str, Any] | None: ...
    async def servico(self, dominio: str, servico: str, dados: dict[str, Any], resposta: bool = False) -> Any: ...
    async def salvar_script(self, object_id: str, config: dict[str, Any]) -> Any: ...
    async def ler_script(self, object_id: str) -> dict[str, Any] | None: ...
    async def salvar_automacao(self, object_id: str, config: dict[str, Any]) -> Any: ...
    async def definir_estado(self, entity_id: str, estado: str, atributos: dict[str, Any]) -> Any: ...
    async def mostrar_como_luz(self, entity_id: str) -> str: ...


class HACoreREST:
    """REST do core pelo proxy do Supervisor, resistente ao reinício do Home Assistant.

    Depois que o HA reinicia, o proxy pode responder 502/503/504 por alguns segundos e uma conexão keep-alive antiga
    pode ter morrido. Nesses casos repete (esperas de 1, 2 e 4 s), cada nova tentativa numa sessão HTTP nova que
    fecha a conexão a cada pedido; a partir daí, segue nessa sessão. Tempo esgotado não é repetido, para um serviço
    não rodar duas vezes."""

    ESPERAS: tuple[float, ...] = (1.0, 2.0, 4.0)
    REPETIR = frozenset({502, 503, 504})

    def __init__(self, session: aiohttp.ClientSession, base: str | None = None, token: str | None = None) -> None:
        self.session = session
        self._propria: aiohttp.ClientSession | None = None
        self.base = (base or os.environ.get("SUPERVISOR_URL", "http://supervisor")).rstrip("/") + "/core/api"
        self.token = token if token is not None else os.environ.get("SUPERVISOR_TOKEN", "")

    async def _renovar(self) -> None:
        if self._propria is not None and not self._propria.closed:
            await self._propria.close()
        self._propria = aiohttp.ClientSession(connector=aiohttp.TCPConnector(force_close=True))

    async def fechar(self) -> None:
        if self._propria is not None and not self._propria.closed:
            await self._propria.close()

    async def _uma(self, sessao: aiohttp.ClientSession, metodo: str, caminho: str,
                   corpo: dict[str, Any] | None) -> tuple[int, Any]:
        async with sessao.request(
            metodo, f"{self.base}{caminho}", json=corpo,
            headers={"Authorization": f"Bearer {self.token}"},
            timeout=aiohttp.ClientTimeout(total=20),
        ) as resp:
            if resp.status >= 400:
                return resp.status, (await resp.text())[:200]
            return resp.status, await resp.json(content_type=None)

    async def _req(self, metodo: str, caminho: str, corpo: dict[str, Any] | None = None,
                   ausente_ok: bool = False) -> Any:
        ultimo = ""
        for tentativa in range(len(self.ESPERAS) + 1):
            if tentativa:
                log.warning("Home Assistant: %s %s falhou (%s); tentando de novo em %g s", metodo, caminho, ultimo,
                            self.ESPERAS[tentativa - 1])
                await asyncio.sleep(self.ESPERAS[tentativa - 1])
                await self._renovar()
            try:
                status, dados = await self._uma(self._propria or self.session, metodo, caminho, corpo)
            except asyncio.TimeoutError as e:
                raise HAErro(f"{metodo} {caminho}: o Home Assistant demorou demais para responder") from e
            except aiohttp.ClientError as e:  # conexão recusada, servidor caiu ou keep-alive morta
                ultimo = f"{type(e).__name__} {e}"
                continue
            if status in self.REPETIR:
                ultimo = f"HTTP {status}"
                continue
            if status == 404 and ausente_ok:
                return None
            if status >= 400:
                raise HAErro(f"{metodo} {caminho}: HTTP {status} {dados}")
            return dados
        raise HAErro(f"{metodo} {caminho}: o Home Assistant não respondeu ({ultimo})")

    async def estados(self) -> list[dict[str, Any]]:
        return await self._req("GET", "/states")

    async def estado(self, entity_id: str) -> dict[str, Any] | None:
        """Uma entidade só (GET /states/<id>); None se ela não existir."""
        return await self._req("GET", f"/states/{entity_id}", ausente_ok=True)

    async def servico(self, dominio: str, servico: str, dados: dict[str, Any], resposta: bool = False) -> Any:
        sufixo = "?return_response" if resposta else ""
        return await self._req("POST", f"/services/{dominio}/{servico}{sufixo}", dados)

    async def salvar_script(self, object_id: str, config: dict[str, Any]) -> Any:
        """Cria ou troca um script no scripts.yaml (o HA recarrega os scripts sozinho)."""
        return await self._req("POST", f"/config/script/config/{object_id}", config)

    async def ler_script(self, object_id: str) -> dict[str, Any] | None:
        """Configuração de um script do scripts.yaml; None se não existir (ou não for editável pela interface)."""
        return await self._req("GET", f"/config/script/config/{object_id}", ausente_ok=True)

    async def salvar_automacao(self, object_id: str, config: dict[str, Any]) -> Any:
        """Cria ou troca uma automação no automations.yaml (o HA recarrega as automações sozinho)."""
        return await self._req("POST", f"/config/automation/config/{object_id}", config)

    async def mostrar_como_luz(self, entity_id: str) -> str:
        """Interruptor que é luz: cria a luz por cima dele (recurso nativo "mostrar como" do HA; o interruptor some
        das listas). Devolve o id da entrada criada. O registro não tem isso pelo WebSocket, só pelo fluxo de configuração."""
        fluxo = await self._req("POST", "/config/config_entries/flow", {"handler": "switch_as_x"})
        r = await self._req("POST", f"/config/config_entries/flow/{fluxo['flow_id']}",
                            {"entity_id": entity_id, "target_domain": "light", "invert": False})
        if r.get("type") != "create_entry":
            raise HAErro(f"mostrar {entity_id} como luz: {r.get('errors') or r.get('reason') or r.get('type')}")
        return str((r.get("result") or {}).get("entry_id") or "")  # é também o unique_id da luz criada

    async def imagem(self, entity_id: str) -> bytes:
        """Foto atual de uma câmera (JPEG). Uma tentativa só: o vigia pede outra daqui a pouco."""
        try:
            async with (self._propria or self.session).get(
                f"{self.base}/camera_proxy/{entity_id}", headers={"Authorization": f"Bearer {self.token}"},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status >= 400:
                    raise HAErro(f"câmera {entity_id}: HTTP {resp.status}")
                return await resp.read()
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise HAErro(f"câmera {entity_id}: {type(e).__name__}") from e

    async def definir_estado(self, entity_id: str, estado: str, atributos: dict[str, Any]) -> Any:
        """Estado de uma entidade só do add-on (some quando o HA reinicia; o add-on publica de novo)."""
        return await self._req("POST", f"/states/{entity_id}", {"state": estado, "attributes": atributos})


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
