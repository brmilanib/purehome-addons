"""Testes da 1.4.1: o Walter só diz que fez com o resultado das ferramentas.

Caso da loja (nomes inventados aqui): pedido composto por voz, o Claude buscou no mapa, a resposta seguinte foi cortada
pelo limite de tokens (thinking + acoes_executar grande) e veio sem texto; o add-on respondia "Pronto." sem ter feito
nada. Também: TV indisponível porque a tomada está desligada e nenhum passo liga a tomada.

Rodar (na pasta purehome_agent):  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter.cerebro import MAX_TOKENS, MAX_TOKENS_GRANDE, NAO_CONSEGUI, NAO_FEZ, NAO_TOCOU, Resposta  # noqa: E402
from agent.walter.conhecer import Quem  # noqa: E402
from agent.walter.ferramentas import Ferramentas  # noqa: E402
from agent.walter.ha import ListaCompras  # noqa: E402
from agent.walter.mapa import MapaCasa  # noqa: E402
from agent.walter.persona import montar_sistema  # noqa: E402
from test_acoes import PASSOS, TOMADA, TV, HACasa, WSCasa, _rapido  # noqa: E402
from test_walter import LUZ, Base, msg, texto, uso  # noqa: E402

BUSCA = uso("t1", "mapa_buscar", {"texto": "youtube leds"})
SEM_TOMADA = PASSOS[1:]  # adb na TV, volume e luzes, sem ligar a tomada antes


class TestProntoHonesto(Base):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        _rapido(self)
        self.ha = HACasa()
        self.mapa = MapaCasa(self.ha, lambda: WSCasa())
        self.ferr = Ferramentas(self.banco, ListaCompras(self.ha), mapa=self.mapa)

    def mudou(self) -> list[tuple[str, str]]:
        return [(d, s) for d, s, _ in self.ha.chamadas if d != "GET"]

    async def test_resposta_cortada_repete_com_mais_espaco(self) -> None:
        cer, falso = await self.cerebro([
            msg([BUSCA], "tool_use"),
            msg([], "max_tokens"),  # cortada no meio: nada executado
            msg([uso("t2", "acoes_executar", {"passos": PASSOS, "confirmado": False})], "tool_use"),
            msg([texto("Já estou ligando o painel, começa em instantes.")]),
        ])
        r = await cer.conversar("c1", "põe o show no youtube e deixa só os leds", [LUZ])
        self.assertEqual(r, Resposta("Já estou ligando o painel, começa em instantes.", False))
        self.assertEqual([p["max_tokens"] for p in falso.pedidos], [MAX_TOKENS, MAX_TOKENS, MAX_TOKENS_GRANDE,
                                                                    MAX_TOKENS_GRANDE])
        self.assertIn(("switch", "turn_on"), self.mudou())
        await self.esperar()

    async def esperar(self) -> None:
        import asyncio
        for _ in range(200):
            if not self.ferr.acoes._tarefas:
                return
            await asyncio.sleep(0.01)

    async def test_cortada_duas_vezes_diz_que_nao_conseguiu(self) -> None:
        cer, _ = await self.cerebro([msg([BUSCA], "tool_use"), msg([], "max_tokens"), msg([], "max_tokens")])
        r = await cer.conversar("c1", "põe o show no youtube", [LUZ])
        self.assertEqual(r.texto, NAO_CONSEGUI)
        self.assertEqual(self.mudou(), [])

    async def test_sem_texto_e_sem_acao_nao_diz_pronto(self) -> None:
        cer, _ = await self.cerebro([msg([BUSCA], "tool_use"), msg([])])
        r = await cer.conversar("c1", "põe o show no youtube", [LUZ])
        self.assertEqual(r.texto, NAO_CONSEGUI)

    async def test_disse_pronto_sem_fazer_e_cobrado(self) -> None:
        cer, falso = await self.cerebro([
            msg([BUSCA], "tool_use"),
            msg([texto("Pronto.")]),  # mentira: nada foi executado
            msg([uso("t2", "acoes_executar", {"passos": PASSOS, "confirmado": False})], "tool_use"),
            msg([texto("Já estou ligando o painel.")]),
        ])
        r = await cer.conversar("c1", "põe o show no youtube", [LUZ])
        self.assertEqual(r.texto, "Já estou ligando o painel.")
        self.assertEqual(falso.pedidos[2]["messages"][-1]["content"][0]["text"], NAO_FEZ)
        self.assertIn(("switch", "turn_on"), self.mudou())
        await self.esperar()

    async def test_ja_esta_tocando_sem_fazer_e_cobrado(self) -> None:
        # 15/12: o telão foi desligado por outro aparelho e esta conversa ainda achava que o vídeo tocava
        cer, falso = await self.cerebro([
            msg([texto("O show já está tocando no YouTube.")]),
            msg([uso("t2", "acoes_executar", {"passos": PASSOS, "confirmado": False})], "tool_use"),
            msg([texto("Já estou ligando o painel.")]),
        ])
        r = await cer.conversar("c1", "liga o show no youtube, volume médio", [LUZ])
        self.assertEqual(r.texto, "Já estou ligando o painel.")
        self.assertEqual(falso.pedidos[1]["messages"][-1]["content"][0]["text"], NAO_TOCOU)
        self.assertIn(("switch", "turn_on"), self.mudou())
        await self.esperar()

    async def test_pergunta_sobre_video_nao_e_cobrada(self) -> None:
        cer, _ = await self.cerebro([msg([texto("Quer o show ao vivo ou o clipe?")])])
        r = await cer.conversar("c1", "põe o show no youtube", [LUZ])
        self.assertEqual(r.texto, "Quer o show ao vivo ou o clipe?")

    async def test_insiste_sem_fazer(self) -> None:
        cer, _ = await self.cerebro([msg([BUSCA], "tool_use"), msg([texto("Pronto.")]), msg([texto("Liguei tudo.")])])
        r = await cer.conversar("c1", "põe o show no youtube", [LUZ])
        self.assertEqual(r.texto, NAO_CONSEGUI)

    async def test_pronto_depois_de_ferramenta_do_ha_vale(self) -> None:
        cer, _ = await self.cerebro([msg([uso("h1", "HassTurnOn", {"name": "luz"})], "tool_use"),
                                     msg([texto("Pronto, liguei a luz.")])])
        p = await cer.conversar("c1", "liga a luz", [LUZ])
        r = await cer.continuar(p.rodada, [{"id": "h1", "conteudo": {"success": True}}])
        self.assertEqual(r.texto, "Pronto, liguei a luz.")

    async def test_ferramenta_do_ha_com_erro_nao_conta(self) -> None:
        cer, _ = await self.cerebro([msg([uso("h1", "HassTurnOn", {"name": "luz"})], "tool_use"),
                                     msg([texto("Pronto.")]), msg([texto("Não achei essa luz.")])])
        p = await cer.conversar("c1", "liga a luz", [LUZ])
        r = await cer.continuar(p.rodada, [{"id": "h1", "conteudo": "não achei", "erro": True}])
        self.assertEqual(r.texto, "Não achei essa luz.")

    async def test_tv_desligada_sem_passo_que_liga(self) -> None:
        quem = Quem()
        r, erro = await self.ferr.executar("acoes_executar", {"passos": SEM_TOMADA, "confirmado": False}, quem)
        self.assertFalse(erro)
        self.assertTrue(r.startswith("Nada foi feito"), r)
        self.assertIn(TV, r)
        self.assertIn(TOMADA, r)  # mesma área: a tomada aparece como candidata
        self.assertIn("atalho ", r)  # e os botões do painel do cômodo
        self.assertEqual(self.mudou(), [])
        self.assertIsNone(quem.ultima_sequencia)

    async def test_falha_em_segundo_plano_avisa_no_ha_e_no_contexto(self) -> None:
        self.ha.recargas_para_voltar = 99
        cer, falso = await self.cerebro([
            msg([uso("t2", "acoes_executar", {"passos": PASSOS, "confirmado": False})], "tool_use"),
            msg([texto("Já estou ligando o painel.")]),
            msg([texto("Não consegui ligar a TV.")]),
        ])
        await cer.conversar("c1", "põe o show", [LUZ])
        await self.esperar()
        nota = [d for d, s, x in self.ha.chamadas if d == "persistent_notification"]
        self.assertEqual(nota, ["persistent_notification"])
        await cer.conversar("c1", "e aí?", [LUZ])
        self.assertIn("Parei no passo 2 de 5", falso.pedidos[2]["messages"][-1]["content"][0]["text"])

    async def test_onde_tem_youtube(self) -> None:
        self.ha.entidades.append({"entity_id": "media_player.tv_sala", "state": "on", "attributes": {
            "friendly_name": "TV da sala", "source_list": ["HDMI 1", "Netflix", "YouTube"]}})
        await self.mapa.atualizar()
        onde = self.mapa.onde_tem_youtube()
        self.assertEqual(len(onde), 2, onde)
        self.assertIn(TV, onde[0])  # o do botão de YouTube no painel vem primeiro, como preferido
        self.assertIn("botão de YouTube no painel 'Casa › Escritório › TV' (preferido)", onde[0])
        self.assertEqual(onde[1], "TV da sala — sem cômodo; media_player.tv_sala; só pela fonte YouTube")
        self.assertIn("- Onde tem YouTube: ", self.mapa.resumo().split("\n")[1])
        sala = self.mapa.buscar("tv da sala")["entidades"][0]
        self.assertEqual(sala["youtube_na_fonte"], "YouTube")

    def test_prompt(self) -> None:
        s = montar_sistema("walter")
        self.assertIn('sem o resultado da ferramenta dizer "Feito"', s)
        self.assertIn("Onde tem YouTube", s)
        self.assertIn("pergunte em poucas palavras", s)
        self.assertIn("vá direto nele, sem perguntar", s)
        self.assertIn("nomes que o cliente usa", s)
        self.assertIn('"Conferido: tocando no YouTube"', s)


if __name__ == "__main__":
    unittest.main()
