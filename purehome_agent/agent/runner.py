"""Laço principal: registro, heartbeat a cada 60 s e busca de tarefas a cada 15 s.

Regras da conexão com o portal (1.1.2):
- O token do agente fica em /data/agent.json e é usado em todo reinício; o código de ativação só serve para o
  primeiro registro (ou para trocar de token quando o portal recusar o atual e houver um código novo).
- Um 401 nunca apaga o token salvo: o agente segue tentando com espera crescente (5 s, 10 s... até 5 min), porque
  o 401 pode ter sido uma falha momentânea do portal.
- Qualquer erro inesperado nos laços derruba só aquela rodada; o agente reconecta sozinho com espera crescente.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

import aiohttp

from .config import Options, State, StateStore, load_options
from .portal import Backoff, PortalClient, PortalError, Revoked
from .tasks import Executor, TaskResult

log = logging.getLogger("purehome")

MetricsFn = Callable[[], Awaitable[dict[str, Any]]]

CONEXAO_PERDIDA = ("Conexão com o Portal perdida. No Portal, clique em Revogar agente, copie o novo código e cole em "
                   "Configuração.")
CODIGO_JA_USADO = 409  # o portal responde 409 "Este código já foi usado" para código de instalação já registrada


class Agent:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        store: StateStore,
        executor: Executor,
        hardware_info: MetricsFn,
        collect_metrics: MetricsFn,
        options_loader: Callable[[], Options] = load_options,
        wait_unregistered_s: float = 300,
    ) -> None:
        self.session = session
        self.store = store
        self.executor = executor
        self.hardware_info = hardware_info
        self.collect_metrics = collect_metrics
        self.options_loader = options_loader
        self.wait_unregistered_s = wait_unregistered_s
        self.reconexao = Backoff()  # espera entre rodadas que caíram; volta ao início no primeiro heartbeat ok
        self._codigos_recusados: set[str] = set()  # não insiste com código que o portal já recusou

    # ───────────── registro ─────────────
    async def _registrar(self, opts: Options) -> State:
        info = await self.hardware_info()
        log.info("Registrando no portal %s com o código %s...", opts.portal_url, opts.activation_code)
        resp = await PortalClient(self.session, opts.portal_url, bypass=opts.vercel_bypass).register(opts.activation_code, info)
        state = State(
            installation_id=int(resp["installation_id"]),
            agent_token=str(resp["agent_token"]),
            poll_interval_s=int(resp.get("poll_interval_s") or 15),
            heartbeat_interval_s=int(resp.get("heartbeat_interval_s") or 60),
            activation_code=opts.activation_code,
        )
        self.store.save(state)
        log.info("Equipamento conectado ao portal (instalação #%s). Token salvo; os próximos reinícios usam o token.",
                 state.installation_id)
        return state

    async def ensure_registered(self) -> tuple[State, Options]:
        """Token salvo → usa o token, sem registrar. Sem token → registra com o código de ativação."""
        backoff = Backoff()
        avisado = False
        while True:
            opts = self.options_loader()
            state = self.store.load()
            if state:
                return state, opts
            if not opts.activation_code:
                if not avisado:
                    log.warning("Sem código de ativação. Copie o código da instalação no Portal PureHome, cole na aba "
                                "Configuração deste add-on e reinicie o add-on.")
                    avisado = True
                await asyncio.sleep(self.wait_unregistered_s)
                continue
            try:
                return await self._registrar(opts), opts
            except PortalError as e:
                if e.retry:
                    espera = backoff.next()
                    log.warning("Portal indisponível no registro (%s). Nova tentativa em %.0f s.", e, espera)
                    await asyncio.sleep(espera)
                elif e.status == CODIGO_JA_USADO:
                    log.error("%s (o portal respondeu: %s)", CONEXAO_PERDIDA, e)
                    await asyncio.sleep(self.wait_unregistered_s)
                else:
                    log.error("Registro recusado pelo portal: %s. Gere um novo código no portal, "
                              "atualize a Configuração e reinicie o add-on.", e)
                    await asyncio.sleep(self.wait_unregistered_s)

    async def token_recusado(self, state: State, motivo: str = "") -> State | None:
        """O portal recusou o token (401). Só registra de novo se houver um código diferente do que gerou o token.

        Devolve o estado novo se o registro com o código atual deu certo; senão None (o token salvo é mantido)."""
        opts = self.options_loader()
        code = opts.activation_code
        if code and code != state.activation_code and code not in self._codigos_recusados:
            log.warning("O portal recusou o token salvo (%s). Tentando registrar com o código da Configuração.", motivo)
            try:
                return await self._registrar(opts)
            except PortalError as e:
                if e.retry:
                    log.warning("Portal indisponível ao registrar de novo (%s).", e)
                    return None
                self._codigos_recusados.add(code)
                log.warning("O portal recusou o código %s: %s", code, e)
        log.error("%s (o portal respondeu: %s)", CONEXAO_PERDIDA, motivo or "token recusado")
        return None

    # ───────────── laços ─────────────
    async def heartbeat_loop(self, client: PortalClient, interval: float) -> None:
        backoff = Backoff()
        primeira = True
        while True:
            try:
                metrics = await self.collect_metrics()
                await client.heartbeat(metrics)
                if primeira:
                    log.info("Heartbeat ok (CPU %s%%, memória %s%%, disco %s%%, HA %s, IP %s).",
                             metrics.get("cpu_pct"), metrics.get("mem_pct"), metrics.get("disk_pct"),
                             metrics.get("ha_version"), metrics.get("local_ip"))
                    primeira = False
                backoff.reset()
                self.reconexao.reset()
                await asyncio.sleep(interval)
            except Revoked:
                raise
            except PortalError as e:
                espera = backoff.next() if e.retry else interval
                log.warning("Heartbeat falhou (%s). Nova tentativa em %.0f s.", e, espera)
                await asyncio.sleep(espera)
            except Exception as e:  # noqa: BLE001 — métricas ou rede com erro inesperado: não para o heartbeat
                espera = backoff.next()
                log.warning("Heartbeat falhou com erro inesperado (%s: %s). Nova tentativa em %.0f s.",
                            type(e).__name__, e, espera)
                await asyncio.sleep(espera)

    async def tasks_loop(self, client: PortalClient, interval: float) -> None:
        backoff = Backoff()
        while True:
            try:
                tasks = await client.tasks()
                backoff.reset()
            except Revoked:
                raise
            except PortalError as e:
                espera = backoff.next() if e.retry else interval
                log.warning("Não foi possível buscar tarefas (%s). Nova tentativa em %.0f s.", e, espera)
                await asyncio.sleep(espera)
                continue
            except Exception as e:  # noqa: BLE001
                espera = backoff.next()
                log.warning("Erro inesperado ao buscar tarefas (%s: %s). Nova tentativa em %.0f s.",
                            type(e).__name__, e, espera)
                await asyncio.sleep(espera)
                continue
            for task in tasks:
                await self.run_task(client, task)
            await asyncio.sleep(interval)

    async def run_task(self, client: PortalClient, task: dict[str, Any]) -> TaskResult:
        tid, kind = task.get("id"), task.get("type")
        log.info("Tarefa #%s (%s) iniciada.", tid, kind)
        result = await self.executor.run(task)
        log.info("Tarefa #%s (%s): %s — %s", tid, kind, result.status, result.text)
        backoff = Backoff()
        while True:  # o resultado só é descartado se o portal recusar de vez
            try:
                await client.result(int(tid), result.status, result.text, result.data)
                return result
            except Revoked:
                raise
            except PortalError as e:
                if not e.retry:
                    log.error("Portal recusou o resultado da tarefa #%s: %s", tid, e)
                    return result
                espera = backoff.next()
                log.warning("Não foi possível enviar o resultado da tarefa #%s (%s). Nova tentativa em %.0f s.", tid, e, espera)
                await asyncio.sleep(espera)

    async def rodada(self, state: State, opts: Options) -> State | None:
        """Roda heartbeat e tarefas até cair. Devolve um estado novo (re-registro) ou None para tentar de novo."""
        client = PortalClient(self.session, opts.portal_url, state.agent_token, opts.vercel_bypass)
        revogado: Revoked | None = None
        erro: BaseException | None = None
        try:
            async with asyncio.TaskGroup() as tg:
                tg.create_task(self.heartbeat_loop(client, state.heartbeat_interval_s))
                tg.create_task(self.tasks_loop(client, state.poll_interval_s))
        except* Revoked as eg:
            revogado = eg.exceptions[0]  # type: ignore[assignment]
        except* Exception as eg:
            erro = eg.exceptions[0]
        if revogado is not None:
            return await self.token_recusado(state, str(revogado))
        if erro is not None:
            log.error("A conexão com o portal parou por um erro inesperado (%s: %s).", type(erro).__name__, erro)
        return None

    async def run_forever(self) -> None:
        state, opts = await self.ensure_registered()
        while True:
            novo = await self.rodada(state, opts)
            if novo is not None:
                state = novo
                self.reconexao.reset()
                continue
            espera = self.reconexao.next()
            log.warning("Reconectando ao portal em %.0f s (o token salvo continua guardado).", espera)
            await asyncio.sleep(espera)
            opts = self.options_loader()

    async def run_once(self) -> None:
        """Um ciclo só (testes e --dry-run --once): registra, 1 heartbeat, 1 busca de tarefas."""
        state, opts = await self.ensure_registered()
        client = PortalClient(self.session, opts.portal_url, state.agent_token, opts.vercel_bypass)
        try:
            await client.heartbeat(await self.collect_metrics())
            for task in await client.tasks():
                await self.run_task(client, task)
        except Revoked as e:
            await self.token_recusado(state, str(e))
