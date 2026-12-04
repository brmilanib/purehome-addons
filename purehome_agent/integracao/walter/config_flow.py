"""Config flow: lê conexao.json (deixado pelo add-on) e confere a conexão."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .cliente import ClienteWalter, ErroAutenticacao, ErroConexao
from .const import ARQUIVO_CONEXAO, CONF_TOKEN, CONF_URL, DOMAIN


def _ler_conexao() -> dict[str, str]:
    try:
        dados = json.loads((Path(__file__).parent / ARQUIVO_CONEXAO).read_text(encoding="utf-8"))
        return {CONF_URL: str(dados.get("url") or ""), CONF_TOKEN: str(dados.get("token") or "")}
    except (OSError, ValueError):
        return {CONF_URL: "", CONF_TOKEN: ""}


class WalterConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        erros: dict[str, str] = {}
        padrao = await self.hass.async_add_executor_job(_ler_conexao)

        if user_input is not None:
            try:
                await ClienteWalter(self.hass, user_input[CONF_URL], user_input[CONF_TOKEN]).saude()
            except ErroAutenticacao:
                erros["base"] = "invalid_auth"
            except ErroConexao:
                erros["base"] = "cannot_connect"
            else:
                return self.async_create_entry(title="Walter", data=user_input)
            padrao = user_input

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(CONF_URL, default=padrao[CONF_URL]): str,
                vol.Required(CONF_TOKEN, default=padrao[CONF_TOKEN]): str,
            }),
            errors=erros,
        )
