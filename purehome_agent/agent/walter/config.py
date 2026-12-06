"""Opções do módulo Walter (lidas do mesmo /data/options.json do add-on)."""
from __future__ import annotations

import json
import secrets
from dataclasses import dataclass
from pathlib import Path

from ..config import data_dir

MODELO_PADRAO = "claude-haiku-5-5"
PORTA = 8099
LIMITE_BUSCAS_PADRAO = 50


@dataclass
class OpcoesWalter:
    ativo: bool = False
    persona: str = "walter"
    anthropic_api_key: str = ""
    modelo: str = MODELO_PADRAO
    esforco: str = "low"
    lista_compras: str = ""
    instrucoes_extras: str = ""
    pesquisa_web: bool = True
    limite_buscas_dia: int = LIMITE_BUSCAS_PADRAO
    entidade_clima: str = ""
    mapa_da_casa: bool = True
    cenas_pela_voz: bool = False
    voz_reconhecer: bool = False      # 1.8.0: reconhecer quem fala pela voz
    acoes_sensiveis: str = "app"  # portão/porta/fechadura/alarme: "app" (só logado), "voz" ou "livre"


def _modo_sensivel(valor: object) -> str:
    v = str(valor or "").strip().lower()
    return v if v in ("app", "voz", "livre") else "app"  # na dúvida, o mais seguro


def carregar(caminho: Path | None = None) -> OpcoesWalter:
    caminho = caminho or data_dir() / "options.json"
    try:
        raw = json.loads(caminho.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    persona = str(raw.get("persona") or "walter").strip().lower()
    if persona == "aluna":  # nome antigo (1.1.0)
        persona = "luna"
    esforco = str(raw.get("esforco") or "low").strip().lower()
    try:
        limite = max(0, int(raw.get("limite_buscas_dia", LIMITE_BUSCAS_PADRAO)))
    except (TypeError, ValueError):
        limite = LIMITE_BUSCAS_PADRAO
    return OpcoesWalter(
        ativo=bool(raw.get("walter_ativo")),
        persona=persona if persona in ("walter", "luna") else "walter",
        anthropic_api_key=str(raw.get("anthropic_api_key") or "").strip(),
        modelo=str(raw.get("modelo") or MODELO_PADRAO).strip(),
        esforco=esforco if esforco in ("low", "medium", "high") else "low",
        lista_compras=str(raw.get("lista_compras") or "").strip(),
        instrucoes_extras=str(raw.get("instrucoes_extras") or "").strip(),
        pesquisa_web=bool(raw.get("pesquisa_web", True)),  # instalações da 1.2.0 não têm a chave: vale o padrão
        limite_buscas_dia=limite,
        entidade_clima=str(raw.get("entidade_clima") or "").strip(),
        mapa_da_casa=bool(raw.get("mapa_da_casa", True)),
        cenas_pela_voz=bool(raw.get("cenas_pela_voz", False)),
        voz_reconhecer=bool(raw.get("voz_reconhecer", False)),
        acoes_sensiveis=_modo_sensivel(raw.get("acoes_sensiveis")),
    )


def token_local(pasta: Path | None = None) -> str:
    """Token que a integração usa para falar com o add-on. Gerado uma vez e guardado em /data (permissão 600)."""
    caminho = (pasta or data_dir()) / "walter_token"
    try:
        tok = caminho.read_text(encoding="utf-8").strip()
        if tok:
            return tok
    except OSError:
        pass
    tok = secrets.token_urlsafe(32)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(tok, encoding="utf-8")
    caminho.chmod(0o600)
    return tok
