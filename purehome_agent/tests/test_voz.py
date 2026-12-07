"""Reconhecer quem fala pela voz (1.8.0): assinatura, consentimento, cadastro, esquecer e ações sensíveis.

Nada de voz de verdade aqui: o extrator é falso (vetores aleatórios, sempre os mesmos para a mesma "pessoa") e o áudio
é sintético.
"""
from __future__ import annotations

import base64
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter import voz as v  # noqa: E402
from agent.walter.banco import Banco  # noqa: E402
from agent.walter.cerebro import Resposta, e_sensivel_assist  # noqa: E402
from agent.walter.config import carregar  # noqa: E402
from agent.walter.conhecer import Quem  # noqa: E402
from agent.walter.ferramentas import Ferramentas  # noqa: E402
from agent.walter.ha import ListaCompras  # noqa: E402
from agent.walter.mapa import MapaCasa  # noqa: E402
from test_acoes import HACasa, WSCasa, _rapido  # noqa: E402
from test_walter import Base, msg, texto, uso  # noqa: E402

RNG = np.random.default_rng(42)
PERFIS = {nome: RNG.normal(size=256).astype(np.float32) for nome in ("bruno", "ana", "estranho")}


def _som(quem: str, segundos: float = 2.0) -> np.ndarray:
    """Áudio sintético: o primeiro valor diz de quem é (o extrator falso lê isso)."""
    x = (RNG.normal(size=int(v.TAXA * segundos)) * 1000).astype(np.int16)
    x[0] = list(PERFIS).index(quem)
    return x


class ExtratorFalso:
    modelo = "falso:1"

    def assinatura(self, pcm: np.ndarray) -> np.ndarray:
        base = PERFIS[list(PERFIS)[int(pcm[0])]]
        ruido = RNG.normal(size=256).astype(np.float32) * 0.25  # cada frase sai um pouco diferente
        x = base + ruido
        return x / np.linalg.norm(x)


class TestAssinatura(unittest.TestCase):
    def test_fbank(self) -> None:
        f = v.fbank(_som("bruno", 1.0))
        self.assertEqual(f.shape, (98, 80))
        self.assertTrue(np.isfinite(f).all())
        self.assertLess(float(np.abs(f.mean(axis=0)).max()), 1e-3)  # média de cada filtro subtraída
        self.assertEqual(v.fbank(np.zeros(100, np.int16)).shape, (0, 80))

    def test_pcm_de_bytes(self) -> None:
        estereo_48k = np.zeros(48000 * 2, dtype="<i2").tobytes()
        self.assertEqual(len(v.pcm_de_bytes(estereo_48k, 48000, 2)), 16000)
        self.assertEqual(len(v.pcm_de_bytes(np.zeros(16000, "<i2").tobytes() + b"\x01", 16000)), 16000)

    def test_identificar(self) -> None:
        vozes = [(1, PERFIS["bruno"].tobytes()), (2, PERFIS["ana"].tobytes())]
        e = ExtratorFalso()
        self.assertEqual(v.identificar(e.assinatura(_som("bruno")), vozes).pessoa_id, 1)
        self.assertEqual(v.identificar(e.assinatura(_som("ana")), vozes).pessoa_id, 2)
        r = v.identificar(e.assinatura(_som("estranho")), vozes)
        self.assertEqual((r.pessoa_id, r.candidato), (None, None))
        meio = PERFIS["bruno"] / np.linalg.norm(PERFIS["bruno"]) + RNG.normal(size=256).astype(np.float32) * 0.08
        r = v.identificar((meio / np.linalg.norm(meio)).astype(np.float32), vozes, alto=0.99, baixo=0.3)
        self.assertEqual((r.pessoa_id, r.candidato), (None, 1))
        self.assertIsNone(v.identificar(PERFIS["bruno"], []).pessoa_id)
        # duas vozes quase iguais: sem margem, não decide
        gemeos = [(1, PERFIS["bruno"].tobytes()), (3, (PERFIS["bruno"] * 1.01).tobytes())]
        self.assertIsNone(v.identificar(e.assinatura(_som("bruno")), gemeos).pessoa_id)

    def test_frases(self) -> None:
        for s in ("Sim", "pode sim", "Claro, pode guardar", "sou eu", "É, sou eu"):
            self.assertTrue(v.e_sim(s), s)
        for s in ("não", "sim, mas não agora", "talvez", "quem é você?", ""):
            self.assertFalse(v.e_sim(s), s)
        self.assertTrue(v.pede_cadastro("Walter, aprende a minha voz"))
        self.assertTrue(v.pede_cadastro("cadastra minha voz"))
        self.assertTrue(v.pede_esquecer("Walter, esquece minha voz"))
        self.assertTrue(v.pede_esquecer("apaga a minha voz, por favor"))
        self.assertFalse(v.pede_esquecer("esquece isso"))
        self.assertFalse(v.pede_cadastro("aumenta a voz da TV"))

    def test_tokens_expiram_e_sao_de_uso_unico(self) -> None:
        t = v.Tokens(ttl=10)
        tok = t.novo(PERFIS["ana"], agora=0)
        self.assertIsNotNone(t.pegar(tok, agora=5))
        self.assertIsNone(t.pegar(tok, agora=5))
        tok = t.novo(PERFIS["ana"], agora=0)
        self.assertIsNone(t.pegar(tok, agora=11))

    def test_opcoes(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "options.json"
            f.write_text("{}")
            o = carregar(f)
            self.assertEqual((o.voz_reconhecer, o.acoes_sensiveis), (False, "app"))
            f.write_text('{"voz_reconhecer": true, "acoes_sensiveis": "livre"}')
            o = carregar(f)
            self.assertEqual((o.voz_reconhecer, o.acoes_sensiveis), (True, "livre"))
            f.write_text('{"acoes_sensiveis": "qualquer"}')
            self.assertEqual(carregar(f).acoes_sensiveis, "app")


class BaseVoz(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.banco = Banco(Path(self.tmp.name) / "walter.db")
        self.voz = v.Voz(self.banco, ExtratorFalso(), ligado=True, sensiveis="voz")
        self.bruno = self.banco.salvar_pessoa("Bruno")

    def tearDown(self) -> None:
        self.banco.fechar()
        self.tmp.cleanup()

    def falar(self, est: v.EstadoVoz, quem: str | None, frase: str, pessoa_id: int | None = None,
              agora: float = 0.0, ha_user: bool = False) -> str | None:
        tok = self.voz.receber_audio(_som(quem)) if quem else None
        self.voz.preparar(est, tok, agora)
        return self.voz.tratar(est, frase, pessoa_id, ha_user, agora)

    def cadastrar(self, quem: str, pessoa_id: int) -> None:
        est = v.EstadoVoz()
        self.falar(est, quem, "aprende minha voz", pessoa_id)
        self.falar(est, quem, "sim, pode", pessoa_id)
        for f in v.FRASES:
            self.falar(est, quem, f, pessoa_id)
        self.assertTrue(self.banco.tem_voz(pessoa_id))


class TestCadastro(BaseVoz):
    def test_cadastro_completo_guarda_so_o_vetor(self) -> None:
        est = v.EstadoVoz()
        r = self.falar(est, "bruno", "Walter, aprende minha voz", self.bruno.id)
        self.assertEqual(r, v.PERGUNTA_CONSENTIMENTO)
        r = self.falar(est, "bruno", "Sim, pode guardar", self.bruno.id)
        self.assertIn(v.FRASES[0], r)
        [c] = self.banco.consentimentos(self.bruno.id, "voz")
        self.assertTrue(c.aceito)
        linha = self.banco._con.execute("SELECT resposta FROM consentimentos WHERE id = ?", (c.id,)).fetchone()
        self.assertEqual(linha[0], "Sim, pode guardar")
        for i, f in enumerate(v.FRASES):
            r = self.falar(est, "bruno", f, self.bruno.id)
            if i < len(v.FRASES) - 1:
                self.assertIn(v.FRASES[i + 1], r)
        self.assertIn("Já reconheço a sua voz", r)
        self.assertIsNone(est.etapa)
        [(pid, blob)] = self.banco.vozes("falso:1")
        self.assertEqual((pid, len(blob)), (self.bruno.id, 256 * 4))  # só a assinatura, nada de áudio
        tabelas = {t for (t,) in self.banco._con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("audio", " ".join(tabelas))
        # agora reconhece
        est2 = v.EstadoVoz()
        self.voz.preparar(est2, self.voz.receber_audio(_som("bruno")))
        self.assertEqual(est2.ident.pessoa_id, self.bruno.id)
        self.assertEqual(self.voz.texto_contexto(est2), "Voz reconhecida: Bruno.")

    def test_pede_o_nome_quando_nao_sabe_quem_e(self) -> None:
        est = v.EstadoVoz()
        self.assertIn("qual é o seu nome", self.falar(est, "ana", "cadastra minha voz"))
        r = self.falar(est, "ana", "Meu nome é Ana")
        self.assertIn("Prazer, Ana", r)
        self.assertIn(v.PERGUNTA_CONSENTIMENTO, r)
        self.assertEqual(self.banco.pessoa(est.pessoa_id).nome, "Ana")

    def test_sem_sim_claro_nao_guarda(self) -> None:
        for resposta in ("talvez depois", "não"):
            est = v.EstadoVoz()
            self.falar(est, "bruno", "aprende minha voz", self.bruno.id)
            r = self.falar(est, "bruno", resposta, self.bruno.id)
            self.assertIn("não guardo", r)
            self.assertIsNone(est.etapa)
        self.assertEqual([c.aceito for c in self.banco.consentimentos(self.bruno.id, "voz")], [False, False])
        self.assertFalse(self.banco.tem_voz(self.bruno.id))

    def test_pelo_app_sem_audio_para(self) -> None:
        est = v.EstadoVoz()
        self.falar(est, None, "aprende minha voz", self.bruno.id)
        self.falar(est, None, "sim", self.bruno.id)
        r = self.falar(est, None, v.FRASES[0], self.bruno.id)
        self.assertIn("microfone da casa", r)
        self.assertFalse(self.banco.tem_voz(self.bruno.id))

    def test_cancelar_e_tempo(self) -> None:
        est = v.EstadoVoz()
        self.falar(est, "bruno", "aprende minha voz", self.bruno.id)
        self.assertIn("parei", self.falar(est, "bruno", "cancela", self.bruno.id))
        self.falar(est, "bruno", "aprende minha voz", self.bruno.id, agora=0)
        self.assertIsNone(self.falar(est, "bruno", "sim", self.bruno.id, agora=v.ETAPA_TTL_S + 1))  # esqueceu

    def test_nao_toma_o_lugar_de_quem_ja_tem_voz(self) -> None:
        self.cadastrar("bruno", self.bruno.id)
        [(_, antes)] = self.banco.vozes("falso:1")
        est = v.EstadoVoz()
        self.falar(est, "estranho", "aprende minha voz")
        r = self.falar(est, "estranho", "Meu nome é Bruno")
        self.assertIn("já tenho a voz de Bruno", r)
        self.assertIsNone(est.etapa)
        # dizendo "eu sou o Bruno" antes (pessoa_id vem da conversa, não da voz): também não
        self.assertIn("já tenho a voz de Bruno", self.falar(est, "estranho", "aprende minha voz", self.bruno.id))
        self.assertEqual(self.banco.vozes("falso:1"), [(self.bruno.id, antes)])
        self.assertEqual([c.aceito for c in self.banco.consentimentos(self.bruno.id, "voz")], [True])
        # o próprio Bruno, reconhecido pela voz, pode refazer
        self.assertEqual(self.falar(est, "bruno", "aprende minha voz", self.bruno.id), v.PERGUNTA_CONSENTIMENTO)

    def test_desligado_ou_sem_motor(self) -> None:
        est = v.EstadoVoz()
        desligado = v.Voz(self.banco, ExtratorFalso(), ligado=False, sensiveis="voz")
        self.assertIn("desligado", desligado.tratar(est, "aprende minha voz", self.bruno.id, False))
        self.assertIsNone(desligado.receber_audio(_som("bruno")))
        sem = v.Voz(self.banco, None, ligado=True, sensiveis="voz")
        self.assertIn("não está disponível", sem.tratar(est, "aprende minha voz", self.bruno.id, False))
        self.assertIsNone(self.voz.receber_audio(_som("bruno", 0.5)))  # curto demais


class TestEsquecer(BaseVoz):
    def test_esquece_quem_esta_falando(self) -> None:
        self.cadastrar("bruno", self.bruno.id)
        est = v.EstadoVoz()
        r = self.falar(est, "bruno", "Walter, esquece minha voz")
        self.assertIn("esqueci a voz de Bruno", r)
        self.assertFalse(self.banco.tem_voz(self.bruno.id))
        cs = self.banco.consentimentos(self.bruno.id, "voz")
        self.assertIsNotNone(cs[0].revogado)            # o sim de antes fica marcado como revogado
        self.assertEqual(cs[-1].pergunta, "esquece minha voz")

    def test_voz_desconhecida_nao_apaga_a_de_outra_pessoa(self) -> None:
        ana = self.banco.salvar_pessoa("Ana")
        self.cadastrar("ana", ana.id)
        est = v.EstadoVoz()
        self.assertEqual(self.falar(est, "estranho", "apaga minha voz"), v.SO_PELO_APP)
        self.assertEqual(self.falar(est, "estranho", "apaga minha voz", ana.id), v.SO_PELO_APP)  # "sou a Ana" não vale
        self.assertTrue(self.banco.tem_voz(ana.id))
        self.assertEqual(self.banco.consentimentos(ana.id, "voz")[-1].revogado, None)

    def test_pelo_app_pergunta_o_nome(self) -> None:
        ana = self.banco.salvar_pessoa("Ana")
        self.cadastrar("ana", ana.id)
        est = v.EstadoVoz()
        self.assertIn("Diga o nome", self.falar(est, None, "apaga minha voz", ha_user=True))
        self.assertIn("esqueci a voz de Ana", self.falar(est, None, "Ana", ha_user=True))
        self.assertFalse(self.banco.tem_voz(ana.id))
        self.falar(est, None, "esquece minha voz", ha_user=True)
        self.assertIn("Não achei", self.falar(est, None, "Zé", ha_user=True))


class TestIdentidade(BaseVoz):
    def test_regras(self) -> None:
        self.cadastrar("bruno", self.bruno.id)
        est = v.EstadoVoz()
        self.voz.preparar(est, self.voz.receber_audio(_som("bruno")))
        self.assertIsNone(self.voz.bloqueio(est, False, "portão"))           # voz reconhecida
        self.voz.preparar(est, None)
        self.assertIsNone(self.voz.bloqueio(est, True, "portão"))            # app (context.user_id)
        r = self.voz.bloqueio(est, False, "portão")
        self.assertIn("Nada foi feito", r)
        self.assertIn("app do Home Assistant", r)
        livre = v.Voz(self.banco, ExtratorFalso(), ligado=True, sensiveis="livre")
        self.assertIsNone(livre.bloqueio(est, False, "portão"))

    def test_padrao_so_pelo_app_mesmo_com_voz_reconhecida(self) -> None:
        self.cadastrar("bruno", self.bruno.id)
        so_app = v.Voz(self.banco, ExtratorFalso(), ligado=True)
        est = v.EstadoVoz()
        so_app.preparar(est, so_app.receber_audio(_som("bruno")))
        self.assertEqual(est.ident.pessoa_id, self.bruno.id)  # reconheceu (personaliza)...
        r = so_app.bloqueio(est, False, "portão")             # ...mas não abre o portão
        self.assertIn("só pelo app", r)
        self.assertIsNone(so_app.bloqueio(est, True, "portão"))

    def test_e_voce_bruno(self) -> None:
        self.banco.salvar_voz(self.bruno.id, PERFIS["bruno"].tobytes(), 4, "falso:1")
        est = v.EstadoVoz()
        self.voz.preparar(est, None)
        est.ident = v.Identificacao(None, self.bruno.id, 0.5)  # parecida, sem certeza
        r = self.voz.bloqueio(est, False, "portão", agora=0)
        self.assertIn("É você, Bruno?", r)
        self.voz.confirmar_resposta(est, "sim, sou eu", agora=1)
        self.assertIsNone(self.voz.bloqueio(est, False, "portão", agora=2))
        self.assertIsNotNone(self.voz.bloqueio(est, False, "portão", agora=1 + v.CONFIRMACAO_S + 1))
        # sim de outra voz não confirma
        est = v.EstadoVoz()
        est.ident = v.Identificacao(None, self.bruno.id, 0.5)
        self.voz.bloqueio(est, False, "portão")
        est.ident = v.Identificacao(None, None, 0.1)
        self.voz.confirmar_resposta(est, "sim")
        self.assertIsNotNone(self.voz.bloqueio(est, False, "portão"))

    def test_assist_sensivel(self) -> None:
        self.assertTrue(e_sensivel_assist("HassTurnOff", {"domain": ["lock"]}))
        self.assertTrue(e_sensivel_assist("HassTurnOn", {"name": "Portão da garagem"}))
        self.assertTrue(e_sensivel_assist("HassTurnOn", {"device_class": "gate"}))
        self.assertTrue(e_sensivel_assist("HassTurnOff", {"name": "Porta da frente"}))
        self.assertTrue(e_sensivel_assist("HassAlarmDisarm", {}))
        self.assertFalse(e_sensivel_assist("HassTurnOn", {"name": "Luz da sala", "domain": ["light"]}))
        self.assertFalse(e_sensivel_assist("HassGetCurrentTime", {}))
        self.assertFalse(e_sensivel_assist("HassTurnOn", {"name": "Luz da portaria"}))
        # 1.8.1: script exposto sem argumentos e cover da área inteira
        self.assertTrue(e_sensivel_assist("script__abrir_portao", {}))
        self.assertFalse(e_sensivel_assist("script__verificar_portao", {"olhar_camera": True}))
        self.assertFalse(e_sensivel_assist("GetLiveContext", {}))
        self.assertTrue(e_sensivel_assist("intent__HassTurnOn", {"area": "Garagem", "domain": ["cover"]}))
        self.assertFalse(e_sensivel_assist("intent__HassTurnOn", {"area": "Sala", "domain": ["cover"],
                                                                  "device_class": ["curtain"]}))
        self.assertFalse(e_sensivel_assist("intent__HassTurnOn", {"name": "Cortina da sala", "domain": ["cover"]}))
        self.assertFalse(e_sensivel_assist("script__ligar_telao", {}))


class TestNoCerebroEFerramentas(Base):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        _rapido(self)
        self.ha = HACasa()
        self.mapa = MapaCasa(self.ha, lambda: WSCasa())
        self.ferr = Ferramentas(self.banco, ListaCompras(self.ha), mapa=self.mapa)
        self.ferr.voz = v.Voz(self.banco, ExtratorFalso(), ligado=True, sensiveis="voz")

    def servicos(self) -> list[tuple[str, str]]:
        return [(d, s) for d, s, _ in self.ha.chamadas if d != "GET"]

    async def test_cadastro_nao_passa_pelo_claude(self) -> None:
        bruno = self.banco.salvar_pessoa("Bruno", ha_user_id="u1")
        c, falso = await self.cerebro([])
        voz = self.ferr.voz
        r = await c.conversar("c1", "Walter, aprende minha voz", [], usuario={"id": "u1", "nome": "Bruno"},
                              voz_token=voz.receber_audio(_som("bruno")))
        self.assertIsInstance(r, Resposta)
        self.assertEqual(r.texto, v.PERGUNTA_CONSENTIMENTO)
        for frase in ("sim", *v.FRASES):
            r = await c.conversar("c1", frase, [], voz_token=voz.receber_audio(_som("bruno")))
        self.assertIn("Já reconheço", r.texto)
        self.assertEqual(falso.pedidos, [])
        self.assertTrue(self.banco.tem_voz(bruno.id))

    async def test_voz_reconhecida_identifica_a_pessoa(self) -> None:
        bruno = self.banco.salvar_pessoa("Bruno")
        self.banco.salvar_voz(bruno.id, PERFIS["bruno"].tobytes(), 4, "falso:1")
        c, falso = await self.cerebro([msg([texto("Oi, Bruno!")])])
        r = await c.conversar("c3", "oi", [], voz_token=self.ferr.voz.receber_audio(_som("bruno")))
        self.assertEqual(r.texto, "Oi, Bruno!")
        contexto = falso.pedidos[0]["messages"][-1]["content"][0]["text"]
        self.assertIn("Voz reconhecida: Bruno.", contexto)
        self.assertIn("Quem está falando: Bruno", contexto)
        self.assertEqual(c.sessoes["c3"].quem.pessoa_id, bruno.id)

    async def test_portao_pelo_satelite_precisa_de_identidade(self) -> None:
        passos = [{"atalho_id": "", "dominio": "cover", "servico": "open_cover", "entity_id": "cover.portao_garagem",
                   "dados_json": "{}"}]
        quem = Quem()
        r, _ = await self.ferr.executar("acoes_executar", {"passos": passos, "confirmado": True}, quem)
        self.assertIn("Nada foi feito", r)
        r, _ = await self.ferr.executar("servico_chamar", {"dominio": "lock", "servico": "unlock",
                                                           "entity_id": "lock.porta_entrada", "dados_json": "{}",
                                                           "confirmado": True}, quem)
        self.assertIn("Nada foi feito", r)
        self.assertEqual(self.servicos(), [])
        pelo_app = Quem(ha_user_id="u1")
        r, _ = await self.ferr.executar("servico_chamar", {"dominio": "lock", "servico": "unlock",
                                                           "entity_id": "lock.porta_entrada", "dados_json": "{}",
                                                           "confirmado": True}, pelo_app)
        self.assertTrue(r.startswith("Feito"), r)
        self.assertEqual(self.servicos(), [("lock", "unlock")])

    async def test_assist_na_fechadura_barrado_sem_identidade(self) -> None:
        c, falso = await self.cerebro([
            msg([uso("t1", "HassTurnOff", {"name": "Fechadura", "domain": ["lock"]})], "tool_use"),
            msg([texto("Por segurança, isso só pelo app.")]),
        ])
        r = await c.conversar("c2", "destranca a porta", [{"name": "HassTurnOff", "description": "", "input_schema": {
            "type": "object", "properties": {}}}])
        self.assertIsInstance(r, Resposta)  # não foi para o HA
        resultado = falso.pedidos[1]["messages"][-1]["content"][0]
        self.assertIn("Nada foi feito", str(resultado["content"]))

    async def test_servidor_recebe_audio(self) -> None:
        from aiohttp.test_utils import TestClient, TestServer
        from agent.walter.servidor import criar_app
        c, _ = await self.cerebro([])
        cli = TestClient(TestServer(criar_app(c, "tok")))
        await cli.start_server()
        self.addAsyncCleanup(cli.close)
        audio = base64.b64encode(_som("ana").astype("<i2").tobytes()).decode()
        r = await cli.post("/v1/voz/audio", json={"audio": audio, "taxa": 16000}, headers={"Authorization": "Bearer tok"})
        tok = (await r.json())["token"]
        self.assertTrue(tok)
        r = await cli.post("/v1/voz/audio", json={"audio": "@@"}, headers={"Authorization": "Bearer tok"})
        self.assertEqual(r.status, 400)


if __name__ == "__main__":
    unittest.main()
