"""Vigia de câmera (1.10.0): movimento que fica -> uma consulta à IA -> aviso nos satélites e celulares.

Rodar (na pasta purehome_agent):  python -m unittest tests.test_vigia -v
"""
from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter import vigia  # noqa: E402
from agent.walter.ha import HAErro  # noqa: E402


def jpeg(pessoa: bool = False, brilho: int = 90) -> bytes:
    img = np.full((240, 320), brilho, dtype=np.uint8)
    if pessoa:
        img[60:220, 120:180] = 230  # um "vulto" claro no meio da imagem
    saida = io.BytesIO()
    Image.fromarray(img).save(saida, format="JPEG")
    return saida.getvalue()


class TestDetector(unittest.TestCase):
    def test_parado_conta_o_tempo_e_vazio_zera(self) -> None:
        d = vigia.Detector()
        self.assertEqual(d.ver(vigia.quadro(jpeg()), 0), 0)
        for t in range(2, 50, 2):
            dur = d.ver(vigia.quadro(jpeg(pessoa=True)), t)
        self.assertGreaterEqual(dur, 45)  # quem fica parado continua aparecendo apesar do fundo se adaptar
        for t in range(50, 80, 2):
            dur = d.ver(vigia.quadro(jpeg()), t)
        self.assertEqual(dur, 0)

    def test_troca_de_luz_nao_e_pessoa(self) -> None:
        d = vigia.Detector()
        d.ver(vigia.quadro(jpeg(brilho=60)), 0)
        self.assertEqual(d.ver(vigia.quadro(jpeg(brilho=200)), 2), 0)
        self.assertEqual(d.ver(vigia.quadro(jpeg(brilho=200)), 4), 0)

    def test_area(self) -> None:
        self.assertEqual(vigia.area("15,20,65,95"), (15, 20, 65, 95))
        self.assertIsNone(vigia.area(""))
        self.assertIsNone(vigia.area("70,20,65,95"))
        self.assertIsNone(vigia.area("a,b"))
        q = vigia.quadro(jpeg(pessoa=True), (37.5, 25, 56.25, 91))  # só o vulto
        self.assertGreater(float(q.mean()), 200)


class HAFalso:
    def __init__(self, fotos: list[bytes], resposta_ia: str) -> None:
        self.fotos, self.resposta_ia = fotos, resposta_ia
        self.chamadas: list[tuple[str, str, dict[str, Any]]] = []

    async def imagem(self, entity_id: str) -> bytes:
        if not self.fotos:
            raise HAErro("acabou")
        return self.fotos.pop(0)

    async def estados(self) -> list[dict[str, Any]]:
        return [{"entity_id": "assist_satellite.walter_mac_mini"}, {"entity_id": "light.sala"}]

    async def servico(self, dominio: str, servico: str, dados: dict[str, Any], resposta: bool = False) -> Any:
        self.chamadas.append((dominio, servico, dados))
        if dominio == "ai_task":
            return {"service_response": {"data": self.resposta_ia}}
        return []


class Fim(Exception):
    pass


async def rodar(ha: HAFalso, passos: int) -> None:
    relogio = [0.0]

    async def dormir(s: float) -> None:
        relogio[0] += max(s, 2.0)
        if relogio[0] > passos * 2:
            raise Fim

    try:
        await vigia.vigiar(ha, "camera.portaozinho", "portãozinho", 30, notificar=["mobile_app_iphone"],
                           agora=lambda: relogio[0], dormir=dormir)
    except Fim:
        pass


class TestVigiar(unittest.IsolatedAsyncioTestCase):
    async def test_pessoa_parada_avisa_uma_vez(self) -> None:
        ha = HAFalso([jpeg()] + [jpeg(pessoa=True)] * 40, "SIM. Uma mulher de blusa vermelha perto do portão.")
        await rodar(ha, 40)
        ia = [c for c in ha.chamadas if c[0] == "ai_task"]
        self.assertEqual(len(ia), 1)  # depois do aviso, pausa: não pergunta de novo
        self.assertEqual(ia[0][2]["attachments"][0]["media_content_id"], "media-source://camera/camera.portaozinho")
        anuncio = next(c for c in ha.chamadas if c[:2] == ("assist_satellite", "announce"))
        self.assertEqual(anuncio[2]["entity_id"], ["assist_satellite.walter_mac_mini"])
        self.assertIn("portãozinho", anuncio[2]["message"])
        self.assertIn("blusa vermelha", anuncio[2]["message"])
        self.assertIn(("notify", "mobile_app_iphone"), [c[:2] for c in ha.chamadas])

    async def test_ia_diz_que_nao_e_ninguem_nao_avisa(self) -> None:
        ha = HAFalso([jpeg()] + [jpeg(pessoa=True)] * 40, "NAO. Só carros passando na rua.")
        await rodar(ha, 40)
        self.assertEqual(len([c for c in ha.chamadas if c[0] == "ai_task"]), 1)
        self.assertFalse([c for c in ha.chamadas if c[0] in ("assist_satellite", "notify")])

    async def test_sem_opcao_usa_a_primeira_ia_do_ha(self) -> None:
        class ComIA(HAFalso):
            async def estados(self) -> list[dict[str, Any]]:
                return [*await super().estados(), {"entity_id": "ai_task.claude_ai_task"}]

        ha = ComIA([jpeg()] + [jpeg(pessoa=True)] * 40, "NAO")
        with self.assertLogs("purehome.walter", "INFO") as logs:
            await rodar(ha, 40)
        ia = [c for c in ha.chamadas if c[0] == "ai_task"]
        self.assertEqual(ia[0][2]["entity_id"], "ai_task.claude_ai_task")
        self.assertTrue(any("a IA disse: NAO" in m for m in logs.output))

    async def test_cena_parada_nunca_chama_a_ia(self) -> None:
        ha = HAFalso([jpeg()] * 40, "SIM")
        await rodar(ha, 40)
        self.assertEqual(ha.chamadas, [])


if __name__ == "__main__":
    unittest.main()
