"""Caminho rápido (1.12.0): comando simples decidido pelo modelo rápido, sem passar pelo Claude.

Rodar (na pasta purehome_agent):  python -m unittest tests.test_rapido -v
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent.walter import rapido as mod  # noqa: E402
from agent.walter.cerebro import PedidoFerramentas, Resposta  # noqa: E402
from agent.walter.rapido import Decisao, Rapido, interpretar  # noqa: E402
from test_walter import Base, msg, texto  # noqa: E402

LIGAR = {"name": "intent__HassTurnOn", "description": "Liga um aparelho",
         "input_schema": {"type": "object", "properties": {"name": {}, "area": {}, "domain": {}}}}
CENA = {"name": "script__diretoria_desligar_luzes", "description": "Desliga as luzes da diretoria",
        "input_schema": {"type": "object", "properties": {}}}
OLHAR = {"name": "script__verificar_portao", "description": "Olha o portão",
         "input_schema": {"type": "object", "properties": {"olhar_camera": {}}}}
ABRIR = {"name": "script__abrir_portao", "description": "Abre o portão", "input_schema": {"type": "object", "properties": {}}}
CTX = ("- names: Escritório\n  domain: light\n  areas: Administrativo\n- names: Sanca\n  domain: light\n  areas: Loja\n"
       "- names: TV da recepção\n  domain: media_player\n  areas: Recepção\n- names: Projetor\n  domain: switch\n"
       "  areas: Loja\n")
DESLIGAR = {**LIGAR, "name": "intent__HassTurnOff"}
FERR = [LIGAR, CENA, OLHAR, ABRIR]


def decisao(ferramenta: str, args: dict[str, Any], certeza: float = 0.95) -> str:
    return json.dumps({"rota": "rapida", "ferramenta": ferramenta, "args": args, "certeza": certeza,
                       "falas": ["Pronto.", "Feito.", "Luz acesa."]})


class ModeloFalso:
    def __init__(self, respostas: list[Any]) -> None:
        self.respostas, self.pedidos = list(respostas), []

    async def __call__(self, sistema: str, pedido: str) -> str:
        self.pedidos.append((sistema, pedido))
        r = self.respostas.pop(0)
        if isinstance(r, Exception):
            raise r
        if isinstance(r, float):
            await asyncio.sleep(r)
            return "{}"
        return r


class TestInterpretar(Base):
    async def test_so_aceita_o_que_esta_no_catalogo(self) -> None:
        validas = {f["name"]: f for f in FERR}
        d = interpretar(decisao("intent__HassTurnOn", {"name": "Escritório", "area": ""}), validas)
        self.assertEqual((d.ferramenta, d.args), ("intent__HassTurnOn", {"name": "Escritório"}))
        self.assertIsNone(interpretar(decisao("intent__Inventada", {"name": "x"}), validas))
        self.assertIsNone(interpretar(decisao("intent__HassTurnOn", {"brilho": 3}), validas))   # campo que não existe
        self.assertIsNone(interpretar(decisao("intent__HassTurnOn", {}), validas))              # sem alvo: casa inteira
        self.assertIsNone(interpretar('{"rota": "claude"}', validas))
        self.assertIsNone(interpretar("não é json", validas))
        self.assertIsNotNone(interpretar(decisao("script__diretoria_desligar_luzes", {}), validas))
        # "climate" como classe faria o Home Assistant recusar o pedido: sai, e a classe de verdade fica
        com_classe = {"intent__HassTurnOn": {**LIGAR, "input_schema": {"properties": {
            "name": {}, "domain": {}, "device_class": {"items": {"enum": ["outlet", "tv"]}}}}}}
        d = interpretar(decisao("intent__HassTurnOn", {"name": "Ar", "domain": ["climate"], "device_class": "climate"}),
                        com_classe)
        self.assertEqual(d.args, {"name": "Ar", "domain": ["climate"]})
        d = interpretar(decisao("intent__HassTurnOn", {"name": "TV", "device_class": ["tv", "climate"]}), com_classe)
        self.assertEqual(d.args, {"name": "TV", "device_class": ["tv"]})

    async def test_pergunta_e_frase_longa_nem_chegam_ao_modelo(self) -> None:
        modelo = ModeloFalso([])
        r = Rapido(modelo)
        for frase in ("quantos carros tem na frente da loja", "o portão está fechado?", "olha a câmera do portão",
                      "acende a luz e depois fecha o portão", "me lembra de ligar para o cliente amanhã",
                      " ".join(["palavra"] * 20)):
            self.assertIsNone(await r.decidir(frase, FERR, CTX), frase)
        self.assertEqual(modelo.pedidos, [])

    async def test_consulta_fica_fora_do_catalogo_e_demora_cai_no_claude(self) -> None:
        modelo = ModeloFalso([decisao("script__verificar_portao", {"olhar_camera": True}), 5.0, RuntimeError("fora")])
        r = Rapido(modelo)
        self.assertIsNone(await r.decidir("verifica o portão", FERR, CTX))
        self.assertNotIn("script__verificar_portao", modelo.pedidos[0][0])
        antes = mod.TIMEOUT_S
        mod.TIMEOUT_S = 0.05
        try:
            self.assertIsNone(await r.decidir("acende a luz do escritório", FERR, CTX))
        finally:
            mod.TIMEOUT_S = antes
        self.assertIsNone(await r.decidir("acende a luz do escritório", FERR, CTX))  # erro do portal

    async def test_lista_de_aparelhos_vai_enxuta_com_as_regras_da_casa(self) -> None:
        ctx = ("Static Context: An overview\n- names: Frente escritório\n  domain: light\n  areas: Administrativo\n"
               "- names: Portão\n  domain: cover\n")
        s = mod.montar_sistema(FERR, ctx, "Escritório e diretoria são o mesmo lugar.")
        self.assertIn("Frente escritório | light | Administrativo\nPortão | cover", s)
        self.assertNotIn("Static Context", s)
        self.assertIn("diretoria são o mesmo lugar", s)
        self.assertIn("sem lista", mod.aparelhos("sem lista"))  # formato desconhecido: vai como veio

    async def test_nome_do_aparelho_e_trocado_pelo_exato_ou_vai_para_o_claude(self) -> None:
        ctx = ("- names: Led mesas de trabalho escritório\n  domain: switch\n  areas: Administrativo\n"
               "- names: Led mesa Bruno, Mesa do Bruno\n  domain: switch\n  areas: Administrativo\n"
               "- names: Frente escritório\n  domain: light\n  areas: Administrativo\n")
        d = mod.Decisao("intent__HassTurnOn", {"name": "Led mesas de trabalho", "area": "Diretoria", "domain": "switch"}, [])
        self.assertTrue(mod.conferir_alvo(d, ctx))
        self.assertEqual(d.args, {"name": "Led mesas de trabalho escritório", "domain": ["switch"]})
        d = mod.Decisao("intent__HassTurnOn", {"name": "mesa do bruno"}, [])
        self.assertTrue(mod.conferir_alvo(d, ctx))
        self.assertEqual(d.args, {"name": "Mesa do Bruno"})
        self.assertFalse(mod.conferir_alvo(mod.Decisao("intent__HassTurnOn", {"name": "Abajur da sala"}, []), ctx))
        self.assertFalse(mod.conferir_alvo(mod.Decisao("intent__HassTurnOn", {"name": "Led"}, []), ctx))  # ambíguo
        d = mod.Decisao("intent__HassTurnOff", {"area": "administrativo", "domain": "light"}, [])
        self.assertTrue(mod.conferir_alvo(d, ctx))
        self.assertEqual(d.args, {"area": "Administrativo", "domain": ["light"]})
        self.assertFalse(mod.conferir_alvo(mod.Decisao("intent__HassTurnOff", {"area": "Diretoria"}, []), ctx))
        self.assertTrue(mod.conferir_alvo(mod.Decisao("script__x", {}, []), ctx))
        self.assertFalse(mod.conferir_alvo(mod.Decisao("intent__HassTurnOn", {"name": "x"}, []), "sem lista"))  # sem lista: Claude

    async def test_pouca_certeza_vai_para_o_claude(self) -> None:
        r = Rapido(ModeloFalso([decisao("intent__HassTurnOn", {"name": "Escritório"}, 0.5)]))
        self.assertIsNone(await r.decidir("acende aquela luz lá", FERR, CTX))


class TestRevisao1131(Base):
    """Achados da revisão de 07/12 (gstack + Fable)."""

    CASA = ("- names: Luz\n  domain: light\n  areas: Sala\n- names: Luz\n  domain: light\n  areas: Quarto\n"
            "- names: TV Sala\n  domain: media_player\n  areas: Sala\n- names: Social\n  domain: lock\n  areas: Hall\n")

    async def test_nome_repetido_precisa_do_comodo_e_o_comodo_tem_que_bater(self) -> None:
        d = mod.Decisao("intent__HassTurnOn", {"name": "luz", "area": "quarto"}, [])
        self.assertTrue(mod.conferir_alvo(d, self.CASA))
        self.assertEqual((d.args, d.dominio), ({"name": "Luz", "area": "Quarto"}, "light"))
        self.assertFalse(mod.conferir_alvo(mod.Decisao("intent__HassTurnOn", {"name": "Luz"}, []), self.CASA))
        # "TV do quarto" quando só existe a TV da sala: não troca de cômodo por conta própria
        self.assertFalse(mod.conferir_alvo(mod.Decisao("intent__HassTurnOn", {"name": "TV", "area": "Quarto"}, []), self.CASA))
        # cômodo que a pessoa falou e a casa não tem: não liga a única TV que existe
        d = mod.Decisao("intent__HassTurnOn", {"name": "TV", "area": "Porão"}, [])
        self.assertFalse(mod.conferir_alvo(d, self.CASA, "liga a tv do porão"))
        # cômodo que só o modelo inventou (não está na frase): vale o nome
        d = mod.Decisao("intent__HassTurnOn", {"name": "TV", "area": "Diretoria"}, [])
        self.assertTrue(mod.conferir_alvo(d, self.CASA, "liga a tv"))
        self.assertEqual(d.args, {"name": "TV Sala"})
        d = mod.Decisao("intent__HassTurnOn", {"name": "TV", "area": "Sala"}, [])
        self.assertTrue(mod.conferir_alvo(d, self.CASA))
        self.assertEqual(d.args, {"name": "TV Sala"})

    async def test_sem_aparelho_e_sem_comodo_nao_passa(self) -> None:
        self.assertFalse(mod.conferir_alvo(mod.Decisao("intent__HassTurnOff", {"domain": "light"}, []), self.CASA))

    async def test_certeza_fora_de_zero_a_um_nao_passa(self) -> None:
        validas = {f["name"]: f for f in FERR}
        for ruim in ("NaN", "Infinity", "7", "true", '"0.99"'):
            texto = decisao("intent__HassTurnOn", {"name": "Escritório"}).replace("0.95", ruim)
            d = interpretar(texto, validas)
            self.assertFalse(d is not None and mod.CERTEZA_MIN <= d.certeza <= 1, ruim)
        r = Rapido(ModeloFalso([decisao("intent__HassTurnOn", {"name": "Escritório"}).replace("0.95", "NaN")]))
        self.assertIsNone(await r.decidir("acende a luz do escritório", FERR, CTX))

    async def test_consulta_com_qualquer_nome_nunca_e_decorada(self) -> None:
        for nome in ("calendar__get_events", "todo__get_items", "intent__HassGetState", "llm__GetDateTime",
                     "GetLiveContext", "script__verificar_portao"):
            self.assertTrue(mod.CONSULTA.search(nome), nome)
        self.assertFalse(mod.CONSULTA.search("intent__HassTurnOn"))
        r = Rapido(ModeloFalso([]))
        r.aprender_do_claude("o que tem na agenda hoje", "", "calendar__get_events", {}, "Hoje tem dentista às 15h.")
        self.assertEqual(r.frases, {})

    async def test_pedido_relativo_ou_pessoal_nem_chega_ao_modelo(self) -> None:
        modelo = ModeloFalso([])
        r = Rapido(modelo)
        for frase in ("aumenta a luz da sala", "desliga ela", "liga a minha luz", "apaga aquela do canto"):
            self.assertIsNone(await r.decidir(frase, FERR, CTX), frase)
        self.assertEqual(modelo.pedidos, [])

    async def test_portal_lento_tira_o_atalho_da_frente_por_um_minuto(self) -> None:
        modelo = ModeloFalso([RuntimeError("fora")])
        r = Rapido(modelo)
        self.assertIsNone(await r.decidir("acende a luz do escritório", FERR, CTX))
        self.assertIsNone(await r.decidir("apaga a luz do escritório", FERR, CTX))
        self.assertEqual(len(modelo.pedidos), 1)  # a segunda nem tentou
        r._pausa_ate = 0
        modelo.respostas.append(decisao("intent__HassTurnOn", {"name": "Escritório"}))
        self.assertIsNotNone(await r.decidir("acende a luz do escritório", FERR, CTX))

    async def test_regra_da_casa_e_comodo_contam_na_revisao_por_assunto(self) -> None:
        r = Rapido(ModeloFalso([]), regras_da_casa="Escritório e diretoria são o mesmo lugar.")
        r.memorias_mudaram("")
        r.lembrar("liga a luz", "Escritório", mod.Decisao("script__x", {}, ["Pronto."]))
        r.lembrar("liga a tv", "Sala", mod.Decisao("script__y", {}, ["Pronto."]))
        r.memorias_mudaram("- No escritório a luz é só o spot")
        self.assertEqual(list(r.frases), ["sala|liga a tv"])
        r.regras_da_casa = "Escritório e diretoria são o mesmo lugar. A TV da sala é o telão."
        r.memorias_mudaram("- No escritório a luz é só o spot")
        self.assertEqual(r.frases, {})

    async def test_so_o_comodo_sem_aparelho_nem_tipo_e_acao_sensivel(self) -> None:
        from agent.walter.cerebro import e_sensivel_assist

        self.assertTrue(e_sensivel_assist("intent__HassTurnOn", {"area": "Garagem"}))
        self.assertTrue(e_sensivel_assist("intent__HassTurnOff", {"floor": "Térreo"}))
        self.assertFalse(e_sensivel_assist("intent__HassTurnOn", {"area": "Sala", "domain": ["light"]}))
        self.assertFalse(e_sensivel_assist("intent__HassTurnOn", {"name": "Abajur"}))
        self.assertFalse(e_sensivel_assist("intent__HassGetState", {"name": "Portão"}))
        self.assertFalse(e_sensivel_assist("calendar__get_events", {}))


class TestNoCerebro(Base):
    async def test_fechadura_com_nome_inocente_nao_fura_a_trava(self) -> None:
        from agent.walter.voz import Voz

        casa = "- names: Social\n  domain: lock\n  areas: Hall\n"
        cer, claude = await self.cerebro([msg([texto("Pela voz não dá para destrancar.")])])
        cer.ferramentas.voz = Voz(self.banco, None, False, "app", "Walter")
        cer.rapido = Rapido(ModeloFalso([decisao("intent__HassTurnOff", {"name": "Social"})]))
        r = await cer.conversar("c1", "desliga a social", FERR + [DESLIGAR], casa)
        self.assertEqual(r, Resposta("Pela voz não dá para destrancar.", False))

    async def test_frase_decorada_e_conferida_de_novo_contra_a_casa(self) -> None:
        modelo = ModeloFalso([decisao("intent__HassTurnOn", {"name": "Sanca"}), '{"rota": "claude"}'])
        r = Rapido(modelo)
        d = await r.decidir("liga a sanca", FERR, CTX)
        r.lembrar("liga a sanca", "", d)
        self.assertEqual((await r.decidir("liga a sanca", FERR, CTX)).origem, "memória")
        sem_sanca = CTX.replace("- names: Sanca\n  domain: light\n  areas: Loja\n", "")
        self.assertIsNone(await r.decidir("liga a sanca", FERR, sem_sanca))  # o aparelho saiu da casa
        self.assertEqual((len(modelo.pedidos), r.frases), (2, {}))

    async def test_fechadura_de_nome_inocente_tambem_e_barrada_pelo_claude(self) -> None:
        from test_walter import uso
        from agent.walter.voz import Voz

        casa = "- names: Social\n  domain: lock\n  areas: Hall\n"
        cer, claude = await self.cerebro([msg([uso("t1", "intent__HassTurnOff", {"name": "Social"})], "tool_use"),
                                          msg([texto("Pela voz não dá para destrancar.")])])
        cer.ferramentas.voz = Voz(self.banco, None, False, "app", "Walter")
        r = await cer.conversar("c1", "desliga a social", FERR + [DESLIGAR], casa)
        self.assertEqual(r, Resposta("Pela voz não dá para destrancar.", False))  # nunca virou pedido ao HA
        self.assertIn("Nada foi feito", str(claude.pedidos[1]["messages"][-1]["content"]))

    async def test_sem_resultado_do_ha_nao_repete_a_acao(self) -> None:
        cer, claude = await self.cerebro([])
        cer.rapido = Rapido(ModeloFalso([decisao("script__diretoria_desligar_luzes", {})]))
        r = await cer.conversar("c1", "desliga as luzes da diretoria", FERR, CTX)
        fim = await cer.continuar(r.rodada, [{"id": "outro", "conteudo": {}, "erro": False}])
        self.assertIn("não recebi a confirmação", fim.texto)
        self.assertEqual((claude.pedidos, cer.rapido.frases), ([], {}))

    async def test_frase_decorada_de_portao_nao_fura_a_trava(self) -> None:
        from agent.walter.voz import Voz

        cer, claude = await self.cerebro([msg([texto("Pela voz não dá.")])])
        cer.ferramentas.voz = Voz(self.banco, None, False, "app", "Walter")
        cer.rapido = Rapido(ModeloFalso([]))
        cer.rapido.lembrar("abre o portão", "", mod.Decisao("script__abrir_portao", {}, ["Pronto."]))
        r = await cer.conversar("c1", "abre o portão", FERR, CTX)
        self.assertEqual(r, Resposta("Pela voz não dá.", False))
        self.assertEqual(len(claude.pedidos), 1)

    async def test_luz_do_comodo_sem_script_fica_com_o_claude(self) -> None:
        cer, claude = await self.cerebro([msg([texto("Qual luz?")])])
        cer.rapido = Rapido(ModeloFalso([decisao("intent__HassTurnOn", {"area": "Sala", "domain": "light"})]))
        r = await cer.conversar("c1", "acende a luz da sala", FERR, "- names: Luz\n  domain: light\n  areas: Sala\n")
        self.assertEqual(r, Resposta("Qual luz?", True))

    async def test_quem_tem_combinado_pessoal_nao_usa_o_atalho(self) -> None:
        cer, claude = await self.cerebro([msg([texto("Qual luz?")])])
        modelo = ModeloFalso([])
        cer.rapido = Rapido(modelo)
        bruno = self.banco.salvar_pessoa("Bruno", ha_user_id="u-bruno")
        self.banco.lembrar("Comigo é só o abajur", "preferencia", bruno.id)
        await cer.conversar("c1", "acende a luz do escritório", FERR, CTX,
                            usuario={"id": "u-bruno", "nome": "Bruno", "admin": True})
        self.assertEqual(modelo.pedidos, [])

    async def test_preferencia_pessoal_de_outro_assunto_nao_tira_o_atalho(self) -> None:
        # 12/12: o cadastro gravou "prefere respostas curtas" e "Ligar luz diretoria." passou a ir pelo Claude
        cer, claude = await self.cerebro([])
        modelo = ModeloFalso([decisao("intent__HassTurnOn", {"name": "Sanca"})])
        cer.rapido = Rapido(modelo)
        ana = self.banco.salvar_pessoa("Ana", ha_user_id="u-ana")
        self.banco.lembrar("Prefere respostas curtas e diretas, no máximo duas frases.", "preferencia", ana.id)
        self.banco.lembrar("Gosta do escritório a 23 graus.", "preferencia", ana.id)
        r = await cer.conversar("c1", "Acende a sanca.", FERR, CTX,
                                usuario={"id": "u-ana", "nome": "Ana", "admin": True})
        self.assertIsInstance(r, PedidoFerramentas)
        self.assertEqual(len(modelo.pedidos), 1)
        self.assertEqual(claude.pedidos, [])

    async def test_preferencia_pessoal_do_mesmo_assunto_fica_com_o_claude(self) -> None:
        # "23 graus" fala do ar: "ligar o ar da diretoria" segue pelo Claude, que liga já na temperatura dela
        cer, claude = await self.cerebro([msg([texto("Ligado em 23.")])])
        modelo = ModeloFalso([])
        cer.rapido = Rapido(modelo)
        ana = self.banco.salvar_pessoa("Ana", ha_user_id="u-ana")
        self.banco.lembrar("Gosta do escritório a 23 graus.", "preferencia", ana.id)
        await cer.conversar("c1", "Ligar o ar da diretoria.", FERR, CTX,
                            usuario={"id": "u-ana", "nome": "Ana", "admin": True})
        self.assertEqual(modelo.pedidos, [])

    async def test_com_preferencia_pessoal_a_frase_nao_vira_decorada_da_casa(self) -> None:
        # revisão de 13/12: o Claude aplica o gosto de uma pessoa; decorar a frase passaria esse gosto para todos
        from test_walter import uso

        cer, claude = await self.cerebro([msg([uso("t1", "intent__HassTurnOn", {"name": "Sanca"})], "tool_use"),
                                          msg([texto("Acesa.")])])
        cer.rapido = Rapido(ModeloFalso(['{"rota": "claude"}']))
        ana = self.banco.salvar_pessoa("Ana", ha_user_id="u-ana")
        self.banco.lembrar("Prefere respostas curtas.", "preferencia", ana.id)
        r = await cer.conversar("c1", "Acende a sanca.", FERR, CTX, usuario={"id": "u-ana", "nome": "Ana", "admin": True})
        await cer.continuar(r.rodada, [{"id": r.chamadas[0]["id"], "conteudo": {"success": True}, "erro": False}])
        self.assertEqual(dict(cer.rapido.frases), {})

    async def test_comando_simples_nao_passa_pelo_claude_e_a_frase_fica_lembrada(self) -> None:
        cer, claude = await self.cerebro([])
        modelo = ModeloFalso([decisao("intent__HassTurnOn", {"name": "Escritório"})])
        cer.rapido = Rapido(modelo)
        r = await cer.conversar("c1", "acende a luz do escritório", FERR, CTX)
        self.assertIsInstance(r, PedidoFerramentas)
        self.assertEqual(r.chamadas[0]["nome"], "intent__HassTurnOn")
        self.assertIn("Escritório | light | Administrativo", modelo.pedidos[0][0])
        fim = await cer.continuar(r.rodada, [{"id": r.chamadas[0]["id"], "conteudo": {"success": True}, "erro": False}])
        self.assertIsInstance(fim, Resposta)
        self.assertIn(fim.texto, ("Pronto.", "Feito.", "Luz acesa.", *mod.VARIADAS))
        self.assertEqual(claude.pedidos, [])
        # a mesma frase de novo: nem o modelo rápido é chamado, e a confirmação não repete
        r2 = await cer.conversar("c1", "Acende a luz do escritório.", FERR, CTX)
        fim2 = await cer.continuar(r2.rodada, [{"id": r2.chamadas[0]["id"], "conteudo": {}, "erro": False}])
        self.assertEqual(len(modelo.pedidos), 1)
        self.assertNotEqual(fim2.texto, fim.texto)

    async def test_depois_do_atalho_o_claude_sabe_o_que_ja_foi_feito(self) -> None:
        cer, claude = await self.cerebro([msg([texto("A do meio é a principal.")])])
        cer.rapido = Rapido(ModeloFalso([decisao("intent__HassTurnOn", {"name": "Escritório"})]))
        r = await cer.conversar("c1", "acende a luz do escritório", FERR, CTX)
        await cer.continuar(r.rodada, [{"id": r.chamadas[0]["id"], "conteudo": {}, "erro": False}])
        await cer.conversar("c1", "qual delas é a principal?", FERR, CTX)
        mensagens = claude.pedidos[0]["messages"]
        self.assertIn("já foi executado", mensagens[0]["content"][0]["text"])
        self.assertEqual(mensagens[1]["role"], "assistant")

    async def test_erro_no_home_assistant_cai_no_claude_e_esquece_a_frase(self) -> None:
        cer, claude = await self.cerebro([msg([texto("Não achei essa luz. Qual cômodo?")])])
        modelo = ModeloFalso([decisao("intent__HassTurnOn", {"name": "Escritório"})])
        cer.rapido = Rapido(modelo)
        r = await cer.conversar("c1", "acende a luz do escritório", FERR, CTX)
        fim = await cer.continuar(r.rodada, [{"id": r.chamadas[0]["id"], "conteudo": {"error": "x"}, "erro": True}])
        self.assertEqual(fim, Resposta("Não achei essa luz. Qual cômodo?", True))
        self.assertEqual(claude.pedidos[0]["messages"][0]["content"][1]["text"], "acende a luz do escritório")
        self.assertEqual(cer.rapido.frases, {})
        self.assertEqual((cer.diario[-1]["rota"], cer.diario[-1]["ferramentas"]), ("claude", []))
        # resposta a uma pergunta do Walter não é comando novo: vai direto ao Claude
        claude.roteiro.append(msg([texto("Beleza.")]))
        await cer.conversar("c1", "o da frente", FERR, CTX)
        self.assertEqual(len(modelo.pedidos), 1)

    async def test_frases_aprendidas_sobrevivem_ao_reinicio(self) -> None:
        arq = Path(self.tmp.name) / "walter_rapido.json"
        r = Rapido(ModeloFalso([decisao("intent__HassTurnOn", {"name": "Escritório"})]), arquivo=arq)
        d = await r.decidir("acende a luz do escritório", FERR, CTX, "Loja")
        r.lembrar("acende a luz do escritório", "Loja", d)
        novo = Rapido(ModeloFalso([]), arquivo=arq)  # reiniciou: nem chama o modelo
        d2 = await novo.decidir("Acende a luz do escritório!", FERR, CTX, "Loja")
        self.assertEqual((d2.ferramenta, d2.args, d2.origem), ("intent__HassTurnOn", {"name": "Escritório"}, "memória"))
        novo.esquecer("acende a luz do escritório", "Loja")
        self.assertEqual(Rapido(ModeloFalso([]), arquivo=arq).frases, {})
        self.assertIn('"frases"', arq.read_text())
        arq.write_text("lixo")
        self.assertEqual(Rapido(ModeloFalso([]), arquivo=arq).frases, {})  # arquivo estragado não derruba

    async def test_licao_nova_so_mexe_nas_frases_do_mesmo_assunto(self) -> None:
        arq = Path(self.tmp.name) / "walter_rapido.json"
        cer, _ = await self.cerebro([])
        modelo = ModeloFalso([decisao("intent__HassTurnOn", {"name": "TV da recepção"}),
                              decisao("intent__HassTurnOn", {"name": "Escritório"}),
                              decisao("intent__HassTurnOn", {"name": "Projetor"})])
        cer.rapido = Rapido(modelo, arquivo=arq)
        self.banco.lembrar("Quando falarem telão é a TV da recepção", "fato")
        for conversa, frase in (("c1", "liga o telão"), ("c2", "acende a luz do escritório")):
            r = await cer.conversar(conversa, frase, FERR, CTX)
            await cer.continuar(r.rodada, [{"id": r.chamadas[0]["id"], "conteudo": {}, "erro": False}])
        self.assertIn("telão é a TV da recepção", modelo.pedidos[0][0])
        self.assertEqual(len(cer.rapido.frases), 2)
        self.banco.lembrar("O telão agora é o projetor", "fato")
        await cer.conversar("c3", "liga o telão", FERR, CTX)   # mesmo assunto: pergunta de novo ao modelo
        self.assertEqual(len(modelo.pedidos), 3)
        self.assertEqual(list(cer.rapido.frases), ["|acende a luz do escritorio"])  # o resto do que aprendeu ficou
        # reiniciou: o que já foi levado em conta não conta como lição nova
        novo = Rapido(ModeloFalso([]), arquivo=arq)
        novo.memorias_mudaram("\n".join(f"- {m.texto}" for m in self.banco.buscar(limite=40)))
        self.assertEqual(len(novo.frases), 1)

    async def test_aprende_com_o_claude_o_comando_que_o_atalho_nao_pegou(self) -> None:
        from test_walter import uso

        cer, claude = await self.cerebro([
            msg([uso("t1", "intent__HassTurnOn", {"name": "Sanca"})], "tool_use"), msg([texto("Sanca ligada.")]),
            msg([uso("t2", "intent__HassTurnOn", {"name": "Sanca"})], "tool_use"), msg([texto("Subi um pouco.")]),
        ])
        modelo = ModeloFalso(['{"rota": "claude"}', '{"rota": "claude"}'])
        cer.rapido = Rapido(modelo)
        r = await cer.conversar("c1", "liga a sanca", FERR, CTX)
        fim = await cer.continuar(r.rodada, [{"id": "t1", "conteudo": {}, "erro": False}])
        self.assertEqual(fim.texto, "Sanca ligada.")
        r2 = await cer.conversar("c2", "liga a sanca", FERR, CTX)   # agora vai direto, sem modelo nenhum
        self.assertEqual(r2.chamadas[0]["args"], {"name": "Sanca"})
        fim2 = await cer.continuar(r2.rodada, [{"id": r2.chamadas[0]["id"], "conteudo": {}, "erro": False}])
        self.assertIn(fim2.texto, ("Sanca ligada.", "Pronto.", "Feito.", *mod.VARIADAS))
        self.assertEqual((len(modelo.pedidos), len(claude.pedidos)), (1, 2))
        # pedido relativo ("aumenta um pouco") nunca é decorado
        r3 = await cer.conversar("c3", "aumenta um pouco a sanca", FERR, CTX)
        await cer.continuar(r3.rodada, [{"id": "t2", "conteudo": {}, "erro": False}])
        self.assertEqual(len(cer.rapido.frases), 1)

    async def test_nao_era_isso_esquece_a_frase_aprendida(self) -> None:
        cer, claude = await self.cerebro([msg([texto("Desculpa, qual era?")])])
        cer.rapido = Rapido(ModeloFalso([decisao("intent__HassTurnOn", {"name": "Escritório"})]))
        r = await cer.conversar("c1", "acende a luz do escritório", FERR, CTX)
        await cer.continuar(r.rodada, [{"id": r.chamadas[0]["id"], "conteudo": {}, "erro": False}])
        self.assertEqual(len(cer.rapido.frases), 1)
        await cer.conversar("c1", "não era isso", FERR, CTX)
        self.assertEqual(cer.rapido.frases, {})
        # a mesma frase de novo não volta ao modelo rápido (ele decidiria igual): fica com o Claude
        claude.roteiro.append(msg([texto("Qual luz você quer?")]))
        r2 = await cer.conversar("c2", "acende a luz do escritório", FERR, CTX)
        self.assertEqual(r2, Resposta("Qual luz você quer?", True))
        # e o Claude executar alguma coisa não devolve a frase ao atalho: o HA aceitar não prova que ele acertou
        cer.rapido.aprender_do_claude("acende a luz do escritório", "", "intent__HassTurnOn", {"name": "Escritório"}, "Pronto.")
        self.assertEqual(cer.rapido.frases, {})

    async def test_portao_travado_pela_voz_nao_usa_o_atalho(self) -> None:
        from agent.walter.voz import Voz

        cer, claude = await self.cerebro([msg([texto("Pela voz não dá para abrir o portão.")])])
        cer.ferramentas.voz = Voz(self.banco, None, False, "app", "Walter")
        cer.rapido = Rapido(ModeloFalso([decisao("script__abrir_portao", {})]))
        r = await cer.conversar("c1", "abre o portão", FERR, CTX)
        self.assertEqual(r, Resposta("Pela voz não dá para abrir o portão.", False))
        self.assertEqual(len(claude.pedidos), 1)

    async def test_sem_caminho_rapido_tudo_como_antes(self) -> None:
        cer, claude = await self.cerebro([msg([texto("Qual luz?")])])
        r = await cer.conversar("c1", "acende a luz do escritório", FERR, CTX)
        self.assertEqual(r, Resposta("Qual luz?", True))


FECHAR_LOJA = {"name": "script__fechar_loja", "description": "Fecha a loja", "input_schema": {"type": "object", "properties": {}}}
FECHAR_PORTAO = {**FECHAR_LOJA, "name": "script__fechar_portao", "description": "Fecha o portão"}
LOJA = FERR + [FECHAR_LOJA, FECHAR_PORTAO]


class TestNaDuvidaPergunta(Base):
    """08/12, 12:13: "Pode fechar, já saí" (depois de abrir o portão) fechou a loja inteira. 1.16.2."""

    async def test_a_pessoa_precisa_dizer_o_que_o_script_mexe(self) -> None:
        c = mod.script_citado
        self.assertFalse(c("script__fechar_loja", "Pode fechar, já saí."))
        self.assertTrue(c("script__fechar_loja", "pode fechar a loja"))
        self.assertTrue(c("script__abrir_portao", "Abra o portão pra mim"))
        self.assertTrue(c("script__fechar_portao", "fecha os portões"))
        self.assertFalse(c("script__fechar_porta_rolo", "fecha o portão"))
        self.assertTrue(c("script__diretoria_ligar_tudo", "Ligar diretoria."))
        self.assertFalse(c("script__loja_desligar_luzes", "apaga as luzes"))
        self.assertTrue(c("intent__HassTurnOn", "liga"))  # só scripts: aparelho tem a conferência de nome
        # o que a casa ensinou vale: escritório é a diretoria
        self.assertFalse(c("script__diretoria_desligar_luzes", "apaga as luzes do escritório"))
        self.assertTrue(c("script__diretoria_desligar_luzes", "apaga as luzes do escritório",
                          "- escritório e diretoria são o mesmo lugar"))
        self.assertFalse(c("script__fechar_loja", "pode fechar, já saí", "- fechar a loja apaga tudo e baixa a porta"))
        # 10/12: "desliga as luzes do administrativo" apagou a diretoria; as regras vinham numa linha só
        regras = "Deixe as luzes da loja acesas de dia. 'Escritório' e 'diretoria' são o mesmo lugar. Fechei é fechar a loja."
        self.assertFalse(c("script__diretoria_desligar_luzes", "desliga as luzes do administrativo.", regras))
        self.assertFalse(c("script__diretoria_desligar_luzes", "apaga as luzes da loja", regras))
        self.assertTrue(c("script__diretoria_desligar_luzes", "apaga as luzes do escritório", regras))
        # 13/12 (achado da revisão do dia anterior): palavra comum numa memória ("pode") não cita a loja; loja e portão só ditos pela pessoa
        self.assertFalse(c("script__fechar_loja", "Pode fechar, já saí.", "- O gerente pode fechar a loja sozinho."))
        self.assertFalse(c("script__fechar_loja", "fechei", regras))  # apelido ensinado: o Claude decide
        self.assertFalse(c("script__abrir_portao", "abre o portãozinho", "- Portãozinho é o portão social."))

    async def test_o_atalho_nao_fecha_a_loja_sem_a_pessoa_falar_loja(self) -> None:
        r = Rapido(ModeloFalso([decisao("script__fechar_loja", {}, 1.0), decisao("script__fechar_loja", {}, 1.0)]))
        self.assertIsNone(await r.decidir("Pode fechar, já saí.", LOJA, CTX))
        self.assertEqual((await r.decidir("pode fechar a loja", LOJA, CTX)).ferramenta, "script__fechar_loja")
        # frase decorada antes desta versão também não roda mais sozinha, e o Claude acertar não a devolve ao atalho
        r.lembrar("pode fechar", "", mod.Decisao("script__fechar_loja", {}, ["Pronto."]))
        r.respostas = []
        self.assertIsNone(await Rapido(ModeloFalso(['{"rota": "claude"}']), frases=r.frases).decidir("pode fechar", LOJA, CTX))
        r.aprender_do_claude("fecha aí", "", "script__fechar_portao", {}, "Pronto.")
        self.assertNotIn("|fecha ai", r.frases)

    async def test_o_claude_tambem_nao_fecha_a_loja_por_conta_propria(self) -> None:
        from test_walter import uso

        cer, claude = await self.cerebro([msg([uso("t1", "script__fechar_loja", {})], "tool_use"),
                                          msg([texto("É para fechar o portão?")])])
        r = await cer.conversar("c1", "Pode fechar, já saí.", LOJA, CTX)
        self.assertEqual(r, Resposta("É para fechar o portão?", True))  # nada chegou ao Home Assistant
        self.assertIn("Não executei", str(claude.pedidos[1]["messages"][-1]["content"]))

    async def test_pode_fechar_depois_de_abrir_o_portao_fecha_o_portao(self) -> None:
        from test_walter import uso

        cer, claude = await self.cerebro([msg([uso("t1", "script__fechar_portao", {})], "tool_use")])
        cer.rapido = Rapido(ModeloFalso([decisao("script__abrir_portao", {}), decisao("script__fechar_loja", {}, 1.0)]))
        r = await cer.conversar("c1", "Abra o portão pra mim", LOJA, CTX)
        await cer.continuar(r.rodada, [{"id": r.chamadas[0]["id"], "conteudo": {"success": True}, "erro": False}])
        r = await cer.conversar("c1", "Pode fechar, já saí.", LOJA, CTX)
        self.assertIsInstance(r, PedidoFerramentas)
        self.assertEqual([c["nome"] for c in r.chamadas], ["script__fechar_portao"])  # o portão de que se falava

    async def test_desligar_o_comodo_inteiro_so_com_tudo(self) -> None:
        """08/12, 13:03: "desligar o ar da diretoria" chegou como "Desligar a diretoria." e apagou a sala. 1.16.3."""
        from test_walter import uso

        tudo = {**FECHAR_LOJA, "name": "script__diretoria_desligar_tudo"}
        c = mod.script_citado
        self.assertFalse(c("script__diretoria_desligar_tudo", "Desligar a diretoria."))
        self.assertTrue(c("script__diretoria_desligar_tudo", "desliga tudo na diretoria"))
        self.assertTrue(c("script__diretoria_desligar_tudo", "apaga a diretoria inteira"))
        self.assertTrue(c("script__diretoria_ligar_tudo", "Ligar diretoria."))  # ligar não assusta ninguém
        self.assertTrue(c("script__diretoria_desligar_luzes", "desliga as luzes da diretoria"))
        cer, claude = await self.cerebro([msg([uso("t1", "script__diretoria_desligar_tudo", {})], "tool_use"),
                                          msg([texto("Desligo tudo na diretoria, ou só uma coisa?")]),
                                          msg([uso("t2", "script__diretoria_desligar_tudo", {})], "tool_use")])
        cer.rapido = Rapido(ModeloFalso([decisao("script__diretoria_desligar_tudo", {})]))
        r = await cer.conversar("c1", "Desligar a diretoria.", LOJA + [tudo], CTX)
        self.assertEqual(r, Resposta("Desligo tudo na diretoria, ou só uma coisa?", True))
        self.assertIn("lugar inteiro", str(claude.pedidos[1]["messages"][-1]["content"]))
        r = await cer.conversar("c1", "tudo", LOJA + [tudo], CTX)
        self.assertEqual([x["nome"] for x in r.chamadas], ["script__diretoria_desligar_tudo"])

    async def test_cada_pedido_respondido_fica_no_diario(self) -> None:
        cer, claude = await self.cerebro([msg([texto("São dez horas.")])])
        cer.rapido = Rapido(ModeloFalso([decisao("script__abrir_portao", {}), '{"rota": "claude"}']))
        r = await cer.conversar("c1", "Abra o portão pra mim", LOJA, CTX)
        await cer.continuar(r.rodada, [{"id": r.chamadas[0]["id"], "conteudo": {"success": True}, "erro": False}])
        await cer.conversar("c1", "diz a hora", LOJA, CTX)
        a, b = cer.diario
        self.assertEqual((a["pedido"], a["rota"], a["ferramentas"]), ("Abra o portão pra mim", "rapido", ["script__abrir_portao {}"]))
        self.assertEqual((b["pedido"], b["rota"], b["ferramentas"], b["resposta"]), ("diz a hora", "claude", [], "São dez horas."))

    async def test_depois_do_sim_a_rotina_roda(self) -> None:
        from test_walter import uso

        cer, claude = await self.cerebro([msg([texto("É para fechar a loja?")]),
                                          msg([uso("t1", "script__fechar_loja", {})], "tool_use")])
        await cer.conversar("c1", "estou indo embora", LOJA, CTX)
        r = await cer.conversar("c1", "sim", LOJA, CTX)
        self.assertEqual([c["nome"] for c in r.chamadas], ["script__fechar_loja"])


if __name__ == "__main__":
    import unittest
    unittest.main()


class TestFalasVariadas(Base):
    def test_nao_repete_as_ultimas_e_varia(self):
        """1.16.8. Bruno (08/12): "ele tá muito repetitivo". A frase decorada tinha sempre as mesmas três respostas."""
        r = Rapido(ModeloFalso([]))
        d = Decisao("script__x", {}, ["Pronto.", "Feito.", "Luz acesa."])
        ditas = [r.fala(d) for _ in range(60)]
        for i in range(4, len(ditas)):
            self.assertNotIn(ditas[i], ditas[i - 4:i])
        self.assertGreater(len(set(ditas)), 6)
        self.assertIn("Luz acesa.", ditas)
        self.assertFalse([f for f in ditas if f.endswith("?")])
