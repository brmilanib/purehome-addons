"""Casos reais da calibragem de 10/12/2026 (pedidos de 09/12), com a frase como ela foi ouvida."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter.cerebro import sem_palavra_de_ativacao  # noqa: E402
from agent.walter.rapido import Decisao, Rapido, _chave  # noqa: E402
from test_rapido import ModeloFalso  # noqa: E402


class TestAlter(unittest.TestCase):
    def test_walter_mal_ouvido_sai_do_comeco(self) -> None:
        self.assertEqual(sem_palavra_de_ativacao("Alter, fecha o portão de carros."), "fecha o portão de carros.")
        self.assertEqual(sem_palavra_de_ativacao("Alter, abre o portão de garagem."), "abre o portão de garagem.")
        self.assertEqual(sem_palavra_de_ativacao("alterar a cena"), "alterar a cena")  # palavra inteira só


class TestVocativo(unittest.IsolatedAsyncioTestCase):
    def test_mesma_chave(self) -> None:
        base = _chave("Coloca o show no telão", "Diretoria")
        self.assertEqual(_chave("Coloca o show no telão, meu amigo.", "Diretoria"), base)
        self.assertEqual(_chave("Abre o portão, Walter.", ""), _chave("Abre o portão.", ""))
        self.assertNotEqual(_chave("Fecha o portão.", ""), _chave("Abre o portão.", ""))
        self.assertTrue(_chave("Abre o portão do Walter", "").endswith("do walter"))  # nome de aparelho fica

    def test_recusa_antiga_continua_valendo(self) -> None:
        import json
        import tempfile
        arq = Path(tempfile.mkdtemp()) / "frases.json"
        arq.write_text(json.dumps({"frases": {"garagem|abre o portao": {"ferramenta": "script__abrir_portao", "args": {},
                                                                         "falas": ["Pronto."]}},
                                   "recusadas": ["garagem|abre o portao por favor"]}), encoding="utf-8")
        r = Rapido(ModeloFalso([]), arquivo=arq)
        self.assertTrue(r.recusada("Abre o portão, por favor.", "Garagem"))
        self.assertNotIn("garagem|abre o portao", r.frases)  # juntou com a recusa: fica com o Claude

    def test_meu_amigo_nao_e_relativo(self) -> None:
        r = Rapido(ModeloFalso([]))
        self.assertTrue(r.candidato("Coloca o show no telão, meu amigo."))
        self.assertFalse(r.candidato("liga a minha luz"))  # "minha" de dono continua relativo
        self.assertFalse(r.candidato("o portão está fechado, meu amigo?"))  # pergunta continua fora

    async def test_frase_decorada_vale_com_meu_amigo(self) -> None:
        r = Rapido(ModeloFalso([]))
        r.frases[_chave("Coloca o show no telão", "Diretoria")] = Decisao(
            "script__tocar_show_telao", {}, ["Pronto."], 1.0, "memória")
        ferr = [{"name": "script__tocar_show_telao", "input_schema": {"type": "object", "properties": {}}}]
        d = await r.decidir("Coloca o show no telão, meu amigo.", ferr, "", "Diretoria")
        self.assertIsNotNone(d)
        self.assertEqual(d.ferramenta, "script__tocar_show_telao")


if __name__ == "__main__":
    unittest.main()
