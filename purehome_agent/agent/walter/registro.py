"""Manutenção pelo portal (1.16.0): cômodo e nome de uma entidade, gravados no registro do Home Assistant.

Bruno (08/12): "ver se tem entidade que não está vinculada em algum cômodo, conseguir vincular de maneira fácil e isso
passa a informação lá para o Home Assistant". O técnico muda no portal; o Walter busca o pedido e grava aqui pelo
WebSocket do Home Assistant (o REST não mexe no registro). O cômodo que ainda não existe é criado.

Nome de portão, fechadura e alarme não muda por aqui: é pelo nome que o Walter sabe pedir confirmação.
"""
from __future__ import annotations

import logging
from typing import Any, Callable

from .mapa import SENSIVEIS_CLASSES, SENSIVEIS_DOMINIOS, SENSIVEIS_NOMES, normalizar

log = logging.getLogger("purehome.walter")

MAX_PEDIDOS = 500


def protegida(e: Any) -> bool:
    """Entidade que o Walter trata com cuidado pelo tipo, pela classe ou pelo nome."""
    return (e.entity_id.split(".")[0] in SENSIVEIS_DOMINIOS or getattr(e, "classe", "") in SENSIVEIS_CLASSES
            or bool(SENSIVEIS_NOMES.search(normalizar(f"{e.nome} {e.entity_id} {' '.join(e.apelidos)}"))))


async def aplicar(ws_factory: Callable[[], Any], pedidos: list[dict[str, Any]],
                  entidades: dict[str, Any]) -> list[dict[str, Any]]:
    """Grava cada pedido e devolve o resultado de cada um ({entity_id, pedido_em, erro}); erro vazio = gravado."""
    resultados: list[dict[str, Any]] = []
    async with ws_factory() as ws:
        areas = {normalizar(str(a.get("name") or "")): a["area_id"]
                 for a in await ws.call("config/area_registry/list") if a.get("area_id")}
        for p in pedidos[:MAX_PEDIDOS]:
            eid, erro = str(p.get("entity_id") or ""), ""
            try:
                e = entidades.get(eid)
                if e is None:
                    raise ValueError("essa entidade não está mais no Home Assistant")
                mudar: dict[str, Any] = {}
                if p.get("comodo") is not None:
                    comodo = " ".join(str(p["comodo"]).split())[:120]
                    if not comodo:
                        mudar["area_id"] = None
                    else:
                        chave = normalizar(comodo)
                        if chave not in areas:
                            areas[chave] = (await ws.call("config/area_registry/create", name=comodo))["area_id"]
                            log.info("Portal: cômodo %r criado no Home Assistant.", comodo)
                        mudar["area_id"] = areas[chave]
                nome = " ".join(str(p.get("nome") or "").split())[:200]
                if nome:
                    if protegida(e):
                        raise ValueError("nome de portão, porta, fechadura e alarme só muda no Home Assistant")
                    mudar["name"] = nome
                if mudar:
                    await ws.call("config/entity_registry/update", entity_id=eid, **mudar)
                    log.info("Portal: %s atualizada no Home Assistant (%s).", eid, ", ".join(sorted(mudar)))
            except Exception as ex:  # noqa: BLE001 - um pedido com erro não para os outros; o erro aparece no portal
                erro = (str(ex) or type(ex).__name__)[:200]
                log.warning("Portal: não consegui mudar %s: %s", eid, erro)
            resultados.append({"entity_id": eid, "pedido_em": str(p.get("pedido_em") or ""), "erro": erro})
    return resultados
