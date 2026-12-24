"""Laço de conversa com o Claude.

Ferramentas próprias (memória, compras) rodam aqui. Ferramentas do Home Assistant (Assist) voltam para a
integração `walter`, que executa no HA e devolve os resultados por `continuar`.

Regras da conversa (1.1.3), por causa do "preserved thinking" (a assinatura dos blocos de thinking amarra o bloco ao
prompt de sistema, às ferramentas e a todas as mensagens anteriores):
- O `system` é fixo enquanto o add-on roda; a hora, a memória e o texto do HA vão num bloco de contexto dentro da
  mensagem do usuário de cada turno, que nunca mais é alterado (histórico só cresce).
- As ferramentas da conversa são congeladas no primeiro turno.
- Os blocos de thinking dos turnos anteriores saem do histórico enviado (remover a sequência inicial de blocos é
  permitido); os do turno em andamento (ciclo de ferramentas) voltam intactos.
- Se mesmo assim a API recusar um bloco de thinking (400), tenta de novo uma vez sem nenhum bloco de thinking.

Busca na web (1.3.0): ferramenta de servidor da Anthropic (`web_search`), cobrada por busca. Entra na conversa só se a
casa deixou ligada e ainda não passou do limite do dia; a decisão vale para a conversa inteira (as ferramentas não
podem mudar no meio). Cada busca é registrada no uso, separada dos tokens.
"""
from __future__ import annotations

import json
import logging
import random
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from collections.abc import Collection
from typing import Any

import anthropic

from .aprender import Aprendizado, aprender, preferencia_do_pedido, texto_combinados
from .banco import Banco
from .erros import AVISO_CORRECAO, e_correcao
from .conhecer import (CHANCE_AOS_POUCOS, CONHECER_AOS_POUCOS, DIAS_SEM_INSISTIR, EM_ANDAMENTO, OFERECER_NOVA_PESSOA,
                       OFERECER_PRIMEIRA_VEZ, Quem, texto_quem)
from .ferramentas import DEFINICOES, NAO_EXECUTOU, NOMES, PEDE_CONFIRMACAO, Ferramentas
from .habitos import (FAVORITOS_DIAS, chave, chave_crua, resolver_intencao, sugestao_para_oferecer, texto_favoritos,
                      texto_oferta)
from .mapa import (LUZ_OU_TV, LUZES_PEDIDO, NIVEIS_VOLUME, PEDIDO_VOLUME, VALOR_FINAL, VIDEO, SENSIVEIS_CLASSES,
                   SENSIVEIS_DOMINIOS, e_porta, normalizar)
from .casa import MAX_OPCOES, Aparelho, Busca, Casa, listar
from .ha import HAErro
from .reserva import ErroReserva, Reserva
from .rapido import (CONSULTA, NAO_SIMPLES, TELA, Decisao, abre_ou_fecha_lugar, combinado_do_script, desliga_tudo_sem_pedir,
                     dominio_do_alvo, o_que_manda, palavras_no_singular as _palavras, pediu_o_lugar, script_citado,
                     _GENERICAS, _VERBO_DE_COMANDO, _singular)
from .persona import linha_agora, montar_sistema, texto_memoria

log = logging.getLogger("purehome.walter")

MAX_RODADAS = 8          # idas e vindas com o modelo por frase
SESSAO_TTL_S = 15 * 60   # conversa esquecida após 15 min parada
MAX_MENSAGENS = 40       # acima disso a conversa recomeça (frases de voz são curtas)
MAX_TOKENS = 4096
SALTO_VOLUME_PERGUNTA = 20  # "aumenta o som em 50%": mudar mais que isso de uma vez, pergunta antes
MAX_TOKENS_GRANDE = 12000  # resposta cortada (pedido composto com thinking): repete uma vez com mais espaço
# ferramentas próprias que só leem (não contam como "fez alguma coisa")
SO_LEITURA = frozenset({"mapa_buscar", "luzes_comodo", "memoria_buscar", "compras_ler", "tempo_previsao"})
# ferramentas próprias que mexem na casa e contam como hábito (1.6.0)
HABITO = frozenset({"acoes_executar", "servico_chamar", "atalho_executar"})
# a resposta diz que fez algo na casa
DISSE_QUE_FEZ = re.compile(r"^\W*(pronto|feito|prontinho)\b|\b(liguei|desliguei|apaguei|acendi|coloquei|abri|fechei|"
                           r"ajustei|deixei|executei|toquei|aumentei|diminu[ií]|baixei|subi)\b", re.IGNORECASE)
NAO_FEZ = ("[aviso do sistema] Nenhuma ação foi executada neste pedido, mas a sua resposta diz que foi feita. "
           "Use as ferramentas agora para fazer o que a pessoa pediu (mapa_buscar e depois acoes_executar, "
           "atalho_executar ou servico_chamar), ou diga com honestidade o que não conseguiu fazer.")
# 15/12, 14:13: "liga o Vintage Culture no YouTube" respondeu "já está tocando" sem fazer nada; o telão tinha sido
# desligado um minuto antes por outro aparelho, e esta conversa não sabia. Pedido de tocar sempre executa.
PEDE_TOCAR = re.compile(r"\b(liga|ligar|coloca|colocar|poe|por|bota|botar|toca|tocar|abre|abrir|passa|passar)\b")
NAO_TOCOU = ("[aviso do sistema] A pessoa pediu para tocar um vídeo e nenhuma ação foi executada neste pedido. "
             "O que a conversa diz sobre o aparelho pode estar velho: ele pode ter sido desligado por outro aparelho "
             "ou pelo controle. Execute o pedido agora, do mesmo jeito de um pedido novo (ligar o aparelho, abrir o "
             "vídeo e o volume pedido), ou diga com honestidade o que não conseguiu fazer.")
NAO_CONSEGUI = "Não consegui fazer isso agora. Pode tentar de novo, talvez em partes?"
NAO_PEGUEI = "Não peguei essa, pode repetir?"
ENROLEI = "Desculpe, me enrolei com esse pedido. Pode falar de outro jeito?"
NAO_DISSE_TUDO = ("Não executei: \"{nome}\" desliga o lugar inteiro e a pessoa não disse \"tudo\". A transcrição da fala "
                  "pode ter perdido uma palavra (\"desligar o ar da diretoria\" já chegou como \"desligar a diretoria\"). "
                  "Não desligue o lugar por outro caminho. Pergunte em uma frase curta, por exemplo \"Desligo tudo aí, "
                  "ou só uma coisa?\", e só execute depois da resposta.")
# US$ por milhão de tokens: entrada, saída, leitura do cache, gravação do cache (5 min). Só para mostrar o custo de
# cada pedido no Portal (22/12); modelo fora da tabela fica sem custo. shortcut: preços fixos, atualizar quando mudarem.
PRECOS = {
    "claude-opus-5-5": (4.0, 20.0, 0.20, 5.0),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10, 2.5),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "gpt-6.1-terra": (1.0, 5.0, 0.05, 0.0),
}
BUSCA_USD = 0.01


def custo_usd(modelo: str, entrada: int, saida: int, leitura: int = 0, escrita: int = 0, buscas: int = 0,
              escrita_1h: int = 0) -> float | None:
    """escrita = gravação de 5 min; escrita_1h (parte da gravação que fica 1 hora) custa o dobro da entrada."""
    p = PRECOS.get(modelo)
    if p is None:
        return None
    return ((entrada * p[0] + saida * p[1] + leitura * p[2] + (escrita - escrita_1h) * p[3] + escrita_1h * 2 * p[0]) / 1e6
            + buscas * BUSCA_USD)


CACHE_1H = {"type": "ephemeral", "ttl": "1h"}
# 22/12: tudo o que cabe num pedido só de volume, para agora. A lista do que barrava sempre esquecia uma palavra ("às oito",
# "reclamou do som alto"); aqui palavra que não está na lista leva a frase para o modelo
_VOLUME_VALOR = re.compile(r"\b(?:100|\d{1,2})\s*(?:%|por cento\b)|" + "|".join(r for r, _ in NIVEIS_VOLUME))
_VOLUME_MUDA = re.compile(r"\b(?:aument[ae]r?|sobe|suba|subir|a?baix[ae]r?|diminui|diminua|diminuir|desce|desca|descer|mud[ae]r?|"
                          r"volt[ae]r?|reduz(?:a|ir)?)\b")  # só com valor final: "aumenta para 50%"
_PARA_VERBO = re.compile(r"(?:^|[,.;!] *)para\b|\bpara (?:de|(?:o )?(?:som|volume))\b")  # "para de", "para o som alto"
_VOLUME_POE = r"colo(?:ca|que|car)|bot[ae]r?|poe|por(?! favor)|ponha|deix[ae]r?|ajust[ae]r?|regul[ae]r?"
# "o som alto" ou "baixo" sem verbo é o que sobra de "o som tá alto" quando a transcrição perde o "tá": reclamação, não pedido
_SOM_RECLAMADO = re.compile(rf"(?:^|[,.;!] *)o (?:som|volume)\b(?!.*\b(?:{_VOLUME_POE})\b).*\b(?:alt|baix)(?:o|inho)\b")
_VOLUME_CABE = re.compile(
    rf"\b(?:volume|som|{_VOLUME_POE}|"
    r"o|a|os|as|de|d[ao]s?|em|n[ao]s?|para|pra|pro|ate|ao|uns|umas|cerca|tipo|receiver|"
    r"me|mim|(?:por )?favor|pode|eu|quero|obrigad[oa]|valeu|agora|walter|jarvis|luna|oi|ola)\b|[,.;!]")
# começo de outra ordem na mesma frase ("apaga a luz e volume 30%"); "assim que", "antes de" não são ordem
_OUTRA_ORDEM = re.compile(r"(?:(?:(?:des)?lig|apag|acend|abr|fech|tranc|toc|coloc|bot|deix)(?:a|e|ue|ar|er|ir)|coloque|toque|poe|"
                          r"ponha)\b")
MAX_DIARIO = 500         # pedidos guardados na memória enquanto o portal não recebe
RECENTES_MAX = 12        # pedidos de qualquer aparelho que outra conversa pode ver (16/12)
RECENTES_S = 1800        # e por quanto tempo valem
FALADO_MENSAGENS = 8     # mensagens de antes deste pedido que contam como "o que se falava"
NAO_DISSE = ("Não executei: a pessoa não falou em \"{nome}\" nesta conversa, e isso mexe em mais do que ela pediu. "
             "Se o pedido dela combina com algo que acabou de ser mexido (ex.: o portão que abriu agora há pouco), faça "
             "só isso. Senão pergunte em uma frase curta, por exemplo \"É para {nome}?\", e só execute depois do sim. Se ela disser que é só outro nome para o mesmo lugar "
             "ou aparelho, guarde isso com memoria_lembrar para não perguntar de novo.")
AR_QUAL = ("Não executei: a casa tem mais de um ar-condicionado ({nomes}) e a pessoa não disse qual, nem está em um "
           "cômodo que tenha um. Não escolha por ela: pergunte em uma frase curta qual é e só execute depois da resposta.")
AR_FORA = ("Não executei: {nome} está fora do ar no Home Assistant (indisponível), o comando não chegaria. Avise a "
           "pessoa em uma frase curta e não diga que fez.")
ABRIR_CONFIRMA = ("Não executei: isso {faz} {nome} e {motivo}. Pode ter sido um som da sala e não um pedido. Pergunte em "
                  "uma frase curta se é para {acao} mesmo e só execute depois de a pessoa responder que sim.")
TOMADAS_COMODO = ("Não executei: isso mexe em todas as tomadas e interruptores de {area}, e nem todos são luz (letreiro, "
                  "geladeira, equipamentos). Use luzes_comodo para ver quais são luz e mexa só nelas, pelo nome. Se "
                  "não der para saber, pergunte em uma frase curta.")
# a pessoa pediu o cômodo inteiro com as palavras dela: "desliga tudo da loja", "apaga as tomadas". "Todas" fica de
# fora: "apaga todas as luzes" continua sendo só as luzes
_TUDO_OU_TOMADAS = re.compile(r"\b(?:tudo|inteir[oa]|tomadas?|interruptor\w*)\b")  # "luz geral" é uma luz só
ABRIR_SEGUIDO_S = 30.0  # abrir logo depois de outra resposta no mesmo aparelho de voz: pode ter vindo sem "Ei Walter"
# 17/12, 10:52: "abre o portão" foi aberto pelo satélite e, 5 s depois, por outro aparelho que ouviu o mesmo pedido.
# Num portão de pulso, o segundo comando pode parar ou inverter o primeiro. Repetido nesse tempo, ele pergunta antes.
ABRIR_REPETIDO_S = 15.0
# portão, porta, fechadura: o comando foi mandado, mas só o sensor diz se abriu (17/12: "Portão aberto, tudo certo")
SENSIVEL_MANDADO = "Mandei o comando."
_ABRE = re.compile(r"abr|open|unlock|destranc|disarm|desarm|TurnOn|Toggle|SetPosition", re.I)
_LIGA_ALARME = re.compile(r"\b(?:des)?lig\w* (?:\w+ )?alarme\b")
_NOME_DE_FECHAR = re.compile(r"\b(?:fech|encerr)ar?\b(?!.*\babr)")  # a cena ou o botão "Fechar portão": ligar é fechar
# só a pergunta da hora, sem mais nada ("que horas são lá em Lisboa" ou "que horas fecha" seguem para o Claude)
_HORA = re.compile(r"(?:(?:walter|jarvis|luna) )?(?:(?:voce )?(?:sabe|pode me dizer|me diz|me fala) )?"
                   r"que horas? (?:sao|e)(?: agora)?(?: (?:walter|jarvis|luna))?(?: por favor)?")
# o "sim" que libera abrir ou fechar depois da pergunta (21/12): a resposta inteira é um sim curto. "Tá" não conta ("tá
# burro" é reclamação, 16/12), nem "isso tá errado", "pode deixar" ou "ok, deixa fechado", nem só "Walter" ou "ai"
_SIM = (r"(?:sim(?: senhora?)?|isso|pode(?: ser)?|quero|claro(?: que sim)?|com certeza|ok|okay|positivo|exato|exatamente|"
        r"uhum|aham|por favor)")
_SIM_CURTO = re.compile(rf"(?:(?:e|ai|mesmo|walter) )*{_SIM}(?: (?:{_SIM}|ai|mesmo|walter))*")
_NAO_ABRIR = re.compile(r"\b(?:nao|nunca|negativo|espera|calma|cancela|deixa\w*|depois|quando|nada|esquece)\b")
# palavras que não dizem QUAL portão: o "sim" vale só para o alvo da pergunta
_ALVO_GENERICO = _GENERICAS | frozenset("turn open close cover button press scene domain name entity id area floor servico "
                                        "chamar lock unlock intent switch light encerrar motor".split())
# o tipo da porta, que várias têm em comum: "portão social" e "portão da garagem" não são o mesmo portão
_TIPOS_DE_PORTA = frozenset(("portao", "porta", "fechadura"))
_LUGARES = frozenset(("loja", "casa", "escritorio", "empresa", "apartamento"))  # "abre a cortina da loja" não é a porta
# verbo mandado -> sentido, para saber o que a frase manda fazer com cada coisa; "abriu", "aberto" e "fechado" não mandam
_MANDA = (("abrir", re.compile(r"(?:abr|sub|destranc|destrav|desarm|liber|levant)(?:e|a|ir|ar|em|am|indo|ando)|sobe|destranque")),
          ("fechar", re.compile(r"(?:fech|encerr|baix|abaix)(?:e|a|ar|em|am|ando)|tranc(?:a|ar|ue)|desce|desca|descer")),
          ("ligar", re.compile(r"lig(?:a|ar|ue)")),
          ("outro", re.compile(r"acend(?:e|a|er)|(?:apag|deslig)(?:a|ar|ue)")),
          ("nao", re.compile(r"nao|nunca|nem")))  # verbo negado: ver o_que_manda
_SEM_OBJETO = frozenset(_singular(p) for p in ("ele ela isso daqui por favor logo agora depois segundo minuto novo "
                                               "sozinho mesmo pra mim walter pode voce sai obrigado obrigada minha meu quero "
                                               "gentileza sim claro certeza okay positivo exato exatamente uhum aham "
                                               "somente apenas que para pra pro quando porque pois quer "
                                               "consegue gente estou cheguei esta fica "
                                               "rapido rapidinho devagar urgente tambem todo toda inteiro inteira ate "
                                               "metade bem hoje viu valeu beleza ali entao faz novamente agorinha "
                                               "fora frente rua entrada").split())
# o que vem depois disto não é a coisa que o verbo manda mexer: "abre o portão pro entregador", "que eu cheguei"
_FIM_DO_OBJETO = re.compile(r" (?:que\b|porque\b|pois\b|quando\b|se\b|p(?:a)?r[ao]s?\b(?! (?:mim|a gente|nos)\b))")
_NOME_SOLTO = re.compile(r"(?:mas )?(?:(?:so|somente|apenas?) )?([ao](?: d[aeo])? \w+(?: d[aeo] \w+)*)"
                         r"(?: mesmo| por favor)*")
# "quer que eu avise quando fechar a loja?", "quer saber que horas fecha?": o sim não é para fechar agora (22/12)
_NAO_E_AGORA = re.compile(r"\b(?:quando|horas?|depois|antes|mais tarde|assim que|avis\w+|saber)\b")
# 22/12: a loja inteira não é "só a porta", "menos a cortina" nem "até a metade": com restrição na frase, pergunta
_RESTRINGE = re.compile(r"\b(?:(?:so|somente|apenas?)\b(?! (?:isso|a (?:loja|casa|empresa)|o (?:escritorio|apartamento)|"
                        r"um (?:minuto|segundo|instante))\b)|menos|metade|exceto|tirando)\b")
# o que não é para agora (22/12): outra hora ("hoje às oito", "às 22h", "em 5 min"), uma condição ("quando eu mandar
# fechar a loja") ou só o nome da cena ("ficou fora da cena fechar loja")
_OUTRA_HORA = re.compile(
    r"\b(?:as|pelas) (?:\d+(?:h\w*)?|uma|duas|tres|quatro|cinco|seis|sete|oito|nove|dez|onze|doze)\b(?! port)|"
    r"\bao meio.dia\b|\ba meia.noite\b|\b(?:a|de) (?:noite|tarde)\b|(?<!\bate )\b(?:amanha|mais tarde)\b|\blogo mais\b|"
    r"\b(?:depois|a partir) d[ao]s?\b|\bno fi(?:m|nal) d[ao] (?:dia|tarde|noite|expediente)\b|\bdaqui (?:a\b|\d)|"
    r"\b(?:em|daqui) (?:\w+ ){0,2}\d*(?:segund|minut|min\b|hora|h\b)|"
    r"\b(?:quando|sempre que|(?:toda|cada) vez|assim que|se eu|que horas|quem|acab\w+ de)\b|"
    r"\b(?:cena|script|botao|rotina) (?:(?:de|para|pra|a|o) )*(?:abr|fech|encerr)")
PERGUNTA_VALE_S = 60.0  # por quanto tempo a resposta ao "qual você quer?" ainda é resposta
MANDADO_VALE_S = 8.0  # por quanto tempo vale o último comando do Walter em vez do estado lido do HA
CORRECAO_JANELA_S = 10 * 60  # "não era isso" vale para o último pedido do mesmo aparelho nos últimos 10 min
CONTINUACAO_S = 120.0  # pedido de continuação ("agora a da sala") herda o assunto do anterior nesse tempo
TIPOS_THINKING = ("thinking", "redacted_thinking")
BUSCAS_POR_PERGUNTA = 2
BUSCA_WEB = {
    "type": "web_search_20250305", "name": "web_search", "max_uses": BUSCAS_POR_PERGUNTA,
    "user_location": {"type": "approximate", "country": "BR", "timezone": "America/Sao_Paulo"},
}
# "Ei, Jarvis" sozinho (o reconhecimento de voz às vezes transcreve a palavra de ativação) ou no começo do comando
PAREI = "Tá."
SEM_ID = "sem-id"        # conversa de quem não mandou o id: não identifica ninguém
# o pedido inteiro é só mandar calar ("para a música" não entra aqui: esse é um pedido normal)
_SILENCIO = r"(?:par[ae] de falar|cal[ae] a boca|fi(?:ca|que) quieto|quieto|silencio)"
_CALAR = rf"(?:parar?|pare|para ai|para com isso|para tudo|parar tudo|(?:ja )?chega|stop|{_SILENCIO})"
# "para, para" e "não, para" também (12/12: a palavra repetida ia para o Claude e demorava)
_PARAR, _SO_SILENCIO = (re.compile(rf"(?:nao )?(?:pode )?{c}(?: {c}){{0,3}}(?: (?:jarvis|walter|luna))?(?: por favor)?")
                        for c in (_CALAR, _SILENCIO))
_NAO_PARA = re.compile(r"nao\s+\w")  # sem vírgula é o contrário de parar; "não, para" é parar (22/12)
_ATIVACAO = re.compile(r"^(?:(?:ei|hey|hei|ok|okay|o|oi)[\s,!.]+)?(?:jarvis|walter|luna)\b[\s,.!?:;-]*")


@dataclass
class Resposta:
    texto: str
    continuar: bool

    def como_dict(self) -> dict[str, Any]:
        return {"tipo": "resposta", "texto": self.texto, "continuar": self.continuar}


@dataclass
class PedidoFerramentas:
    rodada: str
    chamadas: list[dict[str, Any]]

    def como_dict(self) -> dict[str, Any]:
        return {"tipo": "ferramentas", "rodada": self.rodada, "chamadas": self.chamadas}


@dataclass
class _Sessao:
    mensagens: list[dict[str, Any]] = field(default_factory=list)
    atualizada: float = field(default_factory=time.monotonic)
    ferramentas_ha: list[dict[str, Any]] | None = None  # congeladas no primeiro turno da conversa
    ultima_memoria: str | None = None     # idem para a memória
    ultimo_quem: str | None = None        # idem para quem está falando
    ultimo_mapa: str | None = None        # idem para o resumo do mapa da casa
    busca: bool = False                   # busca na web liberada nesta conversa (decidido no primeiro turno)
    quem: Quem = field(default_factory=Quem)
    turnos: int = 0
    rodadas: int = 0
    acoes_turno: int = 0                  # ferramentas que mudaram algo neste pedido (com sucesso)
    cobrado: bool = False                 # já avisamos o modelo de que ele disse que fez sem fazer
    ampliado: bool = False                # já repetimos com MAX_TOKENS_GRANDE neste pedido
    pendente_nomes: dict[str, str] = field(default_factory=dict)
    pendente_args: dict[str, dict[str, Any]] = field(default_factory=dict)
    comando: str = ""                     # frase deste pedido (sem a palavra de ativação)
    habito: list[dict[str, Any]] = field(default_factory=list)  # passos que mudaram a casa neste pedido
    habito_cru: list[str] = field(default_factory=list)         # ações do Assist que o mapa não traduziu
    conversa_id: str = ""
    # rodada aguardando resultados do HA: ordem dos tool_use e resultados próprios já calculados
    pendente_id: str | None = None
    pendente_ordem: list[str] = field(default_factory=list)
    pendente_resultados: dict[str, dict[str, Any]] = field(default_factory=dict)
    rapido: dict[str, Any] | None = None  # ação do caminho rápido aguardando o resultado do HA (1.12.0)
    opcoes: dict[str, Any] | None = None  # "qual você quer?" esperando a resposta: ação e aparelhos oferecidos
    prompt_ha: str = ""                   # lista de aparelhos deste pedido: a trava confere o tipo de verdade nela
    # ("abrir" ou "fechar", palavras do alvo) -> turno em que ele perguntou; um pedido pode ter duas portas (22/12)
    porta_perguntada: dict[tuple[str, frozenset[str]], int] = field(default_factory=dict)
    # palavras do alvo -> (turno, chave em Cerebro.abertos) do que esta conversa abriu: "pode fechar" é essa porta
    abriu: dict[frozenset[str], tuple[int, str]] = field(default_factory=dict)
    perguntou: bool = False               # a última resposta foi uma pergunta: o próximo turno é a resposta dela
    ha_feitas: list[tuple[str, dict[str, Any], bool]] = field(default_factory=list)  # ferramentas do HA neste pedido
    pelo_rapido: tuple[str, str] | None = None  # (origem, o que rodou) quando o atalho resolveu este pedido
    custo: float | None = None             # US$ do modelo neste pedido, para o Portal (22/12)
    outras_feitas: list[str] = field(default_factory=list)  # o que a casa e as ferramentas próprias fizeram (histórico)
    recente_visto: int = 0                # último pedido de outro aparelho que já entrou nesta conversa


class ErroCerebro(Exception):
    """Erro que vira uma frase falada para o cliente."""


class Cerebro:
    def __init__(self, cliente: anthropic.AsyncAnthropic, banco: Banco, ferramentas: Ferramentas, *,
                 persona: str = "walter", modelo: str = "claude-haiku-5-5", esforco: str = "low", veloz: bool = False,
                 instrucoes_extras: str = "", pesquisa_web: bool = False, limite_buscas_dia: int = 0) -> None:
        self.cliente = cliente
        self.banco = banco
        self.ferramentas = ferramentas
        self.ferramentas.persona = persona
        self.persona = persona
        self.modelo = modelo
        self.esforco = esforco
        self.veloz = veloz  # modo rápido da Anthropic (speed="fast"): mesmo modelo, mais rápido, dobro do preço
        self.pesquisa_web = pesquisa_web
        self.limite_buscas_dia = limite_buscas_dia
        self.sistema_fixo = montar_sistema(persona, instrucoes_extras)
        self.sessoes: dict[str, _Sessao] = {}
        self.rodadas: dict[str, str] = {}  # rodada -> conversa
        # último pedido respondido por aparelho (ou conversa): (pedido, resposta, quando) — para o "não era isso"
        self.ultimos: dict[str, tuple[str, str, float]] = {}
        self.reserva: Reserva | None = None  # reserva.Reserva (OpenAI), ligada pelo módulo se houver chave (1.16.27)
        self.rapido: Any = None  # rapido.Rapido, ligado pelo módulo quando o portal está registrado (1.12.0)
        # cada pedido respondido, à espera de ir para o portal (1.16.3): é com esse histórico que o agente é calibrado
        self.diario: list[dict[str, Any]] = []
        # 16/12: o que o Walter fez há pouco, por qualquer aparelho. A casa é uma só: "por que tá tocando Queen?" no Mac
        # tem de saber que foi o tablet que pôs e por quê. shortcut: só na memória, some se o add-on reiniciar
        self.recentes: list[dict[str, Any]] = []
        self.casa = Casa()       # tabela da casa: acha o aparelho sem modelo e pergunta na dúvida (1.14.0)
        # o que o Walter acabou de mandar: o aparelho leva um instante para avisar o HA, e nesse meio tempo o estado
        # lido ainda é o antigo ("liguei" seguido de "está ligado?" respondia "desligado") (1.15.0)
        self.mandados: dict[str, tuple[str, float]] = {}
        # abrir portão, porta, fechadura: quando foi mandado pela última vez, por qualquer aparelho (ABRIR_REPETIDO_S)
        self.abertos: dict[str, float] = {}

    # ───────────── API pública ─────────────
    async def conversar(self, conversa_id: str, texto: str, ferramentas_ha: list[dict[str, Any]],
                        prompt_ha: str = "", usuario: dict[str, Any] | None = None,
                        dispositivo: dict[str, Any] | None = None,
                        voz_token: str | None = None) -> Resposta | PedidoFerramentas:
        self._limpar()
        comando = sem_palavra_de_ativacao(texto)
        if not comando:  # só "Ei, Jarvis": não vai para o Claude nem entra no histórico; volta a ouvir
            return Resposta("Pois não?" if self.persona == "walter" else "Oi, pode falar?", True)
        if mandou_parar(comando):
            # 1.16.5: "para", "chega", "cala a boca": não vai para modelo nenhum, não executa nada e a pergunta
            # que estava no ar morre junto. O aparelho de voz corta o som; aqui a resposta é só um "Tá."
            # 22/12: o que este aparelho marcou para depois também cai, e ele diz o quê: o portão pode ter ficado aberto.
            # Quem só pede silêncio ("cala a boca") ou diz "não para" não desmarca nada
            self.sessoes.pop(conversa_id, None)
            fala = PAREI
            if not (_SO_SILENCIO.fullmatch(_so_palavras(comando)) or _NAO_PARA.match(normalizar(comando))):
                marcados, andando = self.ferramentas.cancelar_marcados(_origem(dispositivo, conversa_id))
                fala += f" Cancelei o que estava marcado: {', '.join(marcados)}." if marcados else ""
                fala += f" Já tinha começado e não parei: {', '.join(andando)}." if andando else ""
            log.info("Parar (%s): %s -> %s", conversa_id[:8], comando[:80], fala)
            self._anotar(comando, fala, dispositivo)
            return Resposta(fala, False)
        s = self.sessoes.get(conversa_id)
        if s is None or s.pendente_id or len(s.mensagens) > MAX_MENSAGENS:
            s = self.sessoes[conversa_id] = _Sessao()
        s.atualizada = time.monotonic()
        if s.ferramentas_ha is None:
            s.ferramentas_ha = [f for f in ferramentas_ha if f.get("name") not in NOMES | {"web_search"}]
            s.busca = self.busca_liberada()
        self._identificar(s.quem, usuario or {}, dispositivo or {})
        s.quem.origem = _origem(dispositivo, conversa_id)
        voz = self.ferramentas.voz
        if voz is not None:
            voz.preparar(s.quem.voz, voz_token)
            voz.confirmar_resposta(s.quem.voz, comando)
            ident = s.quem.voz.ident
            if ident and ident.pessoa_id and not s.quem.ha_user_id:  # pelo app vale o usuário logado
                s.quem.pessoa_id = ident.pessoa_id
            decidido = voz.tratar(s.quem.voz, comando, s.quem.pessoa_id, bool(s.quem.ha_user_id))
            if decidido is not None:  # cadastro/esquecer: decidido no código, fora do histórico do Claude
                log.info("Voz (%s): %s", conversa_id[:8], decidido[:200])
                return Resposta(decidido, True)
        if perguntou_hora(comando):
            # "que horas são" ia ao Claude (08/12, 13:34 e 19:10): a hora já está no relógio, não precisa de
            # modelo. Depois da voz: "Walter, que horas são?" é uma das frases do cadastro de voz
            fala = hora_falada(datetime.now())
            self._anotar(comando, fala, dispositivo)
            # conta como resposta: abrir portão nos 30 s seguintes continua pedindo confirmação (1.16.6)
            self.ultimos[s.quem.dispositivo or conversa_id] = (comando, fala, time.monotonic())
            s.mensagens += [{"role": "user", "content": [{"type": "text", "text": comando}]},  # "e em Lisboa?" depois
                            {"role": "assistant", "content": [{"type": "text", "text": fala}]}]
            return Resposta(fala, False)
        if self.ferramentas.mapa is not None:
            await self.ferramentas.mapa.atualizar()  # em cache; relê os painéis a cada 10 min
        s.rodadas = 0
        s.ha_feitas, s.prompt_ha = [], prompt_ha
        s.acoes_turno, s.cobrado, s.ampliado = 0, False, False
        s.comando, s.habito, s.habito_cru = comando, [], []
        s.quem.pedido, s.conversa_id = comando, conversa_id
        s.turnos += 1
        log.info("Pedido (%s): %s", conversa_id[:8], comando[:300])
        busca = self._buscar_na_casa(s, comando)
        if busca is not None and busca.achados and (
                busca.escolhido or (len(busca.achados) == 1 and not busca.aproximado)):
            resposta = await self._agir(s, comando, busca.acao, busca.achados)
            if resposta is not None:
                return resposta
        resposta = await self._volume_direto(s, comando)
        if resposta is not None:
            return resposta
        pedido = await self._tentar_rapido(conversa_id, s, comando, prompt_ha)
        if pedido is not None:
            return pedido
        n = len(busca.achados) if busca is not None else 0
        if (busca is not None and busca.acao != "estado" and not busca.grupo and not busca.escolhido
                and (2 <= n <= MAX_OPCOES or (n == 1 and busca.aproximado)) and not self._barrado(s, busca.achados)):
            # como a Alexa, mas lendo as opções: mais de um aparelho com esse nome (ou um só, achado por palavra
            # parecida) vira pergunta em vez de chute
            s.opcoes = {"acao": busca.acao, "itens": busca.achados, "quando": time.monotonic()}
            fala = (f"Você quis dizer {busca.achados[0].nome}?" if n == 1
                    else f"Tenho {n} com esse nome: {listar(busca.achados)}. Qual você quer?")
            s.mensagens.append({"role": "user", "content": [{"type": "text", "text": comando}]})
            s.mensagens.append({"role": "assistant", "content": [{"type": "text", "text": fala}]})
            log.info("Casa: %d aparelhos para %r; perguntei qual", n, comando[:80])
            return self._final(s, fala)
        return await self._pelo_claude(conversa_id, s, comando, prompt_ha)

    def _anotar(self, comando: str, resposta: str, dispositivo: dict[str, Any] | None) -> None:
        """Pedido resolvido no código, sem modelo e sem ação: vai para o histórico do portal como frase decorada."""
        self.diario.append({
            "quando": datetime.now(timezone.utc).isoformat(), "pedido": comando[:600], "resposta": resposta,
            "rota": "memoria", "ferramentas": [], "comodo": str((dispositivo or {}).get("area") or "")[:120],
            "perguntou": False, "correcao": False})
        del self.diario[:-MAX_DIARIO]

    # ───────────── tabela da casa (1.14.0) ─────────────
    def _buscar_na_casa(self, s: _Sessao, comando: str) -> Busca | None:
        """O pedido na tabela da casa. Com uma pergunta "qual você quer?" pendente, a frase é a resposta dela."""
        mapa = self.ferramentas.mapa
        pendente, s.opcoes = s.opcoes, None
        if (self.rapido is None or mapa is None or s.quem.modo_conhecer or e_correcao(comando)
                or self._tem_combinado_pessoal(s)):
            return None
        self.casa.atualizar(mapa.mapa)
        if pendente is not None:
            # a pergunta vale 1 minuto, e frase que começa com verbo é pedido novo ("apaga tudo"), não resposta
            if time.monotonic() - pendente["quando"] <= PERGUNTA_VALE_S and not Casa.e_comando(comando):
                atuais = {a.entity_id: a for a in self.casa.aparelhos}  # a casa pode ter mudado desde a pergunta
                escolhidos = self.casa.escolher(comando, pendente["itens"])
                if any(a.entity_id not in atuais for a in escolhidos):
                    escolhidos = []
                # não entendeu a resposta: o Claude segue a conversa, com a pergunta no histórico
                return Busca(pendente["acao"], [atuais[a.entity_id] for a in escolhidos], escolhido=True)
            s.perguntou = False
        if s.perguntou or self._fora_do_atalho(s, comando):
            return None
        return self.casa.buscar(comando, s.quem.area)

    def _fora_do_atalho(self, s: _Sessao, comando: str) -> bool:
        """Frase em que disseram "não era isso", ou para a qual a casa combinou outra coisa ("quando eu disser X, faça X e
        Y"): fica com o Claude, em qualquer atalho (22/12: o volume direto não conferia)."""
        if self.rapido is not None and self.rapido.recusada(comando, s.quem.area):
            return True
        frase = _so_palavras(comando)
        return bool(frase) and any(m.categoria == "gatilho" and frase in _so_palavras(m.texto)
                                   for m in self.banco.combinados(None))

    def _barrado(self, s: _Sessao, itens: list[Aparelho]) -> bool:
        """Tomada chamada "Portão" continua sendo portão, pelo nome ou por qualquer apelido (do HA ou do portal): mesma
        trava das ferramentas do Assist."""
        return any(self._identidade_assist(s, "HassTurnOn", _como_args(a)) for a in itens)

    async def _agir(self, s: _Sessao, comando: str, acao: str, itens: list[Aparelho]) -> Resposta | None:
        """Liga, desliga ou diz o estado direto no Home Assistant, pelo id do aparelho. None = deixa com o Claude."""
        if self._barrado(s, itens):
            return None
        pergunta = acao == "ligar" and any(self._abrir(s, "HassTurnOn", _como_args(a)) for a in itens)
        if pergunta:
            self._nao_abriu(s)
            return None  # tomada chamada "Portão": o Claude pergunta antes
        ha, agora, mandou = self.ferramentas.mapa.ha, time.monotonic(), False
        try:
            estados = [str((await ha.estado(a.entity_id) or {}).get("state") or "") for a in itens]
            if acao == "estado":  # só para responder; para ligar/desligar vale sempre o que o HA diz agora
                for n, a in enumerate(itens):
                    mandado = self.mandados.get(a.entity_id)
                    if mandado and agora - mandado[1] < MANDADO_VALE_S and estados[n] in ("on", "off"):
                        estados[n] = mandado[0]
            # por posição (dois aparelhos podem ter o mesmo nome): o que está fora do ar não impede os outros
            fora = [a for a, e in zip(itens, estados) if e in ("unavailable", "unknown", "")]
            vivos = [(a, e) for a, e in zip(itens, estados) if e not in ("unavailable", "unknown", "")]
            ligar = acao == "ligar"
            aviso = f"{listar(fora)} {'estão' if len(fora) > 1 else 'está'} fora do ar agora." if fora else ""
            if not vivos:
                fala = aviso
            elif acao == "estado":
                fala = "Está ligado." if vivos[0][1] == "on" else "Está desligado."
            else:
                # manda se o HA diz que falta, e também se o Walter acabou de comandar esse aparelho: o estado lido
                # ainda pode ser o antigo ("liga" e logo "desliga" respondia "já está desligado" e deixava aceso) (1.15.2)
                contrarios = {i for i, (estado, quando) in self.mandados.items()
                              if agora - quando < MANDADO_VALE_S and (estado == "on") != ligar}
                ids = [a.entity_id for a, e in vivos if (e == "on") != ligar or a.entity_id in contrarios]
                if ids:
                    await ha.servico("homeassistant", "turn_on" if ligar else "turn_off", {"entity_id": ids})
                    mandou = True
                    for i in ids:
                        self.mandados[i] = ("on" if ligar else "off", agora)
                    s.acoes_turno += 1
                    s.outras_feitas.append(f"casa {'ligar' if ligar else 'desligar'} {', '.join(ids)}"[:400])
                    s.habito += [{"action": f"homeassistant.turn_{'on' if ligar else 'off'}",
                                  "target": {"entity_id": i}} for i in ids]
                    fala = self.rapido.fala(Decisao("", {}, ["Pronto.", "Feito.", "Ligado." if ligar else "Desligado."]))
                else:
                    fala = "Já está ligado." if ligar else "Já está desligado."
                fala = f"{fala} {aviso}".strip()
        except HAErro as e:
            log.info("Casa: o Home Assistant recusou %s em %s (%s); segue pelo Claude", acao,
                     [a.entity_id for a in itens], e)
            return None
        finally:
            if not mandou:  # fora do ar, já ligado ou recusado: não conta como aberto
                self._nao_abriu(s)
        ids_todos = ", ".join(a.entity_id for a in itens)
        log.info("Casa: %s %s -> %s", acao, ids_todos, fala)
        s.pelo_rapido = ("memória", "")  # no Portal: resolvido no código, sem modelo (o que fez já está em outras_feitas)
        s.mensagens.append({"role": "user", "content": [{"type": "text", "text": (
            f"{comando}\n<nota>Já resolvido direto no Home Assistant ({acao}: {ids_todos}). Não execute de novo."
            "</nota>")}]})
        s.mensagens.append({"role": "assistant", "content": [{"type": "text", "text": fala}]})
        return self._final(s, fala)

    async def _volume_direto(self, s: _Sessao, comando: str) -> Resposta | None:
        """"Volume 50%", "som baixinho": o código já escolhe a barra e o valor; ia ao Claude só para ele repetir a
        escolha (22/12, cerca de 77 mil tokens por pedido). Volume relativo ("aumenta um pouco") segue pelo Claude."""
        mapa = self.ferramentas.mapa
        lugar = mapa.comodo_citado(comando) if mapa is not None else ""
        if (mapa is None or s.quem.modo_conhecer or not _so_volume(normalizar(comando), lugar)
                or self._fora_do_atalho(s, comando) or self._tem_combinado_pessoal(s)):
            return None
        vol = mapa.decidir_volume(comando, lugar or s.quem.area)
        if vol is None:
            return None
        barra, valor, pct = vol
        dominio = barra.split(".")[0]
        servico, dados = (("volume_set", {"entity_id": barra, "volume_level": valor}) if dominio == "media_player"
                          else ("set_value", {"entity_id": barra, "value": valor}))
        try:
            await mapa.ha.servico(dominio, servico, dados)
        except HAErro as e:
            log.info("Volume: o Home Assistant recusou %s (%s); segue pelo Claude", barra, e)
            return None
        fala = f"Volume em {pct} por cento."
        feito = f"{dominio}.{servico} {json.dumps(dados, ensure_ascii=False)}"[:400]
        log.info("Volume direto: %s -> %s", comando[:80], feito)
        s.acoes_turno += 1
        s.pelo_rapido = ("memória", feito)
        s.mensagens.append({"role": "user", "content": [{"type": "text", "text": (
            f"{comando}\n<nota>Já resolvido direto no Home Assistant ({feito}). Não execute de novo.</nota>")}]})
        s.mensagens.append({"role": "assistant", "content": [{"type": "text", "text": fala}]})
        return self._final(s, fala)

    async def _pelo_claude(self, conversa_id: str, s: _Sessao, comando: str,
                           prompt_ha: str) -> Resposta | PedidoFerramentas:
        vol = await self._volume_agora(s.quem, comando)
        s.mensagens.append({"role": "user", "content": [
            {"type": "text", "text": self._contexto(s, prompt_ha, comando, vol)},
            {"type": "text", "text": comando},
        ]})
        return await self._laco(conversa_id, s)

    def _receiver(self, quem: Quem, comando: str) -> Any:
        """Receiver do cartão para "aumenta"/"abaixa" sem número; o mesmo que decisoes() escolhe."""
        mapa = self.ferramentas.mapa
        if mapa is None:
            return None
        yt = mapa.decidir_youtube(comando, quem.area)
        onde = mapa.comodo_citado(comando) or (yt[1] if yt else "") or quem.area
        return mapa.receiver_do_pedido(comando, onde) if mapa.decidir_volume(comando, onde) is None else None

    async def _volume_agora(self, quem: Quem, comando: str) -> int | None:
        """Volume do receiver, lido agora, em %. 16/12: "aumenta um pouco o som" fazia o modelo pedir o estado pelo
        nome ("Receiver Denon"), o Home Assistant respondia erro (3 vezes no dia) e ele subia sem saber de onde."""
        rec = self._receiver(quem, comando)
        if rec is None:
            return None
        try:
            v = ((await self.ferramentas.mapa.ha.estado(rec.entity_id) or {}).get("attributes") or {}).get("volume_level")
        except Exception:  # noqa: BLE001 - sem a leitura, o modelo consulta como antes
            return None
        return round(v * 100) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    async def _tentar_rapido(self, conversa_id: str, s: _Sessao, comando: str, prompt_ha: str) -> PedidoFerramentas | None:
        """Comando simples: uma ferramenta do Assist decidida pelo caminho rápido, sem passar pelo Claude (1.12.0)."""
        if (self.rapido is None or s.perguntou or s.quem.modo_conhecer or e_correcao(comando)
                or not self.rapido.candidato(comando) or self._fora_do_atalho(s, comando)
                or self._tem_combinado_pessoal(s)):
            return None
        mapa = self.ferramentas.mapa
        if mapa is not None and (  # pedidos em que o código já escolhe o aparelho (YouTube, volume)
                mapa.decidir_youtube(comando, s.quem.area) is not None or mapa.telas_youtube(comando, s.quem.area)
                or mapa.decidir_volume(comando, mapa.comodo_citado(comando) or s.quem.area) is not None
                or mapa.receiver_do_pedido(comando, mapa.comodo_citado(comando) or s.quem.area) is not None):
            log.info("Rápido: YouTube ou volume, o código já escolhe o aparelho; segue pelo Claude")
            return None
        # só o que vale para a casa toda: apelidos, correções e combinados que qualquer pessoa ensinou
        memorias = "\n".join(f"- {m.texto}" for m in self.banco.buscar(limite=40))
        d = await self.rapido.decidir(comando, s.ferramentas_ha or [], prompt_ha, s.quem.area, memorias)
        if d is None:
            return None
        if not d.ferramenta.startswith("script__") and "name" not in d.args and LUZES_PEDIDO.search(normalizar(comando)):
            # "a luz do cômodo" sem script: o Claude tem a ferramenta que pega também tomadas e fitas de LED
            log.info("Rápido: luzes de um cômodo sem script; segue pelo Claude")
            return None
        if tomadas_do_comodo(d.ferramenta, d.args, comando):
            log.info("Rápido: todas as tomadas do cômodo; segue pelo Claude")
            return None
        if self._identidade_assist(s, d.ferramenta, d.args):
            return None  # portão/fechadura sem identidade: o Claude explica com jeito
        if self._abrir(s, d.ferramenta, d.args):
            log.info("Rápido: abrir sem verbo claro, logo depois de outra resposta ou repetido; segue pelo Claude")
            return None
        if await self._ar(s, d.ferramenta, d.args):
            self.rapido.esquecer(comando, s.quem.area)
            log.info("Rápido: ar sem cômodo dito ou fora do ar; segue pelo Claude")
            return None
        tid, rodada = "rapido_" + uuid.uuid4().hex[:12], uuid.uuid4().hex
        s.rapido = {"decisao": d, "comando": comando, "prompt_ha": prompt_ha, "id": tid}
        s.pendente_id, s.pendente_ordem, s.pendente_resultados = rodada, [tid], {}
        s.pendente_nomes, s.pendente_args = {tid: d.ferramenta}, {tid: d.args}
        self.rodadas[rodada] = conversa_id
        if d.origem == "memória":
            log.info("Rápido (frase conhecida): %s %s", d.ferramenta, _curto(d.args, 200))
        return PedidoFerramentas(rodada, [{"id": tid, "nome": d.ferramenta, "args": d.args}])

    def _abrir(self, s: _Sessao, nome: str, args: dict[str, Any], depois: bool = False) -> str | None:
        """Abrir portão, porta, fechadura (1.16.6). 08/12, 19:01: nove segundos depois de uma resposta, na janela em
        que o aparelho segue ouvindo sem "Ei Walter", um som da sala foi transcrito como "Ape a porta de rolo" e a
        porta de rolo abriu. Sem o verbo claro, ou logo em seguida a outra resposta, ele pergunta antes; o sim no
        pedido seguinte libera, só para o que foi perguntado (22/12: qualquer resposta, até "obrigado", liberava, e o
        sim do portão valia para outra porta). 17/12, 10:52: o mesmo portão foi mandado por dois aparelhos em 5 s;
        repetido em ABRIR_REPETIDO_S, também pergunta. Liberado, anota a hora em self.abertos (por isso só chamar antes
        de mandar). 22/12: confere também o que fecha uma porta ou o lugar inteiro, por script ou por cena, para o Assist,
        o atalho e as ferramentas próprias darem no mesmo. depois: já é para daqui a pouco, então a hora na frase não
        atrapalha. Devolve o aviso quando não é para executar; None = pode seguir."""
        frase = _so_agora(s.comando)
        tipo = dominio_do_alvo(args, s.prompt_ha)
        alvo = {**args, "domain": [*_lista(args.get("domain")), tipo]} if tipo else args
        if lugar := self._lugar(nome, alvo):
            # a loja inteira confere a frase de agora: "É para fechar a loja?" -> "não" fechava (22/12)
            if self._respondeu(s, lugar[0], nome, alvo) or _pediu_o_lugar(*lugar, s.comando if depois else frase):
                return None
            return self._perguntar(s, lugar[0], nome, alvo, "")
        if not e_sensivel_assist(nome, alvo):
            return None
        if _fecha(nome, alvo):
            # 22/12: pelo Assist, "Bom dia, portão." fechava o portão. Fechar daqui a pouco nunca pediu confirmação (1.16.7)
            if depois or self._pediu(s, "fechar", nome, alvo):
                return None
            return self._perguntar(s, "fechar", nome, alvo, "a frase não diz isso com clareza")
        if not _ABRE.search(nome):
            return None
        palavras = self._alvo(nome, alvo)
        perguntou = s.turnos - 1 in s.porta_perguntada.values()
        # "liga" só abre dizendo a porta: com "liga a luz da frente", a porta de rolo abria (22/12)
        verbo = any(v == "abrir" for v, *_ in _ordens(frase)) or _LIGA_ALARME.search(o_que_manda(frase)) or (
            "lig" in o_que_manda(frase) if args.get("area") and not args.get("name")
            else self._clara("ligar", nome, alvo, frase))
        agora, chave = time.monotonic(), _chave_aberto(nome, args)
        anterior = self.ultimos.get(s.quem.dispositivo) if s.quem.dispositivo else None
        if self._respondeu(s, "abrir", nome, alvo):
            motivo = None
        elif perguntou and _NAO_ABRIR.search(normalizar(s.comando)):
            motivo = "a pessoa acabou de responder que não"
        elif not verbo and frase != s.comando:
            motivo = "a pessoa falou de outra hora ou de uma condição, e abrir é só na hora"
        elif not verbo or (_frase_clara("nao", palavras, frase) and not _frase_clara("abrir", palavras, frase)):
            motivo = "a frase que chegou não tem o verbo claro"
        elif self._outra_coisa(frase, nome, alvo, palavras):
            motivo = "a pessoa falou para abrir outra coisa"
        elif anterior and agora - anterior[2] < ABRIR_SEGUIDO_S:
            motivo = "o pedido chegou logo depois da última resposta, talvez sem a palavra de ativação"
        elif any(agora - t < ABRIR_REPETIDO_S and (k == chave or _mesmo_alvo(self._alvo(k, {}), palavras))
                 for k, t in self.abertos.items()):  # 22/12: também quando a outra vez foi por outra ferramenta
            motivo = ("o mesmo comando foi mandado há poucos segundos, talvez por outro aparelho que ouviu o mesmo "
                      "pedido, e repetir pode parar o que já está abrindo")
        else:
            motivo = None
        if motivo is None:
            self.abertos = {k: t for k, t in self.abertos.items() if agora - t < ABRIR_REPETIDO_S}  # sem crescer
            self.abertos[chave] = agora
            s.abriu[palavras] = (s.turnos, chave)
            return None
        return self._perguntar(s, "abrir", nome, alvo, motivo)

    def _outra_coisa(self, frase: str, nome: str, alvo: dict[str, Any], palavras: frozenset[str]) -> bool:
        """A frase manda abrir uma coisa que não é este alvo? "Abre a porta do banheiro" abria a de rolo, se o modelo a
        escolhesse (22/12)."""
        ditas, mapa = _objetos(frase, "abrir") or set(), self.ferramentas.mapa
        so_area = bool(alvo.get("area")) and not alvo.get("name")
        # fechadura, alarme, cômodo inteiro ou casa sem mapa: "a porta" não dá para conferir, então vale
        if (so_area or "fechadura" in palavras or re.search(r"alarm", f"{nome} {alvo.get('domain')}", re.I)
                or mapa is None or not mapa.mapa.entidades):
            ditas -= _TIPOS_DE_PORTA | {"alarme"}
        if so_area:
            ditas -= palavras | {"tudo"}
        return bool(ditas) and not self._clara("abrir", nome, alvo, frase)

    def _nao_abriu(self, s: _Sessao, *chaves: str) -> None:
        """O comando não saiu (sem chaves, nenhum deste pedido): tentar de novo não é repetir, e não há o que fechar."""
        for p, (turno, chave) in list(s.abriu.items()):
            if chave in chaves or (not chaves and turno == s.turnos):
                del s.abriu[p]
                self.abertos.pop(chave, None)

    def _perguntar(self, s: _Sessao, sentido: str, nome: str, args: dict[str, Any], motivo: str) -> str:
        s.porta_perguntada[sentido, self._alvo(nome, args)] = s.turnos
        # o nome que faz dele uma porta: "Abrir portão" (o botão), não "Relé 3"
        quem = next((n for k in ("name", "aliases") for n in _lista(args.get(k)) if e_porta("", "", n)), "") or " ".join(
            _lista(args.get("name")) or _lista(args.get("area"))) or nome.split("__")[-1].replace("_", " ")
        if lugar := self._lugar(nome, args):
            return NAO_DISSE.format(nome=" ".join(lugar))
        return ABRIR_CONFIRMA.format(faz={"abrir": "abre", "fechar": "fecha"}[sentido], acao=sentido, nome=quem, motivo=motivo)

    def _travas_proprias(self, s: _Sessao, nome: str, args: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
        """servico_chamar, atalho_executar, acoes_executar e depois_executar passam pelas mesmas conferências da frase
        que o Assist (22/12): por elas a porta de rolo abria e a loja fechava só com o confirmado=true do modelo.
        Um passo barrado barra o pedido inteiro; o aviso junta todos, para a pergunta falar de todos.

        Quem comanda na casa pode abrir: em porta, portão e lugar inteiro quem confirma é a frase da pessoa, não o
        modelo. Clara, os args voltam com confirmado=true; senão pergunta. Fechadura e alarme seguem com o modelo."""
        avisos: list[str] = []
        antes, abriu = self.abertos, dict(s.abriu)
        passos = self.ferramentas.passos_do_pedido(nome, args)
        # o mesmo portão duas vezes na sequência é um pedido só, não uma repetição
        for ferramenta, alvo, confirmar in {json.dumps(p): p for p in passos}.values():
            aviso = self._abrir(s, ferramenta, alvo, nome == "depois_executar")
            if aviso is None and confirmar in ("abrir", "fechar") and nome != "depois_executar":
                if not self._pediu(s, confirmar, ferramenta, alvo):
                    aviso = self._perguntar(s, confirmar, ferramenta, alvo, "a frase não diz isso com clareza")
            if aviso:
                avisos.append(aviso)
        if avisos:
            self.abertos, s.abriu = antes, abriu  # nada vai rodar: não conta como mandado
            return "\n".join(dict.fromkeys(avisos)), args
        pedem = {c for _, _, c in passos if c}
        if pedem and "outro" not in pedem and nome != "depois_executar":
            args = {**args, "confirmado": True}
        return None, args

    def _pediu(self, s: _Sessao, sentido: str, ferramenta: str, alvo: dict[str, Any]) -> bool:
        """A pessoa mandou abrir/fechar este alvo, na frase de agora ou respondendo a uma pergunta?"""
        # abriu no pedido anterior, ou o Walter acabou de dizer "o portão está aberto", e agora só "pode fechar": é a mesma
        # porta. Nunca abre nem fecha o lugar inteiro
        palavras = self._alvo(ferramenta, alvo)
        abriu = sentido == "fechar" and not self._lugar(ferramenta, alvo) and (
            palavras <= {*_palavras(self._anterior(s).partition("\n")[2])} or any(
                t == s.turnos - 1 and _mesmo_alvo(p, palavras) for p, (t, _) in s.abriu.items()))
        return self._clara(sentido, ferramenta, alvo, s.comando, abriu) or self._respondeu(s, sentido, ferramenta, alvo)

    def _respondeu(self, s: _Sessao, sentido: str, ferramenta: str, alvo: dict[str, Any]) -> bool:
        """É a resposta a uma pergunta do pedido anterior sobre este alvo? 21/12, 17:59: a pergunta veio de outra
        ferramenta e o "Isso. Sim." era barrado. Vale também a que ele fez com as palavras dele: o sim para "Quer que eu
        abra o portão social?", ou o nome ("o social") depois de "Qual: o social ou o da garagem?" (22/12)."""
        palavras = self._alvo(ferramenta, alvo)
        sim = _aceitou(s.comando, sentido, palavras)
        if sim and any(t == s.turnos - 1 and q == sentido and _mesmo_alvo(p, palavras)
                       for (q, p), t in s.porta_perguntada.items()):
            return True
        pedido, _, fala = self._anterior(s).partition("\n")
        if not fala.rstrip().endswith("?"):
            return False
        pergunta = normalizar(re.split(r"[.!?]\s", fala.rstrip())[-1])
        if re.search(r"\b(?:ou|qual|quais)\b", pergunta):  # "sim" não diz qual; o nome próprio da porta diz
            ditas = _nomes(o_que_manda(s.comando)) - _TIPOS_DE_PORTA
            return bool(ditas) and ditas <= palavras and not self._lugar(ferramenta, alvo) and not (
                _NAO_ABRIR.search(normalizar(s.comando))) and (
                pedidos := _objetos(pedido, sentido)) is not None and pedidos <= palavras
        if not sim or _NAO_E_AGORA.search(pergunta):
            return False
        # "Abro o portão?" é ele falando de si; na frase da pessoa, "abro" não é ordem
        pergunta = re.sub(r"\b(abr|fech|encerr)o\b", r"\1a", pergunta)
        if _objetos(pergunta, sentido) == set():  # "Quer que eu abra?": a porta é a que a pessoa disse
            # o lugar inteiro só com a ordem dita: "a loja está com a janela aberta" não é para fechar a loja
            pergunta = pedido if self._lugar(ferramenta, alvo) else f"{sentido} {pedido}"
        return self._clara(sentido, ferramenta, alvo, pergunta)

    def _clara(self, sentido: str, ferramenta: str, alvo: dict[str, Any], frase: str, citou: bool = False) -> bool:
        """A frase manda abrir/fechar este alvo, por qualquer um dos nomes dele?"""
        frase = _so_agora(frase)
        if lugar := self._lugar(ferramenta, alvo):
            return _pediu_o_lugar(*lugar, frase)
        if not alvo.get("name") and alvo.get("area"):
            return any(pediu_o_lugar(sentido, normalizar(a).replace("_", " "), frase) for a in _lista(alvo["area"]))
        palavras, mapa = self._alvo(ferramenta, alvo), self.ferramentas.mapa
        nomes = _lista(alvo.get("aliases"))
        jeitos, area = [palavras], set()  # cada nome que a casa dá a esta porta, em palavras; e as do cômodo dela
        ditos = {normalizar(n) for n in _lista(alvo.get("name"))}
        for e in mapa.mapa.entidades.values() if mapa is not None else ():  # o Assist só manda o nome, ou um script
            dela = [e.nome, *e.apelidos, *self.casa.apelidos_portal.get(e.entity_id, [])]
            if (e.entity_id in _lista(alvo.get("entity_id")) or ditos & {normalizar(n) for n in dela}
                    or ferramenta.startswith("script__") and _palavras_alvo("", {"name": e.nome}) == palavras):
                nomes += dela[1:]
                area.update(_palavras(e.area))
                jeitos.append(_palavras_alvo("", {"name": e.nome, "domain": e.entity_id.split(".")[0],
                                                  "device_class": e.classe}))
        jeitos += [self._alvo("", {"name": n}) for n in nomes]
        aqui = area.union(*jeitos)  # o cômodo da própria porta não é outro nome: "a porta da loja" é a de rolo
        # "a porta da loja": o cômodo colado no tipo, e então valem só as portas de lá (22/12)
        no_comodo = re.search(rf"\bportao?(?: (?:tod|inteir)[ao])? [dn][ao] (?:{'|'.join(area) or '$'})\b",
                              " ".join(_palavras(frase)))
        for p in dict.fromkeys(jeitos):
            outras = set().union(*self._portas(p)) - set().union(*jeitos)
            # "abre o portão" quando a casa (ou o cômodo dito) só tem o "Portão social" também diz qual é
            if _frase_clara(sentido, p, frase, outras, citou, aqui) or any(
                    (self._alvo("", {"name": t}) == p or no_comodo and self._portas(frozenset([t]), area) == {p})
                    and _frase_clara(sentido, frozenset([t]), frase, outras, False, aqui)
                    for t in p & _TIPOS_DE_PORTA):
                return True
        return False

    def _lugar(self, ferramenta: str, args: dict[str, Any]) -> tuple[str, str] | None:
        """("fechar", "loja") se o alvo abre ou fecha o lugar inteiro, pelo id do script ou por qualquer nome dele: na casa
        de verdade "Abrir loja" é o script.ligar_loja, e fechar a loja também é uma cena (22/12)."""
        nomes, mapa = [ferramenta, *_lista(args.get("name")), *_lista(args.get("aliases"))], self.ferramentas.mapa
        if ferramenta.startswith("script__") and mapa is not None:
            eid = ferramenta.replace("script__", "script.", 1)
            if e := mapa.mapa.entidades.get(eid):
                nomes += [e.nome, *e.apelidos, *self.casa.apelidos_portal.get(eid, [])]
        return next(filter(None, map(abre_ou_fecha_lugar, nomes)), None)

    def _portas(self, palavras: frozenset[str], comodo: Collection[str] = ()) -> set[frozenset[str]]:
        """As portas da casa (ou só do cômodo, em palavras) do mesmo tipo ("portao"), pelas palavras do nome; o tipo pode
        estar só num apelido."""
        mapa, achadas = self.ferramentas.mapa, set()
        for e in mapa.mapa.entidades.values() if mapa is not None else ():
            outros = (*e.apelidos, *self.casa.apelidos_portal.get(e.entity_id, []))
            p = _palavras_alvo("", {"name": e.nome, "domain": e.entity_id.split(".")[0], "device_class": e.classe})
            # a que não está exposta só conta se for o próprio "Portão"
            if (p.union(*map(_palavras, outros)) & palavras & _TIPOS_DE_PORTA and (e.exposta or p <= _TIPOS_DE_PORTA)
                    and (not comodo or {*_palavras(e.area)} & {*comodo})
                    and e.entity_id.split(".")[0] in ("cover", "switch", "button", "script", "lock")
                    and e_porta(e.entity_id, e.classe, e.nome, *outros)):
                achadas.add(p)
        return achadas

    def _alvo(self, nome: str, args: dict[str, Any]) -> frozenset[str]:
        """_palavras_alvo; "Portão" sem mais nada é o "Portão social" quando a casa só tem esse."""
        palavras = _palavras_alvo(nome, args)
        portas = self._portas(palavras) if palavras <= _TIPOS_DE_PORTA else set()
        return next(iter(portas)) if len(portas) == 1 else palavras

    async def _ar(self, s: _Sessao, nome: str, args: dict[str, Any]) -> str | None:
        """Temperatura do ar (1.16.4). 08/12, 16:02: "coloca o ar em 24 graus" foi para o ar da loja, que estava fora
        do ar, e a resposta foi "Pronto". Devolve o aviso quando não é para executar; None = pode seguir.

        Ar por infravermelho ligado no controle aparece desligado no Home Assistant: antes da temperatura o Walter
        manda o modo frio, que leva o estado inteiro para o aparelho."""
        mapa = self.ferramentas.mapa
        if not nome.endswith("HassClimateSetTemperature") or mapa is None:
            return None
        ares = [e for e in mapa.mapa.entidades.values() if e.entity_id.startswith("climate.") and e.exposta]
        area, dito_nome = normalizar(str(args.get("area") or "")), normalizar(str(args.get("name") or ""))
        alvo = [e for e in ares if (not area or normalizar(e.area) == area)
                and (not dito_nome or dito_nome in [normalizar(x) for x in (e.nome, *e.apelidos)])]
        if not alvo:
            return None  # o Home Assistant responde que não achou
        falado, aqui = normalizar(self._falado(s)), normalizar(s.quem.area)

        def pedido(e: Any) -> bool:  # a pessoa falou o cômodo ou o nome, ou está no cômodo dele
            return bool(aqui and normalizar(e.area) == aqui) or any(
                p and re.search(rf"\b{re.escape(p)}\b", falado) for p in map(normalizar, (e.area, e.nome, *e.apelidos)))

        if len(ares) > 1 and not all(pedido(e) for e in alvo):
            return AR_QUAL.format(nomes=", ".join(e.nome for e in ares))
        estados = {e.entity_id: str((await mapa.ha.estado(e.entity_id) or {}).get("state") or "") for e in alvo}
        fora = [e.nome for e in alvo if estados[e.entity_id] == "unavailable"]
        if fora:
            return AR_FORA.format(nome=", ".join(fora))
        for e in alvo:
            if estados[e.entity_id] == "off":
                try:
                    await mapa.ha.servico("climate", "set_hvac_mode", {"entity_id": [e.entity_id], "hvac_mode": "cool"})
                    log.info("Ar: %s aparecia desligado; mandei o modo frio antes da temperatura.", e.entity_id)
                except Exception as ex:  # noqa: BLE001 - a temperatura segue; se o ar não ligar, o HA avisa
                    log.warning("Ar: não consegui ligar %s antes da temperatura: %s", e.entity_id, ex)
        return None

    def _tem_combinado_pessoal(self, s: _Sessao, qualquer: bool = False) -> bool:
        """Quem fala tem preferência só dela sobre este pedido ("comigo é só o abajur"): o atalho não a conhece, fica
        com o Claude. Preferência de outro assunto ("prefere respostas curtas") não tira o atalho (13/12, 23/12);
        gatilho pessoal sempre tira. `qualquer`: qualquer combinado pessoal conta (não decorar a frase para a casa)."""
        pedido = s.comando
        ant = self.ultimos.get(s.quem.dispositivo or s.conversa_id)
        if ant and time.monotonic() - ant[2] < CONTINUACAO_S:  # "agora a da sala" herda o assunto do pedido anterior
            pedido = f"{ant[0]}\n{pedido}"
        return s.quem.pessoa_id is not None and any(
            m.pessoa_id and (qualquer or m.categoria == "gatilho" or preferencia_do_pedido(m.texto, pedido))
            for m in self.banco.combinados(s.quem.pessoa_id, limite=-1))  # todos: um antigo também vale

    def busca_liberada(self, agora: datetime | None = None) -> bool:
        """Busca ligada nesta casa e ainda abaixo do limite de hoje (dia local, desde a meia-noite)."""
        if not self.pesquisa_web or self.limite_buscas_dia <= 0:
            return False
        meia_noite = (agora or datetime.now().astimezone()).replace(hour=0, minute=0, second=0, microsecond=0)
        feitas = self.banco.buscas_desde(meia_noite.astimezone(timezone.utc).isoformat(timespec="seconds"))
        if feitas >= self.limite_buscas_dia:
            log.info("Limite de %d buscas na web por dia atingido; conversa sem busca.", self.limite_buscas_dia)
            return False
        return True

    def _identificar(self, quem: Quem, usuario: dict[str, Any], dispositivo: dict[str, Any]) -> None:
        """Pelo app/painel, o usuário logado no HA identifica a pessoa (se já estiver ligado a alguém da casa)."""
        uid = str(usuario.get("id") or "") or None
        if uid:
            quem.ha_admin = bool(usuario.get("admin"))
        if uid and uid != quem.ha_user_id:
            quem.ha_user_id, quem.ha_user_nome = uid, str(usuario.get("nome") or "")
            p = self.banco.pessoa_por_ha_user(uid)
            if p is not None:
                quem.pessoa_id = p.id
        quem.dispositivo = str(dispositivo.get("nome") or quem.dispositivo)
        quem.area = str(dispositivo.get("area") or quem.area)

    def decisoes(self, quem: Quem, comando: str, volume_agora: int | None = None) -> list[str]:
        """Escolhas tomadas no código para este pedido, para não depender do modelo: aparelho do YouTube quando a
        pessoa não disse onde, e cômodo das luzes quando ela não disse qual."""
        mapa = self.ferramentas.mapa
        if mapa is None:
            return []
        linhas, area_aparelho = [], ""
        yt = mapa.decidir_youtube(comando, quem.area)
        if yt is not None:
            desc, area_aparelho = yt
            linhas.append(f"Decidido para este pedido: tocar em {desc}"
                          f"{' — cômodo ' + area_aparelho if area_aparelho else ''}. Não pergunte em qual aparelho.")
        telas = mapa.telas_youtube(comando, quem.area) if yt is None else []
        if telas:
            linhas.append("Decidido para este pedido: mais de uma tela serve aqui: " + "; ".join(telas) + ". Veja "
                          "qual TV está ligada agora e use essa. Se nenhuma estiver ligada, pergunte em qual (diga os nomes).")
        t = normalizar(comando)
        if LUZES_PEDIDO.search(t) and not mapa.comodo_citado(comando):
            comodo = quem.area if quem.area in mapa.mapa.areas else (area_aparelho or quem.area)
            if comodo:
                linhas.append(f"Decidido para este pedido: as luzes são do cômodo {comodo}; use luzes_comodo com "
                              f"comodo=\"{comodo}\". Não pergunte de qual cômodo.")
        onde_som = mapa.comodo_citado(comando) or area_aparelho or quem.area
        vol = mapa.decidir_volume(comando, onde_som)
        trecho = _trecho_do_volume(t, mapa.comodo_citado(comando)) if vol is not None else ""
        if trecho:
            vol = mapa.decidir_volume(trecho, onde_som)  # "luz em 50% e o som em 30%": o número do som
        elif vol is not None:
            # 22/12: "não deixa o som alto" chegava ao modelo como "Decidido: volume 75%"; aqui vai só o aparelho certo
            linhas.append(f"Decidido para este pedido: o volume aqui é o de {vol[0]}. Isto diz só o aparelho; se é para "
                          "mexer, quanto e quando, quem diz é a frase. Não use outra barra nem teclas de volume.")
            vol = None
        rec = self._receiver(quem, comando)
        if rec is not None:  # 16/12: um volume só por cômodo, o do cartão; a barra antiga do Fire TV tinha outro número
            teto = round(rec.extra["volume_max_painel"] * 100)
            atual = (f"o volume agora é {volume_agora}% (já lido, não consulte)" if volume_agora is not None
                     else "veja o volume atual")
            delta = mapa.delta_volume(comando)
            # 18/12: "aumenta o volume no 5%" virou volume 5%; com número, o pedido diz quanto mudar
            if delta is None:
                passo = "10 pontos por vez (5 em \"um pouquinho\")"
            else:
                passo = (f"exatamente {delta:+d} pontos a partir do volume atual (é quanto mudar, não o valor final)")
                if abs(delta) > SALTO_VOLUME_PERGUNTA:
                    passo += (f"; mais de {SALTO_VOLUME_PERGUNTA} pontos de uma vez: antes pergunte se é para ficar em "
                              f"{abs(delta)}% ou mudar {abs(delta)} pontos")
            linhas.append(f"Decidido para este pedido: o volume aqui é o de {rec.entity_id} (o som do painel, de 0 a 100%, "
                          f"no máximo {teto}%). Para aumentar ou baixar, {atual} e use media_player.volume_set "
                          f"nele, {passo}; fale o número em por cento. \"Tá alto\" ou "
                          f"\"muito alto\" é reclamação: baixe. \"Tá baixo\": aumente. Sem dar para saber, pergunte. "
                          f"Não use outra barra nem teclas de volume.")
        delta = mapa.delta_volume(comando) if rec is None else None
        barra_delta = mapa.barra_volume(onde_som) if delta is not None else None
        if barra_delta is not None:  # 18/12: casa sem receiver no cartão também muda pela diferença, não pelo número
            linhas.append(f"Decidido para este pedido: mudar o volume em exatamente {delta:+d} pontos a partir do valor "
                          f"atual de {barra_delta.entity_id} (leia antes; é quanto mudar, não o valor final)."
                          + (f" Mais de {SALTO_VOLUME_PERGUNTA} pontos de uma vez: antes pergunte se é para ficar em "
                             f"{abs(delta)}% ou mudar {abs(delta)} pontos." if abs(delta) > SALTO_VOLUME_PERGUNTA else ""))
        if vol is not None:
            barra, valor, pct = vol
            # 22/12: "apaga a luz às 22h e coloca o volume em 30%": com outra ordem junto, a hora pode valer para os dois
            inicio, fim = (("Decidido para este pedido:", "") if trecho == t else
                           ("Para quando for a hora de mexer no volume:", " Isto não manda mexer já: se é agora ou depois, "
                            "quem diz é a frase."))
            if barra.startswith("media_player."):
                linhas.append(f"{inicio} volume {pct}% = media_player.volume_set em {barra} com "
                              f"volume_level={valor} (é o som do painel). Não use teclas de volume nem outra barra.{fim}")
            else:
                linhas.append(f"{inicio} volume {pct}% = {barra.split('.')[0]}.set_value em {barra} com "
                              f"value={valor}. Use essa barra do painel, não teclas de volume.{fim}")
        for x in linhas:
            log.info("%s", x)
        return linhas

    def _contexto(self, s: _Sessao, prompt_ha: str, comando: str = "", volume_agora: int | None = None) -> str:
        """Bloco de contexto do turno: hora sempre; o resto só quando mudou desde o último turno."""
        pessoas = self.banco.pessoas()
        pessoa = self.banco.pessoa(s.quem.pessoa_id)
        nome = pessoa.chamar if pessoa else ""
        # aprender vem antes da memória: a correção gravada agora já entra nos combinados deste turno
        # no primeiro contato nada é gravado antes do "posso guardar?": o roteiro cuida das preferências
        ap = (Aprendizado([]) if s.quem.modo_conhecer
              else aprender(self.banco, comando, s.quem.pessoa_id, nome, s.quem.ultima_lembranca))
        if ap.guardada is not None:
            s.quem.ultima_lembranca = ap.guardada.id
            log.info("Aprendido [%d]: %s", ap.guardada.id, ap.guardada.texto[:200])
        combinados = self.banco.combinados(s.quem.pessoa_id)
        mudancas = self.banco.mudancas()
        ids = {m.id for m in combinados} | {m.id for m in mudancas}
        memoria = texto_memoria([m for m in self.banco.buscar(limite=40, pessoa_id=s.quem.pessoa_id)
                                 if m.id not in ids])
        bloco = texto_combinados(combinados, nome)
        if bloco:
            memoria += "\n\n" + bloco
        if mudancas:
            memoria += ("\n\nMudanças que já foram pedidas e feitas nesta casa (valem sempre; não desfaça nem peça de "
                        "novo):\n" + "\n".join(f"- [{m.id}] ({m.atualizado[:10]}) {m.texto}" for m in mudancas))
        hoje = datetime.now().astimezone().date()
        fav = texto_favoritos(self.banco.favoritos(s.quem.pessoa_id, (hoje - timedelta(days=FAVORITOS_DIAS)).isoformat()),
                              nome)
        if fav:
            memoria += "\n\n" + fav
        quem = texto_quem(s.quem, pessoa, pessoas)
        if self.ferramentas.voz is not None:
            linha_voz = self.ferramentas.voz.texto_contexto(s.quem.voz)
            if linha_voz:
                quem += "\n" + linha_voz
        partes = [linha_agora(datetime.now())]
        if quem != s.ultimo_quem:
            partes.append(quem)
            s.ultimo_quem = quem
        if memoria != s.ultima_memoria:
            partes.append(memoria)
            s.ultima_memoria = memoria
        mapa = self.ferramentas.mapa.resumo() if self.ferramentas.mapa is not None else ""
        if mapa and mapa != s.ultimo_mapa:
            partes.append(mapa)
            s.ultimo_mapa = mapa
        recentes = self._texto_recentes(s)
        if recentes:
            partes.append(recentes)
        ex = s.quem.ultima_sequencia
        if ex is not None and getattr(ex, "em_fundo", False) and ex.terminou and not ex.relatado:
            ex.relatado = True
            partes.append("Resultado do pedido anterior que rodou em segundo plano: " + self.ferramentas.acoes.relatorio(ex))
        anterior = self.ultimos.get(s.quem.dispositivo or s.conversa_id)
        if anterior and e_correcao(comando, anterior[1]):
            if time.monotonic() - anterior[2] <= CORRECAO_JANELA_S:
                if self.rapido is not None:  # "não era isso": a frase anterior fica com o Claude daqui em diante
                    self.rapido.recusar(anterior[0], s.quem.area)
                self.banco.registrar_falha("corrigido", anterior[0], f"resposta: {anterior[1]} | correção: {comando}",
                                           pessoa_id=s.quem.pessoa_id)
                ap.linhas.append(AVISO_CORRECAO.format(pedido=anterior[0][:120]))
                log.info("Pedido corrigido pela pessoa: %r -> %r", anterior[0][:120], comando[:120])
        for x in ap.linhas:
            log.info("%s", x)
        partes += ap.linhas + self.decisoes(s.quem, comando, volume_agora)
        if s.turnos == 1 and not s.quem.modo_conhecer and self.ferramentas.mapa is not None:
            try:
                sug = sugestao_para_oferecer(self.banco, s.quem.pessoa_id, bool(s.quem.ha_user_id and s.quem.ha_admin),
                                             hoje, self.ferramentas.passos_seguros)
            except Exception:  # noqa: BLE001 - sugestão é extra
                log.exception("Não consegui procurar sugestões de automação")
                sug = None
            if sug is not None:
                linha = texto_oferta(sug, sug[7] == "aguardando_admin")
                log.info("%s", linha)
                partes.append(linha)
        if s.quem.modo_conhecer:
            partes.append(EM_ANDAMENTO)
        elif s.turnos == 1 and (not pessoas or (s.quem.ha_user_id and s.quem.pessoa_id is None)):
            desde = (datetime.now(timezone.utc) - timedelta(days=DIAS_SEM_INSISTIR)).isoformat(timespec="seconds")
            if not self.banco.recusou_conhecer_desde(desde):
                partes.append(OFERECER_PRIMEIRA_VEZ if not pessoas
                              else OFERECER_NOVA_PESSOA.format(nome=s.quem.ha_user_nome or "sem nome"))
        elif s.turnos == 1 and pessoa is not None and random.random() < CHANCE_AOS_POUCOS:
            partes.append(CONHECER_AOS_POUCOS.format(quem=pessoa.chamar))
        return "<contexto>\n" + "\n\n".join(partes) + "\n</contexto>"

    async def continuar(self, rodada: str, resultados: list[dict[str, Any]]) -> Resposta | PedidoFerramentas:
        conversa_id = self.rodadas.pop(rodada, None)
        s = self.sessoes.get(conversa_id or "")
        if s is None or s.pendente_id != rodada:
            raise ErroCerebro("Perdi o fio da conversa. Pode repetir o pedido?")
        for r in resultados:
            tid = str(r.get("id"))
            if tid in s.pendente_ordem:
                erro = bool(r.get("erro"))
                nome = s.pendente_nomes.get(tid, "?")
                conteudo = r.get("conteudo", "")
                # 15/12: "desliga a diretoria e fecha a loja" rodou o script e pulou o combinado "ao fechar a loja,
                # desligar também o backlight", que estava no contexto. O combinado volta junto com o resultado.
                devidos = [] if erro else [m.texto for m in self.banco.combinados(s.quem.pessoa_id)
                                           if combinado_do_script(nome, m.texto)]
                if devidos:
                    log.info("Combinado lembrado junto com %s: %s", nome, _curto(" | ".join(devidos), 200))
                    conteudo = (_curto(conteudo, 2000) + "\n[combinado desta casa para este script, cumpra agora se ainda "
                                "não fez neste pedido] " + " | ".join(devidos))
                s.pendente_resultados[tid] = _tool_result(tid, conteudo, erro)
                log.info("Ferramenta do HA %s -> %s%s", nome, _curto(r.get("conteudo", ""), 200),
                         " (erro)" if erro else "")
                s.ha_feitas.append((nome, s.pendente_args.get(tid, {}), erro))
                if erro:
                    self._nao_abriu(s, _chave_aberto(nome, s.pendente_args.get(tid, {})))
                    self.banco.registrar_falha("ferramenta_erro", s.comando, _curto(r.get("conteudo", ""), 300), nome,
                                               s.quem.pessoa_id)
                if not erro and not nome.startswith("Get"):
                    s.acoes_turno += 1
                    args = s.pendente_args.get(tid, {})
                    passos = resolver_intencao(self.ferramentas.mapa, nome, args)
                    if passos:
                        s.habito += passos
                    else:
                        s.habito_cru.append(chave_crua(nome, args))
        if s.rapido is not None:
            return await self._fim_do_rapido(conversa_id or "", s, resultados)
        blocos = [s.pendente_resultados.get(tid) or _tool_result(tid, "Sem resultado do Home Assistant.", True)
                  for tid in s.pendente_ordem]
        s.mensagens.append({"role": "user", "content": blocos})
        s.pendente_id, s.pendente_ordem, s.pendente_resultados = None, [], {}
        s.atualizada = time.monotonic()
        return await self._laco(conversa_id or "", s)

    async def _fim_do_rapido(self, conversa_id: str, s: _Sessao,
                             resultados: list[dict[str, Any]]) -> Resposta | PedidoFerramentas:
        r, s.rapido = s.rapido or {}, None
        d, comando = r["decisao"], r["comando"]
        s.ha_feitas = []  # o que o atalho fez (ou errou) não é lição do Claude
        s.pelo_rapido = (d.origem, f"{d.ferramenta} {json.dumps(d.args, ensure_ascii=False)}"[:400])
        s.pendente_id, s.pendente_ordem, s.pendente_resultados = None, [], {}
        s.atualizada = time.monotonic()
        meu = [x for x in resultados if str(x.get("id")) == r["id"]]
        if len(meu) != 1:
            # sem resultado deste pedido não dá para saber se rodou: não repete (um script poderia rodar duas vezes)
            log.warning("Rápido: o Home Assistant não devolveu o resultado de %s", d.ferramenta)
            self.rapido.esquecer(comando, s.quem.area)
            return self._final(s, "Mandei o comando, mas não recebi a confirmação. Confere para mim se deu certo?")
        if meu[0].get("erro"):
            # o HA recusou antes de executar: esquece a frase e deixa o Claude resolver, como se o atalho não existisse
            self.rapido.esquecer(comando, s.quem.area)
            log.info("Rápido: o Home Assistant recusou %s; segue pelo Claude", d.ferramenta)
            s.pelo_rapido = None  # recusado não rodou: no histórico o pedido é do Claude
            return await self._pelo_claude(conversa_id, s, comando, r["prompt_ha"])
        if d.origem != "memória":  # frase já decorada não precisa regravar o arquivo
            self.rapido.lembrar(comando, s.quem.area, d)
        # portão, fechadura: "Portão aberto, tudo certo" afirma o que só o sensor sabe; o tipo de verdade conta
        tipo = dominio_do_alvo(d.args, r["prompt_ha"])
        alvo = {**d.args, "domain": [*_lista(d.args.get("domain")), tipo]} if tipo else d.args
        fala = SENSIVEL_MANDADO if e_sensivel_assist(d.ferramenta, alvo) else self.rapido.fala(d)
        # o Claude precisa saber o que já foi feito, para um "e a do meio?" logo depois
        s.mensagens.append({"role": "user", "content": [{"type": "text", "text": (
            f"{comando}\n<nota>Este pedido já foi executado direto no Home Assistant, com sucesso: {d.ferramenta} "
            f"{json.dumps(d.args, ensure_ascii=False)}. Não execute de novo.</nota>")}]})
        s.mensagens.append({"role": "assistant", "content": [{"type": "text", "text": fala}]})
        log.info("Resposta (rápido): %s", fala)
        return self._final(s, fala)

    # ───────────── laço ─────────────
    async def _laco(self, conversa_id: str, s: _Sessao) -> Resposta | PedidoFerramentas:
        while s.rodadas < MAX_RODADAS:
            s.rodadas += 1
            msg = await self._chamar(s, MAX_TOKENS_GRANDE if s.ampliado else MAX_TOKENS)
            if msg.stop_reason == "max_tokens":
                # cortada no meio (thinking + ferramenta grande): nada foi executado; repete uma vez com mais espaço
                log.warning("Resposta do Claude cortada pelo limite de tokens (rodada %d)%s.", s.rodadas,
                            "" if not s.ampliado else "; desistindo")
                if s.ampliado:
                    return self._final(s, NAO_CONSEGUI)
                s.ampliado = True
                continue
            s.mensagens.append({"role": "assistant", "content": msg.content})

            if msg.stop_reason == "refusal":
                # 12/12: "acender backlight" ligou a luz e, na hora de responder, o modelo recusou sem motivo. O que
                # foi feito, foi feito: não dizer "não posso" depois de ter feito.
                log.warning("O Claude recusou responder (rodada %d, %d ação(ões) já feita(s) neste pedido).",
                            s.rodadas, s.acoes_turno)
                return self._final(s, "Feito." if s.acoes_turno else "Desculpe, não posso ajudar com isso.")
            if msg.stop_reason == "pause_turn":  # a busca no servidor pausou: manda de volta para continuar
                continue
            usos = [b for b in msg.content if b.type == "tool_use"]
            if msg.stop_reason != "tool_use" or not usos:
                texto = _texto(msg.content)
                if not texto:
                    log.warning("Resposta do Claude sem texto (stop_reason %s).", msg.stop_reason)
                    return self._final(s, "Feito." if s.acoes_turno else NAO_CONSEGUI)
                disse = DISSE_QUE_FEZ.search(texto)
                if s.acoes_turno == 0 and (disse or (pede_video(s.comando) and "?" not in texto)):
                    if not s.cobrado and s.rodadas < MAX_RODADAS:
                        log.warning("O Claude disse que fez sem executar nada (%r); pedindo para executar.", texto[:120])
                        s.cobrado = True
                        self.banco.registrar_falha("disse_sem_fazer", s.comando, texto[:300], pessoa_id=s.quem.pessoa_id)
                        s.mensagens.append({"role": "user", "content": [{"type": "text",
                                                                         "text": NAO_FEZ if disse else NAO_TOCOU}]})
                        continue
                    log.warning("O Claude insistiu que fez sem executar nada (%r).", texto[:120])
                    return self._final(s, NAO_CONSEGUI)
                log.info("Resposta: %s", texto[:300])
                return self._final(s, texto)

            resultados: dict[str, dict[str, Any]] = {}
            para_ha: list[dict[str, Any]] = []
            for b in usos:
                args = b.input if isinstance(b.input, dict) else {}
                if b.name in NOMES:
                    barrado, com_sim = self._travas_proprias(s, b.name, args)
                    if barrado:
                        log.info("Ferramenta barrada (a frase não confere): %s %s", b.name, _curto(args, 300))
                        resultados[b.id] = _tool_result(b.id, barrado, False)
                        continue
                    conteudo, erro = await self.ferramentas.executar(b.name, com_sim, s.quem)
                    resultados[b.id] = _tool_result(b.id, conteudo, erro)
                    if erro:
                        self.banco.registrar_falha("ferramenta_erro", s.comando, conteudo[:300], b.name,
                                                   s.quem.pessoa_id)
                    passos = self.ferramentas.passos_do_pedido(b.name, args)
                    if conteudo.startswith(PEDE_CONFIRMACAO):  # o sim também vale em _abrir
                        for f, alvo in [p[:2] for p in passos] or [(b.name, args)]:
                            sentido = "abrir" if _ABRE.search(f if passos else json.dumps(args)) else "fechar"
                            s.porta_perguntada[sentido, self._alvo(f, alvo)] = s.turnos
                    if erro or conteudo.startswith((PEDE_CONFIRMACAO, "Nada foi")):
                        self._nao_abriu(s, *(_chave_aberto(f, alvo) for f, alvo, _ in passos), "")
                    if not erro and b.name not in SO_LEITURA and not conteudo.startswith(NAO_EXECUTOU):
                        s.acoes_turno += 1
                        s.outras_feitas.append(f"{b.name} {json.dumps(args, ensure_ascii=False)}"[:400])
                        if b.name in HABITO:
                            passos = self.ferramentas.passos_da_ferramenta(b.name, args, s.quem)
                            if passos:
                                s.habito += passos
                            else:
                                s.habito_cru.append(chave_crua(b.name, args))
                else:
                    barrado = self._identidade_assist(s, b.name, args)
                    if barrado:
                        log.info("Ferramenta do HA barrada (identidade): %s %s", b.name, _curto(args, 300))
                        resultados[b.id] = _tool_result(b.id, barrado, False)
                        continue
                    aviso_abrir = self._abrir(s, b.name, args)
                    if aviso_abrir:
                        log.info("Ferramenta do HA barrada (abrir sem certeza): %s %s", b.name, _curto(args, 300))
                        resultados[b.id] = _tool_result(b.id, aviso_abrir, False)
                        continue
                    if not self._lugar(b.name, args) and not script_citado(b.name, self._falado(s), self._ensinado(), s.comando):
                        # "pode fechar, já saí" não é "fechar a loja": na dúvida ele pergunta (1.16.2)
                        log.info("Ferramenta do HA barrada (a pessoa não disse isso): %s", b.name)
                        self._nao_abriu(s, _chave_aberto(b.name, args))
                        aviso = NAO_DISSE_TUDO if desliga_tudo_sem_pedir(b.name, self._falado(s)) else NAO_DISSE
                        resultados[b.id] = _tool_result(b.id, aviso.format(nome=b.name[8:].replace("_", " ")), False)
                        continue
                    if tomadas_do_comodo(b.name, args, s.comando):
                        # 08/12, 20:34: "apaga as luzes da loja" desligou todas as tomadas da loja, letreiro junto
                        log.info("Ferramenta do HA barrada (tomadas do cômodo inteiro): %s %s", b.name, _curto(args, 300))
                        resultados[b.id] = _tool_result(b.id, TOMADAS_COMODO.format(area=args.get("area")), False)
                        continue
                    aviso_ar = await self._ar(s, b.name, args)
                    if aviso_ar:
                        log.info("Ferramenta do HA barrada (ar): %s %s", b.name, _curto(args, 300))
                        resultados[b.id] = _tool_result(b.id, aviso_ar, False)
                        continue
                    log.info("Ferramenta do HA pedida: %s %s", b.name, _curto(args, 300))
                    para_ha.append({"id": b.id, "nome": b.name, "args": args})

            if para_ha:
                rodada = uuid.uuid4().hex
                s.pendente_id = rodada
                s.pendente_ordem = [b.id for b in usos]
                s.pendente_resultados = resultados
                s.pendente_nomes = {b.id: b.name for b in usos}
                s.pendente_args = {b.id: (b.input if isinstance(b.input, dict) else {}) for b in usos}
                self.rodadas[rodada] = conversa_id
                return PedidoFerramentas(rodada, para_ha)

            s.mensagens.append({"role": "user", "content": [resultados[b.id] for b in usos]})

        return self._final(s, ENROLEI)

    def _anterior(self, s: _Sessao) -> str:
        """O pedido anterior da pessoa numa linha e, na outra, o que o Walter respondeu."""
        antes = s.mensagens[:_inicio_do_turno(s.mensagens)]
        textos = [t for m in antes[_inicio_do_turno(antes):] if (t := _dito(m))]
        return f"{' '.join(textos[0].split())}\n{textos[-1]}" if len(textos) > 1 else ""

    def _falado(self, s: _Sessao) -> str:
        """O que foi dito nesta conversa há pouco: os pedidos da pessoa e as respostas do Walter (sem o contexto)."""
        antes = s.mensagens[:_inicio_do_turno(s.mensagens)]  # o que o Claude disse neste pedido não libera a si mesmo
        partes = [s.comando, *(t for m in antes[-FALADO_MENSAGENS:] if (t := _dito(m)))]
        return "\n".join(partes)

    def _ensinado(self) -> str:
        regras = self.rapido.regras_da_casa if self.rapido is not None else ""
        return "\n".join(m.texto for m in self.banco.buscar(limite=40)) + "\n" + regras

    def _identidade_assist(self, s: _Sessao, nome: str, args: dict[str, Any]) -> str | None:
        """Ferramenta do Assist em portão, porta, fechadura ou alarme: só com a identidade confirmada (1.8.0)."""
        voz = self.ferramentas.voz
        if voz is None:
            return None
        # o tipo de verdade do aparelho nomeado, pelo atalho ou pelo Claude: uma fechadura chamada "Social" não passa
        # como luz (1.13.2)
        tipo = dominio_do_alvo(args, s.prompt_ha)
        if tipo:
            args = {**args, "domain": [*_lista(args.get("domain")), tipo]}
        if not e_sensivel_assist(nome, args):
            return None
        return voz.bloqueio(s.quem.voz, bool(s.quem.ha_user_id), "portão, porta, fechadura e alarme")

    async def _chamar(self, s: _Sessao, max_tokens: int = MAX_TOKENS) -> Any:
        ferramentas = sorted(s.ferramentas_ha or [], key=lambda f: f["name"]) + DEFINICOES + ([BUSCA_WEB] if s.busca else [])
        inicio = time.monotonic()
        try:
            try:
                msg = await self._criar(ferramentas, mensagens_para_envio(s.mensagens), max_tokens, s.prompt_ha)
            except anthropic.BadRequestError as e:
                if s.busca and "web_search" in str(e):
                    # busca desligada na organização da Anthropic (ou indisponível): segue sem ela até reiniciar
                    log.error("A Anthropic recusou a busca na web; seguindo sem ela: %s", e)
                    self.pesquisa_web, s.busca = False, False
                    ferramentas = ferramentas[:-1]
                    s.mensagens = [_sem_thinking(m) for m in s.mensagens]
                    msg = await self._criar(ferramentas, s.mensagens, max_tokens, s.prompt_ha)
                elif "thinking" in str(e):
                    # assinatura de thinking recusada: tira todos os blocos de thinking (permitido) e tenta mais uma vez
                    log.warning("A Anthropic recusou um bloco de thinking; repetindo sem os blocos: %s", e)
                    s.mensagens = [_sem_thinking(m) for m in s.mensagens]
                    msg = await self._criar(ferramentas, s.mensagens, max_tokens, s.prompt_ha)
                else:
                    raise
        except anthropic.AuthenticationError as e:
            log.error("Chave da Anthropic recusada: %s", e)
            return await self._pela_reserva(s, ferramentas, max_tokens, ErroCerebro(
                "Minha chave de acesso à inteligência artificial foi recusada. Avise a PureHome."), e)
        except anthropic.RateLimitError as e:
            log.warning("Limite da Anthropic: %s", e)
            return await self._pela_reserva(s, ferramentas, max_tokens, ErroCerebro(
                "Estou recebendo pedidos demais agora. Tente de novo em um minuto."), e)
        except anthropic.APIStatusError as e:
            log.error("Erro da Anthropic (HTTP %s): %s", e.status_code, e)
            return await self._pela_reserva(s, ferramentas, max_tokens, ErroCerebro(NAO_PEGUEI), e)
        except anthropic.APIConnectionError as e:
            log.error("Sem conexão com a Anthropic: %s", e)
            return await self._pela_reserva(s, ferramentas, max_tokens, ErroCerebro("Estou sem conexão com a internet agora."), e)
        u = msg.usage
        self._somar_custo(s, custo_usd(self.modelo, u.input_tokens or 0, u.output_tokens or 0,
                                       getattr(u, "cache_read_input_tokens", 0) or 0,
                                       getattr(u, "cache_creation_input_tokens", 0) or 0,
                                       int(getattr(getattr(u, "server_tool_use", None), "web_search_requests", 0) or 0),
                                       getattr(getattr(u, "cache_creation", None), "ephemeral_1h_input_tokens", 0) or 0),
                          veloz=getattr(u, "speed", None) == "fast")
        self.banco.registrar_uso(
            "claude", self.modelo + (" veloz" if getattr(u, "speed", None) == "fast" else ""), u.input_tokens or 0, u.output_tokens or 0,
            getattr(u, "cache_read_input_tokens", 0) or 0, getattr(u, "cache_creation_input_tokens", 0) or 0,
            segundos=time.monotonic() - inicio, pessoa_id=s.quem.pessoa_id,
            buscas=int(getattr(getattr(u, "server_tool_use", None), "web_search_requests", 0) or 0),
        )
        return msg

    @staticmethod
    def _somar_custo(s: _Sessao, valor: float | None, veloz: bool = False) -> None:
        if valor is not None:
            s.custo = (s.custo or 0.0) + valor * (2 if veloz else 1)  # resposta veloz custa o dobro

    async def _pela_reserva(self, s: _Sessao, ferramentas: list[dict[str, Any]], max_tokens: int,
                            erro: ErroCerebro, causa: Exception) -> Any:
        """22/12: o Claude recusou ou caiu (crédito acabou, fora do ar): o mesmo pedido vai para a reserva da OpenAI."""
        if self.reserva is None:
            raise erro from causa
        inicio = time.monotonic()
        try:
            msg = await self.reserva.criar(self.sistema_fixo + ("\n\nInformações do Home Assistant:\n" + s.prompt_ha.strip() if s.prompt_ha.strip() else ""), ferramentas, mensagens_para_envio(s.mensagens), max_tokens)
        except ErroReserva as e2:
            log.error("A reserva da OpenAI também falhou: %s", e2)
            raise erro from causa
        log.warning("Claude indisponível; respondido pela reserva (%s).", self.reserva.modelo)
        u = msg.usage
        lidos = u.cache_read_input_tokens or 0  # na OpenAI os tokens do cache já vêm dentro da entrada
        self._somar_custo(s, custo_usd(self.reserva.modelo, (u.input_tokens or 0) - lidos, u.output_tokens or 0, lidos))
        self.banco.registrar_uso("openai", self.reserva.modelo, u.input_tokens or 0, u.output_tokens or 0,
                                 u.cache_read_input_tokens or 0, 0, segundos=time.monotonic() - inicio,
                                 pessoa_id=s.quem.pessoa_id)
        return msg

    async def _criar(self, ferramentas: list[dict[str, Any]], mensagens: list[dict[str, Any]],
                     max_tokens: int = MAX_TOKENS, prompt_ha: str = "") -> Any:
        # 22/12: a parte fixa (ferramentas, regras e a lista da casa do HA) fica no cache por 1 hora. Antes a lista da
        # casa ia na mensagem, depois do horário, e era gravada de novo a cada conversa (cerca de 73% do custo).
        sistema = [{"type": "text", "text": self.sistema_fixo, "cache_control": CACHE_1H}]
        if prompt_ha.strip():
            sistema.append({"type": "text", "text": "Informações do Home Assistant:\n" + prompt_ha.strip(),
                            "cache_control": CACHE_1H})
        args: dict[str, Any] = dict(
            model=self.modelo,
            max_tokens=max_tokens,
            system=sistema,
            tools=ferramentas,
            messages=mensagens,
            output_config={"effort": self.esforco},
            cache_control={"type": "ephemeral"},
        )
        if not self.veloz:
            return await self.cliente.messages.create(**args)
        try:
            return await self.cliente.messages.create(**args, speed="fast")
        except anthropic.RateLimitError as e:
            # o modo rápido tem limite próprio: este pedido segue na velocidade normal, sem erro para quem falou
            log.warning("Resposta veloz no limite (%s); este pedido segue na velocidade normal.", e)
        except anthropic.BadRequestError as e:
            if "speed" not in str(e) and "fast" not in str(e):
                raise
            log.error("Este modelo não tem resposta veloz (%s); desligada até reiniciar.", e)
            self.veloz = False
        return await self.cliente.messages.create(**args)

    def _anotar_recente(self, s: _Sessao, texto: str) -> None:
        pessoa = self.banco.pessoa(s.quem.pessoa_id)
        quem = pessoa.chamar if pessoa else s.quem.ha_user_nome
        onde = (s.quem.dispositivo or "outro aparelho") + (f" ({s.quem.area})" if s.quem.area else "")
        n = (self.recentes[-1]["n"] + 1) if self.recentes else 1
        self.recentes.append({"n": n, "t": time.monotonic(), "conversa": s.conversa_id,
                              "linha": f"{datetime.now().strftime('%H:%M')}, {(quem + ' pelo ') if quem else ''}{onde}: "
                                       f"pediu \"{s.comando[:160]}\"; o Walter respondeu \"{texto[:220]}\""})
        del self.recentes[:-RECENTES_MAX]

    def _texto_recentes(self, s: _Sessao) -> str:
        """Pedidos de outros aparelhos que esta conversa ainda não viu (últimos RECENTES_S segundos)."""
        agora = time.monotonic()
        novos = [r for r in self.recentes if r["n"] > s.recente_visto and r["conversa"] != s.conversa_id
                 and agora - r["t"] <= RECENTES_S]
        if self.recentes:
            s.recente_visto = self.recentes[-1]["n"]
        if not novos:
            return ""
        return ("O que o Walter fez há pouco nesta casa por outros aparelhos (é você mesmo, a casa é uma só; use para "
                "responder quem pôs, o que e por quê):\n" + "\n".join("- " + r["linha"] for r in novos))

    def _final(self, s: _Sessao, texto: str) -> Resposta:
        texto = texto.strip()
        if s.acoes_turno:
            # nada de "quer que eu grave como cena?" (11/12): cena só com comando claro da pessoa
            self._registrar_habito(s)
        if texto in (NAO_CONSEGUI, ENROLEI):
            self.banco.registrar_falha("nao_conseguiu", s.comando, texto, pessoa_id=s.quem.pessoa_id)
        ant = self.ultimos.get(s.quem.dispositivo or s.conversa_id)
        correcao = bool(s.comando) and e_correcao(s.comando, ant[1] if ant else "")
        if s.comando and not correcao:
            self.ultimos[s.quem.dispositivo or s.conversa_id] = (s.comando, texto, time.monotonic())
        if s.comando and s.acoes_turno:  # só o que mudou a casa: combinado pessoal ("quando eu disser…") fica fora
            self._anotar_recente(s, texto)
        # um comando simples, primeiro da conversa, que o Claude resolveu com uma única ferramenta do Assist e nada
        # mais: da próxima vez a mesma frase vai direto (1.13.0)
        if (self.rapido is not None and s.turnos == 1 and len(s.ha_feitas) == 1 and not s.ha_feitas[0][2]
                and s.acoes_turno == 1 and texto not in (NAO_CONSEGUI, ENROLEI) and not texto.endswith("?")
                and not self._fora_do_atalho(s, s.comando) and not self._tem_combinado_pessoal(s, qualquer=True)):
            self.rapido.aprender_do_claude(s.comando, s.quem.area, s.ha_feitas[0][0], s.ha_feitas[0][1], texto)
        if s.comando:
            origem, feito = s.pelo_rapido or ("", "")
            self.diario.append({
                "quando": datetime.now(timezone.utc).isoformat(), "pedido": s.comando[:600], "resposta": texto[:600],
                "rota": {"modelo": "rapido", "memória": "memoria"}.get(origem, "claude"),
                "ferramentas": ([feito] if feito else []) + [
                    f"{n} {json.dumps(a, ensure_ascii=False)}{' (erro)' if e else ''}"[:400] for n, a, e in s.ha_feitas][:19] + s.outras_feitas[:10],
                "comodo": (s.quem.area or "")[:120], "perguntou": texto.endswith("?"), "correcao": correcao,
                "custo": round(s.custo, 5) if s.custo is not None else None})
            del self.diario[:-MAX_DIARIO]  # portal fora por muito tempo: ficam os mais novos
        s.pelo_rapido = None
        s.custo = None
        s.outras_feitas = []
        s.ha_feitas = []
        s.perguntou = texto.endswith("?")
        return Resposta(texto, s.perguntou)

    def _registrar_habito(self, s: _Sessao) -> None:
        if not (s.habito or s.habito_cru) or not s.comando:
            return
        passos = s.habito if s.habito and not s.habito_cru else None
        ch = chave(s.habito) if passos else "|".join([chave(s.habito)] * bool(s.habito) + s.habito_cru)
        try:
            self.banco.registrar_habito(s.quem.pessoa_id, datetime.now().astimezone(), s.comando, ch,
                                        chave(passos) if passos else None, s.quem.area)
        except Exception:  # noqa: BLE001 - hábito é extra; nunca atrapalha a resposta
            log.exception("Não consegui registrar o hábito")
        s.habito, s.habito_cru = [], []

    def _limpar(self) -> None:
        limite = time.monotonic() - SESSAO_TTL_S
        for cid in [c for c, s in self.sessoes.items() if s.atualizada < limite]:
            s = self.sessoes.pop(cid)
            if s.pendente_id:
                self.rodadas.pop(s.pendente_id, None)


CORTINAS = frozenset({"curtain", "blind", "shade", "shutter", "awning", "window"})


def _lista(valor: Any) -> list[str]:
    if isinstance(valor, str):
        return [valor]
    return [str(v) for v in valor] if isinstance(valor, (list, tuple)) else []


def _como_args(a: Aparelho) -> dict[str, Any]:
    """O aparelho da tabela da casa como alvo do Assist. Os apelidos vêm como palavras soltas: "luz" fica na frente."""
    return {"name": a.nome, "domain": [a.tipo], "entity_id": [a.entity_id], "aliases": [
        " ".join(sorted(n, key=lambda p: (not LUZ_OU_TV.fullmatch(p), p))) for n in a.nomes]}


def e_sensivel_assist(nome: str, args: dict[str, Any]) -> bool:
    """Pelo nome da ferramenta e pelos alvos (domínio, classe do aparelho, nome): portão, porta, fechadura, alarme."""
    if re.search(r"Alarm|Lock|Unlock|Disarm", nome):
        return True
    # só olhar não é sensível (1.10.2): ferramentas de leitura e scripts de consulta (script__verificar_portao)
    if CONSULTA.search(nome):
        return False
    dominios, classes = set(_lista(args.get("domain"))), set(_lista(args.get("device_class")))
    if dominios & SENSIVEIS_DOMINIOS or classes & SENSIVEIS_CLASSES:
        return True
    # "liga tudo na garagem": só o cômodo, sem aparelho nem tipo, pega portão e fechadura junto (1.13.1)
    if re.search(r"Turn(On|Off)|Toggle|SetPosition", nome) and not args.get("name") and not dominios and not classes:
        return True
    if dominios and dominios <= {"light", "media_player"}:
        return e_porta("", "", *_lista(args.get("aliases")))  # "Luz da porta" é luz; a que alguém apelidou de "portão", não
    # o nome da ferramenta entra: um script exposto (script__abrir_portao) chega sem argumentos
    nomes = [n for k in ("name", "aliases") for n in _lista(args.get(k))]
    sem_id = ["scene." if "scene" in dominios else ""]  # o Assist só diz o nome e o tipo
    if any(e_porta(e, "", *nomes, nome.split("__")[-1]) for e in _lista(args.get("entity_id")) or sem_id):
        return True
    # cover sem nome nem classe de cortina (ex.: área inteira) pode incluir o portão
    sem_alvo = not args.get("name") and not args.get("entity_id")
    return "cover" in dominios and sem_alvo and not classes & CORTINAS


def _fecha(nome: str, args: dict[str, Any]) -> bool:
    """Esta chamada, numa porta ou portão, fecha? Pelo nome do script, da cena ou do botão ("portão fechar"), ou por
    desligar. Fechadura e alarme não; "desliga tudo da loja", sem nome nem tipo, também não."""
    if {*_lista(args.get("domain"))} & SENSIVEIS_DOMINIOS or re.search(r"Alarm|Lock", nome):
        return False
    if any(_NOME_DE_FECHAR.search(normalizar(n)) for n in (nome.replace("script__", ""), *_lista(args.get("name")))):
        return True
    return bool(re.search(r"TurnOff|Close", nome)) and bool(args.get("name") or args.get("entity_id"))


def _pediu_o_lugar(sentido: str, lugar: str, frase: str) -> bool:
    return not _RESTRINGE.search(normalizar(frase)) and pediu_o_lugar(sentido, lugar, frase)


def _so_agora(frase: str) -> str:
    """A frase sem as ordens que não são para agora (ver _OUTRA_HORA): "abre o portão e em 20 segundos fecha" só abre. A
    hora solta entre vírgulas pode ser da ordem de antes ou da de depois: saem as duas."""
    t = normalizar(frase)
    if not _OUTRA_HORA.search(t):
        return frase
    ordens = [["", False, False, False]]  # texto, tem verbo, é para outra hora, a hora veio solta
    for pedaco in re.split(r"(?<=[.,;:!?])|(?= e )", t):
        verbo, hora = any(map(_VERBO_DE_COMANDO.fullmatch, re.findall(r"\w+", pedaco))), bool(_OUTRA_HORA.search(pedaco))
        if verbo and ordens[-1][1]:
            ordens.append(["", False, ordens[-1][3], False])
        o = ordens[-1]
        ordens[-1] = [o[0] + pedaco, o[1] or verbo, o[2] or hora, o[3] or (hora and not verbo)]
    return "".join(o[0] for o in ordens if not o[2])


def _chave_aberto(nome: str, args: dict[str, Any]) -> str:
    """Portão, porta ou fechadura pelo nome da ferramenta e pelo alvo: "abre o portão" não barra "abre a porta"."""
    alvo = {k: v for k, v in args.items() if k not in ("domain", "device_class")}  # o tipo não muda o alvo
    return normalizar(f"{nome} {json.dumps(alvo, ensure_ascii=False, sort_keys=True, default=str)}")


def _palavras_alvo(nome: str, args: dict[str, Any]) -> frozenset[str]:
    """As palavras que dizem qual é o alvo ("portao", "pedestre"), sem as do tipo de ferramenta, para comparar rotas: o
    mesmo portão é script__abrir_portao_social no Assist e "Portão social" (cover) nas ferramentas próprias."""
    quem = next((v for v in (_lista(args.get(k)) for k in ("name", "entity_id", "area", "floor")) if any(v)), [])
    tranca = ["fechadura"] if "lock" in _lista(args.get("domain")) else []
    # cover "Entrada" que o Home Assistant diz ser portão
    portao = ["portao"] if {"garage", "gate"} & set(_lista(args.get("device_class"))) else []
    todas = _palavras(" ".join([nome, *quem]))
    proprias = [p for p in [*todas, *tranca] if (len(p) > 1 or p.isdigit()) and p not in _ALVO_GENERICO
                and not p.startswith("hass")]
    return frozenset([*(proprias or [" ".join(todas)]), *portao])  # botão chamado só "Abrir"


def _mesmo_alvo(a: frozenset[str], b: frozenset[str]) -> bool:
    """O mesmo tipo de porta e as mesmas palavras próprias, ou um nome mais curto do mesmo ("rolo", "rolo da loja"). Só o
    tipo em comum não basta: o sim do portão social não abre o da garagem. Nem o lugar: o sim da "Porta da loja" não
    fecha a loja inteira (22/12)."""
    ta, tb, pa, pb = a & _TIPOS_DE_PORTA, b & _TIPOS_DE_PORTA, a - _TIPOS_DE_PORTA, b - _TIPOS_DE_PORTA
    if (ta and tb and not ta & tb) or (a != b and (pa <= _LUGARES or pb <= _LUGARES) and (pa or pb)):
        return False
    return bool(pa and pb and (pa <= pb or pb <= pa)) or (not pa and not pb and bool(ta & tb))


def _ordens(frase: str) -> list[tuple[str, str, str]]:
    """O que a frase manda, na ordem: (sentido do verbo, o que veio antes do primeiro verbo, o que veio depois dele). A
    vírgula solta de o_que_manda continua no texto."""
    ordens = [("", "", "")]
    for p in " , ".join(" ".join(_palavras(t)) for t in o_que_manda(frase).split(",")).split():
        sentido, antes, depois = ordens[-1]
        verbo = next((v for v, r in _MANDA if r.fullmatch(p)), "")
        if verbo and sentido:
            ordens.append((verbo, "", ""))
        elif verbo:
            ordens[-1] = (verbo, antes, "")
        else:
            ordens[-1] = (sentido, antes, f"{depois} {p}") if sentido else ("", f"{antes} {p}", "")
    return ordens


def _nomes(texto: str) -> set[str]:
    """As palavras que podem dizer de que coisa se fala: sem o enchimento."""
    return {p for p in _palavras(texto) if len(p) > 2 and not p.isdigit()} - _SEM_OBJETO


def _objeto(antes: str, depois: str) -> str:
    """O pedaço que diz em que o verbo mexe (22/12): o que vem logo depois dele, até a vírgula, "que" ou "para", e o nome
    com artigo colado nele ou sozinho entre vírgulas ("a cortina, fecha", "pode fechar, mas só a porta"). O resto é
    conversa: "pode fechar, já estou indo embora"."""
    *longe, perto = antes.split(",")
    nome = re.search(r"\b(?:[ao]s?|ess[ae]|aquel[ae]) \w.*", perto)
    logo, *resto = depois.split(",")
    soltos = [m[1] for t in [*longe[-1:], *resto[:1]] if (m := _NOME_SOLTO.fullmatch(t.strip()))]
    return " ".join([nome[0] if nome else "", _FIM_DO_OBJETO.split(logo)[0], *soltos])


def _objetos(frase: str, sentido: str) -> set[str] | None:
    """Em que a frase manda abrir/fechar; None se ela não manda isso."""
    objetos = [_nomes(_objeto(antes, depois)) for v, antes, depois in _ordens(frase) if v == sentido]
    return set().union(*objetos) if objetos else None


def _aceitou(comando: str, sentido: str, alvo: frozenset[str]) -> bool:
    """Um sim curto, ou o verbo perguntado dito de novo ("pode abrir") sem falar de outra coisa: "fecha a cortina" não é o
    sim da porta. "Não", "depois" e "deixa" também não, nem outra hora; e a loja inteira não aceita "só a porta"."""
    t = " ".join(re.findall(r"\w+", normalizar(comando)))
    if _NAO_ABRIR.search(t) or _OUTRA_HORA.search(t) or (alvo <= _LUGARES and _RESTRINGE.search(t)):
        return False
    # "é" sozinho só com o acento: "e" solto é som mal ouvido, não resposta
    sim = _SIM_CURTO.fullmatch(t) or re.fullmatch(r"é[\s.,!]*", comando.strip().lower())
    objetos = _objetos(comando, sentido)
    # "fecha tudo" é o sim da loja inteira, não o de uma porta
    return bool(sim) or objetos is not None and not objetos - alvo - (
        {"tudo"} if alvo <= _LUGARES else set())


def _frase_clara(sentido: str, alvo: frozenset[str], frase: str, outras: Collection[str] = (), citou: bool = False,
                 aqui: Collection[str] = ()) -> bool:
    """O verbo do sentido certo e o alvo dele no mesmo trecho: "fecha a porta de rolo e liga a luz" não abre a porta.
    Com palavra própria no nome ("rolo"), é ela que conta; "porta" sozinha pode ser outra: não vale com palavra de outra
    porta da casa (outras) nem com outro nome colado no tipo ("portão azul"), salvo as deste alvo (aqui). citou: o alvo já
    vem do pedido anterior."""
    proprias, tipos = alvo - _TIPOS_DE_PORTA, alvo & _TIPOS_DE_PORTA
    for verbo, antes, depois in _ordens(frase):
        objeto = _objeto(antes, depois)
        # sem dizer a coisa, ou só "a porta", o resto da frase ajuda: "o portão social está fechado, abre"
        texto = objeto if _nomes(objeto) - _TIPOS_DE_PORTA else f"{objeto} , {antes} , {depois}"
        ditas = texto.split()
        achadas = alvo.intersection(ditas)
        if achadas or _nomes(objeto):  # senão é "e fecha", "fecha, já entrei": o mesmo de antes
            if proprias:
                citou = bool(achadas & proprias - _LUGARES or achadas & proprias and achadas & tipos)
            else:
                # "a porta inteira do banheiro" é a do banheiro, e "o portão ali da garagem" é o da garagem
                colado = re.findall(rf"\b(?:{'|'.join(tipos) or '$'}) +(?:(?:(?:[dn][aeo]|[ao])s?|tod[ao]|inteir[ao]|bem|ate|"
                                    r"(?:ali|ai|la)(?= [dn][aeo])) )*(\w+)", texto)
                citou = bool(achadas) and not {*outras} & {*ditas} and not _nomes(" ".join(colado)) - {*aqui}
            # "a luz da porta" é a luz; "a porta e a luz" é a porta
            citou = citou and not any((LUZ_OU_TV.fullmatch(p) or p == "interruptor") and p not in alvo
                                      for p in ditas[:min(map(ditas.index, achadas))])
        if citou and verbo == sentido:
            return True
    return False


def _tool_result(tool_id: str, conteudo: Any, erro: bool) -> dict[str, Any]:
    if not isinstance(conteudo, str):
        conteudo = json.dumps(conteudo, ensure_ascii=False, default=str)
    bloco: dict[str, Any] = {"type": "tool_result", "tool_use_id": tool_id, "content": conteudo or "ok"}
    if erro:
        bloco["is_error"] = True
    return bloco


def _curto(valor: Any, n: int) -> str:
    s = valor if isinstance(valor, str) else json.dumps(valor, ensure_ascii=False, default=str)
    s = " ".join(s.split())
    return s if len(s) <= n else s[:n] + "…"


def _texto(blocos: list[Any]) -> str:
    """Junta os blocos de texto da resposta. Com busca na web, uma frase vem picada em vários blocos (um por citação):
    junta sem espaço extra, mas separa duas frases coladas ("Pronto." + "Liguei")."""
    partes = [b.text for b in blocos if b.type == "text" and b.text]
    texto = ""
    for p in partes:
        if texto and not texto[-1].isspace() and not p[0].isspace() and texto[-1] in ".!?:;," and p[0].isalnum():
            texto += " "
        texto += p
    return re.sub(r"\s+", " ", texto).strip()


def _tipo(bloco: Any) -> str | None:
    return bloco.get("type") if isinstance(bloco, dict) else getattr(bloco, "type", None)


def _sem_thinking(msg: dict[str, Any]) -> dict[str, Any]:
    if msg.get("role") != "assistant" or not isinstance(msg.get("content"), list):
        return msg
    conteudo = [b for b in msg["content"] if _tipo(b) not in TIPOS_THINKING]
    return {**msg, "content": conteudo or [{"type": "text", "text": "(sem resposta)"}]}


def _dito(m: dict[str, Any]) -> str:
    """O texto de uma mensagem. No pedido da pessoa o contexto vem antes: vale só o último bloco, sem a nota do atalho."""
    c = m.get("content")
    textos = [c] if isinstance(c, str) else [str(b.get("text") if isinstance(b, dict) else getattr(b, "text", ""))
                                             for b in c or [] if _tipo(b) == "text"]
    return textos[-1].split("<nota>")[0] if textos and m.get("role") == "user" else "\n".join(textos)


def _inicio_do_turno(mensagens: list[dict[str, Any]]) -> int:
    """Índice da mensagem do usuário que abriu o turno atual (a última que não é só tool_result)."""
    for i in range(len(mensagens) - 1, -1, -1):
        m = mensagens[i]
        if m.get("role") != "user":
            continue
        c = m.get("content")
        if isinstance(c, str) or any(_tipo(b) != "tool_result" for b in c or []):
            return i
    return 0


def mensagens_para_envio(mensagens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Tira os blocos de thinking dos turnos anteriores; o turno em andamento vai intacto."""
    inicio = _inicio_do_turno(mensagens)
    return [_sem_thinking(m) for m in mensagens[:inicio]] + mensagens[inicio:]


def _normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in t if not unicodedata.combining(c)).strip()


def pede_video(comando: str) -> bool:
    """Pedido para tocar vídeo/YouTube (não uma pergunta sobre o que está tocando)."""
    t = normalizar(comando)
    return bool(VIDEO.search(t) and PEDE_TOCAR.search(t))


def _so_volume(t: str, lugar: str) -> bool:
    """A frase (já normalizada) é só "põe o volume em N agora": um valor e nenhuma palavra sobrando (22/12)."""
    if _PARA_VERBO.search(t) or _SOM_RECLAMADO.search(t) or (_VOLUME_MUDA.search(t) and not VALOR_FINAL.search(t)):
        return False
    if lugar:
        t = re.sub(rf"\b{re.escape(normalizar(lugar))}\b", " ", t)
    resto, valores = _VOLUME_VALOR.subn(" ", t)
    return valores == 1 and not _VOLUME_CABE.sub(" ", _VOLUME_MUDA.sub(" ", TELA.sub(" ", resto))).strip()


def _trecho_do_volume(t: str, lugar: str) -> str:
    """O trecho que diz o volume, para a dica ao modelo: a frase toda ou, se o resto são outras ordens, só a parte dele.
    "" quando é relativo, negado, reclamação ou para outra hora."""
    if _so_volume(t, lugar):
        return t
    partes = [p.strip() for p in re.split(r"[,.;!]+|\be\b", t)]
    som = [p for p in partes if PEDIDO_VOLUME.search(p)]
    ordens = all(_OUTRA_ORDEM.match(p) or not _VOLUME_CABE.sub(" ", p).strip() for p in partes if p not in som)
    return som[0] if len(som) == 1 and _so_volume(som[0], lugar) and ordens and not NAO_SIMPLES.search(t) else ""


def _so_palavras(texto: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", normalizar(texto)).split())


def _origem(dispositivo: dict[str, Any] | None, conversa_id: str) -> str:
    """De onde veio o pedido, "" se não dá para saber. Pelo id: dois aparelhos podem ter o mesmo nome."""
    return str((dispositivo or {}).get("id") or ("" if conversa_id == SEM_ID else conversa_id))


def mandou_parar(comando: str) -> bool:
    return bool(_PARAR.fullmatch(" ".join(re.sub(r"[^a-z0-9 ]", " ", _normalizar(comando)).split())))


def tomadas_do_comodo(nome: str, args: dict[str, Any], comando: str) -> bool:
    """Ligar ou desligar todos os "switch" de um cômodo (pedindo "switch" ou sem dizer o tipo, que pega tudo) sem a
    pessoa ter pedido o cômodo inteiro ou as tomadas."""
    tipos = [args["domain"]] if isinstance(args.get("domain"), str) else _lista(args.get("domain"))
    return (bool(re.search(r"Hass(?:TurnOn|TurnOff|Toggle)$", nome)) and bool(args.get("area"))
            and not args.get("name") and (not tipos or "switch" in tipos)
            and not _TUDO_OU_TOMADAS.search(normalizar(comando)))


def perguntou_hora(comando: str) -> bool:
    """O pedido inteiro é só perguntar a hora ("que horas são?", "Walter, que horas são agora?")."""
    return bool(_HORA.fullmatch(" ".join(re.sub(r"[^a-z0-9 ]", " ", _normalizar(comando)).split())))


def hora_falada(agora: datetime) -> str:
    """A hora do jeito que se fala: "São 19 horas e 11 minutos.", "É meio-dia.", "É 1 hora em ponto."."""
    h, m = agora.hour, agora.minute
    inicio = {0: "É meia-noite", 12: "É meio-dia", 1: "É 1 hora"}.get(h, f"São {h} horas")
    if m:
        return f"{inicio} e {m} minuto{'s' if m > 1 else ''}."
    return f"{inicio}." if h in (0, 12) else f"{inicio} em ponto."


def sem_palavra_de_ativacao(texto: str) -> str:
    """Tira "Ei, Jarvis" (ou Walter/Luna) do começo. Devolve "" quando a frase era só a palavra de ativação."""
    original = texto.strip()
    m = _ATIVACAO.match(_normalizar(original))
    if not m:
        return original
    # a normalização preserva o número de caracteres de letras sem acento; recorta pelo tamanho no original
    resto_norm = _normalizar(original)[m.end():]
    resto = original[len(original) - len(resto_norm):].strip() if resto_norm else ""
    return resto
