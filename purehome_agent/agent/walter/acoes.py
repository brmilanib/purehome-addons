"""Sequência de ações do Walter e gravação como cena (script do Home Assistant).

Um pedido como "liga o painel, põe o show no YouTube em volume médio e deixa só os LEDs" vira uma lista de passos
(serviço + entidade), checados pelo mapa da casa (mesma segurança do servico_chamar) e executados em ordem.

Aparelho atrás de tomada: com a tomada desligada, integrações como a androidtv ficam indisponíveis e não reconectam
sozinhas logo depois de ligar. Antes de um passo cuja entidade está `unavailable`, o Walter espera o aparelho subir
(até ESPERA_LIGAR_S) e depois recarrega a integração da entidade (homeassistant.reload_config_entry) até RECARGAS
vezes, esperando ESPERA_RECARGA_S a cada vez. Se algum alvo já está indisponível no começo, a sequência roda em
segundo plano (pode passar de 1 minuto, mais que o tempo de uma resposta de voz) e o Walter avisa a pessoa.

Com o sim da pessoa (e só para administradores do HA), a última sequência vira um script `script.walter_<nome>`,
com a mesma espera embutida, rótulo "Walter" e exposto ao Assist.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

from .ha import HAErro
from .mapa import YOUTUBE_SEM_APP, MapaCasa, normalizar

log = logging.getLogger("purehome.walter")

ESPERA_LIGAR_S = 25.0
RECARGAS = 6
ESPERA_RECARGA_S = 15.0
CONSULTA_S = 2.5
MAX_PASSOS = 20
MAX_ESPERA_PASSO_S = 30.0
ESPERA_CURTA_S = 10.0
CONFERIR_APP_S = 5.0      # depois de abrir um link na TV, espera isto e confere qual app está na tela
COMANDO_FOCO = "dumpsys window | grep mCurrentFocus"     # esperas somadas acima disto também vão para segundo plano
ROTULO = "Walter"
LIGA = frozenset({"turn_on", "toggle"})
TOMADA = re.compile(r"tomada|socket|plug|outlet|energia|power|rele|relay")
ENTIDADE_OK = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")


@dataclass
class Passo:
    dominio: str
    servico: str
    dados: dict[str, Any]
    rotulo: str

    @property
    def entidades(self) -> list[str]:
        ent = self.dados.get("entity_id")
        lista = ent if isinstance(ent, list) else [ent] if ent else []
        return [str(e) for e in lista if isinstance(e, str) and ENTIDADE_OK.match(e)]

    @property
    def espera(self) -> float:
        return float(self.dados.get("segundos", 0)) if self.dominio == "esperar" else 0.0

    def como_dict(self) -> dict[str, Any]:
        return {"dominio": self.dominio, "servico": self.servico, "dados": self.dados}


@dataclass
class Execucao:
    passos: list[Passo]
    feitos: int = 0
    precisou_ligar: set[str] = field(default_factory=set)   # entidades que estavam indisponíveis e voltaram
    erro: str = ""
    terminou: bool = False
    em_fundo: bool = False
    falhas: list[str] = field(default_factory=list)       # passos que rodaram mas não deram o resultado esperado
    confirmados: list[str] = field(default_factory=list)  # o que foi conferido de verdade (ex.: YouTube na tela)
    relatado: bool = False      # o resultado do segundo plano já entrou no contexto da conversa


class Acoes:
    def __init__(self, mapa: MapaCasa) -> None:
        self.mapa = mapa
        self.ha = mapa.ha
        self._tarefas: set[asyncio.Task[Any]] = set()

    # ───────────── montar e checar ─────────────
    def montar(self, brutos: list[dict[str, Any]]) -> tuple[list[Passo], list[str]]:
        """Converte os passos do modelo. Devolve (passos, motivos de confirmação). Levanta ValueError se negado."""
        if not brutos:
            raise ValueError("Nenhum passo. Monte a lista de ações (serviço + entidade, ou id de atalho).")
        if len(brutos) > MAX_PASSOS:
            raise ValueError(f"No máximo {MAX_PASSOS} passos por vez.")
        passos, confirmar = [], []
        adb = self.mapa.adb_dos_paineis()
        for i, b in enumerate(brutos, 1):
            atalho_id = str(b.get("atalho_id") or "").strip()
            if atalho_id:
                at = self.mapa.mapa.atalhos.get(atalho_id)
                if at is None:
                    raise ValueError(f"Passo {i}: atalho não encontrado. Use mapa_buscar para achar o id certo.")
                p, livre = Passo(at.dominio, at.servico, dict(at.dados), f"o botão '{at.nome}'"), False
            else:
                dominio, servico = str(b.get("dominio", "")).strip(), str(b.get("servico", "")).strip()
                try:
                    dados = json.loads(str(b.get("dados_json") or "{}"))
                except ValueError as e:
                    raise ValueError(f"Passo {i}: dados_json não é um JSON válido.") from e
                if not isinstance(dados, dict):
                    raise ValueError(f"Passo {i}: dados_json precisa ser um objeto JSON.")
                if dominio == "esperar":
                    seg = dados.get("segundos", b.get("segundos", 0))
                    try:
                        seg = float(seg)
                    except (TypeError, ValueError) as e:
                        raise ValueError(f"Passo {i}: esperar precisa de segundos.") from e
                    if not 0 < seg <= MAX_ESPERA_PASSO_S:
                        raise ValueError(f"Passo {i}: espera de até {MAX_ESPERA_PASSO_S:g} segundos.")
                    passos.append(Passo("esperar", "", {"segundos": seg}, f"esperar {seg:g} s"))
                    continue
                if str(b.get("entity_id") or "").strip():
                    dados["entity_id"] = str(b["entity_id"]).strip()
                p, livre = Passo(dominio, servico, dados, f"{dominio}.{servico}"), True
            self._com_app(p)
            veredito, motivo = self.mapa.checar(p.dominio, p.servico, p.dados, livre, adb)
            if veredito == "negado":
                raise ValueError(f"Passo {i}: {motivo}")
            if veredito == "confirmar":
                confirmar.append(motivo)
            passos.append(p)
        return passos, confirmar

    def _com_app(self, p: Passo) -> None:
        """Link do YouTube sem o app: põe o pacote do YouTube daquela TV no fim (senão aparece "Abrir com")."""
        cmd = str(p.dados.get("command", "")).strip()
        if p.dominio != "androidtv" or p.servico != "adb_command" or not YOUTUBE_SEM_APP.match(cmd):
            return
        pacote = next((x for x in (self.mapa.pacote_youtube(e) for e in p.entidades) if x), "")
        if pacote:
            p.dados["command"] = f"{cmd} {pacote}"

    @staticmethod
    def _abre_youtube(p: Passo) -> str:
        cmd = str(p.dados.get("command", ""))
        if p.dominio == "androidtv" and cmd.startswith("am start") and "youtu" in cmd:
            partes = cmd.split()
            return partes[-1].split("/")[0] if not partes[-1].startswith("https://") else "youtube"
        return ""

    async def conferir_app(self, entity_id: str, app: str) -> tuple[bool | None, str]:
        """Pergunta à TV qual janela está na frente. (True, ...) = o app abriu; (False, motivo); (None, ...) = não deu
        para saber (integração sem adb_response)."""
        await asyncio.sleep(CONFERIR_APP_S)
        try:
            await self.ha.servico("androidtv", "adb_command", {"entity_id": entity_id, "command": COMANDO_FOCO})
            st = await self.ha.estado(entity_id) or {}
        except HAErro as e:
            return None, f"não consegui conferir a tela ({e})"
        foco = str((st.get("attributes") or {}).get("adb_response") or "")
        if not foco:
            return None, "a TV não respondeu qual app está na tela"
        if "ResolverActivity" in foco or "ChooserActivity" in foco:
            return False, "a TV ficou na tela 'Abrir com' em vez de abrir o YouTube"
        if app.lower() in foco.lower() or "youtube" in foco.lower():
            return True, "YouTube aberto na TV"
        return False, f"o YouTube não ficou na tela (na frente: {foco.strip()[-80:]})"

    # ───────────── executar ─────────────
    async def _indisponivel(self, entity_id: str) -> bool:
        st = await self.ha.estado(entity_id)
        return st is not None and st.get("state") == "unavailable"

    async def _esperar_voltar(self, entity_id: str, ate_s: float) -> bool:
        fim = time.monotonic() + ate_s
        while time.monotonic() < fim:
            await asyncio.sleep(CONSULTA_S)
            if not await self._indisponivel(entity_id):
                return True
        return not await self._indisponivel(entity_id)

    async def preparar(self, entity_id: str) -> bool | None:
        """None = já estava disponível; True = estava indisponível e voltou; False = não voltou."""
        if not await self._indisponivel(entity_id):
            return None
        log.info("Walter: %s indisponível; esperando o aparelho ligar.", entity_id)
        if await self._esperar_voltar(entity_id, ESPERA_LIGAR_S):
            return True
        for n in range(RECARGAS):
            try:
                await self.ha.servico("homeassistant", "reload_config_entry", {"entity_id": entity_id})
            except HAErro as e:
                log.warning("Walter: recarregar a integração de %s falhou: %s", entity_id, e)
            if await self._esperar_voltar(entity_id, ESPERA_RECARGA_S):
                log.info("Walter: %s voltou depois de %d recarga(s).", entity_id, n + 1)
                return True
        return False

    async def executar(self, ex: Execucao) -> Execucao:
        try:
            for p in ex.passos:
                if p.dominio == "esperar":
                    await asyncio.sleep(p.espera)
                    ex.feitos += 1
                    continue
                for e in p.entidades:
                    voltou = await self.preparar(e)
                    if voltou is False:
                        ex.erro = f"{e} não ligou (continua indisponível no Home Assistant)"
                        return ex
                    if voltou:
                        ex.precisou_ligar.add(e)
                await self.ha.servico(p.dominio, p.servico, p.dados)
                ex.feitos += 1
                log.info("Walter acionou %s (%s.%s)", p.rotulo, p.dominio, p.servico)
                app = self._abre_youtube(p)
                if app and p.entidades:
                    ok, motivo = await self.conferir_app(p.entidades[0], app)
                    log.info("Walter conferiu a tela de %s: %s", p.entidades[0], motivo)
                    (ex.confirmados if ok else ex.falhas).append(motivo)
        except HAErro as e:
            ex.erro = str(e)
        finally:
            ex.terminou = True
            if ex.erro:
                log.warning("Walter: sequência parou no passo %d de %d: %s", ex.feitos + 1, len(ex.passos), ex.erro)
            elif ex.em_fundo:
                log.info("Walter: sequência em segundo plano concluída (%d passos).", ex.feitos)
            if (ex.erro or ex.falhas) and ex.em_fundo:
                await self._avisar_falha(ex)
        return ex

    @staticmethod
    def relatorio(ex: Execucao) -> str:
        if ex.erro:
            texto = f"Parei no passo {ex.feitos + 1} de {len(ex.passos)} ({ex.erro})."
        else:
            texto = f"Fiz os {ex.feitos} passos."
        if ex.falhas:
            texto += " Mas: " + "; ".join(ex.falhas) + "."
        if ex.confirmados:
            texto += " Conferido: " + "; ".join(ex.confirmados) + "."
        return texto

    async def _avisar_falha(self, ex: Execucao) -> None:
        try:
            await self.ha.servico("persistent_notification", "create", {
                "title": "Walter", "notification_id": "walter_sequencia",
                "message": self.relatorio(ex)})
        except HAErro:
            pass

    async def precisa_segundo_plano(self, ex: Execucao) -> bool:
        """Marca em ex.precisou_ligar os alvos já indisponíveis (a cena gravada espera por eles) e diz se a
        sequência deve rodar em segundo plano."""
        demorada = sum(p.espera for p in ex.passos) > ESPERA_CURTA_S
        for e in sorted({e for p in ex.passos for e in p.entidades}):
            try:
                if await self._indisponivel(e):
                    ex.precisou_ligar.add(e)
            except HAErro:
                demorada = True
        return demorada or bool(ex.precisou_ligar)

    @staticmethod
    def _liga_algo(p: Passo) -> bool:
        return p.rotulo.startswith("o botão") or p.dominio in ("script", "scene") or (
            p.servico in LIGA and p.dominio in ("switch", "light", "input_boolean", "remote", "media_player",
                                                "homeassistant", "button", "input_button"))

    async def sem_quem_ligue(self, ex: Execucao) -> str:
        """Alvo indisponível (aparelho desligado na tomada) sem nenhum passo antes que ligue algo: em vez de esperar
        2 minutos à toa, devolve ao modelo as tomadas, scripts e botões que podem ligar o aparelho. '' = pode seguir."""
        faltando = []
        for i, p in enumerate(ex.passos):
            if any(self._liga_algo(q) for q in ex.passos[:i]):
                break
            for e in p.entidades:
                try:
                    if await self._indisponivel(e) and e not in faltando:
                        faltando.append(e)
                except HAErro:
                    pass
        if not faltando:
            return ""
        m = self.mapa.mapa
        linhas = []
        for e in faltando:
            info = m.entidades.get(e)
            area = info.area if info else ""
            palavras = {w for w in normalizar(f"{info.nome if info else ''} {info.aparelho if info else ''} "
                                              f"{e.split('.', 1)[1]}").split() if len(w) > 2}
            cands = []
            for x in m.entidades.values():
                dom = x.entity_id.split(".")[0]
                nome_x = normalizar(f"{x.nome} {x.entity_id} {x.aparelho}")
                parecido = bool(palavras & set(nome_x.split()))
                mesmo = bool(area) and x.area == area
                if dom == "switch" and (mesmo or parecido or TOMADA.search(nome_x)) and x.estado != "on":
                    cands.append(f"{x.entity_id} ({x.nome}, {x.estado or '?'}{', ' + x.area if x.area else ''})")
                elif dom in ("script", "scene") and (mesmo or parecido):
                    cands.append(f"{x.entity_id} ({x.nome})")
            for a in m.atalhos.values():
                if (area and a.area == area) or palavras & set(normalizar(a.nome).split()):
                    cands.append(f"atalho {a.id} ({a.nome}: {a.dominio}.{a.servico})")
            linhas.append(f"- {e} ({info.nome if info else e}{', ' + area if area else ''}) está indisponível. "
                          "Pode ligar: " + ("; ".join(cands[:15]) if cands else "nada óbvio no mapa; use mapa_buscar"))
        return ("Nada foi feito: aparelho desligado e nenhum passo antes liga ele (provavelmente está numa tomada "
                "inteligente desligada ou tem um script/botão que liga). Monte de novo pondo primeiro o passo que liga "
                "(tomada, script ou botão do painel); o add-on espera o aparelho voltar.\n" + "\n".join(linhas))

    def em_segundo_plano(self, ex: Execucao) -> None:
        ex.em_fundo = True
        t = asyncio.create_task(self.executar(ex))
        self._tarefas.add(t)
        t.add_done_callback(self._tarefas.discard)

    # ───────────── gravar como cena ─────────────
    @staticmethod
    def object_id(nome: str) -> str:
        base = re.sub(r"[^a-z0-9]+", "_", normalizar(nome)).strip("_")[:40]
        if not base:
            raise ValueError("Falta o nome da cena.")
        return f"walter_{base}"

    @staticmethod
    def _bloco_espera(entity_id: str) -> list[dict[str, Any]]:
        """O mesmo cuidado da execução, em YAML do HA: espera ligar e recarrega a integração se não voltar."""
        indisponivel = f"{{{{ is_state('{entity_id}', 'unavailable') }}}}"
        return [
            {"wait_template": f"{{{{ not is_state('{entity_id}', 'unavailable') }}}}",
             "timeout": int(ESPERA_LIGAR_S), "continue_on_timeout": True},
            {"repeat": {
                "while": [{"condition": "template", "value_template": indisponivel},
                          {"condition": "template", "value_template": f"{{{{ repeat.index <= {RECARGAS} }}}}"}],
                "sequence": [
                    {"action": "homeassistant.reload_config_entry", "target": {"entity_id": entity_id},
                     "continue_on_error": True},
                    {"wait_template": f"{{{{ not is_state('{entity_id}', 'unavailable') }}}}",
                     "timeout": int(ESPERA_RECARGA_S), "continue_on_timeout": True},
                ],
            }},
        ]

    def script(self, nome: str, ex: Execucao) -> dict[str, Any]:
        sequencia: list[dict[str, Any]] = []
        preparadas: set[str] = set()
        for p in ex.passos:
            if p.dominio == "esperar":
                sequencia.append({"delay": {"seconds": p.espera}})
                continue
            for e in p.entidades:
                if e in ex.precisou_ligar and e not in preparadas:
                    sequencia += self._bloco_espera(e)
                    preparadas.add(e)
            dados = {k: v for k, v in p.dados.items() if k != "entity_id"}
            passo: dict[str, Any] = {"action": f"{p.dominio}.{p.servico}"}
            if p.entidades:
                passo["target"] = {"entity_id": p.entidades if len(p.entidades) > 1 else p.entidades[0]}
            if dados:
                passo["data"] = dados
            sequencia.append(passo)
        return {"alias": f"{ROTULO} · {nome.strip()}", "description": "Cena criada pelo Walter a pedido do cliente.",
                "icon": "mdi:robot-happy", "mode": "restart", "sequence": sequencia}

    async def gravar(self, nome: str, ex: Execucao) -> str:
        oid = self.object_id(nome)
        entidade = f"script.{oid}"
        await self.ha.salvar_script(oid, self.script(nome, ex))
        for _ in range(8):  # o HA recarrega os scripts depois de salvar
            if await self.ha.estado(entidade) is not None:
                break
            await asyncio.sleep(1.0)
        avisos = []
        if self.mapa.ws_factory is None:
            avisos.append("sem WebSocket: não pus rótulo nem expus ao Assist")
        else:
            try:
                async with self.mapa.ws_factory() as ws:
                    rotulos = await ws.call("config/label_registry/list")
                    rotulo = next((r["label_id"] for r in rotulos if normalizar(r.get("name", "")) == "walter"), None)
                    if rotulo is None:
                        rotulo = (await ws.call("config/label_registry/create", name=ROTULO, icon="mdi:robot-happy"))[
                            "label_id"]
                    await ws.call("config/entity_registry/update", entity_id=entidade, labels=[rotulo])
                    await ws.call("homeassistant/expose_entity", assistants=["conversation"], entity_ids=[entidade],
                                  should_expose=True)
            except Exception as e:  # noqa: BLE001 - o script já existe; rótulo e exposição são extras
                log.warning("Walter: cena %s gravada, mas sem rótulo/exposição: %s", entidade, e)
                avisos.append("não consegui pôr o rótulo ou expor ao Assist")
        await self.mapa.atualizar(forcar=True)
        log.info("Walter gravou a cena %s com %d passos.", entidade, len(ex.passos))
        return entidade + (f" ({'; '.join(avisos)})" if avisos else "")
