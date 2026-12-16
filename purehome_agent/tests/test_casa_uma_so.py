"""Testes da 1.16.25: a casa é uma só (16/12).

- Duas telas no cômodo e a pessoa não disse qual: o código não escolhe sozinho, manda usar a que está ligada.
- TV desligada (off) recebe turn_on antes de abrir o YouTube (a TV LG recusava o select_source com erro 500).
- O que o Walter fez por um aparelho aparece na conversa de outro ("por que tá tocando Queen?").

Rodar (na pasta purehome_agent):  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter import acoes  # noqa: E402
from agent.walter.ferramentas import Ferramentas  # noqa: E402
from agent.walter.ha import ListaCompras  # noqa: E402
from agent.walter.mapa import Atalho, MapaCasa  # noqa: E402
from test_telao import ESTADOS, WS  # noqa: E402
from test_walter import Base, HAFalso, msg, texto  # noqa: E402

FRASE = "Coloca um show internacional aí no YouTube"


class HATV(HAFalso):
    """A TV só liga com media_player.turn_on."""

    async def servico(self, dominio: str, servico: str, dados: dict[str, Any], resposta: bool = False) -> Any:
        if (dominio, servico) == ("media_player", "turn_on"):
            next(e for e in self.entidades if e["entity_id"] == dados["entity_id"])["state"] = "on"
        return await super().servico(dominio, servico, dados, resposta)


class TestCasaUmaSo(Base):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.ha = HATV(copy.deepcopy(ESTADOS))
        self.mapa = MapaCasa(self.ha, lambda: WS())
        self.ferr = Ferramentas(self.banco, ListaCompras(self.ha), mapa=self.mapa)
        await self.mapa.atualizar()

    def _tv_do_comodo_e_telao_sem_comodo(self) -> None:
        telao = next(a for a in self.mapa.mapa.atalhos.values() if a.nome == "YouTube")
        telao.area = ""
        self.mapa.mapa.entidades["script.telao_youtube"].area = ""
        self.mapa.mapa.atalhos["yt_tv"] = Atalho(
            "yt_tv", "YouTube", "media_player", "select_source", {"source": "YouTube"},
            "Casa › Estúdio", ["media_player.tv_estudio"], "Estúdio")

    def test_duas_telas_no_comodo_nao_decide(self) -> None:
        self._tv_do_comodo_e_telao_sem_comodo()
        self.assertIsNone(self.mapa.decidir_youtube(FRASE, "Estúdio"))
        telas = " | ".join(self.mapa.telas_youtube(FRASE, "Estúdio"))
        self.assertIn("media_player.tv_estudio", telas)
        self.assertIn("script.telao_youtube", telas)
        self.assertEqual(self.mapa.telas_youtube("põe o show no telão", "Estúdio"), [])  # citou: o modelo decide

    def test_uma_tela_continua_decidindo(self) -> None:
        self.assertIsNotNone(self.mapa.decidir_youtube(FRASE, "Estúdio"))
        self.assertEqual(self.mapa.telas_youtube(FRASE, "Estúdio"), [])

    async def test_duas_telas_vai_no_contexto(self) -> None:
        self._tv_do_comodo_e_telao_sem_comodo()
        cer, falso = await self.cerebro([msg([texto("Qual tela?")])])
        await cer.conversar("c1", FRASE, [], dispositivo={"nome": "Mac", "area": "Estúdio"})
        ctx = str(falso.pedidos[0]["messages"][-1]["content"][0]["text"])
        self.assertIn("mais de uma tela serve aqui", ctx)
        self.assertNotIn("Decidido para este pedido: tocar em", ctx)

    async def test_tv_desligada_liga_antes_de_abrir(self) -> None:
        self.ha.entidades[1]["state"] = "off"  # media_player.tv_estudio
        espera, acoes.CONSULTA_S = acoes.CONSULTA_S, 0
        self.addCleanup(setattr, acoes, "CONSULTA_S", espera)
        a = acoes.Acoes(self.mapa)
        p = acoes.Passo("media_player", "select_source", {"entity_id": "media_player.tv_estudio", "source": "YouTube"},
                        "YouTube")
        ex = acoes.Execucao([p])
        self.assertTrue(await a.precisa_segundo_plano(ex))
        await a.executar(ex)
        feitos = [(d, s) for d, s, _ in self.ha.chamadas if d != "GET"]
        self.assertEqual(feitos, [("media_player", "turn_on"), ("media_player", "select_source")])
        self.assertFalse(ex.erro)

    async def test_outro_aparelho_sabe_o_que_foi_feito(self) -> None:
        from agent.walter.cerebro import _Sessao
        cer, falso = await self.cerebro([msg([texto("Fui eu, pelo tablet.")]), msg([texto("Tá.")])])
        s = _Sessao(comando="põe um show no telão, escolhe você", conversa_id="tablet")
        s.quem.dispositivo, s.quem.area = "Tablet", "Diretoria"
        cer._anotar_recente(s, "Vou pôr o Queen no Live Aid, o maior show ao vivo.")
        await cer.conversar("mac", "por que tá tocando aquilo?", [], dispositivo={"nome": "Mac", "area": "Diretoria"})
        ctx = str(falso.pedidos[0]["messages"][-1]["content"][0]["text"])
        self.assertIn("por outros aparelhos", ctx)
        self.assertIn("Tablet (Diretoria)", ctx)
        self.assertIn("Queen no Live Aid", ctx)
        await cer.conversar("mac", "e agora?", [], dispositivo={"nome": "Mac", "area": "Diretoria"})
        ctx = str(falso.pedidos[1]["messages"][-1]["content"][0]["text"])
        self.assertNotIn("por outros aparelhos", ctx)  # já viu: não repete

if __name__ == "__main__":
    unittest.main()
