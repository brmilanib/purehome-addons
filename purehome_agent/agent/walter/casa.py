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

from .mapa import INTERRUPTOR, normalizar

TIPOS = ("light", "switch", "fan", "input_boolean")  # ligar/desligar sem risco; portão e fechadura ficam de fora
# aparelhos de outros tipos que a tabela não comanda: "liga a tv" não pode cair na tomada "LED TV" (1.15.0)
FORA_DA_TABELA = ("media_player", "cover", "climate", "lock", "alarm_control_panel", "vacuum", "humidifier",
                  "water_heater", "remote")
MAX_OPCOES = 4
LIGAR = re.compile(r"^(?:lig(?:a|ue|ar)|acend(?:e|a|er))\b")
DESLIGAR = re.compile(r"^(?:deslig(?:a|ue|ar)|apag(?:a|ue|ar))\b")
ESTADO = re.compile(r"\b(?:esta|estao|ta|tao|ficou|ficaram)\s+(?:ligad|aces|desligad|apagad)[oa]s?\b")
# começo de frase que não muda o pedido
ABERTURA = re.compile(r"^(?:(?:ei|oi|ok|o)\s+)?(?:walter\s+)?(?:por favor\s+)?(?:voce\s+)?(?:pode\s+|consegue\s+)?")
VAZIAS = frozenset("""o a os as um uma uns umas de do da dos das no na nos nas em pra para por favor ai la aqui mim me
que esta estao ta tao ficou ficaram ligado ligada ligados ligadas aceso acesa acesos acesas desligado desligada
desligados desligadas apagado apagada apagados apagadas agora walter""".split())
# palavra de tipo: diz que tipo de coisa é, mas quase nunca faz parte do nome do aparelho
GENERICAS = frozenset({"luz", "lampada", "iluminacao"})
PLURAIS = frozenset({"luzes", "lampadas", "leds", "fitas", "tomadas", "tvs", "televisoes", "ventiladores", "todas",
                     "todos", "tudo"})
DE_LUZ = GENERICAS | {"luzes", "lampadas"}  # o pedido é de luz: só luz (ou LED em tomada) serve de resposta
ORDINAIS = (({"primeiro", "primeira"}, 0), ({"segundo", "segunda"}, 1), ({"terceiro", "terceira"}, 2),
            ({"quarto", "quarta"}, 3))
SIM = re.compile(r"\b(?:sim|isso|esse|essa|pode|quero|exato|exatamente|claro)\b")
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
    de_luz: bool = False                                       # luz, fita/LED ou interruptor de luz (como luzes_comodo)


@dataclass
class Busca:
    acao: str                      # "ligar", "desligar" ou "estado"
    achados: list[Aparelho]
    grupo: bool = False            # "as luzes", "a luz do cômodo": é pedido de conjunto, não de um aparelho
    escolhido: bool = False        # veio da resposta ao "qual você quer?" (pode ser mais de um: "todos")
    aproximado: bool = False       # achou por palavra parecida, não igual: confirma antes de agir


class Casa:
    """Índice dos aparelhos expostos. `atualizar(mapa)` é barato: só refaz quando o mapa da casa mudou."""

    def __init__(self) -> None:
        self.aparelhos: list[Aparelho] = []
        self.comodos: dict[str, str] = {}             # nome normalizado -> nome
        self.indice: dict[str, set[int]] = {}         # palavra -> posições em self.aparelhos
        self.de_fora: list[frozenset[str]] = []       # nomes (em palavras) dos aparelhos expostos que a tabela não comanda
        self._versao: Any = None
        self.apelidos_portal: dict[str, list[str]] = {}  # entity_id -> nomes cadastrados no portal (1.15.0)

    def atualizar(self, mapa: Any) -> None:
        versao = (getattr(mapa, "atualizado", None), self.apelidos_portal)
        if mapa is None or versao == self._versao:
            return
        self._versao = versao
        self.aparelhos, self.indice, self.de_fora = [], {}, []
        self.comodos = {normalizar(a): a for a in mapa.areas if a}
        for e in mapa.entidades.values():
            tipo = e.entity_id.split(".")[0]
            if e.exposta and tipo in FORA_DA_TABELA:
                self.de_fora += [frozenset(palavras(n)) for n in (e.nome, *e.apelidos) if palavras(n)]
            if not e.exposta or tipo not in TIPOS:
                continue
            nomes = [frozenset(palavras(n)) for n in (e.nome, *e.apelidos, *self.apelidos_portal.get(e.entity_id, []))
                     if palavras(n)]
            if not nomes:
                continue
            de_luz = tipo == "light" or e.led or (
                tipo == "switch" and bool(INTERRUPTOR.search(normalizar(f"{e.nome} {e.entity_id} {e.aparelho}"))))
            self.aparelhos.append(Aparelho(e.entity_id, e.nome, e.area, tipo, nomes, frozenset(palavras(e.nome)), de_luz))
            for p in set().union(*nomes):
                self.indice.setdefault(p, set()).add(len(self.aparelhos) - 1)

    def _com_a_palavra(self, palavra: str) -> tuple[set[int], bool]:
        """Aparelhos com essa palavra no nome e se foi por palavra só parecida ("brunu" x "bruno"). Parecida pode ser
        outra palavra ("sacada" x "escada"): quem achou assim não age sozinho, confirma antes."""
        if palavra in self.indice:
            return self.indice[palavra], False
        if len(palavra) < 5:  # palavra curta parecida é outra palavra ("sala" x "sola")
            return set(), False
        perto = difflib.get_close_matches(palavra, list(self.indice), n=3, cutoff=0.8)
        return (set().union(*(self.indice[p] for p in perto)) if perto else set()), bool(perto)

    @staticmethod
    def e_comando(texto: str) -> bool:
        """A frase começa com um verbo de ligar/desligar: é pedido novo, não resposta a uma pergunta."""
        t = ABERTURA.sub("", " ".join(re.sub(r"[^\w\s]", " ", normalizar(texto)).split()))
        return bool(LIGAR.match(t) or DESLIGAR.match(t))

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
        if not alvo or len(alvo) > 8 or "e" in alvo:  # "a sanca e a luz": dois pedidos, não é deste atalho
            return None
        grupo = bool(PLURAIS & set(alvo))
        # cômodo dito na frase (o de nome mais longo: "sala de tv" antes de "sala"): filtra e sai das palavras do nome
        comodo = max((c for c in self.comodos if set(palavras(c)) and set(palavras(c)) <= set(alvo)), key=len, default="")
        if comodo:
            alvo = [p for p in alvo if p not in palavras(comodo)]
        nome = [p for p in alvo if p not in GENERICAS and p not in PLURAIS]
        generica = len(nome) < len(alvo)
        de_luz = bool(DE_LUZ & set(alvo))
        if not nome:
            # "a luz do quarto": se o cômodo (o falado, senão o do satélite) só tem uma luz, é ela; se tem várias, é o
            # conjunto do cômodo, e quem decide é a cena/script ou o Claude. Outros conjuntos ("os ventiladores",
            # "tudo") não são deste atalho.
            onde = comodo or normalizar(comodo_do_satelite)
            luzes = [a for a in self.aparelhos if de_luz and not grupo and onde and normalizar(a.comodo) == onde
                     and a.de_luz]  # no plural ("as luzes") a tabela não age: é a cena/script do cômodo
            return Busca(acao, luzes, grupo=grupo or len(luzes) != 1)
        ids: set[int] | None = None
        aproximado = False
        for p in nome:
            achou, parecida = self._com_a_palavra(p)
            aproximado = aproximado or parecida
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
        elif any(chave <= f for f in self.de_fora):
            # o pedido inteiro cabe no nome de um aparelho que a tabela não comanda ("tv" em "TV Sala"): não cai no que
            # sobrou ("LED TV"). Só uma palavra em comum não basta ("led mesa bruno" x "Mac mini de Bruno") (1.15.1)
            return Busca(acao, [], grupo)
        elif len(achados) > 1 and comodo_do_satelite and not comodo:
            aqui = [a for a in achados if normalizar(a.comodo) == normalizar(comodo_do_satelite)]
            if len(aqui) == 1:  # como a Alexa: na dúvida, o do cômodo de onde a pessoa falou
                achados = aqui
        return Busca(acao, achados, grupo or (generica and len(achados) > 1), aproximado=aproximado)

    def escolher(self, resposta: str, opcoes: list[Aparelho]) -> list[Aparelho]:
        """A resposta ao "qual você quer?": pelo nome, pelo cômodo, pela ordem ("o segundo") ou "todos"."""
        t = " ".join(re.sub(r"[^\w\s]", " ", normalizar(resposta)).split())
        if re.search(r"\b(?:nao|nenhum|nenhuma|deixa|esquece|cancela)\b", t):
            return []
        if len(opcoes) == 1:  # "você quis dizer X?": só um sim serve
            return list(opcoes) if SIM.search(t) else []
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
        if ditas & {"quarto", "quarta"} and any("quarto" in palavras(c) for c in self.comodos):
            return []  # a casa tem um quarto e nenhuma opção é de lá: não é "a quarta"
        for nomes_ordinal, i in ORDINAIS:
            if i < len(opcoes) and ditas & nomes_ordinal:
                return [opcoes[i]]
        return [opcoes[-1]] if ditas & {"ultimo", "ultima"} else []


def para_o_portal(mapa: Any, maximo: int = 2000) -> list[dict[str, Any]]:
    """Os aparelhos do mapa da casa no formato do portal (/api/agent/casa). Só o que se controla; sem atributos."""
    from .mapa import CONTROLAVEIS
    saida = []
    for e in mapa.entidades.values():
        tipo = e.entity_id.split(".")[0]
        if tipo in CONTROLAVEIS and re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", e.entity_id) and e.nome.strip():
            # cômodo só o do Home Assistant; o deduzido do painel vai como sugestão, para o técnico vincular (1.16.0)
            do_painel = getattr(e, "comodo_pelo_painel", False)
            # estado só do que a tabela comanda: fechadura destrancada, alarme desarmado e portão aberto não saem da casa
            item = {"entity_id": e.entity_id, "nome": e.nome.strip()[:200],
                    "comodo": None if do_painel else ((e.area or "")[:120] or None),
                    "tipo": tipo, "exposto": bool(e.exposta),
                    "estado": ((e.estado or "")[:60] or None) if tipo in TIPOS else None,
                    "apelidos": [a.strip()[:80] for a in e.apelidos if a.strip()][:20]}
            if do_painel and e.area:
                item["sugestao"] = e.area[:120]
            if tipo in TIPOS and getattr(e, "mudou", ""):
                item["mudou_em"] = e.mudou[:64]
            saida.append(item)
    return sorted(saida, key=lambda a: a["entity_id"])[:maximo]


def listar(opcoes: list[Aparelho]) -> str:
    """Nomes para falar: "A, B e C"; com o cômodo quando o nome se repete."""
    repetidos = {a.nome for a in opcoes if sum(1 for b in opcoes if b.nome == a.nome) > 1}
    nomes = [f"{a.nome} ({a.comodo})" if a.nome in repetidos and a.comodo else a.nome for a in opcoes]
    return nomes[0] if len(nomes) == 1 else ", ".join(nomes[:-1]) + " e " + nomes[-1]
