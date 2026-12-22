"""Testes da 1.7.0: registro dos pedidos que falharam ou foram corrigidos e relatório semanal (arquivo + sensor).
Nomes inventados.

Rodar (na pasta purehome_agent):  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from agent.walter.acoes import Execucao, Passo  # noqa: E402
from agent.walter.cerebro import ENROLEI, NAO_CONSEGUI, PedidoFerramentas  # noqa: E402
from agent.walter.erros import SENSOR, ciclo, e_correcao, relatorio  # noqa: E402
from agent.walter.servidor import criar_app  # noqa: E402
from test_habitos import BaseHabitos  # noqa: E402
from test_walter import Base, _contexto_do_pedido, msg, texto, uso  # noqa: E402


class HAComEstados:
    def __init__(self) -> None:
        self.estados: dict[str, tuple[str, dict[str, Any]]] = {}

    async def definir_estado(self, entity_id: str, estado: str, atributos: dict[str, Any]) -> Any:
        self.estados[entity_id] = (estado, atributos)
        return {}


def _tipos(banco: Any) -> list[str]:
    return [f["tipo"] for f in banco.falhas_desde("2000")]


class TestDetectorCorrecao(unittest.TestCase):
    def test_correcoes(self) -> None:
        for frase in ("Não era isso", "não foi isso que eu pedi", "Walter, você errou", "tá errado", "errado!",
                      "você entendeu errado", "não é esse não", "não pedi isso", "nada a ver",
                      # 19/12, como foram ouvidas
                      "Eu falei pra você desligar o ar-condicionado da loja só.",
                      "Você ligou o ar de novo. É pra desligar o ar-condicionado.",
                      "Falei pra desligar só o ar", "eu te falei pra desligar só a luz", "o ar ligou de novo"):
            self.assertTrue(e_correcao(frase), frase)

    def test_pedidos_comuns(self) -> None:
        for frase in ("liga a luz", "não liga a TV agora", "isso mesmo, obrigado", "não é para desligar o ar?",
                      "fala mais curto", "esquece isso", "liga o ar de novo",
                      "eu falei pra ele ligar a luz", "você ligou o ar?",
                      "Eu pedi pra você me acordar às 7, cancela", "eu falei pra você que amanhã tem visita"):
            self.assertFalse(e_correcao(frase), frase)

    def test_reclamacoes_de_15_12(self) -> None:  # frases como foram ouvidas; nenhuma virou correção no Portal
        for frase in ("Não, eu quero que apague as luzes brancas da loja.", "Meu Deus, ele tá burro.",
                      "Walter, não, eu falei para desligar", "que burro", "você é burro"):
            self.assertTrue(e_correcao(frase), frase)
        for frase in ("Não quero o ar ligado agora.", "Eu quero que apague as luzes brancas.",
                      "liga a luz do burrinho", "não, eu acho que tá bom",
                      "o cachorro é burro"):
            self.assertFalse(e_correcao(frase), frase)
        # depois de uma pergunta do Walter, "Não, eu quero..." é resposta; reclamação continua sendo correção
        self.assertFalse(e_correcao("Não, eu quero ele ligado.", "Quer que eu desligue o ar?"))
        self.assertTrue(e_correcao("Não, eu quero que apague as luzes brancas.", "Já estou acendendo as luzes brancas."))
        self.assertTrue(e_correcao("Meu Deus, ele tá burro.", "Não peguei qual luz. É para apagar o backlight?"))


class TestRegistro(Base):
    async def test_ferramenta_com_erro_e_nao_consegui(self) -> None:
        cer, _ = await self.cerebro([
            msg([uso("t1", "compras_remover", {"itens": []}), uso("t2", "conhecer_salvar",
                {"confirmado": True, "nome": "", "como_chamar": "", "itens": []})], "tool_use"),
            msg([], "max_tokens"), msg([], "max_tokens"),
        ])
        r = await cer.conversar("c1", "salva aí", [])
        self.assertEqual(r.texto, NAO_CONSEGUI)
        falhas = self.banco.falhas_desde("2000")
        self.assertEqual([(f["tipo"], f["ferramenta"]) for f in falhas],
                         [("ferramenta_erro", "conhecer_salvar"), ("nao_conseguiu", "")])
        self.assertEqual(falhas[0]["frase"], "salva aí")

    async def test_erro_de_ferramenta_do_ha(self) -> None:
        cer, _ = await self.cerebro([msg([uso("t1", "HassTurnOn", {"name": "Garagem"})], "tool_use"),
                                     msg([texto("Não achei a garagem.")])])
        r = await cer.conversar("c1", "liga a garagem", [])
        assert isinstance(r, PedidoFerramentas)
        await cer.continuar(r.rodada, [{"id": "t1", "conteudo": "não existe", "erro": True}])
        [f] = self.banco.falhas_desde("2000")
        self.assertEqual((f["tipo"], f["ferramenta"], f["frase"]), ("ferramenta_erro", "HassTurnOn", "liga a garagem"))

    async def test_disse_que_fez_sem_fazer(self) -> None:
        cer, _ = await self.cerebro([msg([texto("Pronto, liguei.")]), msg([texto("Pronto, liguei.")])])
        await cer.conversar("c1", "liga a sala", [])
        self.assertEqual(_tipos(self.banco), ["disse_sem_fazer", "nao_conseguiu"])

    async def test_me_enrolei(self) -> None:
        cer, _ = await self.cerebro([msg([uso(f"t{i}", "compras_ler", {})], "tool_use") for i in range(8)])
        r = await cer.conversar("c1", "lê a lista", [])
        self.assertEqual(r.texto, ENROLEI)
        self.assertEqual(_tipos(self.banco), ["nao_conseguiu"])

    async def test_nao_era_isso_registra_o_pedido_anterior(self) -> None:
        cer, falso = await self.cerebro([msg([texto("Vai um jazz.")]), msg([texto("Desculpe! O que você queria?")]),
                                         msg([texto("Oi.")])])
        disp = {"id": "d1", "nome": "Satélite sala", "area": "Sala"}
        await cer.conversar("c1", "põe uma música", [], dispositivo=disp)
        await cer.conversar("c2", "não era isso", [], dispositivo=disp)  # nova conversa, mesmo satélite
        [f] = self.banco.falhas_desde("2000")
        self.assertEqual((f["tipo"], f["frase"]), ("corrigido", "põe uma música"))
        self.assertIn("resposta: Vai um jazz.", f["detalhe"])
        self.assertIn('pedido anterior ("põe uma música") não saiu como ela queria', _contexto_do_pedido(falso.pedidos[1]))
        await cer.conversar("c3", "não era isso", [], dispositivo={"id": "d2", "nome": "Outro"})  # outro aparelho
        self.assertEqual(len(self.banco.falhas_desde("2000")), 1)

    async def test_resposta_a_pergunta_nao_e_correcao_mas_reclamacao_e(self) -> None:  # casos reais de 15/12
        cer, falso = await self.cerebro([msg([texto("Quer que eu desligue o ar?")]), msg([texto("Combinado.")]),
                                         msg([texto("É para apagar o backlight?")]), msg([texto("Desculpa, o quê?")])])
        disp = {"id": "d1", "nome": "Satélite", "area": "Loja"}
        await cer.conversar("c1", "o ar", [], dispositivo=disp)
        await cer.conversar("c1", "Não, eu quero ele ligado.", [], dispositivo=disp)
        corrigidos = lambda: [f["frase"] for f in self.banco.falhas_desde("2000") if f["tipo"] == "corrigido"]  # noqa: E731
        self.assertEqual(corrigidos(), [])
        await cer.conversar("c2", "Aplica o botão de luz.", [], dispositivo=disp)
        await cer.conversar("c2", "Meu Deus, ele tá burro.", [], dispositivo=disp)
        self.assertEqual(corrigidos(), ["Aplica o botão de luz."])
        self.assertIn('Reclamação não é "sim"', _contexto_do_pedido(falso.pedidos[3]))

    async def test_correcao_velha_nao_conta(self) -> None:
        cer, _ = await self.cerebro([msg([texto("Vai um jazz.")]), msg([texto("Como assim?")])])
        await cer.conversar("c1", "põe uma música", [])
        p, t, q = cer.ultimos["c1"]
        cer.ultimos["c1"] = (p, t, q - 3600)
        await cer.conversar("c1", "não era isso", [])
        self.assertEqual(self.banco.falhas_desde("2000"), [])


class TestSequencia(BaseHabitos):
    async def test_falha_da_sequencia_e_registrada(self) -> None:
        from agent.walter.conhecer import Quem
        quem = Quem(pedido="põe o show no telão")
        await self.ferr.executar("acoes_executar", {"passos": [
            {"atalho_id": "", "dominio": "light", "servico": "turn_off", "entity_id": "light.spot_cozinha",
             "dados_json": "{}"}], "confirmado": False}, quem)
        ex = quem.ultima_sequencia
        self.assertIsNotNone(ex.ao_falhar)
        # o mesmo gancho roda quando a conferência falha (também em segundo plano)
        ex.falhas.append("o YouTube abriu mas não começou a tocar")
        ex.ao_falhar(ex)
        ex2 = Execucao([Passo("light", "turn_on", {"entity_id": "light.x"}, "x")], erro="light.x não ligou")
        ex2.ao_falhar = ex.ao_falhar
        ex2.ao_falhar(ex2)
        falhas = self.banco.falhas_desde("2000")
        self.assertEqual([(f["tipo"], f["frase"]) for f in falhas],
                         [("conferencia_negativa", "põe o show no telão"), ("acao_parou", "põe o show no telão")])
        self.assertIn("não começou a tocar", falhas[0]["detalhe"])


class TestRelatorio(Base):
    def test_conta_por_tipo_e_so_a_semana(self) -> None:
        for _ in range(3):
            self.banco.registrar_falha("ferramenta_erro", "liga a garagem", "não existe", "HassTurnOn")
        self.banco.registrar_falha("corrigido", "põe uma música", "resposta: jazz")
        self.banco.registrar_falha("conferencia_negativa", "põe o show", "não tocou", "acoes_executar")
        with self.banco._lock:
            self.banco._con.execute("UPDATE falhas SET quando = ? WHERE id = 5",
                                    ((datetime.now(timezone.utc) - timedelta(days=9)).isoformat(),))
        r = relatorio(self.banco)
        self.assertEqual(r["falhas"], 4)
        self.assertEqual(r["por_tipo"]["ferramenta_erro"], 3)
        self.assertEqual(r["por_tipo"]["conferencia_negativa"], 0)
        self.assertEqual(r["ferramentas_com_erro"], [{"ferramenta": "HassTurnOn", "vezes": 3}])
        self.assertEqual(r["frases_que_falharam"][0], {"frase": "liga a garagem", "vezes": 3})
        self.assertEqual(r["exemplos"][0]["tipo"], "corrigido")  # o mais recente primeiro

    async def test_ciclo_grava_arquivo_publica_sensor_e_limpa(self) -> None:
        self.banco.registrar_falha("nao_conseguiu", "faz aquilo", "")
        self.banco.registrar_falha("nao_conseguiu", "velho", "")
        with self.banco._lock:
            self.banco._con.execute("UPDATE falhas SET quando = ? WHERE frase = 'velho'",
                                    ((datetime.now(timezone.utc) - timedelta(days=100)).isoformat(),))
        ha = HAComEstados()
        arquivo = Path(self.tmp.name) / "relatorio.json"
        await ciclo(self.banco, ha, arquivo)
        self.assertEqual(len(self.banco.falhas_desde("2000")), 1)  # o de 100 dias saiu
        self.assertEqual(json.loads(arquivo.read_text())["falhas"], 1)
        estado, attrs = ha.estados[SENSOR]
        self.assertEqual(estado, "1")
        self.assertNotIn("exemplos", attrs)  # frases de exemplo ficam só no arquivo
        # na hora seguinte não gera de novo (ainda não fez 7 dias), mas republica o sensor
        self.banco.registrar_falha("nao_conseguiu", "outra", "")
        ha.estados.clear()
        await ciclo(self.banco, ha, arquivo)
        self.assertEqual(ha.estados[SENSOR][0], "1")
        await ciclo(self.banco, ha, arquivo, agora=datetime.now(timezone.utc) + timedelta(days=8))
        self.assertEqual(json.loads(arquivo.read_text())["periodo_dias"], 7)

    async def test_sensor_fora_do_ar_nao_derruba(self) -> None:
        class HAFora:
            async def definir_estado(self, *a: Any) -> Any:
                raise OSError("HA reiniciando")
        rel = await ciclo(self.banco, HAFora(), Path(self.tmp.name) / "r.json")
        self.assertEqual(rel["falhas"], 0)

    async def test_rota_do_relatorio(self) -> None:
        self.banco.registrar_falha("corrigido", "põe uma música", "")
        cer, _ = await self.cerebro([])
        cliente = TestClient(TestServer(criar_app(cer, "segredo")))
        await cliente.start_server()
        self.addAsyncCleanup(cliente.close)
        r = await cliente.get("/v1/relatorio", headers={"Authorization": "Bearer segredo"})
        self.assertEqual(r.status, 200)
        self.assertEqual((await r.json())["por_tipo"]["corrigido"], 1)
        self.assertEqual((await cliente.get("/v1/relatorio")).status, 401)


if __name__ == "__main__":
    unittest.main()
