"""Reconhecer quem está falando pela voz (1.8.0).

O áudio chega da entidade de STT "Walter (voz)" da integração: ela repassa o áudio ao STT de verdade da casa e manda
uma cópia para cá. Aqui o áudio vira na hora uma assinatura de voz (embedding de locutor, um vetor de 256 números,
calculado localmente) e é descartado; nada de áudio é guardado. A assinatura fica num token que vale 2 minutos e
volta junto com o texto do pedido.

LGPD: voz é dado biométrico (sensível). Só cadastra com um sim explícito à PERGUNTA_CONSENTIMENTO, registrado em
`consentimentos`; guarda só a média das assinaturas (tabela `vozes`); "esquece minha voz" apaga na hora e registra a
revogação. Tudo fica no equipamento do cliente.
"""
from __future__ import annotations

import logging
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from .banco import Banco, Pessoa, normalizar

log = logging.getLogger("purehome.walter")

TAXA = 16000
MIN_SEGUNDOS = 1.0          # menos que isso não dá uma assinatura confiável
MAX_SEGUNDOS = 10.0          # o bastante para a voz; limita a memória (pico ~+150 MB com 10 s)
TOKEN_TTL_S = 120.0
FRASES = ("Walter, que horas são?", "Liga a luz da sala, por favor.", "Hoje o dia está bonito lá fora.",
          "Toca uma música para mim.")
LIMIAR_ALTO = 0.62          # semelhança (cosseno) para dizer que é a pessoa
LIMIAR_BAIXO = 0.45         # abaixo disso não há nem candidato
MARGEM = 0.06               # distância mínima para a segunda pessoa mais parecida
CONFIRMACAO_S = 120.0       # um "sim, sou eu" ao "É o Bruno?" libera ações sensíveis por 2 minutos
ETAPA_TTL_S = 180.0         # cadastro parado por 3 minutos é esquecido
MODELO_PADRAO = Path(os.environ.get("WALTER_MODELO_VOZ", "/opt/purehome/modelos/voz.onnx"))

PERGUNTA_CONSENTIMENTO = ("Posso guardar como a sua voz soa, só para te reconhecer aqui em casa? Eu não guardo "
                          "gravações, só uma assinatura da voz, e você pode pedir para eu esquecer quando quiser.")

SO_PELO_APP = ("Não reconheci a sua voz, então não apaguei nada. Para apagar a voz de alguém, peça pelo app do Home "
               "Assistant, com o usuário logado, ou fale comigo com a voz que está guardada.")

PEDIR_CADASTRO = re.compile(r"\b(aprend\w*|cadastr\w*|grav\w*|guard\w*|reconhec\w*|decor\w*)\b.{0,25}\b(minha|a minha)\s+voz\b")
ESQUECER = re.compile(r"\b(esquec\w*|esquece|apag\w*|delet\w*|remov\w*|tir\w*)\b.{0,25}\b(minha|a minha)\s+voz\b")
_SIM = re.compile(r"^(?:e\s+)?(sim|pode|claro|autorizo|aceito|concordo|ok|okay|isso|sou eu|e eu|sou|com certeza|pode sim|"
                  r"pode guardar|tudo bem|beleza|ta bom|ta|uhum|aham|positivo|perfeito|fechado)\b")
_NAO = re.compile(r"\b(nao|nunca|prefiro nao|nem pensar|agora nao|negativo|deixa pra la|esquece)\b")
_CANCELA = re.compile(r"^(cancela|cancelar|para|parar|chega|desisto|deixa)\b")


def _limpo(texto: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", normalizar(texto)).split())


def e_sim(texto: str) -> bool:
    """Sim claro (sem nenhum "não" junto). Ambíguo conta como não: consentimento precisa ser explícito."""
    t = _limpo(texto)
    return bool(_SIM.match(t)) and not _NAO.search(t)


def e_nao(texto: str) -> bool:
    return bool(_NAO.search(_limpo(texto)))


def pede_cadastro(texto: str) -> bool:
    return bool(PEDIR_CADASTRO.search(_limpo(texto)))


def pede_esquecer(texto: str) -> bool:
    return bool(ESQUECER.search(_limpo(texto)))


# ───────────── assinatura de voz ─────────────
class Extrator(Protocol):
    modelo: str

    def assinatura(self, pcm: np.ndarray) -> np.ndarray: ...


def fbank(pcm: np.ndarray, taxa: int = TAXA, mels: int = 80) -> np.ndarray:
    """Filtros mel em escala log, iguais aos do Kaldi (os que o WeSpeaker usa): janela de 25 ms a cada 10 ms, sem
    dither, pré-ênfase 0,97, janela "povey", FFT de 512 e média de cada filtro subtraída (CMN). (quadros, mels)."""
    x = pcm.astype(np.float64)
    if np.abs(x).max(initial=0) <= 1.0:  # aceita float em [-1, 1] ou int16
        x = x * 32768.0
    tam, passo, nfft = int(0.025 * taxa), int(0.010 * taxa), 512
    n = 1 + (len(x) - tam) // passo
    if n <= 0:
        return np.zeros((0, mels), np.float32)
    idx = np.arange(tam)[None, :] + passo * np.arange(n)[:, None]
    q = x[idx]
    q = q - q.mean(axis=1, keepdims=True)
    q = np.concatenate([q[:, :1] * (1 - 0.97), q[:, 1:] - 0.97 * q[:, :-1]], axis=1)
    janela = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(tam) / (tam - 1))) ** 0.85
    espectro = np.abs(np.fft.rfft(q * janela, n=nfft)) ** 2  # (n, 257)

    def mel(f: np.ndarray | float) -> np.ndarray | float:
        return 1127.0 * np.log(1.0 + np.asarray(f) / 700.0)
    baixo, alto = mel(20.0), mel(taxa / 2)
    centros = np.linspace(baixo, alto, mels + 2)
    freqs = mel(np.arange(nfft // 2) * taxa / nfft)
    banco = np.zeros((mels, nfft // 2 + 1))
    for m in range(mels):
        esq, meio, dir_ = centros[m], centros[m + 1], centros[m + 2]
        subida = (freqs - esq) / (meio - esq)
        descida = (dir_ - freqs) / (dir_ - meio)
        banco[m, : nfft // 2] = np.maximum(0.0, np.minimum(subida, descida))
    f = np.log(np.maximum(espectro @ banco.T, np.finfo(np.float32).eps))
    return (f - f.mean(axis=0, keepdims=True)).astype(np.float32)


class ExtratorOnnx:
    """WeSpeaker ResNet34 (Apache-2.0) em ONNX, rodando no próprio add-on. O modelo vem no build da imagem."""

    def __init__(self, caminho: Path = MODELO_PADRAO) -> None:
        import onnxruntime as ort  # noqa: PLC0415 - só carrega se o reconhecimento estiver ligado
        opcoes = ort.SessionOptions()
        opcoes.intra_op_num_threads = 2
        self.sessao = ort.InferenceSession(str(caminho), opcoes, providers=["CPUExecutionProvider"])
        self.entrada = self.sessao.get_inputs()[0].name
        self.modelo = f"wespeaker-resnet34:{caminho.stat().st_size}"

    def assinatura(self, pcm: np.ndarray) -> np.ndarray:
        f = fbank(pcm)
        v = self.sessao.run(None, {self.entrada: f[None]})[0].reshape(-1).astype(np.float32)
        return v / (np.linalg.norm(v) + 1e-9)


def carregar_extrator(caminho: Path = MODELO_PADRAO) -> Extrator | None:
    if not caminho.exists():
        log.warning("Modelo de voz não encontrado em %s: reconhecimento de voz indisponível.", caminho)
        return None
    try:
        return ExtratorOnnx(caminho)
    except Exception:  # noqa: BLE001 - sem o motor, o Walter segue sem reconhecer a voz
        log.exception("Não consegui carregar o modelo de voz.")
        return None


def pcm_de_bytes(dados: bytes, taxa: int, canais: int = 1) -> np.ndarray:
    """PCM 16 bits little-endian -> int16 mono 16 kHz (reamostra por interpolação se precisar)."""
    x = np.frombuffer(dados[: len(dados) // 2 * 2], dtype="<i2").astype(np.float32)
    if canais > 1:
        x = x[: len(x) // canais * canais].reshape(-1, canais).mean(axis=1)
    if taxa != TAXA and taxa > 0 and len(x):
        n = int(round(len(x) * TAXA / taxa))
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    return x.astype(np.int16)


# ───────────── tokens (assinatura do pedido em andamento, só na memória) ─────────────
@dataclass
class _Token:
    vetor: np.ndarray
    criado: float


class Tokens:
    def __init__(self, ttl: float = TOKEN_TTL_S) -> None:
        self.ttl = ttl
        self._itens: dict[str, _Token] = {}

    def novo(self, vetor: np.ndarray, agora: float | None = None) -> str:
        agora = time.monotonic() if agora is None else agora
        self._limpar(agora)
        tok = secrets.token_urlsafe(12)
        self._itens[tok] = _Token(vetor, agora)
        return tok

    def pegar(self, tok: str, agora: float | None = None) -> np.ndarray | None:
        agora = time.monotonic() if agora is None else agora
        self._limpar(agora)
        item = self._itens.pop(tok, None) if tok else None
        return item.vetor if item else None

    def _limpar(self, agora: float) -> None:
        for k in [k for k, v in self._itens.items() if agora - v.criado > self.ttl]:
            del self._itens[k]


# ───────────── identificar ─────────────
@dataclass
class Identificacao:
    pessoa_id: int | None      # identificada com certeza
    candidato: int | None      # parecida, mas sem certeza ("É o Bruno?")
    semelhanca: float


def identificar(vetor: np.ndarray, vozes: list[tuple[int, bytes]], alto: float = LIMIAR_ALTO,
                baixo: float = LIMIAR_BAIXO, margem: float = MARGEM) -> Identificacao:
    notas = []
    for pid, blob in vozes:
        v = np.frombuffer(blob, dtype=np.float32)
        if v.shape == vetor.shape:
            notas.append((float(np.dot(vetor, v) / (np.linalg.norm(v) * np.linalg.norm(vetor) + 1e-9)), pid))
    if not notas:
        return Identificacao(None, None, 0.0)
    notas.sort(reverse=True)
    melhor, pid = notas[0]
    segunda = notas[1][0] if len(notas) > 1 else -1.0
    if melhor >= alto and melhor - segunda >= margem:
        return Identificacao(pid, pid, melhor)
    if melhor >= baixo:
        return Identificacao(None, pid, melhor)
    return Identificacao(None, None, melhor)


def media(vetores: list[np.ndarray]) -> np.ndarray:
    m = np.mean(np.stack([v / (np.linalg.norm(v) + 1e-9) for v in vetores]), axis=0).astype(np.float32)
    return m / (np.linalg.norm(m) + 1e-9)


# ───────────── cadastro e "esquece minha voz" (decididos no código) ─────────────
@dataclass
class EstadoVoz:
    """Por conversa: cadastro em andamento, voz deste pedido e confirmação de identidade."""

    etapa: str | None = None             # "nome" | "consentimento" | "frases" | "esquecer_nome"
    etapa_desde: float = 0.0
    pessoa_id: int | None = None         # quem está cadastrando
    amostras: list[np.ndarray] = field(default_factory=list)
    vetor: np.ndarray | None = None      # assinatura do pedido atual (se veio pelo satélite)
    ident: Identificacao | None = None   # resultado da comparação do pedido atual
    confirmado_ate: float = 0.0          # "É o Bruno?" -> "sim": vale por CONFIRMACAO_S
    confirmado_pessoa: int | None = None
    perguntou_candidato: int | None = None


class Voz:
    """Liga o reconhecimento ao cérebro: cadastra, reconhece, esquece e confere a identidade de ações sensíveis."""

    def __init__(self, banco: Banco, extrator: Extrator | None, ligado: bool, sensiveis: str = "app",
                 nome_assistente: str = "Walter") -> None:
        self.banco = banco
        self.extrator = extrator
        self.ligado = ligado
        # portão, porta, fechadura e alarme: "app" = só com usuário logado no HA (a voz sozinha não basta);
        # "voz" = também com a voz reconhecida (com dúvida, pergunta "É você, Bruno?"); "livre" = como antes da 1.8.0
        self.sensiveis = sensiveis
        self.nome = nome_assistente
        self.tokens = Tokens()

    @property
    def disponivel(self) -> bool:
        return self.ligado and self.extrator is not None

    # chamado pelo servidor: áudio -> token (o áudio não sai daqui nem é guardado)
    def receber_audio(self, pcm: np.ndarray) -> str | None:
        if not self.disponivel or not (MIN_SEGUNDOS * TAXA <= len(pcm)):
            return None
        pcm = pcm[: int(MAX_SEGUNDOS * TAXA)]
        assert self.extrator is not None
        return self.tokens.novo(self.extrator.assinatura(pcm))

    def preparar(self, est: EstadoVoz, token: str | None, agora: float | None = None) -> None:
        """No começo de cada pedido: pega a assinatura do token e compara com as vozes cadastradas."""
        agora = time.monotonic() if agora is None else agora
        est.vetor = self.tokens.pegar(token or "", agora) if self.disponivel else None
        est.ident = None
        if est.etapa and agora - est.etapa_desde > ETAPA_TTL_S:
            est.etapa, est.amostras = None, []
        if est.vetor is not None and self.extrator is not None:
            vozes = self.banco.vozes(self.extrator.modelo)
            if vozes:
                est.ident = identificar(est.vetor, vozes)
                log.info("Voz: %s (semelhança %.2f)", est.ident.pessoa_id or
                         (f"candidato {est.ident.candidato}" if est.ident.candidato else "não identificada"),
                         est.ident.semelhanca)

    def texto_contexto(self, est: EstadoVoz) -> str:
        if not self.disponivel or est.ident is None:
            return ""
        if est.ident.pessoa_id:
            p = self.banco.pessoa(est.ident.pessoa_id)
            return f"Voz reconhecida: {p.nome}." if p else ""
        if est.ident.candidato:
            p = self.banco.pessoa(est.ident.candidato)
            return f"Voz não reconhecida com certeza (parece {p.nome})." if p else ""
        return "Voz não reconhecida: pessoa da casa não identificada."

    def _mudar(self, est: EstadoVoz, etapa: str | None, agora: float) -> None:
        est.etapa, est.etapa_desde = etapa, agora
        if etapa is None:
            est.amostras = []

    def tratar(self, est: EstadoVoz, comando: str, pessoa_id: int | None, ha_user: bool,
               agora: float | None = None) -> str | None:
        """Frase decidida no código para este pedido (cadastro/esquecer), ou None para seguir com o Claude."""
        agora = time.monotonic() if agora is None else agora
        if pede_esquecer(comando):
            return self._esquecer(est, pessoa_id, ha_user, agora)
        if est.etapa == "esquecer_nome":
            self._mudar(est, None, agora)
            if not ha_user:  # apagar a voz de outra pessoa pelo nome: só pelo app, com usuário logado
                return SO_PELO_APP
            p = self.banco.pessoa_por_nome(_limpo(comando).removeprefix("e ").removeprefix("sou ").strip())
            if p is None:
                return "Não achei ninguém com esse nome. Não apaguei nada."
            return self._apagar(p)
        if pede_cadastro(comando):
            return self.iniciar(est, pessoa_id, agora, ha_user)
        if est.etapa is None:
            return None
        if _CANCELA.match(_limpo(comando)):
            self._mudar(est, None, agora)
            return "Tudo bem, parei. Não guardei nada da sua voz."
        if est.etapa == "nome":
            nome = _limpo(comando)
            for prefixo in ("meu nome e ", "eu sou o ", "eu sou a ", "eu sou ", "sou o ", "sou a ", "sou ", "e o ", "e a "):
                nome = nome.removeprefix(prefixo)
            nome = " ".join(w.capitalize() for w in nome.split()[:3])
            if not nome:
                return "Qual é o seu nome?"
            p = self.banco.pessoa_por_nome(nome)
            if p is not None and not self._pode_gravar(est, p.id, ha_user):
                self._mudar(est, None, agora)
                return self._ja_tem_voz(p)
            p = p or self.banco.salvar_pessoa(nome)
            est.pessoa_id = p.id
            self._mudar(est, "consentimento", agora)
            return f"Prazer, {p.chamar}. {PERGUNTA_CONSENTIMENTO}"
        if est.etapa == "consentimento":
            if e_sim(comando):
                self.banco.registrar_consentimento(est.pessoa_id, "voz", PERGUNTA_CONSENTIMENTO, True, comando)
                self._mudar(est, "frases", agora)
                return f"Combinado. Vou te pedir {len(FRASES)} frases curtas, uma de cada vez. A primeira: \"{FRASES[0]}\""
            self.banco.registrar_consentimento(est.pessoa_id, "voz", PERGUNTA_CONSENTIMENTO, False, comando)
            self._mudar(est, None, agora)
            return ("Tudo bem, não guardo nada da sua voz." if e_nao(comando) else
                    "Como não foi um sim claro, eu não guardo nada da sua voz. Se quiser, é só pedir de novo.")
        if est.etapa == "frases":
            if est.vetor is None:
                self._mudar(est, None, agora)
                return ("Para aprender a sua voz, preciso que você fale pelo microfone da casa (o satélite de voz). "
                        "Por aqui eu não recebo o áudio. Parei o cadastro.")
            est.amostras.append(est.vetor)
            est.etapa_desde = agora
            if len(est.amostras) < len(FRASES):
                return f"Agora: \"{FRASES[len(est.amostras)]}\""
            assert self.extrator is not None and est.pessoa_id is not None
            self.banco.salvar_voz(est.pessoa_id, media(est.amostras).tobytes(), len(est.amostras), self.extrator.modelo)
            p = self.banco.pessoa(est.pessoa_id)
            self._mudar(est, None, agora)
            log.info("Voz cadastrada (pessoa %s, %d frases).", est.pessoa_id, len(FRASES))
            return (f"Pronto{', ' + p.chamar if p else ''}! Já reconheço a sua voz. Se um dia quiser, é só dizer "
                    f"\"{self.nome}, esquece minha voz\".")
        return None

    def iniciar(self, est: EstadoVoz, pessoa_id: int | None, agora: float | None = None, ha_user: bool = False) -> str:
        agora = time.monotonic() if agora is None else agora
        if not self.ligado:
            return "O reconhecimento de voz está desligado nesta casa. Dá para ligar nas opções do add-on PureHome."
        if self.extrator is None:
            return "O reconhecimento de voz não está disponível neste equipamento agora."
        est.amostras = []
        if pessoa_id is None:
            self._mudar(est, "nome", agora)
            return "Claro. Antes, me diz: qual é o seu nome?"
        if not self._pode_gravar(est, pessoa_id, ha_user):
            p = self.banco.pessoa(pessoa_id)
            self._mudar(est, None, agora)
            return self._ja_tem_voz(p) if p else "Não consegui confirmar quem você é. Não guardei nada."
        est.pessoa_id = pessoa_id
        self._mudar(est, "consentimento", agora)
        return PERGUNTA_CONSENTIMENTO

    def _pode_gravar(self, est: EstadoVoz, pessoa_id: int, ha_user: bool) -> bool:
        """Trocar uma voz já guardada só com a própria voz reconhecida ou pelo app (senão, alguém tomaria o lugar)."""
        if ha_user or not self.banco.tem_voz(pessoa_id):
            return True
        return est.ident is not None and est.ident.pessoa_id == pessoa_id

    def _ja_tem_voz(self, p: Pessoa) -> str:
        return (f"Eu já tenho a voz de {p.chamar} guardada e não reconheci a sua como sendo dela. Não mudei nada. Se a "
                f"voz mudou, {p.chamar} pode pedir \"{self.nome}, esquece minha voz\" pelo app do Home Assistant e "
                "cadastrar de novo.")

    def _esquecer(self, est: EstadoVoz, pessoa_id: int | None, ha_user: bool, agora: float) -> str:
        self._mudar(est, None, agora)
        # quem está falando: a voz reconhecida ou o usuário logado; um "eu sou o Bruno" dito ao satélite não vale
        pid = est.ident.pessoa_id if est.ident and est.ident.pessoa_id else (pessoa_id if ha_user else None)
        p = self.banco.pessoa(pid) if pid else None
        if p is not None:
            return self._apagar(p)
        if not ha_user:
            return SO_PELO_APP
        self._mudar(est, "esquecer_nome", agora)
        return "De quem é a voz que eu devo esquecer? Diga o nome."

    def _apagar(self, p: Pessoa) -> str:
        apagou = self.banco.apagar_voz(p.id)
        self.banco.revogar_consentimentos(p.id, "voz")
        self.banco.registrar_consentimento(p.id, "voz", "esquece minha voz", False, "pedido para esquecer")
        log.info("Voz esquecida (pessoa %s): %s", p.id, "apagada" if apagou else "não havia")
        if not apagou:
            return f"Eu não tinha a voz de {p.chamar} guardada. Não há nada para apagar."
        return f"Pronto, esqueci a voz de {p.chamar}. Não guardo mais nada dela."

    # ───────────── identidade para ações sensíveis ─────────────
    def confirmar_resposta(self, est: EstadoVoz, comando: str, agora: float | None = None) -> None:
        """Resposta ao "É o <nome>?": sim + voz ainda parecida com a dessa pessoa = identidade confirmada por 2 min."""
        agora = time.monotonic() if agora is None else agora
        alvo, est.perguntou_candidato = est.perguntou_candidato, None
        if alvo is None or not e_sim(comando) or est.ident is None:
            return
        if est.ident.candidato == alvo or est.ident.pessoa_id == alvo:
            est.confirmado_ate, est.confirmado_pessoa = agora + CONFIRMACAO_S, alvo

    def bloqueio(self, est: EstadoVoz, ha_user: bool, motivo: str, agora: float | None = None) -> str | None:
        """None = pode. Senão, o texto para a ferramenta devolver (nada foi feito)."""
        agora = time.monotonic() if agora is None else agora
        if self.sensiveis == "livre" or ha_user:
            return None
        if self.sensiveis != "voz":
            return (f"Nada foi feito: nesta casa, {motivo} só pelo app do Home Assistant, com o usuário logado; "
                    "pelo satélite de voz não dá, mesmo com a voz reconhecida. Diga isso com gentileza.")
        if est.ident and est.ident.pessoa_id:
            return None
        if est.confirmado_ate > agora:
            return None
        if est.ident and est.ident.candidato:
            p = self.banco.pessoa(est.ident.candidato)
            if p is not None:
                est.perguntou_candidato = p.id
                return (f"Nada foi feito: {motivo} só com a identidade confirmada, e a voz parece a de {p.nome}, mas sem "
                        f"certeza. Pergunte exatamente \"É você, {p.chamar}?\" e, se a pessoa disser que sim, tente "
                        "de novo.")
        return (f"Nada foi feito: {motivo} só com a identidade confirmada e não reconheci a voz. Diga com gentileza "
                "que, por segurança, isso precisa ser pelo app do Home Assistant ou por alguém com a voz cadastrada "
                f"(\"{self.nome}, aprende minha voz\").")

