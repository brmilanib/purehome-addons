"""Laço de conversa com o Claude.

Ferramentas próprias (memória, compras) rodam aqui. Ferramentas do Home Assistant (Assist) voltam para a
integração `walter`, que executa no HA e devolve os resultados por `continuar`.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import anthropic

from .banco import Banco
from .ferramentas import DEFINICOES, NOMES, Ferramentas
from .persona import contexto_dinamico, montar_sistema

log = logging.getLogger("purehome.walter")

MAX_RODADAS = 8          # idas e vindas com o modelo por frase
SESSAO_TTL_S = 15 * 60   # conversa esquecida após 15 min parada
MAX_MENSAGENS = 40       # acima disso a conversa recomeça (frases de voz são curtas)
MAX_TOKENS = 2048


@dataclass
class Resposta:
    texto: str
    continuar: bool

    def como_dict(self) -> dict[str, Any]:
        return {"tipo": "resposta", "texto": self.texto, "continuar": self.continuar}


@dataclass
class PedidoFerramentas:
    rodada: str
    chamadas: list[dict[str, Any]]

    def como_dict(self) -> dict[str, Any]:
        return {"tipo": "ferramentas", "rodada": self.rodada, "chamadas": self.chamadas}


@dataclass
class _Sessao:
    mensagens: list[dict[str, Any]] = field(default_factory=list)
    atualizada: float = field(default_factory=time.monotonic)
    ferramentas_ha: list[dict[str, Any]] = field(default_factory=list)
    prompt_ha: str = ""
    rodadas: int = 0
    # rodada aguardando resultados do HA: ordem dos tool_use e resultados próprios já calculados
    pendente_id: str | None = None
    pendente_ordem: list[str] = field(default_factory=list)
    pendente_resultados: dict[str, dict[str, Any]] = field(default_factory=dict)


class ErroCerebro(Exception):
    """Erro que vira uma frase falada para o cliente."""


class Cerebro:
    def __init__(self, cliente: anthropic.AsyncAnthropic, banco: Banco, ferramentas: Ferramentas, *,
                 persona: str = "walter", modelo: str = "claude-haiku-5-5", esforco: str = "low",
                 instrucoes_extras: str = "") -> None:
        self.cliente = cliente
        self.banco = banco
        self.ferramentas = ferramentas
        self.persona = persona
        self.modelo = modelo
        self.esforco = esforco
        self.sistema_fixo = montar_sistema(persona, instrucoes_extras)
        self.sessoes: dict[str, _Sessao] = {}
        self.rodadas: dict[str, str] = {}  # rodada -> conversa

    # ───────────── API pública ─────────────
    async def conversar(self, conversa_id: str, texto: str, ferramentas_ha: list[dict[str, Any]],
                        prompt_ha: str = "") -> Resposta | PedidoFerramentas:
        self._limpar()
        s = self.sessoes.get(conversa_id)
        if s is None or s.pendente_id or len(s.mensagens) > MAX_MENSAGENS:
            s = self.sessoes[conversa_id] = _Sessao()
        s.atualizada = time.monotonic()
        s.ferramentas_ha = [f for f in ferramentas_ha if f.get("name") not in NOMES]
        s.prompt_ha = prompt_ha
        s.rodadas = 0
        s.mensagens.append({"role": "user", "content": texto})
        return await self._laco(conversa_id, s)

    async def continuar(self, rodada: str, resultados: list[dict[str, Any]]) -> Resposta | PedidoFerramentas:
        conversa_id = self.rodadas.pop(rodada, None)
        s = self.sessoes.get(conversa_id or "")
        if s is None or s.pendente_id != rodada:
            raise ErroCerebro("Perdi o fio da conversa. Pode repetir o pedido?")
        for r in resultados:
            tid = str(r.get("id"))
            if tid in s.pendente_ordem:
                s.pendente_resultados[tid] = _tool_result(tid, r.get("conteudo", ""), bool(r.get("erro")))
        blocos = [s.pendente_resultados.get(tid) or _tool_result(tid, "Sem resultado do Home Assistant.", True)
                  for tid in s.pendente_ordem]
        s.mensagens.append({"role": "user", "content": blocos})
        s.pendente_id, s.pendente_ordem, s.pendente_resultados = None, [], {}
        s.atualizada = time.monotonic()
        return await self._laco(conversa_id or "", s)

    # ───────────── laço ─────────────
    async def _laco(self, conversa_id: str, s: _Sessao) -> Resposta | PedidoFerramentas:
        while s.rodadas < MAX_RODADAS:
            s.rodadas += 1
            msg = await self._chamar(s)
            s.mensagens.append({"role": "assistant", "content": msg.content})

            if msg.stop_reason == "refusal":
                return self._final(s, "Desculpe, não posso ajudar com isso.")
            usos = [b for b in msg.content if b.type == "tool_use"]
            if msg.stop_reason != "tool_use" or not usos:
                return self._final(s, _texto(msg.content) or "Pronto.")

            resultados: dict[str, dict[str, Any]] = {}
            para_ha: list[dict[str, Any]] = []
            for b in usos:
                args = b.input if isinstance(b.input, dict) else {}
                if b.name in NOMES:
                    conteudo, erro = await self.ferramentas.executar(b.name, args)
                    resultados[b.id] = _tool_result(b.id, conteudo, erro)
                else:
                    para_ha.append({"id": b.id, "nome": b.name, "args": args})

            if para_ha:
                rodada = uuid.uuid4().hex
                s.pendente_id = rodada
                s.pendente_ordem = [b.id for b in usos]
                s.pendente_resultados = resultados
                self.rodadas[rodada] = conversa_id
                return PedidoFerramentas(rodada, para_ha)

            s.mensagens.append({"role": "user", "content": [resultados[b.id] for b in usos]})

        return self._final(s, "Desculpe, me enrolei com esse pedido. Pode falar de outro jeito?")

    async def _chamar(self, s: _Sessao) -> Any:
        dinamico = contexto_dinamico(self.banco.buscar(limite=40), s.prompt_ha, datetime.now())
        ferramentas = sorted(s.ferramentas_ha, key=lambda f: f["name"]) + DEFINICOES
        inicio = time.monotonic()
        try:
            msg = await self.cliente.messages.create(
                model=self.modelo,
                max_tokens=MAX_TOKENS,
                system=[
                    {"type": "text", "text": self.sistema_fixo, "cache_control": {"type": "ephemeral"}},
                    {"type": "text", "text": dinamico},
                ],
                tools=ferramentas,
                messages=s.mensagens,
                output_config={"effort": self.esforco},
            )
        except anthropic.AuthenticationError as e:
            log.error("Chave da Anthropic recusada: %s", e)
            raise ErroCerebro("Minha chave de acesso à inteligência artificial foi recusada. Avise a PureHome.") from e
        except anthropic.RateLimitError as e:
            log.warning("Limite da Anthropic: %s", e)
            raise ErroCerebro("Estou recebendo pedidos demais agora. Tente de novo em um minuto.") from e
        except anthropic.APIStatusError as e:
            log.error("Erro da Anthropic (HTTP %s): %s", e.status_code, e)
            raise ErroCerebro("Tive um problema para pensar na resposta. Tente de novo, por favor.") from e
        except anthropic.APIConnectionError as e:
            log.error("Sem conexão com a Anthropic: %s", e)
            raise ErroCerebro("Estou sem conexão com a internet agora.") from e
        u = msg.usage
        self.banco.registrar_uso(
            "claude", self.modelo, u.input_tokens or 0, u.output_tokens or 0,
            getattr(u, "cache_read_input_tokens", 0) or 0, getattr(u, "cache_creation_input_tokens", 0) or 0,
            segundos=time.monotonic() - inicio,
        )
        return msg

    def _final(self, s: _Sessao, texto: str) -> Resposta:
        texto = texto.strip()
        return Resposta(texto, texto.endswith("?"))

    def _limpar(self) -> None:
        limite = time.monotonic() - SESSAO_TTL_S
        for cid in [c for c, s in self.sessoes.items() if s.atualizada < limite]:
            s = self.sessoes.pop(cid)
            if s.pendente_id:
                self.rodadas.pop(s.pendente_id, None)


def _tool_result(tool_id: str, conteudo: Any, erro: bool) -> dict[str, Any]:
    if not isinstance(conteudo, str):
        conteudo = json.dumps(conteudo, ensure_ascii=False, default=str)
    bloco: dict[str, Any] = {"type": "tool_result", "tool_use_id": tool_id, "content": conteudo or "ok"}
    if erro:
        bloco["is_error"] = True
    return bloco


def _texto(blocos: list[Any]) -> str:
    return " ".join(b.text for b in blocos if b.type == "text" and b.text).strip()
