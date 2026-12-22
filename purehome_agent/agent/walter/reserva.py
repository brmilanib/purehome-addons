"""Cérebro reserva pela OpenAI (1.16.27).

22/12: o crédito da Anthropic acabou e o Walter parou de entender tudo que não era frase curta conhecida. Quando o
Claude recusa ou cai, o mesmo pedido vai para um modelo da OpenAI pela Responses API (a única com ferramentas nos
modelos novos). A conversa continua guardada no formato da Anthropic: este módulo só traduz na ida e na volta, e a
resposta volta como blocos da Anthropic, para o resto do Walter (e o Claude, quando voltar) seguir igual.
"""
from __future__ import annotations

import json
import logging
from types import SimpleNamespace
from typing import Any

import aiohttp
from anthropic.types import TextBlock, ToolUseBlock

log = logging.getLogger("purehome.walter")

URL = "https://api.openai.com/v1/responses"
MODELO_RESERVA_PADRAO = "gpt-6.1-terra"


class ErroReserva(Exception):
    pass


def _tipo(b: Any) -> str | None:
    return b.get("type") if isinstance(b, dict) else getattr(b, "type", None)


def _campo(b: Any, nome: str, padrao: Any = None) -> Any:
    return b.get(nome, padrao) if isinstance(b, dict) else getattr(b, nome, padrao)


def _texto_resultado(conteudo: Any) -> str:
    if isinstance(conteudo, str):
        return conteudo
    if isinstance(conteudo, list):
        return "\n".join(str(_campo(c, "text", "")) for c in conteudo if _tipo(c) == "text")
    return json.dumps(conteudo, ensure_ascii=False)


def para_openai(mensagens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Histórico da Anthropic -> itens de entrada da Responses API. Thinking e busca no servidor ficam de fora."""
    itens: list[dict[str, Any]] = []
    for m in mensagens:
        papel, conteudo = m.get("role"), m.get("content")
        if isinstance(conteudo, str):
            itens.append({"role": papel, "content": conteudo})
            continue
        textos: list[str] = []
        chamadas: list[dict[str, Any]] = []
        for b in conteudo or []:
            t = _tipo(b)
            if t == "text" and _campo(b, "text"):
                textos.append(_campo(b, "text"))
            elif t == "tool_use":
                chamadas.append({"type": "function_call", "call_id": _campo(b, "id"), "name": _campo(b, "name"),
                                 "arguments": json.dumps(_campo(b, "input") or {}, ensure_ascii=False)})
            elif t == "tool_result":
                saida = _texto_resultado(_campo(b, "content"))
                if _campo(b, "is_error"):
                    saida = "ERRO: " + saida
                chamadas.append({"type": "function_call_output", "call_id": _campo(b, "tool_use_id"), "output": saida or "ok"})
        texto = [{"role": papel, "content": "\n".join(textos)}] if textos else []
        # o que o assistente disse vem antes das chamadas; o resultado das ferramentas vem antes do novo texto da pessoa
        itens += texto + chamadas if papel == "assistant" else chamadas + texto
    return itens


def ferramentas_openai(ferramentas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Só as ferramentas nossas (com input_schema); a busca na web da Anthropic não existe aqui."""
    return [{"type": "function", "name": f["name"], "description": f.get("description", ""),
             "parameters": f["input_schema"]} for f in ferramentas if f.get("input_schema")]


def para_anthropic(resposta: dict[str, Any]) -> SimpleNamespace:
    """Resposta da Responses API -> objeto com content, stop_reason e usage, como uma mensagem do Claude."""
    blocos: list[Any] = []
    for item in resposta.get("output") or []:
        if item.get("type") == "message":
            for c in item.get("content") or []:
                if c.get("type") == "output_text" and c.get("text"):
                    blocos.append(TextBlock(type="text", text=c["text"]))
        elif item.get("type") == "function_call":
            try:
                args = json.loads(item.get("arguments") or "{}")
            except ValueError:
                args = {}
            blocos.append(ToolUseBlock(type="tool_use", id=item["call_id"], name=item["name"], input=args))
    if any(b.type == "tool_use" for b in blocos):
        parada = "tool_use"
    elif resposta.get("status") == "incomplete":
        parada = "max_tokens"
    else:
        parada = "end_turn"
    u = resposta.get("usage") or {}
    uso = SimpleNamespace(input_tokens=u.get("input_tokens", 0), output_tokens=u.get("output_tokens", 0),
                          cache_read_input_tokens=(u.get("input_tokens_details") or {}).get("cached_tokens", 0),
                          cache_creation_input_tokens=0, server_tool_use=None, speed=None)
    return SimpleNamespace(content=blocos, stop_reason=parada, usage=uso)


class Reserva:
    def __init__(self, session: aiohttp.ClientSession, chave: str, modelo: str = MODELO_RESERVA_PADRAO) -> None:
        self.session = session
        self.chave = chave
        self.modelo = modelo or MODELO_RESERVA_PADRAO

    async def criar(self, sistema: str, ferramentas: list[dict[str, Any]], mensagens: list[dict[str, Any]],
                    max_tokens: int) -> SimpleNamespace:
        corpo = {
            "model": self.modelo,
            "instructions": sistema,
            "input": para_openai(mensagens),
            "tools": ferramentas_openai(ferramentas),
            "max_output_tokens": max_tokens,
            # sem raciocínio: os itens de raciocínio teriam de voltar no próximo pedido, e o histórico é da Anthropic
            "reasoning": {"effort": "none"},
            "store": False,
        }
        try:
            async with self.session.post(URL, json=corpo, headers={"Authorization": f"Bearer {self.chave}"},
                                         timeout=aiohttp.ClientTimeout(total=25)) as r:
                dados = await r.json(content_type=None)
                if r.status >= 400:
                    erro = (dados or {}).get("error") or {}
                    raise ErroReserva(f"HTTP {r.status}: {erro.get('message') or dados}"[:300])
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            raise ErroReserva(str(e) or type(e).__name__) from e
        return para_anthropic(dados)
