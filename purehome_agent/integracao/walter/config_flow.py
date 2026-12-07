"""Config flow: lê conexao.json (deixado pelo add-on) e confere a conexão."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector

from .cliente import ClienteWalter, ErroAutenticacao, ErroConexao
from .const import ARQUIVO_CONEXAO, CONF_NUVEM, CONF_STT_BASE, CONF_TOKEN, CONF_URL, DOMAIN


def _ler_conexao() -> dict[str, str]:
    try:
        dados = json.loads((Path(__file__).parent / ARQUIVO_CONEXAO).read_text(encoding="utf-8"))
        return {CONF_URL: str(dados.get("url") or ""), CONF_TOKEN: str(dados.get("token") or "")}
    except (OSError, ValueError):
        return {CONF_URL: "", CONF_TOKEN: ""}


class WalterConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return WalterOptionsFlow()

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


class WalterOptionsFlow(OptionsFlow):
    """Reconhecer a voz (1.8.0): qual STT de verdade a entidade "Walter (voz)" embrulha; fala na nuvem (1.9.0)."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data={CONF_STT_BASE: user_input.get(CONF_STT_BASE, ""),
                                                 CONF_NUVEM: bool(user_input.get(CONF_NUVEM, False))})
        proprio = er.async_get(self.hass).async_get_entity_id("stt", DOMAIN, f"{self.config_entry.entry_id}_voz")
        excluir = [proprio] if proprio else []
        atual = self.config_entry.options.get(CONF_STT_BASE)
        chave = vol.Optional(CONF_STT_BASE, description={"suggested_value": atual}) if atual else \
            vol.Optional(CONF_STT_BASE)
        return self.async_show_form(step_id="init", data_schema=vol.Schema({
            chave: selector.EntitySelector(selector.EntitySelectorConfig(domain="stt", exclude_entities=excluir)),
            vol.Optional(CONF_NUVEM, default=bool(self.config_entry.options.get(CONF_NUVEM, False))):
                selector.BooleanSelector(),
        }))
