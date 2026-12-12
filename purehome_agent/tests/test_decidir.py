"""Testes da 1.4.5: o código decide o aparelho do YouTube e o cômodo das luzes quando a pessoa não diz.

Usa a casa inventada do test_telao (estúdio com telão atrás de tomada e botão de YouTube que chama um script).

Rodar (na pasta purehome_agent):  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter.conhecer import Quem  # noqa: E402
from agent.walter.ferramentas import Ferramentas  # noqa: E402
from agent.walter.ha import ListaCompras  # noqa: E402
from agent.walter.mapa import Atalho, Entidade, MapaCasa  # noqa: E402
from agent.walter.persona import montar_sistema  # noqa: E402
from test_telao import ESTADOS, WS  # noqa: E402
from test_walter import Base, HAFalso, msg, texto  # noqa: E402

FRASE = "Coloca no YouTube o show da banda, volume médio, e deixa só os LEDs ligados"


class TestDecidir(Base):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.ha = HAFalso(copy.deepcopy(ESTADOS))
        self.mapa = MapaCasa(self.ha, lambda: WS())
        self.ferr = Ferramentas(self.banco, ListaCompras(self.ha), mapa=self.mapa)
        await self.mapa.atualizar()

    def _outro_botao(self, area: str) -> None:
        self.mapa.mapa.atalhos["yt2"] = Atalho(
            "yt2", "YouTube", "androidtv", "adb_command", {"command": "am start com.google.android.youtube.tv"},
            "Casa › Cozinha", ["media_player.tv_cozinha"], area)

    def test_um_so_aparelho_decide(self) -> None:
        d = self.mapa.decidir_youtube(FRASE)
        self.assertIsNotNone(d)
        desc, area = d
        self.assertIn("script.telao_youtube", desc)
        self.assertEqual(area, "Estúdio")

    def test_sem_video_nao_decide(self) -> None:
        self.assertIsNone(self.mapa.decidir_youtube("deixa só os LEDs ligados"))

    def test_lugar_citado_fica_com_o_modelo(self) -> None:
        self.assertIsNone(self.mapa.decidir_youtube("põe um vídeo de jazz na TV da cozinha"))
        self.assertIsNone(self.mapa.decidir_youtube("põe no YouTube no telão o show"))

    def test_varios_comodos_usa_o_do_pedido(self) -> None:
        self._outro_botao("Cozinha")
        self.assertIsNone(self.mapa.decidir_youtube(FRASE))  # sem saber de onde veio: o modelo pergunta
        self.assertIn("script.telao_youtube", self.mapa.decidir_youtube(FRASE, "Estúdio")[0])
        self.assertIn("media_player.tv_cozinha", self.mapa.decidir_youtube(FRASE, "Cozinha")[0])

    def test_mesmo_comodo_prefere_o_que_liga(self) -> None:
        self._outro_botao("Estúdio")
        self.assertIn("script.telao_youtube", self.mapa.decidir_youtube(FRASE)[0])

    async def _cerebro(self):
        cer, _ = await self.cerebro([])
        return cer

    async def test_luzes_pelo_satelite(self) -> None:
        cer = await self._cerebro()
        linhas = cer.decisoes(Quem(area="Cozinha"), FRASE)
        self.assertTrue(any("tocar em" in x and "Não pergunte em qual aparelho" in x for x in linhas), linhas)
        self.assertTrue(any('comodo="Cozinha"' in x for x in linhas), linhas)

    async def test_luzes_pelo_aparelho(self) -> None:
        cer = await self._cerebro()
        linhas = cer.decisoes(Quem(), FRASE)  # satélite sem cômodo: vale o cômodo do aparelho escolhido
        self.assertTrue(any('comodo="Estúdio"' in x for x in linhas), linhas)

    async def test_comodo_citado_nao_decide(self) -> None:
        cer = await self._cerebro()
        linhas = cer.decisoes(Quem(area="Cozinha"), "apaga as luzes do estúdio")
        self.assertEqual(linhas, [])

    async def test_vai_no_contexto(self) -> None:
        cer, falso = await self.cerebro([msg([texto("Certo.")])])
        await cer.conversar("c1", FRASE, [], dispositivo={"nome": "Mac", "area": "Estúdio"})
        ctx = str(falso.pedidos[-1]["messages"][-1]["content"][0]["text"])
        self.assertIn("Decidido para este pedido: tocar em", ctx)
        self.assertIn('comodo="Estúdio"', ctx)

    def _barra(self, eid: str = "input_number.volume_telao", area: str = "Estúdio", **faixa) -> None:
        self.mapa.mapa.entidades[eid] = Entidade(
            eid, "Volume telão", area, "", [], "20", False,
            extra={"min": 0, "max": 100, "step": 5, **faixa}, vistas=[area])

    def test_volume_pela_barra_do_painel(self) -> None:
        self._barra()
        self.assertEqual(self.mapa.decidir_volume(FRASE, "Estúdio"), ("input_number.volume_telao", 50, 50))
        self.assertEqual(self.mapa.decidir_volume("põe o volume baixinho")[1:], (20, 20))
        self.assertEqual(self.mapa.decidir_volume("volume alto")[1:], (75, 75))
        self.assertEqual(self.mapa.decidir_volume("volume em 30 por cento")[1:], (30, 30))
        self.assertIsNone(self.mapa.decidir_volume("aumenta o volume"))  # sem nível: fica com o modelo

    def test_volume_arredonda_no_passo_da_faixa(self) -> None:
        self._barra(max=15, step=1)
        self.assertEqual(self.mapa.decidir_volume("volume médio")[1], 8)  # 7,5 de 0 a 15

    def test_volume_escolhe_a_barra_do_comodo(self) -> None:
        self._barra()
        self._barra("number.volume_cozinha", "Cozinha")
        self.assertIsNone(self.mapa.decidir_volume("volume médio"))  # duas barras e sem cômodo: o modelo decide
        self.assertEqual(self.mapa.decidir_volume("volume médio", "Cozinha")[0], "number.volume_cozinha")

    async def test_volume_vai_no_contexto(self) -> None:
        self._barra()
        cer = await self._cerebro()
        linhas = cer.decisoes(Quem(), FRASE)
        self.assertTrue(any("input_number.set_value em input_number.volume_telao com value=50" in x
                            and "não teclas" in x for x in linhas), linhas)

    async def test_aumenta_sem_numero_e_um_passo(self) -> None:  # caso real de 09/12: pulou para 85%
        self._barra()
        cer = await self._cerebro()
        linhas = cer.decisoes(Quem(area="Estúdio"), "Aumenta o volume do telão.")
        self.assertTrue(any("passo de 10 pontos" in x and "input_number.volume_telao" in x for x in linhas), linhas)
        linhas = cer.decisoes(Quem(area="Estúdio"), "Abaixar o volume do telão para 20%.")
        self.assertFalse(any("passo de 10 pontos" in x for x in linhas), linhas)  # com número vale o número
        self.assertTrue(any("value=20" in x for x in linhas), linhas)
        self.assertTrue(any("passo de 10" in x for x in cer.decisoes(Quem(area="Estúdio"), "Aumenta o volume do telão 2.")))
        self.assertIsNone(self.mapa.decidir_volume("deixa o volume mais alto"))
        self.assertTrue(any("passo de 10" in x for x in cer.decisoes(Quem(area="Estúdio"), "deixa o volume mais alto")))
        for frase in ("Aumenta o volume do telão em 5 pontos.", "Abaixa a persiana e liga o som.",
                      "aumenta o volume para cinquenta por cento"):
            self.assertFalse(any("passo de 10 pontos" in x for x in cer.decisoes(Quem(area="Estúdio"), frase)), frase)

    def test_prompt(self) -> None:
        self.assertIn("Decidido para este pedido", montar_sistema("walter"))


if __name__ == "__main__":
    unittest.main()
