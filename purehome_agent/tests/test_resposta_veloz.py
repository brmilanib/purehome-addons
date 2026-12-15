"""Resposta veloz (1.16.20): speed="fast" no Claude, e volta à velocidade normal se a Anthropic recusar.

Rodar (na pasta purehome_agent):  python -m unittest tests.test_resposta_veloz -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any

import anthropic
from aiohttp import web
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter.cerebro import Cerebro  # noqa: E402
from test_walter import Base, msg, texto  # noqa: E402


class TestRespostaVeloz(Base):
    async def montar(self, recusa: tuple[int, str, str] | None, veloz: bool = True) -> tuple[Cerebro, list[dict]]:
        pedidos: list[dict[str, Any]] = []

        async def mensagens(request: web.Request) -> web.Response:
            p = await request.json()
            pedidos.append(p)
            if recusa and p.get("speed") == "fast":
                status, tipo, texto_erro = recusa
                return web.json_response({"type": "error", "error": {"type": tipo, "message": texto_erro}},
                                         status=status)
            return web.json_response(msg([texto("Oi.")]))

        app = web.Application()
        app.router.add_post("/v1/messages", mensagens)
        srv = TestServer(app)
        await srv.start_server()
        self.addAsyncCleanup(srv.close)
        cliente = anthropic.AsyncAnthropic(api_key="teste", base_url=str(srv.make_url("")), max_retries=0)
        self.addAsyncCleanup(cliente.close)
        return Cerebro(cliente, self.banco, self.ferr, veloz=veloz), pedidos

    async def test_manda_speed_fast(self) -> None:
        cer, pedidos = await self.montar(None)
        r = await cer.conversar("c1", "oi", [])
        self.assertEqual(r.texto, "Oi.")
        self.assertEqual([p.get("speed") for p in pedidos], ["fast"])

    async def test_desligado_nao_manda(self) -> None:
        cer, pedidos = await self.montar(None, veloz=False)
        await cer.conversar("c1", "oi", [])
        self.assertNotIn("speed", pedidos[0])

    async def test_limite_volta_ao_normal_so_neste_pedido(self) -> None:
        cer, pedidos = await self.montar((429, "rate_limit_error", "fast mode rate limit"))
        r = await cer.conversar("c1", "oi", [])
        self.assertEqual(r.texto, "Oi.")
        self.assertEqual([p.get("speed") for p in pedidos], ["fast", None])
        self.assertTrue(cer.veloz)

    async def test_modelo_sem_modo_rapido_desliga(self) -> None:
        cer, pedidos = await self.montar((400, "invalid_request_error", "speed fast is not supported for this model"))
        await cer.conversar("c1", "oi", [])
        await cer.conversar("c2", "oi de novo", [])
        self.assertEqual([p.get("speed") for p in pedidos], ["fast", None, None])
        self.assertFalse(cer.veloz)


if __name__ == "__main__":
    unittest.main()
