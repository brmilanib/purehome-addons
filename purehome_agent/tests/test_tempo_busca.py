"""Testes da 1.3.0: previsão do tempo (entidade weather do HA) e busca na web do Claude, com limite diário.

Rodar (na pasta purehome_agent):  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import anthropic  # noqa: E402
from aiohttp.test_utils import TestServer  # noqa: E402

from agent.walter.banco import Banco  # noqa: E402
from agent.walter.cerebro import BUSCA_WEB, Cerebro, Resposta, _texto  # noqa: E402
from agent.walter.clima import SEM_ENTIDADE, Clima, nome_do_dia  # noqa: E402
from agent.walter.config import carregar  # noqa: E402
from agent.walter.ferramentas import DEFINICOES, Ferramentas  # noqa: E402
from agent.walter.ha import HAErro, ListaCompras  # noqa: E402
from agent.walter.persona import montar_sistema  # noqa: E402
from test_walter import LUZ, Base, ClaudeFalso, HAFalso, msg, texto, uso  # noqa: E402

TZ = timezone(timedelta(hours=-3))
AGORA = datetime(2026, 12, 5, 10, 30, tzinfo=TZ)  # sábado


def _iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).isoformat()


class _Relogio(datetime):
    @classmethod
    def now(cls, tz: Any = None) -> datetime:
        return AGORA


class HAClima(HAFalso):
    """HA falso com uma entidade weather do met.no (estado e previsões por hora e por dia)."""

    def __init__(self, entidades: list[dict[str, Any]] | None = None, por_hora: bool = True) -> None:
        super().__init__(entidades if entidades is not None else [
            {"entity_id": "weather.forecast_home", "state": "partlycloudy", "attributes": {
                "friendly_name": "Previsão Casa", "temperature": 26.4, "apparent_temperature": 27.9, "humidity": 71,
                "wind_speed": 12.6, "wind_speed_unit": "km/h", "temperature_unit": "°C"}},
            {"entity_id": "light.escritorio", "attributes": {}},
        ])
        self.por_hora = por_hora

    async def servico(self, dominio: str, servico: str, dados: dict[str, Any], resposta: bool = False) -> Any:
        if dominio != "weather":
            return await super().servico(dominio, servico, dados, resposta)
        self.chamadas.append((dominio, servico, dados))
        ent = dados["entity_id"]
        if dados["type"] == "hourly":
            if not self.por_hora:
                raise HAErro("POST /services/weather/get_forecasts: HTTP 400 type hourly not supported")
            inicio = AGORA.replace(minute=0)
            fc = [{"datetime": _iso(inicio + timedelta(hours=h)), "condition": "rainy" if h >= 5 else "cloudy",
                   "temperature": 26 - h * 0.5, "precipitation_probability": 70 if h >= 5 else 10} for h in range(30)]
        else:
            fc = [{"datetime": _iso(AGORA.replace(hour=12, minute=0) + timedelta(days=d)),
                   "condition": ["sunny", "pouring", "cloudy", "rainy", "sunny", "sunny", "sunny"][d],
                   "temperature": 29 + d, "templow": 19.6, "precipitation_probability": [0, 90, 30, 60, 0, 0, 0][d],
                   "precipitation": [0, 25.4, 1, 5, 0, 0, 0][d]} for d in range(7)]
        return {"changed_states": [], "service_response": {ent: {"forecast": fc}}}


class TestClima(unittest.IsolatedAsyncioTestCase):
    async def test_agora_traz_condicao_atual_e_proximas_horas(self) -> None:
        r = await Clima(HAClima()).prever("agora", AGORA)
        self.assertEqual(r["local"], "Previsão Casa")
        self.assertEqual(r["agora"], {"condicao": "parcialmente nublado", "temperatura": 26, "sensacao": 28,
                                      "umidade_pct": 71, "vento": 13, "unidade_vento": "km/h"})
        self.assertEqual(len(r["proximas_horas"]), 6)
        self.assertEqual(r["proximas_horas"][0], {"hora": "10h", "condicao": "nublado", "temperatura": 26,
                                                  "chance_chuva_pct": 10})
        self.assertEqual(r["proximas_horas"][5]["condicao"], "chuva")
        self.assertNotIn("dias", r)

    async def test_hoje_resume_o_resto_do_dia(self) -> None:
        r = await Clima(HAClima()).prever("hoje", AGORA)
        self.assertEqual([d["dia"] for d in r["dias"]], ["hoje"])
        self.assertEqual(r["dias"][0], {"dia": "hoje", "condicao": "sol", "maxima": 29, "minima": 20,
                                        "chance_chuva_pct": 0, "chuva_mm": 0})
        horas = [h["hora"] for h in r["proximas_horas"]]
        self.assertEqual(horas[0], "10h")
        self.assertTrue(all(int(h[:-1]) <= 23 for h in horas))  # só até o fim de hoje
        self.assertLessEqual(len(horas), 8)

    async def test_amanha_e_proximos_dias(self) -> None:
        ha = HAClima()
        r = await Clima(ha).prever("amanha", AGORA)
        self.assertEqual(r["dias"], [{"dia": "amanhã", "condicao": "chuva forte", "maxima": 30, "minima": 20,
                                      "chance_chuva_pct": 90, "chuva_mm": 25}])
        self.assertNotIn("agora", r)
        self.assertEqual([c[2]["type"] for c in ha.chamadas], ["daily"])  # amanhã não pede previsão por hora
        r = await Clima(ha).prever("proximos_dias", AGORA)
        self.assertEqual([d["dia"] for d in r["dias"]],
                         ["hoje", "amanhã", "segunda, dia 7", "terça, dia 8", "quarta, dia 9"])

    async def test_sem_previsao_por_hora_usa_so_a_diaria(self) -> None:
        r = await Clima(HAClima(por_hora=False)).prever("hoje", AGORA)
        self.assertNotIn("proximas_horas", r)
        self.assertEqual(r["dias"][0]["dia"], "hoje")

    async def test_escolha_da_entidade(self) -> None:
        outra = {"entity_id": "weather.aeroporto", "state": "sunny", "attributes": {"temperature": 30}}
        casa = {"entity_id": "weather.casa", "state": "cloudy", "attributes": {"temperature": 20}}
        self.assertEqual((await Clima(HAClima([outra, casa])).prever("agora", AGORA))["local"], "weather.casa")
        self.assertEqual((await Clima(HAClima([outra])).prever("agora", AGORA))["local"], "weather.aeroporto")
        r = await Clima(HAClima([outra, casa]), "weather.aeroporto").prever("agora", AGORA)
        self.assertEqual(r["agora"]["condicao"], "sol")
        with self.assertRaises(HAErro):
            await Clima(HAClima([outra]), "weather.nao_existe").prever("agora", AGORA)
        with self.assertRaisesRegex(HAErro, "Met.no"):
            await Clima(HAClima([])).prever("agora", AGORA)

    async def test_le_so_a_entidade_depois_da_primeira_vez(self) -> None:
        ha = HAClima()
        clima = Clima(ha)
        await clima.prever("amanha", AGORA)
        await clima.prever("amanha", AGORA)
        leituras = [c for c in ha.chamadas if c[0] == "GET"]
        self.assertEqual(leituras, [("GET", "states", {"entity_id": "weather.forecast_home"})])  # a 2ª não lê /states
        ha.entidades = [{"entity_id": "weather.nova", "state": "sunny", "attributes": {}}]  # renomeada: acha de novo
        self.assertEqual((await clima.prever("agora", AGORA))["local"], "weather.nova")
        configurada = HAClima()
        await Clima(configurada, "weather.forecast_home").prever("amanha", AGORA)
        self.assertEqual([c[0] for c in configurada.chamadas], ["GET", "weather"])

    async def test_quando_invalido_vira_hoje(self) -> None:
        r = await Clima(HAClima()).prever("depois de amanhã", AGORA)
        self.assertEqual([d["dia"] for d in r["dias"]], ["hoje"])

    def test_nome_do_dia(self) -> None:
        hoje = AGORA.date()
        self.assertEqual(nome_do_dia(hoje, hoje), "hoje")
        self.assertEqual(nome_do_dia(hoje + timedelta(days=1), hoje), "amanhã")
        self.assertEqual(nome_do_dia(hoje + timedelta(days=2), hoje), "segunda, dia 7")


class TestFerramentaTempo(Base):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.ha = HAClima()
        self.ferr = Ferramentas(self.banco, ListaCompras(self.ha))
        # a previsão de mentira tem datas fixas (5 a 9/12/2026): sem parar o relógio os testes quebram depois do dia 9
        relogio = patch("agent.walter.clima.datetime", _Relogio)
        relogio.start()
        self.addCleanup(relogio.stop)

    async def test_definicao_e_execucao(self) -> None:
        nomes = [d["name"] for d in DEFINICOES]
        self.assertIn("tempo_previsao", nomes)
        d = next(d for d in DEFINICOES if d["name"] == "tempo_previsao")
        self.assertEqual(d["input_schema"]["properties"]["quando"]["enum"], ["agora", "hoje", "amanha", "proximos_dias"])
        conteudo, erro = await self.ferr.executar("tempo_previsao", {"quando": "proximos_dias"})
        self.assertFalse(erro)
        # a previsão de mentira tem datas fixas (5 a 9/12/2026): a contagem é conferida com o relógio do teste
        self.assertIsInstance(json.loads(conteudo)["dias"], list)
        self.assertEqual(len((await self.ferr.clima.prever("proximos_dias", AGORA))["dias"]), 5)

    async def test_sem_entidade_manda_instalar_o_met_no(self) -> None:
        self.ferr = Ferramentas(self.banco, ListaCompras(HAClima([])))
        conteudo, erro = await self.ferr.executar("tempo_previsao", {"quando": "agora"})
        self.assertFalse(erro)  # resposta normal, para o modelo não virar "não tenho acesso"
        self.assertEqual(conteudo, SEM_ENTIDADE)
        self.assertIn("Met.no", conteudo)
        self.assertIn("Não diga apenas que não tem acesso", conteudo)

    async def test_ha_fora_do_ar_vira_frase_para_tentar_de_novo(self) -> None:
        class HAQuebrado(HAClima):
            async def estados(self) -> list[dict[str, Any]]:
                raise HAErro("GET /states: o Home Assistant não respondeu (HTTP 502)")
        self.ferr = Ferramentas(self.banco, ListaCompras(HAQuebrado()))
        conteudo, erro = await self.ferr.executar("tempo_previsao", {"quando": "agora"})
        self.assertTrue(erro)
        self.assertIn("tentar de novo", conteudo)
        self.assertNotIn("502", conteudo)

    async def test_entidade_configurada_que_nao_existe(self) -> None:
        self.ferr = Ferramentas(self.banco, ListaCompras(self.ha), clima=Clima(self.ha, "weather.x"))
        conteudo, erro = await self.ferr.executar("tempo_previsao", {"quando": "agora"})
        self.assertTrue(erro)
        self.assertIn("Entidade de clima", conteudo)

    async def test_no_laco_do_cerebro(self) -> None:
        cer, falso = await self.cerebro([
            msg([uso("t1", "tempo_previsao", {"quando": "amanha"})], "tool_use"),
            msg([texto("Amanhã deve chover forte, máxima de 30 graus.")]),
        ])
        r = await cer.conversar("c1", "vai chover amanhã?", [LUZ])
        self.assertEqual(r, Resposta("Amanhã deve chover forte, máxima de 30 graus.", False))
        resultado = falso.pedidos[1]["messages"][-1]["content"][0]
        self.assertEqual(resultado["tool_use_id"], "t1")
        self.assertIn("dias", json.loads(resultado["content"]))


# ───────────── busca na web ─────────────
def busca(srv_id: str = "srvtoolu_1", consulta: str = "notícias de hoje") -> list[dict[str, Any]]:
    return [
        {"type": "server_tool_use", "id": srv_id, "name": "web_search", "input": {"query": consulta}},
        {"type": "web_search_tool_result", "tool_use_id": srv_id, "content": [
            {"type": "web_search_result", "url": "https://g1.globo.com/x", "title": "Notícia", "encrypted_content": "abc",
             "page_age": "1 hora"}]},
    ]


def citado(t: str) -> dict[str, Any]:
    return {"type": "text", "text": t, "citations": [{
        "type": "web_search_result_location", "url": "https://g1.globo.com/x", "title": "Notícia",
        "encrypted_index": "x", "cited_text": t}]}


def com_buscas(m: dict[str, Any], n: int) -> dict[str, Any]:
    m["usage"]["server_tool_use"] = {"web_search_requests": n}
    return m


class ClaudeSemBusca(ClaudeFalso):
    """Organização da Anthropic com a busca na web desligada: recusa qualquer pedido que traga a ferramenta."""

    def _checar(self, pedido: dict[str, Any]) -> str | None:
        if any(t.get("type", "").startswith("web_search") for t in pedido.get("tools") or []):
            return "tools.12: web_search is not enabled for this organization"
        return super()._checar(pedido)


class TestBuscaWeb(Base):
    async def cerebro_busca(self, roteiro: list[dict[str, Any]], *, ligada: bool = True, limite: int = 50,
                            classe: type[ClaudeFalso] = ClaudeFalso) -> tuple[Cerebro, ClaudeFalso]:
        falso = classe(roteiro)
        srv = TestServer(falso.app())
        await srv.start_server()
        self.addAsyncCleanup(srv.close)
        cliente = anthropic.AsyncAnthropic(api_key="teste", base_url=str(srv.make_url("")), max_retries=0)
        self.addAsyncCleanup(cliente.close)
        return Cerebro(cliente, self.banco, self.ferr, pesquisa_web=ligada, limite_buscas_dia=limite), falso

    def _buscas_hoje(self, n: int, quando: datetime | None = None) -> None:
        self.banco.registrar_uso("claude", "m", 1, 1, buscas=n)
        if quando is not None:
            self.banco._con.execute("UPDATE uso SET quando = ? WHERE id = (SELECT MAX(id) FROM uso)",
                                    (quando.astimezone(timezone.utc).isoformat(timespec="seconds"),))
            self.banco._con.commit()

    async def test_busca_vai_na_conversa_e_e_registrada(self) -> None:
        cer, falso = await self.cerebro_busca([
            com_buscas(msg(busca() + [texto("Segundo o g1, "), citado("o Brasil venceu por dois a zero"),
                                      texto(".")]), 1),
            msg([texto("De nada!")]),
        ])
        r = await cer.conversar("c1", "quanto foi o jogo do Brasil?", [LUZ])
        self.assertEqual(r, Resposta("Segundo o g1, o Brasil venceu por dois a zero.", False))
        ferramentas = falso.pedidos[0]["tools"]
        self.assertEqual(ferramentas[-1], BUSCA_WEB)
        self.assertEqual(BUSCA_WEB["max_uses"], 2)
        self.assertEqual(BUSCA_WEB["user_location"]["country"], "BR")
        self.assertEqual(self.banco.resumo_uso()[0]["buscas"], 1)
        # segundo turno: o resultado da busca volta no histórico, igual, e a ferramenta continua a mesma
        await cer.conversar("c1", "valeu", [LUZ])
        hist = falso.pedidos[1]["messages"][1]["content"]
        self.assertEqual([b["type"] for b in hist[:2]], ["server_tool_use", "web_search_tool_result"])
        self.assertEqual(falso.pedidos[1]["tools"], ferramentas)
        self.assertEqual(self.banco.resumo_uso()[0]["chamadas"], 2)
        self.assertEqual(self.banco.resumo_uso()[0]["buscas"], 1)

    async def test_desligada_nao_manda_a_ferramenta(self) -> None:
        cer, falso = await self.cerebro_busca([msg([texto("A pesquisa na internet está desligada nesta casa.")])],
                                              ligada=False)
        await cer.conversar("c1", "notícias de hoje", [LUZ])
        self.assertNotIn("web_search", [t["name"] for t in falso.pedidos[0]["tools"]])

    async def test_limite_do_dia(self) -> None:
        self._buscas_hoje(49)
        cer, falso = await self.cerebro_busca([msg([texto("a")]), msg([texto("b")]), msg([texto("c")])], limite=50)
        await cer.conversar("c1", "notícias", [LUZ])
        self.assertIn("web_search", [t["name"] for t in falso.pedidos[0]["tools"]])
        self._buscas_hoje(1)  # chegou a 50
        await cer.conversar("c1", "e mais?", [LUZ])  # mesma conversa: as ferramentas não mudam no meio
        self.assertIn("web_search", [t["name"] for t in falso.pedidos[1]["tools"]])
        await cer.conversar("c2", "notícias", [LUZ])  # conversa nova: sem busca
        self.assertNotIn("web_search", [t["name"] for t in falso.pedidos[2]["tools"]])

    async def test_limite_conta_so_desde_a_meia_noite(self) -> None:
        cer, _ = await self.cerebro_busca([], limite=10)
        agora = datetime.now().astimezone()
        self._buscas_hoje(10, agora.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(minutes=1))
        self.assertTrue(cer.busca_liberada())
        self._buscas_hoje(10, agora)
        self.assertFalse(cer.busca_liberada())
        cer.limite_buscas_dia = 0
        self._buscas_hoje(0)
        self.assertFalse(cer.busca_liberada())

    async def test_pause_turn_continua_a_resposta(self) -> None:
        cer, falso = await self.cerebro_busca([
            com_buscas(msg(busca(), "pause_turn"), 1),
            com_buscas(msg(busca("srvtoolu_2", "placar") + [texto("Deu empate.")]), 1),
        ])
        r = await cer.conversar("c1", "como foi o jogo?", [LUZ])
        self.assertEqual(r, Resposta("Deu empate.", False))
        self.assertEqual(len(falso.pedidos), 2)
        self.assertEqual(falso.pedidos[1]["messages"][-1]["role"], "assistant")  # devolve a pausa para continuar
        self.assertEqual(self.banco.resumo_uso()[0]["buscas"], 2)

    async def test_busca_recusada_pela_anthropic_segue_sem_ela(self) -> None:
        cer, falso = await self.cerebro_busca([msg([texto("Certo.")]), msg([texto("Ok.")])], classe=ClaudeSemBusca)
        r = await cer.conversar("c1", "liga a luz", [LUZ])
        self.assertEqual(r, Resposta("Certo.", False))
        self.assertEqual(len(falso.pedidos), 2)
        self.assertNotIn("web_search", [t["name"] for t in falso.pedidos[1]["tools"]])
        await cer.conversar("c2", "desliga a luz", [LUZ])  # não tenta de novo até reiniciar
        self.assertEqual(len(falso.pedidos), 3)
        self.assertFalse(cer.busca_liberada())

    async def test_ferramenta_do_ha_com_o_mesmo_nome_e_ignorada(self) -> None:
        cer, falso = await self.cerebro_busca([msg([texto("ok")])])
        await cer.conversar("c1", "oi", [LUZ, {"name": "web_search", "description": "x", "input_schema": {}}])
        self.assertEqual([t["name"] for t in falso.pedidos[0]["tools"]].count("web_search"), 1)


class TestTexto(unittest.TestCase):
    def _b(self, *partes: str) -> list[Any]:
        return [type("B", (), {"type": "text", "text": p})() for p in partes]

    def test_junta_citacoes_sem_espaco_extra(self) -> None:
        self.assertEqual(_texto(self._b("Segundo o g1, ", "o real subiu", ".")), "Segundo o g1, o real subiu.")
        self.assertEqual(_texto(self._b("Pronto.", "Liguei a luz.")), "Pronto. Liguei a luz.")
        self.assertEqual(_texto(self._b("Já vou ligar.", " Pronto.")), "Já vou ligar. Pronto.")
        self.assertEqual(_texto(self._b("Linha\n\ncom  espaços")), "Linha com espaços")
        self.assertEqual(_texto([]), "")


class TestOpcoesEBanco(unittest.TestCase):
    def test_opcoes_novas(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "options.json"
            p.write_text(json.dumps({"walter_ativo": True}))
            o = carregar(p)  # instalação da 1.2.0, sem as chaves novas
            self.assertTrue(o.pesquisa_web)
            self.assertEqual(o.limite_buscas_dia, 50)
            self.assertEqual(o.entidade_clima, "")
            p.write_text(json.dumps({"pesquisa_web": False, "limite_buscas_dia": 10, "entidade_clima": " weather.x "}))
            o = carregar(p)
            self.assertEqual((o.pesquisa_web, o.limite_buscas_dia, o.entidade_clima), (False, 10, "weather.x"))
            for valor, esperado in (("abc", 50), (-5, 0), (None, 50)):
                p.write_text(json.dumps({"limite_buscas_dia": valor}))
                self.assertEqual(carregar(p).limite_buscas_dia, esperado)

    def test_migracao_do_banco_da_1_2_0(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            caminho = Path(tmp) / "walter.db"
            con = sqlite3.connect(caminho)
            con.executescript("""
                CREATE TABLE uso (id INTEGER PRIMARY KEY AUTOINCREMENT, quando TEXT NOT NULL, servico TEXT NOT NULL,
                  modelo TEXT NOT NULL, entrada INTEGER NOT NULL DEFAULT 0, saida INTEGER NOT NULL DEFAULT 0,
                  cache_leitura INTEGER NOT NULL DEFAULT 0, cache_escrita INTEGER NOT NULL DEFAULT 0,
                  segundos REAL NOT NULL DEFAULT 0, enviado INTEGER NOT NULL DEFAULT 0, pessoa_id INTEGER);
                INSERT INTO uso (quando, servico, modelo, entrada, saida) VALUES ('2026-12-04T10:00:00+00:00', 'claude', 'm', 5, 1);
            """)
            con.commit()
            con.close()
            b = Banco(caminho)
            try:
                self.assertEqual(b.resumo_uso()[0]["buscas"], 0)
                b.registrar_uso("claude", "m", 1, 1, buscas=2)
                self.assertEqual(b.resumo_uso()[0]["buscas"], 2)
                self.assertEqual(b.buscas_desde("2026-12-05T00:00:00+00:00"), 2)
                self.assertEqual(b.buscas_desde("2999-01-01T00:00:00+00:00"), 0)
            finally:
                b.fechar()

    def test_sistema_explica_tempo_e_busca(self) -> None:
        s = montar_sistema("walter")
        self.assertIn("tempo_previsao", s)
        self.assertIn("web_search", s)
        self.assertIn("Nunca invente notícias", s)


if __name__ == "__main__":
    unittest.main()
