"""Custo de cada pedido (1.16.28): o diário que vai ao Portal leva o custo em dólar das chamadas ao modelo.

Rodar (na pasta purehome_agent):  python -m unittest tests.test_custo -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter.cerebro import PedidoFerramentas, custo_usd  # noqa: E402
from test_walter import LUZ, Base, msg, texto, uso  # noqa: E402


class TestCusto(Base):
    def test_conta(self) -> None:
        # Sonnet: 1M de entrada (US$ 2) + 100 mil de saída (US$ 1) + 1M lido do cache (US$ 0,10) + 2 buscas
        self.assertAlmostEqual(custo_usd("claude-sonnet-5-5", 1_000_000, 100_000, 1_000_000, 0, 2), 3.12)
        self.assertIsNone(custo_usd("modelo-desconhecido", 10, 10))
        # gravação de 1 hora custa o dobro da entrada (Sonnet: US$ 4 por milhão); a de 5 minutos, 1,25x
        self.assertAlmostEqual(custo_usd("claude-sonnet-5-5", 0, 0, 0, 1_000_000, 0, 1_000_000), 4.0)

    async def test_soma_as_rodadas_do_pedido_e_zera_no_proximo(self) -> None:
        cer, _ = await self.cerebro([
            msg([uso("t1", "HassTurnOn", {"name": "escritório"})], "tool_use"),
            msg([texto("Pronto.")]),
            msg([texto("Oi.")]),
        ])
        r = await cer.conversar("c1", "liga o escritório", [LUZ])
        assert isinstance(r, PedidoFerramentas)
        await cer.continuar(r.rodada, [{"id": "t1", "conteudo": {"ok": True}, "erro": False}])
        await cer.conversar("c2", "oi", [])
        uma = custo_usd("claude-haiku-5-5", 100, 20, 80)
        self.assertAlmostEqual(cer.diario[0]["custo"], round(2 * uma, 5))  # duas chamadas no mesmo pedido
        self.assertAlmostEqual(cer.diario[1]["custo"], round(uma, 5))


if __name__ == "__main__":
    unittest.main()
