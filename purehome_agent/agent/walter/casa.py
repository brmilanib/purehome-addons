"""Tabela da casa (1.14.0): acha o aparelho de um comando sem modelo nenhum, e pergunta quando há dúvida.

Bruno (08/12): "primeiro tem que mapear todos os dispositivos e os cômodos, em tabelas com otimização de busca... se
ele tem dúvida, faz igual a Alexa: tenho 3 dispositivos com tais nomes, qual você quer?".

A tabela é montada do mapa da casa (nome, apelidos, cômodo, tipo, exposto ao Assist) com um índice por palavra. Um
pedido de ligar/desligar ou "está ligado?" é quebrado em verbo + palavras do alvo; a busca devolve os aparelhos em que
todas as palavras batem. Um só: age na hora. Dois a quatro: o Walter pergunta qual. O resto segue como antes (frases
decoradas, modelo rápido, Claude). Só aparelhos expostos ao Assist entram: o que o dono não expôs o Walter não toca.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any

from .mapa import normalizar

TIPOS = ("light", "switch", "fan", "input_boolean")  # ligar/desligar sem risco; portão e fechadura ficam de fora
MAX_OPCOES = 4
LIGAR = re.compile(r"^(?:lig(?:a|ue|ar)|acend(?:e|a|er))\b")
DESLIGAR = re.compile(r"^(?:deslig(?:a|ue|ar)|apag(?:a|ue|ar))\b")
ESTADO = re.compile(r"\b(?:esta|estao|ta|tao|ficou|ficaram)\s+(?:ligad|aces|desligad|apagad)[oa]s?\b")
# começo de frase que não muda o pedido
ABERTURA = re.compile(r"^(?:(?:ei|oi|ok|o)\s+)?(?:walter\s+)?(?:por favor\s+)?(?:voce\s+)?(?:pode\s+|consegue\s+)?")
VAZIAS = frozenset("""o a os as um uma uns umas de do da dos das no na nos nas em pra para por favor ai la aqui mim me
que e esta estao ta tao ficou ficaram ligado ligada ligados ligadas aceso acesa acesos acesas desligado desligada
desligados desligadas apagado apagada apagados apagadas agora walter""".split())
# palavra de tipo: diz que tipo de coisa é, mas quase nunca faz parte do nome do aparelho
GENERICAS = frozenset({"luz", "lampada", "iluminacao"})
PLURAIS = frozenset({"luzes", "lampadas", "leds", "fitas", "tomadas", "tvs", "televisoes", "ventiladores", "todas",
                     "todos", "tudo"})
DE_LUZ = GENERICAS | {"luzes", "lampadas"}  # o pedido é de luz: só luz (ou LED em tomada) serve de resposta
ORDINAIS = (("primeir", 0), ("segund", 1), ("terceir", 2), ("quart", 3))
TODOS = re.compile(r"\b(?:todos|todas|tudo|ambos|ambas)\b")
CONTADOS = ((re.compile(r"\b(?:os dois|as duas)\b"), 2), (re.compile(r"\b(?:os tres|as tres)\b"), 3),
            (re.compile(r"\b(?:os quatro|as quatro)\b"), 4))


def palavras(texto: str) -> list[str]:
    return [p for p in re.sub(r"[^\w\s]", " ", normalizar(texto)).split() if p not in VAZIAS]


@dataclass
class Aparelho:
    entity_id: str
    nome: str
    comodo: str
    tipo: str
    nomes: list[frozenset[str]] = field(default_factory=list)  # palavras do nome e de cada apelido
    oficial: frozenset[str] = frozenset()                      # palavras do nome no Home Assistant (vence apelido)

    @property
    def de_luz(self) -> bool:
        return self.tipo == "light" or "led" in set().union(*self.nomes)


@dataclass
class Busca:
    acao: str                      # "ligar", "desligar" ou "estado"
    achados: list[Aparelho]
    grupo: bool = False            # "as luzes", "a luz do cômodo": é pedido de conjunto, não de um aparelho
    escolhido: bool = False        # veio da resposta ao "qual você quer?" (pode ser mais de um: "todos")


class Casa:
    """Índice dos aparelhos expostos. `atualizar(mapa)` é barato: só refaz quando o mapa da casa mudou."""

    def __init__(self) -> None:
        self.aparelhos: list[Aparelho] = []
        self.comodos: dict[str, str] = {}             # nome normalizado -> nome
        self.indice: dict[str, set[int]] = {}         # palavra -> posições em self.aparelhos
        self._versao: Any = None
        self.apelidos_portal: dict[str, list[str]] = {}  # entity_id -> nomes cadastrados no portal (1.15.0)

    def atualizar(self, mapa: Any) -> None:
        versao = (getattr(mapa, "atualizado", None), self.apelidos_portal)
        if mapa is None or versao == self._versao:
            return
        self._versao = versao
        self.aparelhos, self.indice = [], {}
        self.comodos = {normalizar(a): a for a in mapa.areas if a}
        for e in mapa.entidades.values():
            if not e.exposta or e.entity_id.split(".")[0] not in TIPOS:
                continue
            nomes = [frozenset(palavras(n)) for n in (e.nome, *e.apelidos, *self.apelidos_portal.get(e.entity_id, []))
                     if palavras(n)]
            if not nomes:
                continue
            self.aparelhos.append(Aparelho(e.entity_id, e.nome, e.area, e.entity_id.split(".")[0], nomes,
                                           frozenset(palavras(e.nome))))
            for p in set().union(*nomes):
                self.indice.setdefault(p, set()).add(len(self.aparelhos) - 1)

    def _com_a_palavra(self, palavra: str) -> set[int]:
        """Aparelhos com essa palavra no nome; tolera erro de transcrição ("escritorio" x "escritorios", "bruno" x "brunu")."""
        if palavra in self.indice:
            return self.indice[palavra]
        if len(palavra) < 5:  # palavra curta parecida é outra palavra ("sala" x "sola")
            return set()
        perto = difflib.get_close_matches(palavra, list(self.indice), n=3, cutoff=0.8)
        return set().union(*(self.indice[p] for p in perto)) if perto else set()

    def buscar(self, comando: str, comodo_do_satelite: str = "") -> Busca | None:
        """O que o pedido quer e em quais aparelhos; None quando não é ligar/desligar/estado de um aparelho."""
        t = ABERTURA.sub("", " ".join(re.sub(r"[^\w\s]", " ", normalizar(comando)).split()))
        if LIGAR.match(t):
            acao, t = "ligar", LIGAR.sub("", t, 1)
        elif DESLIGAR.match(t):
            acao, t = "desligar", DESLIGAR.sub("", t, 1)
        elif ESTADO.search(t):
            acao = "estado"
        else:
            return None
        alvo = palavras(t)
        if not alvo or len(alvo) > 8:
            return None
        grupo = bool(PLURAIS & set(alvo))
        # cômodo dito na frase: filtra por ele e sai das palavras do nome
        comodo = next((c for c in self.comodos if set(c.split()) <= set(alvo)), "")
        if comodo:
            alvo = [p for p in alvo if p not in comodo.split()]
        nome = [p for p in alvo if p not in GENERICAS and p not in PLURAIS]
        generica = len(nome) < len(alvo)
        de_luz = bool(DE_LUZ & set(alvo))
        if not nome:
            # "a luz do quarto": se o cômodo (o falado, senão o do satélite) só tem uma luz, é ela; se tem várias, é o
            # conjunto do cômodo, e quem decide é a cena/script ou o Claude. Outros conjuntos ("os ventiladores",
            # "tudo") não são deste atalho.
            onde = comodo or normalizar(comodo_do_satelite)
            luzes = [a for a in self.aparelhos if de_luz and onde and normalizar(a.comodo) == onde and a.de_luz]
            return Busca(acao, luzes, grupo=grupo or len(luzes) != 1)
        ids: set[int] | None = None
        for p in nome:
            achou = self._com_a_palavra(p)
            ids = achou if ids is None else ids & achou
        achados = [self.aparelhos[i] for i in sorted(ids or ())]
        if comodo:
            achados = [a for a in achados if normalizar(a.comodo) == comodo]
        if de_luz:  # "a luz da bancada": só o que é luz (ou fita/LED em tomada); tomada comum não serve
            achados = [a for a in achados if a.de_luz]
        # o nome inteiro bate: é esse, mesmo que outros contenham as mesmas palavras ("Mesa" x "Mesa Bruno"). O nome do
        # Home Assistant vence apelido; dois aparelhos com o mesmo nome ou apelido viram pergunta, sem desempate
        chave = frozenset(nome)
        exatos = [a for a in achados if a.oficial == chave] or [a for a in achados if chave in a.nomes]
        if exatos:
            achados = exatos
        elif len(achados) > 1 and comodo_do_satelite and not comodo:
            aqui = [a for a in achados if normalizar(a.comodo) == normalizar(comodo_do_satelite)]
            if len(aqui) == 1:  # como a Alexa: na dúvida, o do cômodo de onde a pessoa falou
                achados = aqui
        return Busca(acao, achados, grupo or (generica and len(achados) > 1))

    @staticmethod
    def escolher(resposta: str, opcoes: list[Aparelho]) -> list[Aparelho]:
        """A resposta ao "qual você quer?": pelo nome, pelo cômodo, pela ordem ("o segundo") ou "todos"."""
        t = " ".join(re.sub(r"[^\w\s]", " ", normalizar(resposta)).split())
        if re.search(r"\b(?:nao|nenhum|nenhuma|deixa|esquece|cancela)\b", t):
            return []
        # "todos" vale sempre; "os dois" só quando foram lidas duas opções (com quatro, não se sabe quais dois)
        if TODOS.search(t) or any(r.search(t) and n == len(opcoes) for r, n in CONTADOS):
            return list(opcoes)
        ditas = set(palavras(t))
        if not ditas or any(r.search(t) for r, _ in CONTADOS):
            return []
        # primeiro pelo nome ou pelo cômodo ("a do quarto" é o cômodo, não a quarta opção); tira o que todas as opções
        # têm em comum ("led" em quatro LEDs)
        comuns = frozenset.intersection(*(frozenset().union(*a.nomes) for a in opcoes))
        uteis = (ditas - comuns) or ditas
        batem = [a for a in opcoes if uteis <= (set().union(*a.nomes) | set(palavras(a.comodo)))]
        if batem:
            return batem if len(batem) == 1 else []
        for raiz, i in ORDINAIS:
            if i < len(opcoes) and any(p.startswith(raiz) for p in ditas):
                return [opcoes[i]]
        return [opcoes[-1]] if any(p.startswith("ultim") for p in ditas) else []


def para_o_portal(mapa: Any, maximo: int = 2000) -> list[dict[str, Any]]:
    """Os aparelhos do mapa da casa no formato do portal (/api/agent/casa). Só o que se controla; sem atributos."""
    from .mapa import CONTROLAVEIS
    saida = []
    for e in mapa.entidades.values():
        tipo = e.entity_id.split(".")[0]
        if tipo in CONTROLAVEIS and re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", e.entity_id) and e.nome.strip():
            saida.append({"entity_id": e.entity_id, "nome": e.nome.strip()[:200], "comodo": (e.area or "")[:120] or None,
                          "tipo": tipo, "exposto": bool(e.exposta), "estado": (e.estado or "")[:60] or None,
                          "apelidos": [a.strip()[:80] for a in e.apelidos if a.strip()][:20]})
    return sorted(saida, key=lambda a: a["entity_id"])[:maximo]


def listar(opcoes: list[Aparelho]) -> str:
    """Nomes para falar: "A, B e C"; com o cômodo quando o nome se repete."""
    repetidos = {a.nome for a in opcoes if sum(1 for b in opcoes if b.nome == a.nome) > 1}
    nomes = [f"{a.nome} ({a.comodo})" if a.nome in repetidos and a.comodo else a.nome for a in opcoes]
    return nomes[0] if len(nomes) == 1 else ", ".join(nomes[:-1]) + " e " + nomes[-1]
