"""Copia a integração `walter` para custom_components do HA e deixa os dados de conexão para o config flow."""
from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path

log = logging.getLogger("purehome.walter")

ORIGEM_PADRAO = Path(__file__).resolve().parents[2] / "integracao" / "walter"


def pasta_config_ha() -> Path | None:
    """/homeassistant (map homeassistant_config) ou /config, o que existir."""
    candidatos = [os.environ.get("PUREHOME_HA_CONFIG", ""), "/homeassistant", "/config"]
    for c in candidatos:
        if c and Path(c, "configuration.yaml").exists():
            return Path(c)
    return None


def _versao(manifest: Path) -> str:
    try:
        return str(json.loads(manifest.read_text(encoding="utf-8")).get("version") or "")
    except (OSError, ValueError):
        return ""


def instalar(url: str, token: str, origem: Path | None = None, config_ha: Path | None = None) -> str:
    """Devolve 'nova', 'atualizada', 'igual' ou 'sem_config'. 'nova' e 'atualizada' pedem reiniciar o HA."""
    origem = origem or Path(os.environ.get("PUREHOME_INTEGRACAO", "") or ORIGEM_PADRAO)
    config_ha = config_ha or pasta_config_ha()
    if config_ha is None:
        log.warning("Pasta de configuração do Home Assistant não encontrada; a integração Walter não foi instalada.")
        return "sem_config"
    destino = config_ha / "custom_components" / "walter"
    antes = _versao(destino / "manifest.json")
    agora = _versao(origem / "manifest.json")
    if antes == agora and destino.exists():
        estado = "igual"
    else:
        if destino.exists():
            shutil.rmtree(destino)
        shutil.copytree(origem, destino, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        estado = "atualizada" if antes else "nova"
    conexao = destino / "conexao.json"
    conexao.write_text(json.dumps({"url": url, "token": token}), encoding="utf-8")
    conexao.chmod(0o600)
    return estado
