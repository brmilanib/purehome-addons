"""Calibragem de 24/12 (pedidos de 23/12): preferência pessoal de outro assunto não tira o atalho de quem fala.

Em 23/12, 7 de 9 pedidos foram pelo Claude. Os dois que foram rápidos ("Coloca o ar em 24/25 graus") vieram do
aparelho de voz, sem pessoa; pelo app, "Ligar diretoria." (frase decorada em 11/12) foi pelo caminho lento, porque
qualquer preferência pessoal gravada ("prefere respostas curtas") tirava o atalho. Frases como foram ouvidas.

Rodar (na pasta purehome_agent/tests):  python3 -m unittest discover -s . -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter.aprender import preferencia_do_pedido as rel  # noqa: E402
from agent.walter.cerebro import Cerebro, Resposta  # noqa: E402
from agent.walter.rapido import Rapido  # noqa: E402
from test_rapido import CTX, FERR, ModeloFalso, decisao  # noqa: E402
from test_walter import Base, msg, texto  # noqa: E402


class TestPreferenciaDoPedido(unittest.TestCase):
    def test_outro_assunto_nao_tira_o_atalho(self) -> None:
        jeito = "Prefere respostas curtas e diretas, no máximo duas frases."
        for pedido in ("Ligar diretoria.", "Coloca o ar em 24 graus.", "Desligar backlight."):
            self.assertFalse(rel(jeito, pedido), pedido)
        self.assertFalse(rel("Gosta do escritório a 23 graus.", "Desligar backlight."))

    def test_mesmo_assunto_tira(self) -> None:
        self.assertTrue(rel("Comigo é só o abajur", "acende a luz do escritório"))
        self.assertTrue(rel("Gosta do escritório a 23 graus.", "Coloca o ar em 24 graus."))
        self.assertTrue(rel("Não liga os ventiladores.", "liga o ventilador"))

    def test_portao_loja_tudo_e_lugar_inteiro_sempre_com_o_claude(self) -> None:
        curta = "Prefere respostas curtas."
        for pedido in ("Fechar loja.", "Desligar diretoria inteira. Estou indo embora.", "abre o portão",
                       "desliga tudo", "fecha a porta de rolo", "Desliga a diretoria toda.", "desliga todas as luzes",
                       "desarma o alarme", "destrava a porta"):
            self.assertTrue(rel(curta, pedido), pedido)
        self.assertTrue(rel("Pediu para sempre confirmar antes de abrir a porta de rolo.", "abre a loja"))

    def test_aparelho_que_fica_aceso_e_pedido_de_desligar(self) -> None:
        # revisão: "o backlight fica aceso" não tem palavra em comum com "Desligar diretoria.", mas o script apaga tudo
        self.assertTrue(rel("O backlight fica sempre aceso.", "Desligar diretoria."))
        self.assertFalse(rel("O backlight fica sempre aceso.", "Coloca o ar em 25 graus."))


class TestAtalhoDeQuemTemCadastro(Base):
    def _tem(self, pessoa_id: int | None, comando: str, qualquer: bool = False) -> bool:
        s = SimpleNamespace(quem=SimpleNamespace(pessoa_id=pessoa_id, dispositivo="app"), comando=comando,
                            conversa_id="c1")
        return Cerebro._tem_combinado_pessoal(SimpleNamespace(banco=self.banco, ultimos={}), s, qualquer)

    async def test_ligar_diretoria_volta_ao_atalho(self) -> None:
        p = self.banco.salvar_pessoa("Fulana")
        self.banco.lembrar("Prefere respostas curtas e diretas.", "preferencia", pessoa_id=p.id)
        self.assertFalse(self._tem(p.id, "Ligar diretoria."))
        self.assertFalse(self._tem(p.id, "Coloca o ar em 25 graus."))
        # a frase resolvida pelo Claude para quem tem preferência pessoal não vira frase decorada da casa
        self.assertTrue(self._tem(p.id, "Ligar diretoria.", qualquer=True))

    async def test_preferencia_do_assunto_e_gatilho_pessoal_continuam_tirando(self) -> None:
        p = self.banco.salvar_pessoa("Fulana")
        self.banco.lembrar("Comigo o ar fica em 23 graus.", "preferencia", pessoa_id=p.id)
        self.assertTrue(self._tem(p.id, "Coloca o ar em 25 graus."))
        q = self.banco.salvar_pessoa("Beltrano")
        self.banco.lembrar('Quando eu disser "cheguei": liga a sala', "gatilho", pessoa_id=q.id)
        self.assertTrue(self._tem(q.id, "Ligar diretoria."))

    async def test_preferencia_antiga_tambem_vale(self) -> None:
        p = self.banco.salvar_pessoa("Fulana")
        for i in range(60):  # passa do limite de 50 de combinados(): a preferência é a 61ª
            self.banco.lembrar(f"Quando alguém disser frase {i}: liga a luz {i}", "gatilho")
        self.banco.lembrar("Comigo é só o abajur.", "preferencia", pessoa_id=p.id)
        self.assertTrue(self._tem(p.id, "acende a luz do escritório"))

    async def test_continuacao_herda_o_assunto(self) -> None:
        p = self.banco.salvar_pessoa("Fulana")
        self.banco.lembrar("Comigo é só o abajur.", "preferencia", pessoa_id=p.id)
        self.assertFalse(self._tem(p.id, "agora a da sala"))
        s = SimpleNamespace(quem=SimpleNamespace(pessoa_id=p.id, dispositivo="app"), comando="agora a da sala",
                            conversa_id="c1")
        cer = SimpleNamespace(banco=self.banco, ultimos={"app": ("acende a luz do escritório", "Pronto.", 1e18)})
        self.assertTrue(Cerebro._tem_combinado_pessoal(cer, s))

    async def test_sem_pessoa_nada_muda(self) -> None:
        self.assertFalse(self._tem(None, "Ligar diretoria."))



class TestCombinadoDaCasaNoAtalho(Base):
    """Revisão da memória (24/12): a tabela da casa e o volume conferiam o combinado da casa ("quando alguém disser
    X"), o atalho do modelo rápido não; ele cumpria só uma parte e ainda decorava a frase pela metade."""

    async def test_frase_de_combinado_da_casa_vai_ao_claude(self) -> None:
        self.banco.lembrar('Quando alguém disser "boa noite": acende o escritório e desliga a TV da recepção', "gatilho")
        cer, _ = await self.cerebro([msg([texto("Boa noite! Fiz o combinado.")])])
        modelo = ModeloFalso([decisao("intent__HassTurnOn", {"name": "Escritório"})])
        cer.rapido = Rapido(modelo)
        r = await cer.conversar("c1", "boa noite", FERR, CTX)
        self.assertIsInstance(r, Resposta)
        self.assertEqual(modelo.pedidos, [])  # o modelo rápido nem foi consultado
        self.assertEqual(dict(cer.rapido.frases), {})


if __name__ == "__main__":
    unittest.main()
