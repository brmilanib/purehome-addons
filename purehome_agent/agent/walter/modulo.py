"""Liga o módulo Walter dentro do add-on: banco, cérebro, servidor interno e integração no HA."""
from __future__ import annotations

import asyncio
import logging
import os
import socket
from typing import Any

import aiohttp
import anthropic
from aiohttp import web

from ..config import StateStore, data_dir, load_options
from ..ha_ws import HAWebSocket
from ..portal import PortalClient, PortalError
from .banco import Banco
from .cerebro import Cerebro
from .clima import Clima
from .config import PORTA, OpcoesWalter, carregar, token_local
from .erros import ciclo
from .ferramentas import Ferramentas
from .ha import HACoreREST, HAErro, ListaCompras
from .instalador import instalar
from .mapa import MapaCasa
from .rapido import Rapido
from .reserva import Reserva
from .servidor import criar_app
from .voz import Voz, carregar_extrator

log = logging.getLogger("purehome.walter")

AVISO_REINICIAR = (
    "A integração **Walter** foi {estado} em `custom_components/walter`.\n\n"
    "1. Reinicie o Home Assistant (Configurações → Sistema → Reiniciar).\n"
    "2. Em Configurações → Dispositivos e serviços → Adicionar integração, procure **Walter PureHome**.\n"
    "3. No assistente de voz, escolha **Walter** como agente de conversa."
)


async def rodar(session: aiohttp.ClientSession, opts: OpcoesWalter | None = None) -> None:
    opts = opts or carregar()
    if not opts.ativo:
        log.info("Módulo Walter desligado (opção walter_ativo).")
        return
    if not opts.anthropic_api_key:
        log.error("Módulo Walter ligado, mas sem a chave da Anthropic. Preencha 'anthropic_api_key' na Configuração "
                  "do add-on e reinicie.")
        return

    banco = Banco(data_dir() / "walter.db")
    ha = HACoreREST(session)
    mapa = None
    if opts.mapa_da_casa:
        ws_url = os.environ.get("SUPERVISOR_URL", "http://supervisor").replace("http", "ws", 1) + "/core/websocket"
        mapa = MapaCasa(ha, lambda: HAWebSocket(session, ws_url, os.environ.get("SUPERVISOR_TOKEN", "")),
                        arquivo=data_dir() / "mapa_da_casa.json")
    cerebro = Cerebro(
        anthropic.AsyncAnthropic(api_key=opts.anthropic_api_key, timeout=20.0, max_retries=1),
        banco, Ferramentas(banco, ListaCompras(ha, opts.lista_compras), clima=Clima(ha, opts.entidade_clima), mapa=mapa,
                                    cenas_pela_voz=opts.cenas_pela_voz),
        persona=opts.persona, modelo=opts.modelo, esforco=opts.esforco, veloz=opts.resposta_veloz, instrucoes_extras=opts.instrucoes_extras,
        pesquisa_web=opts.pesquisa_web, limite_buscas_dia=opts.limite_buscas_dia,
    )
    if opts.openai_api_key:
        cerebro.reserva = Reserva(session, opts.openai_api_key, opts.modelo_reserva)
        log.info("Reserva ligada: se o Claude recusar ou cair, o pedido vai para a OpenAI (%s).", cerebro.reserva.modelo)
    extrator = await asyncio.to_thread(carregar_extrator) if opts.voz_reconhecer else None
    cerebro.ferramentas.voz = Voz(banco, extrator, opts.voz_reconhecer, opts.acoes_sensiveis,
                                  "Walter" if opts.persona == "walter" else "Luna")
    if opts.voz_reconhecer:
        log.info("Reconhecimento de voz ligado%s.", "" if extrator else ", mas o modelo não carregou")
    token = token_local()
    url = f"http://{socket.gethostname()}:{PORTA}"

    def portal() -> PortalClient:
        """O mesmo token com que o agente fala com o portal (lido a cada pedido: pode ser trocado)."""
        estado = StateStore().load()
        if estado is None:
            raise PortalError("add-on ainda não está registrado no portal")
        o = load_options()
        return PortalClient(session, o.portal_url, estado.agent_token, o.vercel_bypass)

    async def transcrever(wav: bytes) -> str:  # fala na nuvem
        return await portal().transcrever(wav)

    async def perguntar_rapido(sistema: str, pedido: str) -> str:
        return await portal().rapido(sistema, pedido)

    if opts.caminho_rapido:
        cerebro.rapido = Rapido(perguntar_rapido, regras_da_casa=opts.instrucoes_extras,
                                arquivo=data_dir() / "walter_rapido.json")
        log.info("Caminho rápido ligado: comando simples é decidido pelo modelo rápido, o resto segue pelo Claude.")

    runner = web.AppRunner(criar_app(cerebro, token, transcrever), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORTA).start()
    log.info("Walter ouvindo em %s (persona %s, modelo %s, pesquisa na web %s).", url, opts.persona, opts.modelo,
             f"ligada, até {opts.limite_buscas_dia} por dia" if opts.pesquisa_web else "desligada")

    if mapa is not None:
        primeiro_mapa = asyncio.create_task(mapa.atualizar(forcar=True))  # pronto antes da primeira conversa
        primeiro_mapa.add_done_callback(lambda _t: None)
    estado = instalar(url, token)
    if estado in ("nova", "atualizada"):
        log.warning("Integração Walter %s. Reinicie o Home Assistant para carregá-la.", estado)
        try:
            await ha.servico("persistent_notification", "create", {
                "notification_id": "purehome_walter",
                "title": "Walter PureHome",
                "message": AVISO_REINICIAR.format(estado="instalada" if estado == "nova" else "atualizada"),
            })
        except HAErro as e:
            log.warning("Não consegui criar o aviso no Home Assistant: %s", e)
    relatorio = asyncio.create_task(_relatorio_de_hora_em_hora(banco, ha))
    casa = asyncio.create_task(_casa_no_portal(mapa, cerebro, portal)) if mapa is not None and opts.casa_no_portal else None
    vigia = asyncio.create_task(_vigia(ha, opts)) if opts.vigia_camera else None
    diario = asyncio.create_task(_diario_no_portal(cerebro, portal))
    try:
        await asyncio.Event().wait()
    finally:
        relatorio.cancel()
        diario.cancel()
        if casa is not None:
            casa.cancel()
        if vigia is not None:
            vigia.cancel()
        await runner.cleanup()
        await ha.fechar()
        banco.fechar()


async def _esperar_pedido(segundos: float) -> None:
    """Dorme até a próxima volta; o heartbeat acorda antes se o portal tiver mudança esperando."""
    from ..portal import casa_pendente
    try:
        await asyncio.wait_for(casa_pendente.wait(), segundos)
    except asyncio.TimeoutError:
        pass


async def _casa_no_portal(mapa: MapaCasa, cerebro: Cerebro, portal: Any) -> None:
    """Mapa da casa no portal (1.15.0): a cada 10 min manda os aparelhos e traz os apelidos cadastrados lá.

    1.16.0: traz também as mudanças de cômodo e nome feitas no portal, grava no Home Assistant e devolve o resultado.
    O heartbeat (a cada 60 s) avisa quando há mudança esperando, e a volta acontece na hora."""
    import json
    from ..portal import casa_pendente
    from .casa import para_o_portal
    from .registro import aplicar
    arquivo = data_dir() / "walter_apelidos.json"  # os apelidos do portal valem mesmo com o portal fora no reinício
    try:
        cerebro.casa.apelidos_portal = {str(k): [str(x) for x in v] for k, v in json.loads(arquivo.read_text("utf-8")).items()}
    except (OSError, ValueError, AttributeError):
        pass
    await asyncio.sleep(90)  # deixa o HA e o primeiro mapa subirem
    resultados: list[dict[str, Any]] = []  # o que foi gravado e ainda não chegou ao portal (repete na próxima volta)
    while True:
        casa_pendente.clear()
        try:
            m = await mapa.atualizar()
            aparelhos = para_o_portal(m)
            if aparelhos:  # a cada 10 min: os estados chegam frescos ao portal e os apelidos de lá chegam logo aqui
                resp = await portal().casa(aparelhos, list(m.areas), resultados)
                resultados = []
                ws = getattr(mapa, "ws_factory", None)
                if resp["pedidos"] and ws is not None:
                    resultados = await aplicar(ws, resp["pedidos"], m.entidades)
                    m = await mapa.atualizar(forcar=True)  # o Walter e o portal já veem o cômodo e o nome novos
                    resp = await portal().casa(para_o_portal(m), list(m.areas), resultados)
                    resultados = []
                apelidos = resp["apelidos"]
                if apelidos != cerebro.casa.apelidos_portal:
                    cerebro.casa.apelidos_portal = apelidos  # objeto novo: a tabela é refeita no próximo pedido
                    arquivo.write_text(json.dumps(apelidos, ensure_ascii=False), encoding="utf-8")
                    log.info("Mapa da casa: %d aparelhos no portal; %d com nomes cadastrados lá.", len(aparelhos), len(apelidos))
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - portal fora ou ainda sem a rota: tenta de novo depois
            log.info("Mapa da casa: não consegui sincronizar com o portal (%s)", str(e)[:150])
            casa_pendente.clear()  # sem isso, um erro que se repete viraria uma volta por minuto sem pausa
            await asyncio.sleep(60)
        await _esperar_pedido(600)


async def _diario_no_portal(cerebro: Cerebro, portal: Any) -> None:
    """A cada minuto manda ao portal os pedidos respondidos (1.16.3). Portal fora: ficam para a próxima volta."""
    while True:
        await asyncio.sleep(60)
        lote = cerebro.diario[:100]
        if not lote:
            continue
        try:
            await portal().conversas(lote)
            del cerebro.diario[:len(lote)]
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - histórico é extra: tenta de novo no próximo minuto
            log.info("Histórico de pedidos: não consegui mandar ao portal (%s)", str(e)[:150])


async def _vigia(ha: HACoreREST, opts: OpcoesWalter) -> None:
    """Vigia de câmera (1.10.0); se cair por um erro inesperado, volta em 1 min sem derrubar o Walter."""
    from .vigia import vigiar
    while True:
        try:
            await vigiar(ha, opts.vigia_camera, opts.vigia_nome, opts.vigia_segundos, opts.vigia_area,
                         list(opts.vigia_notificar), opts.vigia_ai_task)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("Vigia parou com erro; volta em 1 minuto")
            await asyncio.sleep(60)


async def _relatorio_de_hora_em_hora(banco: Banco, ha: HACoreREST) -> None:
    """Relatório semanal de falhas (arquivo + sensor.walter_aprendizado); confere de hora em hora."""
    await asyncio.sleep(60)  # deixa o HA e o mapa subirem primeiro
    while True:
        try:
            await ciclo(banco, ha, data_dir() / "walter_relatorio_semanal.json")
        except Exception:  # noqa: BLE001 - relatório é extra; tenta de novo na próxima hora
            log.exception("Walter: falha no relatório semanal")
        await asyncio.sleep(3600)
