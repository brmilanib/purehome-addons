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
        # "Certo." sem ação num pedido de vídeo é cobrado (1.16.18): a segunda resposta fecha o pedido
        cer, falso = await self.cerebro([msg([texto("Certo.")]), msg([texto("Não consegui.")])])
        await cer.conversar("c1", FRASE, [], dispositivo={"nome": "Mac", "area": "Estúdio"})
        ctx = str(falso.pedidos[0]["messages"][-1]["content"][0]["text"])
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

    def test_volume_vai_no_receiver_do_cartao_do_telao(self) -> None:
        # 15/12: "volume 50%" mexeu na barra antiga do Fire TV (já em 50, nada mudou); o cartão do telão mexe no Denon
        self._barra()
        self.mapa.mapa.entidades["media_player.denon"] = Entidade(
            "media_player.denon", "Receiver Denon", "Estúdio", "", [], "on", False,
            extra={"volume_max_painel": 0.6}, vistas=["Estúdio"])
        self.assertEqual(self.mapa.decidir_volume(FRASE, "Estúdio"), ("media_player.denon", 0.5, 50))
        self.assertEqual(self.mapa.decidir_volume("volume em 90 por cento", "Estúdio")[1], 0.6)  # teto do cartão
        self.assertEqual(self.mapa.decidir_volume("volume baixinho")[0], "media_player.denon")

    def test_reclamacao_de_volume_nao_vira_nivel(self) -> None:
        # 16/12: "Acha o som um pouquinho alto?" (era "abaixa o som") mandou o volume para 75% e ele aumentou
        self._barra()
        for frase in ("Acha o som um pouquinho alto?", "o som tá alto", "põe o som mais alto", "o volume está muito baixo"):
            self.assertIsNone(self.mapa.decidir_volume(frase), frase)
        self.assertIsNotNone(self.mapa.decidir_volume("deixa o volume baixinho"))

    async def test_dica_de_volume_ao_modelo_confere_a_frase_como_o_atalho(self) -> None:
        # 22/12: o atalho já não agia, mas o modelo recebia "Decidido: volume 75%" em "não deixa o som alto"
        self._barra()
        self.mapa.mapa.entidades["media_player.denon"] = Entidade(
            "media_player.denon", "Receiver Denon", "Estúdio", "", [], "on", False,
            extra={"volume_max_painel": 0.6}, vistas=["Estúdio"])
        cer = await self._cerebro()
        for frase in ("não deixa o som alto", "volume mais 10%", "reduz o volume em 10%", "volume 50% daqui a 10 minutos",
                      "volume 30% às 22h", "abaixa o som dos 50% pra 30%", "volume 30% às oito", "acrescenta 10% no volume",
                      "para de deixar o som alto", "o vizinho reclamou do som alto", "o volume está em 50%",
                      "assim que o jogo acabar, volume 30%", "antes de dormir, volume 20%", "volume 10%, pra baixo"):
            linhas = cer.decisoes(Quem(), frase)
            # só o aparelho certo (sem ele o modelo ia na barra antiga do Fire TV), sem valor e sem mandar agir
            self.assertEqual(len(linhas), 1, frase)
            self.assertIn("o volume aqui é o de media_player.denon", linhas[0])
            self.assertNotRegex(linhas[0], r"%|\d|volume_set|por cento")
        for frase, pct in (("volume 50%", 50), ("volume 80%", 60),  # com teto, o que fica
                           ("volume 50% e apaga a luz", 50), ("fecha o portão, volume 30%", 30),
                           ("coloca a luz em 50% e o som em 30%", 30), ("apaga a luz às 22h e coloca o volume em 30%", 30),
                           ("deixa o jogo acabar e abaixa o som pra 20%", 20)):
            linhas = cer.decisoes(Quem(), frase)
            dica = [x for x in linhas if f"volume {pct}% =" in x and f"volume_level={pct / 100}" in x]
            self.assertEqual(len(dica), 1, linhas)
            # com outra ordem junto, o valor vai sem mandar mexer já: a hora pode valer para os dois
            self.assertEqual("se é agora ou depois, quem diz é a frase" in dica[0], frase not in ("volume 50%", "volume 80%"))

    async def test_volume_relativo_vai_no_receiver_do_cartao(self) -> None:
        # 16/12: "abaixe um pouquinho o volume do telão" mexeu na barra do Fire TV (65→55) com o Denon em 35%: dois números
        self._barra()
        self.mapa.mapa.entidades["media_player.denon"] = Entidade(
            "media_player.denon", "Receiver Denon", "Estúdio", "", [], "on", False,
            extra={"volume_max_painel": 0.6}, vistas=["Estúdio"])
        cer = await self._cerebro()
        linhas = cer.decisoes(Quem(), "abaixe um pouquinho o volume")
        self.assertTrue(any("media_player.denon" in x and "no máximo 60%" in x for x in linhas), linhas)
        self.assertFalse(cer.decisoes(Quem(), "apaga a luz"))

    async def test_volume_atual_vai_lido_no_contexto(self) -> None:
        # 16/12, 18:05: "Mas por que você escolheu isso aí? Aumenta um pouco o som." — o modelo pediu o estado pelo
        # nome, o Home Assistant deu erro e ele subiu sem saber de onde; agora o código já manda o número lido
        self._barra()
        self.mapa.mapa.entidades["media_player.denon"] = Entidade(
            "media_player.denon", "Receiver Denon", "Estúdio", "", [], "on", False,
            extra={"volume_max_painel": 0.6}, vistas=["Estúdio"])
        self.ha.entidades.append({"entity_id": "media_player.denon", "state": "on",
                                  "attributes": {"volume_level": 0.43}})
        cer = await self._cerebro()
        frase = "Mas por que você escolheu isso aí? Aumenta um pouco o som."
        self.assertEqual(await cer._volume_agora(Quem(), frase), 43)
        linhas = cer.decisoes(Quem(), frase, 43)
        self.assertTrue(any("media_player.denon" in x and "o volume agora é 43% (já lido, não consulte)" in x
                            for x in linhas), linhas)
        self.assertIsNone(await cer._volume_agora(Quem(), "apaga a luz"))
        self.assertIsNone(await cer._volume_agora(Quem(), "põe o volume em 30%"))  # com número o código já decide
        self.ha.entidades[-1]["attributes"] = {}  # receiver desligado: sem número, nada inventado
        self.assertIsNone(await cer._volume_agora(Quem(), "aumenta um pouco o som"))

    async def test_aumentar_com_numero_e_quanto_muda(self) -> None:
        # 18/12: "Aumenta o volume no 5%" com o som em ~30% foi para 5% (a pessoa corrigiu); "Aumenta o som do telão
        # em 50%" foi para 50%. Com verbo de subir ou baixar, o número é quanto mudar; "pra 50" é o valor final
        d = self.mapa.delta_volume
        self.assertEqual(d("Gostei, gostei do vídeo. Parabéns. Aumenta o volume no 5%."), 5)
        self.assertEqual(d("Aumenta o som do telão em 50%."), 50)
        self.assertEqual(d("baixa o volume 10 pontos"), -10)
        self.assertEqual(d("abaixa o som em 5 por cento"), -5)
        self.assertEqual(d("sobe o som uns 10%"), 10)
        for frase in ("aumenta o volume pra 50%", "aumenta o som para 40 por cento", "sobe o volume até 30%",
                      "volume em 30 por cento", "aumenta o volume", "coloca o volume em 50%",
                      "volume 20% no descanso de tela", "fala sobre o som 50%", "aumenta o volume pra uns 50%",
                      "sobe o som pra tipo 40%", "abaixa o som dos 50% pra 30%",
                      "aumentou demais o volume, deixa em 20%", "aumenta a luz e põe o volume em 30%"):
            self.assertIsNone(d(frase), frase)
        self._barra()
        cer = await self._cerebro()
        linhas = cer.decisoes(Quem(area="Estúdio"), "Aumenta o volume no 5%.")  # casa sem receiver: a barra do painel
        self.assertTrue(any("exatamente +5 pontos" in x and "input_number.volume_telao" in x for x in linhas), linhas)
        self.mapa.mapa.entidades["media_player.denon"] = Entidade(
            "media_player.denon", "Receiver Denon", "Estúdio", "", [], "on", False,
            extra={"volume_max_painel": 0.6}, vistas=["Estúdio"])
        self.assertIsNone(self.mapa.decidir_volume("Aumenta o volume no 5%.", "Estúdio"))  # não decide 5% fixo
        self.assertEqual(self.mapa.decidir_volume("aumenta o volume pra 50%", "Estúdio")[2], 50)
        linhas = cer.decisoes(Quem(), "Aumenta o volume no 5%.")
        self.assertTrue(any("exatamente +5 pontos" in x for x in linhas), linhas)
        self.assertFalse(any("volume 5%" in x for x in linhas), linhas)
        linhas = cer.decisoes(Quem(), "Aumenta o som do telão em 50%.")
        self.assertTrue(any("antes pergunte" in x for x in linhas), linhas)  # salto grande: pergunta

    async def test_volume_direto_nao_confunde_o_quanto_com_o_valor(self) -> None:
        # 22/12: "aumenta o volume em 5%" é somar 5, não pôr em 5%; o atalho sem modelo não pode mandar 0,05
        self._barra()
        self.mapa.mapa.entidades["media_player.denon"] = Entidade(
            "media_player.denon", "Receiver Denon", "Estúdio", "", [], "on", False,
            extra={"volume_max_painel": 0.6}, vistas=["Estúdio"])
        for frase in ("aumenta o volume em 5%", "abaixa o som 10%", "sobe 5% o volume do telão"):
            cer, claude = await self.cerebro([msg([texto("Qual aparelho?")])] * 2)
            await cer.conversar("c1", frase, [], dispositivo={"nome": "Mac", "area": "Estúdio"})
            self.assertEqual([c for c in self.ha.chamadas if c[1] in ("volume_set", "set_value")], [], frase)
            self.assertTrue(claude.pedidos, frase)
        cer, claude = await self.cerebro([])
        await cer.conversar("c2", "volume 50%", [], dispositivo={"nome": "Mac", "area": "Estúdio"})
        self.assertEqual([c for c in self.ha.chamadas if c[0] != "GET"],
                         [("media_player", "volume_set", {"entity_id": "media_player.denon", "volume_level": 0.5})])
        self.assertEqual(claude.pedidos, [])

    def test_receiver_lido_do_cartao(self) -> None:
        from agent.walter.mapa import receivers_dos_cartoes
        cfg = {"views": [{"title": "Diretoria", "cards": [
            {"type": "custom:purehome-telao-card", "entity": "media_player.fire", "receiver": "media_player.denon",
             "volume": "input_number.volume_painel_telas"},
            {"type": "custom:outro", "receiver": "media_player.sala", "volume_max": 0.8}]}]}
        self.assertEqual(receivers_dos_cartoes(cfg), {"media_player.denon": 0.6, "media_player.sala": 0.8})

    async def test_volume_vai_no_contexto(self) -> None:
        self._barra()
        cer = await self._cerebro()
        linhas = cer.decisoes(Quem(), FRASE)
        self.assertTrue(any("input_number.set_value em input_number.volume_telao com value=50" in x
                            and "não teclas" in x for x in linhas), linhas)

    def test_prompt(self) -> None:
        self.assertIn("Decidido para este pedido", montar_sistema("walter"))


if __name__ == "__main__":
    unittest.main()
