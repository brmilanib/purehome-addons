"""Testes da 1.3.1: REST do core pelo Supervisor resistente ao reinício do Home Assistant (502/503/504 e conexão
keep-alive morta), e leitura de uma entidade só.

Rodar (na pasta purehome_agent):  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import aiohttp  # noqa: E402
from aiohttp import web  # noqa: E402
from aiohttp.test_utils import TestServer  # noqa: E402

from agent.walter.ha import HACoreREST, HAErro  # noqa: E402


class CoreFalso:
    """Proxy do Supervisor falso: responde a sequência de status roteirizada (depois disso, 200).
    "cair" fecha a conexão sem resposta, como uma keep-alive que morreu no reinício do HA."""

    def __init__(self, roteiro: list[int | str]) -> None:
        self.roteiro = list(roteiro)
        self.pedidos: list[tuple[str, str, Any, str]] = []

    def app(self) -> web.Application:
        async def tudo(request: web.Request) -> web.StreamResponse:
            corpo = await request.json() if request.can_read_body else None
            self.pedidos.append((request.method, request.path_qs, corpo, request.headers.get("Authorization", "")))
            passo = self.roteiro.pop(0) if self.roteiro else 200
            if passo == "cair":
                assert request.transport is not None
                request.transport.close()
                return web.Response()
            if passo != 200:
                return web.Response(status=int(passo), text=f"{passo}: erro")
            if request.path == "/core/api/states/weather.x":
                return web.json_response({"entity_id": "weather.x", "state": "sunny"})
            if request.path.startswith("/core/api/states/"):
                return web.Response(status=404, text="Entity not found.")
            if request.path == "/core/api/states":
                return web.json_response([{"entity_id": "light.sala"}])
            if request.path == "/core/api/config/config_entries/flow":
                return web.json_response({"flow_id": "f1", "type": "form"})
            if request.path == "/core/api/config/config_entries/flow/f1":
                recusa = corpo["entity_id"] == "switch.ja_e_luz"
                return web.json_response({"type": "abort", "reason": "already_configured"} if recusa
                                         else {"type": "create_entry", "result": {"entry_id": "e1"}})
            return web.json_response({"service_response": {"ok": True}})

        app = web.Application()
        app.router.add_route("*", "/{caminho:.*}", tudo)
        return app


class TestHACoreREST(unittest.IsolatedAsyncioTestCase):
    async def core(self, roteiro: list[int | str]) -> tuple[HACoreREST, CoreFalso]:
        falso = CoreFalso(roteiro)
        srv = TestServer(falso.app())
        await srv.start_server()
        self.addAsyncCleanup(srv.close)
        sessao = aiohttp.ClientSession()
        self.addAsyncCleanup(sessao.close)
        ha = HACoreREST(sessao, base=str(srv.make_url("")), token="tok")
        ha.ESPERAS = (0.0, 0.0, 0.0)
        self.addAsyncCleanup(ha.fechar)
        return ha, falso

    async def test_502_e_depois_200(self) -> None:
        ha, falso = await self.core([502, 502])
        self.assertEqual(await ha.estados(), [{"entity_id": "light.sala"}])
        self.assertEqual(len(falso.pedidos), 3)
        self.assertTrue(all(p[3] == "Bearer tok" for p in falso.pedidos))

    async def test_desiste_depois_de_quatro_tentativas(self) -> None:
        ha, falso = await self.core([503, 503, 503, 503, 503])
        with self.assertRaisesRegex(HAErro, r"não respondeu \(HTTP 503\)"):
            await ha.estados()
        self.assertEqual(len(falso.pedidos), 4)
        self.assertEqual(await ha.estados(), [{"entity_id": "light.sala"}])  # depois volta a funcionar

    async def test_outros_erros_nao_repetem(self) -> None:
        for status in (500, 401, 400):
            ha, falso = await self.core([status])
            with self.assertRaisesRegex(HAErro, f"HTTP {status}"):
                await ha.estados()
            self.assertEqual(len(falso.pedidos), 1)

    async def test_conexao_morta_repete_em_sessao_nova(self) -> None:
        # POST: o aiohttp não repete sozinho (num GET ele já repete uma vez), então quem repete é o HACoreREST
        ha, falso = await self.core(["cair"])
        self.assertEqual(await ha.servico("light", "turn_on", {"entity_id": "light.sala"}),
                         {"service_response": {"ok": True}})
        self.assertEqual(len(falso.pedidos), 2)
        self.assertIsNotNone(ha._propria)  # segue na sessão nova, que fecha a conexão a cada pedido
        self.assertTrue(ha._propria.connector.force_close)
        self.assertEqual(await ha.estados(), [{"entity_id": "light.sala"}])
        await ha.fechar()
        self.assertTrue(ha._propria.closed)

    async def test_servico_com_resposta_depois_de_504(self) -> None:
        ha, falso = await self.core([504])
        r = await ha.servico("weather", "get_forecasts", {"entity_id": "weather.x", "type": "daily"}, resposta=True)
        self.assertEqual(r, {"service_response": {"ok": True}})
        self.assertEqual([p[:3] for p in falso.pedidos], [
            ("POST", "/core/api/services/weather/get_forecasts?return_response",
             {"entity_id": "weather.x", "type": "daily"})] * 2)

    async def test_mostrar_interruptor_como_luz(self) -> None:
        ha, falso = await self.core([])
        self.assertEqual(await ha.mostrar_como_luz("switch.lustre"), "e1")
        self.assertEqual([(m, c, b) for m, c, b, _ in falso.pedidos], [
            ("POST", "/core/api/config/config_entries/flow", {"handler": "switch_as_x"}),
            ("POST", "/core/api/config/config_entries/flow/f1",
             {"entity_id": "switch.lustre", "target_domain": "light", "invert": False}),
        ])
        with self.assertRaisesRegex(HAErro, "already_configured"):
            await ha.mostrar_como_luz("switch.ja_e_luz")

    async def test_estado_de_uma_entidade(self) -> None:
        ha, falso = await self.core([502])
        self.assertEqual(await ha.estado("weather.x"), {"entity_id": "weather.x", "state": "sunny"})
        self.assertIsNone(await ha.estado("weather.nao_existe"))  # 404 vira None, sem repetir
        self.assertEqual([p[1] for p in falso.pedidos],
                         ["/core/api/states/weather.x", "/core/api/states/weather.x", "/core/api/states/weather.nao_existe"])

    async def test_404_fora_de_estado_continua_erro(self) -> None:
        ha, _ = await self.core([404])
        with self.assertRaisesRegex(HAErro, "HTTP 404"):
            await ha.estados()

    async def test_sem_servidor(self) -> None:
        sessao = aiohttp.ClientSession()
        self.addAsyncCleanup(sessao.close)
        ha = HACoreREST(sessao, base="http://127.0.0.1:9", token="tok")
        ha.ESPERAS = (0.0, 0.0, 0.0)
        self.addAsyncCleanup(ha.fechar)
        with self.assertRaisesRegex(HAErro, "não respondeu"):
            await ha.estados()


if __name__ == "__main__":
    unittest.main()
