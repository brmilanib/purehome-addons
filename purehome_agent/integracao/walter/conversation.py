"""Entidade conversation.walter: repassa a frase ao add-on e executa no HA as ferramentas do Assist que ele pedir."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Literal

from homeassistant.components import conversation
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import llm
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WalterConfigEntry, normalizar
from .cliente import ErroAutenticacao, ErroConexao
from .const import DOMAIN, MAX_RODADAS_HA, VOZ_VALIDADE_S

_LOGGER = logging.getLogger(__name__)

FALHA_CONEXAO = "Não consegui falar com o meu cérebro no add-on PureHome. Confira se ele está ligado."

try:  # HA 2026.x
    from probatio import to_openapi as _to_openapi

    def _esquema(parametros: Any, serializer: Any) -> dict[str, Any]:
        return _to_openapi(parametros, custom_serializer=serializer, openapi_version="3.1.0")
except ImportError:  # versões anteriores
    from voluptuous_openapi import convert as _convert

    def _esquema(parametros: Any, serializer: Any) -> dict[str, Any]:
        return _convert(parametros, custom_serializer=serializer)


def formatar_ferramenta(tool: llm.Tool, serializer: Any) -> dict[str, Any]:
    esquema = {k: v for k, v in _esquema(tool.parameters, serializer).items() if k not in ("oneOf", "anyOf", "allOf")}
    esquema.setdefault("type", "object")
    esquema.setdefault("properties", {})
    return {"name": tool.name, "description": tool.description or "", "input_schema": esquema}


def _dados_resultado(tr: Any) -> tuple[Any, bool]:
    res = getattr(tr, "result", None)
    if res is not None and hasattr(res, "data"):
        return res.data, bool(getattr(res, "error", False))
    dados = getattr(tr, "tool_result", None)
    return dados, isinstance(dados, dict) and "error" in dados


async def async_setup_entry(hass: HomeAssistant, entry: WalterConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([WalterConversationEntity(entry)])


class WalterConversationEntity(conversation.ConversationEntity, conversation.AbstractConversationAgent):
    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    def __init__(self, entry: WalterConfigEntry) -> None:
        self.entry = entry
        self._attr_unique_id = entry.entry_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="Walter", manufacturer="PureHome",
            model="Agente de voz", entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        return MATCH_ALL

    async def _async_handle_message(self, user_input: conversation.ConversationInput,
                                    chat_log: conversation.ChatLog) -> conversation.ConversationResult:
        try:
            await chat_log.async_provide_llm_data(
                user_input.as_llm_context(DOMAIN), llm.LLM_API_ASSIST, None, user_input.extra_system_prompt,
            )
        except conversation.ConverseError as err:
            return err.as_conversation_result()

        api = chat_log.llm_api
        ferramentas = [formatar_ferramenta(t, api.custom_serializer) for t in api.tools] if api else []
        prompt_ha = "\n".join(p for p in ((api.api_prompt if api else ""), user_input.extra_system_prompt or "") if p)
        cliente = self.entry.runtime_data.cliente

        try:
            usuario, dispositivo = await self._quem(user_input)
            resp = await cliente.conversar(chat_log.conversation_id, user_input.text, ferramentas, prompt_ha,
                                           usuario, dispositivo, await self._voz_token(user_input.text))
            for _ in range(MAX_RODADAS_HA):
                if resp.get("tipo") != "ferramentas":
                    break
                resultados = await self._executar(chat_log, resp.get("chamadas") or [])
                resp = await cliente.continuar(str(resp.get("rodada")), resultados)
            texto = str(resp.get("texto") or "") if resp.get("tipo") == "resposta" else ""
        except ErroAutenticacao:
            _LOGGER.error("O add-on recusou o token do Walter; remova e adicione a integração de novo")
            texto = FALHA_CONEXAO
        except ErroConexao as err:
            _LOGGER.error("Add-on do Walter indisponível: %s", err)
            texto = FALHA_CONEXAO

        chat_log.async_add_assistant_content_without_tools(
            conversation.AssistantContent(agent_id=self.entity_id, content=texto or "Não peguei essa, pode repetir?")
        )
        return conversation.async_get_result_from_chat_log(user_input, chat_log)

    async def _voz_token(self, texto: str) -> str | None:
        """Token da assinatura de voz, se este texto acabou de sair da entidade "Walter (voz)" (uso único)."""
        dados = self.entry.runtime_data
        voz, dados.voz = dados.voz, None
        if voz is None or time.monotonic() - voz.quando > VOZ_VALIDADE_S or voz.texto != normalizar(texto):
            return None
        try:
            return await asyncio.wait_for(asyncio.shield(voz.tarefa), 3)
        except (asyncio.TimeoutError, Exception):  # noqa: BLE001 - sem token, segue sem reconhecer a voz
            return None

    async def _quem(self, user_input: conversation.ConversationInput) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Usuário logado (app/painel) e dispositivo de onde veio a frase (satélite), com a área."""
        usuario = None
        uid = getattr(user_input.context, "user_id", None)
        if uid:
            user = await self.hass.auth.async_get_user(uid)
            usuario = {"id": uid, "nome": user.name if user and user.name else "",
                       "admin": bool(user and user.is_admin)}
        dispositivo = None
        if user_input.device_id:
            dev = dr.async_get(self.hass).async_get(user_input.device_id)
            if dev is not None:
                area = ar.async_get(self.hass).async_get_area(dev.area_id) if dev.area_id else None
                dispositivo = {"id": dev.id, "nome": dev.name_by_user or dev.name or "", "area": area.name if area else ""}
        return usuario, dispositivo

    async def _executar(self, chat_log: conversation.ChatLog, chamadas: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not chamadas:
            return []
        tool_calls = [llm.ToolInput(tool_name=str(c.get("nome")), tool_args=dict(c.get("args") or {}), id=str(c.get("id")))
                      for c in chamadas]
        resultados = []
        async for tr in chat_log.async_add_assistant_content(
            conversation.AssistantContent(agent_id=self.entity_id, tool_calls=tool_calls)
        ):
            dados, erro = _dados_resultado(tr)
            resultados.append({"id": tr.tool_call_id, "conteudo": dados, "erro": erro})
        return resultados
