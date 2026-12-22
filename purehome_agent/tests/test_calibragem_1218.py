"""Casos reais da calibragem de 18/12/2026 (pedidos de 17/12), com a frase como ela foi ouvida."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent.walter import cerebro as cer_mod  # noqa: E402
from agent.walter.aprender import e_preferencia  # noqa: E402
from agent.walter.cerebro import PedidoFerramentas, Resposta, _chave_aberto  # noqa: E402
from agent.walter.rapido import Rapido  # noqa: E402
from test_rapido import CTX, FERR, ModeloFalso, decisao  # noqa: E402
from test_walter import Base, msg, texto, uso  # noqa: E402

OK = {"conteudo": {"success": True}, "erro": False}


class TestPortaoRepetido(Base):
    """17/12, 10:52:44 e 10:52:49: "Abre o portão." (satélite) e "Abrir portão." (outro aparelho) mandaram o
    portão duas vezes em 5 s. Num portão de pulso, o segundo comando pode parar o primeiro."""

    async def _abrir(self, cer, conversa: str, frase: str, aparelho: str):
        return await cer.conversar(conversa, frase, FERR, CTX, dispositivo={"id": aparelho, "nome": aparelho})

    async def test_segundo_aparelho_pergunta_antes_de_mandar_de_novo(self) -> None:
        cer, claude = await self.cerebro([msg([uso("t1", "script__abrir_portao", {})], "tool_use"),
                                          msg([texto("Acabei de mandar abrir. Quer que eu mande de novo?")])])
        cer.rapido = Rapido(ModeloFalso([decisao("script__abrir_portao", {}), decisao("script__abrir_portao", {})]))
        r = await self._abrir(cer, "c1", "Abre o portão.", "satelite")
        self.assertIsInstance(r, PedidoFerramentas)
        fim = await cer.continuar(r.rodada, [{"id": r.chamadas[0]["id"], **OK}])
        # o comando foi mandado; só o sensor diz se abriu
        self.assertEqual(fim, Resposta(cer_mod.SENSIVEL_MANDADO, False))
        r = await self._abrir(cer, "c2", "Abrir portão.", "outro")
        self.assertEqual(r, Resposta("Acabei de mandar abrir. Quer que eu mande de novo?", True))
        # nada chegou ao Home Assistant: o Claude tentou e recebeu o aviso
        self.assertIn("há poucos segundos", str(claude.pedidos[1]["messages"][-1]["content"]))

    async def test_depois_do_tempo_abre_normalmente(self) -> None:
        cer, _ = await self.cerebro([])
        cer.rapido = Rapido(ModeloFalso([decisao("script__abrir_portao", {})]))
        cer.abertos[_chave_aberto("script__abrir_portao", {})] = -1e9  # mandado há muito tempo
        r = await self._abrir(cer, "c1", "Abrir portão de carros.", "outro")
        self.assertEqual([c["nome"] for c in r.chamadas], ["script__abrir_portao"])

    async def test_atalho_recusado_pelo_ha_nao_conta_como_mandado(self) -> None:
        cer, _ = await self.cerebro([msg([uso("t1", "script__abrir_portao", {})], "tool_use")])
        cer.rapido = Rapido(ModeloFalso([decisao("script__abrir_portao", {})]))
        r = await self._abrir(cer, "c1", "Abre o portão.", "satelite")
        r = await cer.continuar(r.rodada, [{"id": r.chamadas[0]["id"], "conteudo": "erro", "erro": True}])
        # o Claude tenta de novo no mesmo pedido e o portão vai, sem pergunta
        self.assertEqual([c["nome"] for c in r.chamadas], ["script__abrir_portao"])

    def test_chave_pelo_alvo(self) -> None:
        # "abre o portão" não barra "abre a porta"; maiúscula e tipo não mudam o alvo
        self.assertNotEqual(_chave_aberto("intent__HassTurnOn", {"name": "Portão"}),
                            _chave_aberto("intent__HassTurnOn", {"name": "Porta"}))
        self.assertEqual(_chave_aberto("intent__HassTurnOn", {"name": "Portão", "domain": ["cover"]}),
                         _chave_aberto("intent__HassTurnOn", {"name": "portão"}))

    async def test_nao_abriu_36_s_depois_manda_de_novo(self) -> None:
        cer, _ = await self.cerebro([])
        cer.rapido = Rapido(ModeloFalso([decisao("script__abrir_portao", {})]))
        cer.abertos[_chave_aberto("script__abrir_portao", {})] = cer_mod.time.monotonic() - 36
        r = await self._abrir(cer, "c1", "Abrir o portão de novo.", "outro")
        self.assertEqual([c["nome"] for c in r.chamadas], ["script__abrir_portao"])

    async def test_depois_do_sim_manda(self) -> None:
        cer, claude = await self.cerebro([msg([uso("t1", "script__abrir_portao", {})], "tool_use"),
                                          msg([texto("Acabei de mandar abrir. Mando de novo?")]),
                                          msg([uso("t2", "script__abrir_portao", {})], "tool_use")])
        cer.rapido = Rapido(ModeloFalso([decisao("script__abrir_portao", {}), '{"rota": "claude"}']))
        cer.abertos[_chave_aberto("script__abrir_portao", {})] = cer_mod.time.monotonic()
        r = await self._abrir(cer, "c2", "Abrir portão.", "outro")
        self.assertEqual(r, Resposta("Acabei de mandar abrir. Mando de novo?", True))
        r = await self._abrir(cer, "c2", "sim", "outro")
        self.assertEqual([c["nome"] for c in r.chamadas], ["script__abrir_portao"])

    async def test_luz_nao_tem_fala_de_portao(self) -> None:
        cer, _ = await self.cerebro([])
        cer.rapido = Rapido(ModeloFalso([decisao("intent__HassTurnOn", {"name": "Escritório"})]))
        r = await cer.conversar("c1", "acende a luz do escritório", FERR, CTX)
        fim = await cer.continuar(r.rodada, [{"id": r.chamadas[0]["id"], **OK}])
        self.assertNotEqual(fim.texto, cer_mod.SENSIVEL_MANDADO)


class TestFicaAcesoComLugar(unittest.TestCase):
    """Achado da revisão da memória (17/12): "o letreiro da loja fica aceso" não virava preferência."""

    def test_aparelho_com_o_lugar(self) -> None:
        for frase in ("O letreiro da loja fica aceso.", "a luz do banheiro fica acesa", "o abajur da sala fica ligado"):
            self.assertTrue(e_preferencia(frase), frase)
        for frase in ("o portão da garagem fica aberto", "a luz do banheiro fica acesa até eu voltar",
                      "o letreiro da loja fica aceso?"):
            self.assertFalse(e_preferencia(frase), frase)
