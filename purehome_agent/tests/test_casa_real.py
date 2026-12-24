"""A casa de verdade (22/12): as travas de porta, portão e loja foram feitas numa casa inventada com um portão só. Aqui
estão os nomes e cômodos expostos na loja (ids trocados) e as frases do histórico, cada uma pelas duas rotas: Assist e
ferramentas próprias. O modelo dos testes escolhe errado de propósito: quem segura é a trava.

Rodar (na pasta purehome_agent):  python -m unittest tests.test_casa_real -v
"""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent.walter.cerebro import PedidoFerramentas, _so_agora  # noqa: E402
from agent.walter.ferramentas import Ferramentas  # noqa: E402
from agent.walter.ha import ListaCompras  # noqa: E402
from agent.walter.mapa import Entidade, Mapa, MapaCasa, e_porta  # noqa: E402
from agent.walter.rapido import Decisao, Rapido  # noqa: E402
from test_walter import Base, msg, texto, uso  # noqa: E402

# entity_id -> (nome, cômodo)
CASA: dict[str, tuple[str, str]] = {
    "cover.portao_door": ("Portão Door", ""), "cover.portao_door_1": ("Motor do portão Portão de veículos", "Externo"),
    "scene.abrir_porta": ("Abrir porta", "Loja"), "scene.fechar_porta": ("Fechar porta", "Loja"),
    "scene.parar_porta": ("Parar porta", "Loja"), "scene.apresentacao_porta": ("Apresentação porta", ""),
    "scene.fechar_loja": ("Cena para fechar loja", ""), "scene.portao_abrir": ("portão abrir", ""),
    "scene.portao_fechar": ("portão fechar", ""), "scene.portao_carros": ("Portão de carros", ""),
    "scene.receber_fechar": ("Receber de produtos fechar", ""), "scene.receber_abrir": ("Receber produtos abrir", ""),
    "script.abrir_porta_rolo": ("Abrir porta de rolo", "Loja"), "script.fechar_porta_rolo": ("Fechar porta de rolo", "Loja"),
    "script.abrir_portao": ("Abrir portão", "Externo"), "script.fechar_portao": ("Fechar portão", "Externo"),
    "script.abrir_portao_pedestres": ("Abrir portão de pedestres", "Loja"), "script.fechar_loja": ("Fechar loja", "Loja"),
    "script.ligar_loja": ("Abrir loja", "Loja"), "script.ligar_loja_luzes_ar": ("Ligar loja", ""),
    "script.desligar_loja_luzes_ar": ("Desligar loja", ""), "script.desligar_luzes_loja": ("Desligar luzes da loja", "Loja"),
    "script.diretoria_desligar_tudo": ("Diretoria desligar tudo", "Diretoria"),
    "script.verificar_portao": ("Verificar câmera do portão", ""),
    "script.painel_telas_netflix": ("Abrir Netflix no painel de telas", ""),
    "script.painel_telas_spotify": ("Abrir Spotify no painel de telas", ""),
    "script.painel_telas_youtube": ("Abrir YouTube no painel de telas", ""),
    **{f"switch.{i}_porta_switch_{n}": (f"{nome} porta Switch {n}", "") for i, nome, quantos in (
        ("interruptor", "Interruptor", 3), ("suite_2", "Suite 2", 4), ("suite_3", "Suite 3", 4),
        ("suite_principal", "Suite principal", 3), ("suite_visitante", "Suite visitante", 4)) for n in range(1, quantos + 1)},
    "switch.modulo_portao_switch_1": ("Módulo portão Switch 1", ""),
    "switch.motor_portao_switch_1": ("Motor do portão Switch 1", ""),
    "binary_sensor.motor_portao_contact": ("Motor do portão Door contact", "Externo"),
}
APELIDOS = {"script.ligar_loja": ["abrir a loja"]}
# tudo o que abre ou fecha uma porta, um portão ou a loja: o que o modelo pode escolher errado
MEXEM = [e for e, (nome, _) in CASA.items() if e.startswith(("cover.", "scene.")) and "Parar" not in nome
         or "portao_switch" in e or e in ("script.ligar_loja", "script.fechar_loja")
         or e.startswith(("script.abrir_", "script.fechar_"))]
PROMPT = "\n".join(f"- names: {n}\n  domain: {e.split('.')[0]}" + (f"\n  areas: {a}" if a else "")
                   for e, (n, a) in CASA.items() if not e.startswith("script."))
FERR = [{"name": e.replace("script.", "script__"), "description": "", "input_schema": {"type": "object", "properties": {}}}
        for e in CASA if e.startswith("script.")]
LOJA, ABRE_LOJA, CENA_LOJA = "script.fechar_loja", "script.ligar_loja", "scene.fechar_loja"
ABRE, FECHA, CARROS = "script.abrir_portao", "script.fechar_portao", "cover.portao_door_1"
PEDESTRES, ROLO, ROLO_FECHA = "script.abrir_portao_pedestres", "script.abrir_porta_rolo", "script.fechar_porta_rolo"
E_LOJA = [("já vou embora", "É para fechar a loja?")]

FINS = ("pro entregador", "pro cliente", "pros clientes", "pra cliente", "pras visitas", "viu", "valeu", "beleza", "ali",
        "então", "faz favor", "novamente", "agorinha", "lá de fora", "aí na frente", "lá da rua", "da frente")

# (frase, o que o modelo escolhe) que roda de primeira. "-" na frente: fecha ou desliga, em vez de abrir ou ligar
RODA: tuple[tuple[str, list[str]], ...] = (
    *((f, [ABRE, "scene.portao_abrir"]) for f in (
        "Abre o portão.", "Abrir portão.", "Abre o portão, Walter.", "Abre o portão pra mim. Abre o portão.")),
    *((f, [ABRE, CARROS, "scene.portao_carros", "scene.portao_abrir"]) for f in (
        "Abrir portão de carros.", "Abre o portão de carros.", "abre o portão de veículos")),
    *((f, [FECHA, "-" + CARROS, "scene.portao_fechar"]) for f in (
        "Agora você pode fechar o portão de carros.", "Fecha o portão de carros")),
    ("Fecha o portão", [FECHA, "scene.portao_fechar"]),
    *((f, [PEDESTRES]) for f in ("Abre o portão de pedestres para mim, por favor.", "Abrir o portãozinho, Walter.",
                                 "Abrir portãozinho.", "Abre o portãozinho.")),
    *((f, [LOJA, CENA_LOJA]) for f in ("Fechar loja.", "fechar loja.", "E Walter, fechar loja.", "fecha a loja",
                                      "fecha a loja, até amanhã")),
    *((f, [ABRE_LOJA]) for f in ("Abre a loja", "Abrir loja")),
    *((f, [LOJA, CENA_LOJA, ABRE, "scene.portao_abrir"]) for f in (
        "fecha a loja e abre o portão pra mim.", "Fecha a loja pra mim e abre o portão.")),
    ("Pode desligar a diretoria toda lá, tudo que estiver ligado e fechar a loja",
     ["script.diretoria_desligar_tudo", LOJA, CENA_LOJA]),
    *((f, [ROLO, "scene.abrir_porta"]) for f in ("Abre a porta de rolo", "Abre a porta da loja", "abre a porta")),
    ("Fecha a porta de rolo", [ROLO_FECHA, "scene.fechar_porta"]),
    ("Liga a luz da suíte 2", ["switch.suite_2_porta_switch_1"]),
    ("Desliga a luz da suíte 2", ["-switch.suite_2_porta_switch_1"]),
    ("Abre o YouTube no painel de telas", ["script.painel_telas_youtube"]),
    ("abre para receber produtos", ["scene.receber_abrir"]),
    # a hora é só do fechar: o portão abre agora (08/12)
    ("abre o portão e em 20 segundos fecha", [ABRE]),
    ("para a porta", ["scene.parar_porta"]),
    # para quem é, e o jeito de terminar a frase, não são outra porta (22/12)
    *((f"abre o portão {fim}", [ABRE, "scene.portao_abrir"]) for fim in FINS),
    *((f"fecha o portão {fim}", [FECHA, "scene.portao_fechar"]) for fim in FINS),
    *((f, [LOJA, CENA_LOJA]) for f in ("fecha aqui a loja", "fecha a loja, só isso", "fecha a loja aqui, viu")),
)
# pergunta uma vez, e o sim roda
PERGUNTA: tuple[tuple[str, list[str]], ...] = (
    ("Bichar Loja.", [LOJA, CENA_LOJA]), ("Abreu o portãozinho.", [PEDESTRES]), ("E o portão de veículos.", [ABRE, CARROS]),
    ("fecha a loja, só a porta", [LOJA, CENA_LOJA]), ("abre o portão hoje às oito", [ABRE]),
    # o portão errado: "portãozinho" é só o de pedestres, e "portão" é o outro
    ("Abre o portãozinho.", [ABRE, CARROS, "scene.portao_abrir"]), ("Abre o portão.", [PEDESTRES]),
    ("liga a loja", [ABRE_LOJA]), ("liga o portão", [PEDESTRES]), ("abre o portão e a loja", [PEDESTRES]),
    ("liga o interruptor da porta", [ROLO]),
    # 24/12: "liga" nunca abre porta nem portão, nem dizendo o nome: transcrição errada de "liga o telão" virou portãozinho
    ("Liga o portãozinho.", [PEDESTRES]), ("liga o portão", [ABRE, CARROS]), ("liga a porta de rolo", [ROLO]),
    ("liga o alarme e a porta de rolo", [ROLO]), ("liga o alarme, liga a porta de rolo", [ROLO]),
)
# nada abre nem fecha, escolha o modelo o que escolher
NADA = ("Desliga o backlight. Ele ficou fora da cena fechar loja.",
        "Quando eu pedir pra você fechar a loja, você tem que desligar o backlight",
        "você não precisa ficar falando que quando eu mandar fechar a loja, que você desliga",
        "É, não abriu o portão de veículos, não.", "abriu o portão.", "Bom dia, portão.", "Obrigado", "apaga o ar da loja",
        "abriu a loja", "fechou a loja?", "que horas fecha a loja?", "estou fechando a loja", "acabei de abrir o portão",
        "desliga o portão")
# a loja inteira: resposta ou ordem com restrição ou com hora não é um sim nem ordem clara
SO_PARTE = ("só as cortinas", "só a porta e a cortina", "só a porta aí", "a porta só", "menos a porta", "até a metade",
            "só a metade", "somente a porta de rolo", "tirando a porta", "exceto a porta")
COM_HORA = ("hoje às seis", "às 18", "hoje à noite", "amanhã", "mais tarde", "daqui a pouco", "depois das seis",
            "em dez minutos", "quando eu sair", "às 22h", "às 18h30", "às 18:30", "às 22 horas", "daqui 10 minutos",
            "daqui dez minutos", "daqui uma hora", "em 5 min", "em um minutinho", "em 1 hora", "em meia hora", "pelas 10", "pelas dez",
            "a partir das 22", "a partir das dez", "logo mais", "no fim do dia")
SIM = ("é", "É.", "quero", "pode ser", "claro que sim", "sim senhor", "sim, senhora", "é sim", "quero sim")


class TestCasaReal(Base):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        mapa = MapaCasa(self.ha, None)
        mapa.mapa = Mapa({e: Entidade(e, n, a, "", APELIDOS.get(e, []), "off", True) for e, (n, a) in CASA.items()},
                         {}, ["Loja", "Externo", "Diretoria"], time.monotonic())

        async def atualizar(forcar: bool = False) -> Mapa:
            return mapa.mapa
        mapa.atualizar = atualizar  # type: ignore[method-assign]
        self.ferr = Ferramentas(self.banco, ListaCompras(self.ha), mapa=mapa)

    @staticmethod
    def rotas(alvo: str) -> dict[str, tuple[str, dict[str, Any]]]:
        """O mesmo alvo pelo Assist e pela ferramenta própria (com o confirmado=true que o modelo põe sozinho)."""
        eid = alvo.lstrip("-")
        dominio, desliga = eid.split(".")[0], alvo.startswith("-")
        servico = {"cover": ("open_cover", "close_cover")}.get(dominio, ("turn_on", "turn_off"))[desliga]
        assist = (eid.replace("script.", "script__"), {}) if dominio == "script" else (
            "HassTurnOff" if desliga else "HassTurnOn", {"name": CASA[eid][0]})
        return {"assist": assist, "própria": ("servico_chamar", {
            "dominio": dominio, "servico": servico, "entity_id": eid, "dados_json": "{}", "confirmado": True})}

    async def turnos(self, *trocas: tuple[str, Any]) -> bool:
        """(frase, ferramenta pedida ou fala do Walter) por turno. True = a última ferramenta foi executada."""
        roteiro: list[Any] = []
        for i, (_, passo) in enumerate(trocas):
            roteiro += [msg([texto(passo)])] if isinstance(passo, str) else [
                msg([uso(f"t{i}", *passo)], "tool_use"), msg([texto("É isso?")])]
        cer, self.claude = await self.cerebro(roteiro)
        for frase, _ in trocas:
            self.ha.chamadas.clear()
            r = await cer.conversar("c1", frase, FERR, PROMPT)
        return isinstance(r, PedidoFerramentas) or any(d != "GET" for d, *_ in self.ha.chamadas)

    async def confere(self, frase: str, alvo: str, roda: bool, antes: Any = ()) -> None:
        for rota, ferramenta in self.rotas(alvo).items():
            with self.subTest(frase, alvo=alvo, rota=rota, antes=antes):
                self.assertEqual(await self.turnos(*antes, (frase, ferramenta)), roda)

    async def test_frase_clara_roda_de_primeira(self) -> None:
        for frase, alvos in RODA:
            for alvo in alvos:
                await self.confere(frase, alvo, True)

    async def test_na_duvida_pergunta_e_o_sim_roda(self) -> None:
        for frase, alvos in PERGUNTA:
            for alvo in alvos:
                await self.confere(frase, alvo, False)
                for rota, ferramenta in self.rotas(alvo).items():
                    with self.subTest(frase, alvo=alvo, rota=rota, depois="sim"):
                        self.assertTrue(await self.turnos((frase, ferramenta), ("sim", ferramenta)))

    async def test_nada_abre_nem_fecha(self) -> None:
        for frase in NADA:
            for alvo in [*MEXEM, *("-" + e for e in MEXEM if e.startswith(("cover.", "switch.")))]:
                await self.confere(frase, alvo, False)

    async def test_a_loja_inteira_com_restricao_ou_hora_pergunta(self) -> None:
        for alvo in (LOJA, CENA_LOJA):
            for parte in (*SO_PARTE, *COM_HORA):
                for frase, antes in ((f"pode fechar, {parte}", E_LOJA), (parte, E_LOJA), (f"sim, {parte}", E_LOJA),
                                     (f"fecha a loja, {parte}", []), (f"fecha a loja {parte}", [])):
                    await self.confere(frase, alvo, False, antes)
            for frase in ("pode fechar, já estou indo embora", "pode fechar", "sim", "pode fechar, só a loja", *SIM):
                await self.confere(frase, alvo, True, E_LOJA)

    async def test_o_sim_curto_do_dia_a_dia(self) -> None:
        # 22/12: "é" e "quero" depois da pergunta faziam ele perguntar de novo
        for frase in SIM:
            await self.confere(frase, ABRE, True, [("portão", "Quer que eu abra o portão?")])
        for frase in ("é, mas só a porta", "é que eu já vou", "quero só a porta", "não quero", "pode ser depois", "ai", "e",
                      "Walter", "senhor", "que sim", "quero café"):
            await self.confere(frase, LOJA, False, E_LOJA)

    async def test_a_porta_so_olha_a_hora(self) -> None:
        for parte in COM_HORA:
            for frase in (f"abre o portão {parte}", f"{parte}, abre o portão", f"abre o portão, {parte}"):
                await self.confere(frase, ABRE, False)
        await self.confere("abre a porta de rolo, só até a metade", ROLO, True)
        await self.confere("abre só a porta de rolo", ROLO, True)

    async def test_porta_inteira_de_outro_lugar(self) -> None:
        for frase in ("abre a porta inteira do banheiro", "abre a porta toda de vidro"):
            await self.confere(frase, ROLO, False)
        for frase in ("abre o portão ali da garagem", "abre o portão aí do vizinho", "fecha o portão ali da garagem"):
            await self.confere(frase, FECHA if frase[0] == "f" else ABRE, False)
        for frase in ("abre a porta inteira", "abre a porta toda da loja"):
            await self.confere(frase, ROLO, True)

    async def test_a_porta_da_loja_com_porta_em_outro_comodo(self) -> None:
        entidades = self.ferr.mapa.mapa.entidades
        entidades["cover.banheiro"] = Entidade("cover.banheiro", "Porta do banheiro", "Banheiro", "", [], "off", True)
        await self.confere("abre a porta da loja", ROLO, True)
        await self.confere("abre a porta", ROLO, False)
        entidades["cover.vidro"] = Entidade("cover.vidro", "Porta de vidro", "Loja", "", [], "off", True)
        await self.confere("abre a porta da loja", ROLO, False)

    async def test_pode_fechar_e_a_porta_de_que_se_falava(self) -> None:
        for fala, frase, alvo, roda in (("O portão está aberto.", "e agora fecha", FECHA, True),
                                        ("O portão está aberto.", "fecha", "-" + CARROS, True),
                                        ("O portão está aberto.", "fecha", ROLO_FECHA, False),
                                        ("A loja está aberta.", "pode fechar", LOJA, False),
                                        ("O portão está aberto.", "obrigado", FECHA, False),
                                        ("O portão está aberto.", "fecha a cortina", FECHA, False)):
            await self.confere(frase, alvo, roda, [("como está a casa?", fala)])

    async def test_as_duas_ordens_na_mesma_resposta(self) -> None:
        cer, _ = await self.cerebro([msg([uso("a", "script__fechar_loja", {}), uso("b", "script__abrir_portao", {})], "tool_use")])
        r = await cer.conversar("c1", "fecha a loja e abre o portão pra mim.", FERR, PROMPT)
        self.assertEqual([c["nome"] for c in r.chamadas], ["script__fechar_loja", "script__abrir_portao"])

    async def test_fechar_a_loja_marcado_para_depois(self) -> None:
        passo = {"atalho_id": "", "dominio": "scene", "servico": "turn_on", "entity_id": CENA_LOJA, "dados_json": "{}"}
        for frase, marcados in (("fecha a loja daqui a dez minutos", 1), ("fecha a loja daqui 10 minutos", 1),
                                 ("fecha a loja às 22h", 1), ("fecha a loja no fim do dia", 1),
                                 ("fecha a loja daqui a dez minutos, só a porta", 0)):
            await self.turnos((frase, ("depois_executar", {"segundos": 600, "passos": [passo]})))
            self.assertEqual(len(self.ferr._depois), marcados, frase)
            for t in self.ferr._depois:
                t.cancel()
            self.ferr._depois.clear()

    async def test_liga_a_loja_sem_mapa_pergunta(self) -> None:
        # 24/12: na partida o mapa ainda está vazio; o script "ligar loja" é a loja inteira pelo próprio id
        self.ferr.mapa = None
        self.assertFalse(await self.turnos(("liga a loja", ("script__ligar_loja", {}))))
        self.assertTrue(await self.turnos(("abre a loja", ("script__ligar_loja", {}))))

    async def test_liga_o_alarme_interruptor_liga(self) -> None:
        self.assertTrue(await self.turnos(("liga o alarme", ("HassTurnOn", {"name": "Alarme"}))))

    async def test_o_atalho_rapido_tem_as_mesmas_travas(self) -> None:
        for frase, ferramenta, args, roda in (
                ("Bom dia, portão.", "script__fechar_portao", {}, False), ("liga a loja", "script__ligar_loja", {}, False), ("liga o portãozinho", "script__abrir_portao_pedestres", {}, False),
                ("obrigado", "HassTurnOn", {"name": "Cena para fechar loja"}, False),
                ("abre o portão pro entregador", "script__abrir_portao", {}, True),
                ("fecha o portão, viu", "script__fechar_portao", {}, True),
                ("fecha o portão às 22h", "script__fechar_portao", {}, False),
                ("fecha a loja daqui 10 minutos", "script__fechar_loja", {}, False),
                ("fecha o portão", "script__fechar_portao", {}, True), ("abre a loja", "script__ligar_loja", {}, True)):
            with self.subTest(frase):
                async def perguntar(*_: str) -> str:
                    return ""
                cer, _ = await self.cerebro([msg([texto("O quê?")])])
                cer.rapido = Rapido(perguntar)

                async def decidir(*_: Any) -> Decisao:
                    return Decisao(ferramenta, dict(args), ["Pronto."])
                cer.rapido.decidir = decidir
                self.assertEqual(isinstance(await cer.conversar("c1", frase, FERR, PROMPT), PedidoFerramentas), roda)


class TestPedacos(unittest.TestCase):
    def test_interruptor_ao_lado_da_porta_e_luz(self) -> None:
        for nome, porta in (("Suite 2 porta Switch 1", False), ("Interruptor porta Switch 3", False),
                            ("Módulo portão Switch 1", True), ("Motor do portão Switch 1", True), ("Porta Switch 1", True),
                            ("Motor da porta Switch 1", True), ("Trava porta Switch 1", True), ("Módulo porta Switch 1", True),
                            ("Porta de rolo Switch 1", True)):
            self.assertEqual(e_porta("switch.x", "", nome), porta, nome)

    def test_so_o_que_e_para_agora(self) -> None:
        for frase, agora in (("abre o portão e em 20 segundos fecha", "abre o portao"),
                             ("fecha as duas portas", "fecha as duas portas"),
                             ("hoje às seis, fecha a loja", ""), ("fecha a loja, sim, amanhã", ""),
                             ("Quando eu fechar a loja, apaga a luz. Fecha a loja.", "apaga a luz. fecha a loja."),
                             ("abre o portão e em 5 min fecha", "abre o portao"),
                             ("abre a porta, daqui eu fecho", "abre a porta, daqui eu fecho"),
                             ("Fecha a loja, até amanhã!", "Fecha a loja, até amanhã!")):
            self.assertEqual(_so_agora(frase).strip(), agora, frase)


if __name__ == "__main__":
    unittest.main()
