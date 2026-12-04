"""Testes do módulo Walter: memória, lista de compras, laço com o Claude (servidor falso) e servidor interno.

Rodar (na pasta purehome_agent):  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import aiohttp  # noqa: E402
import anthropic  # noqa: E402

from agent.walter.banco import Banco, normalizar  # noqa: E402
from agent.walter.cerebro import Cerebro, PedidoFerramentas, Resposta  # noqa: E402
from agent.walter.config import carregar, token_local  # noqa: E402
from agent.walter.ferramentas import DEFINICOES, Ferramentas  # noqa: E402
from agent.walter.ha import HACoreREST, HAErro, ListaCompras  # noqa: E402
from agent.walter.instalador import instalar  # noqa: E402
from agent.walter.persona import contexto_dinamico, montar_sistema  # noqa: E402
from agent.walter.servidor import criar_app  # noqa: E402

INTEGRACAO = Path(__file__).resolve().parents[1] / "integracao" / "walter"


# ───────────── falsos ─────────────
class HAFalso:
    """Lista de compras em memória com a mesma forma de resposta do HA."""

    def __init__(self, entidades: list[dict[str, Any]] | None = None) -> None:
        self.itens: list[str] = []
        self.chamadas: list[tuple[str, str, dict[str, Any]]] = []
        self.entidades = entidades if entidades is not None else [
            {"entity_id": "todo.lista_de_compras", "attributes": {"friendly_name": "Lista de compras"}},
            {"entity_id": "light.escritorio", "attributes": {}},
        ]

    async def estados(self) -> list[dict[str, Any]]:
        return self.entidades

    async def servico(self, dominio: str, servico: str, dados: dict[str, Any], resposta: bool = False) -> Any:
        self.chamadas.append((dominio, servico, dados))
        ent = dados.get("entity_id")
        if servico == "get_items":
            return {"changed_states": [], "service_response": {ent: {"items": [
                {"summary": i, "uid": str(n), "status": "needs_action"} for n, i in enumerate(self.itens)]}}}
        if servico == "add_item":
            self.itens.append(dados["item"])
        if servico == "remove_item":
            self.itens.remove(dados["item"])
        return []


def msg(conteudo: list[dict[str, Any]], parada: str = "end_turn") -> dict[str, Any]:
    return {"id": "msg_x", "type": "message", "role": "assistant", "model": "claude-haiku-5-5", "content": conteudo,
            "stop_reason": parada, "stop_sequence": None,
            "usage": {"input_tokens": 100, "output_tokens": 20, "cache_read_input_tokens": 80, "cache_creation_input_tokens": 0}}


def texto(t: str) -> dict[str, Any]:
    return {"type": "text", "text": t}


def uso(tid: str, nome: str, args: dict[str, Any]) -> dict[str, Any]:
    return {"type": "tool_use", "id": tid, "name": nome, "input": args}


class ClaudeFalso:
    """Servidor /v1/messages que devolve respostas roteirizadas e guarda os pedidos recebidos."""

    def __init__(self, roteiro: list[dict[str, Any]], status: int = 200) -> None:
        self.roteiro = list(roteiro)
        self.status = status
        self.pedidos: list[dict[str, Any]] = []

    def app(self) -> web.Application:
        async def mensagens(request: web.Request) -> web.Response:
            self.pedidos.append(await request.json())
            if self.status != 200:
                return web.json_response({"type": "error", "error": {"type": "authentication_error", "message": "x"}},
                                         status=self.status)
            return web.json_response(self.roteiro.pop(0))

        app = web.Application()
        app.router.add_post("/v1/messages", mensagens)
        return app


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.banco = Banco(Path(self.tmp.name) / "walter.db")
        self.ha = HAFalso()
        self.ferr = Ferramentas(self.banco, ListaCompras(self.ha))

    async def asyncTearDown(self) -> None:
        self.banco.fechar()
        self.tmp.cleanup()

    async def cerebro(self, roteiro: list[dict[str, Any]], status: int = 200) -> tuple[Cerebro, ClaudeFalso]:
        falso = ClaudeFalso(roteiro, status)
        srv = TestServer(falso.app())
        await srv.start_server()
        self.addAsyncCleanup(srv.close)
        cliente = anthropic.AsyncAnthropic(api_key="teste", base_url=str(srv.make_url("")), max_retries=0)
        self.addAsyncCleanup(cliente.close)
        return Cerebro(cliente, self.banco, self.ferr), falso


# ───────────── memória ─────────────
class TestMemoria(Base):
    async def test_lembrar_buscar_esquecer(self) -> None:
        a = self.banco.lembrar("O Bruno gosta do escritório a 23 graus", "preferencia")
        self.banco.lembrar("A filha se chama Ana", "pessoa")
        self.assertEqual([m.id for m in self.banco.buscar("escritorio")], [a.id])  # sem acento acha com acento
        self.assertEqual(len(self.banco.buscar("")), 2)
        self.assertEqual(self.banco.esquecer([a.id]), 1)
        self.assertEqual(self.banco.buscar("escritorio"), [])
        self.assertEqual(self.banco.esquecer([a.id]), 0)

    async def test_nao_duplica(self) -> None:
        a = self.banco.lembrar("Café sem açúcar", "preferencia")
        b = self.banco.lembrar("  café   sem açúcar ", "preferencia")
        self.assertEqual(a.id, b.id)
        self.assertEqual(len(self.banco.buscar("")), 1)

    async def test_categoria_invalida_vira_fato(self) -> None:
        self.assertEqual(self.banco.lembrar("x y z", "qualquer").categoria, "fato")

    async def test_texto_vazio(self) -> None:
        conteudo, erro = await self.ferr.executar("memoria_lembrar", {"texto": "  ", "categoria": "fato"})
        self.assertTrue(erro)

    async def test_ferramentas_memoria(self) -> None:
        c, erro = await self.ferr.executar("memoria_lembrar", {"texto": "Rotina: café às 7h", "categoria": "rotina"})
        self.assertFalse(erro)
        self.assertIn("[1]", c)
        c, _ = await self.ferr.executar("memoria_buscar", {"consulta": "cafe"})
        self.assertIn("Rotina: café às 7h", c)
        c, _ = await self.ferr.executar("memoria_esquecer", {"ids": [1]})
        self.assertIn("1 lembrança", c)
        c, _ = await self.ferr.executar("memoria_buscar", {"consulta": ""})
        self.assertEqual(c, "Nada encontrado na memória.")

    async def test_uso(self) -> None:
        self.banco.registrar_uso("claude", "m", 10, 2, 5, 1, 0.5)
        self.banco.registrar_uso("claude", "m", 1, 1)
        r = self.banco.resumo_uso()
        self.assertEqual(r[0]["chamadas"], 2)
        self.assertEqual(r[0]["entrada"], 11)

    def test_normalizar(self) -> None:
        self.assertEqual(normalizar("Açúcar Café"), "acucar cafe")


# ───────────── lista de compras ─────────────
class TestCompras(Base):
    async def test_adicionar_ler_remover(self) -> None:
        c, erro = await self.ferr.executar("compras_adicionar", {"itens": ["leite", "Pão"]})
        self.assertFalse(erro)
        self.assertEqual(json.loads(c)["adicionados"], ["leite", "Pão"])
        c, _ = await self.ferr.executar("compras_adicionar", {"itens": ["LEITE"]})
        self.assertEqual(json.loads(c)["adicionados"], [])
        c, _ = await self.ferr.executar("compras_ler", {})
        self.assertEqual(json.loads(c)["itens"], ["leite", "Pão"])
        c, _ = await self.ferr.executar("compras_remover", {"itens": ["pão", "ovo"]})
        self.assertEqual(json.loads(c), {"removidos": ["Pão"], "nao_encontrados": ["ovo"]})
        self.assertEqual(self.ha.itens, ["leite"])
        self.assertTrue(all(ch[2]["entity_id"] == "todo.lista_de_compras" for ch in self.ha.chamadas))

    async def test_lista_vazia(self) -> None:
        c, _ = await self.ferr.executar("compras_ler", {})
        self.assertEqual(c, "A lista de compras está vazia.")

    async def test_sem_lista_no_ha(self) -> None:
        ferr = Ferramentas(self.banco, ListaCompras(HAFalso(entidades=[])))
        c, erro = await ferr.executar("compras_ler", {})
        self.assertTrue(erro)
        self.assertIn("Lista de compras", c)

    async def test_entidade_configurada(self) -> None:
        ha = HAFalso(entidades=[])
        await Ferramentas(self.banco, ListaCompras(ha, "todo.mercado")).executar("compras_adicionar", {"itens": ["arroz"]})
        self.assertEqual(ha.chamadas[-1], ("todo", "add_item", {"entity_id": "todo.mercado", "item": "arroz"}))

    async def test_rest_do_ha(self) -> None:
        """HACoreREST fala com /core/api do Supervisor com o token e ?return_response."""
        vistos: list[str] = []

        async def servico(request: web.Request) -> web.Response:
            vistos.append(f"{request.path_qs} {request.headers.get('Authorization')}")
            return web.json_response({"service_response": {"todo.x": {"items": [{"summary": "café"}]}}})

        async def erro(_: web.Request) -> web.Response:
            return web.Response(status=500, text="falhou")

        app = web.Application()
        app.router.add_post("/core/api/services/todo/get_items", servico)
        app.router.add_get("/core/api/states", erro)
        srv = TestServer(app)
        await srv.start_server()
        self.addAsyncCleanup(srv.close)
        async with aiohttp.ClientSession() as s:
            ha = HACoreREST(s, str(srv.make_url("")), "tok")
            self.assertEqual(await ListaCompras(ha, "todo.x").ler(), ["café"])
            with self.assertRaises(HAErro):
                await ha.estados()
        self.assertEqual(vistos, ["/core/api/services/todo/get_items?return_response Bearer tok"])


# ───────────── cérebro ─────────────
LUZ = {"name": "HassTurnOn", "description": "Liga", "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}}}


class TestCerebro(Base):
    async def test_resposta_simples_e_pergunta(self) -> None:
        cer, falso = await self.cerebro([msg([texto("Qual cômodo?")])])
        r = await cer.conversar("c1", "liga a luz", [LUZ], "Entidades: escritório")
        self.assertEqual(r, Resposta("Qual cômodo?", True))
        p = falso.pedidos[0]
        self.assertEqual(p["model"], "claude-haiku-5-5")
        self.assertEqual(p["output_config"], {"effort": "low"})
        self.assertEqual(p["system"][0]["cache_control"], {"type": "ephemeral"})
        self.assertIn("Walter", p["system"][0]["text"])
        self.assertIn("Entidades: escritório", p["system"][1]["text"])
        self.assertEqual([t["name"] for t in p["tools"]][:1], ["HassTurnOn"])
        self.assertIn("memoria_lembrar", [t["name"] for t in p["tools"]])
        self.assertEqual(self.banco.resumo_uso()[0]["entrada"], 100)

    async def test_ferramenta_propria_roda_no_addon(self) -> None:
        cer, falso = await self.cerebro([
            msg([uso("t1", "compras_adicionar", {"itens": ["leite"]})], "tool_use"),
            msg([texto("Pronto, coloquei leite na lista.")]),
        ])
        r = await cer.conversar("c1", "põe leite na lista", [LUZ])
        self.assertEqual(r, Resposta("Pronto, coloquei leite na lista.", False))
        self.assertEqual(self.ha.itens, ["leite"])
        ultimo = falso.pedidos[1]["messages"][-1]
        self.assertEqual(ultimo["role"], "user")
        self.assertEqual(ultimo["content"][0]["tool_use_id"], "t1")
        # a resposta do modelo volta inteira no histórico (inclusive o bloco tool_use)
        self.assertEqual(falso.pedidos[1]["messages"][1]["content"][0]["type"], "tool_use")

    async def test_ferramenta_do_ha_volta_para_a_integracao(self) -> None:
        cer, falso = await self.cerebro([
            msg([texto("Já vou ligar."), uso("t1", "HassTurnOn", {"name": "escritório"}),
                 uso("t2", "memoria_lembrar", {"texto": "O escritório é usado de manhã", "categoria": "rotina"})], "tool_use"),
            msg([texto("Pronto, liguei o escritório.")]),
        ])
        r = await cer.conversar("c1", "liga o escritório", [LUZ])
        self.assertIsInstance(r, PedidoFerramentas)
        assert isinstance(r, PedidoFerramentas)
        self.assertEqual(r.chamadas, [{"id": "t1", "nome": "HassTurnOn", "args": {"name": "escritório"}}])
        self.assertEqual(len(self.banco.buscar("escritorio")), 1)  # a ferramenta própria já rodou

        r2 = await cer.continuar(r.rodada, [{"id": "t1", "conteudo": {"response_type": "action_done"}, "erro": False}])
        self.assertEqual(r2, Resposta("Pronto, liguei o escritório.", False))
        blocos = falso.pedidos[1]["messages"][-1]["content"]
        self.assertEqual([b["tool_use_id"] for b in blocos], ["t1", "t2"])  # mesma ordem dos tool_use
        self.assertIn("action_done", blocos[0]["content"])

    async def test_rodada_desconhecida(self) -> None:
        cer, _ = await self.cerebro([])
        from agent.walter.cerebro import ErroCerebro
        with self.assertRaises(ErroCerebro):
            await cer.continuar("nada", [])

    async def test_historico_entre_frases(self) -> None:
        cer, falso = await self.cerebro([msg([texto("Qual cômodo?")]), msg([texto("Pronto.")])])
        await cer.conversar("c1", "liga a luz", [])
        await cer.conversar("c1", "do escritório", [])
        self.assertEqual([m["role"] for m in falso.pedidos[1]["messages"]], ["user", "assistant", "user"])

    async def test_memoria_entra_no_contexto(self) -> None:
        self.banco.lembrar("A filha se chama Ana", "pessoa")
        cer, falso = await self.cerebro([msg([texto("Oi!")])])
        await cer.conversar("c2", "oi", [])
        self.assertIn("A filha se chama Ana", falso.pedidos[0]["system"][1]["text"])

    async def test_chave_recusada_vira_frase(self) -> None:
        from agent.walter.cerebro import ErroCerebro
        cer, _ = await self.cerebro([], status=401)
        with self.assertRaises(ErroCerebro) as ctx:
            await cer.conversar("c1", "oi", [])
        self.assertIn("chave", str(ctx.exception))

    async def test_recusa(self) -> None:
        cer, _ = await self.cerebro([msg([], "refusal")])
        r = await cer.conversar("c1", "x", [])
        self.assertEqual(r.texto, "Desculpe, não posso ajudar com isso.")

    async def test_limite_de_rodadas(self) -> None:
        cer, _ = await self.cerebro([msg([uso(f"t{i}", "compras_ler", {})], "tool_use") for i in range(8)])
        r = await cer.conversar("c1", "x", [])
        self.assertIn("me enrolei", r.texto)

    async def test_luna(self) -> None:
        self.assertIn("Luna", montar_sistema("luna"))
        self.assertIn("instalada", montar_sistema("luna"))
        self.assertIn("Walter", montar_sistema("desconhecida"))
        self.assertIn("Use 21 graus", montar_sistema("walter", "Use 21 graus"))

    def test_contexto(self) -> None:
        from datetime import datetime
        t = contexto_dinamico([], "", datetime(2026, 12, 4, 15, 30))
        self.assertIn("sexta-feira, 04/12/2026 15:30", t)

    def test_definicoes_validas(self) -> None:
        for d in DEFINICOES:
            self.assertRegex(d["name"], r"^[a-zA-Z0-9_-]{1,64}$")
            self.assertFalse(d["input_schema"]["additionalProperties"])


# ───────────── servidor e instalação ─────────────
class TestServidor(Base):
    async def test_autenticacao_e_rotas(self) -> None:
        cer, _ = await self.cerebro([msg([texto("Oi, tudo bem?")])])
        async with TestClient(TestServer(criar_app(cer, "segredo"))) as c:
            self.assertEqual((await c.get("/v1/saude")).status, 401)
            self.assertEqual((await c.get("/v1/saude", headers={"Authorization": "Bearer errado"})).status, 401)
            h = {"Authorization": "Bearer segredo"}
            self.assertTrue((await (await c.get("/v1/saude", headers=h)).json())["ok"])
            r = await (await c.post("/v1/conversa", json={"conversa_id": "a", "texto": "oi", "ferramentas": []}, headers=h)).json()
            self.assertEqual(r, {"tipo": "resposta", "texto": "Oi, tudo bem?", "continuar": True})
            r = await (await c.post("/v1/continuar", json={"rodada": "x", "resultados": []}, headers=h)).json()
            self.assertEqual(r["tipo"], "resposta")
            self.assertEqual((await c.post("/v1/conversa", data="x", headers=h)).status, 400)
            self.assertIn("uso", await (await c.get("/v1/uso", headers=h)).json())


class TestInstalacao(unittest.TestCase):
    def test_copia_e_atualiza(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            (cfg / "configuration.yaml").write_text("")
            self.assertEqual(instalar("http://addon:8099", "tok", INTEGRACAO, cfg), "nova")
            destino = cfg / "custom_components" / "walter"
            self.assertTrue((destino / "conversation.py").exists())
            self.assertEqual(json.loads((destino / "conexao.json").read_text()), {"url": "http://addon:8099", "token": "tok"})
            self.assertEqual(oct((destino / "conexao.json").stat().st_mode & 0o777), "0o600")
            self.assertEqual(instalar("http://addon:8099", "tok", INTEGRACAO, cfg), "igual")
            m = destino / "manifest.json"
            m.write_text(json.dumps({**json.loads(m.read_text()), "version": "0.9.0"}))
            self.assertEqual(instalar("http://addon:8099", "tok", INTEGRACAO, cfg), "atualizada")

    def test_versao_da_integracao_acompanha_o_addon(self) -> None:
        import re
        from agent import VERSION
        manifest = json.loads((INTEGRACAO / "manifest.json").read_text())
        config = (INTEGRACAO.parents[1] / "config.yaml").read_text()
        self.assertEqual(manifest["version"], VERSION)
        self.assertEqual(re.search(r'version: "([^"]+)"', config).group(1), VERSION)

    def test_opcoes_e_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "options.json"
            p.write_text(json.dumps({"walter_ativo": True, "persona": "LUNA", "esforco": "x", "anthropic_api_key": " k "}))
            o = carregar(p)
            self.assertEqual((o.ativo, o.persona, o.esforco, o.anthropic_api_key, o.modelo),
                             (True, "luna", "low", "k", "claude-haiku-5-5"))
            self.assertFalse(carregar(Path(tmp) / "nao_existe.json").ativo)
            p.write_text(json.dumps({"persona": "aluna"}))
            self.assertEqual(carregar(p).persona, "luna")
            t1 = token_local(Path(tmp))
            self.assertEqual(t1, token_local(Path(tmp)))
            self.assertGreater(len(t1), 30)


if __name__ == "__main__":
    unittest.main()
