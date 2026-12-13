"""Aprender no dia a dia (1.5.0): correções viram preferência permanente, gatilhos combinados por voz, "o que você
sabe de mim?" e "esquece isso", decididos no código para não depender de o modelo lembrar de chamar a ferramenta.

Tudo roda sobre a memória que já existe (da pessoa ou da casa). Nada sai do equipamento do cliente.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .banco import Banco, Lembranca, normalizar
from .mapa import SENSIVEIS_NOMES
from .rapido import _singular

# "fala mais curto", "não me chama de senhor", "prefiro...", "da próxima vez..." (texto sem acento e minúsculo).
# Só o que fala do jeito do assistente ou de um gosto duradouro; "fala mais alto a TV" e "para de tocar" não entram.
PREFERENCIA = re.compile(
    r"\b(?:fala|fale|falar|responde|responda|seja)\s+(?:mais\s+|menos\s+)?(?:curto|curtinho|breve|resumido|devagar|"
    r"rapido|direto|objetivo|enrolado)\b"
    r"|\bmenos\s+(?:enrolacao|conversa|papo)\b"
    r"|\b(?:nao|nunca)\s+(?:mais\s+)?me\s+cham[ae]\s+de\b"
    r"|\bme\s+cham[ae]\s+(?:so\s+)?de\s+\w+"
    r"|\b(?:para|pare|parar)\s+de\s+(?:me\s+\w+|falar|perguntar|repetir|confirmar|avisar)\b"
    r"|\bnao\s+precisa\s+(?:mais\s+)?(?:me\s+)?(?:perguntar|confirmar|repetir|avisar|falar)\b"
    r"|\b(?:eu\s+)?prefiro\b"
    r"|\b(?:eu\s+)?nao\s+gosto\s+(?:de|que|quando)\b"
    r"|\bda\s+proxima\s+vez\b"
    r"|\bnunca\s+mais\b"
    r"|\b(?:sempre|toda\s+vez)\s+que\s+(?:eu|for|tiver|a\s+gente)\b")
# "Não, o letreiro pode acender. Esse fica aceso." (08/12): o aparelho que fica de fora quando apagam o resto.
# Só aceso/ligado: memória nunca guarda portão, porta ou fechadura "aberto".
FICA_ACESO = re.compile(r"\b(?:esse|essa|este|esta|ele|ela|[oa]\s+\w+)\s+fica\s+(?:sempre\s+)?(?:acesa?|aceso|ligad[oa])\b")
# "a luz fica acesa até eu voltar" é pedido para agora, não gosto duradouro
_POR_ENQUANTO = re.compile(r"\b(?:ate|enquanto|agora|hoje|por\s+enquanto|mais\s+um\s+pouco)\b")
# nunca vira gosto guardado: a mesma lista das travas (mapa.SENSIVEIS_NOMES), mais porta, cerca, trava, cadeado...
_SENSIVEL = re.compile(SENSIVEIS_NOMES.pattern + r"|\bportas?\b|\bcerca\b|\btrava\b|\bcadeado\b|\bcancela\b")
# coisas momentâneas que parecem preferência mas são pedido para agora
_MOMENTANEO = re.compile(r"\b(?:volume|tv|televisao|som|musica|video|caixa|luz|luzes|ar)\b.*\bmais\s+alto\b"
                         r"|\bmais\s+alto\b.*\b(?:volume|tv|televisao|som|musica|video|caixa)\b")

# Preferência pessoal de outro assunto ("prefere respostas curtas") não tira o atalho de quem fala (13/12): no
# 12/12 bastou o cadastro gravar isso para todos os pedidos daquela pessoa irem pelo Claude, inclusive os decorados.
_VAZIAS = frozenset("o a os as de da do das dos em no na nos nas um uma uns umas e que com por para pra pro me eu ele "
                    "ela voce".split())
_ASSUNTOS = (  # palavras diferentes do mesmo assunto: "23 graus" fala do "ar"; "só o abajur" fala da "luz"
    frozenset("ar condicionado arcondicionado grau temperatura frio quente calor gelado gelar fresco climatizador "
              "ventilador".split()),
    frozenset("luz lampada abajur luminaria led fita lustre pendente spot sanca backlight acend apag iluminacao claro "
              "claridade escuro plafon".split()),
    frozenset("som volume musica tv televisao telao caixa".split()),
    frozenset("cortina persiana".split()),
)
# verbo em qualquer forma vira o radical: "desligue" e "desliga" são a mesma palavra ("deslig" antes de "lig")
_VERBO = re.compile(r"^(deslig|lig|acend|apag|abr|fech|tranc|destranc|aument|diminu|baix|desce|sob)\w*")
# preferência ou pedido que toca portão, porta, fechadura, alarme, a loja ou "tudo": sempre com o Claude
_CUIDADO = re.compile(_SENSIVEL.pattern + r"|\b(?:loja|tudo)\b")


def _termos(texto: str) -> set[str]:
    termos = set()
    for p in re.sub(r"[^\w\s]", " ", normalizar(texto)).split():
        if p in _VAZIAS or (len(p) < 3 and p not in ("ar", "tv")):
            continue
        v = _VERBO.match(p)
        termos.add(v.group(1) if v else _singular(p))
    return termos


def preferencia_do_pedido(preferencia: str, pedido: str) -> bool:
    """A preferência fala do pedido (palavra em comum ou mesmo assunto)? Na dúvida, sim: o Claude é quem a conhece."""
    if _CUIDADO.search(_limpo(preferencia)) or _CUIDADO.search(_limpo(pedido)):
        return True  # revisão de 13/12: "confirma antes de abrir a porta de rolo" não pode sumir num "abre a loja"
    p, c = _termos(preferencia), _termos(pedido)
    return bool(p & c) or any(g & p and g & c for g in _ASSUNTOS)


# "quando eu disser 'cheguei', liga a sala" / "sempre que eu falar boa noite, apaga tudo"
GATILHO = re.compile(
    r"\b(?:quando|sempre\s+que|toda\s+vez\s+que)\s+(?:eu|alguem|a\s+gente)\s+(?:disser|falar|diser|dizer)\s+"
    r"[\"'“”‘’]?(?P<frase>[^\"'“”‘’,:;]+?)\s*(?:[\"'“”‘’]\s*[,:;]?|[,:;]|(?=\s+(?:voce|vc|pode|e\s+pra|e\s+para|quero\s+que)\b))"
    r"\s*(?:voce\s+|vc\s+|pode\s+|e\s+pra\s+|e\s+para\s+|quero\s+que\s+(?:voce\s+)?)?(?P<acao>.+)$")
FORMATO_GATILHO = 'Quando {quem} disser "{frase}": {acao}'
_LER_GATILHO = re.compile(r'disser "(?P<frase>[^"]+)": (?P<acao>.+)$')

O_QUE_SABE = re.compile(r"\bo\s+que\s+(?:voce|vc|tu)\s+(?:ja\s+)?(?:sabe|lembra|conhece|guardou|aprendeu)\s+"
                        r"(?:de|sobre|a\s+respeito\s+de)\s+mim\b")
ESQUECE_ISSO = re.compile(r"^(?:(?:pode|por\s+favor)\s+)?(?:esquece|esqueca|esquecer|apaga|apague|desconsidera)"
                          r"(?:\s+(?:isso|isto|essa|esse|o\s+que\s+eu\s+(?:te\s+)?(?:disse|falei)|o\s+que\s+eu\s+acabei"
                          r"\s+de\s+(?:dizer|falar)|ai|a[ií]))?(?:\s+por\s+favor)?$")
_PONTUACAO = re.compile(r"[^\w\s]")


def _limpo(texto: str) -> str:
    return " ".join(_PONTUACAO.sub(" ", normalizar(texto)).split())


def e_preferencia(comando: str) -> bool:
    t = _limpo(comando)
    if (FICA_ACESO.search(t) and "?" not in comando and len(t.split()) >= 4 and not _POR_ENQUANTO.search(t)
            and not _SENSIVEL.search(t)):
        return True  # "esse fica aceso" sozinho não diz qual aparelho: só com a frase que o nomeia (4+ palavras)
    return bool(PREFERENCIA.search(t)) and not _MOMENTANEO.search(t)


def ler_gatilho(comando: str) -> tuple[str, str] | None:
    """(frase, ação) de "quando eu disser X, faça Y", com a ação no texto original (com acento)."""
    original = " ".join(comando.split()).rstrip(".!? ")
    norm = normalizar(original)
    m = GATILHO.search(norm)
    if not m:
        return None
    frase = _limpo(m.group("frase"))
    # normalizar não muda o tamanho de letras acentuadas compostas; se mudar, fica com a ação sem acento
    acao = original[m.start("acao"):].strip() if len(norm) == len(original) else m.group("acao").strip()
    if not frase or not acao or len(frase.split()) > 6:
        return None
    return frase, acao


def frase_do_gatilho(m: Lembranca) -> tuple[str, str] | None:
    g = _LER_GATILHO.search(m.texto)
    return (_limpo(g.group("frase")), g.group("acao")) if g else None


def texto_combinados(combinados: list[Lembranca], nome: str) -> str:
    if not combinados:
        return ""
    quem = f"com {nome}" if nome else "nesta casa"
    return (f"Combinados {quem} (siga sempre, sem precisar repetir):\n"
            + "\n".join(f"- [{m.id}] {m.texto}" for m in combinados))


@dataclass
class Aprendizado:
    """O que o código decidiu sobre aprender neste pedido."""

    linhas: list[str]
    guardada: Lembranca | None = None


def aprender(banco: Banco, comando: str, pessoa_id: int | None, nome: str, ultima_lembranca: int | None) -> Aprendizado:
    """Decide no código: grava a correção ou o gatilho, dispara um gatilho combinado, responde "o que você sabe de mim"
    e resolve o "isso" de "esquece isso". Devolve as linhas para o contexto do turno."""
    t = _limpo(comando)
    escopo = "da pessoa" if pessoa_id is not None else "da casa (ninguém identificado)"

    if ESQUECE_ISSO.match(t):
        m = banco.lembranca(ultima_lembranca, pessoa_id) if ultima_lembranca else None
        if m is None:
            return Aprendizado(["Decidido para este pedido: não guardei nada nesta conversa; pergunte em poucas palavras "
                                "o que a pessoa quer que você esqueça e procure com memoria_buscar."])
        return Aprendizado([f"Decidido para este pedido: \"isso\" é a lembrança [{m.id}] \"{m.texto}\". Apague com "
                            f"memoria_esquecer ids=[{m.id}] e confirme em uma frase."])

    if O_QUE_SABE.search(t):
        if pessoa_id is None:
            return Aprendizado(["Decidido para este pedido: ainda não sei quem está falando. Pergunte o nome e use "
                                "pessoa_identificar antes de responder; nunca conte a memória da casa como se fosse "
                                "dela."])
        dela = banco.buscar(limite=30, pessoa_id=pessoa_id, escopo="pessoa")
        if not dela:
            return Aprendizado([f"Decidido para este pedido: você ainda não guardou nada sobre {nome or 'esta pessoa'}. "
                                "Diga isso e ofereça se conhecerem (conhecer_iniciar com modo de_novo)."])
        lista = "; ".join(m.texto for m in dela)
        return Aprendizado([f"Decidido para este pedido: o que você sabe de {nome or 'quem fala'} é só isto: {lista}. "
                            "Resuma em até três frases faladas, sem números nem ids, e diga que ela pode pedir para "
                            "esquecer algo. Não fale da memória da casa nem de outras pessoas."])

    g = ler_gatilho(comando)
    if g is not None:
        frase, acao = g
        m = banco.lembrar(FORMATO_GATILHO.format(quem=nome or "alguém da casa", frase=frase, acao=acao), "gatilho",
                          pessoa_id)
        return Aprendizado([f"Decidido para este pedido: combinado guardado na memória {escopo} como [{m.id}]: quando "
                            f"disser \"{frase}\", {acao}. Confirme em uma frase curta; não chame memoria_lembrar de "
                            "novo e não faça a ação agora."], m)

    if e_preferencia(comando):
        texto = f"Preferência{' de ' + nome if nome else ''}: {' '.join(comando.split()).rstrip('.!')}"
        m = banco.lembrar(texto, "preferencia", pessoa_id)
        return Aprendizado([f"Decidido para este pedido: é uma preferência permanente e já está guardada na memória "
                            f"{escopo} como [{m.id}]. Siga a partir de agora e confirme em uma frase curta, sem "
                            "perguntar se pode lembrar; não chame memoria_lembrar de novo. Se a frase também pedir "
                            "algo para agora, faça."], m)

    for c in banco.combinados(pessoa_id):
        if c.categoria != "gatilho":
            continue
        fg = frase_do_gatilho(c)
        if fg and fg[0] == t:
            return Aprendizado([f"Decidido para este pedido: \"{fg[0]}\" é um combinado [{c.id}]: {fg[1]}. Faça isso "
                                "agora, sem perguntar."])
    return Aprendizado([])
