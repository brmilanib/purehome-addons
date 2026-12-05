"""Testes da 1.4.0: mapa da casa (painéis, registros e atalhos) e as ferramentas mapa_buscar, atalho_executar e
servico_chamar. Painel e nomes inventados (nada de dados reais de cliente).

Caso que motivou: "liga o painel das telas" (uma tomada chamada "Tomada" no aparelho "Painel de telas") e "põe no
YouTube" (botão de um painel que roda androidtv.adb_command), coisas que o Assist não enxerga.

Rodar (na pasta purehome_agent):  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter.cerebro import Resposta  # noqa: E402
from agent.walter.config import carregar  # noqa: E402
from agent.walter.ferramentas import DEFINICOES, Ferramentas  # noqa: E402
from agent.walter.ha import ListaCompras  # noqa: E402
from agent.walter.mapa import MAX_RESUMO, MapaCasa, extrair_atalhos  # noqa: E402
from agent.walter.persona import montar_sistema  # noqa: E402
from test_walter import LUZ, Base, HAFalso, msg, texto, uso  # noqa: E402

APP_VIDEO = "monkey -p com.exemplo.youtube.tv -c android.intent.category.LAUNCHER 1"

PAINEL = {"views": [
    {"title": "Escritório", "path": "escritorio", "cards": [
        {"type": "button", "name": "Painel", "entity": "switch.tomada_tela_1", "tap_action": {"action": "toggle"}},
        {"type": "horizontal-stack", "title": "TV", "cards": [
            {"type": "button", "name": "YouTube", "icon": "mdi:youtube",
             "tap_action": {"action": "perform-action", "perform_action": "androidtv.adb_command",
                            "data": {"command": APP_VIDEO}, "target": {"entity_id": "media_player.tv_escritorio"}}},
            {"type": "custom:button-card", "name": "[[[ return 'Filmes' ]]]", "entity": "media_player.tv_escritorio",
             "tap_action": {"action": "call-service", "service": "media_player.select_source",
                            "service_data": {"entity_id": "media_player.tv_escritorio", "source": "Filmes"}}},
            {"type": "button", "name": "Ir para a sala", "tap_action": {"action": "navigate", "navigation_path": "/x"}},
            {"type": "button", "name": "Com template",
             "tap_action": {"action": "perform-action", "perform_action": "light.turn_on",
                            "data": {"brightness": "{{ states('input_number.x') }}"}}},
        ]},
        {"type": "custom:mushroom-entity-card", "primary": "Cena cinema", "entity": "scene.cinema",
         "hold_action": {"action": "perform-action", "perform_action": "scene.turn_on",
                         "target": {"entity_id": "scene.cinema"}}},
    ]},
    {"title": "Entrada", "path": "entrada", "type": "sections", "sections": [{"cards": [
        {"type": "picture-elements", "image": "/local/x.png", "elements": [
            {"type": "state-icon", "entity": "cover.portao_garagem", "tap_action": {"action": "toggle"}}]},
        # o mesmo botão em dois lugares vira um atalho só
        {"type": "button", "name": "Painel", "entity": "switch.tomada_tela_1", "tap_action": {"action": "toggle"}},
    ]}]},
]}

AREAS = [{"area_id": "escritorio", "name": "Escritório"}, {"area_id": "entrada", "name": "Entrada"}]
APARELHOS = [
    {"id": "d_painel", "name": "Painel de telas", "area_id": "escritorio"},
    {"id": "d_tv", "name": "TV do escritório", "name_by_user": None, "area_id": "escritorio"},
    {"id": "d_portao", "name": "Portão", "area_id": "entrada"},
]
REGISTRO = [
    {"entity_id": "switch.tomada_tela_1", "device_id": "d_painel", "name": None, "original_name": "Tomada"},
    {"entity_id": "media_player.tv_escritorio", "device_id": "d_tv", "original_name": None},
    {"entity_id": "cover.portao_garagem", "device_id": "d_portao", "original_name": "Portão"},
    {"entity_id": "lock.porta_entrada", "area_id": "entrada", "original_name": "Fechadura"},
    {"entity_id": "scene.cinema", "area_id": "escritorio", "original_name": "Cinema"},
    {"entity_id": "switch.oculta", "hidden_by": "user"},
    {"entity_id": "switch.config", "entity_category": "config"},
]
ESTADOS = [
    {"entity_id": "switch.tomada_tela_1", "state": "off", "attributes": {"friendly_name": "Painel de telas Tomada"}},
    {"entity_id": "media_player.tv_escritorio", "state": "idle", "attributes": {"friendly_name": "TV do escritório"}},
    {"entity_id": "cover.portao_garagem", "state": "closed",
     "attributes": {"friendly_name": "Portão", "device_class": "garage"}},
    {"entity_id": "lock.porta_entrada", "state": "locked", "attributes": {"friendly_name": "Fechadura"}},
    {"entity_id": "scene.cinema", "state": "unknown", "attributes": {"friendly_name": "Cinema"}},
    {"entity_id": "light.antiga_yaml", "state": "on", "attributes": {"friendly_name": "Luz antiga"}},
]


class WSFalso:
    """WebSocket do HA falso: responde os comandos que o mapa usa e conta quantas vezes abriu."""

    aberturas = 0

    def __init__(self, paineis: dict[str | None, Any] | None = None, falhar: bool = False) -> None:
        self.paineis = paineis if paineis is not None else {None: {"strategy": {"type": "original-states"}},
                                                             "casa": PAINEL, "quebrado": RuntimeError("x")}
        self.falhar = falhar
        self.comandos: list[str] = []

    async def __aenter__(self) -> "WSFalso":
        WSFalso.aberturas += 1
        if self.falhar:
            raise OSError("sem conexão")
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None

    async def call(self, tipo: str, **dados: Any) -> Any:
        self.comandos.append(tipo)
        if tipo == "config/area_registry/list":
            return AREAS
        if tipo == "config/device_registry/list":
            return APARELHOS
        if tipo == "config/entity_registry/list":
            return REGISTRO
        if tipo == "config/entity_registry/get_entries":
            return {"switch.tomada_tela_1": {"aliases": ["painel das telas"]}}
        if tipo == "homeassistant/expose_entity/list":
            return {"exposed_entities": {"scene.cinema": {"conversation": True}}}
        if tipo == "lovelace/dashboards/list":
            return [{"url_path": "casa", "title": "Casa", "mode": "storage"},
                    {"url_path": "quebrado", "title": "Quebrado", "mode": "storage"}]
        if tipo == "lovelace/config":
            r = self.paineis.get(dados.get("url_path"))
            if isinstance(r, Exception):
                raise r
            return r
        raise AssertionError(tipo)


def _mapa(ha: HAFalso | None = None, ws: WSFalso | None = None) -> MapaCasa:
    ws = ws or WSFalso()
    return MapaCasa(ha or HAFalso(ESTADOS), lambda: ws)


class TestExtrairAtalhos(unittest.TestCase):
    def test_botoes_do_painel(self) -> None:
        ats = {a.nome: a for a in extrair_atalhos("Casa", PAINEL)}
        self.assertEqual(set(ats), {"Painel", "YouTube", "media_player.tv_escritorio", "Cena cinema (segurar)",
                                    "cover.portao_garagem"})
        painel = ats["Painel"]
        self.assertEqual((painel.dominio, painel.servico, painel.dados),
                         ("homeassistant", "toggle", {"entity_id": "switch.tomada_tela_1"}))
        yt = ats["YouTube"]
        self.assertEqual((yt.dominio, yt.servico), ("androidtv", "adb_command"))
        self.assertEqual(yt.dados, {"command": APP_VIDEO, "entity_id": "media_player.tv_escritorio"})
        self.assertEqual(yt.onde, "Casa › Escritório › TV")
        self.assertEqual(yt.entidades, ["media_player.tv_escritorio"])
        # button-card com nome em template: cai no nome da entidade; call-service antigo também vale
        filmes = ats["media_player.tv_escritorio"]
        self.assertEqual((filmes.servico, filmes.dados["source"]), ("select_source", "Filmes"))
        self.assertEqual(ats["Cena cinema (segurar)"].dados, {"entity_id": "scene.cinema"})

    def test_ids_estaveis(self) -> None:
        a = sorted(x.id for x in extrair_atalhos("Casa", PAINEL))
        self.assertEqual(a, sorted(x.id for x in extrair_atalhos("Casa", json.loads(json.dumps(PAINEL)))))
        self.assertTrue(all(len(i) == 8 and i.startswith("a") for i in a))

    def test_painel_vazio_ou_estranho(self) -> None:
        self.assertEqual(extrair_atalhos("x", {}), [])
        self.assertEqual(extrair_atalhos("x", {"views": [None, "x", {"cards": [None, 3, {"tap_action": "x"}]}]}), [])


class TestMapaCasa(unittest.IsolatedAsyncioTestCase):
    async def test_monta_o_mapa(self) -> None:
        m = await _mapa().atualizar()
        e = m.entidades["switch.tomada_tela_1"]
        self.assertEqual((e.nome, e.area, e.aparelho, e.apelidos), ("Painel de telas Tomada", "Escritório",
                                                                   "Painel de telas", ["painel das telas"]))
        self.assertFalse(e.exposta)
        self.assertTrue(m.entidades["scene.cinema"].exposta)
        self.assertNotIn("switch.oculta", m.entidades)
        self.assertNotIn("switch.config", m.entidades)
        self.assertIn("light.antiga_yaml", m.entidades)  # sem registro, mas controlável
        self.assertEqual(m.areas, ["Entrada", "Escritório"])
        self.assertEqual({a.nome: a.area for a in m.atalhos.values()}["YouTube"], "Escritório")
        self.assertEqual(len(m.atalhos), 5)  # o painel automático e o quebrado não derrubam a leitura

    async def test_cache_e_falha(self) -> None:
        ws = WSFalso()
        mapa = _mapa(ws=ws)
        WSFalso.aberturas = 0
        await mapa.atualizar()
        await mapa.atualizar()
        self.assertEqual(WSFalso.aberturas, 1)  # a segunda vem do cache
        await mapa.atualizar(forcar=True)
        self.assertEqual(WSFalso.aberturas, 2)
        ws.falhar = True
        m = await mapa.atualizar(forcar=True)
        self.assertEqual(len(m.atalhos), 5)  # falhou: segue com o mapa anterior
        await mapa.atualizar()
        self.assertEqual(WSFalso.aberturas, 3)  # não tenta de novo a cada frase
        self.assertEqual((await MapaCasa(HAFalso(ESTADOS), None).atualizar()).entidades, {})

    async def test_busca(self) -> None:
        mapa = _mapa()
        await mapa.atualizar()
        r = mapa.buscar("liga meu painel das telas")
        self.assertEqual(r["entidades"][0]["entity_id"], "switch.tomada_tela_1")
        self.assertEqual(r["atalhos"][0]["nome"], "Painel")
        r = mapa.buscar("coloca no YouTube")
        self.assertEqual(r["atalhos"][0]["nome"], "YouTube")
        self.assertEqual(r["atalhos"][0]["acao"], "androidtv.adb_command")
        self.assertEqual(mapa.buscar("liga o"), {"atalhos": [], "entidades": []})
        self.assertEqual(mapa.buscar("xyzw")["entidades"], [])

    async def test_resumo(self) -> None:
        mapa = _mapa()
        self.assertEqual(mapa.resumo(), "")
        await mapa.atualizar()
        r = mapa.resumo()
        self.assertTrue(r.startswith("Mapa da casa"))
        self.assertIn("- Escritório: ", r)
        self.assertIn("Painel de telas Tomada (também: painel das telas)", r)
        self.assertIn("botões do painel: ", r)
        self.assertIn("YouTube", r)
        self.assertNotIn("switch.", r)  # sem ids no resumo
        self.assertLess(r.index("Escritório"), r.index("Sem cômodo"))
        muitos = [{"entity_id": f"light.l{i}", "state": "on", "attributes": {"friendly_name": f"Luz número {i}"}}
                  for i in range(800)]
        grande = MapaCasa(HAFalso(muitos), lambda: WSFalso(paineis={}))
        await grande.atualizar()
        self.assertLessEqual(len(grande.resumo()), MAX_RESUMO + 40)
        self.assertIn("use mapa_buscar", grande.resumo())

    async def test_seguranca(self) -> None:
        mapa = _mapa()
        await mapa.atualizar()
        adb = mapa.adb_dos_paineis()
        self.assertEqual(adb, {APP_VIDEO})

        def checar(d: str, s: str, dados: dict[str, Any], livre: bool = True) -> str:
            return mapa.checar(d, s, dados, livre, adb)[0]

        tv = {"entity_id": "media_player.tv_escritorio"}
        for cmd in ("HOME", "VOLUME_UP", "input keyevent KEYCODE_MEDIA_PLAY_PAUSE", APP_VIDEO,
                    "monkey -p com.outro.app -c android.intent.category.LAUNCHER 1",
                    "am start -a android.intent.action.VIEW -d https://www.youtube.com/results?search_query=jazz+leve"):
            self.assertEqual(checar("androidtv", "adb_command", {**tv, "command": cmd}), "ok", cmd)
        for cmd in ("rm -rf /sdcard", "reboot", "am start -a android.intent.action.VIEW -d https://www.youtube.com/x?a=1&reboot",
                    "am start -a android.intent.action.VIEW -d https://exemplo.com/x", "HOME; reboot", "input text 'x'"):
            self.assertEqual(checar("androidtv", "adb_command", {**tv, "command": cmd}), "negado", cmd)
        self.assertEqual(checar("androidtv", "learn_sendevent", tv), "negado")
        self.assertEqual(checar("media_player", "volume_up", tv), "ok")
        self.assertEqual(checar("lock", "unlock", {"entity_id": "lock.porta_entrada"}), "confirmar")
        self.assertEqual(checar("cover", "open_cover", {"entity_id": "cover.portao_garagem"}), "confirmar")
        self.assertEqual(checar("homeassistant", "toggle", {"entity_id": "cover.portao_garagem"}, False), "confirmar")
        self.assertEqual(checar("hassio", "host_reboot", {}, False), "negado")  # nem por atalho
        self.assertEqual(checar("homeassistant", "restart", {}, False), "negado")
        self.assertEqual(checar("shell_command", "x", {}, False), "negado")
        self.assertEqual(checar("notify", "mobile_app_x", {}), "negado")  # livre: fora da lista
        self.assertEqual(checar("notify", "mobile_app_x", {}, False), "ok")  # botão do painel: pode
        self.assertEqual(checar("light", "turn_on", {"entity_id": "light.inventada"}), "negado")


class TestFerramentasDoMapa(Base):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.ha = HAFalso(ESTADOS)
        self.mapa = MapaCasa(self.ha, lambda: WSFalso())
        self.ferr = Ferramentas(self.banco, ListaCompras(self.ha), mapa=self.mapa)

    async def _id(self, nome: str) -> str:
        await self.mapa.atualizar()
        return next(a.id for a in self.mapa.mapa.atalhos.values() if a.nome == nome)

    async def test_definicoes(self) -> None:
        nomes = [d["name"] for d in DEFINICOES]
        for n in ("mapa_buscar", "atalho_executar", "servico_chamar"):
            self.assertIn(n, nomes)

    async def test_buscar_e_apertar_o_botao_do_youtube(self) -> None:
        conteudo, erro = await self.ferr.executar("mapa_buscar", {"texto": "youtube"})
        self.assertFalse(erro)
        aid = json.loads(conteudo)["atalhos"][0]["id"]
        conteudo, erro = await self.ferr.executar("atalho_executar", {"id": aid, "confirmado": False})
        self.assertEqual((conteudo, erro), ("Feito: o botão 'YouTube' foi acionado.", False))
        self.assertEqual(self.ha.chamadas[-1], ("androidtv", "adb_command",
                                                {"command": APP_VIDEO, "entity_id": "media_player.tv_escritorio"}))

    async def test_painel_das_telas(self) -> None:
        conteudo, erro = await self.ferr.executar("atalho_executar", {"id": await self._id("Painel"), "confirmado": False})
        self.assertFalse(erro)
        self.assertEqual(self.ha.chamadas[-1], ("homeassistant", "toggle", {"entity_id": "switch.tomada_tela_1"}))

    async def test_portao_pede_confirmacao(self) -> None:
        aid = await self._id("cover.portao_garagem")
        conteudo, erro = await self.ferr.executar("atalho_executar", {"id": aid, "confirmado": False})
        self.assertFalse(erro)
        self.assertIn("Precisa de confirmação", conteudo)
        self.assertNotIn("toggle", [c[1] for c in self.ha.chamadas])
        await self.ferr.executar("atalho_executar", {"id": aid, "confirmado": True})
        self.assertEqual(self.ha.chamadas[-1], ("homeassistant", "toggle", {"entity_id": "cover.portao_garagem"}))

    async def test_servico_chamar(self) -> None:
        conteudo, erro = await self.ferr.executar("servico_chamar", {
            "dominio": "media_player", "servico": "volume_set", "entity_id": "media_player.tv_escritorio",
            "dados_json": '{"volume_level": 0.4}', "confirmado": False})
        self.assertEqual((conteudo, erro), ("Feito: media_player.volume_set foi acionado.", False))
        self.assertEqual(self.ha.chamadas[-1], ("media_player", "volume_set",
                                                {"volume_level": 0.4, "entity_id": "media_player.tv_escritorio"}))
        busca = ("am start -a android.intent.action.VIEW -d "
                 "https://www.youtube.com/results?search_query=musica+relaxante")
        conteudo, erro = await self.ferr.executar("servico_chamar", {
            "dominio": "androidtv", "servico": "adb_command", "entity_id": "media_player.tv_escritorio",
            "dados_json": json.dumps({"command": busca}), "confirmado": False})
        self.assertFalse(erro)
        self.assertIn("NÃO terminou", conteudo)  # 1.4.5: vídeo vai pelo executor, que confere se começou a tocar

    async def test_servico_chamar_recusado(self) -> None:
        n = len(self.ha.chamadas)
        for args in (
            {"dominio": "androidtv", "servico": "adb_command", "entity_id": "media_player.tv_escritorio",
             "dados_json": '{"command": "reboot"}'},
            {"dominio": "hassio", "servico": "host_shutdown", "entity_id": "", "dados_json": "{}"},
            {"dominio": "light", "servico": "turn_on", "entity_id": "light.inventada", "dados_json": "{}"},
            {"dominio": "light", "servico": "turn_on", "entity_id": "light.antiga_yaml", "dados_json": "{x"},
            {"dominio": "light", "servico": "turn_on", "entity_id": "light.antiga_yaml", "dados_json": "[1]"},
        ):
            conteudo, erro = await self.ferr.executar("servico_chamar", {**args, "confirmado": True})
            self.assertTrue(erro, args)
        self.assertEqual(len(self.ha.chamadas), n)  # nada chegou ao HA
        conteudo, erro = await self.ferr.executar("atalho_executar", {"id": "a0000000", "confirmado": False})
        self.assertTrue(erro)
        self.assertIn("mapa_buscar", conteudo)

    async def test_fechadura_pede_confirmacao(self) -> None:
        args = {"dominio": "lock", "servico": "unlock", "entity_id": "lock.porta_entrada", "dados_json": "{}"}
        conteudo, _ = await self.ferr.executar("servico_chamar", {**args, "confirmado": False})
        self.assertIn("Precisa de confirmação", conteudo)
        self.assertNotIn("unlock", [c[1] for c in self.ha.chamadas])
        await self.ferr.executar("servico_chamar", {**args, "confirmado": True})
        self.assertEqual(self.ha.chamadas[-1][:2], ("lock", "unlock"))

    async def test_mapa_desligado(self) -> None:
        ferr = Ferramentas(self.banco, ListaCompras(self.ha))
        conteudo, erro = await ferr.executar("mapa_buscar", {"texto": "youtube"})
        self.assertFalse(erro)
        self.assertIn("desligado", conteudo)

    async def test_no_laco_do_cerebro(self) -> None:
        aid = await self._id("Painel")
        cer, falso = await self.cerebro([
            msg([uso("t1", "mapa_buscar", {"texto": "painel das telas"})], "tool_use"),
            msg([uso("t2", "atalho_executar", {"id": aid, "confirmado": False})], "tool_use"),
            msg([texto("Pronto, liguei o painel das telas.")]),
            msg([texto("De nada.")]),
        ])
        r = await cer.conversar("c1", "liga meu painel das telas", [LUZ])
        self.assertEqual(r, Resposta("Pronto, liguei o painel das telas.", False))
        self.assertEqual(self.ha.chamadas[-1], ("homeassistant", "toggle", {"entity_id": "switch.tomada_tela_1"}))
        contexto = falso.pedidos[0]["messages"][0]["content"][0]["text"]
        self.assertIn("Mapa da casa", contexto)
        self.assertIn("botões do painel", contexto)
        await cer.conversar("c1", "valeu", [LUZ])
        self.assertNotIn("Mapa da casa", falso.pedidos[3]["messages"][-1]["content"][0]["text"])  # só quando muda


class TestOpcaoEPrompt(unittest.TestCase):
    def test_opcao(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "options.json"
            p.write_text("{}")
            self.assertTrue(carregar(p).mapa_da_casa)
            p.write_text('{"mapa_da_casa": false}')
            self.assertFalse(carregar(p).mapa_da_casa)

    def test_prompt(self) -> None:
        s = montar_sistema("walter")
        for trecho in ("mapa_buscar", "atalho_executar", "servico_chamar", "search_query", "sempre pedem confirmação"):
            self.assertIn(trecho, s)


if __name__ == "__main__":
    unittest.main()
