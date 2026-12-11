"""Casos reais da calibragem de 09/12/2026 (pedidos de 08/12), com a frase como ela foi ouvida."""
from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter.aprender import e_preferencia  # noqa: E402
from agent.walter.cerebro import (PedidoFerramentas, Resposta, hora_falada, perguntou_hora,  # noqa: E402
                                  tomadas_do_comodo)
from test_walter import Base, _contexto_do_pedido, msg, texto, uso  # noqa: E402

DESLIGA = {"name": "HassTurnOff", "description": "Desliga", "input_schema": {"type": "object", "properties": {
    "name": {"type": "string"}, "area": {"type": "string"}, "domain": {"type": "array"}}}}


class TestHora(unittest.TestCase):
    def test_so_a_pergunta_da_hora(self) -> None:
        for frase in ("que horas são", "Que horas são?", "Walter, que horas são agora?", "Que hora é?",
                      "você sabe que horas são?", "me fala que horas são, por favor"):
            self.assertTrue(perguntou_hora(frase), frase)
        for frase in ("que horas são em Lisboa?", "que horas fecha a loja?", "que horas eu acordo amanhã?",
                      "liga a luz às 6 horas"):
            self.assertFalse(perguntou_hora(frase), frase)

    def test_hora_falada(self) -> None:
        self.assertEqual(hora_falada(datetime(2026, 12, 8, 19, 11)), "São 19 horas e 11 minutos.")
        self.assertEqual(hora_falada(datetime(2026, 12, 8, 13, 34)), "São 13 horas e 34 minutos.")
        self.assertEqual(hora_falada(datetime(2026, 12, 8, 1, 1)), "É 1 hora e 1 minuto.")
        self.assertEqual(hora_falada(datetime(2026, 12, 8, 20, 0)), "São 20 horas em ponto.")
        self.assertEqual(hora_falada(datetime(2026, 12, 8, 0, 0)), "É meia-noite.")
        self.assertEqual(hora_falada(datetime(2026, 12, 8, 12, 0)), "É meio-dia.")
        self.assertEqual(hora_falada(datetime(2026, 12, 8, 0, 5)), "É meia-noite e 5 minutos.")
        self.assertEqual(hora_falada(datetime(2026, 12, 8, 12, 30)), "É meio-dia e 30 minutos.")


class TestTomadasDoComodo(unittest.TestCase):
    def test_luzes_nao_sao_todas_as_tomadas(self) -> None:
        # 08/12, 20:34: desligou letreiro e tomadas junto com as luzes
        frase = "Apaga as luzes da loja porque não apagou."
        self.assertTrue(tomadas_do_comodo("HassTurnOff", {"area": "Loja", "domain": ["switch"]}, frase))
        self.assertTrue(tomadas_do_comodo("HassTurnOff", {"area": "Loja", "domain": "switch"}, frase))
        self.assertTrue(tomadas_do_comodo("HassTurnOff", {"area": "Loja", "domain": ["switch"]},
                                          "apaga todas as luzes da loja"))
        self.assertTrue(tomadas_do_comodo("HassTurnOff", {"area": "Loja", "domain": ["switch"]},
                                          "apaga a luz geral da loja"))
        self.assertTrue(tomadas_do_comodo("HassTurnOff", {"area": "Loja"}, frase))  # sem tipo pega as tomadas também

    def test_o_que_continua_valendo(self) -> None:
        self.assertFalse(tomadas_do_comodo("HassTurnOff", {"area": "Loja", "domain": ["light"]}, "apaga as luzes da loja"))
        self.assertFalse(tomadas_do_comodo("HassTurnOff", {"name": "Letreiro", "domain": ["switch"]}, "apaga o letreiro"))
        self.assertFalse(tomadas_do_comodo("HassTurnOff", {"area": "Loja", "domain": ["switch"]}, "desliga tudo da loja"))
        self.assertFalse(tomadas_do_comodo("HassTurnOff", {"area": "Loja", "domain": ["switch"]},
                                           "desliga as tomadas da loja"))


class TestTomadasNoCerebro(Base):
    async def test_claude_e_barrado_e_volta_com_o_aviso(self) -> None:
        cer, falso = await self.cerebro([
            msg([uso("t1", "HassTurnOff", {"area": "Loja", "domain": ["switch"]})], "tool_use"),
            msg([texto("Quais você quer apagar?")]),
        ])
        r = await cer.conversar("c1", "Apaga as luzes da loja porque não apagou.", [DESLIGA])
        self.assertNotIsInstance(r, PedidoFerramentas)  # nada foi mandado ao Home Assistant
        self.assertEqual(r, Resposta("Quais você quer apagar?", True))
        aviso = falso.pedidos[1]["messages"][-1]["content"][0]["content"]
        self.assertIn("luzes_comodo", aviso)


class TestHoraNoCerebro(Base):
    async def test_hora_nao_vai_para_o_modelo(self) -> None:
        cer, falso = await self.cerebro([])
        r = await cer.conversar("c1", "que horas são", [])
        self.assertTrue(r.texto.startswith(("São ", "É ")), r.texto)
        self.assertEqual(falso.pedidos, [])
        self.assertEqual(cer.diario[-1]["rota"], "memoria")


class TestFicaAceso(unittest.TestCase):
    def test_vira_preferencia(self) -> None:
        # 08/12, 20:34: a pessoa religou o letreiro e disse que ele fica aceso
        for frase in ("Não, o letreiro pode acender. Esse fica aceso.", "o letreiro fica sempre aceso",
                      "a fita fica ligada"):
            self.assertTrue(e_preferencia(frase), frase)

    def test_nao_vira_preferencia(self) -> None:
        for frase in ("esse fica aceso", "a luz fica acesa até eu voltar", "a luz da sala fica acesa?",
                      "o portão fica aberto", "o alarme fica ligado sempre", "a trava fica ligada sempre", "a luz fica acesa por enquanto, depois eu apago"):
            self.assertFalse(e_preferencia(frase), frase)



class TestCalibragem1211(Base):
    """Casos reais da calibragem de 11/12/2026 (pedidos de 10/12), com a frase como ela foi ouvida."""

    CASA = ("- names: Frente escritório\n  domain: light\n  areas: Administrativo\n"
            "- names: Ar diretoria\n  domain: climate\n  areas: Diretoria\n- names: Portão\n  domain: cover\n")

    async def test_comodo_falado_tem_que_ser_o_do_aparelho(self) -> None:
        from agent.walter.rapido import Decisao, conferir_alvo

        def luz(comando: str) -> bool:
            d = Decisao("light__HassLightSet", {"name": "Frente escritório", "domain": ["light"], "brightness": 100}, [])
            return conferir_alvo(d, self.CASA, comando)

        self.assertFalse(luz("Ligar a luz da diretoria."))  # acendeu uma luz do administrativo
        self.assertTrue(luz("liga a frente escritório do administrativo"))
        self.assertTrue(luz("liga a frente escritório"))  # sem cômodo na frase: vale o nome
        self.assertFalse(luz("liga a luz da diretoria e do administrativo"))  # dois cômodos: o Claude resolve
        self.assertTrue(conferir_alvo(Decisao("intent__HassTurnOn", {"name": "Ar diretoria"}, []), self.CASA,
                                      "liga o ar da diretoria"))
        # aparelho sem cômodo não tem como contradizer o que foi falado
        self.assertTrue(conferir_alvo(Decisao("intent__HassTurnOff", {"name": "Portão"}, []), self.CASA,
                                      "fecha o portão da diretoria"))
        # só o cômodo, sem aparelho: também tem que ser o falado
        self.assertFalse(conferir_alvo(Decisao("intent__HassTurnOn", {"area": "Administrativo", "domain": "light"}, []),
                                       self.CASA, "liga as luzes da diretoria"))
        self.assertTrue(conferir_alvo(Decisao("intent__HassTurnOn", {"area": "Diretoria", "domain": "light"}, []),
                                      self.CASA, "liga as luzes da diretoria"))
        # cômodo de nome contido em outro: vale o mais completo que foi falado
        garagens = ("- names: Portão principal\n  domain: cover\n  areas: Garagem\n"
                    "- names: Portão dos fundos\n  domain: cover\n  areas: Garagem dos fundos\n")
        self.assertFalse(conferir_alvo(Decisao("intent__HassTurnOn", {"name": "Portão principal"}, []), garagens,
                                       "abre o portão da garagem dos fundos"))
        self.assertTrue(conferir_alvo(Decisao("intent__HassTurnOn", {"name": "Portão principal"}, []), garagens,
                                      "abre o portão da garagem"))

    async def test_oferta_de_se_conhecer_nao_se_repete_a_cada_conversa(self) -> None:
        cer, falso = await self.cerebro([msg([texto("Certo.")]) for _ in range(3)])
        await cer.conversar("c1", "liga as luzes do administrativo", [])
        self.assertIn("ainda não conhece ninguém", _contexto_do_pedido(falso.pedidos[0]))
        await cer.conversar("c2", "quais luzes da diretoria estão acesas agora", [])  # ignorou a pergunta
        self.assertNotIn("ainda não conhece ninguém", _contexto_do_pedido(falso.pedidos[1]))
        self.assertEqual(list(cer.ofereceu_conhecer), ["casa"])  # sem usuário logado, a chave é a casa
        cer.ofereceu_conhecer["casa"] -= 5 * 3600  # horas depois, oferece de novo
        await cer.conversar("c3", "liga o letreiro", [])
        self.assertIn("ainda não conhece ninguém", _contexto_do_pedido(falso.pedidos[2]))


if __name__ == "__main__":
    unittest.main()
