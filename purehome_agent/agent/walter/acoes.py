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
from .mapa import LUGAR_INTEIRO, YOUTUBE_SEM_APP, MapaCasa, normalizar
from .youtube import com_video, primeiro_video, termo_da_busca

log = logging.getLogger("purehome.walter")

ESPERA_LIGAR_S = 25.0
RECARGAS = 8
ESPERA_RECARGA_S = 15.0
CONSULTA_S = 2.5
MAX_PASSOS = 20
MAX_ESPERA_PASSO_S = 30.0
ESPERA_CURTA_S = 10.0
CONFERIR_APP_S = 5.0      # depois de abrir um link na TV, espera isto e confere qual app está na tela
COMANDO_FOCO = "dumpsys window | grep mCurrentFocus"
COMANDO_MIDIA = 'dumpsys media_session | grep -E "package=|state=PlaybackState|description="'
COMANDO_TELA = "uiautomator dump /dev/tty"
COMANDO_ACORDAR = "input keyevent KEYCODE_WAKEUP"  # tira o descanso de tela; com a tela acordada não faz nada
TENTATIVAS_TOCAR = 4
ESPERA_PERFIL_S = 3.0
ESPERA_ACORDAR_S = 10.0   # Fire TV saindo do descanso (telão acabou de ligar): sem janela em foco por uns segundos
ACORDAR_MAX = 2
FOCO_NULO = re.compile(r"mCurrentFocus=null")
# descanso de tela ainda na frente logo depois do WAKEUP (Fire TV: "bueller"; Android: DreamActivity)
DESCANSO = re.compile(r"dream|screen_?saver|bueller", re.I)
# tela de escolher a conta do YouTube (aparece quando o app abre a frio)
# outros diálogos que aparecem logo depois de ligar a TV e saem com OK (ex.: Fire TV sem controle pareado)
AVISO_OK = re.compile(r"detectar o seu controle|detectar seu controle|controle remoto nao|couldn.?t detect your remote|"
                      r"remote not detected|pressione ok|press ok")
FOCO_DIALOGO = re.compile(r"dialog|alert|remote|bluetooth|pairing|oobe", re.IGNORECASE)
SELETOR_PERFIL = re.compile(r"quem esta assistindo|assistir como visitante|who.?s watching|watch as guest|"
                            r"escolha uma conta|choose an account")     # esperas somadas acima disto também vão para segundo plano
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
    botao: str = ""  # nome do botão do painel, se veio de um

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
    ao_falhar: Any = None                                  # chamado no fim se parou ou se a conferência falhou (1.7.0)
    confirmados: list[str] = field(default_factory=list)  # o que foi conferido de verdade (ex.: YouTube na tela)
    relatado: bool = False      # o resultado do segundo plano já entrou no contexto da conversa


class Acoes:
    def __init__(self, mapa: MapaCasa) -> None:
        self.mapa = mapa
        self.ha = mapa.ha
        self._tarefas: set[asyncio.Task[Any]] = set()

    async def _buscar_video(self, termo: str) -> str | None:
        session = getattr(self.ha, "session", None)
        return await primeiro_video(session, termo) if session is not None else None

    async def _busca_para_video(self, p: Passo) -> bool:
        """Busca do YouTube na TV -> link do primeiro vídeo (a Fire TV não troca o vídeo nem dá play pela busca)."""
        cmd = str(p.dados.get("command", ""))
        termo = termo_da_busca(cmd) if (p.dominio, p.servico) == ("androidtv", "adb_command") else None
        if not termo:
            return False
        video = await self._buscar_video(termo)
        if not video:
            return False
        p.dados["command"] = com_video(cmd, video)
        log.info("Walter: busca '%s' no YouTube -> primeiro vídeo %s.", termo, video)
        return True

    @staticmethod
    def _ok_na_tv(p: Passo) -> bool:
        return (p.dominio, p.servico) == ("androidtv", "adb_command") and \
            str(p.dados.get("command", "")).strip() == "input keyevent KEYCODE_DPAD_CENTER"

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
                p, livre = Passo(at.dominio, at.servico, dict(at.dados), f"o botão '{at.nome}'", at.nome), False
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
            veredito, motivo = self.mapa.checar(p.dominio, p.servico, p.dados, livre, adb, p.botao)
            if veredito == "negado":
                raise ValueError(f"Passo {i}: {motivo}")
            if veredito == "confirmar":
                confirmar.append(motivo)
            passos.append(p)
        # quem pede a identidade olha só o primeiro motivo: a fechadura vem antes da loja, que não pede (22/12)
        return passos, sorted(confirmar, key=lambda m: m == LUGAR_INTEIRO)

    def _com_app(self, p: Passo) -> None:
        """Link do YouTube sem o app: põe o pacote do YouTube daquela TV no fim (senão aparece "Abrir com")."""
        cmd = str(p.dados.get("command", "")).strip()
        if p.dominio != "androidtv" or p.servico != "adb_command" or not YOUTUBE_SEM_APP.match(cmd):
            return
        pacote = next((x for x in (self.mapa.pacote_youtube(e) for e in p.entidades) if x), "")
        if pacote:
            p.dados["command"] = f"{cmd} {pacote}"

    def _alvo_youtube(self, p: Passo) -> tuple[str, str] | None:
        """(TV, app) quando o passo abre o YouTube: link adb na TV, ou botão/script/cena com YouTube no nome ou nos
        dados (ex.: script que liga o telão e abre o YouTube). None = não é passo de YouTube."""
        cmd = str(p.dados.get("command", ""))
        if p.dominio == "androidtv":
            if not (cmd.startswith("am start") and "youtu" in cmd) or not p.entidades:
                return None
            fim = cmd.split()[-1]
            return p.entidades[0], (fim.split("/")[0] if not fim.startswith("https://") else "youtube")
        texto = normalizar(f"{p.rotulo} {' '.join(p.entidades)} {json.dumps(p.dados, ensure_ascii=False)}")
        if p.dominio not in ("script", "scene", "homeassistant", "button") and not p.rotulo.startswith("o botão"):
            return None
        if "youtube" not in texto:
            return None
        tv = self.mapa.tv_do_youtube(p.entidades)
        return (tv, self.mapa.pacote_youtube(tv) or "youtube") if tv else None

    async def _tecla(self, tv: str, tecla: str, reserva: str) -> None:
        """Aperta OK ou play/pause pelo botão do controle do painel (o mesmo que o cliente usa); sem botão no painel,
        manda a tecla direto pelo adb."""
        botao = self.mapa.botao_controle(tv, tecla)
        if botao is not None:
            log.info("Walter: apertando o botão '%s' do painel (%s.%s).", botao.nome, botao.dominio, botao.servico)
            await self.ha.servico(botao.dominio, botao.servico, dict(botao.dados))
        else:
            await self.ha.servico("androidtv", "adb_command", {"entity_id": tv, "command": reserva})

    async def _adb(self, tv: str, comando: str) -> str:
        """Manda um comando adb e devolve a resposta (atributo adb_response da entidade); '' se não respondeu."""
        await self.ha.servico("androidtv", "adb_command", {"entity_id": tv, "command": comando})
        st = await self.ha.estado(tv) or {}
        return str((st.get("attributes") or {}).get("adb_response") or "")

    @staticmethod
    def sessao_de_midia(texto: str, app: str) -> tuple[int | None, str]:
        """(estado, título) da sessão de mídia do app no 'dumpsys media_session'. Estado 3 = tocando."""
        blocos = re.split(r"package=", texto)[1:]
        bloco = next((b for b in blocos if b.strip().lower().startswith(app.lower())), None) or next(
            (b for b in blocos if "youtube" in b[:80].lower()), None)
        if bloco is None:
            return None, ""
        est = re.search(r"PlaybackState \{state=(\d+)", bloco)
        desc = re.search(r"description=([^\n]*)", bloco)
        titulo = (desc.group(1).split(",")[0].strip() if desc else "")
        return (int(est.group(1)) if est else None), ("" if titulo == "null" else titulo)

    async def titulo_atual(self, tv: str, app: str) -> str:
        """Título do que já está tocando antes de abrir o vídeo novo ('' se nada, ou se a TV está desligada)."""
        try:
            if await self._indisponivel(tv):
                return ""
            estado, titulo = self.sessao_de_midia(await self._adb(tv, COMANDO_MIDIA), app)
        except HAErro:
            return ""
        return titulo if estado in (2, 3) else ""

    async def confirmar_tocando(self, tv: str, app: str, passo: Passo, frio: bool = False,
                                antes: str = "") -> tuple[bool | None, str]:
        """Confere se o vídeo está tocando. YouTube aberto a frio mostra 'Quem está assistindo?': aperta OK (o primeiro
        perfil já vem selecionado), espera e repete o passo que abriu o vídeo. Parado no app: manda play."""
        voltou = await self.preparar(tv)
        if voltou is False:
            return False, "a TV não ligou (a integração continua indisponível no Home Assistant)"
        frio = frio or bool(voltou)  # acabou de ligar: o YouTube abre pedindo o perfil
        apertou_play = passou_perfil = False
        reabriu = acordou = 0

        def no_app(foco: str) -> bool:
            return app.lower() in foco.lower() or "youtube" in foco.lower()
        for tentativa in range(TENTATIVAS_TOCAR):
            await asyncio.sleep(CONFERIR_APP_S)
            try:
                foco = await self._adb(tv, COMANDO_FOCO)
                if FOCO_NULO.search(foco) and acordou < ACORDAR_MAX:
                    # 17/12, 10:56: o telão acabou de ligar e o Fire TV ainda acordava (nenhuma janela em foco); isso
                    # contava como "outra tela na frente" e ele desistia antes da tela do perfil
                    acordou += 1
                    log.info("Walter: %s ainda acordando (sem tela em foco); acordando e abrindo de novo.", tv)
                    await self.ha.servico("androidtv", "adb_command",
                                          {"entity_id": tv, "command": COMANDO_ACORDAR})
                    await asyncio.sleep(ESPERA_ACORDAR_S)
                    await self.ha.servico(passo.dominio, passo.servico, passo.dados)
                    continue
                if "ResolverActivity" in foco or "ChooserActivity" in foco:
                    return False, "a TV ficou na tela 'Abrir com' em vez de abrir o YouTube"
                estado, titulo = self.sessao_de_midia(await self._adb(tv, COMANDO_MIDIA), app)
                if estado == 3 and titulo and titulo == antes and no_app(foco):
                    # ainda é o vídeo que já tocava: espera o novo (sem play, que pausaria o antigo)
                    if tentativa == TENTATIVAS_TOCAR - 1:
                        return False, f"o YouTube continuou no vídeo que já estava tocando ({titulo}); o novo não abriu"
                    continue
                if estado == 3 and titulo and titulo != antes:
                    return True, f"tocando no YouTube: {titulo}"
                tela = normalizar(await self._adb(tv, COMANDO_TELA))
                no_youtube = app.lower() in foco.lower() or "youtube" in foco.lower()
                # o YouTube da Fire TV desenha a própria tela e o uiautomator pode não ver o texto: no app e sem vídeo na
                # sessão de mídia é o mesmo sintoma do seletor de perfil. 15/12: com o telão apagado a Fire TV segue na
                # rede (não liga "a frio"), mas o YouTube pede o perfil igual; o play às cegas custava ~20 s
                if SELETOR_PERFIL.search(tela) or (no_youtube and not titulo and not passou_perfil):
                    passou_perfil = True
                    log.info("Walter: YouTube pediu o perfil em %s; escolhendo o primeiro e abrindo de novo.", tv)
                    await self._tecla(tv, "ok", "input keyevent KEYCODE_DPAD_CENTER")
                    await asyncio.sleep(ESPERA_PERFIL_S)
                    await self.ha.servico(passo.dominio, passo.servico, passo.dados)
                    continue
                if not foco and not tela:
                    return None, "a TV não respondeu o que está na tela; não deu para conferir se está tocando"
                if foco and not no_youtube and tentativa < TENTATIVAS_TOCAR - 1:
                    # outra tela na frente: diálogo conhecido sai com OK; tela desconhecida só reabre o vídeo
                    # (OK na tela inicial abriria outro app)
                    if AVISO_OK.search(tela) or FOCO_DIALOGO.search(foco.split("/")[-1]):
                        log.info("Walter: aviso na tela de %s; apertando OK e abrindo de novo.", tv)
                        await self._tecla(tv, "ok", "input keyevent KEYCODE_DPAD_CENTER")
                        await asyncio.sleep(ESPERA_PERFIL_S)
                    elif reabriu >= 2:
                        return False, f"outra tela ficou na frente do YouTube ({foco.strip()[-60:]})"
                    reabriu += 1
                    await self.ha.servico(passo.dominio, passo.servico, passo.dados)
                    continue
                if no_youtube and tentativa < TENTATIVAS_TOCAR - 1:
                    if apertou_play:
                        await self._tecla(tv, "ok", "input keyevent KEYCODE_DPAD_CENTER")
                    else:
                        await self._tecla(tv, "play", "input keyevent KEYCODE_MEDIA_PLAY_PAUSE")
                    apertou_play = True
            except HAErro as e:
                return None, f"não consegui conferir a TV ({e})"
        return False, "o YouTube abriu, mas o vídeo não começou a tocar"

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

    async def esperar_acordar(self, tv: str) -> None:
        """Antes de abrir o vídeo: manda acordar (tira o descanso de tela, 18/12) e, se ainda não há tela em foco (Fire TV
        acabando de ligar, 17/12), espera responder. Vale para qualquer casa."""
        if await self._indisponivel(tv):
            return  # desligado na tomada: quem espera é o preparar
        # 18/12: o descanso de tela ficou na frente e o vídeo não apareceu (a tela tinha foco, então não contava como
        # dormindo). WAKEUP tira o descanso de tela e não faz nada com a tela já acordada: vai sempre, antes de olhar
        try:
            await self.ha.servico("androidtv", "adb_command", {"entity_id": tv, "command": COMANDO_ACORDAR})
        except HAErro as e:
            log.warning("Walter: acordar %s falhou (%s); abrindo assim mesmo.", tv, e)
        fim = time.monotonic() + ESPERA_ACORDAR_S * 3
        while True:
            try:
                foco = await self._adb(tv, COMANDO_FOCO)
            except HAErro:
                return
            if not FOCO_NULO.search(foco) and not DESCANSO.search(foco):
                return
            if time.monotonic() >= fim:
                log.warning("Walter: %s não acordou em %.0f s; abrindo assim mesmo.", tv, ESPERA_ACORDAR_S * 3)
                return
            await asyncio.sleep(CONSULTA_S)

    async def _ligar_tv(self, p: Passo, ex: Execucao) -> None:
        """16/12: a TV LG desligada ("off", não "unavailable") recusou o select_source com erro 500 e o YouTube não
        abriu. TV desligada recebe media_player.turn_on antes e o add-on espera ela ligar."""
        if p.dominio != "media_player" or p.servico not in ("select_source", "play_media"):
            return
        for e in p.entidades:
            if ((await self.ha.estado(e)) or {}).get("state") != "off":
                continue
            log.info("Walter: %s desligada; ligando antes de abrir.", e)
            await self.ha.servico("media_player", "turn_on", {"entity_id": e})
            ex.precisou_ligar.add(e)
            fim = time.monotonic() + ESPERA_LIGAR_S
            while time.monotonic() < fim and ((await self.ha.estado(e)) or {}).get("state") == "off":
                await asyncio.sleep(CONSULTA_S)
            await asyncio.sleep(CONSULTA_S)  # ligou: o sistema da TV leva um instante para aceitar abrir app

    async def executar(self, ex: Execucao) -> Execucao:
        abriu_video: set[str] = set()  # TVs em que a busca virou o link do vídeo
        try:
            for p in ex.passos:
                if self._ok_na_tv(p) and set(p.entidades) & abriu_video:
                    # o OK servia para escolher o primeiro resultado da busca; no vídeo, pausaria
                    log.info("Walter: pulei o OK em %s (o vídeo já abriu direto).", ", ".join(p.entidades))
                    ex.feitos += 1
                    continue
                if await self._busca_para_video(p):
                    abriu_video.update(p.entidades)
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
                await self._ligar_tv(p, ex)
                alvo = self._alvo_youtube(p)
                if alvo:
                    await self.esperar_acordar(alvo[0])
                antes = await self.titulo_atual(alvo[0], alvo[1]) if alvo else ""
                await self.ha.servico(p.dominio, p.servico, p.dados)
                ex.feitos += 1
                log.info("Walter acionou %s (%s.%s)", p.rotulo, p.dominio, p.servico)
                if alvo:
                    ok, motivo = await self.confirmar_tocando(alvo[0], alvo[1], p, frio=alvo[0] in ex.precisou_ligar,
                                                              antes=antes)
                    log.info("Walter conferiu %s: %s", alvo[0], motivo)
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
            if (ex.erro or ex.falhas) and ex.ao_falhar is not None:
                try:
                    ex.ao_falhar(ex)
                except Exception:  # noqa: BLE001 - registro de falha nunca derruba a sequência
                    log.exception("Walter: não consegui registrar a falha da sequência")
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
        tvs = {alvo[0] for p in ex.passos if (alvo := self._alvo_youtube(p))}
        demorada = demorada or bool(tvs)  # conferir se o vídeo está tocando leva de 10 a 40 s
        for e in sorted({e for p in ex.passos for e in p.entidades} | tvs):
            try:
                if await self._indisponivel(e):
                    ex.precisou_ligar.add(e)
                elif e.startswith("media_player.") and ((await self.ha.estado(e)) or {}).get("state") == "off":
                    demorada = True  # TV desligada: ligar antes leva até ESPERA_LIGAR_S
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

    @staticmethod
    def _bloco_perfil(tv: str, abrir: dict[str, Any]) -> list[dict[str, Any]]:
        """YouTube aberto a frio pede o perfil: se não estiver tocando depois de uns segundos, OK e abre de novo."""
        return [
            {"delay": {"seconds": 8}},
            {"if": [{"condition": "template", "value_template": f"{{{{ not is_state('{tv}', 'playing') }}}}"}],
             "then": [
                 {"action": "androidtv.adb_command", "target": {"entity_id": tv},
                  "data": {"command": "input keyevent KEYCODE_DPAD_CENTER"}, "continue_on_error": True},
                 {"delay": {"seconds": 3}},
                 dict(abrir),
             ]},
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
            alvo = self._alvo_youtube(p)
            if alvo:  # sempre: a cena gravada com a TV ligada também roda com ela desligada (1.16.10)
                if alvo[0] not in preparadas:  # TV ligada por um script: espera ela voltar antes de conferir
                    sequencia += self._bloco_espera(alvo[0])
                    preparadas.add(alvo[0])
                sequencia += self._bloco_perfil(alvo[0], passo)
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
