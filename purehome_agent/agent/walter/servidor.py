"""Servidor HTTP interno (rede do Supervisor, porta 8099) que a integração `walter` chama."""
from __future__ import annotations

import hmac
import logging
from typing import Any

from aiohttp import web

from .. import VERSION
from .cerebro import Cerebro, ErroCerebro

log = logging.getLogger("purehome.walter")


def criar_app(cerebro: Cerebro, token: str) -> web.Application:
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
            r = await cerebro.conversar(str(c.get("conversa_id") or "sem-id"), texto,
                                        list(c.get("ferramentas") or []), str(c.get("prompt_ha") or ""),
                                        usuario=usuario, dispositivo=dispositivo)
        except ErroCerebro as e:
            return web.json_response({"tipo": "resposta", "texto": str(e), "continuar": False})
        return web.json_response(r.como_dict())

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

    app = web.Application(middlewares=[autenticar])
    app.router.add_get("/v1/saude", saude)
    app.router.add_post("/v1/conversa", conversa)
    app.router.add_post("/v1/continuar", continuar)
    app.router.add_get("/v1/uso", uso)
    app.router.add_get("/v1/relatorio", relatorio)
    return app
