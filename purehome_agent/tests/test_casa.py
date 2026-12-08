"""Tabela da casa (1.14.0): acha o aparelho sem modelo, pergunta na dúvida, responde o estado.

Rodar (na pasta purehome_agent):  python -m unittest tests.test_casa -v
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent.walter.casa import Casa, listar  # noqa: E402
from agent.walter.cerebro import Resposta  # noqa: E402
from agent.walter.ha import HAErro  # noqa: E402
from agent.walter.mapa import Entidade, Mapa  # noqa: E402
from agent.walter.rapido import Rapido  # noqa: E402
from test_rapido import FERR, ModeloFalso, decisao  # noqa: E402
from test_walter import Base, msg, texto  # noqa: E402


def ent(eid: str, nome: str, comodo: str, exposta: bool = True, apelidos: list[str] | None = None) -> Entidade:
    return Entidade(eid, nome, comodo, "", apelidos or [], "off", exposta)


def mapa_loja() -> Mapa:
    es = [ent("light.frente", "Frente escritório", "Administrativo"), ent("light.meio", "Meio escritório", "Administrativo"),
          ent("switch.led_mesas", "Led mesas de trabalho escritório", "Administrativo"),
          ent("switch.led_bruno", "Led mesa Bruno", "Diretoria", apelidos=["Mesa do Bruno"]),
          ent("switch.led_cozinha", "Led cozinha diretoria", "Diretoria"),
          ent("light.sanca", "Sanca", "Loja"), ent("switch.telao", "Tomada telão", "Loja", apelidos=["telão"]),
          ent("light.luz_sala", "Luz", "Sala"), ent("light.luz_quarto", "Luz", "Quarto"),
          ent("switch.portao", "Portão social", "Garagem"), ent("switch.escondida", "Bomba", "Jardim", exposta=False),
          ent("lock.social", "Social", "Hall")]
    return Mapa({e.entity_id: e for e in es}, {}, ["Administrativo", "Diretoria", "Loja", "Sala", "Quarto", "Garagem",
                                                  "Jardim", "Hall"], time.monotonic())


class HACasa:
    def __init__(self) -> None:
        self.estados_: dict[str, str] = {}
        self.chamadas: list[tuple[str, str, dict[str, Any]]] = []
        self.quebrado = False

    async def estado(self, entity_id: str) -> dict[str, Any] | None:
        return {"state": self.estados_.get(entity_id, "off")}

    async def servico(self, dominio: str, servico: str, dados: dict[str, Any], resposta: bool = False) -> Any:
        if self.quebrado:
            raise HAErro("fora")
        self.chamadas.append((dominio, servico, dados))
        for i in dados["entity_id"]:
            self.estados_[i] = "on" if servico == "turn_on" else "off"


class MapaFalso:
    def __init__(self, ha: HACasa) -> None:
        self.mapa, self.ha = mapa_loja(), ha

    async def atualizar(self, forcar: bool = False) -> Mapa:
        return self.mapa

    def resumo(self) -> str:
        return ""

    def decidir_youtube(self, *_a: Any) -> None:
        return None

    def decidir_volume(self, *_a: Any) -> None:
        return None

    def comodo_citado(self, _t: str) -> str:
        return ""


class TestBusca(Base):
    def casa(self) -> Casa:
        c = Casa()
        c.atualizar(mapa_loja())
        return c

    def nomes(self, frase: str, comodo: str = "") -> list[str]:
        b = self.casa().buscar(frase, comodo)
        return [a.entity_id for a in b.achados] if b else ["(não é comando)"]

    async def test_um_aparelho_pelo_nome_apelido_ou_parte_do_nome(self) -> None:
        self.assertEqual(self.nomes("liga a sanca"), ["light.sanca"])
        self.assertEqual(self.nomes("Walter, por favor acende a sanca."), ["light.sanca"])
        self.assertEqual(self.nomes("desliga o led das mesas de trabalho"), ["switch.led_mesas"])
        self.assertEqual(self.nomes("liga o led da mesa do Bruno"), ["switch.led_bruno"])
        self.assertEqual(self.nomes("liga o telão"), ["switch.telao"])
        b = self.casa().buscar("apaga a mesa do brunu")  # erro de transcrição: acha, mas marca para confirmar
        self.assertEqual(([a.entity_id for a in b.achados], b.aproximado), (["switch.led_bruno"], True))
        self.assertFalse(self.casa().buscar("apaga a mesa do bruno").aproximado)

    async def test_duvida_devolve_as_opcoes_e_o_comodo_desempata(self) -> None:
        self.assertEqual(len(self.nomes("liga o led")), 3)
        self.assertEqual(self.nomes("liga o led da diretoria"), ["switch.led_bruno", "switch.led_cozinha"])
        self.assertEqual(self.nomes("acende a luz do quarto"), ["light.luz_quarto"])
        self.assertEqual(self.nomes("acende a luz", "Sala"), ["light.luz_sala"])  # a única luz do cômodo do satélite
        self.assertTrue(self.casa().buscar("acende a luz").grupo)                  # sem cômodo: conjunto
        self.assertTrue(self.casa().buscar("acende a luz", "Administrativo").grupo)  # várias luzes no cômodo

    async def test_conjunto_e_o_que_nao_esta_exposto_ficam_de_fora(self) -> None:
        b = self.casa().buscar("acende a luz do escritório")
        self.assertTrue(b.grupo and len(b.achados) > 1)     # várias luzes: cena/script do cômodo decide
        self.assertTrue(self.casa().buscar("apaga as luzes").grupo)
        self.assertEqual(self.nomes("liga a bomba"), [])    # não exposta ao Assist: o Walter não toca
        self.assertEqual(self.nomes("liga a social"), [])  # "social" é nome da fechadura, que a tabela não comanda
        self.assertIsNone(self.casa().buscar("quantos carros tem na frente da loja"))
        self.assertIsNone(self.casa().buscar("toca uma música"))
        # pedido de outro tipo não vira a luz do cômodo, e "luz da X" não aceita tomada comum
        self.assertEqual(self.nomes("desliga os ventiladores da sala"), [])
        self.assertEqual(self.nomes("desliga tudo", "Sala"), [])
        self.assertEqual(self.nomes("liga a luz do telão"), [])
        # dois pedidos na mesma frase não são deste atalho; o cômodo de nome mais longo vence
        self.assertIsNone(self.casa().buscar("apaga a sanca e o telão"))
        # palavra parecida com outra ("sancas" x "sanca") acha, mas não age sozinha
        self.assertTrue(self.casa().buscar("liga a sancas").aproximado)

    async def test_aparelho_de_outro_tipo_nao_cai_no_que_sobrou(self) -> None:
        m = mapa_loja()
        m.entidades["media_player.tv_sala"] = ent("media_player.tv_sala", "TV Sala", "Sala")
        m.entidades["switch.led_tv"] = ent("switch.led_tv", "LED TV", "Sala")
        m.entidades["switch.lustre"] = ent("switch.lustre", "Lustre", "Hall")
        m.entidades["light.teto_hall"] = ent("light.teto_hall", "Teto", "Hall")
        m.atualizado += 1
        c = Casa()
        c.atualizar(m)
        self.assertEqual(c.buscar("liga a tv").achados, [])                  # é a TV, não a tomada "LED TV"
        m.entidades["media_player.mac"] = ent("media_player.mac", "Mac mini de Bruno", "Diretoria")
        m.atualizado += 1
        c.atualizar(m)   # uma palavra em comum com um aparelho de fora não tira o pedido da tabela
        self.assertEqual([a.entity_id for a in c.buscar("liga o led da mesa do bruno").achados], ["switch.led_bruno"])
        self.assertEqual([a.entity_id for a in c.buscar("liga o led tv").achados], ["switch.led_tv"])  # nome inteiro
        self.assertEqual(c.buscar("apaga as luzes", "Hall").achados, [])     # plural: cena/script do cômodo
        luzes_hall = [a.entity_id for a in c.aparelhos if a.comodo == "Hall" and a.de_luz]
        self.assertEqual(sorted(luzes_hall), ["light.teto_hall", "switch.lustre"])  # lustre em tomada também é luz

    async def test_nome_do_ha_vence_apelido_e_apelidos_iguais_viram_pergunta(self) -> None:
        c, m = Casa(), mapa_loja()
        c.apelidos_portal = {"switch.led_cozinha": ["Sanca"]}   # apelido no portal igual ao nome de outro aparelho
        c.atualizar(m)
        self.assertEqual([a.entity_id for a in c.buscar("liga a sanca", "Diretoria").achados], ["light.sanca"])
        c.apelidos_portal = {"switch.led_cozinha": ["bancada"], "switch.led_bruno": ["bancada"]}
        c.atualizar(m)
        self.assertEqual(len(c.buscar("liga a bancada", "Diretoria").achados), 2)   # pergunta, sem desempate

    async def test_pergunta_de_estado_e_resposta_da_escolha(self) -> None:
        self.assertEqual(self.casa().buscar("a sanca está ligada?").acao, "estado")
        self.assertEqual(self.nomes("a sanca tá acesa"), ["light.sanca"])
        ops = self.casa().buscar("liga o led").achados
        self.assertEqual(listar(ops), "Led mesas de trabalho escritório, Led mesa Bruno e Led cozinha diretoria")
        self.assertEqual([a.entity_id for a in self.casa().escolher("o da cozinha", ops)], ["switch.led_cozinha"])
        self.assertEqual([a.entity_id for a in self.casa().escolher("o segundo", ops)], ["switch.led_bruno"])
        self.assertEqual([a.entity_id for a in self.casa().escolher("o último", ops)], ["switch.led_cozinha"])
        self.assertEqual(len(self.casa().escolher("todos", ops)), 3)
        self.assertEqual(self.casa().escolher("sei lá", ops), [])
        self.assertEqual(self.casa().escolher("o led", ops), [])  # continua ambíguo
        self.assertEqual(self.casa().escolher("os dois", ops), [])           # leu três: quais dois?
        self.assertEqual(len(self.casa().escolher("os três", ops)), 3)
        self.assertEqual(self.casa().escolher("não quero todos", ops), [])
        luzes = [a for a in self.casa().aparelhos if a.nome == "Luz"]
        self.assertEqual([a.comodo for a in self.casa().escolher("a do quarto", luzes)], ["Quarto"])  # cômodo, não "a quarta"
        self.assertEqual(len(self.casa().escolher("as duas", luzes)), 2)
        dupla = self.casa().buscar("liga a luz do")  # nomes repetidos em cômodos diferentes
        self.assertEqual(listar([a for a in self.casa().aparelhos if a.nome == "Luz"]), "Luz (Sala) e Luz (Quarto)")
        self.assertIsNotNone(dupla)


class TestPortal(Base):
    async def test_apelido_cadastrado_no_portal_passa_a_valer(self) -> None:
        c, m = Casa(), mapa_loja()
        c.atualizar(m)
        self.assertEqual(c.buscar("liga o painel de led").achados, [])
        c.apelidos_portal = {"light.sanca": ["painel de led", "luz do teto"]}
        c.atualizar(m)  # mesmo mapa, apelidos novos: a tabela é refeita
        self.assertEqual([a.entity_id for a in c.buscar("liga o painel de led").achados], ["light.sanca"])

    async def test_formato_mandado_ao_portal(self) -> None:
        from agent.walter.casa import para_o_portal

        lista = para_o_portal(mapa_loja())
        sanca = next(a for a in lista if a["entity_id"] == "light.sanca")
        self.assertEqual(sanca, {"entity_id": "light.sanca", "nome": "Sanca", "comodo": "Loja", "tipo": "light",
                                 "exposto": True, "estado": "off", "apelidos": []})
        self.assertIn("lock.social", [a["entity_id"] for a in lista])       # o portal vê a casa toda...
        self.assertFalse(next(a for a in lista if a["entity_id"] == "switch.escondida")["exposto"])  # ...e o que é exposto
        self.assertEqual(lista, sorted(lista, key=lambda a: a["entity_id"]))

    async def test_sincroniza_quando_muda_e_traz_os_apelidos(self) -> None:
        import asyncio
        from unittest.mock import patch

        from agent.walter import modulo

        cer, _ = await self.cerebro([])
        mapa = MapaFalso(HACasa())
        mandados: list[int] = []

        class Portal:
            async def casa(self, aparelhos: list[dict[str, Any]]) -> dict[str, list[str]]:
                mandados.append(len(aparelhos))
                return {"light.sanca": ["painel de led"]}

        passos = [0]

        async def dormir(_s: float) -> None:
            passos[0] += 1
            if passos[0] > 3:
                raise asyncio.CancelledError

        with patch.object(modulo.asyncio, "sleep", dormir):
            with self.assertRaises(asyncio.CancelledError):
                await modulo._casa_no_portal(mapa, cer, lambda: Portal())  # type: ignore[arg-type]
        self.assertEqual(len(mandados), 3)  # a cada volta: estados frescos lá, apelidos novos aqui
        self.assertEqual(cer.casa.apelidos_portal, {"light.sanca": ["painel de led"]})


class TestNoCerebro(Base):
    @staticmethod
    def nomes_do_portao(cer: Any) -> list[str]:
        return [a.entity_id for a in cer.casa.buscar("liga o portão social").achados]

    async def montar(self, roteiro: list[Any], modelo: list[Any] | None = None) -> tuple[Any, Any, HACasa, ModeloFalso]:
        cer, claude = await self.cerebro(roteiro)
        ha = HACasa()
        cer.ferramentas.mapa = MapaFalso(ha)
        m = ModeloFalso(modelo or [])
        cer.rapido = Rapido(m)
        return cer, claude, ha, m

    async def test_liga_direto_sem_modelo_e_ja_ligado_nao_chama_de_novo(self) -> None:
        cer, claude, ha, modelo = await self.montar([])
        r = await cer.conversar("c1", "liga a sanca", FERR, "ctx")
        self.assertIsInstance(r, Resposta)
        self.assertEqual(ha.chamadas, [("homeassistant", "turn_on", {"entity_id": ["light.sanca"]})])
        r2 = await cer.conversar("c2", "liga a sanca", FERR, "ctx")
        self.assertEqual((r2.texto, len(ha.chamadas)), ("Já está ligado.", 1))
        r3 = await cer.conversar("c3", "a sanca está ligada?", FERR, "ctx")
        self.assertEqual(r3.texto, "Está ligado.")
        self.assertEqual((claude.pedidos, modelo.pedidos), ([], []))

    async def test_aparelho_que_demora_a_avisar_o_ha_nao_engana_o_estado(self) -> None:
        cer, _, ha, _ = await self.montar([])

        async def lento(dominio: str, servico: str, dados: dict[str, Any], resposta: bool = False) -> Any:
            ha.chamadas.append((dominio, servico, dados))  # o HA aceitou, mas o estado ainda não mudou

        ha.servico = lento  # type: ignore[method-assign]
        await cer.conversar("c1", "liga a sanca", FERR, "ctx")
        self.assertEqual((await cer.conversar("c2", "a sanca está ligada?", FERR, "ctx")).texto, "Está ligado.")
        # para ligar de novo vale o que o HA diz agora (alguém pode ter desligado na parede): manda outra vez
        await cer.conversar("c3", "liga a sanca", FERR, "ctx")
        self.assertEqual(len(ha.chamadas), 2)
        # e "desliga" logo depois de "liga" manda desligar, mesmo com o HA ainda dizendo "desligado"
        r = await cer.conversar("c5", "desliga a sanca", FERR, "ctx")
        self.assertEqual((ha.chamadas[-1][1], r.texto != "Já está desligado."), ("turn_off", True))
        cer.mandados["light.sanca"] = ("on", time.monotonic() - 60)  # passou o tempo: vale o que o HA diz
        self.assertEqual((await cer.conversar("c4", "a sanca está ligada?", FERR, "ctx")).texto, "Está desligado.")

    async def test_apelido_sensivel_passa_pela_trava(self) -> None:
        from agent.walter.voz import Voz

        cer, claude, ha, _ = await self.montar([msg([texto("Pela voz não dá.")])], ['{"rota": "claude"}'])
        cer.ferramentas.voz = Voz(self.banco, None, False, "app", "Walter")
        cer.casa.apelidos_portal = {"light.sanca": ["portão"]}   # nome inocente, apelido de portão
        r = await cer.conversar("c1", "liga o portão", FERR, "ctx")
        self.assertEqual((r.texto, ha.chamadas), ("Pela voz não dá.", []))

    async def test_pergunta_vence_e_verbo_e_pedido_novo(self) -> None:
        cer, claude, ha, _ = await self.montar([], ['{"rota": "claude"}', '{"rota": "claude"}'])
        await cer.conversar("c1", "liga o led", FERR, "ctx")
        r = await cer.conversar("c1", "apaga a sanca", FERR, "ctx")   # começou com verbo: pedido novo
        self.assertEqual(r.texto, "Já está desligado.")
        self.assertEqual(ha.chamadas, [])
        await cer.conversar("c2", "liga o led", FERR, "ctx")
        cer.sessoes["c2"].opcoes["quando"] -= 120                      # passou do prazo
        cer.rapido._pausa_ate = 1e18                                   # sem modelo rápido nesta volta
        claude.roteiro.append(msg([texto("Todos o quê?")]))
        r2 = await cer.conversar("c2", "todos", FERR, "ctx")
        self.assertEqual((r2.texto, ha.chamadas), ("Todos o quê?", []))

    async def test_palavra_parecida_confirma_antes_de_agir(self) -> None:
        cer, claude, ha, _ = await self.montar([], ['{"rota": "claude"}'])
        r = await cer.conversar("c1", "liga a sancas", FERR, "ctx")
        self.assertEqual(r, Resposta("Você quis dizer Sanca?", True))
        r2 = await cer.conversar("c1", "isso", FERR, "ctx")
        self.assertEqual(ha.chamadas, [("homeassistant", "turn_on", {"entity_id": ["light.sanca"]})])

    async def test_um_fora_do_ar_nao_impede_os_outros_e_gatilho_da_casa_vai_ao_claude(self) -> None:
        cer, claude, ha, _ = await self.montar([msg([texto("A sanca e o telão, certo?")])], ['{"rota": "claude"}', '{"rota": "claude"}'])
        ha.estados_["switch.led_bruno"] = "unavailable"
        await cer.conversar("c1", "liga o led", FERR, "ctx")
        r = await cer.conversar("c1", "todos", FERR, "ctx")
        self.assertEqual(sorted(ha.chamadas[0][2]["entity_id"]), ["switch.led_cozinha", "switch.led_mesas"])
        self.assertIn("Led mesa Bruno está fora do ar agora.", r.texto)
        self.banco.lembrar("Quando eu disser apaga a sanca, apaga a sanca e o telão", "gatilho")
        r2 = await cer.conversar("c2", "apaga a sanca", FERR, "ctx")
        self.assertEqual((r2.texto, len(ha.chamadas)), ("A sanca e o telão, certo?", 1))  # a tabela não agiu sozinha

    async def test_na_duvida_pergunta_qual_e_a_resposta_executa(self) -> None:
        cer, claude, ha, modelo = await self.montar([], ['{"rota": "claude"}'])
        r = await cer.conversar("c1", "liga o led", FERR, "ctx")
        self.assertEqual(r, Resposta("Tenho 3 com esse nome: Led mesas de trabalho escritório, Led mesa Bruno e Led "
                                     "cozinha diretoria. Qual você quer?", True))
        r2 = await cer.conversar("c1", "o da cozinha", FERR, "ctx")
        self.assertIn(r2.texto, ("Pronto.", "Feito.", "Ligado."))
        self.assertEqual(ha.chamadas, [("homeassistant", "turn_on", {"entity_id": ["switch.led_cozinha"]})])
        self.assertEqual(claude.pedidos, [])

    async def test_todos_e_resposta_que_nao_bate_vai_para_o_claude(self) -> None:
        cer, claude, ha, _ = await self.montar([msg([texto("Qual deles?")])], ['{"rota": "claude"}', '{"rota": "claude"}'])
        await cer.conversar("c1", "liga o led", FERR, "ctx")
        await cer.conversar("c1", "todos", FERR, "ctx")
        self.assertEqual(len(ha.chamadas[0][2]["entity_id"]), 3)
        await cer.conversar("c2", "desliga o led", FERR, "ctx")
        r = await cer.conversar("c2", "ah, deixa pra lá", FERR, "ctx")
        self.assertEqual(r, Resposta("Qual deles?", True))
        self.assertIn("Qual você quer?", str(claude.pedidos[0]["messages"]))  # o Claude vê a pergunta feita

    async def test_conjunto_segue_para_o_modelo_e_erro_do_ha_para_o_claude(self) -> None:
        cer, claude, ha, modelo = await self.montar([msg([texto("Não consegui agora.")])],
                                                    [decisao("script__diretoria_desligar_luzes", {})])
        r = await cer.conversar("c1", "apaga a luz do escritório", FERR, "ctx")
        self.assertEqual(r.chamadas[0]["nome"], "script__diretoria_desligar_luzes")  # script do cômodo, como antes
        ha.quebrado = True
        r2 = await cer.conversar("c2", "liga a sanca", FERR, "ctx")
        self.assertEqual(r2.texto, "Não consegui agora.")

    async def test_tomada_chamada_portao_continua_travada(self) -> None:
        from agent.walter.voz import Voz

        cer, claude, ha, _ = await self.montar([msg([texto("Pela voz não dá.")])], ['{"rota": "claude"}'])
        cer.ferramentas.voz = Voz(self.banco, None, False, "app", "Walter")
        r = await cer.conversar("c1", "liga o portão social", FERR, "ctx")
        self.assertEqual(self.nomes_do_portao(cer), ["switch.portao"])
        self.assertEqual((r.texto, ha.chamadas), ("Pela voz não dá.", []))


if __name__ == "__main__":
    import unittest
    unittest.main()
