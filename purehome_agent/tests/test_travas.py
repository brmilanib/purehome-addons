"""Travas de porta, portão e loja iguais em todos os caminhos (22/12): o que o Assist já conferia na frase vale também
para as ferramentas próprias (servico_chamar, atalho_executar, acoes_executar, depois_executar).

Rodar (na pasta purehome_agent):  python -m unittest tests.test_travas -v
"""
from __future__ import annotations

import json
import sys
import time
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent.walter.cerebro import PedidoFerramentas, _Sessao  # noqa: E402
from agent.walter.acoes import Acoes  # noqa: E402
from agent.walter.casa import Aparelho  # noqa: E402
from agent.walter.ferramentas import Ferramentas  # noqa: E402
from agent.walter.ha import HAErro, ListaCompras  # noqa: E402
from agent.walter.mapa import Atalho, Entidade, Mapa, MapaCasa  # noqa: E402
from agent.walter.rapido import abre_ou_fecha_lugar, combinado_do_script, script_citado  # noqa: E402
from agent.walter.voz import Voz  # noqa: E402
from test_walter import Base, HAFalso, msg, texto, uso  # noqa: E402

FERR = [{"name": n, "description": "", "input_schema": {"type": "object", "properties": {}}}
        for n in ("script__abrir_portao", "script__abrir_porta_rolo")]


def casa(ha: HAFalso) -> MapaCasa:
    m = MapaCasa(ha, None)
    nomes = {"switch.porta_de_rolo": "Porta de rolo", "cover.rolo": "Porta de rolo", "switch.ventilador": "Ventilador",
             "switch.portao": "Portão", "light.entrada": "Luz da porta", "switch.telao": "Telão",
             "script.abrir_porta_rolo": "Abrir porta de rolo", "script.abrir_loja": "Abrir loja",
             "script.fechar_loja": "Fechar loja", "script.abrir_youtube_telao": "Abrir YouTube no telão",
             "button.fechar_portao": "Fechar portão", "lock.social": "Social",
             "cover.portao_social": "Portão social", "script.abrir_portao_social": "Abrir portão social"}
    botao = Atalho("rolo", "Rolo", "switch", "turn_on", {"entity_id": "switch.porta_de_rolo"}, "Casa", ["switch.porta_de_rolo"])
    tudo = Atalho("tudo", "Tudo", "cover", "open_cover", {"area_id": "loja"}, "Casa", [])
    m.mapa = Mapa({e: Entidade(e, n, "Loja", "", [], "off", True) for e, n in nomes.items()},
                  {"rolo": botao, "tudo": tudo}, ["Loja"], time.monotonic())

    async def atualizar(forcar: bool = False) -> Mapa:
        return m.mapa
    m.atualizar = atualizar  # type: ignore[method-assign]
    return m


class TestChecar(unittest.TestCase):
    def checar(self, servico: str, dados: dict[str, Any], livre: bool = True) -> str:
        return casa(HAFalso()).checar(*servico.split("."), dados, livre)[0]

    def test_porta_e_lugar_inteiro_pedem_confirmacao(self) -> None:
        for servico, eid in (("switch.turn_on", "switch.porta_de_rolo"), ("cover.open_cover", "cover.rolo"),
                             ("script.turn_on", "script.abrir_porta_rolo"), ("script.turn_on", "script.abrir_loja"),
                             ("script.toggle", "script.fechar_loja"), ("homeassistant.turn_on", "script.fechar_loja")):
            self.assertEqual(self.checar(servico, {"entity_id": eid}), "confirmar", eid)
        for servico in ("script.abrir_porta_rolo", "script.abrir_loja", "script.fechar_loja"):
            self.assertEqual(self.checar(servico, {}), "confirmar", servico)

    def test_luz_da_porta_e_aparelho_comum_passam(self) -> None:
        for servico, eid in (("light.turn_on", "light.entrada"), ("switch.turn_on", "switch.ventilador"),
                             ("script.turn_on", "script.abrir_youtube_telao"), ("script.turn_off", "script.fechar_loja")):
            self.assertEqual(self.checar(servico, {"entity_id": eid}), "ok", eid)

    def test_chamada_livre_precisa_dizer_o_aparelho(self) -> None:
        for servico, dados in (("cover.open_cover", {"area_id": "loja"}), ("homeassistant.turn_on", {"device_id": "d1"}),
                               ("homeassistant.turn_on", {"entity_id": "all"}), ("light.turn_on", {"floor_id": ["terreo"]}),
                               ("cover.open_cover", {"target": {"label_id": "x"}}),
                               ("switch.turn_on", {"entity_id": ["switch.ventilador", "all"]})):
            self.assertEqual(self.checar(servico, dados), "negado", dados)
        self.assertEqual(self.checar("cover.open_cover", {"target": {"entity_id": "cover.rolo"}}), "confirmar")

    def test_botao_de_painel_para_a_area_inteira(self) -> None:
        self.assertEqual(self.checar("cover.open_cover", {"area_id": "loja"}, False), "confirmar")
        self.assertEqual(self.checar("homeassistant.turn_on", {"entity_id": "all"}, False), "confirmar")
        self.assertEqual(self.checar("light.turn_on", {"area_id": "loja"}, False), "ok")


class TestLugarInteiro(unittest.TestCase):
    def test_so_verbo_mais_lugar(self) -> None:
        for nome, esperado in (("abrir_loja", ("abrir", "loja")), ("fechar_a_loja", ("fechar", "loja")),
                               ("encerrar_loja", ("fechar", "loja")), ("abrir_casa", ("abrir", "casa")),
                               ("fechar_porta_da_loja", None), ("abrir_portao", None), ("loja_desligar_luzes", None),
                               ("abrir_youtube_telao", None), ("loja", None)):
            self.assertEqual(abre_ou_fecha_lugar("script__" + nome), esperado, nome)
        self.assertIsNone(abre_ou_fecha_lugar("HassTurnOn"))

    def test_a_frase_precisa_do_verbo_e_do_lugar(self) -> None:
        def c(script: str, frase: str, ensinado: str = "") -> bool:
            return script_citado("script__" + script, frase, ensinado)
        for frase in ("fecha a loja", "Pode fechar a loja.", "encerra a loja", "fecha logo a nossa loja", "Fecha, já, a loja",
                      "fecha tudo na loja", "fecha tudo da loja"):
            self.assertTrue(c("fechar_loja", frase), frase)
        for frase in ("desliga a loja", "apaga o ar da loja", "acende a luz da loja", "fecha a porta da loja", "abre a loja",
                      "pode fechar\nloja vazia", "não fecha a loja", "fecha tudo", "desliga tudo da loja"):
            self.assertFalse(c("fechar_loja", frase), frase)
        self.assertTrue(c("abrir_loja", "abre a loja"))
        self.assertFalse(c("abrir_loja", "acende a luz da loja"))
        self.assertTrue(c("abrir_youtube_telao", "coloca o youtube no telão"))

    def test_o_que_a_casa_ensinou_nao_fecha_o_lugar_inteiro(self) -> None:
        # 22/12: "ao fechar a loja, desligar também o backlight" fazia "desliga o backlight da loja" citar fechar_loja
        combinado = "Ao fechar a loja, desligar também o backlight."
        self.assertFalse(script_citado("script__fechar_loja", "desliga o backlight da loja", combinado))
        self.assertTrue(script_citado("script__fechar_loja", "fecha a loja", combinado))
        self.assertTrue(combinado_do_script("script__fechar_loja", combinado))  # fechou de fato: o combinado vale
        self.assertTrue(script_citado("script__diretoria_desligar_luzes", "apaga o escritório",
                                      "escritório e diretoria são o mesmo lugar"))  # os outros scripts seguem iguais


class TestSimDoAbrir(Base):
    """O sim vale para o que foi perguntado, no pedido seguinte, e só se for um sim."""

    async def abre(self, resposta: str, ferramenta: str = "script__abrir_portao", args: dict[str, Any] | None = None,
                   perguntado: tuple[str, dict[str, Any]] = ("script__abrir_portao", {}), turnos: int = 1) -> bool:
        cer, _ = await self.cerebro([])
        s = _Sessao(comando="Ape o portão", turnos=1)
        self.assertIsNotNone(cer._abrir(s, *perguntado))
        s.comando, s.turnos = resposta, 1 + turnos
        return cer._abrir(s, ferramenta, args or {}) is None

    async def test_so_o_sim_claro_ou_o_verbo_libera(self) -> None:
        for resposta, abriu in (("Sim.", True), ("abre", True), ("pode abrir", True), ("obrigado", False),
                                ("não abre", False), ("não", False), ("Isso. Sim.", True), ("tá alto", False),
                                ("pode deixar", False), ("Walter.", False), ("ai", False), ("pode fechar", False)):
            self.assertEqual(await self.abre(resposta), abriu, resposta)

    async def test_o_sim_do_portao_nao_abre_outra_porta(self) -> None:
        self.assertFalse(await self.abre("sim", "script__abrir_porta_rolo"))
        portao = ("HassTurnOn", {"name": "Portão"})
        self.assertTrue(await self.abre("sim", "HassTurnOn", {"name": "portao", "domain": ["switch"]}, portao))
        self.assertFalse(await self.abre("sim", "HassTurnOn", {"name": "Porta de rolo"}, portao))
        self.assertFalse(await self.abre("não abre", "HassTurnOn", {"name": "Porta de rolo"}, portao))

    async def test_o_mesmo_portao_por_outra_rota(self) -> None:
        # o mesmo portão é script__abrir_x no Assist e cover.x nas ferramentas próprias
        script, cover = "script__abrir_portao_social", {"name": "Portão social", "entity_id": ["cover.portao_social"],
                                                        "domain": ["cover"], "device_class": ["gate"]}
        self.assertTrue(await self.abre("Isso. Sim.", script, {}, ("HassTurnOn", cover)))
        self.assertTrue(await self.abre("Isso. Sim.", "HassTurnOn", cover, (script, {})))
        self.assertTrue(await self.abre("sim", "HassTurnOn", {"name": "Portãozinho", "domain": ["cover"]},
                                        ("script__abrir_portao_pedestres", {})))

    async def test_palavra_em_comum_nao_basta_para_ser_a_mesma_porta(self) -> None:
        for um, outro in (("Portão social", "Portão da garagem"), ("Porta de rolo", "Porta social"), ("Portão", "Portãozinho"),
                          ("Porta social", "Portão social"), ("Portão 1", "Portão 2"), ("Portão da rua", "Portão")):
            for a, b in ((um, outro), (outro, um)):
                self.assertFalse(await self.abre("sim", "HassTurnOn", {"name": b}, ("HassTurnOn", {"name": a})), (a, b))

    async def test_nome_sem_palavra_propria_tambem_aceita_o_sim(self) -> None:
        botao = ("HassTurnOn", {"name": "Abrir", "domain": ["button"], "device_class": ["gate"]})
        self.assertTrue(await self.abre("sim", *botao, botao))
        self.assertFalse(await self.abre("sim", "HassTurnOn", {"name": "Portão"}, botao))

    async def test_o_sim_vale_so_no_pedido_seguinte(self) -> None:
        self.assertFalse(await self.abre("sim", turnos=2))


class TestFerramentasProprias(Base):
    """08/12, 19:01: "Ape a porta de rolo" abriu a porta. Pelo mapa o mesmo pedido passava sem conferir a frase."""

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.ferr = Ferramentas(self.banco, ListaCompras(self.ha), mapa=casa(self.ha))

    def feitos(self) -> list[tuple[str, str]]:
        return [(d, s) for d, s, _ in self.ha.chamadas if d != "GET"]

    @staticmethod
    def servico(servico: str, eid: str, **dados: Any) -> dict[str, Any]:
        d, n = servico.split(".")
        return {"dominio": d, "servico": n, "entity_id": eid, "dados_json": json.dumps(dados), "confirmado": True}

    def passos(self, *itens: tuple[str, str]) -> dict[str, Any]:
        return {"confirmado": True, "passos": [{"atalho_id": "", **self.servico(*i)} for i in itens]}

    async def pede(self, frases: list[str], ferramenta: str, args: dict[str, Any]) -> tuple[list[tuple[str, str]], Any, Any]:
        """Cada frase é um pedido em que o Claude tenta a mesma ferramenta e depois fala."""
        cer, claude = await self.cerebro([m for i in range(len(frases)) for m in (
            msg([uso(f"t{i}", ferramenta, args)], "tool_use"), msg([texto("É isso mesmo?")]))])
        for f in frases:
            self.assertNotIsInstance(await cer.conversar("c1", f, FERR, ""), PedidoFerramentas)
        return self.feitos(), cer, claude

    async def test_porta_de_rolo_sem_verbo_claro_nao_abre(self) -> None:
        args = self.servico("switch.turn_on", "switch.porta_de_rolo")
        feitos, cer, claude = await self.pede(["Ape a porta de rolo"], "servico_chamar", args)
        self.assertEqual(feitos, [])
        self.assertIn("Não executei: isso abre Porta de rolo", str(claude.pedidos[1]["messages"][-1]["content"]))
        self.assertEqual(cer.diario[0]["ferramentas"], [])  # não conta como feito

    async def test_porta_de_rolo_com_frase_clara_abre(self) -> None:
        args = self.servico("switch.turn_on", "switch.porta_de_rolo")
        feitos, *_ = await self.pede(["abre a porta de rolo"], "servico_chamar", args)
        self.assertEqual(feitos, [("switch", "turn_on")])

    async def test_o_sim_libera_as_duas_portas_do_mesmo_pedido(self) -> None:
        args = self.passos(("switch.turn_on", "switch.porta_de_rolo"), ("switch.turn_on", "switch.portao"))
        feitos, _, claude = await self.pede(["Ape a porta de rolo e o portão", "sim"], "acoes_executar", args)
        aviso = str(claude.pedidos[1]["messages"][-1]["content"])
        self.assertTrue("Porta de rolo" in aviso and "Portão" in aviso, aviso)  # a pergunta fala das duas
        self.assertEqual(feitos, [("switch", "turn_on")] * 2)

    async def test_barrado_nao_executa_nenhum_passo(self) -> None:
        args = self.passos(("switch.turn_on", "switch.telao"), ("switch.turn_on", "switch.porta_de_rolo"))
        self.assertEqual((await self.pede(["Ape a porta de rolo"], "acoes_executar", args))[0], [])

    async def test_botao_do_painel(self) -> None:
        for aid in ("rolo", "tudo"):
            feitos, *_ = await self.pede(["Ape a porta de rolo"], "atalho_executar", {"id": aid, "confirmado": True})
            self.assertEqual(feitos, [], aid)
        feitos, *_ = await self.pede(["abre a porta de rolo"], "atalho_executar", {"id": "rolo", "confirmado": True})
        self.assertEqual(feitos, [("switch", "turn_on")])

    async def test_fechar_a_loja_so_com_a_frase(self) -> None:
        args = self.passos(("script.turn_on", "script.fechar_loja"))
        feitos, _, claude = await self.pede(["apaga o ar da loja"], "acoes_executar", args)
        self.assertEqual(feitos, [])
        self.assertIn('não falou em \\"fechar loja\\"', json.dumps(claude.pedidos[1]["messages"][-1], ensure_ascii=False))
        self.assertEqual((await self.pede(["fecha a loja"], "acoes_executar", args))[0], [("script", "turn_on")])

    async def test_fechar_a_loja_pelo_nome_do_servico(self) -> None:
        args = self.servico("script.fechar_loja", "")
        self.assertEqual((await self.pede(["fecha a porta da loja"], "servico_chamar", args))[0], [])
        self.assertEqual((await self.pede(["fecha a loja"], "servico_chamar", args))[0], [("script", "fechar_loja")])

    async def test_para_depois_tambem_confere_a_frase(self) -> None:
        args = {"segundos": 600, **self.passos(("script.turn_on", "script.fechar_loja"))}
        await self.pede(["apaga o ar da loja em 10 minutos"], "depois_executar", args)
        self.assertEqual(self.ferr._depois, set())
        await self.pede(["fecha a loja em 10 minutos"], "depois_executar", args)
        self.assertEqual(len(self.ferr._depois), 1)
        for t in self.ferr._depois:
            t.cancel()

    async def test_luz_tv_e_fechar_continuam_iguais(self) -> None:
        for frase, servico, eid in (("acende a luz da porta", "light.turn_on", "light.entrada"),
                                    ("Coloca o YouTube no telão", "script.turn_on", "script.abrir_youtube_telao"),
                                    ("fecha o portão", "button.press", "button.fechar_portao"),
                                    ("fecha a porta de rolo", "cover.close_cover", "cover.rolo"),
                                    ("para a porta de rolo", "cover.stop_cover", "cover.rolo")):
            self.ha.chamadas.clear()
            feitos, *_ = await self.pede([frase], "servico_chamar", self.servico(servico, eid))
            self.assertEqual(feitos, [tuple(servico.split("."))], frase)

    async def test_frase_clara_executa_sem_perguntar(self) -> None:
        """22/12: quem comanda na casa pode abrir; frase clara funciona de primeira, mesmo com confirmado=false."""
        for frase, servico, eid in (("abre a porta de rolo", "switch.turn_on", "switch.porta_de_rolo"),
                                    ("Walter, o portão social, abre por favor", "cover.open_cover", "cover.portao_social"),
                                    ("abre o portão", "switch.turn_on", "switch.portao"),
                                    ("sobe a porta de rolo", "cover.open_cover", "cover.rolo"),
                                    ("fecha a porta de rolo", "cover.close_cover", "cover.rolo"),
                                    ("fecha o portão", "button.press", "button.fechar_portao"),
                                    ("fecha a loja", "script.turn_on", "script.fechar_loja"),
                                    ("fecha tudo na loja", "script.turn_on", "script.fechar_loja"),
                                    ("abre a loja", "script.turn_on", "script.abrir_loja")):
            self.ha.chamadas.clear()
            args = {**self.servico(servico, eid), "confirmado": False}
            feitos, *_ = await self.pede([frase], "servico_chamar", args)
            self.assertEqual(feitos, [tuple(servico.split("."))], frase)
        self.ha.chamadas.clear()
        passos = {**self.passos(("switch.turn_on", "switch.portao"), ("cover.close_cover", "cover.portao_social")),
                  "confirmado": False}
        feitos, *_ = await self.pede(["abre o portão, espera 5 segundos e fecha o social"], "acoes_executar", passos)
        self.assertEqual(feitos, [("switch", "turn_on"), ("cover", "close_cover")])
        self.ha.chamadas.clear()
        feitos, *_ = await self.pede(["abre a porta de rolo"], "atalho_executar", {"id": "rolo", "confirmado": False})
        self.assertEqual(feitos, [("switch", "turn_on")])

    async def test_frase_que_nao_e_clara_pergunta_mesmo_confirmado(self) -> None:
        for frase, servico, eid in (("liga a luz", "switch.turn_on", "switch.porta_de_rolo"),
                                    ("abre a porta social", "switch.turn_on", "switch.porta_de_rolo"),
                                    ("fecha a porta de rolo e liga a luz", "cover.open_cover", "cover.rolo"),
                                    ("abre a cortina e acende a luz da porta de rolo", "cover.open_cover", "cover.rolo"),
                                    ("abre o portão social", "switch.turn_on", "switch.portao"),
                                    ("pode fechar, já saí", "cover.close_cover", "cover.rolo"),
                                    ("não fecha a porta de rolo", "cover.close_cover", "cover.rolo"),
                                    ("pode fechar, já saí", "script.turn_on", "script.fechar_loja")):
            self.ha.chamadas.clear()
            args = self.servico(servico, eid)
            feitos, _, claude = await self.pede([frase], "servico_chamar", args)
            self.assertEqual(feitos, [], frase)
            self.assertIn("Não executei", str(claude.pedidos[1]["messages"][-1]["content"]), frase)
        self.assertEqual((await self.pede(["Ape a porta de rolo"], "atalho_executar", {"id": "tudo", "confirmado": True}))[0], [])

    async def test_fechar_sem_objeto_vale_para_o_que_acabou_de_ser_dito(self) -> None:
        args = {"confirmado": False, "passos": self.passos(("switch.turn_on", "switch.portao"),
                                                            ("switch.turn_off", "switch.portao"))["passos"]}
        feitos, *_ = await self.pede(["abre o portão e fecha depois de 20 segundos"], "acoes_executar", args)
        self.assertEqual(feitos, [("switch", "turn_on"), ("switch", "turn_off")])

    async def test_o_sim_executa_o_que_foi_perguntado(self) -> None:
        for servico, eid in (("cover.close_cover", "cover.rolo"), ("script.turn_on", "script.fechar_loja"),
                             ("switch.turn_on", "switch.porta_de_rolo")):
            self.ha.chamadas.clear()
            args = {**self.servico(servico, eid), "confirmado": False}
            feitos, *_ = await self.pede(["Pode, já saí", "Isso. Sim."], "servico_chamar", args)
            self.assertEqual(feitos, [tuple(servico.split("."))], servico)
            self.ha.chamadas.clear()
            feitos, *_ = await self.pede(["Pode, já saí", "obrigado"], "servico_chamar", {**args, "confirmado": True})
            self.assertEqual(feitos, [], servico)

    async def test_o_sim_para_a_pergunta_que_o_walter_fez_sozinho_fecha_a_loja(self) -> None:
        for pergunta, resposta, fechou in (("É para fechar a loja?", "sim", True), ("É para fechar a loja?", "pode fechar", True),
                                           ("É para fechar a loja?", "não", False), ("Quer que eu apague a luz?", "sim", False)):
            self.ha.chamadas.clear()
            cer, _ = await self.cerebro([msg([texto(pergunta)]), msg([uso("t0", "servico_chamar", self.servico(
                "script.turn_on", "script.fechar_loja"))], "tool_use"), msg([texto("Certo?")])])
            await cer.conversar("c1", "já vou embora", FERR, "")
            await cer.conversar("c1", resposta, FERR, "")
            self.assertEqual(self.feitos(), [("script", "turn_on")] if fechou else [], (pergunta, resposta))

    async def test_a_pergunta_da_ferramenta_propria_vale_no_assist(self) -> None:
        # 22/12: a ferramenta própria perguntou do portãozinho, "Isso. Sim." e o script do Assist foi barrado
        for primeiro, abre in (("cover.open_cover", True), ("cover.close_cover", False)):
            cer, _ = await self.cerebro([
                msg([uso("t0", "servico_chamar", self.servico(primeiro, "cover.portao_social"))], "tool_use"),
                msg([texto("É isso mesmo?")]), msg([uso("t1", "script__abrir_portao_social", {})], "tool_use"),
                msg([texto("É para abrir?")])])
            await cer.conversar("c1", "Ape o portão social", FERR, "")
            r = await cer.conversar("c1", "Isso. Sim.", FERR, "")
            self.assertEqual(isinstance(r, PedidoFerramentas), abre, primeiro)
        self.assertEqual(self.feitos(), [])

    async def test_pode_fechar_logo_depois_de_abrir_e_a_mesma_porta(self) -> None:
        """A persona já diz: abriu o portão agora há pouco, então "pode fechar" é o portão. Só fechar, só o mesmo."""
        fecha, outra = ("cover.close_cover", "cover.portao_social"), ("cover.close_cover", "cover.rolo")
        for frase, servico, erro, fechou in (
                ("Pode fechar.", fecha, False, True), ("fecha", fecha, False, True), ("pode fechar, já saí", fecha, False, True),
                ("fecha", fecha, True, False),  # o Home Assistant recusou: não abriu nada
                ("fecha", outra, False, False), ("fecha a cortina", fecha, False, False), ("não fecha", fecha, False, False),
                ("fecha", ("script.turn_on", "script.fechar_loja"), False, False),
                ("fecha", ("cover.open_cover", "cover.portao_social"), False, False)):
            self.ha.chamadas.clear()
            cer, _ = await self.cerebro([
                msg([uso("t0", "script__abrir_portao_social", {})], "tool_use"), msg([texto("Mandei.")]),
                msg([uso("t1", "servico_chamar", {**self.servico(*servico), "confirmado": False})], "tool_use"),
                msg([texto("É isso?")])])
            r = await cer.conversar("c1", "abre o portão social", FERR, "")
            await cer.continuar(r.rodada, [{"id": r.chamadas[0]["id"], "conteudo": "x", "erro": erro}])
            await cer.conversar("c1", frase, FERR, "")
            self.assertEqual(self.feitos(), [tuple(servico[0].split("."))] if fechou else [], (frase, servico, erro))

    async def test_pode_fechar_vale_so_no_pedido_seguinte(self) -> None:
        abre = {**self.servico("cover.open_cover", "cover.portao_social"), "confirmado": False}
        fecha = {**self.servico("cover.close_cover", "cover.portao_social"), "confirmado": True}
        cer, _ = await self.cerebro([msg([uso("t0", "servico_chamar", abre)], "tool_use"), msg([texto("Mandei.")]),
                                     msg([texto("Oi.")]), msg([uso("t1", "servico_chamar", fecha)], "tool_use"),
                                     msg([texto("Qual?")])])
        for frase in ("abre o portão social", "conta uma coisa", "pode fechar"):
            await cer.conversar("c1", frase, FERR, "")
        self.assertEqual(self.feitos(), [("cover", "open_cover")])

    def so_um_portao(self, *apelidos: str) -> None:
        ents = self.ferr.mapa.mapa.entidades
        for e in ("switch.portao", "button.fechar_portao"):
            del ents[e]
        ents["cover.portao_social"].apelidos = list(apelidos)

    async def test_portao_e_claro_quando_so_ha_um(self) -> None:
        casos = [("abre o portão", "cover.open_cover"), ("Walter, você pode fechar o portão?", "cover.close_cover")]
        for um in (False, True):
            if um:
                self.so_um_portao()
            for frase, servico in casos:
                self.ha.chamadas.clear()
                feitos, *_ = await self.pede([frase], "servico_chamar",
                                             {**self.servico(servico, "cover.portao_social"), "confirmado": False})
                self.assertEqual(feitos, [tuple(servico.split("."))] if um else [], (frase, um))
        self.ha.chamadas.clear()
        feitos, *_ = await self.pede(["abre o portão da garagem"], "servico_chamar",
                                     self.servico("cover.open_cover", "cover.portao_social"))
        self.assertEqual(feitos, [])  # ela disse outro nome: pergunta

    async def test_apelido_e_portao_nao_exposto(self) -> None:
        args = self.servico("cover.open_cover", "cover.portao_social")
        self.so_um_portao()
        ents = self.ferr.mapa.mapa.entidades
        ents["switch.fundos"] = Entidade("switch.fundos", "Fundos", "Loja", "", ["portão"], "off", True)
        self.assertEqual((await self.pede(["abre o portão"], "servico_chamar", args))[0], [])  # o apelido faz o segundo
        ents["switch.fundos"].exposta = False
        self.assertEqual((await self.pede(["abre o portão"], "servico_chamar", args))[0], [("cover", "open_cover")])

    async def test_o_sim_do_portao_vale_para_o_unico_portao(self) -> None:
        for um in (False, True):
            if um:
                self.so_um_portao()
            for a, b in ((("script__abrir_portao", {}), ("HassTurnOn", {"name": "Portão social"})),
                         (("HassTurnOn", {"name": "Portão social"}), ("HassTurnOn", {"name": "Portão"}))):
                cer, _ = await self.cerebro([])
                s = _Sessao(comando="Ape o portão", turnos=1)
                self.assertIsNotNone(cer._abrir(s, *a))
                s.comando, s.turnos = "sim", 2
                self.assertEqual(cer._abrir(s, *b) is None, um, (a, b))

    async def test_fechadura_continua_pedindo_confirmacao(self) -> None:
        args = {**self.servico("lock.unlock", "lock.social"), "confirmado": False}
        feitos, _, claude = await self.pede(["destranca a social"], "servico_chamar", args)
        self.assertEqual(feitos, [])
        self.assertIn("Precisa de confirmação", str(claude.pedidos[1]["messages"][-1]["content"]))
        juntos = {**self.passos(("switch.turn_on", "switch.portao"), ("lock.unlock", "lock.social")), "confirmado": False}
        self.assertEqual((await self.pede(["abre o portão e destranca a social"], "acoes_executar", juntos))[0], [])

    async def test_repetido_em_15_s_pergunta_seja_qual_for_a_rota(self) -> None:
        args = {**self.servico("cover.open_cover", "cover.portao_social"), "confirmado": False}
        cer, claude = await self.cerebro([
            msg([uso("t0", "servico_chamar", args)], "tool_use"), msg([texto("Mandei.")]),
            msg([uso("t1", "servico_chamar", args)], "tool_use"), msg([texto("De novo?")]),
            msg([uso("t2", "script__abrir_portao_social", {})], "tool_use"), msg([texto("De novo?")])])
        for i in range(3):
            r = await cer.conversar(f"c{i}", "abre o portão social", FERR, "")
            self.assertNotIsInstance(r, PedidoFerramentas)
        self.assertEqual(self.feitos(), [("cover", "open_cover")])
        self.assertIn("há poucos segundos", str(claude.pedidos[3]["messages"][-1]["content"]))
        self.assertIn("há poucos segundos", str(claude.pedidos[5]["messages"][-1]["content"]))

    async def test_logo_depois_de_outra_resposta_pergunta(self) -> None:
        args = {**self.servico("cover.open_cover", "cover.portao_social"), "confirmado": True}
        cer, claude = await self.cerebro([msg([texto("São dez horas.")]), msg([uso("t0", "servico_chamar", args)], "tool_use"),
                                          msg([texto("É para abrir?")])])
        await cer.conversar("c1", "conta uma coisa", FERR, "", dispositivo={"id": "d1", "nome": "d1"})
        await cer.conversar("c1", "abre o portão social", FERR, "", dispositivo={"id": "d1", "nome": "d1"})
        self.assertEqual(self.feitos(), [])

    async def test_o_que_nao_rodou_nao_conta_como_repetido(self) -> None:
        dois = self.passos(("switch.turn_on", "switch.portao"), ("switch.turn_on", "switch.porta_de_rolo"))
        _, cer, _ = await self.pede(["abre o portão"], "acoes_executar", dois)  # a porta de rolo barrou o pedido inteiro
        self.assertEqual((self.feitos(), cer.abertos), ([], {}))

        async def fora(*_a: Any, **_k: Any) -> Any:
            raise HAErro("fora")
        self.ha.servico = fora  # type: ignore[method-assign]
        _, cer, _ = await self.pede(["abre o portão"], "servico_chamar", self.servico("switch.turn_on", "switch.portao"))
        self.assertEqual(cer.abertos, {})

    async def test_recusado_pelo_ha_no_assist_nao_conta_como_repetido(self) -> None:
        cer, _ = await self.cerebro([msg([uso("t0", "script__abrir_portao", {})], "tool_use"), msg([texto("Não deu.")])])
        r = await cer.conversar("c1", "abre o portão", FERR, "")
        await cer.continuar(r.rodada, [{"id": r.chamadas[0]["id"], "conteudo": "erro", "erro": True}])
        self.assertEqual(cer.abertos, {})

    async def test_fechar_a_loja_nao_ganha_trava_de_pessoa(self) -> None:
        """Pelo Assist, fechar a loja nunca pediu identidade; pelo mapa também não. A fechadura no mesmo pedido pede."""
        self.ferr.voz = Voz(self.banco, None, False, "app", "Walter")
        loja = self.servico("script.turn_on", "script.fechar_loja")
        self.assertTrue((await self.ferr.executar("servico_chamar", loja))[0].startswith("Feito"))
        self.ha.chamadas.clear()
        r, _ = await self.ferr.executar("acoes_executar", self.passos(
            ("script.turn_on", "script.fechar_loja"), ("lock.unlock", "lock.social")))
        self.assertTrue(r.startswith("Nada foi feito"), r)
        self.assertEqual(self.feitos(), [])


class TestRevisao(TestFerramentasProprias):
    """Achados da revisão de 22/12, com a frase que reproduziu cada um. Só os testes daqui (os da mãe já rodam lá)."""

    apelidos_portal: Any = {}

    def ferramentas(self, *nomes: str) -> list[dict[str, Any]]:
        return [{"name": n, "description": "", "input_schema": {"type": "object", "properties": {}}} for n in nomes]

    def entidade(self, eid: str, nome: str, *apelidos: str, area: str = "Loja", classe: str = "") -> None:
        self.ferr.mapa.mapa.entidades[eid] = Entidade(eid, nome, area, "", list(apelidos), "off", True, classe)

    async def turnos(self, *trocas: tuple[str, Any], prompt: str = "", aparelho: str = "") -> bool:
        """(frase, ferramenta pedida ou pergunta do Walter) por turno. True = a última ferramenta foi executada."""
        roteiro: list[Any] = []
        for i, (_, passo) in enumerate(trocas):
            roteiro += [msg([texto(passo)])] if isinstance(passo, str) else [
                msg([uso(f"t{i}", *passo)], "tool_use"), msg([texto("É isso?")])]
        cer, self.claude = await self.cerebro(roteiro)
        cer.casa.apelidos_portal = self.apelidos_portal
        disp = {"id": aparelho, "nome": aparelho} if aparelho else None
        for frase, _ in trocas:
            self.ha.chamadas.clear()
            r = await cer.conversar("c1", frase, FERR, prompt, dispositivo=disp)
        self.cer = cer
        return isinstance(r, PedidoFerramentas) or bool(self.feitos())

    def proprio(self, servico: str, eid: str) -> tuple[str, dict[str, Any]]:
        return "servico_chamar", {**self.servico(servico, eid), "confirmado": True}

    async def test_c1_sim_da_porta_da_loja_nao_fecha_a_loja(self) -> None:
        self.entidade("cover.porta_loja", "Porta da loja")
        porta, loja = self.proprio("cover.close_cover", "cover.porta_loja"), self.proprio("script.turn_on", "script.fechar_loja")
        self.assertFalse(await self.turnos(("Bicha isso", porta), ("sim", loja)))
        self.assertFalse(await self.turnos(("Bicha isso", loja), ("sim", porta)))
        self.assertFalse(await self.turnos(("Bicha isso", porta), ("sim", ("script__fechar_loja", {}))))
        self.assertTrue(await self.turnos(("Bicha isso", porta), ("sim", porta)))

    async def test_c2_nao_antes_do_verbo_nega_em_todas_as_rotas(self) -> None:
        abre, fecha = self.proprio("cover.open_cover", "cover.portao_social"), self.proprio("script.turn_on", "script.fechar_loja")
        for frase in ("não é para abrir o portão social", "não precisa abrir o portão social", "nunca abre o portão social",
                      "não quero que você abra o portão social", "não é para fechar a loja nem abrir o portão social",
                      "abre o portão social não", "não e para abrir o portão social", "abre a cortina, não abre o portão social"):
            for ferramenta in (abre, ("script__abrir_portao_social", {})):
                self.assertFalse(await self.turnos((frase, ferramenta)), (frase, ferramenta[0]))
        for frase in ("não é para fechar a loja", "não pode fechar a loja", "não é para abrir e fechar a loja", "fecha a loja não",
                      "apaga as luzes sem fechar a loja", "fecha a loja. Não."):
            for ferramenta in (fecha, ("script__fechar_loja", {})):
                self.assertFalse(await self.turnos((frase, ferramenta)), (frase, ferramenta[0]))
        for frase in ("não, abre o portão social", "não fecha a loja, abre o portão social", "não fecha a loja e abre o portão social"):
            self.assertTrue(await self.turnos((frase, abre)), frase)
        self.assertTrue(await self.turnos(("não abre o portão, fecha a loja", ("script__fechar_loja", {}))))

    async def test_i1_nao_depois_da_pergunta_nao_fecha_a_loja_no_assist(self) -> None:
        loja = ("script__fechar_loja", {})
        for resposta, fechou in (("não", False), ("obrigado", False), ("a luz", False), ("sim", True), ("pode fechar", True)):
            self.assertEqual(await self.turnos(("já vou embora", "É para fechar a loja?"), (resposta, loja)), fechou, resposta)
        self.assertFalse(await self.turnos(("fecha a loja", "A loja já está fechada."), ("obrigado", loja)))

    async def test_bichar_loja_pergunta_e_o_sim_fecha(self) -> None:
        # 22/12, na loja: "fechar loja" foi transcrito "Bichar Loja."
        for loja in (("script__fechar_loja", {}), self.proprio("script.turn_on", "script.fechar_loja")):
            self.assertFalse(await self.turnos(("Bichar Loja.", loja)))
            self.assertIn("É para fechar loja?", str(self.claude.pedidos[1]["messages"][-1]["content"]))
            self.assertTrue(await self.turnos(("Bichar Loja.", loja), ("sim", loja)))
            self.assertTrue(await self.turnos(("Bichar Loja.", "É para fechar a loja?"), ("sim", loja)))

    async def test_i2_o_verbo_de_novo_com_outro_objeto_nao_e_sim(self) -> None:
        for servico, eid, ruim, bom in (("cover.close_cover", "cover.rolo", "fecha a cortina", "pode fechar"),
                                        ("cover.open_cover", "cover.rolo", "abre a cortina", "pode abrir"),
                                        ("script.turn_on", "script.fechar_loja", "fecha a porta da loja", "é isso, fecha tudo")):
            f = self.proprio(servico, eid)
            self.assertFalse(await self.turnos(("Bicha isso", f), (ruim, f)), ruim)
            self.assertTrue(await self.turnos(("Bicha isso", f), (bom, f)), bom)

    async def test_i3_i4_luz_e_tv_com_porta_no_nome_nao_sao_porta(self) -> None:
        luz = "- names: Luz da porta\n  domain: light\n  areas: Loja\n"
        self.assertTrue(await self.turnos(("acende a luz da porta", ("HassTurnOn", {"name": "Luz da porta"})), prompt=luz))
        self.entidade("switch.luz_porta", "Luz da porta de rolo")
        self.entidade("script.ligar_luz_da_porta", "Ligar luz da porta")
        self.entidade("media_player.tv_porta", "TV da porta")
        self.entidade("switch.tv_portao", "TV do portão")
        for frase, servico, eid in (("acende a luz da porta de rolo", "switch.turn_on", "switch.luz_porta"),
                                    ("apaga a luz da porta de rolo", "switch.turn_off", "switch.luz_porta"),
                                    ("acende a luz da porta", "script.turn_on", "script.ligar_luz_da_porta"),
                                    ("liga a tv da porta", "media_player.turn_on", "media_player.tv_porta"),
                                    ("liga a tv", "switch.turn_on", "switch.tv_portao")):
            self.assertTrue(await self.turnos((frase, ("servico_chamar", {**self.servico(servico, eid), "confirmado": False}))), eid)
        self.assertTrue(await self.turnos(("acende a luz da porta", ("HassTurnOn", {"name": "Luz da porta de rolo"}))))
        self.so_um_portao()  # a tomada da TV não vira um segundo portão
        self.assertTrue(await self.turnos(("abre o portão", self.proprio("cover.open_cover", "cover.portao_social"))))

    async def test_i5_ligar_nunca_abre_porta(self) -> None:
        # 24/12: "liga" pergunta antes, mesmo dizendo a porta ("liga o telão" mal transcrito abriu o portãozinho)
        rolo = ("HassTurnOn", {"name": "Porta de rolo"})
        for frase, abriu in (("liga a luz da frente", False), ("liga a luz da porta de rolo", False), ("desliga a loja", False),
                             ("liga a porta de rolo", False), ("liga a porta", False), ("abre a porta de rolo", True)):
            self.assertEqual(await self.turnos((frase, rolo)), abriu, frase)
        self.assertFalse(await self.turnos(("liga a luz da loja", ("HassTurnOn", {"name": "Porta da loja"}))))

    async def test_i6_resposta_para_a_pergunta_nas_palavras_do_walter(self) -> None:
        for f in (self.proprio("cover.open_cover", "cover.portao_social"), ("script__abrir_portao_social", {})):
            for pergunta, resposta, abriu in (
                    ("Quer que eu abra o portão social?", "sim", True), ("Abro o portão social?", "pode", True),
                    ("Quer que eu feche o portão social?", "sim", False), ("Quer que eu abra a porta de rolo?", "sim", False),
                    ("Quer que eu abra o portão social?", "não", False), ("Abro o social ou o da garagem?", "sim", False),
                    ("Qual: o social ou o da garagem?", "o social", True), ("Qual: o social ou o da garagem?", "o da garagem", False),
                    ("Qual: o social ou o da garagem?", "não, o social não", False), ("O social é bonito.", "o social", False)):
                self.assertEqual(await self.turnos(("abre o portão", pergunta), (resposta, f), aparelho="d1"), abriu,
                                 (pergunta, resposta))
        f = self.proprio("cover.open_cover", "cover.portao_social")
        self.assertFalse(await self.turnos(("fecha o portão", "Qual: o social ou o da garagem?"), ("o social", f)))

    async def test_i7_o_comodo_da_porta_nao_e_outra_porta(self) -> None:
        rolo = self.proprio("cover.open_cover", "cover.rolo")
        self.assertTrue(await self.turnos(("abre a porta da loja", rolo)))
        self.assertFalse(await self.turnos(("abre a porta do banheiro", rolo)))
        self.entidade("cover.porta_loja", "Porta da loja")
        self.assertFalse(await self.turnos(("abre a porta da loja", rolo)))

    def test_i8_verbo_contrario_so_no_trecho_do_script(self) -> None:
        self.assertTrue(script_citado("script__abrir_youtube_telao", "desliga a luz e coloca o YouTube no telão"))
        self.assertFalse(script_citado("script__abrir_youtube_telao", "desliga o YouTube do telão"))
        self.assertFalse(script_citado("script__ligar_loja", "Eu falei pra você desligar o ar-condicionado da loja só"))
        self.assertFalse(script_citado("script__diretoria_ligar_luzes", "diretoria\napaga as luzes", pedido="apaga as luzes"))
        self.assertFalse(script_citado("script__ligar_loja", "loja\ndesliga", pedido="desliga"))

    async def test_i10_nome_do_botao_e_apelido_contam(self) -> None:
        self.entidade("switch.rele_3", "Relé 3")
        self.ferr.mapa.mapa.atalhos["r3"] = Atalho("r3", "Portão dos fundos", "switch", "turn_on",
                                                   {"entity_id": "switch.rele_3"}, "Casa", ["switch.rele_3"])
        botao = ("atalho_executar", {"id": "r3", "confirmado": True})
        self.assertFalse(await self.turnos(("liga aí", botao)))
        self.assertTrue(await self.turnos(("abre o portão dos fundos", botao)))
        self.entidade("switch.rele_4", "Relé 4", "portão da garagem")
        self.assertFalse(await self.turnos(("liga o relé 4", self.proprio("switch.turn_on", "switch.rele_4"))))
        self.assertTrue(await self.turnos(("abre o portão da garagem", self.proprio("switch.turn_on", "switch.rele_4"))))

    async def test_i11_atalho_que_nao_mandou_nada_nao_conta_como_aberto(self) -> None:
        cer, _ = await self.cerebro([])
        s = _Sessao(comando="abre a tomada do portão", turnos=1)
        porta = Aparelho("switch.portao", "Portão", "Loja", "switch", [frozenset(["portao"])])

        async def fora(*_a: Any, **_k: Any) -> Any:
            return {"state": "unavailable"}
        self.ha.estado = fora  # type: ignore[method-assign]
        self.ferr.mapa.ha = self.ha
        cer.rapido = object()
        await cer._agir(s, s.comando, "ligar", [porta])
        self.assertEqual((cer.abertos, s.abriu), ({}, {}))

    async def test_m1_classe_do_home_assistant_diz_que_e_portao(self) -> None:
        self.so_um_portao()
        entidades = self.ferr.mapa.mapa.entidades
        del entidades["cover.portao_social"], entidades["script.abrir_portao_social"]
        self.entidade("cover.entrada", "Entrada", classe="gate")
        self.assertTrue(await self.turnos(("abre o portão", self.proprio("cover.open_cover", "cover.entrada"))))

    async def test_m2_pode_fechar_vale_mesmo_com_outra_abertura_no_meio(self) -> None:
        abre, fecha = (self.proprio(f"cover.{v}_cover", "cover.portao_social") for v in ("open", "close"))
        cer, _ = await self.cerebro([msg([uso("t0", *abre)], "tool_use"), msg([texto("Mandei.")]),
                                     msg([uso("t1", *fecha)], "tool_use"), msg([texto("Fechei.")])])
        await cer.conversar("c1", "abre o portão social", FERR, "")
        cer.abertos.clear()  # outra conversa abriu outra porta depois dos 15 s
        await cer.conversar("c1", "pode fechar", FERR, "")
        self.assertEqual(self.feitos()[-1], ("cover", "close_cover"))

    async def test_m5_palavras_de_enchimento(self) -> None:
        for frase in ("fecha aí a loja", "fecha pra mim a loja", "fecha a minha loja", "fecha a loja aí pra mim"):
            self.assertTrue(script_citado("script__fechar_loja", frase), frase)

    # (achado, casa, turnos anteriores, frase, alvo, roda?). Casa: "um" = só o Portão social, "dois" = com o da garagem.
    # Turno anterior: (frase, o que o Walter respondeu) ou (frase, alvo pedido por ferramenta)
    FRASES: Any = (
        ("N1", "um", [("Bicha isso", "loja")], "pode fechar, já estou indo embora", "loja", True),
        ("N1", "um", [("Bicha isso", "loja")], "pode fechar sim, estou saindo", "loja", True),
        ("N1", "um", [("Bicha isso", "loja")], "o pessoal já saiu, pode fechar", "loja", True),
        ("N1", "um", [("Bicha isso", "social")], "pode abrir, cheguei", "social", True),
        ("N1", "um", [("Bicha isso", "loja")], "fecha a cortina", "loja", False),
        ("N1", "um", [("Bicha isso", "loja")], "a cortina, pode fechar", "loja", False),
        ("N1", "um", [("Bicha isso", "loja")], "fecha pra mim a cortina", "loja", False),
        ("N2", "dois", [("abre o portão", "Qual portão?")], "o social", "social", True),
        ("N2", "dois", [("abre o portão", "Tenho dois: social e garagem. Qual você quer?")], "o social", "social", True),
        ("N2", "dois", [("abre o portão", "Qual portão?")], "o da garagem", "social", False),
        ("N2", "dois", [("abre o portão", "Qual portão?")], "sim", "social", False),
        ("N2", "dois", [("fecha o portão", "Qual portão?")], "o social", "social", False),
        ("N2", "dois", [("abre a cortina", "Qual cortina?")], "a social", "social", False),
        ("N2", "dois", [("fecha a porta", "Qual porta?")], "a da loja", "loja", False),
        ("N2", "dois", [("O portão social", "Quer que eu abra?")], "sim", "social", True),
        ("N2", "dois", [("O portão social", "Quer que eu feche?")], "sim", "social", False),
        ("N2", "dois", [("O portão da garagem", "Quer que eu abra?")], "sim", "social", False),
        ("N2", "dois", [("fecha o portão social", "Quer que eu abra?")], "sim", "social", False),
        ("N3", "um", [], "abre o portão, cheguei", "social", True),
        ("N3", "um", [], "abre o portão que eu cheguei", "social", True),
        ("N3", "um", [], "abre o portão para o entregador", "social", True),
        ("N3", "um", [], "abre o portão rapidinho", "social", True),
        ("N3", "um", [], "consegue abrir o portão?", "social", True),
        ("N3", "um", [], "abre o portão da garagem", "social", False),
        ("N3", "um", [], "abre o portão azul", "social", False),
        ("N3", "dois", [], "abre o portão, cheguei", "social", False),
        ("N3", "um", [("abre o portão", "social")], "pode fechar, já entrei", "social-", True),
        ("N3", "um", [("abre o portão", "social")], "já entrei, fecha o portão", "social-", True),
        ("N3", "um", [("abre o portão", "social")], "o carro já entrou, pode fechar", "social-", True),
        ("N3", "um", [("abre o portão", "social")], "fecha a cortina", "social-", False),
        ("N3", "um", [("abre o portão", "social")], "a cortina, pode fechar", "social-", False),
        ("N3", "um", [("abre o portão", "social")], "fecha, a cortina", "social-", False),
        ("N3", "um", [], "abre a porta, a do banheiro", "rolo", False),
        ("N3", "dois", [], "abre o portão, o social", "social", True),
        ("N4", "um", [], "abre a porta de rolo e a luz", "rolo", True),
        ("N4", "um", [], "abre a porta de rolo, a luz está apagada", "rolo", True),
        ("N4", "um", [], "a luz apagou, abre a porta de rolo", "rolo", True),
        ("N4", "um", [], "abre a luz da porta de rolo", "rolo", False),
        ("N4", "um", [], "abre a cortina, a porta de rolo está quebrada", "rolo", False),
        ("N5", "um", [], "não tem ninguém pode fechar a loja", "loja", True),
        ("N5", "um", [], "não vou voltar hoje pode fechar a loja", "loja", True),
        ("N5", "um", [], "não precisa perguntar fecha a loja", "loja", True),
        ("N5", "um", [], "não sei se pode fechar a loja", "loja", False),
        ("N5", "um", [], "não acho que você pode fechar a loja", "loja", False),
        ("N5", "um", [], "não sei quem pode fechar a loja", "loja", False),
        ("N5", "um", [], "não precisa deixar fechada a loja", "loja", False),
        ("N5", "um", [], "não tem ninguém pode fechar a loja não", "loja", False),
        ("N5", "um", [], "ninguém pode fechar a loja", "loja", False),
        ("N5", "um", [], "ninguém pode abrir o portão", "social", False),
        ("N5", "um", [], "não pode fechar a loja", "loja", False),
        ("N5", "um", [], "não precisa fechar a loja", "loja", False),
        ("N6", "um", [("oi", "Quer que eu avise quando fechar a loja?")], "sim", "loja", False),
        ("N6", "um", [("oi", "Quer saber que horas fecha a loja?")], "sim", "loja", False),
        ("N6", "um", [("oi", "Quer que eu feche a loja quando você sair?")], "sim", "loja", False),
        ("N6", "um", [("oi", "Você quer fechar a loja mais tarde?")], "sim", "loja", False),
        ("N6", "um", [("oi", "Quer que eu feche a loja?")], "sim", "loja", True),
        *(("R1", "um", [("Bicha isso", q)], f, a, roda) for q in ("loja", "É para fechar a loja?") for a in ("loja", "lojaA")
          for f, roda in (("pode fechar, só a porta de rolo", False), ("pode fechar, mas só a porta", False),
                          ("pode fechar, só a cortina", False), ("pode fechar, apenas a porta mesmo", False),
                          ("pode fechar, só a loja", True), ("pode fechar, só um minuto", True),
                          ("pode fechar somente a loja", True))),
        ("R1", "um", [("oi", "Quer que eu abra o portão social?")], "pode abrir, só a cortina", "social", False),
        ("R1", "um", [("oi", "Quer que eu abra o portão social?")], "pode abrir, só o portão social", "social", True),
        *(("R2", "um", [(p, "Quer que eu feche?")], "sim", a, roda) for a in ("loja", "lojaA") for p, roda in (
            ("a loja está com a janela aberta", False), ("fecha a loja", True), ("dá pra fechar a loja?", True))),
        *(("R3", "um", [], f, "loja", False) for f in ("nem o gerente pode fechar a loja", "nunca mais pode fechar a loja",
                                                       "não, nem o gerente pode fechar a loja")),
        *(("R4", "um", [], f, "roloA", False) for f in (
            "abre a porta do banheiro", "abre a cortina", "abre a janela, estou na porta de rolo", "abre o portão")),
        *(("R4", "um", [], f, a, False) for a in ("socialA", "socialN") for f in (
            "abre o portão azul", "abre o portão da garagem", "abre a cortina")),
        *(("R4", "um", [], f, "roloA", True) for f in (
            "abre a porta", "abre a porta da loja", "abre a porta aí", "sobe a porta de rolo", "libera a porta de rolo",
            "abre pra mim a porta", "abre", "abre a porta e a luz", "abre a porta toda", "abre a porta inteira",
            "abre a porta até a metade", "abre a porta bem rápido", "abre a porta hoje mais cedo")),
        *(("R4", "um", [], f, a, True) for a in ("socialA", "socialN") for f in ("abre o portão", "abre o portão social")),
        ("R4", "dois", [], "abre o portão da garagem", "socialA", False),
        *(("R4", c, [], f, a, True) for c in ("apelido", "portal") for a in ("roloA", "rolo") for f in (
            "abre o portão grande", "abre a vitrine", "abre a porta")),
        ("R4", "um", [], "abre o portão", "entradaN", True),
        ("R4", "um", [], "abre a porta", "trancaN", True),
        ("R4", "um", [], "abre a cortina", "trancaN", False),
        ("R4", "um", [], "abre as portas da loja", "areaN", True),
        ("R4", "um", [], "abre a cortina", "areaN", False),
    )

    async def test_frases_do_dia_a_dia(self) -> None:
        alvos = {"loja": self.proprio("script.turn_on", "script.fechar_loja"),
                 "rolo": self.proprio("cover.open_cover", "cover.rolo"),
                 "social": self.proprio("cover.open_cover", "cover.portao_social"),
                 "social-": self.proprio("cover.close_cover", "cover.portao_social"),
                 # A: pelo Assist, com o script ou o nome; N: pelo nome
                 "lojaA": ("script__fechar_loja", {}), "roloA": ("HassTurnOn", {"name": "Porta de rolo"}),
                 "socialA": ("script__abrir_portao_social", {}), "socialN": ("HassTurnOn", {"name": "Portão social"}),
                 "entradaN": ("HassTurnOn", {"name": "Entrada"}), "areaN": ("HassTurnOn", {"area": "Loja", "domain": ["cover"]}),
                 "trancaN": ("HassTurnOn", {"name": "Fundos", "domain": ["lock"]})}
        for achado, casa_, antes, frase, alvo, roda in self.FRASES:
            with self.subTest(achado, casa=casa_, antes=antes, frase=frase):
                self.ferr.mapa = casa(self.ha)
                self.ferr.acoes = Acoes(self.ferr.mapa)
                self.apelidos_portal = {"cover.rolo": ["Portão grande", "Vitrine"]} if casa_ == "portal" else {}
                if casa_ == "dois":
                    self.entidade("cover.portao_garagem", "Portão da garagem")
                else:
                    self.so_um_portao()
                if casa_ == "apelido":
                    self.ferr.mapa.mapa.entidades["cover.rolo"].apelidos = ["Portão grande", "Vitrine"]
                if alvo == "entradaN":  # o único portão da casa só é portão pela classe
                    for e in ("cover.portao_social", "script.abrir_portao_social"):
                        del self.ferr.mapa.mapa.entidades[e]
                    self.entidade("cover.entrada", "Entrada", classe="gate")
                if alvo == "trancaN":
                    self.entidade("lock.fundos", "Fundos")
                self.assertEqual(await self.turnos(*((f, alvos.get(r, r)) for f, r in antes), (frase, alvos[alvo])), roda)

    async def test_n7_o_aviso_diz_o_nome_da_porta(self) -> None:
        self.entidade("switch.rele_3", "Relé 3")
        self.ferr.mapa.mapa.atalhos["r3"] = Atalho("r3", "Abrir portão", "switch", "turn_on",
                                                   {"entity_id": "switch.rele_3"}, "Casa", ["switch.rele_3"])
        self.assertFalse(await self.turnos(("Bicha isso", ("atalho_executar", {"id": "r3", "confirmado": True}))))
        aviso = str(self.claude.pedidos[1]["messages"][-1]["content"])
        self.assertIn("isso abre Abrir portão", aviso)
        self.assertNotIn("Relé 3", aviso)


for _nome in [n for n in dir(TestFerramentasProprias) if n.startswith("test_")]:
    setattr(TestRevisao, _nome, None)  # herda só os ajudantes


if __name__ == "__main__":
    unittest.main()
