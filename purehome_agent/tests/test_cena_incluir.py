"""Incluir um aparelho numa cena por voz (1.16.19): "quando eu fechar a loja, desliga o backlight junto".

Em 14/12 o Walter só anotou isso na memória; o script "Fechar loja" (botão do painel, caminho rápido) continuou sem o
backlight. Agora o passo entra no próprio script, com backup da versão anterior. Nomes inventados.

Rodar (na pasta purehome_agent):  python -m unittest tests.test_cena_incluir -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter.banco import Banco  # noqa: E402
from agent.walter.conhecer import Quem  # noqa: E402
from agent.walter.ferramentas import DEFINICOES, Ferramentas  # noqa: E402
from agent.walter.ha import ListaCompras  # noqa: E402
from agent.walter.mapa import Entidade, Mapa  # noqa: E402

ADMIN = Quem(ha_user_id="u1", ha_admin=True)
COMUM = Quem(ha_user_id="u2", ha_admin=False)


def ent(eid: str, nome: str) -> Entidade:
    return Entidade(eid, nome, "Loja", nome, [], "off", True)


class HA:
    def __init__(self) -> None:
        self.scripts: dict[str, dict[str, Any]] = {"fechar_loja": {"alias": "Fechar loja", "sequence": [
            {"action": "homeassistant.turn_off", "target": {"entity_id": "switch.letreiro"}}]}}
        self.salvos: list[tuple[str, dict[str, Any]]] = []

    async def estado(self, entity_id: str) -> dict[str, Any] | None:
        return {"attributes": {"id": entity_id.split(".", 1)[1]}} if entity_id.startswith("script.") else None

    async def ler_script(self, object_id: str) -> dict[str, Any] | None:
        c = self.scripts.get(object_id)
        return json.loads(json.dumps(c)) if c else None

    async def salvar_script(self, object_id: str, config: dict[str, Any]) -> Any:
        self.salvos.append((object_id, config))
        self.scripts[object_id] = config


class MapaFalso:
    def __init__(self) -> None:
        self.ha = HA()
        self.ws_factory = None
        self.mapa = Mapa(areas=["Loja"], entidades={e.entity_id: e for e in (
            ent("light.backlight", "Backlight"), ent("switch.letreiro", "Letreiro"),
            ent("cover.portao", "Portão"), ent("switch.portao_pedestres", "Portão de pedestres"),
        )})

    async def atualizar(self, forcar: bool = False) -> Mapa:
        return self.mapa


class TestCenaIncluir(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["PUREHOME_DATA"] = self.tmp.name
        self.banco = Banco(Path(self.tmp.name) / "w.db")
        self.mapa = MapaFalso()
        self.ferr = Ferramentas(self.banco, ListaCompras(self.mapa.ha), mapa=self.mapa)  # type: ignore[arg-type]

    async def asyncTearDown(self) -> None:
        os.environ.pop("PUREHOME_DATA", None)
        self.tmp.cleanup()

    async def incluir(self, eid: str, quem: Quem = ADMIN, acao: str = "desligar") -> str:
        r, erro = await self.ferr.executar("cena_incluir", {"script": "script.fechar_loja", "entity_id": eid,
                                                           "acao": acao}, quem)
        self.assertFalse(erro, r)
        return r

    async def test_inclui_no_fim_com_backup_e_memoria(self) -> None:
        r = await self.incluir("light.backlight")
        self.assertIn("Feito", r)
        _, config = self.mapa.ha.salvos[-1]
        self.assertEqual(config["sequence"][-1], {"action": "homeassistant.turn_off",
                                                  "target": {"entity_id": "light.backlight"}, "continue_on_error": True})
        self.assertEqual(len(config["sequence"]), 2)
        backups = list((Path(self.tmp.name) / "cenas_antes").glob("fechar_loja-*.json"))
        self.assertEqual(len(backups), 1)
        self.assertNotIn("backlight", backups[0].read_text())
        self.assertTrue(any("Backlight" in m.texto for m in self.banco.buscar(limite=10)))
        self.assertEqual([m.categoria for m in self.banco.mudancas()], ["mudanca"])  # memória fixa (1.16.23)

    async def test_ja_esta_na_cena_nao_duplica(self) -> None:
        r = await self.incluir("switch.letreiro")
        self.assertIn("já faz parte", r)
        self.assertEqual(self.mapa.ha.salvos, [])

    async def test_portao_nunca(self) -> None:
        for eid in ("cover.portao", "switch.portao_pedestres"):
            r = await self.incluir(eid, acao="ligar")
            self.assertIn("não pode", r)
        self.assertEqual(self.mapa.ha.salvos, [])

    async def test_so_administrador(self) -> None:
        r = await self.incluir("light.backlight", COMUM)
        self.assertIn("administrador", r)
        self.assertEqual(self.mapa.ha.salvos, [])

    def test_ferramenta_definida(self) -> None:
        self.assertIn("cena_incluir", {d["name"] for d in DEFINICOES})


if __name__ == "__main__":
    unittest.main()
