"""Busca do YouTube para o cartão do telão (1.16.31): a lista de vídeos com título, canal, duração e foto.

Lê a página de resultados do YouTube pela rede da casa, sem chave de API e sem custo (o add-on já faz isso para achar o
primeiro vídeo). O cartão chama a ação walter.buscar_youtube e mostra a lista para tocar no aparelho daquele cartão.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any
from urllib.parse import quote_plus

import aiohttp

log = logging.getLogger(__name__)

NAVEGADOR = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
TIMEOUT_S = 8
ID_VIDEO = re.compile(r"^[A-Za-z0-9_-]{11}$")
INICIO_DADOS = "var ytInitialData = "


class ErroBusca(Exception):
    """A busca não respondeu ou a página veio num formato que não sabemos ler."""


def _texto(campo: Any) -> str:
    if not isinstance(campo, dict):
        return ""
    if "simpleText" in campo:
        return str(campo["simpleText"])
    return "".join(str(r.get("text", "")) for r in campo.get("runs") or [] if isinstance(r, dict))


def _segundos(duracao: str) -> int | None:
    partes = duracao.split(":")
    if not duracao or not all(p.isdigit() for p in partes):
        return None
    total = 0
    for p in partes:
        total = total * 60 + int(p)
    return total


def _renderizadores(obj: Any):
    """Cada videoRenderer da página, na ordem (Shorts e anúncios usam outros nomes e ficam de fora)."""
    pilha = [obj]
    while pilha:
        o = pilha.pop()
        if isinstance(o, dict):
            v = o.get("videoRenderer")
            if isinstance(v, dict):
                yield v
            pilha.extend(reversed(list(o.values())))
        elif isinstance(o, list):
            pilha.extend(reversed(o))


def videos_da_pagina(html: str, limite: int = 8) -> list[dict[str, Any]]:
    """Vídeos comuns da página de resultados. Ao vivo (sem duração) entra com segundos None."""
    i = html.find(INICIO_DADOS)
    if i < 0:
        raise ErroBusca("a página do YouTube veio sem a lista de resultados")
    try:
        dados, _ = json.JSONDecoder().raw_decode(html, i + len(INICIO_DADOS))
    except ValueError as e:
        raise ErroBusca("a lista de resultados do YouTube mudou de formato") from e
    videos: list[dict[str, Any]] = []
    vistos: set[str] = set()
    for v in _renderizadores(dados):
        vid = str(v.get("videoId") or "")
        if not ID_VIDEO.match(vid) or vid in vistos:
            continue
        vistos.add(vid)
        duracao = _texto(v.get("lengthText"))
        videos.append({
            "id": vid,
            "titulo": _texto(v.get("title")),
            "canal": _texto(v.get("ownerText")) or _texto(v.get("longBylineText")),
            "duracao": duracao,
            "segundos": _segundos(duracao),
            "imagem": f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg",
        })
        if len(videos) >= limite:
            break
    return videos


async def buscar(session: aiohttp.ClientSession, termo: str, limite: int = 8) -> list[dict[str, Any]]:
    url = f"https://www.youtube.com/results?search_query={quote_plus(termo)}&hl=pt-BR&gl=BR"
    try:
        async with session.get(url, headers={"User-Agent": NAVEGADOR, "Accept-Language": "pt-BR,pt;q=0.9"},
                               cookies={"CONSENT": "YES+"}, timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as r:
            if r.status != 200:
                raise ErroBusca(f"o YouTube respondeu {r.status}")
            html = await r.text()
    except (aiohttp.ClientError, TimeoutError) as e:
        raise ErroBusca("o YouTube não respondeu") from e
    return videos_da_pagina(html, limite)
