"""Reserva pela OpenAI (1.16.27): o Claude recusa (crédito acabou) e o pedido segue pela Responses API.

Rodar (na pasta purehome_agent):  python -m unittest tests.test_reserva -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any

import aiohttp
import anthropic
from aiohttp import web
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter import reserva as mod_reserva  # noqa: E402
from agent.walter.cerebro import Cerebro, ErroCerebro, PedidoFerramentas, Resposta  # noqa: E402
from test_walter import LUZ, Base  # noqa: E402

SEM_CREDITO = {"type": "error", "error": {"type": "invalid_request_error",
                                          "message": "Your credit balance is too low to access the Anthropic API."}}


class TestReserva(Base):
    async def montar(self, respostas_openai: list[dict[str, Any]] | None) -> tuple[Cerebro, list[dict], list[dict]]:
        claude: list[dict[str, Any]] = []
        openai: list[dict[str, Any]] = []

        async def mensagens(request: web.Request) -> web.Response:
            claude.append(await request.json())
            return web.json_response(SEM_CREDITO, status=400)

        async def responses(request: web.Request) -> web.Response:
            openai.append(await request.json())
            if respostas_openai is None:
                return web.json_response({"error": {"message": "fora do ar"}}, status=503)
            return web.json_response(respostas_openai.pop(0))

        app = web.Application()
        app.router.add_post("/v1/messages", mensagens)
        app.router.add_post("/v1/responses", responses)
        srv = TestServer(app)
        await srv.start_server()
        self.addAsyncCleanup(srv.close)
        cliente = anthropic.AsyncAnthropic(api_key="teste", base_url=str(srv.make_url("")), max_retries=0)
        self.addAsyncCleanup(cliente.close)
        sessao = aiohttp.ClientSession()
        self.addAsyncCleanup(sessao.close)
        url_antiga = mod_reserva.URL
        mod_reserva.URL = str(srv.make_url("/v1/responses"))
        self.addCleanup(setattr, mod_reserva, "URL", url_antiga)
        cer = Cerebro(cliente, self.banco, self.ferr)
        cer.reserva = mod_reserva.Reserva(sessao, "chave-teste", "gpt-teste")
        return cer, claude, openai

    async def test_sem_credito_segue_pela_reserva_com_ferramenta(self) -> None:
        cer, claude, openai = await self.montar([
            {"status": "completed", "output": [{"type": "function_call", "call_id": "c1", "name": "HassTurnOn",
                                                "arguments": "{\"name\": \"escritório\"}"}],
             "usage": {"input_tokens": 100, "output_tokens": 10}},
            {"status": "completed", "output": [{"type": "message", "role": "assistant",
                                                "content": [{"type": "output_text", "text": "Pronto, liguei."}]}],
             "usage": {"input_tokens": 120, "output_tokens": 5}},
        ])
        r = await cer.conversar("c1", "liga o escritório", [LUZ])
        assert isinstance(r, PedidoFerramentas), r
        self.assertEqual(r.chamadas, [{"id": "c1", "nome": "HassTurnOn", "args": {"name": "escritório"}}])
        r2 = await cer.continuar(r.rodada, [{"id": "c1", "conteudo": {"response_type": "action_done"}, "erro": False}])
        self.assertEqual(r2, Resposta("Pronto, liguei.", False))

        primeiro, segundo = openai
        self.assertEqual(primeiro["model"], "gpt-teste")
        self.assertTrue(primeiro["instructions"])
        self.assertIn("liga o escritório", str(primeiro["input"][-1]["content"]))
        nomes = [f["name"] for f in primeiro["tools"]]
        self.assertIn("HassTurnOn", nomes)
        self.assertNotIn("web_search", nomes)
        tipos = [i.get("type") for i in segundo["input"]]
        self.assertIn("function_call", tipos)
        saida = next(i for i in segundo["input"] if i.get("type") == "function_call_output")
        self.assertEqual(saida["call_id"], "c1")
        self.assertIn("action_done", saida["output"])
        self.assertEqual(len(claude), 2)  # o Claude foi tentado antes, nas duas rodadas

    async def test_reserva_tambem_fora_fala_o_erro_de_antes(self) -> None:
        cer, _, openai = await self.montar(None)
        with self.assertRaises(ErroCerebro):  # vira a frase falada de sempre ("Não peguei essa...")
            await cer.conversar("c1", "liga o escritório", [LUZ])
        self.assertEqual(len(openai), 1)

    async def test_sem_chave_nao_tenta_reserva(self) -> None:
        cer, _, openai = await self.montar([])
        cer.reserva = None
        with self.assertRaises(ErroCerebro):
            await cer.conversar("c1", "liga o escritório", [LUZ])
        self.assertEqual(openai, [])

    def test_traducao_pula_thinking_e_marca_erro(self) -> None:
        itens = mod_reserva.para_openai([
            {"role": "user", "content": "oi"},
            {"role": "assistant", "content": [{"type": "thinking", "thinking": "x", "signature": "s"},
                                              {"type": "text", "text": "vou ver"},
                                              {"type": "tool_use", "id": "t1", "name": "a", "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "falhou", "is_error": True}]},
        ])
        self.assertEqual([i.get("type") or i["role"] for i in itens], ["user", "assistant", "function_call", "function_call_output"])
        self.assertEqual(itens[-1]["output"], "ERRO: falhou")


if __name__ == "__main__":
    unittest.main()
