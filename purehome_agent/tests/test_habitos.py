"""Testes da 1.6.0: registro de uso, favoritos, padrões que viram sugestão de automação (só com o sim de um
administrador) e, desde 12/12, nenhuma oferta de cena no fim de um pedido composto. Nomes inventados.

Rodar (na pasta purehome_agent):  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import copy
import json
import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter.cerebro import PedidoFerramentas  # noqa: E402
from agent.walter.ferramentas import Ferramentas  # noqa: E402
from agent.walter.ha import ListaCompras  # noqa: E402
from agent.walter.habitos import chave, detectar  # noqa: E402
from agent.walter.mapa import MapaCasa  # noqa: E402
from agent.walter.persona import montar_sistema  # noqa: E402
from test_telao import ESTADOS, WS  # noqa: E402
from test_walter import Base, HAFalso, _contexto_do_pedido, msg, texto, uso  # noqa: E402

DESLIGA_SPOT = [{"action": "light.turn_off", "target": {"entity_id": "light.spot_cozinha"}}]
PORTAO = [{"action": "cover.open_cover", "target": {"entity_id": "cover.portao_garagem"}}]
ADMIN = {"id": "u-bruno", "nome": "bruno", "admin": True}


class HAComAutomacoes(HAFalso):
    def __init__(self, entidades: list[dict[str, Any]]) -> None:
        super().__init__(entidades)
        self.automacoes: dict[str, dict[str, Any]] = {}

    async def salvar_automacao(self, object_id: str, config: dict[str, Any]) -> Any:
        self.automacoes[object_id] = config
        return {"result": "ok"}


def _dias_atras(n: int, hora: int, minuto: int = 0) -> datetime:
    d = datetime.now().astimezone() - timedelta(days=n)
    return d.replace(hour=hora, minute=minuto, second=0, microsecond=0)


class BaseHabitos(Base):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.ha = HAComAutomacoes(copy.deepcopy(ESTADOS))
        self.mapa = MapaCasa(self.ha, lambda: WS())
        self.ferr = Ferramentas(self.banco, ListaCompras(self.ha), mapa=self.mapa)
        await self.mapa.atualizar()

    def historico(self, pessoa_id: int | None, passos: list[dict[str, Any]], horarios: list[datetime],
                  frase: str = "desliga o spot") -> None:
        for q in horarios:
            self.banco.registrar_habito(pessoa_id, q, frase, chave(passos), chave(passos), "Cozinha")


class TestPadroes(BaseHabitos):
    def test_quatro_dias_no_mesmo_horario_viram_padrao(self) -> None:
        hoje = date.today()
        base = datetime.combine(hoje, datetime.min.time())
        self.historico(None, DESLIGA_SPOT, [base - timedelta(days=d, hours=-19, minutes=m)
                                            for d, m in ((1, -10), (2, 5), (3, 0), (5, 12))])
        [p] = detectar(self.banco, hoje, None)
        self.assertEqual((p.frase, p.hora), ("desliga o spot", "19:00"))
        self.assertEqual(json.loads(p.passos), DESLIGA_SPOT)

    def test_tres_dias_nao_bastam_e_horario_espalhado_nao_conta(self) -> None:
        hoje = date.today()
        base = datetime.combine(hoje, datetime.min.time())
        self.historico(None, DESLIGA_SPOT, [base - timedelta(days=d) + timedelta(hours=19) for d in (1, 2, 3)])
        self.assertEqual(detectar(self.banco, hoje, None), [])
        outro = [{"action": "light.turn_on", "target": {"entity_id": "light.spot_cozinha"}}]
        self.historico(None, outro, [base - timedelta(days=d) + timedelta(hours=h) for d, h in
                                     ((1, 8), (2, 12), (3, 19), (4, 22), (5, 15))], "liga o spot")
        self.assertEqual(detectar(self.banco, hoje, None), [])

    def test_mesmo_dia_repetido_nao_conta_como_varios_dias(self) -> None:
        hoje = date.today()
        base = datetime.combine(hoje, datetime.min.time()) - timedelta(days=1)
        self.historico(None, DESLIGA_SPOT, [base + timedelta(hours=19, minutes=m) for m in (0, 5, 10, 15, 20)])
        self.assertEqual(detectar(self.banco, hoje, None), [])

    def test_dias_de_semana_ou_todo_dia(self) -> None:
        seg = date(2026, 11, 30)  # segunda-feira
        hoje = seg + timedelta(days=7)
        uteis = [datetime.combine(seg + timedelta(days=d), datetime.min.time()) + timedelta(hours=7) for d in range(5)]
        self.historico(None, DESLIGA_SPOT, uteis)
        self.assertEqual(detectar(self.banco, hoje, None)[0].dias, "semana")
        self.historico(None, DESLIGA_SPOT, [datetime.combine(seg + timedelta(days=5), datetime.min.time())
                                            + timedelta(hours=7)])  # sábado
        self.assertEqual(detectar(self.banco, hoje, None)[0].dias, "todos")

    def test_padrao_de_uma_pessoa_nao_e_de_outra(self) -> None:
        bruno = self.banco.salvar_pessoa("Bruno")
        self.historico(bruno.id, DESLIGA_SPOT, [_dias_atras(d, 19) for d in (1, 2, 3, 4)])
        self.assertEqual(len(detectar(self.banco, date.today(), bruno.id)), 1)
        self.assertEqual(detectar(self.banco, date.today(), None), [])

    def test_portao_nunca_vira_sugestao(self) -> None:
        self.assertFalse(self.ferr.passos_seguros(PORTAO))
        self.assertTrue(self.ferr.passos_seguros(DESLIGA_SPOT))
        from agent.walter.habitos import sugestao_para_oferecer
        self.historico(None, PORTAO, [_dias_atras(d, 7) for d in (1, 2, 3, 4)], "abre o portão")
        self.assertIsNone(sugestao_para_oferecer(self.banco, None, False, date.today(), self.ferr.passos_seguros))
        self.assertEqual(self.banco.sugestoes(), [])

    async def test_porta_de_rolo_loja_e_tudo_nunca_viram_automacao(self) -> None:
        # revisão de 12/12: a trava de nomes não pegava "porta", nem script de loja ou de "tudo"
        for eid in ("script.abrir_porta_rolo", "script.fechar_loja", "script.sala_desligar_tudo"):
            self.ha.entidades.append({"entity_id": eid, "state": "off", "attributes": {"friendly_name": eid}})
        await self.mapa.atualizar(forcar=True)
        self.assertIn("script.fechar_loja", self.mapa.mapa.entidades)
        for eid in ("script.abrir_porta_rolo", "script.fechar_loja", "script.sala_desligar_tudo"):
            self.assertFalse(self.ferr.passos_seguros([{"action": "script.turn_on", "target": {"entity_id": eid}}]), eid)
        self.assertTrue(self.ferr.passos_seguros([{"action": "script.turn_on",
                                                   "target": {"entity_id": "script.telao_youtube"}}]))


class TestSugestao(BaseHabitos):
    async def test_sim_do_admin_cria_a_automacao_e_nao_oferece_de_novo(self) -> None:
        bruno = self.banco.salvar_pessoa("Bruno", ha_user_id="u-bruno")
        # 7 dias seguidos: sempre pega um fim de semana (com 4, sexta e sábado viravam "nos dias de semana")
        self.historico(bruno.id, DESLIGA_SPOT, [_dias_atras(d, 19, m) for d, m in
                                                ((1, 0), (2, 10), (3, 0), (4, 5), (5, 0), (6, 0), (7, 5))])
        cer, falso = await self.cerebro([
            msg([texto("Oi, Bruno! Percebi que todo dia por volta das 19h você pede 'desliga o spot'. Quer que eu faça "
                       "isso sozinho?")]),
            msg([uso("t1", "automacao_responder", {"id": 1, "resposta": "sim"})], "tool_use"),
            msg([texto("Combinado, todo dia às 19h eu desligo o spot.")]),
            msg([texto("Oi.")]),
        ])
        await cer.conversar("c1", "oi", [], usuario=ADMIN)
        ctx = _contexto_do_pedido(falso.pedidos[0])
        self.assertIn("Sugestão [1]", ctx)
        self.assertIn("todo dia por volta das 19h você pede 'desliga o spot'", ctx)
        await cer.conversar("c1", "sim", [])
        [(oid, cfg)] = self.ha.automacoes.items()
        self.assertEqual(oid, "walter_desliga_o_spot_1")
        self.assertEqual(cfg["triggers"], [{"trigger": "time", "at": "19:00:00"}])
        self.assertEqual(cfg["conditions"], [])
        self.assertEqual(cfg["actions"], DESLIGA_SPOT)
        self.assertIn("Bruno", cfg["description"])
        self.assertEqual(self.banco.sugestao(1)[7], "aceita")
        await cer.conversar("c2", "oi", [], usuario=ADMIN)
        self.assertNotIn("Sugestão [", _contexto_do_pedido(falso.pedidos[3]))

    async def test_nao_nunca_mais_e_depois_volta_em_uma_semana(self) -> None:
        self.historico(None, DESLIGA_SPOT, [_dias_atras(d, 19) for d in (1, 2, 3, 4)])
        cer, falso = await self.cerebro([msg([texto("Oi.")]), msg([texto("Oi.")]), msg([texto("Oi.")])])
        await cer.conversar("c1", "oi", [])
        self.assertIn("Sugestão [1]", _contexto_do_pedido(falso.pedidos[0]))
        r, _ = await self.ferr.executar("automacao_responder", {"id": 1, "resposta": "depois"})
        self.assertIn("uma semana", r)
        await cer.conversar("c2", "oi", [])
        self.assertNotIn("Sugestão [", _contexto_do_pedido(falso.pedidos[1]))  # cedo demais
        self.banco.marcar_sugestao(1, "depois", quando=(datetime.now().astimezone() - timedelta(days=8)).isoformat())
        await cer.conversar("c3", "oi", [])
        self.assertIn("Sugestão [1]", _contexto_do_pedido(falso.pedidos[2]))
        r, _ = await self.ferr.executar("automacao_responder", {"id": 1, "resposta": "nao"})
        self.assertEqual(self.banco.sugestao(1)[7], "recusada")
        r, _ = await self.ferr.executar("automacao_responder", {"id": 1, "resposta": "sim"})
        self.assertIn("já respondida", r)
        self.assertEqual(self.ha.automacoes, {})

    async def test_sim_sem_admin_fica_aguardando_e_vai_para_o_admin(self) -> None:
        self.historico(None, DESLIGA_SPOT, [_dias_atras(d, 19) for d in (1, 2, 3, 4)])
        cer, falso = await self.cerebro([msg([texto("Oi.")]), msg([texto("Oi.")])])
        await cer.conversar("c1", "oi", [])  # satélite de voz, opção desligada
        r, _ = await self.ferr.executar("automacao_responder", {"id": 1, "resposta": "sim"}, cer.sessoes["c1"].quem)
        self.assertTrue(r.startswith("Ficou aguardando"))
        self.assertEqual((self.banco.sugestao(1)[7], self.ha.automacoes), ("aguardando_admin", {}))
        await cer.conversar("c2", "oi", [], usuario=ADMIN)
        self.assertIn("aguardando um administrador", _contexto_do_pedido(falso.pedidos[1]))
        r, _ = await self.ferr.executar("automacao_responder", {"id": 1, "resposta": "sim"}, cer.sessoes["c2"].quem)
        self.assertTrue(r.startswith("Feito"), r)
        self.assertEqual(len(self.ha.automacoes), 1)

    async def test_usuario_do_ha_sem_admin_nao_cria(self) -> None:
        from agent.walter.conhecer import Quem
        self.historico(None, DESLIGA_SPOT, [_dias_atras(d, 19) for d in (1, 2, 3, 4)])
        from agent.walter.habitos import sugestao_para_oferecer
        sugestao_para_oferecer(self.banco, None, False, date.today(), self.ferr.passos_seguros)
        r, _ = await self.ferr.executar("automacao_responder", {"id": 1, "resposta": "sim"},
                                        Quem(ha_user_id="u-visita", ha_admin=False))
        self.assertTrue(r.startswith("Ficou aguardando"))
        self.assertEqual(self.ha.automacoes, {})

    async def test_satelite_com_a_opcao_ligada_cria(self) -> None:
        self.ferr.cenas_pela_voz = True
        seg = date.today() - timedelta(days=date.today().weekday() + 7)
        self.historico(None, DESLIGA_SPOT, [datetime.combine(seg + timedelta(days=d), datetime.min.time())
                                            + timedelta(hours=7, minutes=30) for d in range(5)])
        from agent.walter.habitos import sugestao_para_oferecer
        self.assertIsNotNone(sugestao_para_oferecer(self.banco, None, False, date.today(), self.ferr.passos_seguros))
        r, _ = await self.ferr.executar("automacao_responder", {"id": 1, "resposta": "sim"})
        self.assertTrue(r.startswith("Feito"), r)
        cfg = next(iter(self.ha.automacoes.values()))
        self.assertEqual(cfg["triggers"][0]["at"], "07:30:00")
        self.assertEqual(cfg["conditions"], [{"condition": "time", "weekday": ["mon", "tue", "wed", "thu", "fri"]}])


class TestRegistro(BaseHabitos):
    async def test_servico_chamar_e_assist_viram_habito(self) -> None:
        cer, _ = await self.cerebro([
            msg([uso("t1", "servico_chamar", {"dominio": "light", "servico": "turn_off", "entity_id": "light.spot_cozinha",
                                              "dados_json": "{}", "confirmado": False})], "tool_use"),
            msg([texto("Pronto, desliguei o spot.")]),
            msg([uso("t2", "HassTurnOff", {"name": "Spot"})], "tool_use"),
            msg([texto("Pronto.")]),
            msg([uso("t3", "HassTurnOn", {"name": "Coisa que não existe"})], "tool_use"),
            msg([texto("Pronto.")]),
        ])
        await cer.conversar("c1", "desliga o spot", [])
        r = await cer.conversar("c1", "Walter, apaga o spot", [])
        assert isinstance(r, PedidoFerramentas)
        await cer.continuar(r.rodada, [{"id": "t2", "conteudo": {"response_type": "action_done"}, "erro": False}])
        r = await cer.conversar("c1", "liga a coisa", [])
        assert isinstance(r, PedidoFerramentas)
        await cer.continuar(r.rodada, [{"id": "t3", "conteudo": {"response_type": "action_done"}, "erro": False}])
        linhas = self.banco.habitos("2000-01-01", todas=True)
        self.assertEqual([x[4] for x in linhas], ["desliga o spot", "apaga o spot", "liga a coisa"])
        self.assertEqual(json.loads(linhas[0][6]), DESLIGA_SPOT)
        self.assertEqual(json.loads(linhas[1][6]),
                         [{"action": "homeassistant.turn_off", "target": {"entity_id": "light.spot_cozinha"}}])
        self.assertIsNone(linhas[2][6])  # o mapa não achou: conta para favorito, não vira sugestão

    async def test_so_leitura_nao_vira_habito(self) -> None:
        cer, _ = await self.cerebro([
            msg([uso("t1", "mapa_buscar", {"texto": "spot"})], "tool_use"),
            msg([texto("O spot fica na cozinha.")]),
        ])
        await cer.conversar("c1", "onde fica o spot?", [])
        self.assertEqual(self.banco.habitos("2000-01-01", todas=True), [])

    async def test_favoritos_por_pessoa(self) -> None:
        bruno = self.banco.salvar_pessoa("Bruno", ha_user_id="u-bruno")
        self.banco.salvar_pessoa("Ana", ha_user_id="u-ana")
        self.historico(bruno.id, DESLIGA_SPOT, [_dias_atras(1, 9), _dias_atras(2, 15)])
        cer, falso = await self.cerebro([msg([texto("Oi.")]), msg([texto("Oi.")])])
        await cer.conversar("c1", "oi", [], usuario={"id": "u-bruno"})
        self.assertIn('Pedidos favoritos de Bruno: "desliga o spot" (2x)', _contexto_do_pedido(falso.pedidos[0]))
        await cer.conversar("c2", "oi", [], usuario={"id": "u-ana"})
        self.assertNotIn("desliga o spot", _contexto_do_pedido(falso.pedidos[1]))


PASSOS_CENA = [
    {"atalho_id": "", "dominio": "light", "servico": "turn_off", "entity_id": "light.spot_cozinha", "dados_json": "{}"},
    {"atalho_id": "", "dominio": "switch", "servico": "turn_on", "entity_id": "switch.led_mesa_a", "dados_json": "{}"},
]


class TestSemOfertaDeCena(BaseHabitos):
    async def _pedido(self, resposta: str, passos: list[dict[str, Any]], usuario: dict[str, Any] | None) -> str:
        cer, _ = await self.cerebro([
            msg([uso("t1", "acoes_executar", {"passos": passos, "confirmado": False})], "tool_use"),
            msg([texto(resposta)]),
        ])
        r = await cer.conversar("c1", "apaga o spot e liga o LED da mesa", [], usuario=usuario)
        return r.texto

    async def test_pedido_composto_nao_oferece_cena(self) -> None:
        # 11/12: "liga o show no telão e deixa só os LEDs" terminou em "quer que eu grave isso como uma cena?"
        t = await self._pedido("Pronto, apaguei o spot e liguei o LED.", PASSOS_CENA, ADMIN)
        self.assertEqual(t, "Pronto, apaguei o spot e liguei o LED.")

    def test_prompt(self) -> None:
        s = montar_sistema("walter")
        self.assertIn("automacao_responder", s)
        self.assertIn("Nunca crie automação sem esse sim", s)


if __name__ == "__main__":
    unittest.main()
