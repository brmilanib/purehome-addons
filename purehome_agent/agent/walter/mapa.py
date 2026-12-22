"""Mapa da casa: o que existe em cada cômodo e o que cada botão dos painéis faz.

Lê pelo WebSocket do Home Assistant os painéis (lovelace), os registros de áreas, dispositivos e entidades (inclusive
o que não está exposto ao Assist) e o que está exposto; pelo REST, os estados (nome amigável e estado atual). Os botões
dos painéis com ação (perform-action/call-service/toggle) viram atalhos que o Walter pode acionar igual ao cliente.

Segurança: fechadura, alarme, portão e porta só com confirmação; serviços de sistema nunca; comandos adb só os que já
existem nos botões dos painéis ou os de uma lista branca (teclas, abrir app, abrir link do YouTube/Netflix/Spotify).
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from .ha import HACore

log = logging.getLogger("purehome.walter")

ATUALIZAR_A_CADA_S = 10 * 60
MAX_RESUMO = 3500

# domínios que aparecem no resumo do contexto (o resto, como sensores, só pela busca)
CONTROLAVEIS = ("light", "switch", "media_player", "climate", "cover", "fan", "remote", "script", "scene", "lock",
                "alarm_control_panel", "button", "input_boolean", "input_select", "input_button", "vacuum",
                "humidifier", "water_heater", "select", "number", "input_number")
# chamada de serviço livre (servico_chamar): só estes domínios
DOMINIOS_LIVRES = frozenset(CONTROLAVEIS) | {"androidtv", "homeassistant"}
SERVICOS_HOMEASSISTANT = frozenset({"turn_on", "turn_off", "toggle", "update_entity"})
# nunca, nem por atalho de painel
BLOQUEADOS = frozenset({"hassio", "shell_command", "python_script", "pyscript", "recorder", "system_log", "logger",
                        "backup", "update", "homeassistant_restart"})
SENSIVEIS_DOMINIOS = frozenset({"lock", "alarm_control_panel"})
SENSIVEIS_CLASSES = frozenset({"garage", "gate", "door"})
YOUTUBE = re.compile(r"youtube")
INTERRUPTOR = re.compile(r"interruptor|\b\d ?x ?\d\b|keypad|parede|luz|luzes|lampada|lustre|spot|arandela|pendente")
CHAVES_ENTIDADE = ("entity", "entities", "entity_id", "receiver")
ENTIDADE_ID = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")
TECLA_OK = re.compile(r"^(input keyevent )?(KEYCODE_)?(DPAD_CENTER|CENTER|ENTER|SELECT|23|66)$|^center$|^select$",
                      re.IGNORECASE)
TECLA_PLAY = re.compile(r"^(input keyevent )?(KEYCODE_)?(MEDIA_)?(PLAY_PAUSE|PLAYPAUSE|85)$|^media_play_pause$|^play_pause$",
                        re.IGNORECASE)
VIDEO = re.compile(r"youtube|\bvideo\b|\bclipe\b|\bshow\b")
LUZES_PEDIDO = re.compile(r"\bleds?\b|\bluz\b|\bluzes\b|\bfitas?\b|\blampadas?\b")
# 16/12: "o som tá um pouquinho alto" é reclamação e "mais alto" é um degrau; nenhum dos dois é o nível "alto" (75%)
VOLUME_RELATIVO = re.compile(r"\b(ta|tava|esta|estava|ficou|acha|acho|muito|demais|mais|menos|pouco|pouquinho)\b")
# 18/12: "aumenta o volume no 5%" foi para 5% (estava em ~30): com verbo de subir ou baixar, o número é quanto muda.
# "aumenta para/pra/até 50" continua sendo o valor final
PEDIDO_VOLUME = re.compile(r"\bvolume\b|\bsom\b")
# só o pedido (imperativo), perto de "volume/som": "aumentou demais o volume, deixa em 20%" é valor final
SUBIR = re.compile(r"\b(?:aumenta|aumente|aumentar|sobe|suba|subir)\b(?:\s+\S+){0,3}?\s+(?:volume|som)\b")
BAIXAR = re.compile(r"\b(?:abaixa|abaixe|abaixar|baixa|baixe|baixar|diminui|diminua|diminuir|desce|desca|descer)\b"
                    r"(?:\s+\S+){0,3}?\s+(?:volume|som)\b")
NUMERO_VOLUME = re.compile(r"\b(\d{1,3})\s*(?:%|por cento|pontos?\b)")
VALOR_FINAL = re.compile(r"\b(?:para|pra|pro|ate|ao|a|deixa\s+em|fica\s+em)\s+(?:uns\s+|umas\s+|tipo\s+|cerca\s+de\s+)?\d")  # "pra uns 10%"
NIVEIS_VOLUME = ((r"\bbaixinho\b|\bbaixo\b", 20), (r"\bmedio\b|\bmeio\b", 50), (r"\balto\b|\baltinho\b", 75))
_GENERICAS = {"youtube", "media", "player", "script", "botao", "painel", "casa", "the", "tela", "telas", "tvs", "ligar",
              "abrir", "fire"}
LED = re.compile(r"\bled\b|\bleds\b|\bfita\b|\bfitas\b")
SENSIVEIS_NOMES = re.compile(r"port[aã]o|fechadura|alarme|garag|gate|lock|tranca")
# 22/12: "porta de rolo" não estava em SENSIVEIS_NOMES (que o registro também usa) e abria pelo mapa sem confirmar
PORTA = re.compile(r"(?<![a-z])portas?(?![a-z])")
LUGAR_INTEIRO = "abrir ou fechar o lugar inteiro"
# "Luz da porta de rolo", "Ligar luz da porta", "TV do portão": o nome diz que é luz ou TV, não a porta. "Suite 2 porta
# Switch 1" é o interruptor de luz ao lado da porta (22/12); o "Motor do portão Switch 1" mexe no portão
LUZ_OU_TV = re.compile(r"(?:(?:(?:des)?lig|acend|apag)\w* )?(?:luz(?:es)?|lampadas?|leds?|tv|televisao)\b"
                       r"|(?!.*(?:motor|modulo|rele\b|port[ao]o|rolo|fechadura|tran?[cv]a|garag))\w.* porta switch \d")
# cena "Receber produtos abrir": o nome não diz porta, mas ela abre alguma coisa
CENA_ABRE_OU_FECHA = re.compile(r"\b(?:abr|fech|encerr)[aei]r?\b")


def e_porta(entity_id: str, classe: str, *nomes: str) -> bool:
    """Portão, porta, fechadura ou alarme? Pelo tipo, pela classe ou por qualquer nome: o do aparelho (o primeiro), os
    apelidos e o do botão do painel. Todas as travas perguntam aqui (22/12): cada uma tinha a sua lista."""
    dominio, _, objeto = entity_id.partition(".")
    if dominio in ("light", "media_player"):
        return False
    if dominio in SENSIVEIS_DOMINIOS or classe in SENSIVEIS_CLASSES:
        return True
    textos = [normalizar(n).replace("_", " ") for n in nomes if n]
    if dominio == "scene" and textos:
        if textos[0].startswith("parar "):
            return False  # não abre nem fecha, e quem manda parar a porta não pode esperar pergunta (22/12)
        if any(map(CENA_ABRE_OU_FECHA.search, textos)):
            return True
    if not (textos and LUZ_OU_TV.match(textos[0])):  # o id só conta se o nome não disser que é luz
        textos.append(objeto.replace("_", " "))
    return any((SENSIVEIS_NOMES.search(t) or PORTA.search(t)) and not LUZ_OU_TV.match(t) for t in textos)

ADB_TECLAS = re.compile(r"^(HOME|BACK|UP|DOWN|LEFT|RIGHT|CENTER|ENTER|MENU|SEARCH|SLEEP|WAKEUP|POWER|VOLUME_UP|"
                        r"VOLUME_DOWN|MUTE|PLAY|PAUSE|PLAY_PAUSE|NEXT|PREVIOUS|STOP|REWIND|FAST_FORWARD)$")
ADB_KEYEVENT = re.compile(r"^input keyevent (KEYCODE_[A-Z0-9_]{1,40}|\d{1,3})$")
ADB_APP = re.compile(r"^monkey -p [A-Za-z0-9_.]{3,100} -c android\.intent\.category\.LAUNCHER 1$")
# link de busca/conteúdo; sem & ; | $ ` aspas ou espaço (o comando vai para o shell do aparelho)
ADB_LINK = re.compile(r"^am start -a android\.intent\.action\.VIEW -d https://(www\.)?(youtube\.com|youtu\.be|"
                      r"netflix\.com|open\.spotify\.com)/[A-Za-z0-9/?=%+._~-]{0,300}"
                      r"( [A-Za-z][A-Za-z0-9_.]{2,100}(/[A-Za-z0-9_.$]{1,150})?)?$")  # pacote ou componente do app
# link do YouTube sem o app no fim (o Android mostra "Abrir com" em vez de abrir o vídeo)
YOUTUBE_SEM_APP = re.compile(r"^am start -a android\.intent\.action\.VIEW -d https://(www\.)?(youtube\.com|youtu\.be)/\S*$")
PACOTE_YOUTUBE = re.compile(r"(?:monkey -p |-n |\s)([A-Za-z][A-Za-z0-9_.]*youtube[A-Za-z0-9_.]*)(?:/|\s|$)", re.IGNORECASE)
PACOTE_YOUTUBE_FIRETV = "com.amazon.firetv.youtube"


def normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFKD", str(texto).lower())
    return " ".join("".join(c for c in t if not unicodedata.combining(c)).replace("_", " ").split())


@dataclass
class Atalho:
    id: str
    nome: str
    dominio: str
    servico: str
    dados: dict[str, Any]
    onde: str            # painel › vista › grupo
    entidades: list[str]
    area: str = ""

    def como_dict(self) -> dict[str, Any]:
        return {"id": self.id, "nome": self.nome, "onde": self.onde, "comodo": self.area or None,
                "acao": f"{self.dominio}.{self.servico}", "dados": self.dados}


@dataclass
class Entidade:
    entity_id: str
    nome: str
    area: str
    aparelho: str
    apelidos: list[str]
    estado: str
    exposta: bool
    classe: str = ""
    extra: dict[str, Any] = field(default_factory=dict)  # faixa de input_number/number, volume do media_player
    vistas: list[str] = field(default_factory=list)       # vistas dos painéis onde aparece (ajuda quando não tem cômodo)
    comodo_pelo_painel: bool = False                       # cômodo deduzido da vista do painel, não do HA
    mudou: str = ""                                        # última mudança de estado (ISO), para a manutenção pelo portal

    @property
    def led(self) -> bool:
        return self.entity_id.startswith(("light.", "switch.")) and bool(
            LED.search(normalizar(f"{self.nome} {self.entity_id} {' '.join(self.apelidos)}")))

    def como_dict(self) -> dict[str, Any]:
        d = {"entity_id": self.entity_id, "nome": self.nome, "comodo": self.area or None,
             "aparelho": self.aparelho or None, "estado": self.estado, "exposta_ao_assist": self.exposta}
        if self.apelidos:
            d["apelidos"] = self.apelidos
        if self.led:
            d["led"] = True
        if self.comodo_pelo_painel:
            d["comodo_pelo_painel"] = True
        elif not self.area and self.vistas:
            d["no_painel"] = self.vistas[:3]
        d.update(self.extra)
        return {k: v for k, v in d.items() if v is not None}


@dataclass
class Mapa:
    entidades: dict[str, Entidade] = field(default_factory=dict)
    atalhos: dict[str, Atalho] = field(default_factory=dict)
    areas: list[str] = field(default_factory=list)
    atualizado: float = 0.0


def _texto_ok(v: Any) -> str:
    """Nome legível de um card (ignora templates do button-card/mushroom)."""
    s = str(v or "").strip()
    return "" if not s or "[[[" in s or "{{" in s or "{%" in s else s


def _entidades_da_acao(dados: dict[str, Any]) -> list[str]:
    ent = dados.get("entity_id")
    lista = ent if isinstance(ent, list) else [ent] if ent else []
    return [str(e) for e in lista if isinstance(e, str) and "." in e]


def alvos_da_acao(dados: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(entidades, alvos largos) de uma ação, em dados ou em dados["target"]. Largo = pega aparelhos que ninguém disse
    quais são: área, aparelho, andar, etiqueta ou "all"."""
    alvo = dados.get("target")
    ents, largos = [], []
    for d in (dados, alvo if isinstance(alvo, dict) else {}):
        ents += _entidades_da_acao(d)
        for chave in ("entity_id", "area_id", "device_id", "floor_id", "label_id"):
            v = d.get(chave)
            largos += [str(x) for x in (v if isinstance(v, list) else [v]) if x and not (chave == "entity_id" and "." in str(x))]
    return ents, largos


def scripts_da_acao(dominio: str, servico: str, ents: list[str]) -> list[str]:
    """Scripts que a ação roda: pelo entity_id (turn_on/toggle) ou pelo serviço com o nome dele (script.fechar_loja)."""
    if dominio == "script" and servico not in ("turn_on", "turn_off", "toggle", "reload"):
        return [f"script.{servico}"]
    return [e for e in ents if e.startswith("script.")] if servico in ("turn_on", "toggle") else []


def extrair_atalhos(painel: str, config: dict[str, Any]) -> list[Atalho]:
    """Percorre os cards (pilhas, grades, seções, picture-elements, linhas de entities) atrás de botões com ação."""
    achados: list[Atalho] = []

    def andar(no: Any, caminho: list[str], entidade_pai: str) -> None:
        if isinstance(no, list):
            for item in no:
                andar(item, caminho, entidade_pai)
            return
        if not isinstance(no, dict):
            return
        titulo = _texto_ok(no.get("title"))
        entidade = str(no.get("entity") or entidade_pai or "")
        for chave in ("tap_action", "hold_action", "double_tap_action"):
            acao = no.get(chave)
            if isinstance(acao, dict):
                a = _atalho(painel, caminho, no, acao, entidade, chave)
                if a is not None:
                    achados.append(a)
        sub = caminho + [titulo] if titulo and (not caminho or caminho[-1] != titulo) else caminho
        for k, v in no.items():
            if k not in ("tap_action", "hold_action", "double_tap_action") and isinstance(v, (dict, list)):
                andar(v, sub, entidade if k in ("card", "cards", "elements") else "")

    for vista in config.get("views") or []:
        if isinstance(vista, dict):
            andar(vista, [_texto_ok(vista.get("title")) or str(vista.get("path") or "vista")], "")
    vistos: dict[str, Atalho] = {}
    for a in achados:
        vistos.setdefault(a.id, a)
    return list(vistos.values())


def vistas_das_entidades(config: dict[str, Any]) -> dict[str, list[str]]:
    """Em qual vista de cada painel cada entidade aparece (cards, linhas de entities, elementos)."""
    achadas: dict[str, list[str]] = {}

    def coletar(v: Any, vista: str) -> None:
        if isinstance(v, str) and ENTIDADE_ID.match(v):
            lista = achadas.setdefault(v, [])
            if vista not in lista:
                lista.append(vista)
        elif isinstance(v, list):
            for x in v:
                coletar(x, vista)
        elif isinstance(v, dict):
            andar(v, vista)

    def andar(no: Any, vista: str) -> None:
        if isinstance(no, list):
            for x in no:
                andar(x, vista)
        elif isinstance(no, dict):
            for k, v in no.items():
                if k in CHAVES_ENTIDADE:
                    coletar(v, vista)
                elif isinstance(v, (dict, list)):
                    andar(v, vista)

    for vista in config.get("views") or []:
        if isinstance(vista, dict):
            andar(vista, _texto_ok(vista.get("title")) or str(vista.get("path") or "vista"))
    return achadas


def receivers_dos_cartoes(config: Any) -> dict[str, float]:
    """Cartão com `receiver` (o do telão): o som sai por ele. Devolve receiver -> teto da barra (volume_max, padrão 0.6)."""
    achados: dict[str, float] = {}
    if isinstance(config, list):
        for x in config:
            achados.update(receivers_dos_cartoes(x))
    elif isinstance(config, dict):
        rc = config.get("receiver")
        if isinstance(rc, str) and ENTIDADE_ID.match(rc) and rc.startswith("media_player."):
            try:
                teto = float(config.get("volume_max") or 0.6)
            except (TypeError, ValueError):
                teto = 0.6
            achados[rc] = min(1.0, max(0.1, teto))
        for v in config.values():
            if isinstance(v, (dict, list)):
                achados.update(receivers_dos_cartoes(v))
    return achados


def _area_da_vista(vistas: list[str], areas: list[str]) -> str:
    for v in vistas:
        nv = normalizar(v)
        for a in areas:
            na = normalizar(a)
            if na and (na == nv or re.search(rf"\b{re.escape(na)}\b", nv) or re.search(rf"\b{re.escape(nv)}\b", na)):
                return a
    return ""


def _atalho(painel: str, caminho: list[str], card: dict[str, Any], acao: dict[str, Any], entidade: str,
            chave: str) -> Atalho | None:
    tipo = acao.get("action")
    if tipo in ("perform-action", "call-service"):
        alvo = str(acao.get("perform_action") or acao.get("service") or "")
        if "." not in alvo:
            return None
        dominio, servico = alvo.split(".", 1)
        dados = {**(acao.get("data") or acao.get("service_data") or {}), **(acao.get("target") or {})}
    elif tipo == "toggle" and "." in entidade:
        dominio, servico, dados = "homeassistant", "toggle", {"entity_id": entidade}
    else:
        return None
    if any("[[[" in json.dumps(v) or "{{" in json.dumps(v) for v in dados.values()):
        return None  # dado com template: não dá para repetir fora do painel
    nome = (_texto_ok(card.get("name")) or _texto_ok(card.get("label")) or _texto_ok(card.get("primary"))
            or _texto_ok(card.get("title")) or entidade or f"{dominio}.{servico}")
    if chave != "tap_action":
        nome += " (segurar)" if chave == "hold_action" else " (toque duplo)"
    onde = " › ".join([painel] + [c for c in caminho if c])
    chave_id = json.dumps([painel, dominio, servico, dados], sort_keys=True, ensure_ascii=False)
    aid = "a" + hashlib.sha1(chave_id.encode()).hexdigest()[:7]
    return Atalho(aid, nome, dominio, servico, dados, onde, _entidades_da_acao(dados) or ([entidade] if "." in entidade else []))


class MapaCasa:
    def __init__(self, ha: HACore, ws_factory: Callable[[], Any] | None, arquivo: Path | None = None) -> None:
        self.ha = ha
        self.ws_factory = ws_factory
        self.arquivo = arquivo  # cópia local do mapa (em /data: entra no backup do HA, nunca sai da casa)
        self.mapa = Mapa()

    # ───────────── leitura ─────────────
    async def atualizar(self, forcar: bool = False) -> Mapa:
        if not forcar and self.mapa.atualizado and time.monotonic() - self.mapa.atualizado < ATUALIZAR_A_CADA_S:
            return self.mapa
        if self.ws_factory is None:
            return self.mapa
        try:
            async with self.ws_factory() as ws:
                areas = await ws.call("config/area_registry/list")
                aparelhos = await ws.call("config/device_registry/list")
                registro = await ws.call("config/entity_registry/list")
                try:
                    completos = await ws.call("config/entity_registry/get_entries",
                                              entity_ids=[e["entity_id"] for e in registro])
                except Exception:  # noqa: BLE001 - versões antigas: sem apelidos de entidade
                    completos = {}
                try:
                    expostas = (await ws.call("homeassistant/expose_entity/list")).get("exposed_entities") or {}
                except Exception:  # noqa: BLE001
                    expostas = {}
                paineis = [{"url_path": None, "title": "Visão geral"}]
                try:
                    paineis += [p for p in await ws.call("lovelace/dashboards/list") if p.get("url_path")]
                except Exception:  # noqa: BLE001
                    pass
                configs = []
                for p in paineis:
                    try:
                        cfg = await ws.call("lovelace/config", url_path=p.get("url_path"))
                    except Exception:  # noqa: BLE001 - painel automático (sem config salva) ou sem permissão
                        continue
                    if isinstance(cfg, dict) and cfg.get("views"):
                        configs.append((str(p.get("title") or p.get("url_path") or "painel"), cfg))
            estados = await self.ha.estados()
        except Exception as e:  # noqa: BLE001 - mapa velho é melhor que nenhum
            log.warning("Não consegui atualizar o mapa da casa: %s", e)
            self.mapa.atualizado = time.monotonic() - ATUALIZAR_A_CADA_S + 60  # tenta de novo em 1 min, não a cada frase
            return self.mapa
        self.mapa = montar(areas, aparelhos, registro, completos, expostas, configs, estados)
        self._salvar()
        log.info("Mapa da casa: %d cômodos, %d entidades, %d botões de painel.", len(self.mapa.areas),
                 len(self.mapa.entidades), len(self.mapa.atalhos))
        return self.mapa

    def _salvar(self) -> None:
        if self.arquivo is None:
            return
        m = self.mapa
        dados = {
            "atualizado_em": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "comodos": m.areas,
            "entidades": [asdict(e) for e in m.entidades.values()],
            "botoes_dos_paineis": [asdict(a) for a in m.atalhos.values()],
            "cenas_do_walter": sorted(e for e in m.entidades if e.startswith("script.walter_")),
        }
        try:
            tmp = self.arquivo.with_suffix(".tmp")
            tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.arquivo)
        except OSError as e:
            log.warning("Não consegui salvar a cópia do mapa em %s: %s", self.arquivo, e)

    # ───────────── consulta ─────────────
    def buscar(self, texto: str, limite: int = 12) -> dict[str, Any]:
        termos = [t for t in normalizar(texto).split() if len(t) > 1 and t not in _VAZIAS]
        if not termos:
            return {"atalhos": [], "entidades": []}

        def nota(campos: list[str]) -> int:
            alvo = normalizar(" ".join(campos))
            return sum(2 if re.search(rf"\b{re.escape(t)}\b", alvo) else 1 for t in termos if t in alvo)

        alvo_texto = f" {normalizar(texto)} "
        comodos = {normalizar(a) for a in self.mapa.areas if normalizar(a) and f" {normalizar(a)} " in alvo_texto}
        if comodos:  # pediu um cômodo: lista tudo o que dá para controlar nele (para "deixa só os LEDs")
            limite = max(limite, 40)
        ents = sorted(((nota([e.nome, e.entity_id, e.area, e.aparelho, *e.apelidos])
                        + (3 if normalizar(e.area) in comodos and e.entity_id.split(".")[0] in CONTROLAVEIS else 0), e)
                       for e in self.mapa.entidades.values()), key=lambda x: -x[0])
        ats = sorted(((nota([a.nome, a.onde, a.area, a.dominio, a.servico, json.dumps(a.dados, ensure_ascii=False),
                             *[self.mapa.entidades[x].nome for x in a.entidades if x in self.mapa.entidades]]), a)
                      for a in self.mapa.atalhos.values()), key=lambda x: -x[0])
        return {"atalhos": [a.como_dict() for n, a in ats if n > 0][:limite],
                "entidades": [e.como_dict() for n, e in ents if n > 0][:limite]}

    def luzes(self, comodo: str = "") -> dict[str, Any]:
        """Luzes de um cômodo (ou da casa toda) separadas em LEDs e outras. Tomadas comuns ficam de fora."""
        alvo = normalizar(comodo)
        area = next((a for a in self.mapa.areas if normalizar(a) == alvo), None) or next(
            (a for a in self.mapa.areas if alvo and (alvo in normalizar(a) or normalizar(a) in alvo)), None)
        if alvo and area is None:
            return {"erro": f"Não achei o cômodo '{comodo}'. Cômodos: {', '.join(self.mapa.areas)}."}
        leds, outras, incertos, leds_fora, leds_sem = [], [], [], [], []
        for e in self.mapa.entidades.values():
            if not e.entity_id.startswith(("light.", "switch.")):
                continue
            item = {"entity_id": e.entity_id, "nome": e.nome, "estado": e.estado, "comodo": e.area or None}
            if e.aparelho and e.aparelho != e.nome:
                item["aparelho"] = e.aparelho
            if e.comodo_pelo_painel:
                item["comodo_pelo_painel"] = True
            if area is not None and e.area != area:
                if e.led:
                    (leds_sem if not e.area else leds_fora).append(item)
                continue
            texto = normalizar(f"{e.nome} {e.entity_id} {e.aparelho}")
            if e.led:
                leds.append(item)
            elif e.entity_id.startswith("light.") or INTERRUPTOR.search(texto):
                outras.append(item)
            elif not re.search(r"tomada|socket|plug|outlet", texto):
                incertos.append(item)
        r: dict[str, Any] = {"comodo": area or "casa toda", "leds": leds, "outras_luzes": outras}
        if incertos:
            r["outros_interruptores"] = incertos  # podem ser luz ou aparelho: não mexa sem ter certeza
        if leds_fora:
            r["leds_em_outros_comodos"] = leds_fora
        if leds_sem:
            r["leds_sem_comodo_no_ha"] = leds_sem
        return r

    def _preferidos_youtube(self) -> list[tuple[str, str, set[str]]]:
        """(descrição, cômodo, palavras dos nomes) de cada destino preferido: botão de YouTube no painel (na TV ou num
        script que liga tudo) ou script com YouTube no nome."""
        m, achados, vistos = self.mapa, [], set()

        def palavras(*textos: str) -> set[str]:
            return {w for x in textos for w in normalizar(x).split() if len(w) > 2 and w not in _GENERICAS}
        for a in m.atalhos.values():
            if not YOUTUBE.search(normalizar(f"{a.nome} {json.dumps(a.dados, ensure_ascii=False)}")):
                continue
            chave = tuple(sorted(a.entidades)) or (a.id,)
            if chave in vistos:
                continue
            vistos.add(chave)
            refs = [m.entidades[e] for e in a.entidades if e in m.entidades]
            area = a.area or next((r.area for r in refs if r.area), "")
            alvo = ", ".join(a.entidades) or f"{a.dominio}.{a.servico}"
            achados.append((f"o botão '{a.nome}' do painel '{a.onde}' (atalho {a.id}; {a.dominio}.{a.servico} {alvo})",
                            area, palavras(a.onde, *[f"{r.nome} {r.aparelho} {' '.join(r.apelidos)}" for r in refs])))
        for e in m.entidades.values():
            if e.entity_id.startswith("script.") and YOUTUBE.search(normalizar(f"{e.entity_id} {e.nome}")) \
                    and (e.entity_id,) not in vistos:
                achados.append((f"o script '{e.nome}' ({e.entity_id})", e.area, palavras(e.nome, *e.vistas)))
        return achados

    def decidir_youtube(self, texto: str, area_pedido: str = "") -> tuple[str, str] | None:
        """Pedido de vídeo/YouTube sem lugar: escolhe o destino sem depender do modelo. Devolve (descrição, cômodo)
        quando há um só preferido (ou um só no cômodo do pedido); None se a pessoa citou um lugar ou ficou ambíguo."""
        d = self._destinos_youtube(texto, area_pedido)
        return d[0] if len(d) == 1 else None

    def telas_youtube(self, texto: str, area_pedido: str = "") -> list[str]:
        """Duas telas ou mais servem para o pedido (a TV do cômodo e o script do telão): as descrições delas."""
        d = self._destinos_youtube(texto, area_pedido)
        return [x for x, _ in d] if len(d) > 1 else []

    def _destinos_youtube(self, texto: str, area_pedido: str) -> list[tuple[str, str]]:
        t = normalizar(texto)
        if not VIDEO.search(t):
            return []
        preferidos = self._preferidos_youtube()
        if not preferidos:
            return []
        # citou um lugar ou aparelho (nome de cômodo ou de qualquer TV com YouTube)? quem decide é o modelo
        tvs = [e for e in self.mapa.entidades.values() if e.entity_id.startswith("media_player.")]
        nomes = {w for e in tvs for w in normalizar(f"{e.nome} {e.aparelho} {' '.join(e.apelidos)}").split()
                 if len(w) > 2 and w not in _GENERICAS}
        nomes |= {w for _, _, ws in preferidos for w in ws}
        nomes |= {w for a in self.mapa.areas for w in normalizar(a).split() if len(w) > 2}
        if any(re.search(rf"\b{re.escape(w)}\b", t) for w in nomes):
            return []
        preferidos.sort(key=lambda p: "media_player." in p[0])  # botão/script que liga o aparelho vem primeiro
        areas = {area for _, area, _ in preferidos}
        if len(preferidos) == 1 or len(areas) == 1:
            return [preferidos[0][:2]]
        no_comodo = [p for p in preferidos if area_pedido and p[1] == area_pedido]
        if not no_comodo:
            return []
        # 16/12: "show aí no YouTube" na Diretoria foi para a TV LG desligada; o script do telão não tem cômodo e
        # também serve ali. Com as duas, quem decide é qual está ligada
        return [no_comodo[0][:2]] + [p[:2] for p in preferidos if not p[1]]

    def barra_volume(self, area: str = "") -> Entidade | None:
        """Barra de volume que está num painel: a do cômodo, ou a única. O receiver de um cartão (o do telão) vem antes:
        é ele que o cartão mexe; a barra antiga do Fire TV fica fora de sincronia com o som de verdade."""
        receivers = [e for e in self.mapa.entidades.values() if "volume_max_painel" in e.extra]
        no_comodo = [e for e in receivers if area and e.area == area]
        if len(no_comodo) == 1 or (len(receivers) == 1 and not area):
            return (no_comodo or receivers)[0]
        barras = [e for e in self.mapa.entidades.values()
                  if e.entity_id.split(".")[0] in ("input_number", "number") and e.vistas
                  and "volume" in normalizar(f"{e.entity_id} {e.nome}") and "max" in e.extra]
        no_comodo = [e for e in barras if area and e.area == area]
        if len(no_comodo) == 1:
            return no_comodo[0]
        return barras[0] if len(barras) == 1 and not no_comodo else None

    @staticmethod
    def delta_volume(texto: str) -> int | None:
        """'Aumenta o volume 5%' / 'baixa o som em 10 pontos': quantos pontos mudar (positivo ou negativo). None se não é
        pedido relativo com número ('aumenta pra 50%' é valor final)."""
        t = normalizar(texto)
        sobe, desce = SUBIR.search(t), BAIXAR.search(t)
        n = NUMERO_VOLUME.search(t)
        if not PEDIDO_VOLUME.search(t) or not (sobe or desce) or n is None or VALOR_FINAL.search(t):
            return None
        return int(n.group(1)) if sobe else -int(n.group(1))

    def decidir_volume(self, texto: str, area: str = "") -> tuple[str, float, int] | None:
        """'Volume médio/baixinho/alto' ou 'volume N por cento': (barra, valor, percentual). None sem barra ou sem nível,
        e None no pedido relativo com número (quem trata é delta_volume)."""
        t = normalizar(texto)
        if not PEDIDO_VOLUME.search(t) or self.delta_volume(texto) is not None:
            return None
        n = re.search(r"\b(\d{1,3})\s*(%|por cento)", t)
        pct = int(n.group(1)) if n else (None if VOLUME_RELATIVO.search(t) else
                                         next((p for r, p in NIVEIS_VOLUME if re.search(r, t)), None))
        barra = self.barra_volume(area) if pct is not None else None
        if barra is None:
            return None
        if barra.entity_id.startswith("media_player."):  # receiver: 0 a 1, nunca acima do teto do cartão
            valor = round(min(pct / 100, barra.extra["volume_max_painel"]), 2)
            return barra.entity_id, valor, round(valor * 100)  # o que fica: "volume 80%" com teto de 60 dizia 80 (22/12)
        lo, hi = float(barra.extra.get("min", 0)), float(barra.extra["max"])
        passo = float(barra.extra.get("step") or 1)
        valor = lo + round((hi - lo) * min(pct, 100) / 100 / passo) * passo
        return barra.entity_id, (int(valor) if valor == int(valor) else round(valor, 2)), min(pct, 100)

    def receiver_do_pedido(self, texto: str, area: str = "") -> Entidade | None:
        """Pedido de volume sem nível ("abaixa um pouco o som") onde o som é o receiver de um cartão: é nele que se mexe."""
        if not re.search(r"\bvolume\b|\bsom\b", normalizar(texto)):
            return None
        b = self.barra_volume(area)
        return b if b is not None and b.entity_id.startswith("media_player.") else None

    def comodo_citado(self, texto: str) -> str:
        t = normalizar(texto)
        return next((a for a in self.mapa.areas if normalizar(a) and re.search(rf"\b{re.escape(normalizar(a))}\b", t)), "")

    def onde_tem_youtube(self) -> list[str]:
        """Aparelhos que abrem o YouTube: por botão de painel (adb/serviço com 'youtube') ou pela lista de fontes."""
        m = self.mapa
        botao: dict[str, str] = {}
        fonte: dict[str, str] = {}
        outros: dict[str, str] = {}  # botão de YouTube que chama script/cena (ex.: liga o telão e abre o YouTube)
        for a in m.atalhos.values():
            if YOUTUBE.search(normalizar(f"{a.nome} {json.dumps(a.dados, ensure_ascii=False)}")):
                tvs = [e for e in a.entidades if e.startswith("media_player.") and e in m.entidades]
                for e in tvs:
                    botao.setdefault(e, a.onde)
                if not tvs:
                    alvo = ", ".join(a.entidades) or f"{a.dominio}.{a.servico}"
                    outros.setdefault(alvo, f"botão '{a.nome}' no painel '{a.onde}'{' — ' + a.area if a.area else ''}; "
                                            f"atalho {a.id}; chama {a.dominio}.{a.servico} {alvo} (preferido)")
        for e in m.entidades.values():
            if e.entity_id.startswith("script.") and YOUTUBE.search(normalizar(f"{e.entity_id} {e.nome}")) \
                    and e.entity_id not in outros:
                outros[e.entity_id] = (f"script '{e.nome}'{' — ' + e.area if e.area else ''}; {e.entity_id} "
                                       "(preferido; liga o que for preciso e abre o YouTube)")
        for e in m.entidades.values():
            if e.extra.get("youtube_na_fonte") and e.entity_id not in botao:
                fonte[e.entity_id] = str(e.extra["youtube_na_fonte"])

        def nome(eid: str) -> str:
            x = m.entidades[eid]
            outros = [n for n in (*x.apelidos, x.aparelho) if n and n != x.nome]
            return x.nome + (f" (também: {', '.join(dict.fromkeys(outros))})" if outros else "")
        linhas = [f"{nome(e)} — {m.entidades[e].area or 'sem cômodo'}; {e}; botão de YouTube no painel "
                  f"'{onde}' (preferido)" for e, onde in sorted(botao.items())]
        linhas += [txt for _, txt in sorted(outros.items())]
        linhas += [f"{nome(e)} — {m.entidades[e].area or 'sem cômodo'}; {e}; só pela fonte {f}"
                   for e, f in sorted(fonte.items())]
        return linhas

    def resumo(self) -> str:
        """Resumo compacto para o contexto: por cômodo, aparelhos controláveis e botões dos painéis."""
        m = self.mapa
        if not m.entidades and not m.atalhos:
            return ""
        por_area: dict[str, list[str]] = {}
        for e in m.entidades.values():
            if e.entity_id.split(".")[0] in CONTROLAVEIS:
                txt = e.nome + (f" (também: {', '.join(e.apelidos)})" if e.apelidos else "")
                por_area.setdefault(e.area or "Sem cômodo", []).append(txt)
        botoes: dict[str, list[str]] = {}
        for a in m.atalhos.values():
            botoes.setdefault(a.area or "Sem cômodo", []).append(a.nome)
        linhas = ["Mapa da casa (use mapa_buscar para detalhes e ids):"]
        for area in sorted(set(por_area) | set(botoes), key=lambda x: (x == "Sem cômodo", x)):
            partes = []
            if por_area.get(area):
                partes.append("; ".join(sorted(set(por_area[area]))))
            if botoes.get(area):
                partes.append("botões do painel: " + ", ".join(sorted(set(botoes[area]))))
            linhas.append(f"- {area}: " + " | ".join(partes))
        youtube = self.onde_tem_youtube()
        if youtube:
            linhas.insert(1, "- Onde tem YouTube: " + "; ".join(youtube))
        texto = "\n".join(linhas)
        return texto if len(texto) <= MAX_RESUMO else texto[:MAX_RESUMO].rsplit("\n", 1)[0] + "\n- (mais itens: use mapa_buscar)"

    # ───────────── segurança ─────────────
    def checar(self, dominio: str, servico: str, dados: dict[str, Any], livre: bool,
               adb_dos_paineis: set[str] | None = None, botao: str = "") -> tuple[str, str]:
        """('ok'|'confirmar'|'negado', motivo). botao: o nome do botão do painel, se veio de um."""
        if dominio in BLOQUEADOS or (dominio == "homeassistant" and servico not in SERVICOS_HOMEASSISTANT):
            return "negado", f"{dominio}.{servico} é um serviço de sistema; o Walter não aciona."
        if livre and dominio not in DOMINIOS_LIVRES:
            return "negado", f"O domínio {dominio} não pode ser chamado direto. Procure um botão do painel (mapa_buscar)."
        if dominio == "androidtv":
            if servico != "adb_command":
                return "negado", "Na TV, só comandos adb (androidtv.adb_command)."
            cmd = str(dados.get("command", "")).strip()
            if not (cmd in (adb_dos_paineis or set()) or ADB_TECLAS.match(cmd) or ADB_KEYEVENT.match(cmd)
                    or ADB_APP.match(cmd) or ADB_LINK.match(cmd)):
                return "negado", ("Comando adb fora da lista permitida. Use teclas (HOME, BACK, VOLUME_UP...), "
                                  "'monkey -p <pacote> -c android.intent.category.LAUNCHER 1' ou "
                                  "'am start -a android.intent.action.VIEW -d https://www.youtube.com/results?"
                                  "search_query=palavra+palavra'.")
        ents, largos = alvos_da_acao(dados)
        if livre and largos:
            # 22/12: "abrir tudo da área" levava o portão junto sem o nome dele aparecer em lugar nenhum
            return "negado", ("Área, aparelho, andar, etiqueta ou \"all\" não valem aqui: diga o entity_id de cada "
                              "aparelho (use mapa_buscar).")
        if livre:
            faltando = [e for e in ents if e not in self.mapa.entidades]
            if faltando and self.mapa.entidades:
                return "negado", f"Não existe no Home Assistant: {', '.join(faltando)}. Use mapa_buscar."
        if dominio in SENSIVEIS_DOMINIOS:
            return "confirmar", "fechadura ou alarme"
        if largos and dominio in ("cover", "homeassistant"):
            return "confirmar", "portão, porta, fechadura ou alarme"
        scripts = scripts_da_acao(dominio, servico, ents)
        from .rapido import abre_ou_fecha_lugar  # aqui dentro porque o rapido importa este módulo
        for e in dict.fromkeys(ents + scripts):
            info = self.mapa.entidades.get(e)
            # pelo nome também, e a cena igual ao script (22/12): "Abrir loja" é o script.ligar_loja
            if (e in scripts or e.startswith("scene.")) and any(map(abre_ou_fecha_lugar, (
                    e.partition(".")[2], *([info.nome, *info.apelidos] if info else ()), botao))):
                return "confirmar", LUGAR_INTEIRO
            if e_porta(e, info.classe if info else "", *([info.nome, *info.apelidos] if info else ()), botao):
                return "confirmar", "portão, porta, fechadura ou alarme"
        return "ok", ""

    def pacote_youtube(self, entity_id: str) -> str:
        """App do YouTube nesse aparelho: o do botão de painel que abre o YouTube nele; senão o da Fire TV, se for uma."""
        for a in self.mapa.atalhos.values():
            if entity_id in a.entidades and a.dominio == "androidtv":
                achado = PACOTE_YOUTUBE.search(" " + str(a.dados.get("command", "")))
                if achado:
                    return achado.group(1)
        info = self.mapa.entidades.get(entity_id)
        if "fire" in normalizar(f"{entity_id} {info.nome if info else ''} {info.aparelho if info else ''}"):
            return PACOTE_YOUTUBE_FIRETV
        return ""

    def botao_controle(self, tv: str, tecla: str) -> Atalho | None:
        """Botão do controle remoto do painel para essa TV: tecla 'ok' (centro/confirmar) ou 'play' (play/pause).
        Procura pelo comando (adb ou remote) e pelo nome; prefere o botão que mira a própria TV, depois o da mesma
        vista do painel do botão de YouTube dela, depois o do mesmo cômodo."""
        m = self.mapa
        info = m.entidades.get(tv)
        area = info.area if info else ""
        raizes = {" › ".join(a.onde.split(" › ")[:2]) for a in m.atalhos.values()
                  if tv in a.entidades and YOUTUBE.search(normalizar(f"{a.nome} {json.dumps(a.dados)}"))}
        melhor, nota_melhor = None, 0
        for a in m.atalhos.values():
            if a.dominio not in ("androidtv", "remote", "media_player", "button", "script"):
                continue
            cmd = a.dados.get("command")
            cmd = " ".join(cmd) if isinstance(cmd, list) else str(cmd or "")
            if a.dominio == "media_player":
                cmd = a.servico
            nome = normalizar(a.nome)
            if tecla == "ok":
                bate = bool(TECLA_OK.search(cmd)) or nome in ("ok", "●", "confirmar", "selecionar", "enter", "center")
            else:
                bate = bool(TECLA_PLAY.search(cmd)) or bool(re.fullmatch(r"play ?/? ?pause|play|pausar|play pause", nome))
            if not bate:
                continue
            nota = (3 if tv in a.entidades else 0) + (2 if " › ".join(a.onde.split(" › ")[:2]) in raizes else 0) \
                + (1 if area and a.area == area else 0)
            if nota > nota_melhor:
                melhor, nota_melhor = a, nota
        return melhor

    def tv_do_youtube(self, perto_de: list[str]) -> str:
        """TV que abre o YouTube perto destas entidades (ex.: o script do telão): mesmo cômodo ou mesma vista do painel;
        com mais de uma, a que tem app de YouTube conhecido (botão no painel ou Fire TV). '' = não sei qual."""
        m = self.mapa
        refs = [m.entidades[e] for e in perto_de if e in m.entidades]
        areas = {r.area for r in refs if r.area}
        vistas = {v for r in refs for v in r.vistas}
        tvs = [e for e in m.entidades.values() if e.entity_id.startswith("media_player.")
               and ((e.area and e.area in areas) or (vistas & set(e.vistas)))]
        com_app = [e.entity_id for e in tvs if self.pacote_youtube(e.entity_id)]
        if len(com_app) == 1:
            return com_app[0]
        return tvs[0].entity_id if len(tvs) == 1 else ""

    def adb_dos_paineis(self) -> set[str]:
        return {str(a.dados.get("command")) for a in self.mapa.atalhos.values()
                if a.dominio == "androidtv" and a.servico == "adb_command" and a.dados.get("command")}


_VAZIAS = {"o", "a", "os", "as", "de", "do", "da", "dos", "das", "no", "na", "nos", "nas", "meu", "minha", "um",
           "uma", "e", "em", "pra", "para", "por", "liga", "ligar", "desliga", "desligar", "coloca", "poe", "abre",
           "abrir", "aumenta", "diminui", "abaixa", "sobe"}


def _extra(eid: str, at: dict[str, Any]) -> dict[str, Any]:
    dom = eid.split(".")[0]
    if dom in ("input_number", "number"):
        return {k: at[k] for k in ("min", "max", "step", "unit_of_measurement") if at.get(k) is not None}
    if dom == "media_player":
        extra: dict[str, Any] = {}
        if at.get("volume_level") is not None:
            extra["volume_level"] = at["volume_level"]
        fontes = [str(s) for s in at.get("source_list") or [] if isinstance(s, str)]
        apps = [s for s in fontes if YOUTUBE.search(normalizar(s))]
        if apps:
            extra["youtube_na_fonte"] = apps[0]  # dá para abrir com media_player.select_source
        return extra
    return {}


def montar(areas: list[dict[str, Any]], aparelhos: list[dict[str, Any]], registro: list[dict[str, Any]],
           completos: dict[str, Any], expostas: dict[str, Any], configs: list[tuple[str, dict[str, Any]]],
           estados: list[dict[str, Any]]) -> Mapa:
    nome_area = {a["area_id"]: str(a.get("name") or a["area_id"]) for a in areas if a.get("area_id")}
    disp = {d["id"]: d for d in aparelhos if d.get("id")}
    est = {e["entity_id"]: e for e in estados if e.get("entity_id")}
    m = Mapa(areas=sorted(nome_area.values()), atualizado=time.monotonic())
    vistos = set()
    for r in registro:
        eid = r.get("entity_id")
        if not eid or r.get("disabled_by") or r.get("hidden_by") or r.get("entity_category"):
            continue
        vistos.add(eid)
        d = disp.get(r.get("device_id") or "") or {}
        area = nome_area.get(r.get("area_id") or d.get("area_id") or "", "")
        at = (est.get(eid) or {}).get("attributes") or {}
        completo = (completos.get(eid) or {}) if isinstance(completos, dict) else {}
        nome = str(at.get("friendly_name") or r.get("name") or r.get("original_name") or eid)
        m.entidades[eid] = Entidade(
            eid, nome, area, str(d.get("name_by_user") or d.get("name") or ""),
            [str(x) for x in (completo.get("aliases") or []) if x], str((est.get(eid) or {}).get("state", "")),
            bool((expostas.get(eid) or {}).get("conversation")), str(at.get("device_class") or ""), _extra(eid, at))
        m.entidades[eid].mudou = str((est.get(eid) or {}).get("last_changed") or "")
    for eid, e in est.items():  # entidades sem registro (YAML antigo): só pelo estado
        if eid not in vistos and eid.split(".")[0] in CONTROLAVEIS:
            at = e.get("attributes") or {}
            m.entidades[eid] = Entidade(eid, str(at.get("friendly_name") or eid), "", "", [], str(e.get("state", "")),
                                        bool((expostas.get(eid) or {}).get("conversation")),
                                        str(at.get("device_class") or ""), _extra(eid, at))
    for _painel, cfg in configs:
        for eid, vistas in vistas_das_entidades(cfg).items():
            if eid in m.entidades:
                m.entidades[eid].vistas += [v for v in vistas if v not in m.entidades[eid].vistas]
        for rc, teto in receivers_dos_cartoes(cfg).items():
            if rc in m.entidades:
                m.entidades[rc].extra["volume_max_painel"] = teto
    for e in m.entidades.values():  # sem cômodo no HA: usa o da vista do painel, se a vista tiver nome de cômodo
        if not e.area and e.vistas:
            e.area = _area_da_vista(e.vistas, m.areas)
            e.comodo_pelo_painel = bool(e.area)
    for painel, cfg in configs:
        for a in extrair_atalhos(painel, cfg):
            a.area = next((m.entidades[x].area for x in a.entidades if x in m.entidades and m.entidades[x].area),
                          "") or _area_da_vista(a.onde.split(" › ")[1:], m.areas)
            m.atalhos[a.id] = a
    return m
