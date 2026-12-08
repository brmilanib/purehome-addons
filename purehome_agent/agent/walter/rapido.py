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
from collections import OrderedDict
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
CONSULTA = re.compile(r"^(?:\w+__)?(?:Hass)?Get|^script__(?:verificar|consultar|ver|estado|status)_")
# sinais de que não é um comando simples
# pedido relativo ao estado de agora ("aumenta um pouco"): a ação certa muda a cada vez, não dá para decorar
RELATIVO = re.compile(r"\b(?:aument\w*|diminu\w*|abaix\w*|sob[ea]\w*|desc[ea]\w*|mais|menos|pouco|pouquinho|troca\w*|"
                      r"altern\w*|mud[ae]\w*|proxim\w*|anterior|volta\w*|el[ea]s?|iss[oa]|aquel[ea]s?|est[ea]s?)\b")
NAO_SIMPLES = re.compile(r"\b(?:e depois|depois|tambem|quando|se|por ?que|porque|quanto|quantos|quantas|qual|quais|quem|"
                         r"onde|como|camera|lembra|lembre|anota|guarda|esquece|daqui a|amanha|todo dia|toda vez)\b|\?")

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
luzes" de um cômodo são todas as luzes dele (use o script do cômodo ou a área com domain light), nunca uma só.

Use "claude" (com certeza 0 e sem os outros campos) em todos os outros casos: perguntas, estado de aparelhos, câmera, \
conversa, lembretes, memórias, dois pedidos na mesma frase, alvo ambíguo ou que não está no catálogo, ou qualquer dúvida.

"certeza" é o quanto você tem certeza de que essa é a ação pedida. "falas" são três confirmações diferentes, em \
português do Brasil falado, com no máximo 6 palavras cada, no passado ou "pronto", sem emoji, sem repetir o pedido \
inteiro (ex.: "Pronto, escritório ligado.", "Feito.", "Luz acesa.")."""


@dataclass
class Decisao:
    ferramenta: str
    args: dict[str, Any]
    falas: list[str]
    certeza: float = 1.0
    origem: str = "modelo"   # "modelo" ou "memória"


@dataclass
class Rapido:
    """`perguntar(sistema, pedido)` devolve o texto JSON do modelo rápido (falha = exceção)."""
    perguntar: Callable[[str, str], Awaitable[str]]
    regras_da_casa: str = ""   # instruções do dono ("escritório e diretoria são o mesmo lugar")
    arquivo: Path | None = None  # frases aprendidas ficam em disco e sobrevivem ao reinício (1.13.0)
    frases: OrderedDict[str, Decisao] = field(default_factory=OrderedDict)
    ultima_fala: str = ""
    # Memória em módulos (1.13.0): "frases" (o que já deu certo) e "ensinado" (o que a casa ensinou e já foi levado em
    # conta). Uma lição nova só mexe nas frases que falam do mesmo assunto; o resto do que ele aprendeu fica.
    ensinado: set[str] | None = None

    def __post_init__(self) -> None:
        if self.arquivo is None:
            return
        try:
            dados = json.loads(self.arquivo.read_text(encoding="utf-8"))
            for chave, d in dados.get("frases", {}).items():
                self.frases[chave] = Decisao(str(d["ferramenta"]), dict(d["args"]), list(d["falas"]),
                                             float(d.get("certeza", 1)), "memória")
            if isinstance(dados.get("ensinado"), list):
                self.ensinado = {str(x) for x in dados["ensinado"]}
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
                                       "ensinado": sorted(self.ensinado or [])}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.arquivo)
        except OSError as e:
            log.warning("Caminho rápido: não consegui gravar as frases aprendidas: %s", e)

    def memorias_mudaram(self, memorias: str) -> None:
        """A casa ensinou, corrigiu ou apagou algo: só as frases decoradas que falam do mesmo assunto são esquecidas."""
        agora = {m.strip() for m in memorias.splitlines() if m.strip()}
        if self.ensinado is None:  # primeira vez: nada a comparar
            self.ensinado = agora
            self._salvar()
            return
        mudou = agora ^ self.ensinado
        if not mudou:
            return
        assunto = {p for m in mudou for p in _palavras(m)}
        fora = [k for k in self.frases if assunto & _palavras(k.split("|", 1)[-1])]
        for k in fora:
            del self.frases[k]
        log.info("Caminho rápido: a casa ensinou algo novo; revi %d de %d frases aprendidas (%s)", len(fora),
                 len(fora) + len(self.frases), ", ".join(sorted(assunto))[:120])
        self.ensinado = agora
        self._salvar()

    def candidato(self, comando: str) -> bool:
        t = normalizar(comando)
        return bool(t) and len(t.split()) <= MAX_PALAVRAS and not NAO_SIMPLES.search(t)

    async def decidir(self, comando: str, ferramentas_ha: list[dict[str, Any]], prompt_ha: str,
                      comodo: str = "", memorias: str = "") -> Decisao | None:
        """A ação para este pedido, ou None para seguir pelo Claude. Nunca levanta erro."""
        if not self.candidato(comando):
            return None
        validas = {str(f.get("name")): f for f in ferramentas_ha if not CONSULTA.search(str(f.get("name")))}
        self.memorias_mudaram(memorias)
        chave = _chave(comando, comodo)
        lembrada = self.frases.get(chave)
        if lembrada is not None and lembrada.ferramenta in validas:
            self.frases.move_to_end(chave)
            return Decisao(lembrada.ferramenta, dict(lembrada.args), lembrada.falas, lembrada.certeza, "memória")
        inicio = time.monotonic()
        try:
            texto = await asyncio.wait_for(
                self.perguntar(montar_sistema(validas.values(), prompt_ha, self.regras_da_casa, memorias),
                               (f"[o pedido veio do cômodo: {comodo}]\n" if comodo else "") + comando), TIMEOUT_S)
            d = interpretar(texto, validas)
            if d is not None and not conferir_alvo(d, prompt_ha):
                log.info("Rápido: não achei o aparelho de %s %s na casa; segue pelo Claude", d.ferramenta,
                         json.dumps(d.args, ensure_ascii=False)[:160])
                return None
        except asyncio.TimeoutError:
            log.info("Rápido: o modelo demorou mais de %.1f s; segue pelo Claude", TIMEOUT_S)
            return None
        except Exception as e:  # noqa: BLE001 - qualquer falha do atalho cai no caminho normal
            log.info("Rápido: indisponível (%s); segue pelo Claude", str(e)[:120])
            return None
        ms = int((time.monotonic() - inicio) * 1000)
        log.debug("Rápido: contexto de %d letras", len(prompt_ha))
        if d is None:
            log.info("Rápido (%d ms): não é comando simples; segue pelo Claude", ms)
            return None
        if d.certeza < CERTEZA_MIN:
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
        if not self.candidato(comando) or CONSULTA.search(ferramenta) or RELATIVO.search(normalizar(comando)):
            return
        curta = " ".join(resposta.split())
        falas = ([curta] if 0 < len(curta) <= 60 and not curta.endswith("?") else []) + ["Pronto.", "Feito."]
        self.lembrar(comando, comodo, Decisao(ferramenta, dict(args), falas, 1.0, "memória"))
        log.info("Rápido: aprendi com o Claude: %r -> %s %s", comando[:80], ferramenta,
                 json.dumps(args, ensure_ascii=False)[:160])

    def esquecer(self, comando: str, comodo: str) -> None:
        if self.frases.pop(_chave(comando, comodo), None) is not None:
            self._salvar()

    def fala(self, d: Decisao) -> str:
        opcoes = [f for f in d.falas if f != self.ultima_fala] or d.falas or ["Pronto."]
        self.ultima_fala = random.choice(opcoes)
        return self.ultima_fala


# palavras que não dizem de que aparelho ou lugar se fala
_COMUNS = frozenset("""quando falar falarem disser pedir pedirem para pra pelo pela como esta estao esse essa isso aqui
agora sempre nunca todo toda todos todas mesmo mesma lugar casa loja gosta quer liga ligar ligue desliga desligar acende
acender apaga apagar abre abrir fecha fechar luz luzes uma umas uns com sem que dos das nos nas mais menos muito""".split())


def _palavras(texto: str) -> set[str]:
    return {p for p in re.sub(r"[^\w\s]", " ", normalizar(texto)).split() if len(p) > 2 and p not in _COMUNS}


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


def _parecido(alvo: str, opcoes: dict[str, Any]) -> Any:
    """A opção cujo nome é igual, contém todas as palavras do alvo (se for uma só) ou é quase igual; senão None."""
    alvo = normalizar(alvo)
    if alvo in opcoes:
        return opcoes[alvo]
    palavras = set(alvo.split())
    contem = [k for k in opcoes if palavras and palavras <= set(k.split())]
    if len(contem) == 1:
        return opcoes[contem[0]]
    perto = difflib.get_close_matches(alvo, list(opcoes), n=2, cutoff=0.8)
    return opcoes[perto[0]] if len(perto) == 1 else None


def conferir_alvo(d: Decisao, prompt_ha: str) -> bool:
    """Troca o nome que o modelo devolveu pelo nome exato do aparelho (1.12.3). False = não existe na casa."""
    itens = lista_aparelhos(prompt_ha)
    if not itens or d.ferramenta.startswith("script__"):
        return True  # sem lista para conferir (ou script, que não tem alvo): o HA decide
    if isinstance(d.args.get("name"), str):
        nomes = {normalizar(n): (n.strip(), i) for i in itens for n in i["names"].split(",") if n.strip()}
        achado = _parecido(d.args["name"], nomes)
        if achado is None:
            return False
        d.args["name"] = achado[0]
        d.args.pop("area", None)  # com o nome exato o cômodo só atrapalha (é onde o modelo mais inventa)
        if "domain" in d.args and achado[1].get("domain"):
            d.args["domain"] = [achado[1]["domain"]]
        return True
    if isinstance(d.args.get("area"), str):
        areas = {normalizar(a): a.strip() for i in itens for a in i.get("areas", "").split(",") if a.strip()}
        achada = _parecido(d.args["area"], areas)
        if achada is None:
            return False
        d.args["area"] = achada
    if isinstance(d.args.get("domain"), str):
        d.args["domain"] = [d.args["domain"]]
    return True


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
    if set(args) - set(campos) or set(esquema.get("required") or []) - set(args):
        return None
    if not args and not nome.startswith("script__"):  # ligar/desligar sem alvo pegaria a casa inteira
        return None
    try:
        certeza = float(d.get("certeza") or 0)
    except (TypeError, ValueError):
        return None
    falas = [" ".join(str(x).split())[:80] for x in (d.get("falas") or []) if isinstance(x, str) and x.strip()][:3]
    return Decisao(nome, args, falas or ["Pronto."], certeza)
