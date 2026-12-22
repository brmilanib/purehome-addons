"""Aprender com os erros (1.7.0): registro dos pedidos que falharam ou que a pessoa corrigiu, e relatório semanal.

Nada de autoalteração: o Walter só registra e relata. O relatório vai para um arquivo no add-on e para o sensor
`sensor.walter_aprendizado` do Home Assistant (depois, o Portal mostra). Tudo fica no equipamento do cliente.
"""
from __future__ import annotations

import json
import logging
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .banco import Banco, normalizar

log = logging.getLogger("purehome.walter")

TIPOS = ("ferramenta_erro", "acao_parou", "conferencia_negativa", "disse_sem_fazer", "nao_conseguiu", "corrigido")
DIAS_RELATORIO = 7
DIAS_GUARDAR = 90
SENSOR = "sensor.walter_aprendizado"

# "não era isso", "não foi isso que eu pedi", "errou", "tá errado", "você entendeu errado", "não é esse"
_CORRECAO = re.compile(
    r"\bnao\s+(?:era|foi|e)\s+(?:isso|esse|essa|assim|o\s+que\s+eu\s+(?:pedi|falei|disse|queria))\b"
    r"|\b(?:voce|vc)\s+(?:errou|entendeu\s+errado|fez\s+errado|se\s+confundiu)\b"
    r"|^(?:errou|errado|ta\s+errado|esta\s+errado|nada\s+a\s+ver)\b"
    r"|\bnao\s+pedi\s+(?:isso|esse|essa)\b"
    r"|\bnao\s+e\s+(?:esse|essa|isso)\s+(?:nao|que)\b"
    # 19/12: "Eu falei pra você desligar o ar-condicionado da loja só." e "Você ligou o ar de novo."
    r"|\b(?:falei|disse|pedi)\s+(?:pra|para)\s+(?:(?:voce|vc)\s+)?\w+(?:\s+\w+){0,6}\s+so\b"
    r"|\b(?:ligou|religou|desligou|acendeu|apagou|abriu|fechou|aumentou|baixou)\b(?:\s+\w+){0,4}\s+de\s+novo\b")
_PONTUACAO = re.compile(r"[^\w\s]")
# casos reais de 15/12: "Meu Deus, ele tá burro" (o Walter chutou uma ação) e "Não, eu quero que apague as luzes brancas"
_RECLAMACAO = re.compile(r"\b(?:ele|voce|vc|walter)\s+(?:ta|esta|e|ficou)\s+(?:muito\s+|meio\s+)?burr[oa]\b"
                         r"|\bque\s+burr[oa]\b")
_NAO_EU_QUERO = re.compile(r"^(?:walter\s+)?nao\s+eu\s+(?:quero|queria|pedi|falei|disse)\b")


def e_correcao(comando: str, resposta_anterior: str = "") -> bool:
    """Sem a resposta anterior, na dúvida conta (só tira do atalho). "Não, eu quero..." depois de uma pergunta do
    Walter é resposta, não correção: não recusa a frase anterior nem registra falha."""
    t = " ".join(_PONTUACAO.sub(" ", normalizar(comando)).split())
    if _CORRECAO.search(t) or _RECLAMACAO.search(t):
        return True
    return bool(_NAO_EU_QUERO.search(t)) and not resposta_anterior.rstrip().endswith("?")


AVISO_CORRECAO = ("Decidido para este pedido: a pessoa disse que o pedido anterior (\"{pedido}\") não saiu como ela "
                  "queria; já ficou registrado para a PureHome melhorar. Peça desculpas em poucas palavras e faça o "
                  "certo se ela disse o que queria; senão pergunte o que era. Reclamação não é \"sim\" para uma "
                  "pergunta sua: não execute nada sem ela dizer o quê.")


def relatorio(banco: Banco, agora: datetime | None = None, dias: int = DIAS_RELATORIO) -> dict[str, Any]:
    agora = agora or datetime.now(timezone.utc)
    desde = (agora - timedelta(days=dias)).astimezone(timezone.utc).isoformat(timespec="seconds")
    falhas = banco.falhas_desde(desde)
    por_tipo = Counter(f["tipo"] for f in falhas)
    ferramentas = Counter(f["ferramenta"] for f in falhas if f["ferramenta"])
    frases = Counter(" ".join(f["frase"].split()) for f in falhas if f["frase"])
    return {
        "gerado": agora.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "periodo_dias": dias,
        "desde": desde,
        "falhas": len(falhas),
        "por_tipo": {t: por_tipo.get(t, 0) for t in TIPOS},
        "ferramentas_com_erro": [{"ferramenta": n, "vezes": c} for n, c in ferramentas.most_common(5)],
        "frases_que_falharam": [{"frase": n, "vezes": c} for n, c in frases.most_common(10)],
        "exemplos": [{"quando": f["quando"], "tipo": f["tipo"], "frase": f["frase"], "detalhe": f["detalhe"][:160]}
                     for f in reversed(falhas[-10:])],
    }


def ler_arquivo(arquivo: Path) -> dict[str, Any] | None:
    try:
        return json.loads(arquivo.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def precisa_gerar(atual: dict[str, Any] | None, agora: datetime) -> bool:
    if not atual or "gerado" not in atual:
        return True
    try:
        gerado = datetime.fromisoformat(str(atual["gerado"]))
    except ValueError:
        return True
    return agora - gerado >= timedelta(days=DIAS_RELATORIO)


async def publicar(ha: Any, rel: dict[str, Any]) -> None:
    """Sensor no HA: estado = falhas da semana; atributos = o resumo (sem os exemplos, que ficam no arquivo)."""
    atributos = {k: v for k, v in rel.items() if k not in ("exemplos", "falhas")}
    atributos.update({"friendly_name": "Walter · aprendizado (falhas da semana)", "icon": "mdi:school",
                      "unit_of_measurement": "falhas"})
    await ha.definir_estado(SENSOR, str(rel["falhas"]), atributos)


async def ciclo(banco: Banco, ha: Any, arquivo: Path, agora: datetime | None = None) -> dict[str, Any]:
    """Uma passada da tarefa de hora em hora: limpa o antigo, gera o relatório se o último tem 7 dias ou mais, grava o
    arquivo e republica o sensor (que some quando o HA reinicia)."""
    agora = agora or datetime.now(timezone.utc)
    banco.limpar_falhas((agora - timedelta(days=DIAS_GUARDAR)).isoformat(timespec="seconds"))
    rel = ler_arquivo(arquivo)
    if precisa_gerar(rel, agora):
        rel = relatorio(banco, agora)
        arquivo.write_text(json.dumps(rel, ensure_ascii=False, indent=2), encoding="utf-8")
        log.info("Walter: relatório semanal gerado (%d falhas em %d dias).", rel["falhas"], DIAS_RELATORIO)
    assert rel is not None
    try:
        await publicar(ha, rel)
    except Exception as e:  # noqa: BLE001 - o HA pode estar reiniciando; tenta na próxima hora
        log.warning("Walter: não consegui publicar %s: %s", SENSOR, e)
    return rel
