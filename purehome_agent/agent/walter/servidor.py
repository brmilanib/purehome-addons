"""Servidor HTTP interno (rede do Supervisor, porta 8099) que a integração `walter` chama."""
from __future__ import annotations

import asyncio
import base64
import binascii
import hmac
import io
import logging
import wave
from collections.abc import Awaitable, Callable
from typing import Any

from aiohttp import web

from .. import VERSION
from .cerebro import SEM_ID, Cerebro, ErroCerebro

log = logging.getLogger("purehome.walter")


def wav_de_pcm(pcm: bytes, taxa: int, canais: int) -> bytes:
    """PCM 16 bits -> arquivo WAV (o que o portal/Groq aceitam)."""
    saida = io.BytesIO()
    with wave.open(saida, "wb") as w:
        w.setnchannels(canais)
        w.setsampwidth(2)
        w.setframerate(taxa)
        w.writeframes(pcm[: len(pcm) // (2 * canais) * (2 * canais)])
    return saida.getvalue()


def criar_app(cerebro: Cerebro, token: str,
              transcrever: Callable[[bytes], Awaitable[str]] | None = None) -> web.Application:
    @web.middleware
    async def autenticar(request: web.Request, handler: Any) -> web.StreamResponse:
        enviado = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(enviado.encode(), token.encode()):
            return web.json_response({"erro": "não autorizado"}, status=401)
        return await handler(request)

    async def saude(_: web.Request) -> web.Response:
        return web.json_response({"ok": True, "versao": VERSION, "persona": cerebro.persona, "modelo": cerebro.modelo})

    async def _corpo(request: web.Request) -> dict[str, Any]:
        try:
            corpo = await request.json()
        except ValueError as e:
            raise web.HTTPBadRequest(text="JSON inválido") from e
        if not isinstance(corpo, dict):
            raise web.HTTPBadRequest(text="JSON inválido")
        return corpo

    async def conversa(request: web.Request) -> web.Response:
        c = await _corpo(request)
        texto = str(c.get("texto") or "").strip()
        if not texto:
            return web.json_response({"tipo": "resposta", "texto": "Não entendi. Pode repetir?", "continuar": True})
        try:
            usuario = c.get("usuario") if isinstance(c.get("usuario"), dict) else None
            dispositivo = c.get("dispositivo") if isinstance(c.get("dispositivo"), dict) else None
            r = await cerebro.conversar(str(c.get("conversa_id") or SEM_ID), texto,
                                        list(c.get("ferramentas") or []), str(c.get("prompt_ha") or ""),
                                        usuario=usuario, dispositivo=dispositivo,
                                        voz_token=str(c.get("voz_token") or "") or None)
        except ErroCerebro as e:
            return web.json_response({"tipo": "resposta", "texto": str(e), "continuar": False})
        return web.json_response(r.como_dict())

    async def voz_audio(request: web.Request) -> web.Response:
        """Áudio de um pedido (cópia do que foi para o STT) -> token com a assinatura da voz. O áudio é descartado
        aqui mesmo: não vai para disco, log nem nuvem."""
        voz = cerebro.ferramentas.voz
        if voz is None or not voz.disponivel:
            return web.json_response({"token": None, "motivo": "desligado"})
        c = await _corpo(request)
        try:
            dados = base64.b64decode(str(c.get("audio") or ""), validate=True)
            taxa, canais = int(c.get("taxa") or 16000), int(c.get("canais") or 1)
        except (binascii.Error, ValueError) as e:
            raise web.HTTPBadRequest(text="áudio inválido") from e
        from .voz import pcm_de_bytes
        pcm = pcm_de_bytes(dados, taxa, canais)
        del dados
        token = await asyncio.to_thread(voz.receber_audio, pcm)
        return web.json_response({"token": token})

    async def voz_texto(request: web.Request) -> web.Response:
        """Fala na nuvem (1.9.0): áudio do pedido -> texto, pelo portal (Groq). 503 = a integração usa o STT local."""
        if transcrever is None:
            return web.json_response({"erro": "fala na nuvem indisponível"}, status=503)
        c = await _corpo(request)
        try:
            dados = base64.b64decode(str(c.get("audio") or ""), validate=True)
            taxa, canais = int(c.get("taxa") or 16000), int(c.get("canais") or 1)
        except (binascii.Error, ValueError) as e:
            raise web.HTTPBadRequest(text="áudio inválido") from e
        if not dados or taxa <= 0 or canais not in (1, 2):
            raise web.HTTPBadRequest(text="áudio inválido")
        try:
            texto = await transcrever(wav_de_pcm(dados, taxa, canais))
        except Exception as e:  # noqa: BLE001 - qualquer falha da nuvem cai no STT local da integração
            log.warning("Fala na nuvem falhou (%s); a integração usa o STT local.", e)
            return web.json_response({"erro": str(e) or type(e).__name__}, status=502)
        return web.json_response({"texto": texto})

    async def continuar(request: web.Request) -> web.Response:
        c = await _corpo(request)
        try:
            r = await cerebro.continuar(str(c.get("rodada") or ""), list(c.get("resultados") or []))
        except ErroCerebro as e:
            return web.json_response({"tipo": "resposta", "texto": str(e), "continuar": False})
        return web.json_response(r.como_dict())

    async def uso(request: web.Request) -> web.Response:
        return web.json_response({"uso": cerebro.banco.resumo_uso(request.query.get("desde", ""))})

    async def relatorio(request: web.Request) -> web.Response:
        """Relatório de falhas (padrão: últimos 7 dias), para o Portal."""
        from .erros import relatorio as gerar
        try:
            dias = max(1, min(90, int(request.query.get("dias", "7"))))
        except ValueError:
            dias = 7
        return web.json_response(gerar(cerebro.banco, dias=dias))

    app = web.Application(middlewares=[autenticar], client_max_size=4 * 1024 * 1024)
    app.router.add_get("/v1/saude", saude)
    app.router.add_post("/v1/conversa", conversa)
    app.router.add_post("/v1/continuar", continuar)
    app.router.add_post("/v1/voz/audio", voz_audio)
    app.router.add_post("/v1/voz/texto", voz_texto)
    app.router.add_get("/v1/uso", uso)
    app.router.add_get("/v1/relatorio", relatorio)
    return app
