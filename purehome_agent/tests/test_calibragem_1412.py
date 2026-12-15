"""Casos reais da calibragem de 15/12/2026 (pedidos de 14/12), com a frase como ela foi ouvida."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent.walter import rapido as mod  # noqa: E402
from agent.walter.conhecer import Quem, texto_quem  # noqa: E402
from agent.walter.erros import e_correcao  # noqa: E402
from agent.walter.rapido import Rapido  # noqa: E402
from test_rapido import CTX, LOJA, ModeloFalso, decisao  # noqa: E402
from test_walter import Base, msg, uso  # noqa: E402

# 14/12, 20:18: o que o Claude gravou depois de "Quando eu pedir pra você fechar a loja, você tem que desligar o backlight"
COMBINADO = ("Ao fechar a loja (script Fechar loja), também desligar o backlight da loja (light.backlight_tomada), "
             "porque ele faz parte da loja.")


class TestCombinadoNoScript(Base):
    """14/12, 20:17: "E Walter, fechar loja." rodou o script e o backlight ficou aceso; a pessoa ensinou o combinado.
    Frase decorada ou atalho rodariam só o script de novo: com combinado sobre o script, decide o Claude."""

    def test_combinado_cita_o_script(self) -> None:
        c = mod.combinado_no_script
        self.assertTrue(c("script__fechar_loja", "- " + COMBINADO))
        self.assertTrue(c("script__fechar_loja", "- Quando alguém fecha a loja, apagar o letreiro"))
        self.assertFalse(c("script__fechar_loja", "- Abrir a loja liga o letreiro"))
        self.assertFalse(c("script__diretoria_ligar_tudo", "- " + COMBINADO))
        self.assertFalse(c("script__diretoria_ligar_tudo", "- desligar tudo da diretoria apaga o ar"))  # "desl" não é "liga"
        self.assertFalse(c("intent__HassTurnOff", "- " + COMBINADO))
        # regras numa linha só: cada frase vale sozinha
        self.assertFalse(c("script__fechar_loja", "Fecha o portão às 18h. A loja abre às 9h."))

    async def test_frase_decorada_e_atalho_nao_pulam_o_combinado(self) -> None:
        r = Rapido(ModeloFalso([decisao("script__fechar_loja", {}, 1.0)] * 3))
        self.assertEqual((await r.decidir("E Walter, fechar loja.", LOJA, CTX)).ferramenta, "script__fechar_loja")
        r.lembrar("E Walter, fechar loja.", "", mod.Decisao("script__fechar_loja", {}, ["Pronto."]))
        self.assertIsNone(await r.decidir("E Walter, fechar loja.", LOJA, CTX, memorias="- " + COMBINADO))
        self.assertIsNone(await r.decidir("fechar a loja", LOJA, CTX, memorias="- " + COMBINADO))

    async def test_combinado_antigo_continua_valendo(self) -> None:
        """O atalho só recebia as 40 lembranças mais novas: o combinado não pode sair da lista por ser antigo."""
        self.banco.lembrar(COMBINADO, "gatilho")
        for n in range(45):
            self.banco.lembrar(f"Fato número {n} da casa", "fato")
        cer, claude = await self.cerebro([msg([uso("t1", "script__fechar_loja", {})], "tool_use")])
        cer.rapido = Rapido(ModeloFalso([decisao("script__fechar_loja", {}, 1.0)]))
        cer.rapido.lembrar("fechar loja", "", mod.Decisao("script__fechar_loja", {}, ["Pronto."]))
        await cer.conversar("c1", "fechar loja", LOJA, CTX)
        self.assertEqual(len(claude.pedidos), 1)  # foi pelo Claude, que lê o combinado


class TestFaltouEhCorrecao(unittest.TestCase):
    """14/12, 20:18: "faltou desligar o backlight. Você não desligou." não contou como correção no histórico."""

    def test_ficou_faltando(self) -> None:
        for frase in ("faltou desligar o backlight. Você não desligou.", "Faltou apagar a luz da recepção",
                      "você não desligou o ar", "Walter, você esqueceu de fechar o portão"):
            self.assertTrue(e_correcao(frase), frase)

    def test_nao_e_correcao(self) -> None:
        for frase in ("faltou luz ontem à tarde", "faltou energia na loja?", "você não precisa desligar o ar",
                      "desligar o backlight", "esquece isso", "você não sabe que horas são?", "você não fez a lista?"):
            self.assertFalse(e_correcao(frase), frase)


class TestNomeSemExagero(unittest.TestCase):
    """14/12: 9 de 19 respostas começaram com o nome de quem falava ("Fulano, mandei abrir...")."""

    def test_contexto_pede_o_nome_so_de_vez_em_quando(self) -> None:
        from agent.walter.banco import Pessoa

        p = Pessoa(1, "Fulano de Tal", "Fulano", None)
        linha = texto_quem(Quem(), p, [p])
        self.assertIn("chame de Fulano", linha)
        self.assertIn("nunca no começo de toda resposta", linha)


if __name__ == "__main__":
    unittest.main()
