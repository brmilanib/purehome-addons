"""Favoritos e sugestões de automação (1.6.0), sem IA: análise local, em Python, do que cada pessoa pede e quando.

Cada pedido que mudou algo na casa vira uma linha em `usos`, com os passos em formato de ação do HA. Quando a mesma
ação aparece na mesma faixa de horário em vários dias, vira uma sugestão ("Percebi que todo dia por volta das 19h você
pede 'desliga o escritório'. Quer que eu faça isso sozinho?"). A automação só é criada com o sim de um administrador.
"""
from __future__ import annotations

import json
import re
import statistics
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Callable

from .banco import Banco, normalizar

JANELA_DIAS = 14        # olha os últimos 14 dias
MIN_DIAS = 4            # a mesma ação em pelo menos 4 dias diferentes
TOLERANCIA_MIN = 30     # ± 30 min em torno do horário
DIAS_DEPOIS = 7         # "depois": oferece de novo depois disto
FAVORITOS_DIAS = 30
DIAS_UTEIS = ["mon", "tue", "wed", "thu", "fri"]
_ACOES_INTENCAO = {"HassTurnOn": "turn_on", "HassTurnOff": "turn_off"}


def passo(dominio: str, servico: str, dados: dict[str, Any]) -> dict[str, Any]:
    """Um passo no formato de ação do HA (o mesmo das automações e scripts)."""
    if dominio == "esperar":
        return {"delay": {"seconds": float(dados.get("segundos", 0))}}
    resto = {k: v for k, v in dados.items() if k != "entity_id"}
    p: dict[str, Any] = {"action": f"{dominio}.{servico}"}
    if dados.get("entity_id"):
        p["target"] = {"entity_id": dados["entity_id"]}
    if resto:
        p["data"] = resto
    return p


def desfazer_passo(p: dict[str, Any]) -> tuple[str, str, dict[str, Any]] | None:
    """(domínio, serviço, dados) de um passo, para conferir pelo mapa antes de virar automação."""
    if "action" not in p:
        return None
    dominio, _, servico = str(p["action"]).partition(".")
    dados = dict(p.get("data") or {})
    if (p.get("target") or {}).get("entity_id"):
        dados["entity_id"] = p["target"]["entity_id"]
    return dominio, servico, dados


def resolver_intencao(mapa: Any, nome: str, args: dict[str, Any]) -> list[dict[str, Any]] | None:
    """HassTurnOn/HassTurnOff com nome (e cômodo opcional) → homeassistant.turn_on/off na entidade, se o mapa achar
    exatamente uma. Outras intenções do Assist não viram sugestão (contam só para os favoritos)."""
    servico = _ACOES_INTENCAO.get(nome)
    alvo = normalizar(str(args.get("name") or "").strip())
    if mapa is None or servico is None or not alvo:
        return None
    area = normalizar(str(args.get("area") or "").strip())
    achados = [e for e in mapa.mapa.entidades.values()
               if alvo in {normalizar(e.nome), *(normalizar(a) for a in e.apelidos)}
               and (not area or normalizar(e.area) == area)]
    if len(achados) != 1:
        return None
    return [{"action": f"homeassistant.{servico}", "target": {"entity_id": achados[0].entity_id}}]


def chave(passos: list[dict[str, Any]]) -> str:
    return json.dumps(passos, sort_keys=True, ensure_ascii=False)


def chave_crua(nome: str, args: dict[str, Any]) -> str:
    return "?" + json.dumps({"f": nome, "a": args}, sort_keys=True, ensure_ascii=False, default=str)


@dataclass
class Padrao:
    chave: str
    frase: str
    passos: str
    hora: str   # "19:00"
    dias: str   # "semana" ou "todos"


def detectar(banco: Banco, hoje: date, pessoa_id: int | None) -> list[Padrao]:
    """A mesma ação, da mesma pessoa, na mesma faixa de horário (± TOLERANCIA_MIN) em MIN_DIAS dias ou mais."""
    desde = (hoje - timedelta(days=JANELA_DIAS)).isoformat()
    grupos: dict[str, list[tuple]] = {}
    for _, dia, minuto, dia_semana, frase, ch, passos in banco.habitos(desde, pessoa_id):
        if passos:
            grupos.setdefault(ch, []).append((dia, minuto, dia_semana, frase, passos))
    achados = []
    for ch, linhas in grupos.items():
        melhor: list[tuple] = []
        for _, centro, *_ in linhas:
            perto = [x for x in linhas if abs(x[1] - centro) <= TOLERANCIA_MIN]
            if len({x[0] for x in perto}) > len({x[0] for x in melhor}):
                melhor = perto
        if len({x[0] for x in melhor}) < MIN_DIAS:
            continue
        minuto = int(round(statistics.median(x[1] for x in melhor) / 5) * 5) % (24 * 60)
        dias = "semana" if all(x[2] < 5 for x in melhor) else "todos"
        achados.append(Padrao(ch, melhor[-1][3], melhor[-1][4], f"{minuto // 60:02d}:{minuto % 60:02d}", dias))
    return achados


def hora_falada(hora: str) -> str:
    h, m = (int(x) for x in hora.split(":"))
    return f"{h}h{m:02d}" if m else f"{h}h"


def quando_falado(hora: str, dias: str) -> str:
    return f"{'nos dias de semana' if dias == 'semana' else 'todo dia'} por volta das {hora_falada(hora)}"


def sugestao_para_oferecer(banco: Banco, pessoa_id: int | None, admin: bool, hoje: date,
                           seguro: Callable[[list[dict[str, Any]]], bool]) -> tuple | None:
    """Registra os padrões novos desta pessoa e devolve UMA sugestão para oferecer agora (já marcada como oferecida).
    `seguro` diz se os passos podem virar automação (portão, porta, fechadura e alarme nunca)."""
    for p in detectar(banco, hoje, pessoa_id):
        if not banco.ja_sugerido(pessoa_id, p.chave) and seguro(json.loads(p.passos)):
            banco.nova_sugestao(pessoa_id, p.chave, p.frase, p.passos, p.hora, p.dias)
    limite_depois = (datetime.now().astimezone() - timedelta(days=DIAS_DEPOIS)).astimezone().isoformat()
    for s in banco.sugestoes():
        sid, pid, _, _, _, _, _, status, atualizado, _ = s
        dela = pid == pessoa_id
        if (dela and status == "nova") or (dela and status == "depois" and _antes(atualizado, limite_depois)) \
                or (admin and status == "aguardando_admin"):
            banco.marcar_sugestao(sid, "oferecida" if status != "aguardando_admin" else status)
            return banco.sugestao(sid)
    return None


def _antes(a: str, b: str) -> bool:
    try:
        return datetime.fromisoformat(a) <= datetime.fromisoformat(b)
    except ValueError:
        return False


def texto_oferta(s: tuple, admin_pendente: bool) -> str:
    sid, _, _, frase, _, hora, dias, *_ = s
    quando = quando_falado(hora, dias)
    if admin_pendente:
        return (f"Sugestão [{sid}] aceita por alguém da casa e aguardando um administrador: \"{frase}\" {quando}. "
                "Depois de atender o pedido, pergunte em uma frase se pode criar essa automação; com a resposta, use "
                f"automacao_responder com id={sid}.")
    return (f"Sugestão [{sid}] para oferecer depois de atender o pedido, uma vez e sem insistir: \"Percebi que {quando} "
            f"você pede '{frase}'. Quer que eu faça isso sozinho?\" Com a resposta, use automacao_responder com id={sid} "
            "(sim, nao ou depois).")


def object_id(s: tuple) -> str:
    sid, _, _, frase, *_ = s
    base = re.sub(r"[^a-z0-9]+", "_", normalizar(frase)).strip("_")[:30] or "rotina"
    return f"walter_{base}_{sid}"


def automacao(s: tuple, quem_aceitou: str) -> dict[str, Any]:
    """Configuração da automação do HA: gatilho de horário, dias da semana e os mesmos passos do pedido."""
    sid, _, _, frase, passos, hora, dias, *_ = s
    return {
        "id": object_id(s),
        "alias": f"Walter · {frase} ({quando_falado(hora, dias)})",
        "description": f"Criada pelo Walter com o sim de {quem_aceitou or 'um administrador'} (sugestão {sid}).",
        "triggers": [{"trigger": "time", "at": f"{hora}:00"}],
        "conditions": [{"condition": "time", "weekday": DIAS_UTEIS}] if dias == "semana" else [],
        "actions": json.loads(passos),
        "mode": "single",
    }


def texto_favoritos(favoritos: list[tuple[str, int]], nome: str) -> str:
    if not favoritos:
        return ""
    quem = f"de {nome}" if nome else "desta casa (voz sem identificação)"
    return f"Pedidos favoritos {quem}: " + "; ".join(f"\"{f}\" ({n}x)" for f, n in favoritos) + "."
