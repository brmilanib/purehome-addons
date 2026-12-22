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
from agent.walter.mapa import Entidade, Mapa, MapaCasa  # noqa: E402
from agent.walter.rapido import VARIADAS, Rapido  # noqa: E402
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

    def delta_volume(self, *_a: Any) -> None:
        return None

    def receiver_do_pedido(self, *_a: Any) -> None:
        return None

    def telas_youtube(self, *_a: Any) -> list[str]:
        return []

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

    async def test_formato_com_sugestao_do_painel_e_ultima_mudanca(self) -> None:
        from agent.walter.casa import para_o_portal

        m = mapa_loja()
        e = m.entidades["light.sanca"]
        e.comodo_pelo_painel, e.mudou = True, "2026-12-08T10:00:00+00:00"
        sanca = next(a for a in para_o_portal(m) if a["entity_id"] == "light.sanca")
        self.assertIsNone(sanca["comodo"])            # cômodo deduzido do painel não é cômodo do Home Assistant
        self.assertEqual(sanca["sugestao"], "Loja")   # vai como sugestão, para o técnico vincular
        self.assertEqual(sanca["mudou_em"], "2026-12-08T10:00:00+00:00")

    async def rodar_sincronia(self, portal: Any, mapa: Any, voltas: int = 3) -> Any:
        import asyncio
        from unittest.mock import patch

        from agent.walter import modulo

        cer, _ = await self.cerebro([])
        passos = [0]

        async def esperar(_s: float) -> None:
            passos[0] += 1
            if passos[0] >= voltas:
                raise asyncio.CancelledError

        async def dormir(_s: float) -> None:
            return None

        with patch.object(modulo, "_esperar_pedido", esperar), patch.object(modulo.asyncio, "sleep", dormir):
            with self.assertRaises(asyncio.CancelledError):
                await modulo._casa_no_portal(mapa, cer, lambda: portal)  # type: ignore[arg-type]
        return cer

    async def test_sincroniza_quando_muda_e_traz_os_apelidos(self) -> None:
        mandados: list[int] = []

        class Portal:
            async def casa(self, aparelhos: list[dict[str, Any]], comodos: Any = None, resultados: Any = None) -> dict[str, Any]:
                mandados.append(len(aparelhos))
                return {"apelidos": {"light.sanca": ["painel de led"]}, "pedidos": []}

        cer = await self.rodar_sincronia(Portal(), MapaFalso(HACasa()))
        self.assertEqual(len(mandados), 3)  # a cada volta: estados frescos lá, apelidos novos aqui
        self.assertEqual(cer.casa.apelidos_portal, {"light.sanca": ["painel de led"]})

    async def test_pedido_do_portal_e_gravado_no_home_assistant(self) -> None:
        chamadas: list[tuple[str, dict[str, Any]]] = []
        recebidos: list[list[dict[str, Any]]] = []

        class WS:
            async def __aenter__(self) -> "WS":
                return self

            async def __aexit__(self, *a: Any) -> None:
                return None

            async def call(self, tipo: str, **dados: Any) -> Any:
                chamadas.append((tipo, dados))
                if tipo == "config/area_registry/list":
                    return [{"area_id": "loja", "name": "Loja"}]
                if tipo == "config/area_registry/create":
                    return {"area_id": "copa_nova"}
                if dados.get("entity_id") == "switch.escondida":
                    raise RuntimeError("Entity not found")
                if tipo == "config/entity_registry/update" and dados.get("entity_id") == "light.frente" and "area_id" in dados:
                    raise RuntimeError("An entity without a name of its own cannot have an area of its own, "
                                       "set the area on its device instead")
                if tipo == "config/entity_registry/get":
                    return {"entity_id": dados["entity_id"], "device_id": "dev_frente"}
                return {}

        pedidos = [
            {"entity_id": "light.sanca", "comodo": "Copa nova", "nome": "Sanca da copa", "pedido_em": "t1"},
            {"entity_id": "switch.led_bruno", "comodo": "", "nome": None, "pedido_em": "t2"},       # tirar do cômodo
            {"entity_id": "lock.social", "comodo": "loja", "nome": "Luz", "pedido_em": "t3"},     # fechadura: nome não
            {"entity_id": "switch.escondida", "comodo": "Loja", "nome": None, "pedido_em": "t4"},  # o HA recusa
            {"entity_id": "light.sumiu", "comodo": "Loja", "nome": None, "pedido_em": "t5"},
            {"entity_id": "light.frente", "comodo": "Loja", "nome": None, "pedido_em": "t6"},     # principal do aparelho
        ]

        class Portal:
            async def casa(self, aparelhos: list[dict[str, Any]], comodos: Any = None, resultados: Any = None) -> dict[str, Any]:
                recebidos.append(list(resultados or []))
                return {"apelidos": {}, "pedidos": pedidos if len(recebidos) == 1 else []}

        mapa = MapaFalso(HACasa())
        mapa.ws_factory = WS  # type: ignore[attr-defined]
        await self.rodar_sincronia(Portal(), mapa, voltas=1)
        gravadas: dict[str, dict[str, Any]] = {}
        for t, d in chamadas:
            if t == "config/entity_registry/update":
                gravadas.setdefault(d["entity_id"], {}).update(d)
        self.assertEqual(gravadas["light.sanca"], {"entity_id": "light.sanca", "area_id": "copa_nova", "name": "Sanca da copa"})
        # entidade principal: o Home Assistant recusa na entidade e o cômodo vai para o aparelho
        self.assertIn(("config/device_registry/update", {"device_id": "dev_frente", "area_id": "loja"}), chamadas)
        self.assertEqual(gravadas["switch.led_bruno"], {"entity_id": "switch.led_bruno", "area_id": None})
        self.assertNotIn("lock.social", gravadas)  # nem o cômodo: o pedido inteiro volta com o erro
        self.assertEqual(sum(1 for t, _ in chamadas if t == "config/area_registry/create"), 1)
        erros = {r["entity_id"]: r["erro"] for r in recebidos[1]}  # a segunda chamada leva o resultado de cada pedido
        self.assertEqual([r["pedido_em"] for r in recebidos[1]], ["t1", "t2", "t3", "t4", "t5", "t6"])
        self.assertEqual(erros["light.frente"], "")
        self.assertEqual((erros["light.sanca"], erros["switch.led_bruno"]), ("", ""))
        self.assertIn("fechadura", erros["lock.social"])
        self.assertIn("Entity not found", erros["switch.escondida"])
        self.assertIn("não está mais", erros["light.sumiu"])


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
        # 1.16.8: em 08/12 "ligar letreiro loja" acendeu o letreiro e o histórico mostrava "nada"
        self.assertEqual(cer.diario[-1]["ferramentas"], ["casa ligar light.sanca"])
        r2 = await cer.conversar("c2", "liga a sanca", FERR, "ctx")
        self.assertEqual((r2.texto, len(ha.chamadas)), ("Já está ligado.", 1))
        self.assertEqual(cer.diario[-1]["ferramentas"], [])
        r3 = await cer.conversar("c3", "a sanca está ligada?", FERR, "ctx")
        self.assertEqual(r3.texto, "Está ligado.")
        self.assertEqual((claude.pedidos, modelo.pedidos), ([], []))

    async def test_volume_com_numero_vai_direto_sem_modelo(self) -> None:
        # 22/12: "volume 50%" ia ao Claude (cerca de 77 mil tokens) só para ele repetir a barra e o valor já decididos
        cer, claude, ha, modelo = await self.montar([msg([texto("Qual aparelho?")])] * 3)
        cer.ferramentas.mapa.decidir_volume = lambda t, *_a: ("media_player.denon", 0.5, 50) if "volume" in t else None
        r = await cer.conversar("c1", "volume para 50%", FERR, "ctx")
        self.assertEqual(r.texto, "Volume em 50 por cento.")
        self.assertEqual(ha.chamadas, [("media_player", "volume_set", {"entity_id": "media_player.denon", "volume_level": 0.5})])
        self.assertEqual((claude.pedidos, modelo.pedidos), ([], []))
        self.assertEqual(cer.diario[-1]["rota"], "memoria")
        # dois pedidos na mesma frase continuam com o Claude
        await cer.conversar("c2", "volume 50% e liga a sanca", FERR, "ctx")
        self.assertEqual(len(ha.chamadas), 1)
        self.assertTrue(claude.pedidos)

    async def volume(self, frase: str, antes: Any = None) -> tuple[str, list[Any], list[Any]]:
        """O pedido com o decidir_volume de verdade e um receiver com teto de 60%: (fala, chamadas ao HA, ao Claude)."""
        cer, claude, ha, _ = await self.montar([msg([texto("Fica com o Claude.")])])
        real = MapaCasa(ha, None)
        real.mapa.entidades["media_player.denon"] = Entidade("media_player.denon", "Receiver", "Loja", "", [], "on", False,
                                                             extra={"volume_max_painel": 0.6}, vistas=["Loja"])
        real.mapa.areas = ["Loja"]
        cer.ferramentas.mapa.decidir_volume, cer.ferramentas.mapa.comodo_citado = real.decidir_volume, real.comodo_citado
        if antes is not None:
            antes(cer)
        r = await cer.conversar("c1", frase, FERR, "ctx")
        return r.texto, ha.chamadas, claude.pedidos

    async def test_volume_so_vai_direto_se_a_frase_for_so_isso(self) -> None:
        # 22/12: a lista do que barrava sempre esquecia uma palavra ("fecha o portão, volume 30%" punha o som em 30 e
        # largava o portão). Agora só age se não sobrar nada na frase. Número = direto; None = Claude
        for frase, ficou in {
            "volume 50%": 50, "coloca o som em 30 por cento": 30, "abaixa o som pra 20%": 20, "aumenta o volume até 50%": 50,
            "Aumenta o volume para 50%": 50, "som baixinho": 20, "volume da TV em 30%": 30, "por favor, volume 40%": 40,
            "volume 80%": 60, "som da loja em 30%": 30, "volume 30% agora, Walter.": 30,
            "me deixa o som em 35%": 35, "volta o volume para 30%": 30,
            "reduz o volume para 30%": 30, "reduza o som pra 20%": 20, "som alto": 60, "deixa o som alto": 60,
            "som baixo": 20, "deixa o som baixo": 20,
            # a casa pode ter uma rotina com esse nome
            "boa noite, volume 30%": None, "bom dia, volume 30%": None, "boa tarde, volume 30%": None,
            # outro pedido junto
            "fecha o portão, volume 30%": None, "apaga a luz do teto, volume 30%": None, "volume 50% e apaga a luz": None,
            "coloca a luz em 50% sem mexer no som": None, "toca um samba com volume 30%": None, "coloca um som alto": None,
            # relativo
            "aumenta o volume em 5%": None, "o som, aumenta em 5%": None, "reduz o volume em 10%": None,
            "volume mais 10%": None, "acrescenta 10% no volume": None, "corta o volume em 10%": None,
            "volume 10% pra baixo": None, "volume 10% pra cima": None, "muda o volume em 10%": None,
            "abaixa o som dos 50% pra 30%": None,
            # negado, reclamação ou só contando
            "não deixa o som alto": None, "Nunca põe o volume em 50%.": None, "para de deixar o som alto": None,
            "para o som alto": None, "Walter, para a TV, som alto": None, "chega de som alto": None,
            "desliga o som alto": None, "abaixa esse som alto": None,
            "O som alto.": None, "o som da TV alto": None, "o som alto, por favor": None,  # sobra de "o som tá alto" sem o "tá"
            "o som baixo": None, "o volume da TV baixinho": None,
            "o vizinho reclamou do som alto": None, "o volume está em 50%": None, "volume 50%?": None,
            # para outra hora
            "volume 50% daqui a 10 minutos": None, "volume 30% daqui 5 min": None, "volume 30% às 22 horas": None,
            "volume 30% às 22h": None, "volume 30% às 22:30": None, "volume 30% às oito": None,
            "som em 30% hoje à noite": None, "volume 30% amanhã": None, "volume para 30% mais tarde": None,
            "quando o jogo acabar volume 30%": None, "assim que o jogo acabar volume 30%": None,
            "antes de dormir volume 20%": None,
            "volume 300%": None,  # número que não existe é erro de transcrição
        }.items():
            with self.subTest(frase):
                fala, chamadas, claude = await self.volume(frase)
                if ficou is None:
                    self.assertEqual((fala, chamadas, len(claude)), ("Fica com o Claude.", [], 1))
                else:
                    self.assertEqual((fala, claude), (f"Volume em {ficou} por cento.", []))
                    self.assertEqual(chamadas, [("media_player", "volume_set",
                                                 {"entity_id": "media_player.denon", "volume_level": ficou / 100})])

    async def test_volume_recusado_nao_vai_direto(self) -> None:
        # 22/12: "não era isso" valia para os outros atalhos, não para o volume
        fala, chamadas, claude = await self.volume("som em 50% na loja",
                                                   lambda cer: cer.rapido.recusar("som em 50% na loja", ""))
        self.assertEqual((fala, chamadas, len(claude)), ("Fica com o Claude.", [], 1))

    async def test_volume_com_gatilho_da_casa_nao_vai_direto(self) -> None:
        # 22/12: a casa combinou outra coisa para esta frase; o "%" do combinado não atrapalha a comparação
        self.banco.lembrar("Quando eu disser som em 50% na loja, liga a sanca", "gatilho")
        fala, chamadas, claude = await self.volume("som em 50% na loja")
        self.assertEqual((fala, chamadas, len(claude)), ("Fica com o Claude.", [], 1))
        fala, chamadas, _ = await self.volume("som em 40% na loja")  # outra frase: segue direto
        self.assertEqual((fala, len(chamadas)), ("Volume em 40 por cento.", 1))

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
        self.assertIn(r2.texto, ("Pronto.", "Feito.", "Ligado.", *VARIADAS))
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
        cer.rapido.regras_da_casa = "escritório e diretoria são o mesmo lugar"  # sem isso ele pergunta (1.16.2)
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


class TestAr(Base):
    """08/12, 16:02: "coloca o ar em 24 graus" foi para o ar da loja (fora do ar) e a resposta foi "Pronto". 1.16.4."""

    TEMP = "climate__HassClimateSetTemperature"
    montar = TestNoCerebro.montar

    async def com_ares(self, args: dict[str, Any], depois: str) -> tuple[Any, Any, HACasa]:
        from test_walter import uso

        cer, claude, ha, _ = await self.montar([msg([uso("t1", self.TEMP, args)], "tool_use"), msg([texto(depois)])],
                                               ['{"rota": "claude"}'] * 3)
        for e in (ent("climate.ar_diretoria", "Ar diretoria", "Diretoria"), ent("climate.ar_loja", "Ar loja", "Loja")):
            cer.ferramentas.mapa.mapa.entidades[e.entity_id] = e
        return cer, claude, ha

    async def test_sem_dizer_qual_ar_ele_pergunta(self) -> None:
        cer, claude, ha = await self.com_ares({"temperature": 24, "area": "Loja"}, "O da diretoria ou o da loja?")
        r = await cer.conversar("c1", "Coloca o ar em 24 graus.", FERR, "ctx")
        self.assertEqual(r, Resposta("O da diretoria ou o da loja?", True))  # nada chegou ao Home Assistant
        self.assertIn("mais de um ar-condicionado", str(claude.pedidos[1]["messages"][-1]["content"]))
        self.assertEqual(ha.chamadas, [])

    async def test_quem_esta_no_comodo_nao_precisa_dizer_e_o_ar_desligado_liga_antes(self) -> None:
        cer, _, ha = await self.com_ares({"temperature": 24, "area": "Diretoria"}, "Pronto.")
        r = await cer.conversar("c1", "Coloca o ar em 24 graus.", FERR, "ctx", dispositivo={"area": "Diretoria"})
        self.assertEqual(r.chamadas[0]["nome"], self.TEMP)  # a temperatura segue para o Home Assistant
        self.assertEqual(ha.chamadas, [("climate", "set_hvac_mode",
                                        {"entity_id": ["climate.ar_diretoria"], "hvac_mode": "cool"})])

    async def test_ar_ja_ligado_so_recebe_a_temperatura(self) -> None:
        cer, _, ha = await self.com_ares({"temperature": 22, "name": "Ar diretoria"}, "Pronto.")
        ha.estados_["climate.ar_diretoria"] = "cool"
        r = await cer.conversar("c1", "ar da diretoria em 22 graus", FERR, "ctx")
        self.assertEqual((r.chamadas[0]["nome"], ha.chamadas), (self.TEMP, []))

    async def test_ar_fora_do_ar_nao_vira_pronto(self) -> None:
        cer, claude, ha = await self.com_ares({"temperature": 24, "area": "Loja"}, "O ar da loja não está respondendo.")
        ha.estados_["climate.ar_loja"] = "unavailable"
        r = await cer.conversar("c1", "coloca o ar da loja em 24 graus", FERR, "ctx")
        self.assertEqual(r.texto, "O ar da loja não está respondendo.")
        self.assertIn("fora do ar", str(claude.pedidos[1]["messages"][-1]["content"]))
        self.assertEqual(ha.chamadas, [])


class TestAbrir(Base):
    """08/12, 19:01: um som da sala virou "Ape a porta de rolo" e a porta de rolo abriu. 1.16.6."""

    ROLO = "script__abrir_porta_rolo"
    montar = TestNoCerebro.montar

    async def com(self, *respostas: Any) -> tuple[Any, HACasa]:
        cer, _, ha, _ = await self.montar(list(respostas), ['{"rota": "claude"}'] * 6)
        return cer, ha

    def pede(self) -> Any:
        from test_walter import uso
        return msg([uso("t1", self.ROLO, {})], "tool_use")

    async def test_frase_sem_verbo_claro_vira_pergunta_e_o_sim_abre(self) -> None:
        cer, _ = await self.com(self.pede(), msg([texto("É para abrir a porta de rolo?")]), self.pede())
        r = await cer.conversar("c1", "Ape a porta de rolo.", FERR, "ctx", dispositivo={"nome": "Mac"})
        self.assertEqual(r, Resposta("É para abrir a porta de rolo?", True))
        r = await cer.conversar("c1", "Sim.", FERR, "ctx", dispositivo={"nome": "Mac"})
        self.assertEqual(r.chamadas[0]["nome"], self.ROLO)

    async def test_pedido_claro_com_a_palavra_de_ativacao_abre_direto(self) -> None:
        cer, _ = await self.com(self.pede())
        r = await cer.conversar("c1", "Abre a porta de rolo.", FERR, "ctx", dispositivo={"nome": "Mac"})
        self.assertEqual(r.chamadas[0]["nome"], self.ROLO)

    async def test_abrir_logo_depois_de_outra_resposta_vira_pergunta(self) -> None:
        # a hora é respondida no código (sem modelo) e também abre a janela de 30 s
        cer, _ = await self.com(self.pede(), msg([texto("É para abrir?")]))
        await cer.conversar("c1", "Que horas são?", FERR, "ctx", dispositivo={"nome": "Mac"})
        r = await cer.conversar("c1", "Abre a porta de rolo.", FERR, "ctx", dispositivo={"nome": "Mac"})
        self.assertEqual(r, Resposta("É para abrir?", True))

    async def test_fechar_nao_pergunta(self) -> None:
        from test_walter import uso
        cer, _ = await self.com(msg([uso("t1", "script__fechar_portao", {})], "tool_use"))
        await cer.conversar("c1", "Que horas são?", FERR, "ctx", dispositivo={"nome": "Mac"})
        r = await cer.conversar("c1", "Pode fechar o portão.", FERR, "ctx", dispositivo={"nome": "Mac"})
        self.assertEqual(r.chamadas[0]["nome"], "script__fechar_portao")


class TestSimDepoisDaPerguntaDoPortao(Base):
    """21/12, 17:59: "Abrir portãozinho." virou pergunta ("o sistema pediu uma confirmação"), o "Isso. Sim." foi
    barrado ("o sistema precisa de um pedido mais claro") e a pessoa teve de pedir a terceira vez. O sim só liberava
    a mesma ferramenta que fez a pergunta; quando a pergunta veio de outro caminho, o sim não valia."""

    PORTAO = "script__abrir_portao_pedestres"
    montar = TestNoCerebro.montar

    async def com(self, *respostas: Any) -> Any:
        cer, _, _, _ = await self.montar(list(respostas), ['{"rota": "claude"}'] * 6)
        return cer

    def pede(self, nome: str = PORTAO, args: dict[str, Any] | None = None) -> Any:
        from test_walter import uso
        return msg([uso("t1", nome, args or {})], "tool_use")

    @staticmethod
    def confirmar_no_mapa(cer: Any) -> None:
        """A primeira tentativa foi por uma ferramenta nossa que exige confirmado=true no portão."""
        original = cer.ferramentas.executar

        async def executar(nome: str, args: dict[str, Any], quem: Any) -> tuple[str, bool]:
            if nome == "servico_chamar" and not args.get("confirmado"):
                return ("Precisa de confirmação (portão ou fechadura). Pergunte à pessoa se pode mesmo e, com o sim, chame de novo "
                        "com confirmado=true.", False)
            return await original(nome, args, quem)

        cer.ferramentas.executar = executar

    @staticmethod
    def pede_pelo_mapa() -> Any:
        from test_walter import uso
        return msg([uso("t0", "servico_chamar", {"dominio": "script", "servico": "turn_on",
                                             "entity_id": "script.abrir_portao_pedestres", "dados_json": "",
                                             "confirmado": False})], "tool_use")

    async def test_sim_depois_da_pergunta_de_outro_caminho_abre(self) -> None:
        cer = await self.com(self.pede_pelo_mapa(), msg([texto("É para abrir o portãozinho de pedestres?")]),
                             self.pede())
        self.confirmar_no_mapa(cer)
        r = await cer.conversar("c1", "Abrir portãozinho.", FERR, "ctx", dispositivo={"nome": "Mac"})
        self.assertEqual(r, Resposta("É para abrir o portãozinho de pedestres?", True))
        r = await cer.conversar("c1", "Isso. Sim.", FERR, "ctx", dispositivo={"nome": "Mac"})
        self.assertEqual(r.chamadas[0]["nome"], self.PORTAO)

    async def test_sim_libera_mesmo_com_outra_ferramenta_para_o_mesmo_pedido(self) -> None:
        cer = await self.com(self.pede(), msg([texto("É para abrir o portãozinho?")]),
                             self.pede("HassTurnOn", {"name": "Portãozinho", "domain": ["cover"]}))
        r = await cer.conversar("c1", "Apear portãozinho.", FERR, "ctx", dispositivo={"nome": "Mac"})
        self.assertEqual(r, Resposta("É para abrir o portãozinho?", True))
        r = await cer.conversar("c1", "Isso. Sim.", FERR, "ctx", dispositivo={"nome": "Mac"})
        self.assertEqual(r.chamadas[0]["nome"], "HassTurnOn")

    async def test_reclamacao_depois_da_pergunta_nao_abre(self) -> None:
        # 16/12: reclamação não é "sim"
        cer = await self.com(self.pede(), msg([texto("É para abrir o portãozinho?")]), self.pede(),
                             msg([texto("Não entendi. Quer que eu abra o portãozinho?")]))
        await cer.conversar("c1", "Apear portãozinho.", FERR, "ctx", dispositivo={"nome": "Mac"})
        r = await cer.conversar("c1", "Tá burro, hein.", FERR, "ctx", dispositivo={"nome": "Mac"})
        self.assertEqual(r, Resposta("Não entendi. Quer que eu abra o portãozinho?", True))

    async def test_resposta_que_nao_e_sim_nao_abre(self) -> None:
        for frase in ("Isso tá errado.", "Pode deixar.", "Ok, deixa fechado.", "Abre só quando eu chegar."):
            with self.subTest(frase=frase):
                cer = await self.com(self.pede(), msg([texto("É para abrir o portãozinho?")]), self.pede(),
                                     msg([texto("Tudo bem.")]))
                await cer.conversar("c1", "Apear portãozinho.", FERR, "ctx", dispositivo={"nome": "Mac"})
                r = await cer.conversar("c1", frase, FERR, "ctx", dispositivo={"nome": "Mac"})
                self.assertEqual(r, Resposta("Tudo bem.", False))

    async def test_sim_para_um_portao_nao_abre_outro(self) -> None:
        cer = await self.com(self.pede(), msg([texto("É para abrir o portãozinho?")]),
                             self.pede("script__abrir_porta_rolo"), msg([texto("É para abrir a porta de rolo?")]))
        await cer.conversar("c1", "Apear portãozinho.", FERR, "ctx", dispositivo={"nome": "Mac"})
        r = await cer.conversar("c1", "Sim.", FERR, "ctx", dispositivo={"nome": "Mac"})
        self.assertEqual(r, Resposta("É para abrir a porta de rolo?", True))

    async def test_sim_para_trancar_nao_libera_abrir(self) -> None:
        from test_walter import uso
        cer = await self.com(msg([uso("t0", "servico_chamar", {"dominio": "lock", "servico": "lock",
                                                                "entity_id": "lock.social", "dados_json": "",
                                                                "confirmado": False})], "tool_use"),
                             msg([texto("É para trancar a porta social?")]),
                             self.pede("HassTurnOn", {"name": "Social", "domain": ["lock"]}),
                             msg([texto("É para abrir a porta social?")]))
        self.confirmar_no_mapa(cer)
        await cer.conversar("c1", "Tranca a social.", FERR, "ctx", dispositivo={"nome": "Mac"})
        r = await cer.conversar("c1", "Sim.", FERR, "ctx", dispositivo={"nome": "Mac"})
        self.assertEqual(r, Resposta("É para abrir a porta social?", True))

    async def test_nao_depois_da_pergunta_nao_abre(self) -> None:
        cer = await self.com(self.pede(), msg([texto("É para abrir o portãozinho?")]), self.pede(),
                             msg([texto("Tudo bem, não abro.")]))
        await cer.conversar("c1", "Apear portãozinho.", FERR, "ctx", dispositivo={"nome": "Mac"})
        r = await cer.conversar("c1", "Não, não abre não.", FERR, "ctx", dispositivo={"nome": "Mac"})
        self.assertEqual(r, Resposta("Tudo bem, não abro.", False))


if __name__ == "__main__":
    import unittest
    unittest.main()
