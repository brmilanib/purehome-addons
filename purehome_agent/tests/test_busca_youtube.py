"""Busca do YouTube do cartão do telão (1.16.31): a lista vem da página de resultados, sem rede no teste."""
from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path

_ARQ = Path(__file__).resolve().parents[1] / "integracao" / "walter" / "youtube.py"
_spec = importlib.util.spec_from_file_location("walter_youtube", _ARQ)
yt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(yt)


def _pagina(itens: list) -> str:
    dados = {"contents": {"sectionListRenderer": {"contents": [{"itemSectionRenderer": {"contents": itens}}]}}}
    return "<script>var ytInitialData = " + json.dumps(dados) + ";</script>"


def _video(vid: str, titulo: str, canal: str, duracao: str | None) -> dict:
    v = {"videoId": vid, "title": {"runs": [{"text": titulo}]}, "ownerText": {"runs": [{"text": canal}]}}
    if duracao:
        v["lengthText"] = {"simpleText": duracao}
    return {"videoRenderer": v}


class TestBuscaYoutube(unittest.TestCase):
    def test_lista_na_ordem_sem_shorts(self) -> None:
        pagina = _pagina([
            {"reelShelfRenderer": {"items": [{"shortsLockupViewModel": {"videoId": "SHORTxxxxxx"}}]}},
            _video("Abc-_123XYZ", "Henrique e Juliano, ao vivo", "Canal Um", "1:00:06"),
            _video("Abc-_123XYZ", "repetido", "Canal Um", "1:00"),
            _video("SEGUNDOxxxx", "Show", "Canal Dois", None),
            _video("curto", "id inválido", "x", "1:00"),
        ])
        v = yt.videos_da_pagina(pagina)
        self.assertEqual([x["id"] for x in v], ["Abc-_123XYZ", "SEGUNDOxxxx"])
        self.assertEqual(v[0]["titulo"], "Henrique e Juliano, ao vivo")
        self.assertEqual(v[0]["canal"], "Canal Um")
        self.assertEqual((v[0]["duracao"], v[0]["segundos"]), ("1:00:06", 3606))
        self.assertEqual(v[0]["imagem"], "https://i.ytimg.com/vi/Abc-_123XYZ/mqdefault.jpg")
        self.assertIsNone(v[1]["segundos"])  # ao vivo: sem duração

    def test_limite(self) -> None:
        pagina = _pagina([_video(f"video{i:06d}", f"t{i}", "c", "3:00") for i in range(10)])
        self.assertEqual(len(yt.videos_da_pagina(pagina, limite=3)), 3)

    def test_pagina_sem_lista(self) -> None:
        with self.assertRaises(yt.ErroBusca):
            yt.videos_da_pagina("<html>consentimento</html>")
        with self.assertRaises(yt.ErroBusca):
            yt.videos_da_pagina("var ytInitialData = {quebrado")

    def test_pagina_real(self) -> None:
        """A página baixada em 24/12 (se existir no rascunho) rende vídeos com todos os campos."""
        real = Path("/private/tmp/claude-501/s/949242964673/scratchpad/yt/p.html")
        if not real.exists():
            self.skipTest("sem a página real")
        v = yt.videos_da_pagina(real.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(v), 5)
        self.assertTrue(all(x["titulo"] and x["canal"] for x in v))


if __name__ == "__main__":
    unittest.main()
