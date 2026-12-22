"""Testes da 1.5.0: correções viram preferência permanente, gatilhos por voz, "o que você sabe de mim?", "esquece isso"
e oferta de cadastro para um usuário do HA que ainda não é ninguém da casa. Nomes inventados.

Rodar (na pasta purehome_agent):  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter.aprender import aprender, e_preferencia, ler_gatilho, texto_combinados  # noqa: E402
from agent.walter.conhecer import Quem  # noqa: E402
from agent.walter.persona import montar_sistema  # noqa: E402
from test_walter import Base, _contexto_do_pedido, msg, texto, uso  # noqa: E402


class TestDetector(unittest.TestCase):
    def test_preferencias(self) -> None:
        for frase in ("Fala mais curto", "fala mais curto, por favor", "Não me chama de senhor",
                      "nunca mais me chame de senhor", "me chama de Bru", "para de me chamar de senhor",
                      "não precisa confirmar toda vez", "prefiro a luz mais baixa à noite",
                      "não gosto quando você repete o pedido", "da próxima vez avisa antes",
                      "seja mais direto", "menos enrolação"):
            self.assertTrue(e_preferencia(frase), frase)

    def test_pedidos_para_agora_nao_sao_preferencia(self) -> None:
        for frase in ("fala mais alto a TV", "aumenta o volume", "para de tocar", "liga a luz do escritório",
                      "põe música mais alto", "qual a previsão para amanhã?", "chama o elevador"):
            self.assertFalse(e_preferencia(frase), frase)

    def test_gatilho(self) -> None:
        self.assertEqual(ler_gatilho("Quando eu disser 'cheguei', liga a sala."), ("cheguei", "liga a sala"))
        self.assertEqual(ler_gatilho("quando eu falar boa noite, você apaga tudo e liga o ar do quarto"),
                         ("boa noite", "apaga tudo e liga o ar do quarto"))
        self.assertEqual(ler_gatilho('Sempre que eu disser "fui", desliga o escritório'), ("fui", "desliga o escritório"))
        self.assertEqual(ler_gatilho("quando eu disser 'cinema' acende só os LEDs"), ("cinema", "acende só os LEDs"))
        self.assertIsNone(ler_gatilho("liga a sala"))
        self.assertIsNone(ler_gatilho("quando eu chegar liga a sala"))  # horário/presença é automação (etapa 2)


class TestAprender(Base):
    def test_combinado_sensivel_nao_e_guardado_nem_disparado(self) -> None:
        # achado da revisão de 17/12 (regras 1 e 2): "quando eu disser tchau, fecha a loja" virava combinado que o
        # Walter fazia "sem perguntar" ao ouvir só "tchau"
        for frase in ("quando eu disser 'tchau', fecha a loja", "quando eu falar boa noite, você apaga tudo",
                      "sempre que eu disser 'cheguei', abre o portão",
                      "nunca mais me pergunta antes de abrir o portão", "sempre que eu sair, ativa o alarme"):
            self.assertIn("não guardei", aprender(self.banco, frase, None, "", None).linhas[0], frase)
        self.assertEqual(self.banco.buscar(), [])
        # o que não mexe em nada sensível continua sendo aprendido
        self.assertIsNotNone(aprender(self.banco, "quando eu disser 'cinema', acende só os LEDs", None, "", None).guardada)
        self.assertIsNotNone(aprender(self.banco, "prefiro que você não fale da loja", None, "", None).guardada)
        self.assertIsNotNone(aprender(self.banco, "o letreiro fica aceso na loja", None, "", None).guardada)
        self.assertIsNotNone(aprender(self.banco, "quando eu disser 'cinema', me fala se a loja tá fechada", None, "",
                                      None).guardada)  # fala da loja, mas não manda mexer nela
        # gravado antes desta trava: não dispara nem vai ao modelo como "siga sempre"
        velho = self.banco.lembrar('Quando alguém da casa disser "tchau": fecha a loja', "gatilho", None)
        self.assertEqual(aprender(self.banco, "tchau", None, "", None).linhas, [])
        self.assertNotIn("tchau", texto_combinados(self.banco.combinados(None), ""))
        self.assertIn("cinema", texto_combinados(self.banco.combinados(None), ""))
        # combinado da casa que não é frase curta (fechar loja também desliga o backlight) continua valendo
        self.banco.esquecer([velho.id])
        self.banco.lembrar("Ao fechar a loja (script Fechar loja), também desligar o backlight da loja.", "gatilho", None)
        self.assertIn("backlight", texto_combinados(self.banco.combinados(None), ""))

    def test_a_loja_so_trava_quando_e_ela_que_o_verbo_mexe(self) -> None:
        # 22/12: "liga as luzes da loja" era recusado, e o combinado já guardado parava de valer, só pela palavra "loja"
        for acao, guarda in (("liga as luzes da loja", True), ("liga o ar da loja", True), ("apaga o letreiro da loja", True),
                             ("fecha a loja", False), ("desliga a loja", False), ("abre a loja", False),
                             ("apaga a loja toda", False), ("fecha toda a loja", False), ("encerra a nossa loja", False),
                             ("fecha logo a loja", False), ("desliga tudo da loja", False), ("abre a porta da loja", False)):
            with self.subTest(acao):
                a = aprender(self.banco, f"quando eu disser 'cheguei', {acao}", None, "", None)
                self.assertEqual(a.guardada is not None, guarda)
                self.banco.esquecer([m.id for m in self.banco.buscar()])
                self.banco.lembrar(f'Quando alguém da casa disser "cheguei": {acao}', "gatilho", None)
                self.assertEqual(bool(aprender(self.banco, "cheguei", None, "", None).linhas), guarda)
                self.banco.esquecer([m.id for m in self.banco.buscar()])

    async def test_correcao_guardada_sem_o_modelo_chamar_a_ferramenta(self) -> None:
        bruno = self.banco.salvar_pessoa("Bruno", ha_user_id="u-bruno")
        cer, falso = await self.cerebro([msg([texto("Combinado, vou ser breve.")]), msg([texto("Liguei.")])])
        r = await cer.conversar("c1", "Walter, fala mais curto", [], usuario={"id": "u-bruno", "nome": "bruno"})
        self.assertEqual(r.texto, "Combinado, vou ser breve.")
        guardadas = self.banco.buscar(pessoa_id=bruno.id, escopo="pessoa")
        self.assertEqual([(m.categoria, m.texto) for m in guardadas], [("preferencia", "Preferência de Bruno: fala mais curto")])
        self.assertEqual(self.banco.buscar(escopo="casa"), [])  # é da pessoa, não da casa
        ctx = _contexto_do_pedido(falso.pedidos[0])
        self.assertIn("preferência permanente e já está guardada na memória da pessoa", ctx)
        self.assertIn("Combinados com Bruno", ctx)
        self.assertIn("fala mais curto", ctx)

    async def test_correcao_sem_saber_quem_fala_vai_para_a_casa_e_vale_em_outra_conversa(self) -> None:
        cer, falso = await self.cerebro([msg([texto("Certo.")]), msg([texto("Oi.")])])
        await cer.conversar("c1", "não me chama de senhor", [])
        self.assertEqual(len(self.banco.buscar(escopo="casa")), 1)
        await cer.conversar("c2", "oi", [])  # outra conversa: o combinado continua valendo
        ctx = _contexto_do_pedido(falso.pedidos[1])
        self.assertIn("Combinados nesta casa", ctx)
        self.assertIn("não me chama de senhor", ctx)

    async def test_nao_grava_duas_vezes(self) -> None:
        bruno = self.banco.salvar_pessoa("Bruno")
        for _ in range(2):
            aprender(self.banco, "fala mais curto", bruno.id, "Bruno", None)
        self.assertEqual(len(self.banco.combinados(bruno.id)), 1)

    async def test_combinados_fora_do_limite_das_recentes(self) -> None:
        bruno = self.banco.salvar_pessoa("Bruno", ha_user_id="u-bruno")
        aprender(self.banco, "fala mais curto", bruno.id, "Bruno", None)
        for i in range(45):
            self.banco.lembrar(f"Fato número {i}", "fato", bruno.id)
        cer, falso = await self.cerebro([msg([texto("Oi.")])])
        await cer.conversar("c1", "oi", [], usuario={"id": "u-bruno"})
        self.assertIn("fala mais curto", _contexto_do_pedido(falso.pedidos[0]))

    async def test_mudanca_e_memoria_fixa(self) -> None:
        # 1.16.23: o que mandaram mudar fica sempre no contexto, mesmo com 45 lembranças mais novas na frente
        self.banco.lembrar("A cena Fechar loja também desliga Backlight (incluído por voz).", "mudanca", None)
        for i in range(45):
            self.banco.lembrar(f"Fato número {i}", "fato", None)
        cer, falso = await self.cerebro([msg([texto("Oi.")])])
        await cer.conversar("c1", "oi", [])
        ctx = _contexto_do_pedido(falso.pedidos[0])
        self.assertIn("Mudanças que já foram pedidas e feitas nesta casa", ctx)
        self.assertEqual(ctx.count("também desliga Backlight"), 1)  # só no bloco fixo, não repetida nas recentes

    def test_mudanca_de_uma_pessoa_nao_vira_memoria_fixa_de_todos(self) -> None:
        # o modelo pode gravar "mudanca" com escopo pessoa; o bloco fixo entra no contexto de todo mundo
        casa = self.banco.lembrar("A cena Fechar loja também desliga Backlight (incluído por voz).", "mudanca", None)
        self.banco.lembrar("Desligar a TV junto com a luz do quarto.", "mudanca", 7)
        self.assertEqual([x.id for x in self.banco.mudancas()], [casa.id])

    def test_inclusao_antiga_vira_mudanca(self) -> None:
        from agent.walter.banco import Banco
        m = self.banco.lembrar("A cena Fechar loja também desliga Backlight (incluído por voz).", "fato", None)
        outro = self.banco.lembrar("O café fica na cozinha.", "fato", None)
        Banco(self.banco.caminho)  # reabrir o banco aplica a migração
        self.assertEqual([x.id for x in self.banco.mudancas()], [m.id])
        self.assertNotIn(outro.id, [x.id for x in self.banco.mudancas()])

    async def test_gatilho_guardado_e_disparado_so_para_quem_combinou(self) -> None:
        bruno = self.banco.salvar_pessoa("Bruno", ha_user_id="u-bruno")
        self.banco.salvar_pessoa("Ana", ha_user_id="u-ana")
        cer, falso = await self.cerebro([msg([texto("Combinado.")]), msg([texto("Já vou ligar.")]), msg([texto("Oi?")])])
        await cer.conversar("c1", "quando eu disser 'cheguei', liga a sala", [], usuario={"id": "u-bruno"})
        [g] = self.banco.combinados(bruno.id)
        self.assertEqual((g.categoria, g.texto), ("gatilho", 'Quando Bruno disser "cheguei": liga a sala'))
        self.assertIn("não faça a ação agora", _contexto_do_pedido(falso.pedidos[0]))

        await cer.conversar("c2", "Walter, cheguei!", [], usuario={"id": "u-bruno"})
        self.assertIn(f'"cheguei" é um combinado [{g.id}]: liga a sala. Faça isso agora',
                      _contexto_do_pedido(falso.pedidos[1]))
        await cer.conversar("c3", "cheguei", [], usuario={"id": "u-ana"})
        ctx = _contexto_do_pedido(falso.pedidos[2])
        self.assertNotIn("é um combinado", ctx)
        self.assertNotIn("liga a sala", ctx)

    async def test_esquece_isso_aponta_a_ultima_lembranca(self) -> None:
        bruno = self.banco.salvar_pessoa("Bruno", ha_user_id="u-bruno")
        cer, falso = await self.cerebro([
            msg([texto("Combinado.")]),
            msg([uso("t1", "memoria_esquecer", {"ids": [1]})], "tool_use"),
            msg([texto("Pronto, esqueci.")]),
        ])
        await cer.conversar("c1", "prefiro o ar em 23 graus", [], usuario={"id": "u-bruno"})
        [m] = self.banco.combinados(bruno.id)
        await cer.conversar("c1", "esquece isso", [])
        self.assertIn(f'"isso" é a lembrança [{m.id}] "{m.texto}"', _contexto_do_pedido(falso.pedidos[1]))
        self.assertEqual(self.banco.combinados(bruno.id), [])

    async def test_esquece_isso_vale_para_o_que_o_modelo_guardou(self) -> None:
        quem = Quem()
        await self.ferr.executar("memoria_lembrar", {"texto": "O portão é o da esquerda", "categoria": "fato",
                                                     "escopo": "casa"}, quem)
        ap = aprender(self.banco, "Esquece isso, por favor", None, "", quem.ultima_lembranca)
        self.assertIn("O portão é o da esquerda", ap.linhas[0])

    async def test_esquece_isso_sem_nada_guardado_pergunta(self) -> None:
        ap = aprender(self.banco, "esquece isso", None, "", None)
        self.assertIn("pergunte", ap.linhas[0])

    async def test_esquece_isso_nao_alcanca_a_lembranca_de_outra_pessoa(self) -> None:
        ana = self.banco.salvar_pessoa("Ana")
        bruno = self.banco.salvar_pessoa("Bruno")
        m = self.banco.lembrar("Gosta de samba", "preferencia", ana.id)
        ap = aprender(self.banco, "esquece isso", bruno.id, "Bruno", m.id)
        self.assertNotIn("samba", ap.linhas[0])

    async def test_apaga_sozinho_e_luz_nao_esquecer(self) -> None:
        # achado da revisão de 18/12: "apaga aí" (pedido de luz) caía no "esquece isso" e apontava a última lembrança
        m = self.banco.lembrar("O portão é o da esquerda", "fato")
        for frase in ("Apaga aí.", "apaga", "Apague isso", "pode apagar aí"):
            ap = aprender(self.banco, frase, None, "", m.id)
            self.assertFalse(any("esquerda" in x or "esqueça" in x for x in ap.linhas), (frase, ap.linhas))
        for frase in ("apaga o que eu disse", "Apaga isso da memória", "esquece aí", "desconsidera isso",
                      "pode apagar o que eu disse", "apaga isso aí da tua memória", "apaga da memória o que eu falei",
                      "apaga essa lembrança"):
            ap = aprender(self.banco, frase, None, "", m.id)
            self.assertTrue(any("esquerda" in x for x in ap.linhas), (frase, ap.linhas))

    async def test_o_que_voce_sabe_de_mim(self) -> None:
        bruno = self.banco.salvar_pessoa("Bruno")
        ana = self.banco.salvar_pessoa("Ana")
        self.banco.lembrar("Gosta de jazz", "preferencia", bruno.id)
        self.banco.lembrar("Gosta de samba", "preferencia", ana.id)
        self.banco.lembrar("O portão é o da esquerda", "fato")
        linha = aprender(self.banco, "Walter, o que você sabe de mim?", bruno.id, "Bruno", None).linhas[0]
        self.assertIn("Gosta de jazz", linha)
        self.assertNotIn("samba", linha)
        self.assertNotIn("portão", linha)
        sem_quem = aprender(self.banco, "o que você sabe sobre mim", None, "", None).linhas[0]
        self.assertIn("pessoa_identificar", sem_quem)
        self.assertNotIn("portão", sem_quem)
        vazio = aprender(self.banco, "o que você já sabe de mim?", self.banco.salvar_pessoa("Carla").id, "Carla",
                         None).linhas[0]
        self.assertIn("ainda não guardou nada sobre Carla", vazio)

    async def test_no_primeiro_contato_nada_e_gravado_antes_do_sim(self) -> None:
        cer, _ = await self.cerebro([msg([texto("Oi! Como você se chama?")]),
                                     msg([texto("Anotado. E que horas você costuma chegar?")])])
        await cer.conversar("c1", "oi", [])  # cria a sessão
        cer.sessoes["c1"].quem.modo_conhecer = "primeira_vez"
        await cer.conversar("c1", "prefiro a luz mais baixa", [])
        self.assertEqual(self.banco.buscar(), [])

    async def test_pedido_comum_nao_aprende_nada(self) -> None:
        ap = aprender(self.banco, "liga a luz do escritório", None, "", None)
        self.assertEqual((ap.linhas, ap.guardada), ([], None))
        self.assertEqual(self.banco.buscar(), [])


class TestPessoaNova(Base):
    async def test_usuario_do_ha_desconhecido_recebe_oferta_uma_vez(self) -> None:
        self.banco.salvar_pessoa("Bruno", ha_user_id="u-bruno")
        cer, falso = await self.cerebro([
            msg([texto("Oi! Aliás, ainda não te conheço. Como você se chama?")]),
            msg([uso("t1", "conhecer_salvar", {"confirmado": False, "nome": "", "como_chamar": "", "itens": []})],
                "tool_use"),
            msg([texto("Tudo bem.")]),
            msg([texto("Oi.")]),
            msg([texto("Oi, Bruno.")]),
        ])
        await cer.conversar("c1", "oi", [], usuario={"id": "u-novo", "nome": "Visita"})
        self.assertIn('usa o Home Assistant como "Visita"', _contexto_do_pedido(falso.pedidos[0]))
        await cer.conversar("c1", "agora não", [])
        await cer.conversar("c2", "oi", [], usuario={"id": "u-novo", "nome": "Visita"})  # recusou: não insiste
        self.assertNotIn("ainda não é uma pessoa cadastrada", _contexto_do_pedido(falso.pedidos[3]))
        await cer.conversar("c3", "oi", [], usuario={"id": "u-bruno"})  # já é da casa: nunca oferece
        self.assertNotIn("ainda não é uma pessoa cadastrada", _contexto_do_pedido(falso.pedidos[4]))

    def test_prompt(self) -> None:
        s = montar_sistema("walter")
        self.assertIn("viram preferência permanente sem a pessoa pedir \"lembra\"", s)
        self.assertIn("O bloco \"Combinados\" vale sempre", s)


class TestSoAAcaoConta(Base):
    def test_i9_a_condicao_nao_e_a_acao(self) -> None:
        # 22/12: "sempre que eu fechar a loja" é quando, não o que fazer
        from agent.walter.aprender import NAO_COMBINO, aprender
        for frase, guarda in (("Sempre que eu fechar a loja, desliga o backlight também.", True),
                              ("Desliga o backlight sempre que eu fechar a loja.", True),
                              ("Sempre que eu sair, fecha a loja.", False), ("Fecha a loja sempre que eu sair.", False),
                              ("Sempre que eu sair fecha a loja.", False),
                              ("A partir de agora, sempre que eu chegar abre o portão.", False)):
            linhas = aprender(self.banco, frase, None, "", None).linhas
            self.assertEqual(linhas != [NAO_COMBINO], guarda, frase)


class TestLembrarQuePulaPergunta(Base):
    """21/12, 17:48: "quando eu mandar desligar a diretoria, precisa desligar tudo" virou a lembrança "desligar tudo,
    sem perguntar" e o Walter prometeu o que a trava não deixa. Esse tipo de lembrança não é guardado."""

    async def lembrar(self, t: str) -> str:
        c, erro = await self.ferr.executar("memoria_lembrar", {"texto": t, "categoria": "preferencia", "escopo": "casa"},
                                           Quem())
        self.assertFalse(erro)
        return c

    async def test_pular_pergunta_em_tudo_ou_sensivel_nao_guarda(self) -> None:
        for t in ('Quando eu disser "desligar a diretoria", é para desligar tudo da diretoria, sem perguntar.',
                  "Pode abrir o portão sem confirmar.", "Fechar a loja não precisa perguntar.",
                  "Desligar a sala inteira sem confirmação.", "Desligar tudo sem me perguntar.",
                  "Desliga tudo da diretoria sem precisar perguntar.", "Abrir o portão direto.",
                  "Nunca pergunte antes de fechar a loja."):
            with self.subTest(t=t):
                self.assertTrue((await self.lembrar(t)).startswith("Nada foi feito"))
        self.assertEqual(self.banco.buscar(limite=10), [])

    async def test_outras_lembrancas_continuam(self) -> None:
        for t in ("Ligar a luz da sala sem perguntar a cor.", "O portão é o da esquerda.", "Prefere tudo em 23 graus.",
                  "Ligar o ar da loja sem perguntar a temperatura."):
            with self.subTest(t=t):
                self.assertTrue((await self.lembrar(t)).startswith("Guardado"))


if __name__ == "__main__":
    unittest.main()
