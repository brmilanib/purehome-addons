"""Liga o módulo Walter dentro do add-on: banco, cérebro, servidor interno e integração no HA."""
from __future__ import annotations

import asyncio
import logging
import os
import socket

import aiohttp
import anthropic
from aiohttp import web

from ..config import data_dir
from ..ha_ws import HAWebSocket
from .banco import Banco
from .cerebro import Cerebro
from .clima import Clima
from .config import PORTA, OpcoesWalter, carregar, token_local
from .ferramentas import Ferramentas
from .ha import HACoreREST, HAErro, ListaCompras
from .instalador import instalar
from .mapa import MapaCasa
from .servidor import criar_app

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
        persona=opts.persona, modelo=opts.modelo, esforco=opts.esforco, instrucoes_extras=opts.instrucoes_extras,
        pesquisa_web=opts.pesquisa_web, limite_buscas_dia=opts.limite_buscas_dia,
    )
    token = token_local()
    url = f"http://{socket.gethostname()}:{PORTA}"

    runner = web.AppRunner(criar_app(cerebro, token), access_log=None)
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
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()
        await ha.fechar()
        banco.fechar()
