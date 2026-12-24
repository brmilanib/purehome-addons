"""Caminho rápido (1.12.0): comando simples não espera o Claude.

Bruno (07/12): "ele tem que se comportar como uma Alexa". Três camadas:
0. frase que já deu certo antes (mesma frase, mesmo cômodo) -> a mesma ação, sem modelo nenhum;
1. modelo rápido na Groq, pelo portal (/api/agent/rapido): devolve UMA ferramenta do Assist, os argumentos, a certeza
   e três jeitos curtos de confirmar;
2. o resto (pergunta, câmera, conversa, pedido composto, dúvida, erro, demora) segue para o Claude como antes.
A confirmação já vem pronta: comando de aparelho não faz a segunda chamada ao modelo.
"""
from __future__ import annotations

import asyncio
import difflib
import json
import logging
import random
import re
import time
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .mapa import normalizar

log = logging.getLogger("purehome.walter")

TIMEOUT_S = 2.0          # passou disso, segue pelo Claude (a pessoa não espera duas vezes)
CERTEZA_MIN = 0.85
MAX_PALAVRAS = 14        # frase comprida é conversa ou pedido composto: Claude
MAX_CATALOGO = 12_000    # letras da lista de aparelhos mandada ao modelo rápido (a conta da Groq limita por minuto)
MAX_FRASES = 300         # frases lembradas (camada 0)
# só olhar ou perguntar não é comando: essas ferramentas devolvem dados que o Claude precisa transformar em resposta
# (HassGetState, GetLiveContext, calendar__get_events, todo__get_items, script__verificar_portao...)
CONSULTA = re.compile(r"^(?:\w+__)?(?:hass)?get|^script__(?:verificar|consultar|ver|estado|status)_", re.IGNORECASE)
PAUSA_APOS_FALHA_S = 60  # portal lento ou fora: o atalho sai da frente por um minuto, em vez de custar 2 s por comando
# pedido relativo ao estado de agora ("aumenta um pouco"): a ação certa muda a cada vez, não dá para decorar
RELATIVO = re.compile(r"\b(?:aument\w*|diminu\w*|abaix\w*|sob[ea]\w*|desc[ea]\w*|mais|menos|pouco|pouquinho|troca\w*|"
                      r"altern\w*|mud[ae]\w*|proxim\w*|anterior|volta\w*|el[ea]s?|iss[oa]|aquel[ea]s?|est[ea]s?|"
                      r"meus?|minhas?|noss[oa]s?|seus?|suas?)\b")
NAO_SIMPLES = re.compile(r"\b(?:e depois|depois|tambem|quando|se|por ?que|porque|quanto|quantos|quantas|qual|quais|quem|"
                         r"onde|como|camera|lembra|lembre|anota|guarda|esquece|daqui a|amanha|todo dia|toda vez|segundos?|minutos?)\b|\?")

# 15/12: "ligar telão no Vintage Culture" ligou só a tomada. Tela/TV é aparelho composto (tomada, Fire TV, script):
# quem sabe o caminho certo é o Claude.
TELA = re.compile(r"\b(?:telao|teloes|tela|telas|tv|tvs|televis\w*)\b")

REGRAS = """Você é o roteador rápido de um assistente de voz de casa inteligente no Brasil. Recebe UM pedido falado, já \
transcrito (pode ter erro de transcrição), e decide se ele é um comando simples que dá para executar agora com UMA \
ferramenta do catálogo abaixo.

Responda só com um objeto JSON:
{"rota": "rapida" ou "claude", "ferramenta": "nome exato do catálogo", "args": {...}, "certeza": 0 a 1, \
"falas": ["...", "...", "..."]}

Use "rapida" só quando TUDO isto for verdade:
- é um único comando direto para ligar, desligar, abrir, fechar, ajustar ou rodar uma cena/script;
- existe no catálogo uma ferramenta que faz exatamente isso, e o alvo (aparelho, cômodo ou script) está claro;
- os argumentos usam só campos que a ferramenta aceita, com nomes de aparelho e cômodo exatamente como aparecem no \
contexto do Home Assistant.
Quando houver um script feito para o pedido (ex.: "desligar luzes" de um cômodo), prefira o script. "A luz" ou "as \
luzes" de um cômodo são todas as luzes dele: use o script do cômodo; se não houver script, responda "claude" (ele \
sabe quais tomadas e fitas de LED também são luz). Nunca escolha uma luz só para esse pedido.
Pedido que não diz o quê ("pode fechar", "fecha aí", "desliga", "pode apagar") é "claude": ele sabe do que se falava e \
pergunta se precisar. Script que mexe no lugar inteiro (fechar a loja, desligar tudo, sair de casa) só quando a pessoa \
disser isso com as palavras dela; "já saí", "tchau" ou "pode fechar" não são pedido para fechar a loja.

Use "claude" (com certeza 0 e sem os outros campos) em todos os outros casos: perguntas, estado de aparelhos, câmera, \
conversa, lembretes, memórias, dois pedidos na mesma frase, alvo ambíguo ou que não está no catálogo, ou qualquer dúvida.

"certeza" é o quanto você tem certeza de que essa é a ação pedida. "falas" são três confirmações bem diferentes entre \
si, em português do Brasil falado, com no máximo 8 palavras cada, sem emoji, sem pergunta e sem repetir o pedido \
inteiro. Só uma pode começar com "Pronto". Uma delas com humor leve sobre o que foi feito (ex.: "Luz acesa.", \
"Escritório iluminado, pode trabalhar.", "Apaguei, a conta de luz agradece.")."""


# Confirmações gerais (1.16.8): entram no sorteio para a mesma frase decorada não voltar sempre com a mesma resposta.
VARIADAS = ("Feito.", "Prontinho.", "Tá na mão.", "Resolvido.", "Tudo certo.", "Missão cumprida.", "Na hora.",
            "Seu pedido é uma ordem.", "Feito, sem drama.", "Pode conferir, tá feito.", "Mais fácil que isso, impossível.")


@dataclass
class Decisao:
    ferramenta: str
    args: dict[str, Any]
    falas: list[str]
    certeza: float = 1.0
    origem: str = "modelo"   # "modelo" ou "memória"
    dominio: str = ""        # tipo de verdade do aparelho achado (light, cover, lock...): a trava de segurança usa


@dataclass
class Rapido:
    """`perguntar(sistema, pedido)` devolve o texto JSON do modelo rápido (falha = exceção)."""
    perguntar: Callable[[str, str], Awaitable[str]]
    regras_da_casa: str = ""   # instruções do dono ("escritório e diretoria são o mesmo lugar")
    arquivo: Path | None = None  # frases aprendidas ficam em disco e sobrevivem ao reinício (1.13.0)
    frases: OrderedDict[str, Decisao] = field(default_factory=OrderedDict)
    ultimas_falas: deque[str] = field(default_factory=lambda: deque(maxlen=5))  # não repetir as últimas
    # Memória em módulos (1.13.0): "frases" (o que já deu certo) e "ensinado" (o que a casa ensinou e já foi levado em
    # conta). Uma lição nova só mexe nas frases que falam do mesmo assunto; o resto do que ele aprendeu fica.
    ensinado: set[str] | None = None
    recusadas: set[str] = field(default_factory=set)  # frases em que disseram "não era isso": ficam com o Claude
    _pausa_ate: float = 0.0

    def __post_init__(self) -> None:
        if self.arquivo is None:
            return
        try:
            dados = json.loads(self.arquivo.read_text(encoding="utf-8"))
            for chave, d in dados.get("frases", {}).items():
                self.frases[chave] = Decisao(str(d["ferramenta"]), dict(d["args"]), list(d["falas"]),
                                             float(d.get("certeza", 1)), "memória", str(d.get("dominio") or ""))
            if isinstance(dados.get("ensinado"), list):
                self.ensinado = {str(x) for x in dados["ensinado"]}
            self.recusadas = {str(x) for x in dados.get("recusadas") or []}
            log.info("Caminho rápido: %d frases aprendidas carregadas.", len(self.frases))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning("Caminho rápido: não consegui ler as frases aprendidas (%s); começo do zero", e)

    def _salvar(self) -> None:
        if self.arquivo is None:
            return
        try:
            tmp = self.arquivo.with_suffix(".tmp")
            tmp.write_text(json.dumps({"frases": {k: asdict(d) for k, d in self.frases.items()},
                                       "ensinado": sorted(self.ensinado or []),
                                       "recusadas": sorted(self.recusadas)}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.arquivo)
        except OSError as e:
            log.warning("Caminho rápido: não consegui gravar as frases aprendidas: %s", e)

    def memorias_mudaram(self, memorias: str) -> None:
        """A casa ensinou, corrigiu ou apagou algo: só as frases decoradas que falam do mesmo assunto são esquecidas."""
        agora = {m.strip() for m in (memorias + "\n" + self.regras_da_casa).splitlines() if m.strip()}
        if self.ensinado is None:  # primeira vez: nada a comparar
            self.ensinado = agora
            self._salvar()
            return
        mudou = agora ^ self.ensinado
        if not mudou:
            return
        assunto = {p for m in mudou for p in _palavras(m)}
        fora = [k for k in self.frases if assunto & _palavras(k)]  # a chave inteira: cômodo e frase
        for k in fora:
            del self.frases[k]
        log.info("Caminho rápido: a casa ensinou algo novo; revi %d de %d frases aprendidas (%s)", len(fora),
                 len(fora) + len(self.frases), ", ".join(sorted(assunto))[:120])
        self.ensinado = agora
        self._salvar()

    def candidato(self, comando: str) -> bool:
        t = normalizar(comando)
        return (bool(t) and len(t.split()) <= MAX_PALAVRAS and not NAO_SIMPLES.search(t)
                and not RELATIVO.search(t) and not TELA.search(t))  # "aumenta um pouco", "desliga ela", "minha luz": dependem do momento

    async def decidir(self, comando: str, ferramentas_ha: list[dict[str, Any]], prompt_ha: str,
                      comodo: str = "", memorias: str = "") -> Decisao | None:
        """A ação para este pedido, ou None para seguir pelo Claude. Nunca levanta erro."""
        if not self.candidato(comando):
            return None
        validas = {str(f.get("name")): f for f in ferramentas_ha if not CONSULTA.search(str(f.get("name")))}
        self.memorias_mudaram(memorias)
        chave = _chave(comando, comodo)
        if chave in self.recusadas:
            log.info("Rápido: já disseram que não era isso nesta frase; segue pelo Claude")
            return None
        lembrada = self.frases.get(chave)
        if lembrada is not None:
            # a casa muda: a frase só vale se a ferramenta e o aparelho ainda existem; o tipo é o de agora (1.13.2)
            d = Decisao(lembrada.ferramenta, dict(lembrada.args), lembrada.falas, lembrada.certeza, "memória")
            if (d.ferramenta in validas and conferir_alvo(d, prompt_ha, comando)
                    and script_citado(d.ferramenta, comando, memorias + "\n" + self.regras_da_casa)):
                self.frases.move_to_end(chave)
                return d
            log.info("Rápido: a frase decorada não bate mais com a casa; decido de novo")
            self.esquecer(comando, comodo)
        inicio = time.monotonic()
        if inicio < self._pausa_ate:
            return None
        try:
            texto = await asyncio.wait_for(
                self.perguntar(montar_sistema(validas.values(), prompt_ha, self.regras_da_casa, memorias),
                               (f"[o pedido veio do cômodo: {comodo}]\n" if comodo else "") + comando), TIMEOUT_S)
            d = interpretar(texto, validas)
            if d is not None and not conferir_alvo(d, prompt_ha, comando):
                log.info("Rápido: não achei o aparelho de %s %s na casa; segue pelo Claude", d.ferramenta,
                         json.dumps(d.args, ensure_ascii=False)[:160])
                return None
        except asyncio.TimeoutError:
            self._pausa_ate = time.monotonic() + PAUSA_APOS_FALHA_S
            log.info("Rápido: o modelo demorou mais de %.1f s; segue pelo Claude por %d s", TIMEOUT_S, PAUSA_APOS_FALHA_S)
            return None
        except Exception as e:  # noqa: BLE001 - qualquer falha do atalho cai no caminho normal
            self._pausa_ate = time.monotonic() + PAUSA_APOS_FALHA_S
            log.info("Rápido: indisponível (%s); segue pelo Claude por %d s", str(e)[:120], PAUSA_APOS_FALHA_S)
            return None
        ms = int((time.monotonic() - inicio) * 1000)
        if d is None:
            log.info("Rápido (%d ms): não é comando simples; segue pelo Claude", ms)
            return None
        if not script_citado(d.ferramenta, comando, memorias + "\n" + self.regras_da_casa):
            log.info("Rápido (%d ms): a pessoa não disse o que %s mexe; segue pelo Claude", ms, d.ferramenta)
            return None
        if not CERTEZA_MIN <= d.certeza <= 1:  # também barra NaN e números fora de 0 a 1
            log.info("Rápido (%d ms): pouca certeza (%.2f) em %s; segue pelo Claude", ms, d.certeza, d.ferramenta)
            return None
        log.info("Rápido (%d ms): %s %s (certeza %.2f)", ms, d.ferramenta, json.dumps(d.args, ensure_ascii=False)[:200],
                 d.certeza)
        return d

    def lembrar(self, comando: str, comodo: str, d: Decisao) -> None:
        """Deu certo no HA: da próxima vez a mesma frase nem passa pelo modelo."""
        self.frases[_chave(comando, comodo)] = d
        while len(self.frases) > MAX_FRASES:
            self.frases.popitem(last=False)
        self._salvar()

    def aprender_do_claude(self, comando: str, comodo: str, ferramenta: str, args: dict[str, Any], resposta: str) -> None:
        """O Claude resolveu com UMA ferramenta do Assist um comando simples que o atalho não pegou: guarda (1.13.0)."""
        if not self.candidato(comando) or CONSULTA.search(ferramenta) or _chave(comando, comodo) in self.recusadas:
            return  # depois de um "não era isso" a frase fica com o Claude: o HA aceitar não prova que ele acertou
        if not script_citado(ferramenta, comando, "\n".join(self.ensinado or ()) + "\n" + self.regras_da_casa):
            return  # "pode fechar" depende do que se falava antes: não dá para decorar
        curta = " ".join(resposta.split())
        falas = ([curta] if 0 < len(curta) <= 60 and not curta.endswith("?") else []) + ["Pronto.", "Feito."]
        self.lembrar(comando, comodo, Decisao(ferramenta, dict(args), falas, 1.0, "memória"))
        log.info("Rápido: aprendi com o Claude: %r -> %s %s", comando[:80], ferramenta,
                 json.dumps(args, ensure_ascii=False)[:160])

    def esquecer(self, comando: str, comodo: str) -> None:
        if self.frases.pop(_chave(comando, comodo), None) is not None:
            self._salvar()

    def recusada(self, comando: str, comodo: str) -> bool:
        return _chave(comando, comodo) in self.recusadas

    def recusar(self, comando: str, comodo: str) -> None:
        """"Não era isso": a frase sai das decoradas e não volta ao modelo rápido (ele decidiria igual)."""
        chave = _chave(comando, comodo)
        self.frases.pop(chave, None)
        self.recusadas.add(chave)
        self._salvar()

    def fala(self, d: Decisao) -> str:
        """Sorteia a confirmação: as do pedido têm preferência, as gerais entram para variar; nunca uma das últimas."""
        novas = [[f for f in grupo if f not in self.ultimas_falas] for grupo in (d.falas, VARIADAS)]
        grupo = novas[0] if novas[0] and (not novas[1] or random.random() < 0.6) else novas[1] or novas[0] or d.falas
        fala = random.choice(grupo or ["Pronto."])
        self.ultimas_falas.append(fala)
        return fala


# palavras que não dizem de que aparelho ou lugar se fala
_COMUNS = frozenset("""quando falar falarem disser pedir pedirem para pra pelo pela como esta estao esse essa isso aqui
agora sempre nunca todo toda todos todas mesmo mesma lugar casa loja gosta quer liga ligar ligue desliga desligar acende
acender apaga apagar abre abrir fecha fechar luz luzes uma umas uns com sem que dos das nos nas mais menos muito""".split())


def _palavras(texto: str) -> set[str]:
    return {p for p in re.sub(r"[^\w\s]", " ", normalizar(texto)).split() if len(p) > 2 and p not in _COMUNS}


# palavras do nome de um script que não dizem o que ele mexe: "fechar_loja" é "loja"; "diretoria_ligar_luzes", "diretoria"
_GENERICAS = frozenset("""ligar liga ligue desligar desliga desligue acender acende apagar apaga abrir abre abra fechar
fecha feche ativar ativa desativar desativa iniciar inicia parar para tocar toca rodar executar luz luzes modo cena
script todo toda todos todas de da do das dos em no na nos nas para pra com""".split())


def _singular(p: str) -> str:
    if p.endswith("oes"):
        return p[:-3] + "ao"  # portões -> portão
    if p.endswith(("zes", "res")):
        return p[:-2]  # luzes -> luz
    return p[:-1] if p.endswith("s") and len(p) > 3 else p


def palavras_no_singular(texto: str) -> list[str]:
    """Palavras no singular e sem acento. "Portãozinho" é o portão de pedestres; "portão de carros" é o portão, o grande
    (22/12: na casa de verdade um se chama "Abrir portão" e o outro "Abrir portão de pedestres")."""
    t = re.sub(r"\bportao(?:zinho|zito)\b", "portao pedestre", " ".join(re.findall(r"[a-z0-9]+", normalizar(texto))))
    t = re.sub(r"\b(port(?:ao|oes)) d[aeo]s? (?:carro|veiculo)s?\b", r"\1", t)
    return [_singular(p) for p in t.replace("pedestres", "pedestre").split()]


def _ditas(texto: str) -> set[str]:
    return set(palavras_no_singular(texto))


_DESLIGAM = frozenset("desligar apagar fechar encerrar".split())
_DISSE_TUDO = re.compile(r"\b(?:tudo|tod[oa]s?|inteir[oa]|geral)\b")


def desliga_tudo_sem_pedir(ferramenta: str, falado: str) -> bool:
    """Script que desliga um lugar inteiro ("diretoria_desligar_tudo") sem a pessoa ter dito "tudo" (1.16.3).

    Em 08/12 "desligar o ar da diretoria" chegou transcrito como "Desligar a diretoria" e a sala inteira foi
    desligada: uma palavra perdida na transcrição não pode apagar o cômodo. Sem "tudo", ele confirma antes."""
    if not ferramenta.startswith("script__"):
        return False
    nome = set(ferramenta[len("script__"):].split("_"))
    return "tudo" in nome and bool(nome & _DESLIGAM) and not _DISSE_TUDO.search(normalizar(falado))


_SCRIPT_LIGA = frozenset("ligar liga acender acende abrir abre".split())
_SCRIPT_DESLIGA = _DESLIGAM | {"desliga", "apaga", "fecha"}
# só o verbo pedido (infinitivo ou imperativo): "você ligou o ar de novo, desliga" é desligar
_FALA_LIGA = re.compile(r"\b(?:liga|ligar|ligue|acende|acender|acenda|abre|abrir|abra)\b")
_FALA_DESLIGA = re.compile(r"\b(?:desliga|desligar|desligue|apaga|apagar|apague|fecha|fechar|feche|encerra|encerrar)\b")
_FALA_OUTRO = re.compile(r"\b(?:coloc|bot|toc|rod|mostr|pass)(?:a|ar|que|e)\b|\bpoe\b|\bpor\b")
_VERBO_DE_COMANDO = re.compile(r"(?:abr|fech|encerr|(?:des)?tranc|destrav|liber|levant|sob[ei]|sub|a?baix|desc|desarm|"
                               r"(?:des)?lig|acend|apag)\w*")

_ORDEM_DIRETA = re.compile(r"(?:abr|fech|encerr)[ae]")
_DUVIDA = frozenset("se que sei quem quando como onde".split())


def o_que_manda(frase: str) -> str:
    """A frase sem acento nem pontuação, com "nao" no lugar de todo verbo negado (22/12): "não é para abrir o portão",
    "não pode fechar a loja" e "abre o portão não" abriam e fechavam, porque só contava o "não" colado no verbo. Todas
    as travas leem a frase por aqui. O "não" vale até a pontuação ou o "e" seguido de outra ordem ("não fecha a loja e
    abre o portão"); sozinho depois do pedido, desfaz ("fecha a loja. Não."). Sem vírgula na transcrição, acaba também no
    "pode" que não é dele ("não tem ninguém pode fechar a loja", mas não "não sei se pode") e na ordem direta colada em
    outro verbo ("não precisa perguntar fecha a loja"). Entre os trechos fica uma vírgula solta."""
    trechos: list[list[str]] = []
    for trecho in re.split(r"[.,;:!?\n]+", normalizar(frase)):
        palavras = re.findall(r"[a-z0-9]+", trecho)
        if palavras == ["nao"] and trechos:
            trechos[-1] = ["nao" if _VERBO_DE_COMANDO.fullmatch(p) else p for p in trechos[-1]]
        nega = no_fim = palavras[-1:] == ["nao"]
        duvida = False
        for i, p in enumerate(palavras):
            if p in ("nao", "nunca", "nem"):
                nega, duvida = True, p != "nao"  # "nem o gerente pode fechar" segue negado
            elif p == "ninguem" and not nega and palavras[i + 1:i + 2] == ["pode"]:
                nega = duvida = True
            elif p in _DUVIDA:
                duvida = True
            elif p == "pode" and nega and not duvida and palavras[i - 1] not in ("nao", "nunca", "nem"):
                nega = no_fim
            elif _VERBO_DE_COMANDO.fullmatch(p):
                if i and palavras[i - 1] in ("e", "mas") and not p.endswith("r") or (
                        i and _ORDEM_DIRETA.fullmatch(p) and re.fullmatch(r"\w{2,}[aei]r", palavras[i - 1])):
                    nega = no_fim
                palavras[i] = "nao" if nega or palavras[i - 1:i] == ["sem"] else p
        trechos.append(palavras)
    return " , ".join(" ".join(t) for t in trechos)


def verbo_contrario(ferramenta: str, comando: str) -> bool:
    """Script de ligar com a pessoa falando só em desligar, ou o contrário.

    Em 19/12 "Eu falei pra você desligar o ar-condicionado da loja só" rodou "ligar_loja" (o "loja" bastava para
    a trava) e o ar voltou a ligar. Frase sem verbo ("sim", "tudo") ou com os dois não é barrada aqui, nem a que cita
    o script em outra ordem ("desliga a luz e coloca o YouTube no telão", 22/12)."""
    if not ferramenta.startswith("script__"):
        return False
    nome = set(ferramenta[len("script__"):].split("_"))
    liga, desliga = bool(nome & _SCRIPT_LIGA), bool(nome & _SCRIPT_DESLIGA)
    if liga == desliga:
        return False
    t = o_que_manda(comando)
    contra, favor = (_FALA_DESLIGA, _FALA_LIGA) if liga else (_FALA_LIGA, _FALA_DESLIGA)
    if not contra.search(t) or favor.search(t):
        return False
    ordens = re.split(rf"(?={contra.pattern}|{_FALA_OUTRO.pattern})", t)
    proprias = {_singular(p) for p in nome} - _GENERICAS
    contrarias = [o for o in ordens if contra.match(o)]
    return (any(proprias & _ditas(o) for o in contrarias)
            or not any(proprias & _ditas(o) for o in ordens if _FALA_OUTRO.match(o)))


def combinado_do_script(ferramenta: str, combinado: str) -> bool:
    """O combinado fala deste script? Todas as palavras do nome ("fechar", "loja") precisam estar no texto."""
    if not ferramenta.startswith("script__"):
        return False
    nome = {p for p in _ditas(ferramenta[len("script__"):]) if len(p) > 2}
    return bool(nome) and nome <= _ditas(combinado)


_LUGAR = r"(?P<lugar>loja|casa|escritorio|empresa|apartamento)"
# 24/12: "ligar loja" (só a loja: "ligar escritório" acende luzes) é o script de abrir a loja; sem o mapa da casa só o id dizia o que ele é
_ABRE_OU_FECHA_LUGAR = re.compile(rf"(?:(?P<abrir>abrir|ligar(?= loja\b))|fechar|encerrar) {_LUGAR}")
# só a ordem: "abriu a loja" e "a loja está fechada" contam o que houve (22/12)
_VERBO_DO_SENTIDO = {"abrir": r"abr(?:e|a|ir|am|em)", "fechar": r"(?:fech|encerr)(?:e|a|ar|am|em)"}


def abre_ou_fecha_lugar(nome: str) -> tuple[str, str] | None:
    """("abrir" ou "fechar", lugar) quando o script ou a cena, pelo id ou pelo nome, abre ou fecha o lugar inteiro
    ("script__fechar_loja", "Cena para fechar loja"); None nos outros."""
    nome = re.sub(r"\b(?:cena|para|de|da|do|a|o) ", "", normalizar(nome.removeprefix("script__")))
    m = _ABRE_OU_FECHA_LUGAR.fullmatch(nome)
    return ("abrir" if m["abrir"] else "fechar", m["lugar"]) if m else None


def pediu_o_lugar(sentido: str, lugar: str, falado: str) -> bool:
    """A pessoa mandou abrir/fechar o lugar: o verbo e, logo depois, o lugar. "Fecha a porta da loja" é só a porta."""
    pedido = re.compile(rf"\b{_VERBO_DO_SENTIDO[sentido]} (?:(?:a|o|nossa|minha|toda|logo|essa|agora|ja|ai|aqui|"
                        rf"p(?:a)?ra (?:mim|gente|nos)|tudo [nd][ao]) )*{re.escape(lugar)}\b")
    return any(pedido.search(o_que_manda(linha).replace(" , ", " ")) for linha in falado.splitlines())


def script_citado(ferramenta: str, falado: str, ensinado: str = "", pedido: str | None = None) -> bool:
    """A pessoa disse o que o script mexe? (1.16.2) "Pode fechar, já saí" não cita "fechar_loja": falta "loja".

    Em 08/12 essa frase fechou a loja inteira no meio do expediente. Vale também o que a casa ensinou: com
    "escritório e diretoria são o mesmo lugar", "apaga o escritório" cita o script da diretoria."""
    if not ferramenta.startswith("script__"):
        return True
    # o verbo vale só no pedido de agora: o que veio antes na conversa não libera o contrário
    if desliga_tudo_sem_pedir(ferramenta, falado) or verbo_contrario(ferramenta, falado if pedido is None else pedido):
        return False
    alvo = _ditas(ferramenta[len("script__"):]) - _GENERICAS
    alvo = {p for p in alvo if len(p) > 1}
    if not alvo:
        return True  # nome sem nada próprio ("ligar_luzes"): não há o que conferir
    ditas = _ditas(falado)
    inteiro = abre_ou_fecha_lugar(ferramenta)
    if inteiro:
        # 22/12: "apaga o ar da loja" tem a palavra "loja" e bastava para fechar a loja: aqui o verbo também conta. E o
        # ensinado não: com "ao fechar a loja, desligar também o backlight", "desliga o backlight da loja" a citava
        return pediu_o_lugar(*inteiro, falado if pedido is None else pedido)
    if alvo & ditas:
        return True
    # frase a frase e sem palavrinhas: em 10/12 as regras da casa vinham numa linha só e o "as" de "as luzes do
    # administrativo" bastou para o pedido "citar" a diretoria (1.16.11)
    proprias = {p for p in ditas - _GENERICAS - _COMUNS if len(p) > 2}
    return any(alvo & frase and proprias & frase for frase in map(_ditas, re.split(r"[.!?;\n]+", ensinado)))


def _chave(comando: str, comodo: str) -> str:
    return normalizar(comodo) + "|" + " ".join(re.sub(r"[^\w\s]", " ", normalizar(comando)).split())


def lista_aparelhos(prompt_ha: str) -> list[dict[str, str]]:
    """Aparelhos expostos, do prompt do Assist (YAML): [{"names": ..., "domain": ..., "areas": ...}]."""
    itens: list[dict[str, str]] = []
    for bruta in prompt_ha.splitlines():
        m = re.match(r"^(- |  )(names|domain|areas): *(.*)$", bruta)
        if not m:
            continue
        if m.group(1) == "- ":
            itens.append({})
        if itens:
            itens[-1][m.group(2)] = m.group(3).strip().strip("'\"")
    return [i for i in itens if i.get("names")]


def aparelhos(prompt_ha: str) -> str:
    """Uma linha curta por aparelho: nome | tipo | cômodo. Formato desconhecido: vai como veio."""
    itens = lista_aparelhos(prompt_ha)
    if not itens:
        return prompt_ha.strip()
    return "\n".join(" | ".join(x for x in (i["names"], i.get("domain", ""), i.get("areas", "")) if x) for i in itens)


def _parecido(alvo: str, opcoes: Any) -> str | None:
    """A opção igual, a única que contém todas as palavras do alvo, ou a única quase igual; senão None."""
    alvo = normalizar(alvo)
    if alvo in opcoes:
        return alvo
    palavras = set(alvo.split())
    contem = [k for k in opcoes if palavras and palavras <= set(k.split())]
    if len(contem) == 1:
        return contem[0]
    perto = difflib.get_close_matches(alvo, list(opcoes), n=2, cutoff=0.8)
    return perto[0] if len(perto) == 1 else None


def _areas(item: dict[str, str]) -> dict[str, str]:
    return {normalizar(a): a.strip() for a in item.get("areas", "").split(",") if a.strip()}


def conferir_alvo(d: Decisao, prompt_ha: str, comando: str = "") -> bool:
    """Troca o nome que o modelo devolveu pelo nome exato do aparelho (1.12.3). False = não existe na casa."""
    if d.ferramenta.startswith("script__"):
        return True  # script não tem alvo: o HA decide
    itens = lista_aparelhos(prompt_ha)
    if not itens:
        return False  # sem a lista de aparelhos não dá para conferir o alvo: o Claude resolve (1.13.2)
    todas_areas = {k: v for i in itens for k, v in _areas(i).items()}
    area = d.args.get("area")
    chave_area = _parecido(area, todas_areas) if isinstance(area, str) else None
    if isinstance(area, str) and chave_area is None and normalizar(area) in normalizar(comando):
        return False  # a pessoa falou um cômodo que a casa não tem: não escolhe outro por conta própria (1.13.2)
    # (cômodo que só o modelo inventou, sem estar na frase, é ignorado: vale o nome do aparelho)
    if isinstance(d.args.get("name"), str):
        nomes: dict[str, list[tuple[str, dict[str, str]]]] = {}
        for i in itens:
            for n in i["names"].split(","):
                if n.strip():
                    nomes.setdefault(normalizar(n), []).append((n.strip(), i))
        chave = _parecido(d.args["name"], nomes)
        if chave is None:
            return False
        candidatos = nomes[chave]
        if chave_area is not None:
            # o cômodo que o modelo deu existe: o aparelho tem que ser de lá ("TV do quarto" não vira "TV Sala")
            candidatos = [c for c in candidatos if chave_area in _areas(c[1])]
        if len(candidatos) != 1:
            return False  # nenhum nesse cômodo, ou o mesmo nome em mais de um: o Claude pergunta
        nome, item = candidatos[0]
        d.args["name"] = nome
        d.args.pop("area", None)
        if len(nomes[chave]) > 1:  # nome repetido na casa: o cômodo desempata no Home Assistant
            d.args["area"] = todas_areas[chave_area]
        d.dominio = item.get("domain", "")  # a trava de portão e fechadura decide pelo tipo de verdade
        if "domain" in d.args and d.dominio:
            d.args["domain"] = [d.dominio]
        return True
    if chave_area is not None:
        d.args["area"] = todas_areas[chave_area]
    elif "name" not in d.args:
        return False  # sem aparelho e sem cômodo ("apaga as luzes"): pegaria a casa inteira
    if isinstance(d.args.get("domain"), str):
        d.args["domain"] = [d.args["domain"]]
    return True


def dominio_do_alvo(args: dict[str, Any], prompt_ha: str) -> str:
    """O tipo de verdade (light, lock, cover...) do aparelho que um comando do Assist nomeia; "" se não der para saber."""
    if not isinstance(args.get("name"), str):
        return ""
    d = Decisao("intent__alvo", {k: v for k, v in args.items() if k in ("name", "area")}, [])
    return d.dominio if conferir_alvo(d, prompt_ha) else ""


def montar_sistema(ferramentas: Any, prompt_ha: str, regras_da_casa: str = "", memorias: str = "") -> str:
    linhas = []
    for f in ferramentas:
        campos = ", ".join((f.get("input_schema") or {}).get("properties") or {})
        desc = " ".join(str(f.get("description") or "").split())[:100]
        linhas.append(f"- {f.get('name')}({campos}){': ' + desc if desc else ''}")
    casa = f"\n\nREGRAS DESTA CASA (valem para escolher o alvo):\n{regras_da_casa.strip()[:2000]}" if regras_da_casa.strip() else ""
    if memorias.strip():
        casa += ("\n\nO QUE ESTA CASA JÁ ENSINOU (apelidos, correções e combinados; valem para escolher o alvo):\n"
                 + memorias.strip()[:2500])
    return (f"{REGRAS}{casa}\n\nCATÁLOGO DE FERRAMENTAS:\n" + "\n".join(linhas) +
            "\n\nAPARELHOS (nome | tipo | cômodo):\n" + aparelhos(prompt_ha)[:MAX_CATALOGO])


def interpretar(texto: str, validas: dict[str, dict[str, Any]]) -> Decisao | None:
    """JSON do modelo -> Decisao conferida contra o catálogo; qualquer coisa fora do combinado vira None."""
    try:
        d = json.loads(texto)
    except ValueError:
        return None
    if not isinstance(d, dict) or d.get("rota") != "rapida":
        return None
    nome, args = str(d.get("ferramenta") or ""), d.get("args")
    f = validas.get(nome)
    if f is None or not isinstance(args, dict):
        return None
    esquema = f.get("input_schema") or {}
    campos = esquema.get("properties") or {}
    args = {k: v for k, v in args.items() if v not in (None, "", [])}
    if "device_class" in args:
        # "climate" é tipo de aparelho, não classe: o Home Assistant recusaria o pedido inteiro (1.16.9)
        aceitas = ((campos.get("device_class") or {}).get("items") or {}).get("enum")
        dominios = args.get("domain") if isinstance(args.get("domain"), list) else [args.get("domain")]
        classes = args["device_class"] if isinstance(args["device_class"], list) else [args["device_class"]]
        classes = [c for c in classes if (c in aceitas if aceitas else c not in dominios)]
        args = {**args, "device_class": classes} if classes else {k: v for k, v in args.items() if k != "device_class"}
    if set(args) - set(campos) or set(esquema.get("required") or []) - set(args):
        return None
    if not args and not nome.startswith("script__"):  # ligar/desligar sem alvo pegaria a casa inteira
        return None
    certeza = d.get("certeza")
    if isinstance(certeza, bool) or not isinstance(certeza, (int, float)):
        return None
    falas = [" ".join(str(x).split())[:80] for x in (d.get("falas") or []) if isinstance(x, str) and x.strip()][:3]
    return Decisao(nome, args, falas or ["Pronto."], float(certeza))
