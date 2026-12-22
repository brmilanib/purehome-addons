"""Testes da 1.4.0: pedido composto (acoes_executar), aparelho atrás de tomada e gravação como cena (cena_gravar).

Cenário de aceite (nomes inventados): "liga o painel, põe no YouTube o show ao vivo em volume médio e deixa só os
LEDs" e, depois, "cria a cena show" (cena só com comando claro, nunca oferecida). A TV fica indisponível até a tomada ligar e só volta depois
de recarregar a integração, como a androidtv faz de verdade.

Rodar (na pasta purehome_agent):  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import asyncio
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter import acoes  # noqa: E402
from agent.walter.cerebro import SEM_ID, Resposta  # noqa: E402
from agent.walter.config import carregar  # noqa: E402
from agent.walter.conhecer import Quem  # noqa: E402
from agent.walter.ferramentas import DEFINICOES, Ferramentas  # noqa: E402
from agent.walter.ha import ListaCompras  # noqa: E402
from agent.walter.mapa import MapaCasa  # noqa: E402
from agent.walter.persona import montar_sistema  # noqa: E402
from agent.walter.servidor import criar_app  # noqa: E402
from test_mapa import ESTADOS, REGISTRO, WSFalso  # noqa: E402
from test_walter import LUZ, Base, HAFalso, msg, texto, uso  # noqa: E402

TV = "media_player.tv_escritorio"
TOMADA = "switch.tomada_tela_1"
VIDEO = "am start -a android.intent.action.VIEW -d https://www.youtube.com/watch?v=abc123XYZ"

REGISTRO_X = REGISTRO + [
    {"entity_id": "light.teto_escritorio", "area_id": "escritorio", "original_name": "Luz do teto"},
    {"entity_id": "light.fita_led_escritorio", "area_id": "escritorio", "original_name": "Fita LED"},
    {"entity_id": "input_number.volume_painel", "area_id": "escritorio", "original_name": "Volume do painel"},
]
ESTADOS_X = [dict(e) for e in ESTADOS] + [
    {"entity_id": "light.teto_escritorio", "state": "on", "attributes": {"friendly_name": "Luz do teto"}},
    {"entity_id": "light.fita_led_escritorio", "state": "off", "attributes": {"friendly_name": "Fita LED"}},
    {"entity_id": "input_number.volume_painel", "state": "20",
     "attributes": {"friendly_name": "Volume do painel", "min": 0, "max": 100, "step": 1}},
]

PASSOS = [
    {"atalho_id": "", "dominio": "switch", "servico": "turn_on", "entity_id": TOMADA, "dados_json": "{}"},
    {"atalho_id": "", "dominio": "androidtv", "servico": "adb_command", "entity_id": TV,
     "dados_json": json.dumps({"command": VIDEO})},
    {"atalho_id": "", "dominio": "input_number", "servico": "set_value", "entity_id": "input_number.volume_painel",
     "dados_json": '{"value": 50}'},
    {"atalho_id": "", "dominio": "light", "servico": "turn_off", "entity_id": "light.teto_escritorio",
     "dados_json": "{}"},
    {"atalho_id": "", "dominio": "light", "servico": "turn_on", "entity_id": "light.fita_led_escritorio",
     "dados_json": "{}"},
]


class HACasa(HAFalso):
    """A TV está indisponível com a tomada desligada; depois de ligar, só volta após `recargas` reload_config_entry."""

    def __init__(self, recargas: int = 2, tv_disponivel: bool = False) -> None:
        super().__init__(copy.deepcopy(ESTADOS_X))
        self.recargas_para_voltar = recargas
        self.recargas = 0
        self.tomada_ligada = tv_disponivel
        self.scripts: dict[str, dict[str, Any]] = {}
        self.foco = "com.amazon.tv.launcher/.ui.HomeActivity"
        self.responde_foco = True
        self.frio = not tv_disponivel   # ligou agora: o YouTube abre pedindo o perfil
        self.tela = "launcher"
        self.midia: int | None = None    # 3 = tocando, 2 = pausado
        self.comeca_pausado = False
        self.esconde_texto = False
        self.aviso_controle = False    # Fire TV sem controle pareado: aviso que sai com OK
        self.teclas: list[str] = []
        self.titulo = "Vídeo de teste"   # título do vídeo na sessão de mídia
        self.ignora_link = False         # o YouTube segue no vídeo antigo e não abre o link novo
        self._tv()["state"] = "idle" if tv_disponivel else "unavailable"

    def _tv(self) -> dict[str, Any]:
        return next(e for e in self.entidades if e["entity_id"] == TV)

    async def servico(self, dominio: str, servico: str, dados: dict[str, Any], resposta: bool = False) -> Any:
        if (dominio, servico) == ("switch", "turn_on") and dados.get("entity_id") == TOMADA:
            self.tomada_ligada = True
        if (dominio, servico) == ("homeassistant", "reload_config_entry") and self.tomada_ligada:
            self.recargas += 1
            if self.recargas >= self.recargas_para_voltar:
                self._tv()["state"] = "idle"
        if dominio == "androidtv" and self._tv()["state"] == "unavailable":
            raise AssertionError("adb com a TV indisponível")
        if dominio == "androidtv":
            self._tv_responde(str(dados.get("command", "")))
        return await super().servico(dominio, servico, dados, resposta)

    def _tv_responde(self, cmd: str) -> None:
        """Como uma Fire TV: link sem app = "Abrir com"; YouTube a frio = "Quem está assistindo?" (OK escolhe o
        perfil, mas o vídeo do link se perde); dumpsys/uiautomator respondem em adb_response."""
        at = self._tv().setdefault("attributes", {})
        if getattr(self, "descanso", False):  # descanso de tela na frente: WAKEUP tira; o link abre atrás e não aparece
            if cmd == "input keyevent KEYCODE_WAKEUP":
                self.descanso = "saindo"  # o descanso ainda aparece na primeira olhada depois de acordar
            elif cmd.startswith("dumpsys window") and self.descanso == "saindo":
                at["adb_response"] = f"  mCurrentFocus=Window{{1a2b u0 {self.foco}}}"
                self.descanso, self.foco = False, "com.amazon.tv.launcher/.ui.HomeActivity"
                return
            elif cmd.startswith("am start"):
                return
        ok = cmd in ("input keyevent KEYCODE_DPAD_CENTER", "CENTER")
        play = cmd in ("input keyevent KEYCODE_MEDIA_PLAY_PAUSE", "PLAY_PAUSE", "input keyevent KEYCODE_MEDIA_PLAY")
        self.teclas += ["ok"] if ok else ["play"] if play else []
        if cmd.startswith("am start") and self.aviso_controle:
            self.tela, self.foco = "aviso", "com.amazon.tv.oobe/.RemoteDetectionActivity"
        elif ok and self.tela == "aviso":
            self.tela, self.foco, self.aviso_controle = "launcher", "com.amazon.tv.launcher/.ui.HomeActivity", False
        elif cmd.startswith("am start"):
            if not cmd.split()[-1].startswith("com.exemplo.youtube"):
                self.tela, self.foco = "launcher", "android/com.android.internal.app.ResolverActivity"
            elif self.frio:
                self.tela, self.foco = "perfil", "com.exemplo.youtube.tv/dev.cobalt.app.MainActivity"
            elif not self.ignora_link and "search_query" not in cmd:  # a busca não troca o vídeo nem dá play
                self.tela, self.foco = "video", "com.exemplo.youtube.tv/dev.cobalt.app.MainActivity"
                self.midia = 2 if self.comeca_pausado else 3
                self.titulo = "Vídeo de teste"
        elif ok and self.tela == "perfil":
            self.tela, self.frio = "inicio", False
        elif (ok or play) and self.midia == 2:
            self.midia = 3
        if not self.responde_foco:
            return
        if cmd == "input keyevent KEYCODE_WAKEUP":
            self.dormindo = 0
        if cmd.startswith("dumpsys window") and getattr(self, "dormindo", 0):
            self.dormindo -= 1  # acordando: sem janela em foco por um tempo
            at["adb_response"] = "  mCurrentFocus=null"
        elif cmd.startswith("dumpsys window"):
            at["adb_response"] = f"  mCurrentFocus=Window{{1a2b u0 {self.foco}}}"
        elif cmd.startswith("dumpsys media_session"):
            at["adb_response"] = (
                "    package=com.exemplo.youtube.tv\n"
                f"      state=PlaybackState {{state={self.midia or 0}, position=1000, speed=1.0}}\n"
                "      metadata: size=3, description=" + (f"{self.titulo}, Canal, null" if self.midia else "null") + "\n")
        elif cmd.startswith("uiautomator") and self.esconde_texto:
            at["adb_response"] = "UI hierchary dumped to: /dev/tty"
        elif cmd.startswith("uiautomator"):
            texto = {"perfil": "Quem está assistindo?", "inicio": "Início",
                     "aviso": "Não foi possível detectar o seu controle remoto"}.get(self.tela, "")
            at["adb_response"] = f'<node text="{texto}" /><node text="Assistir como visitante" />' if \
                self.tela == "perfil" else f'<node text="{texto}" />'

    async def salvar_script(self, object_id: str, config: dict[str, Any]) -> Any:
        self.scripts[object_id] = config
        self.entidades.append({"entity_id": f"script.{object_id}", "state": "off",
                               "attributes": {"friendly_name": config["alias"]}})
        return {"result": "ok"}


class WSCasa(WSFalso):
    def __init__(self) -> None:
        super().__init__()
        self.dados: list[tuple[str, dict[str, Any]]] = []

    async def call(self, tipo: str, **dados: Any) -> Any:
        self.dados.append((tipo, dados))
        if tipo == "config/entity_registry/list":
            return REGISTRO_X
        if tipo == "config/label_registry/list":
            return [{"label_id": "outro", "name": "Outro"}]
        if tipo == "config/label_registry/create":
            return {"label_id": "walter", "name": dados["name"]}
        if tipo in ("config/entity_registry/update", "homeassistant/expose_entity"):
            return {}
        return await super().call(tipo, **dados)


def _rapido(teste: unittest.TestCase) -> None:
    nomes = ("ESPERA_LIGAR_S", "ESPERA_RECARGA_S", "CONSULTA_S", "CONFERIR_APP_S", "ESPERA_PERFIL_S", "ESPERA_ACORDAR_S")
    antigos = {n: getattr(acoes, n) for n in nomes}
    for n, v in zip(nomes, (0.03, 0.03, 0.01, 0.0, 0.0, 0.0)):
        setattr(acoes, n, v)

    def voltar() -> None:
        for n, v in antigos.items():
            setattr(acoes, n, v)
    teste.addCleanup(voltar)


class TestAcoes(Base):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        _rapido(self)
        self.montar()

    def montar(self, ha: HACasa | None = None, cenas_pela_voz: bool = False) -> None:
        self.ha = ha or HACasa()
        self.ws = WSCasa()
        self.mapa = MapaCasa(self.ha, lambda: self.ws)
        self.ferr = Ferramentas(self.banco, ListaCompras(self.ha), mapa=self.mapa, cenas_pela_voz=cenas_pela_voz)

    async def esperar_fundo(self) -> None:
        for _ in range(200):
            if not self.ferr.acoes._tarefas:
                return
            await asyncio.sleep(0.01)
        self.fail("a sequência em segundo plano não terminou")

    def servicos(self) -> list[tuple[str, str]]:
        return [(d, s) for d, s, _ in self.ha.chamadas if d != "GET"]

    async def test_definicoes(self) -> None:
        nomes = {d["name"] for d in DEFINICOES}
        self.assertTrue({"acoes_executar", "cena_gravar"} <= nomes)

    async def test_depois_executar_faz_so_depois_do_tempo(self) -> None:
        """1.16.7: "apaga a luz em 1 segundo" fica marcado e só chega ao Home Assistant depois."""
        passo = {"atalho_id": "", "dominio": "light", "servico": "turn_off", "entity_id": "light.teto_escritorio",
                 "dados_json": "{}"}
        r, erro = await self.ferr.executar("depois_executar", {"segundos": 1, "passos": [passo]}, Quem())
        self.assertFalse(erro)
        self.assertTrue(r.startswith("Marcado"), r)
        self.assertEqual(self.servicos(), [])
        await asyncio.gather(*self.ferr._depois)
        self.assertEqual(self.servicos(), [("light", "turn_off")])

    async def marcar(self, conversa: str, dispositivo: dict[str, str] | None, segundos: int = 600) -> Any:
        """Pede para fechar o portão e apagar a luz daqui a pouco e devolve o cérebro, para depois dizer "para"."""
        passo = {"atalho_id": "", "dados_json": "{}"}
        cer, _ = await self.cerebro([msg([uso("t1", "depois_executar", {"segundos": segundos, "passos": [
            {**passo, "dominio": "cover", "servico": "close_cover", "entity_id": "cover.portao_garagem"},
            {**passo, "dominio": "light", "servico": "turn_off", "entity_id": "light.teto_escritorio"}]})], "tool_use"),
            msg([texto("Marcado.")])])
        await cer.conversar(conversa, "daqui a pouco fecha o portão e apaga a luz", [], dispositivo=dispositivo)
        self.assertEqual(len(self.ferr._depois), 1)
        self.addCleanup(lambda: [t.cancel() for t in self.ferr._depois])
        return cer

    async def test_para_cancela_o_que_este_aparelho_marcou_e_diz_o_que(self) -> None:
        # 22/12: o portão marcado para fechar continuava marcado depois do "para"; cancelado, pode ter ficado aberto
        cer = await self.marcar("c1", {"id": "d1", "nome": "Tablet"})
        r = await cer.conversar("c2", "Para!", [], dispositivo={"id": "d1", "nome": "Tablet"})  # outra conversa
        self.assertEqual(r, Resposta("Tá. Cancelei o que estava marcado: Portão, Luz do teto.", False))
        self.assertEqual(cer.diario[-1]["resposta"], r.texto)
        await asyncio.gather(*self.ferr._depois, return_exceptions=True)
        self.assertEqual((self.ferr._depois, self.servicos()), (set(), []))
        r = await cer.conversar("c2", "para", [], dispositivo={"id": "d1", "nome": "Tablet"})  # não sobrou nada
        self.assertEqual(r, Resposta("Tá.", False))

    async def test_para_sem_aparelho_vale_pela_conversa(self) -> None:
        cer = await self.marcar("c1", None)
        self.assertEqual((await cer.conversar("c2", "para", [])).texto, "Tá.")
        self.assertIn("Portão", (await cer.conversar("c1", "para", [])).texto)

    async def test_para_de_outro_aparelho_nao_cancela(self) -> None:
        cer = await self.marcar("c1", {"id": "d1", "nome": "Tablet"})
        for outro in ({"id": "d2", "nome": "Tablet"}, None):  # dois aparelhos podem ter o mesmo nome
            self.assertEqual(await cer.conversar("c9", "para", [], dispositivo=outro), Resposta("Tá.", False))
        self.assertFalse([t for t in self.ferr._depois if t.cancelling()])

    async def test_pedir_silencio_nao_cancela_o_marcado(self) -> None:
        # 22/12: "cala a boca" só quer silêncio; cancelar deixaria o portão aberto sem ninguém ter pedido
        d1 = {"id": "d1", "nome": "Tablet"}
        cer = await self.marcar("c1", d1)
        for frase in ("Silêncio", "Cala a boca", "fica quieto", "quieto, Walter", "Para de falar", "Para de falar, silêncio"):
            self.assertEqual(await cer.conversar("c1", frase, [], dispositivo=d1), Resposta("Tá.", False), frase)
        self.assertFalse([t for t in self.ferr._depois if t.cancelling()])
        self.assertIn("Cancelei", (await cer.conversar("c1", "Para, cala a boca!", [], dispositivo=d1)).texto)
        for frase in ("para", "Pare", "chega", "para com isso", "para tudo", "stop"):
            cer = await self.marcar("c1", d1)
            self.assertIn("Cancelei", (await cer.conversar("c1", frase, [], dispositivo=d1)).texto, frase)
            await asyncio.gather(*self.ferr._depois, return_exceptions=True)

    async def test_para_sem_aparelho_nem_conversa_nao_cancela_nada(self) -> None:
        # 22/12: sem os dois, o servidor chama todo mundo de "sem-id": um cancelaria o que o outro marcou
        for conversa in (SEM_ID, ""):
            cer = await self.marcar(conversa, None)
            async with TestClient(TestServer(criar_app(cer, "segredo"))) as c:
                r = await (await c.post("/v1/conversa", json={"texto": "para"},
                                        headers={"Authorization": "Bearer segredo"})).json()
            self.assertEqual(r["texto"], "Tá.")
            self.assertEqual((await cer.conversar(conversa, "para", [])).texto, "Tá.")
            for t in self.ferr._depois:
                t.cancel()
            await asyncio.gather(*self.ferr._depois, return_exceptions=True)

    async def test_nao_para_nao_cancela_o_marcado(self) -> None:
        # 22/12: "não para" é o contrário de "para"; "não, para" é parar. Os dois continuam calando a fala
        d1 = {"id": "d1", "nome": "Tablet"}
        cer = await self.marcar("c1", d1)
        for frase in ("não para", "Não pare.", "não pode parar", "não chega", "Walter, não para"):
            self.assertEqual(await cer.conversar("c1", frase, [], dispositivo=d1), Resposta("Tá.", False), frase)
        self.assertFalse([t for t in self.ferr._depois if t.cancelling()])
        self.assertIn("Cancelei", (await cer.conversar("c1", "Não, para.", [], dispositivo=d1)).texto)

    async def test_para_sem_nome_do_aparelho_nao_fala_o_nome_do_servico(self) -> None:
        cer = await self.marcar("c1", {"id": "d1"})
        passo = {"atalho_id": "", "dominio": "light", "servico": "turn_off", "entity_id": "", "dados_json": "{}"}
        await self.ferr.executar("depois_executar", {"segundos": 600, "passos": [passo]}, Quem(origem="d1"))
        r = await cer.conversar("c1", "para", [], dispositivo={"id": "d1"})
        self.assertEqual(r.texto, "Tá. Cancelei o que estava marcado: Portão, Luz do teto, uma ação sem nome.")

    async def test_para_nao_interrompe_o_que_ja_comecou(self) -> None:
        cer = await self.marcar("c1", {"id": "d1", "nome": "Tablet"}, segundos=1)
        comecou, segue = asyncio.Event(), asyncio.Event()

        async def executar(_ex: Any) -> None:
            comecou.set()
            await segue.wait()
        self.ferr.acoes.executar = executar
        await asyncio.wait_for(comecou.wait(), 5)
        r = await cer.conversar("c1", "para", [], dispositivo={"id": "d1", "nome": "Tablet"})
        # 22/12: só "Tá." parecia que tinha parado, e o portão fechava
        self.assertEqual(r, Resposta("Tá. Já tinha começado e não parei: Portão, Luz do teto.", False))
        segue.set()
        self.assertEqual(await asyncio.gather(*self.ferr._depois), [None])

    async def test_depois_executar_nao_abre_portao_nem_porta_mas_fecha(self) -> None:
        def passo(dominio: str, servico: str, entidade: str) -> dict[str, str]:
            return {"atalho_id": "", "dominio": dominio, "servico": servico, "entity_id": entidade, "dados_json": "{}"}
        for p in (passo("cover", "open_cover", "cover.portao_garagem"), passo("lock", "unlock", "lock.porta_entrada"),
                  passo("cover", "toggle", "cover.portao_garagem")):
            r, _ = await self.ferr.executar("depois_executar", {"segundos": 1, "passos": [p]}, Quem())
            self.assertTrue(r.startswith("Nada foi marcado"), r)
        self.assertEqual(self.ferr._depois, set())
        r, _ = await self.ferr.executar("depois_executar", {
            "segundos": 1, "passos": [passo("cover", "close_cover", "cover.portao_garagem")]}, Quem())
        self.assertTrue(r.startswith("Marcado"), r)
        await asyncio.gather(*self.ferr._depois)
        self.assertEqual(self.servicos(), [("cover", "close_cover")])
        r, _ = await self.ferr.executar("depois_executar", {"segundos": 9999, "passos": []}, Quem())
        self.assertTrue(r.startswith("Nada foi marcado"), r)

    async def test_mapa_sabe_leds_volume_e_comodo(self) -> None:
        await self.mapa.atualizar()
        achados = self.mapa.buscar("deixa só os leds do escritório")["entidades"]
        ids = {e["entity_id"]: e for e in achados}
        self.assertTrue(ids["light.fita_led_escritorio"]["led"])
        self.assertNotIn("led", ids["light.teto_escritorio"])
        self.assertEqual(ids["input_number.volume_painel"]["max"], 100)
        self.assertIn(TV, ids)  # o cômodo todo vem junto

    async def test_cenario_de_aceite_em_segundo_plano(self) -> None:
        quem = Quem()
        r, erro = await self.ferr.executar("acoes_executar", {"passos": PASSOS, "confirmado": False}, quem)
        self.assertFalse(erro, r)
        self.assertIn("Começou (5 passos)", r)
        await self.esperar_fundo()
        ex = quem.ultima_sequencia
        self.assertEqual((ex.feitos, ex.erro, ex.terminou), (5, "", True))
        self.assertEqual([s for s in self.servicos() if s[0] != "androidtv"], [
            ("switch", "turn_on"), ("homeassistant", "reload_config_entry"), ("homeassistant", "reload_config_entry"),
            ("input_number", "set_value"), ("light", "turn_off"), ("light", "turn_on")])
        self.assertIn(TV, ex.precisou_ligar)
        # a frio: abre, vê o seletor de perfil, aperta OK, abre o vídeo de novo e confere que está tocando
        self.assertEqual((ex.confirmados, ex.falhas), (["tocando no YouTube: Vídeo de teste"], []))
        adb = [c[2]["command"] for c in self.ha.chamadas if c[0] == "androidtv"]
        aberturas = [i for i, c in enumerate(adb) if c == VIDEO + " com.exemplo.youtube.tv"]
        self.assertEqual(len(aberturas), 2, adb)
        self.assertIn("input keyevent KEYCODE_DPAD_CENTER", adb[aberturas[0]:aberturas[1]])
        self.assertIn("uiautomator dump /dev/tty", adb[aberturas[0]:aberturas[1]])

    async def test_aparelho_que_nao_volta_para_a_sequencia(self) -> None:
        self.montar(HACasa(recargas=99))
        quem = Quem()
        await self.ferr.executar("acoes_executar", {"passos": PASSOS, "confirmado": False}, quem)
        await self.esperar_fundo()
        ex = quem.ultima_sequencia
        self.assertEqual(ex.feitos, 1)
        self.assertIn("não ligou", ex.erro)
        self.assertEqual(self.servicos().count(("homeassistant", "reload_config_entry")), acoes.RECARGAS)
        self.assertNotIn(("androidtv", "adb_command"), self.servicos())

    async def test_tudo_disponivel_executa_na_hora(self) -> None:
        self.montar(HACasa(tv_disponivel=True))
        quem = Quem()
        r, erro = await self.ferr.executar("acoes_executar", {"passos": PASSOS, "confirmado": False}, quem)
        self.assertTrue(r.startswith("Começou (5 passos)"), r)  # conferir o vídeo vai para o segundo plano
        await self.esperar_fundo()
        self.assertEqual(quem.ultima_sequencia.confirmados, ["tocando no YouTube: Vídeo de teste"])
        adb = [c[2]["command"] for c in self.ha.chamadas if c[0] == "androidtv"]
        self.assertEqual(adb.count(VIDEO + " com.exemplo.youtube.tv"), 1)  # já ligada: sem tela de perfil
        self.assertNotIn(("homeassistant", "reload_config_entry"), self.servicos())

    async def test_espera_e_atalho(self) -> None:
        self.montar(HACasa(tv_disponivel=True))
        await self.mapa.atualizar()
        aid = next(a.id for a in self.mapa.mapa.atalhos.values() if a.nome == "YouTube")
        passos = [{"atalho_id": aid, "dominio": "", "servico": "", "entity_id": "", "dados_json": ""},
                  {"atalho_id": "", "dominio": "esperar", "servico": "", "entity_id": "",
                   "dados_json": '{"segundos": 0.05}'},
                  {"atalho_id": "", "dominio": "androidtv", "servico": "adb_command", "entity_id": TV,
                   "dados_json": '{"command": "input keyevent KEYCODE_DPAD_CENTER"}'}]
        r, _ = await self.ferr.executar("acoes_executar", {"passos": passos, "confirmado": False}, Quem())
        self.assertEqual(r, "Feito: 3 passos.")
        self.assertEqual([c[2].get("command") for c in self.ha.chamadas if c[0] == "androidtv"],
                         ["monkey -p com.exemplo.youtube.tv -c android.intent.category.LAUNCHER 1",
                          "input keyevent KEYCODE_DPAD_CENTER"])

    async def test_seguranca(self) -> None:
        def passo(dom: str, srv: str, ent: str, dados: str = "{}") -> dict[str, str]:
            return {"atalho_id": "", "dominio": dom, "servico": srv, "entity_id": ent, "dados_json": dados}
        quem = Quem()
        # portão no meio: pede confirmação e não faz nada
        r, _ = await self.ferr.executar("acoes_executar", {"passos": [
            PASSOS[0], passo("cover", "open_cover", "cover.portao_garagem")], "confirmado": False}, quem)
        self.assertIn("Precisa de confirmação", r)
        self.assertEqual(self.servicos(), [])
        self.assertIsNone(quem.ultima_sequencia)
        for ruim in ([passo("androidtv", "adb_command", TV, json.dumps({"command": VIDEO + "&x=1"}))],
                     [passo("shell_command", "x", "")],
                     [passo("homeassistant", "restart", "")],
                     [passo("esperar", "", "", '{"segundos": 300}')],
                     [passo("light", "turn_on", "light.nao_existe")],
                     []):
            r, erro = await self.ferr.executar("acoes_executar", {"passos": ruim, "confirmado": True}, quem)
            self.assertTrue(erro, (ruim, r))
        self.assertEqual(self.servicos(), [])

    async def test_gravar_cena(self) -> None:
        quem = Quem(ha_user_id="u1", ha_admin=True)
        await self.ferr.executar("acoes_executar", {"passos": PASSOS, "confirmado": False}, quem)
        await self.esperar_fundo()
        r, erro = await self.ferr.executar("cena_gravar", {"nome": "Show ao vivo", "confirmado": True}, quem)
        self.assertFalse(erro, r)
        self.assertIn("script.walter_show_ao_vivo", r)
        cfg = self.ha.scripts["walter_show_ao_vivo"]
        self.assertEqual(cfg["alias"], "Walter · Show ao vivo")
        seq = cfg["sequence"]
        acoes_ = [p.get("action") for p in seq]
        # liga a tomada, espera a TV (wait + repeat com reload) e só então o adb
        self.assertEqual(acoes_[0], "switch.turn_on")
        self.assertIn("wait_template", seq[1])
        self.assertIn(TV, seq[1]["wait_template"])
        self.assertEqual(seq[2]["repeat"]["sequence"][0]["action"], "homeassistant.reload_config_entry")
        self.assertEqual(seq[3], {"action": "androidtv.adb_command", "target": {"entity_id": TV},
                                  "data": {"command": VIDEO + " com.exemplo.youtube.tv"}})
        # a frio: espera, e se não estiver tocando aperta OK (perfil) e abre de novo
        self.assertEqual(seq[4], {"delay": {"seconds": 8}})
        self.assertIn(TV, seq[5]["if"][0]["value_template"])
        self.assertEqual(seq[5]["then"][0]["data"], {"command": "input keyevent KEYCODE_DPAD_CENTER"})
        self.assertEqual(seq[5]["then"][2], seq[3])
        self.assertEqual(acoes_[6:], ["input_number.set_value", "light.turn_off", "light.turn_on"])
        tipos = [t for t, _ in self.ws.dados]
        self.assertIn("config/label_registry/create", tipos)
        upd = next(d for t, d in self.ws.dados if t == "config/entity_registry/update")
        self.assertEqual(upd, {"entity_id": "script.walter_show_ao_vivo", "labels": ["walter"]})
        exp = next(d for t, d in self.ws.dados if t == "homeassistant/expose_entity")
        self.assertEqual(exp, {"assistants": ["conversation"], "entity_ids": ["script.walter_show_ao_vivo"],
                               "should_expose": True})

    async def test_cena_gravada_com_a_tv_ligada_tambem_espera_e_passa_pelo_perfil(self) -> None:
        self.montar(HACasa(tv_disponivel=True))
        quem = Quem(ha_user_id="u1", ha_admin=True)
        await self.ferr.executar("acoes_executar", {"passos": PASSOS, "confirmado": False}, quem)
        await self.esperar_fundo()
        await self.ferr.executar("cena_gravar", {"nome": "Show", "confirmado": True}, quem)
        seq = self.ha.scripts["walter_show"]["sequence"]
        self.assertTrue(any(TV in p.get("wait_template", "") for p in seq))
        self.assertTrue(any(p["then"][0]["data"] == {"command": "input keyevent KEYCODE_DPAD_CENTER"}
                            for p in seq if "if" in p))

    async def test_gravar_so_admin(self) -> None:
        for quem, voz, gravou in ((Quem(ha_user_id="u2", ha_admin=False), True, False),
                                  (Quem(), False, False),
                                  (Quem(), True, True)):
            self.montar(HACasa(tv_disponivel=True), cenas_pela_voz=voz)
            await self.ferr.executar("acoes_executar", {"passos": PASSOS[:1], "confirmado": False}, quem)
            r, _ = await self.ferr.executar("cena_gravar", {"nome": "Teste", "confirmado": True}, quem)
            self.assertEqual(bool(self.ha.scripts), gravou, r)
        # sem o sim, ou sem sequência, não grava
        self.montar(HACasa(tv_disponivel=True))
        quem = Quem(ha_user_id="u1", ha_admin=True)
        r, _ = await self.ferr.executar("cena_gravar", {"nome": "X", "confirmado": True}, quem)
        self.assertIn("Não há sequência", r)
        await self.ferr.executar("acoes_executar", {"passos": PASSOS[:1], "confirmado": False}, quem)
        r, _ = await self.ferr.executar("cena_gravar", {"nome": "X", "confirmado": False}, quem)
        self.assertEqual(self.ha.scripts, {})

    async def test_copia_local_do_mapa(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            arq = Path(tmp) / "mapa_da_casa.json"
            mapa = MapaCasa(HACasa(), lambda: WSCasa(), arquivo=arq)
            await mapa.atualizar()
            dados = json.loads(arq.read_text(encoding="utf-8"))
            self.assertIn("Escritório", dados["comodos"])
            self.assertIn("light.fita_led_escritorio", [e["entity_id"] for e in dados["entidades"]])
            self.assertTrue(any(b["nome"] == "YouTube" for b in dados["botoes_dos_paineis"]))
            self.assertEqual(dados["cenas_do_walter"], [])
            # pasta que não existe: só avisa no log, o mapa segue
            await MapaCasa(HACasa(), lambda: WSCasa(), arquivo=Path(tmp) / "nao" / "existe.json").atualizar(True)

    async def test_luzes_do_comodo(self) -> None:
        await self.mapa.atualizar()
        r, _ = await self.ferr.executar("luzes_comodo", {"comodo": "escritorio"}, Quem())
        d = json.loads(r)
        self.assertEqual(d["comodo"], "Escritório")
        self.assertEqual([x["entity_id"] for x in d["leds"]], ["light.fita_led_escritorio"])
        self.assertEqual([x["entity_id"] for x in d["outras_luzes"]], ["light.teto_escritorio"])
        self.assertNotIn(TOMADA, r)  # tomada comum não é luz
        self.assertIn("Não achei o cômodo", self.mapa.luzes("garagem")["erro"])
        casa = self.mapa.luzes("")
        self.assertEqual(casa["comodo"], "casa toda")
        self.assertIn("light.antiga_yaml", [x["entity_id"] for x in casa["outras_luzes"]])
        # LED de outro cômodo aparece à parte; switch com 'led' no id conta como LED
        self.mapa.mapa.entidades["switch.led_mesas_entrada"] = self.mapa.mapa.entidades[TOMADA].__class__(
            "switch.led_mesas_entrada", "Switch 1", "Entrada", "", [], "off", False)
        self.assertEqual([x["entity_id"] for x in self.mapa.luzes("Escritório")["leds_em_outros_comodos"]],
                         ["switch.led_mesas_entrada"])

    async def test_youtube_que_nao_abre_e_dito(self) -> None:
        self.montar(HACasa(tv_disponivel=True))
        outro = [dict(PASSOS[1], dados_json=json.dumps({"command": VIDEO + " com.outro.app"}))]
        quem = Quem()
        await self.ferr.executar("acoes_executar", {"passos": outro, "confirmado": False}, quem)
        await self.esperar_fundo()
        self.assertIn("'Abrir com'", quem.ultima_sequencia.falhas[0])
        self.assertIn("'Abrir com'", acoes.Acoes.relatorio(quem.ultima_sequencia))
        self.assertIn(("persistent_notification", "create"), self.servicos())

    async def test_tv_que_nao_responde_o_foco(self) -> None:
        ha = HACasa(tv_disponivel=True)
        ha.responde_foco = False
        self.montar(ha)
        quem = Quem()
        await self.ferr.executar("acoes_executar", {"passos": PASSOS[1:2], "confirmado": False}, quem)
        await self.esperar_fundo()
        self.assertIn("não respondeu o que está na tela", quem.ultima_sequencia.falhas[0])
        self.assertEqual(quem.ultima_sequencia.confirmados, [])

    async def test_perfil_sem_texto_na_tela(self) -> None:
        # o uiautomator não enxerga o texto do YouTube: a frio, no app e sem vídeo, trata como seletor de perfil
        ha = HACasa()
        ha.esconde_texto = True
        self.montar(ha)
        quem = Quem()
        await self.ferr.executar("acoes_executar", {"passos": PASSOS, "confirmado": False}, quem)
        await self.esperar_fundo()
        self.assertEqual(quem.ultima_sequencia.confirmados, ["tocando no YouTube: Vídeo de teste"])

    async def test_perfil_com_a_fire_tv_ja_na_rede(self) -> None:
        # 15/12: telão apagado, Fire TV ainda na rede; o YouTube pediu o perfil e o Walter apertou play antes do OK
        ha = HACasa(tv_disponivel=True)
        ha.frio, ha.esconde_texto = True, True
        self.montar(ha)
        quem = Quem()
        await self.ferr.executar("acoes_executar", {"passos": PASSOS[1:2], "confirmado": False}, quem)
        await self.esperar_fundo()
        self.assertEqual(quem.ultima_sequencia.confirmados, ["tocando no YouTube: Vídeo de teste"])
        self.assertEqual(ha.teclas, ["ok"])

    async def test_fire_tv_acordando_nao_desiste(self) -> None:
        # 17/12: telão acabou de ligar; o Fire TV respondia "mCurrentFocus=null" e o Walter desistia antes do perfil
        ha = HACasa(tv_disponivel=True)
        ha.frio, ha.dormindo = True, 99
        self.montar(ha)
        quem = Quem()
        await self.ferr.executar("acoes_executar", {"passos": PASSOS[1:2], "confirmado": False}, quem)
        await self.esperar_fundo()
        self.assertEqual(quem.ultima_sequencia.confirmados, ["tocando no YouTube: Vídeo de teste"])
        self.assertEqual(ha.teclas, ["ok"])  # passou da tela da conta
        cmds = [str(d.get("command", "")) for dm, s, d in ha.chamadas if dm == "androidtv"]
        self.assertEqual(cmds.count("input keyevent KEYCODE_WAKEUP"), 1)
        primeiro_video = next(i for i, c in enumerate(cmds) if c.startswith("am start"))
        self.assertLess(cmds.index("input keyevent KEYCODE_WAKEUP"), primeiro_video, cmds)  # confere e acorda antes de abrir

    async def test_descanso_de_tela_sai_antes_do_video(self) -> None:
        # 18/12: "toca no telão alguma música no YouTube" não apareceu: o descanso de tela do Fire TV estava na frente
        # (tela com foco, então não contava como dormindo); a pessoa teve de reclamar e só então ele acordou a tela
        ha = HACasa(tv_disponivel=True)
        ha.frio, ha.descanso, ha.foco = False, True, "com.amazon.bueller.photos/.daydream.ScreenSaverActivity"
        self.montar(ha)
        quem = Quem()
        await self.ferr.executar("acoes_executar", {"passos": PASSOS[1:2], "confirmado": False}, quem)
        await self.esperar_fundo()
        self.assertEqual(quem.ultima_sequencia.confirmados, ["tocando no YouTube: Vídeo de teste"])
        cmds = [str(d.get("command", "")) for dm, s, d in ha.chamadas if dm == "androidtv"]
        primeiro_video = next(i for i, c in enumerate(cmds) if c.startswith("am start"))
        self.assertLess(cmds.index("input keyevent KEYCODE_WAKEUP"), primeiro_video, cmds)

    async def test_video_parado_recebe_play(self) -> None:
        ha = HACasa(tv_disponivel=True)
        ha.comeca_pausado = True
        self.montar(ha)
        quem = Quem()
        await self.ferr.executar("acoes_executar", {"passos": PASSOS[1:2], "confirmado": False}, quem)
        await self.esperar_fundo()
        self.assertEqual(quem.ultima_sequencia.confirmados, ["tocando no YouTube: Vídeo de teste"])
        self.assertEqual(ha.teclas, ["play"])

    async def test_aviso_de_controle_e_perfil_com_botoes_do_painel(self) -> None:
        # a frio: aviso "controle remoto" e depois "Quem está assistindo?", os dois saem com o botão OK do painel
        ha = HACasa()
        ha.aviso_controle = True
        self.montar(ha)
        await self.mapa.atualizar()
        from agent.walter.mapa import Atalho
        for aid, nome, cmd in (("aok", "●", "CENTER"), ("aplay", "play/pause", "PLAY_PAUSE"),
                               ("acima", "cima", "UP")):
            self.mapa.mapa.atalhos[aid] = Atalho(aid, nome, "androidtv", "adb_command",
                                                 {"command": cmd, "entity_id": TV}, "Casa › Escritório › TV", [TV])
        self.mapa.atualizar = lambda forcar=False: asyncio.sleep(0, self.mapa.mapa)  # mantém os botões de teste
        quem = Quem()
        await self.ferr.executar("acoes_executar", {"passos": PASSOS, "confirmado": False}, quem)
        await self.esperar_fundo()
        self.assertEqual(quem.ultima_sequencia.confirmados, ["tocando no YouTube: Vídeo de teste"])
        adb = [c[2]["command"] for c in ha.chamadas if c[0] == "androidtv"]
        self.assertEqual(adb.count("CENTER"), 2, adb)  # aviso + perfil, pelo botão ● do painel
        self.assertNotIn("input keyevent KEYCODE_DPAD_CENTER", adb)
        self.assertEqual(adb.count(VIDEO + " com.exemplo.youtube.tv"), 3)

    def test_botao_do_controle_no_mapa(self) -> None:
        from agent.walter.mapa import Atalho, Mapa, MapaCasa as MC
        m = MC(None, None)
        m.mapa = Mapa(areas=["Sala"])
        m.mapa.atalhos = {
            "x1": Atalho("x1", "OK", "remote", "send_command", {"command": "DPAD_CENTER", "entity_id": "remote.r"},
                         "Casa › Sala › Telas", ["remote.r"], "Sala"),
            "x2": Atalho("x2", "●", "androidtv", "adb_command", {"command": "CENTER", "entity_id": TV},
                         "Casa › Sala › Telas", [TV], "Sala"),
            "x3": Atalho("x3", "Play", "media_player", "media_play_pause", {"entity_id": TV}, "Casa › Sala", [TV]),
        }
        self.assertEqual(m.botao_controle(TV, "ok").id, "x2")  # o que mira a própria TV
        self.assertEqual(m.botao_controle(TV, "play").id, "x3")
        self.assertIsNone(m.botao_controle("media_player.outra", "play"))

    def test_sessao_de_midia(self) -> None:
        dump = ("  Sessions Stack - have 2 sessions:\n    package=com.amazon.tv.launcher\n"
                "      state=PlaybackState {state=0, position=0}\n      metadata: size=0, description=null\n"
                "    package=com.amazon.firetv.youtube\n      state=PlaybackState {state=3, position=81234, speed=1.0}\n"
                "      metadata: size=7, description=Show ao vivo (completo), Canal X, null\n")
        self.assertEqual(acoes.Acoes.sessao_de_midia(dump, "com.amazon.firetv.youtube"), (3, "Show ao vivo (completo)"))
        self.assertEqual(acoes.Acoes.sessao_de_midia(dump.replace("Show ao vivo (completo), Canal X, null", "null"),
                                                     "youtube"), (3, ""))
        self.assertEqual(acoes.Acoes.sessao_de_midia("nada", "youtube"), (None, ""))

    def _tocando_outro(self) -> HACasa:
        ha = HACasa(tv_disponivel=True)
        ha.frio, ha.midia, ha.titulo = False, 3, "Show antigo"
        ha.tela, ha.foco = "video", "com.exemplo.youtube.tv/dev.cobalt.app.MainActivity"
        self.montar(ha)
        return ha

    async def test_outro_video_com_youtube_ja_tocando_pelo_servico_chamar(self) -> None:
        # bug da 1.4.4: com o YouTube tocando, o modelo chamou servico_chamar com o link sem o app -> "Abrir com"
        ha = self._tocando_outro()
        quem = Quem()
        r, erro = await self.ferr.executar("servico_chamar", {
            "dominio": "androidtv", "servico": "adb_command", "entity_id": TV,
            "dados_json": json.dumps({"command": VIDEO}), "confirmado": False}, quem)
        self.assertFalse(erro, r)
        self.assertIn("NÃO terminou", r)
        await self.esperar_fundo()
        enviados = [d["command"] for dm, s, d in ha.chamadas if (dm, s) == ("androidtv", "adb_command")
                    and str(d.get("command", "")).startswith("am start")]
        self.assertTrue(enviados and all(c.endswith("com.exemplo.youtube.tv") for c in enviados), enviados)
        self.assertEqual(quem.ultima_sequencia.confirmados, ["tocando no YouTube: Vídeo de teste"])
        self.assertEqual(ha.teclas, [])  # nada de play, que pausaria o vídeo

    async def test_video_antigo_nao_conta_como_o_novo(self) -> None:
        ha = self._tocando_outro()
        ha.ignora_link = True
        quem = Quem()
        await self.ferr.executar("acoes_executar", {"passos": PASSOS[1:2], "confirmado": False}, quem)
        await self.esperar_fundo()
        self.assertEqual(quem.ultima_sequencia.confirmados, [])
        self.assertEqual(quem.ultima_sequencia.falhas,
                         ["o YouTube continuou no vídeo que já estava tocando (Show antigo); o novo não abriu"])
        self.assertEqual(ha.teclas, [])

    async def test_busca_vira_o_primeiro_video_e_pula_o_ok(self) -> None:
        ha = self._tocando_outro()
        termos: list[str] = []

        async def buscar(termo: str) -> str:
            termos.append(termo)
            return "HJ_show_123"
        self.ferr.acoes._buscar_video = buscar
        busca = "am start -a android.intent.action.VIEW -d https://www.youtube.com/results?search_query=henrique+e+juliano"
        passos = [{"atalho_id": "", "dominio": "androidtv", "servico": "adb_command", "entity_id": TV,
                   "dados_json": json.dumps({"command": busca})},
                  {"atalho_id": "", "dominio": "esperar", "servico": "", "entity_id": "", "dados_json": '{"segundos": 0.01}'},
                  {"atalho_id": "", "dominio": "androidtv", "servico": "adb_command", "entity_id": TV,
                   "dados_json": '{"command": "input keyevent KEYCODE_DPAD_CENTER"}'}]
        quem = Quem()
        await self.ferr.executar("acoes_executar", {"passos": passos, "confirmado": False}, quem)
        await self.esperar_fundo()
        self.assertEqual(termos, ["henrique e juliano"])
        abertos = [d["command"] for dm, s, d in ha.chamadas if (dm, s) == ("androidtv", "adb_command")
                   and str(d.get("command", "")).startswith("am start")]
        self.assertEqual(abertos, ["am start -a android.intent.action.VIEW -d https://www.youtube.com/watch?v=HJ_show_123 "
                                   "com.exemplo.youtube.tv"])
        self.assertEqual(quem.ultima_sequencia.confirmados, ["tocando no YouTube: Vídeo de teste"])
        self.assertEqual(ha.teclas, [])  # o OK do modelo foi pulado (pausaria o vídeo)

    async def test_busca_sem_resultado_abre_a_busca_como_antes(self) -> None:
        ha = self._tocando_outro()

        async def nada(termo: str) -> None:
            return None
        self.ferr.acoes._buscar_video = nada
        busca = "am start -a android.intent.action.VIEW -d https://www.youtube.com/results?search_query=x"
        quem = Quem()
        await self.ferr.executar("acoes_executar", {"passos": [
            {"atalho_id": "", "dominio": "androidtv", "servico": "adb_command", "entity_id": TV,
             "dados_json": json.dumps({"command": busca})}], "confirmado": False}, quem)
        await self.esperar_fundo()
        abertos = [d["command"] for dm, s, d in ha.chamadas if (dm, s) == ("androidtv", "adb_command")
                   and str(d.get("command", "")).startswith("am start")]
        self.assertTrue(abertos and all("search_query=x" in c for c in abertos), abertos)
        self.assertEqual(quem.ultima_sequencia.confirmados, [])

    async def test_botao_de_youtube_vai_pelo_executor(self) -> None:
        from agent.walter.mapa import Atalho
        await self.mapa.atualizar()
        self.mapa.mapa.atalhos["yt_x"] = Atalho("yt_x", "YouTube", "androidtv", "adb_command",
                                                {"command": VIDEO + " com.exemplo.youtube.tv", "entity_id": TV},
                                                "Casa › Escritório", [TV])
        self.assertTrue(self.ferr._abre_video_ou_app("atalho_executar", {"id": "yt_x"}))
        self.assertFalse(self.ferr._abre_video_ou_app("servico_chamar", {
            "dominio": "androidtv", "servico": "adb_command", "dados_json": '{"command": "BACK"}'}))

    async def test_pacote_do_youtube(self) -> None:
        await self.mapa.atualizar()
        self.assertEqual(self.mapa.pacote_youtube(TV), "com.exemplo.youtube.tv")  # do botão do painel
        self.mapa.mapa.entidades["media_player.fire_tv_sala"] = self.mapa.mapa.entidades[TV].__class__(
            "media_player.fire_tv_sala", "Fire TV", "Sala", "", [], "idle", False)
        self.assertEqual(self.mapa.pacote_youtube("media_player.fire_tv_sala"), "com.amazon.firetv.youtube")
        self.assertEqual(self.mapa.pacote_youtube("media_player.nao_sei"), "")
        veredito, _ = self.mapa.checar("androidtv", "adb_command",
                                       {"command": VIDEO + " com.amazon.firetv.youtube/dev.cobalt.app.MainActivity",
                                        "entity_id": TV}, True)
        self.assertEqual(veredito, "ok")
        for ruim in (VIDEO + " com.x;rm", VIDEO + " com.x y", VIDEO + " $(x)"):
            self.assertEqual(self.mapa.checar("androidtv", "adb_command", {"command": ruim, "entity_id": TV},
                                              True)[0], "negado", ruim)

    def test_object_id(self) -> None:
        self.assertEqual(acoes.Acoes.object_id("Show da Banda & Cia!"), "walter_show_da_banda_cia")
        with self.assertRaises(ValueError):
            acoes.Acoes.object_id("  !! ")

    async def test_no_laco_do_cerebro_com_admin(self) -> None:
        self.montar(HACasa(tv_disponivel=True))
        cer, _ = await self.cerebro([
            msg([uso("t1", "acoes_executar", {"passos": PASSOS, "confirmado": False})], "tool_use"),
            msg([texto("Pronto.")]),
            msg([uso("t2", "cena_gravar", {"nome": "Show", "confirmado": True})], "tool_use"),
            msg([texto("Gravei a cena Show.")]),
        ])
        r = await cer.conversar("c1", "liga o painel e põe o show", [LUZ], usuario={"id": "u1", "nome": "A",
                                                                                    "admin": True})
        self.assertEqual(r, Resposta("Pronto.", False))
        r = await cer.conversar("c1", "cria a cena show", [LUZ], usuario={"id": "u1", "nome": "A", "admin": True})
        self.assertEqual(r, Resposta("Gravei a cena Show.", False))
        self.assertIn("walter_show", self.ha.scripts)


class TestOpcaoEPrompt(unittest.TestCase):
    def test_opcao(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "options.json"
            p.write_text("{}")
            self.assertFalse(carregar(p).cenas_pela_voz)
            p.write_text('{"cenas_pela_voz": true}')
            self.assertTrue(carregar(p).cenas_pela_voz)

    def test_prompt(self) -> None:
        s = montar_sistema("walter")
        for trecho in ("acoes_executar", "cena_gravar", "Nunca ofereça gravar cena", "troca a busca pelo primeiro vídeo", "não mande OK nem play", "luzes_comodo", "Nunca desligue um LED", "input_number", "qualquer coisa", "telão"):
            self.assertIn(trecho, s)


if __name__ == "__main__":
    unittest.main()
