"""Ensinar por voz que um aparelho é luz de um cômodo (1.16.14): "o lustre faz parte das luzes do administrativo".

Em 12/12 "acende as luzes do administrativo" deixou o lustre apagado: ele era interruptor e estava no cômodo errado.
A ferramenta grava o cômodo e mostra o interruptor como luz no Home Assistant. Nomes inventados.

Rodar (na pasta purehome_agent):  python -m unittest tests.test_luz_comodo -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter.conhecer import Quem  # noqa: E402
from agent.walter.ferramentas import DEFINICOES, Ferramentas  # noqa: E402
from agent.walter.ha import ListaCompras  # noqa: E402
from agent.walter.mapa import Entidade, Mapa  # noqa: E402

ADMIN = Quem(ha_user_id="u1", ha_admin=True)
COMUM = Quem(ha_user_id="u2", ha_admin=False)


def ent(eid: str, nome: str, area: str) -> Entidade:
    return Entidade(eid, nome, area, nome, [], "off", True)


class HA:
    def __init__(self) -> None:
        self.como_luz: list[str] = []

    async def mostrar_como_luz(self, entity_id: str) -> str:
        self.como_luz.append(entity_id)
        return "entrada-" + entity_id


class WS:
    def __init__(self, chamadas: list[tuple[str, dict[str, Any]]]) -> None:
        self.chamadas = chamadas

    async def __aenter__(self) -> "WS":
        return self

    async def __aexit__(self, *a: Any) -> None:
        return None

    async def call(self, tipo: str, **dados: Any) -> Any:
        self.chamadas.append((tipo, dados))
        if tipo == "config/area_registry/list":
            return [{"area_id": "loja", "name": "Loja"}, {"area_id": "adm", "name": "Administrativo"}]
        if tipo == "config/entity_registry/list":  # as luzes que o "mostrar como luz" criou; nascem sem cômodo
            return [{"entity_id": "light.backlight_tomada", "area_id": None,
                     "config_entry_id": "entrada-switch.backlight_socket_1"},
                    {"entity_id": "light.outra", "area_id": None, "config_entry_id": "entrada-x"}]
        return {}


from agent.walter.banco import Banco  # noqa: E402


class MapaFalso:
    def __init__(self) -> None:
        self.ha = HA()
        self.chamadas: list[tuple[str, dict[str, Any]]] = []
        self.ws_factory = lambda: WS(self.chamadas)
        self.atualizou = 0
        self.mapa = Mapa(areas=["Loja", "Administrativo"], entidades={e.entity_id: e for e in (
            ent("switch.lustre", "Lustre", "Loja"),
            ent("light.pendente", "Pendente", "Loja"),
            ent("switch.spot", "Spot", "Administrativo"),
            ent("switch.portao", "Portão", "Loja"),
            ent("switch.tomada_cafe", "Tomada da cafeteira", "Administrativo"),
            ent("cover.cortina", "Cortina", "Loja"),
            ent("switch.backlight_socket_1", "Backlight Tomada", ""),
        )})

    async def atualizar(self, forcar: bool = False) -> Mapa:
        self.atualizou += 1
        return self.mapa


class TestLuzDoComodo(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.mapa = MapaFalso()
        self.banco = Banco(":memory:")
        self.ferr = Ferramentas(self.banco, ListaCompras(self.mapa.ha), mapa=self.mapa)

    async def marcar(self, eid: str, comodo: str, quem: Quem = ADMIN) -> str:
        r, erro = await self.ferr.executar("luz_do_comodo_marcar", {"entity_id": eid, "comodo": comodo}, quem)
        self.assertFalse(erro)
        return r

    def gravados(self) -> list[dict[str, Any]]:
        return [d for t, d in self.mapa.chamadas if t == "config/entity_registry/update"]

    async def test_interruptor_de_outro_comodo_muda_de_comodo_e_vira_luz(self) -> None:
        r = await self.marcar("switch.lustre", "administrativo")
        self.assertIn("Lustre agora é luz do cômodo Administrativo", r)
        self.assertEqual(self.gravados(), [{"entity_id": "switch.lustre", "area_id": "adm"}])
        self.assertEqual(self.mapa.ha.como_luz, ["switch.lustre"])
        self.assertEqual(self.mapa.atualizou, 1)  # o mapa novo vale já no próximo pedido

    async def test_luz_so_muda_de_comodo(self) -> None:
        await self.marcar("light.pendente", "Administrativo")
        self.assertEqual(self.gravados(), [{"entity_id": "light.pendente", "area_id": "adm"}])
        self.assertEqual(self.mapa.ha.como_luz, [])

    async def test_marcar_fica_na_memoria_fixa(self) -> None:
        await self.marcar("switch.lustre", "Loja")
        self.assertEqual([m.texto for m in self.banco.mudancas()], ["Lustre é luz do cômodo Loja (marcado por voz)."])
        await self.marcar("switch.portao", "Loja")  # recusado: nada novo na memória
        self.assertEqual(len(self.banco.mudancas()), 1)

    async def test_interruptor_ja_no_comodo_so_vira_luz(self) -> None:
        await self.marcar("switch.spot", "administrativo")
        self.assertEqual(self.gravados(), [])
        self.assertEqual(self.mapa.ha.como_luz, ["switch.spot"])

    async def test_portao_tomada_e_cortina_nunca_viram_luz(self) -> None:
        for eid in ("switch.portao", "switch.tomada_cafe", "cover.cortina"):
            r = await self.marcar(eid, "Administrativo")
            self.assertNotIn("Feito", r, eid)
        self.assertEqual((self.gravados(), self.mapa.ha.como_luz), ([], []))

    async def test_tomada_com_nome_de_luz_e_sem_comodo_vira_luz(self) -> None:
        r = await self.marcar("switch.backlight_socket_1", "Loja")  # 12/12: o backlight da loja, sem cômodo
        self.assertIn("agora é luz do cômodo Loja", r)
        # o cômodo vai no interruptor E na luz criada por cima dele (12/12: a luz nasceu sem cômodo); nunca em outra luz
        self.assertEqual(self.gravados(), [{"entity_id": "switch.backlight_socket_1", "area_id": "loja"},
                                           {"entity_id": "light.backlight_tomada", "area_id": "loja"}])
        self.assertEqual(self.mapa.ha.como_luz, ["switch.backlight_socket_1"])

    async def test_so_administrador(self) -> None:
        self.assertIn("administrador", await self.marcar("switch.lustre", "Administrativo", COMUM))
        self.assertIn("administrador", await self.marcar("switch.lustre", "Administrativo", Quem()))  # satélite
        self.assertEqual((self.gravados(), self.mapa.ha.como_luz), ([], []))

    async def test_comodo_ou_aparelho_que_nao_existe(self) -> None:
        self.assertIn("Não existe o cômodo", await self.marcar("switch.lustre", "Varanda"))
        self.assertIn("mapa_buscar", await self.marcar("switch.nao_existe", "Loja"))
        self.assertEqual((self.gravados(), self.mapa.ha.como_luz), ([], []))

    def test_definicao(self) -> None:
        d = next(d for d in DEFINICOES if d["name"] == "luz_do_comodo_marcar")
        self.assertEqual(d["input_schema"]["required"], ["entity_id", "comodo"])

    def test_teto_de_ferramentas_estritas(self) -> None:
        # 12/12: a 20ª ferramenta estrita fez a Anthropic recusar todos os pedidos ("compiled grammar is too large").
        # Os testes usam um modelo de mentira e não pegam isso: ferramenta nova entra sem "strict".
        self.assertLessEqual(sum(1 for d in DEFINICOES if d.get("strict")), 19)
        self.assertNotIn("strict", next(d for d in DEFINICOES if d["name"] == "luz_do_comodo_marcar"))


if __name__ == "__main__":
    unittest.main()
