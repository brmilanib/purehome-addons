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
from test_walter import Base, msg, texto, uso  # noqa: E402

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


if __name__ == "__main__":
    unittest.main()
