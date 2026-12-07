"""Busca do YouTube -> link do primeiro vídeo (1.8.2).

O app do YouTube da Fire TV abre a página de busca, mas não troca o vídeo que já está tocando e não dá play sozinho.
Com o link direto do vídeo (watch?v=ID) ele troca e começa a tocar. Aqui o add-on lê a página de resultados do
YouTube (sem chave de API e sem custo) e pega o primeiro vídeo comum (sem Shorts e sem anúncio).
"""
from __future__ import annotations

import logging
import re
from urllib.parse import quote_plus, unquote_plus

import aiohttp

log = logging.getLogger("purehome.walter")

LINK_BUSCA = re.compile(r"https://(?:www\.)?youtube\.com/results\?search_query=([^\s&]+)\S*")
PRIMEIRO_VIDEO = re.compile(r'"videoRenderer":\{\s*"videoId":\s*"([A-Za-z0-9_-]{11})"')
# o YouTube às vezes manda a página no formato novo (lockup) em vez de videoRenderer
VIDEO_LOCKUP = re.compile(r'"contentId":\s*"([A-Za-z0-9_-]{11})",\s*"contentType":\s*"LOCKUP_CONTENT_TYPE_VIDEO"')
TENTATIVAS = 2
TIMEOUT_S = 8
# shortcut: lê o HTML da página de resultados; se o YouTube mudar o formato, volta a abrir só a busca (como antes)
NAVEGADOR = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"


def termo_da_busca(comando: str) -> str | None:
    m = LINK_BUSCA.search(comando)
    if m is None:
        return None
    return unquote_plus(m.group(1)).strip() or None


def com_video(comando: str, video_id: str) -> str:
    return LINK_BUSCA.sub(f"https://www.youtube.com/watch?v={video_id}", comando, count=1)


async def primeiro_video(session: aiohttp.ClientSession, termo: str) -> str | None:
    """ID do primeiro vídeo da busca, ou None (sem internet, página mudou, nada achado)."""
    url = f"https://www.youtube.com/results?search_query={quote_plus(termo)}&hl=pt-BR&gl=BR"
    for _ in range(TENTATIVAS):
        try:
            async with session.get(url, headers={"User-Agent": NAVEGADOR, "Accept-Language": "pt-BR,pt;q=0.9"},
                                   cookies={"CONSENT": "YES+"}, timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as r:
                if r.status != 200:
                    log.warning("YouTube: busca respondeu %s; vou abrir só a página de busca.", r.status)
                    return None
                texto = await r.text()
        except (aiohttp.ClientError, TimeoutError) as e:
            log.warning("YouTube: não consegui buscar o vídeo (%s); vou abrir só a página de busca.", type(e).__name__)
            return None
        video = video_da_pagina(texto)
        if video:
            return video
    log.warning("YouTube: não achei vídeo na página de resultados; vou abrir só a página de busca.")
    return None


def video_da_pagina(texto: str) -> str | None:
    m = PRIMEIRO_VIDEO.search(texto) or VIDEO_LOCKUP.search(texto)
    return m.group(1) if m else None
