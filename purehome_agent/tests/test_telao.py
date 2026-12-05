"""Testes da 1.4.3: telão atrás de tomada com botão de YouTube que chama um script, e cômodo pelo painel.

Caso (nomes inventados): o botão "YouTube" do painel chama script.telao_youtube (liga a tomada do telão e abre o
YouTube na Fire TV, que fica indisponível com a tomada desligada). Outras TVs do cômodo só têm o YouTube na lista de
fontes. Vários LEDs e interruptores não têm cômodo no HA, mas estão na vista "Estúdio" do painel.

Rodar (na pasta purehome_agent):  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter.conhecer import Quem  # noqa: E402
from agent.walter.ferramentas import Ferramentas  # noqa: E402
from agent.walter.ha import ListaCompras  # noqa: E402
from agent.walter.mapa import MapaCasa, vistas_das_entidades  # noqa: E402
from agent.walter.persona import montar_sistema  # noqa: E402
from test_walter import Base, HAFalso  # noqa: E402

PAINEL = {"views": [
    {"title": "Estúdio", "path": "estudio", "cards": [
        {"type": "grid", "cards": [
            {"type": "button", "name": "YouTube", "icon": "mdi:youtube",
             "tap_action": {"action": "perform-action", "perform_action": "script.turn_on",
                            "target": {"entity_id": "script.telao_youtube"}}},
            {"type": "button", "name": "Telão", "entity": "switch.telao_tomada", "tap_action": {"action": "toggle"}},
        ]},
        {"type": "entities", "title": "Luzes", "entities": [
            "switch.led_mesa_a", {"entity": "switch.painel_2x2_switch_1"}, {"entity": "switch.bomba_agua"}]},
    ]},
    {"title": "Cozinha", "path": "cozinha", "cards": [{"type": "light", "entity": "light.spot_cozinha"}]},
]}
AREAS = [{"area_id": "estudio", "name": "Estúdio"}, {"area_id": "cozinha", "name": "Cozinha"}]
APARELHOS = [
    {"id": "d_fire", "name": "Fire TV estúdio", "area_id": "estudio"},
    {"id": "d_tv", "name": "TV estúdio", "area_id": "estudio"},
    {"id": "d_telao", "name": "Telão"},
    {"id": "d_2x2", "name": "Painel 2x2"},
]
REGISTRO = [
    {"entity_id": "media_player.fire_tv_estudio", "device_id": "d_fire"},
    {"entity_id": "media_player.tv_estudio", "device_id": "d_tv"},
    {"entity_id": "switch.telao_tomada", "device_id": "d_telao", "original_name": "Tomada"},
    {"entity_id": "script.telao_youtube", "original_name": "Telão YouTube"},
    {"entity_id": "switch.led_mesa_a", "original_name": "LED mesa A"},
    {"entity_id": "switch.led_mesa_b", "area_id": "estudio", "original_name": "LED mesa B"},
    {"entity_id": "switch.painel_2x2_switch_1", "device_id": "d_2x2", "original_name": "Home cinema"},
    {"entity_id": "switch.bomba_agua", "original_name": "Bomba"},
    {"entity_id": "light.spot_cozinha", "area_id": "cozinha", "original_name": "Spot"},
    {"entity_id": "switch.led_varanda", "original_name": "LED varanda"},
]
ESTADOS = [
    {"entity_id": "media_player.fire_tv_estudio", "state": "unavailable", "attributes": {"friendly_name": "Fire TV estúdio"}},
    {"entity_id": "media_player.tv_estudio", "state": "on",
     "attributes": {"friendly_name": "TV estúdio", "source_list": ["HDMI 1", "YouTube"]}},
    {"entity_id": "switch.telao_tomada", "state": "off", "attributes": {"friendly_name": "Telão Tomada"}},
    {"entity_id": "script.telao_youtube", "state": "off", "attributes": {"friendly_name": "Telão YouTube"}},
    {"entity_id": "switch.led_mesa_a", "state": "off", "attributes": {"friendly_name": "LED mesa A"}},
    {"entity_id": "switch.led_mesa_b", "state": "on", "attributes": {"friendly_name": "LED mesa B"}},
    {"entity_id": "switch.painel_2x2_switch_1", "state": "on", "attributes": {"friendly_name": "Home cinema"}},
    {"entity_id": "switch.bomba_agua", "state": "off", "attributes": {"friendly_name": "Bomba"}},
    {"entity_id": "light.spot_cozinha", "state": "on", "attributes": {"friendly_name": "Spot"}},
    {"entity_id": "switch.led_varanda", "state": "on", "attributes": {"friendly_name": "LED varanda"}},
]


class WS:
    async def __aenter__(self) -> "WS":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None

    async def call(self, tipo: str, **dados: Any) -> Any:
        return {
            "config/area_registry/list": AREAS, "config/device_registry/list": APARELHOS,
            "config/entity_registry/list": REGISTRO, "config/entity_registry/get_entries": {},
            "homeassistant/expose_entity/list": {"exposed_entities": {}},
            "lovelace/dashboards/list": [{"url_path": "casa", "title": "Casa"}],
        }.get(tipo) if tipo != "lovelace/config" else (PAINEL if dados.get("url_path") == "casa" else None)


class TestTelao(Base):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.ha = HAFalso(copy.deepcopy(ESTADOS))
        self.mapa = MapaCasa(self.ha, lambda: WS())
        self.ferr = Ferramentas(self.banco, ListaCompras(self.ha), mapa=self.mapa)
        await self.mapa.atualizar()

    def test_vistas(self) -> None:
        v = vistas_das_entidades(PAINEL)
        self.assertEqual(v["switch.led_mesa_a"], ["Estúdio"])
        self.assertEqual(v["switch.painel_2x2_switch_1"], ["Estúdio"])
        self.assertEqual(v["script.telao_youtube"], ["Estúdio"])
        self.assertEqual(v["light.spot_cozinha"], ["Cozinha"])

    def test_comodo_pelo_painel(self) -> None:
        e = self.mapa.mapa.entidades
        self.assertEqual((e["switch.led_mesa_a"].area, e["switch.led_mesa_a"].comodo_pelo_painel), ("Estúdio", True))
        self.assertEqual((e["switch.led_mesa_b"].area, e["switch.led_mesa_b"].comodo_pelo_painel), ("Estúdio", False))
        self.assertEqual(e["switch.led_varanda"].area, "")  # não está em vista nenhuma: continua sem cômodo
        yt = next(a for a in self.mapa.mapa.atalhos.values() if a.nome == "YouTube")
        self.assertEqual(yt.area, "Estúdio")

    def test_youtube_preferido_e_o_botao_do_script(self) -> None:
        onde = self.mapa.onde_tem_youtube()
        preferidos = [o for o in onde if "(preferido" in o]
        self.assertEqual(len(preferidos), 1, onde)  # um só: vai direto, sem perguntar
        self.assertIn("botão 'YouTube'", preferidos[0])
        self.assertIn("script.turn_on script.telao_youtube", preferidos[0])
        self.assertIn("— Estúdio", preferidos[0])
        self.assertIn("só pela fonte YouTube", onde[-1])
        self.assertIn("Onde tem YouTube", self.mapa.resumo())

    def test_script_de_youtube_sem_botao_tambem_conta(self) -> None:
        self.mapa.mapa.atalhos = {}
        onde = self.mapa.onde_tem_youtube()
        self.assertIn("script 'Telão YouTube'", onde[0])
        self.assertIn("(preferido", onde[0])

    async def test_luzes_do_estudio(self) -> None:
        self.ha.entidades[4]["state"] = "on"  # LED mesa A ligou depois da leitura do mapa
        r, erro = await self.ferr.executar("luzes_comodo", {"comodo": "estúdio"}, Quem())
        self.assertFalse(erro, r)
        d = json.loads(r)
        leds = {x["entity_id"]: x for x in d["leds"]}
        self.assertEqual(set(leds), {"switch.led_mesa_a", "switch.led_mesa_b"})
        self.assertEqual(leds["switch.led_mesa_a"]["estado"], "on")  # lido na hora, não o do mapa
        self.assertTrue(leds["switch.led_mesa_a"]["comodo_pelo_painel"])
        self.assertEqual([x["entity_id"] for x in d["outras_luzes"]], ["switch.painel_2x2_switch_1"])
        self.assertEqual([x["entity_id"] for x in d["outros_interruptores"]], ["switch.bomba_agua"])
        self.assertEqual([x["entity_id"] for x in d["leds_sem_comodo_no_ha"]], ["switch.led_varanda"])
        self.assertNotIn("switch.telao_tomada", r)  # tomada não é luz

    def test_script_de_youtube_confere_a_tv_certa(self) -> None:
        from agent.walter.acoes import Acoes, Passo
        ac = Acoes(self.mapa)
        p = Passo("script", "turn_on", {"entity_id": "script.telao_youtube"}, "script.turn_on")
        self.assertEqual(ac._alvo_youtube(p), ("media_player.fire_tv_estudio", "com.amazon.firetv.youtube"))
        luz = Passo("switch", "turn_on", {"entity_id": "switch.led_mesa_a"}, "switch.turn_on")
        self.assertIsNone(ac._alvo_youtube(luz))

    def test_prompt(self) -> None:
        s = montar_sistema("walter")
        for trecho in ("use esse mesmo com o aparelho indisponível", "leds_sem_comodo_no_ha",
                       "nunca diga que \"só tal luz está ligada\""):
            self.assertIn(trecho, s)


if __name__ == "__main__":
    unittest.main()
