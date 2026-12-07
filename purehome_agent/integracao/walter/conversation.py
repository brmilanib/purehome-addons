"""Entidade conversation.walter: repassa a frase ao add-on e executa no HA as ferramentas do Assist que ele pedir."""
from __future__ import annotations

import asyncio
import logging
import random
import re
import time
from collections.abc import AsyncGenerator, Awaitable
from typing import Any, Literal, TypeVar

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
from .const import (DOMAIN, ESPERA_FALA_S, FRASES_CAMERA, FRASES_ESPERA, MAX_RODADAS_HA, PALAVRAS_CAMERA,
                    SCRIPT_CONSULTA, VOZ_VALIDADE_S)

_LOGGER = logging.getLogger(__name__)

FALHA_CONEXAO = "Não consegui falar com o meu cérebro no add-on PureHome. Confira se ele está ligado."
T = TypeVar("T")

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


def _dispara(nome: str) -> bool:
    """Script de ação (abrir, ligar, cena): dispara sem esperar. Script de consulta devolve dados: espera."""
    return nome.startswith("script__") and not re.match(SCRIPT_CONSULTA, nome)


def _olha_camera(chamadas: list[dict[str, Any]]) -> bool:
    for c in chamadas:
        args = c.get("args") or {}
        if args.get("olhar_camera") or "camera" in str(c.get("nome", "")).lower():
            return True
    return False


class _Espera:
    """Frase de espera (1.11.0): se a resposta passar de ESPERA_FALA_S, o Walter fala uma vez para não ficar mudo.

    A frase entra no chat_log como texto em fluxo; o pipeline do HA começa a falar na hora (TTS em fluxo) e a resposta
    final entra na mesma fala depois. Sem TTS em fluxo, a frase só fica no histórico e nada muda para quem ouve.
    """

    ultima = ""  # a mesma frase não sai duas vezes seguidas

    def __init__(self, entidade: "WalterConversationEntity", chat_log: conversation.ChatLog, pedido: str = "") -> None:
        self.entidade, self.chat_log = entidade, chat_log
        self.camera = bool(re.search(PALAVRAS_CAMERA, pedido.lower()))
        self.prazo = time.monotonic() + (0 if self.camera else ESPERA_FALA_S)
        self.falou = False

    @classmethod
    def sortear(cls, camera: bool) -> str:
        frase = random.choice([f for f in (FRASES_CAMERA if camera else FRASES_ESPERA) if f != cls.ultima])
        cls.ultima = frase
        return frase

    async def falar(self, texto: str, espera: bool = False) -> None:
        async def fluxo() -> AsyncGenerator[dict[str, Any]]:
            yield {"role": "assistant", "content": texto}
            if espera:  # texto seguido de chamada de ferramenta: o HA liga a fala em fluxo na hora, mesmo frase curta
                yield {"tool_calls": [llm.ToolInput(tool_name="aguardar", tool_args={}, external=True)]}

        async for _ in self.chat_log.async_add_delta_content_stream(self.entidade.entity_id, fluxo()):
            pass

    async def __call__(self, aguardavel: Awaitable[T], camera: bool = False) -> T:
        tarefa = asyncio.ensure_future(aguardavel)
        if not self.falou:
            if camera:  # o cérebro pediu a câmera: fala já
                self.prazo, self.camera = 0.0, True
            feito, _ = await asyncio.wait({tarefa}, timeout=max(self.prazo - time.monotonic(), 0))
            if not feito:
                self.falou = True
                try:
                    await self.falar(self.sortear(self.camera), espera=True)
                except Exception:  # noqa: BLE001 - a frase é enfeite; a resposta segue mesmo sem ela
                    _LOGGER.exception("Não consegui falar a frase de espera")
        return await tarefa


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
    _attr_supports_streaming = True  # 1.11.0: frase de espera + resposta na mesma fala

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

        espera = _Espera(self, chat_log, user_input.text)
        try:
            usuario, dispositivo = await self._quem(user_input)
            resp = await espera(cliente.conversar(chat_log.conversation_id, user_input.text, ferramentas, prompt_ha,
                                                  usuario, dispositivo, await self._voz_token(user_input.text)))
            for _ in range(MAX_RODADAS_HA):
                if resp.get("tipo") != "ferramentas":
                    break
                chamadas = resp.get("chamadas") or []
                resultados = await espera(self._executar(chat_log, chamadas, user_input.context),
                                          camera=_olha_camera(chamadas))
                resp = await espera(cliente.continuar(str(resp.get("rodada")), resultados))
            texto = str(resp.get("texto") or "") if resp.get("tipo") == "resposta" else ""
        except ErroAutenticacao:
            _LOGGER.error("O add-on recusou o token do Walter; remova e adicione a integração de novo")
            texto = FALHA_CONEXAO
        except ErroConexao as err:
            _LOGGER.error("Add-on do Walter indisponível: %s", err)
            texto = FALHA_CONEXAO

        texto = texto or "Não peguei essa, pode repetir?"
        if espera.falou:  # a fala já começou com a frase de espera: a resposta entra no mesmo fluxo
            await espera.falar(texto)
        else:
            chat_log.async_add_assistant_content_without_tools(
                conversation.AssistantContent(agent_id=self.entity_id, content=texto))
        return conversation.async_get_result_from_chat_log(user_input, chat_log)

    async def _voz_token(self, texto: str) -> str | None:
        """Token da assinatura de voz, se este texto acabou de sair da entidade "Walter (voz)" (uso único)."""
        dados = self.entry.runtime_data
        voz, dados.voz = dados.voz, None
        if voz is None or time.monotonic() - voz.quando > VOZ_VALIDADE_S or voz.texto != normalizar(texto):
            return None
        try:
            return await asyncio.wait_for(asyncio.shield(voz.tarefa), 3)
        except Exception:  # noqa: BLE001 - sem token, segue sem reconhecer a voz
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

    async def _executar(self, chat_log: conversation.ChatLog, chamadas: list[dict[str, Any]],
                        contexto: Any = None) -> list[dict[str, Any]]:
        if not chamadas:
            return []
        tool_calls = [llm.ToolInput(tool_name=str(c.get("nome")), tool_args=dict(c.get("args") or {}), id=str(c.get("id")),
                                    external=_dispara(str(c.get("nome"))))
                      for c in chamadas]
        resultados = []
        async for tr in chat_log.async_add_assistant_content(
            conversation.AssistantContent(agent_id=self.entity_id, tool_calls=tool_calls)
        ):
            dados, erro = _dados_resultado(tr)
            resultados.append({"id": tr.tool_call_id, "conteudo": dados, "erro": erro})
        for t in tool_calls:
            if t.external:
                dados, erro = self._disparar(t, contexto)
                chat_log.async_add_assistant_content_without_tools(conversation.ToolResultContent(
                    agent_id=self.entity_id, tool_call_id=t.id, tool_name=t.tool_name,
                    result=llm.ToolResult(data=dados, error=erro)))
                resultados.append({"id": t.id, "conteudo": dados, "erro": erro})
        return resultados

    def _disparar(self, t: llm.ToolInput, contexto: Any) -> tuple[dict[str, Any], bool]:
        """script.turn_on sem esperar: o script segue rodando e o Walter já responde (1.11.2)."""
        entidade = "script." + t.tool_name.removeprefix("script__")
        if self.hass.states.get(entidade) is None:
            return {"error": "ScriptNaoEncontrado", "error_text": f"{entidade} não existe"}, True
        dados: dict[str, Any] = {"entity_id": entidade}
        if t.tool_args:
            dados["variables"] = t.tool_args
        self.hass.async_create_task(
            self.hass.services.async_call("script", "turn_on", dados, blocking=True, context=contexto),
            name=f"walter_{entidade}")
        return {"success": True, "status": "iniciado; o script segue rodando"}, False
