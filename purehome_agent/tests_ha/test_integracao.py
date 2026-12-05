"""Testes da integração `walter` dentro de um Home Assistant de teste (pytest-homeassistant-custom-component).

Rodar (na pasta purehome_agent/tests_ha):  pytest -q
O add-on é simulado com o aioclient_mock; a ferramenta HassTurnOn é a do Assist de verdade.
"""
from __future__ import annotations

from unittest.mock import patch

from homeassistant.components import conversation
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import Context, HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

URL = "http://addon-teste:8099"
DADOS = {"url": URL, "token": "tok"}


async def _preparar(hass: HomeAssistant) -> MockConfigEntry:
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})
    assert await async_setup_component(hass, "intent", {})
    entry = MockConfigEntry(domain="walter", data=DADOS, unique_id="walter")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_config_flow_preenche_e_valida(hass: HomeAssistant, aioclient_mock) -> None:
    assert await async_setup_component(hass, "homeassistant", {})
    aioclient_mock.get(f"{URL}/v1/saude", json={"ok": True})
    with patch("custom_components.walter.config_flow._ler_conexao", return_value=DADOS):
        r = await hass.config_entries.flow.async_init("walter", context={"source": SOURCE_USER})
        assert r["type"] is FlowResultType.FORM
        padroes = {str(k): k.default() for k in r["data_schema"].schema}
        assert padroes == DADOS
        with patch("custom_components.walter.async_setup_entry", return_value=True):
            r = await hass.config_entries.flow.async_configure(r["flow_id"], DADOS)
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert r["data"] == DADOS
    assert aioclient_mock.mock_calls[0][3] == {"Authorization": "Bearer tok"}


async def test_config_flow_token_errado(hass: HomeAssistant, aioclient_mock) -> None:
    assert await async_setup_component(hass, "homeassistant", {})
    aioclient_mock.get(f"{URL}/v1/saude", status=401)
    with patch("custom_components.walter.config_flow._ler_conexao", return_value=DADOS):
        r = await hass.config_entries.flow.async_init("walter", context={"source": SOURCE_USER})
        r = await hass.config_entries.flow.async_configure(r["flow_id"], DADOS)
    assert r["errors"] == {"base": "invalid_auth"}


async def test_conversa_executa_ferramenta_do_assist(hass: HomeAssistant, aioclient_mock) -> None:
    await _preparar(hass)
    hass.states.async_set("light.escritorio", "off", {"friendly_name": "Escritório"})
    async_expose_entity(hass, conversation.DOMAIN, "light.escritorio", True)
    ligar = async_mock_service(hass, "light", "turn_on")

    aioclient_mock.post(f"{URL}/v1/conversa", json={
        "tipo": "ferramentas", "rodada": "r1",
        "chamadas": [{"id": "t1", "nome": "intent__HassTurnOn", "args": {"name": "Escritório"}}],
    })
    aioclient_mock.post(f"{URL}/v1/continuar", json={"tipo": "resposta", "texto": "Pronto, liguei o escritório.", "continuar": False})

    r = await conversation.async_converse(hass, "liga o escritório", None, Context(), language="pt-BR",
                                          agent_id="conversation.walter")
    await hass.async_block_till_done()

    assert r.response.speech["plain"]["speech"] == "Pronto, liguei o escritório."
    assert r.continue_conversation is False
    assert len(ligar) == 1 and ligar[0].data["entity_id"] == ["light.escritorio"]

    pedido = aioclient_mock.mock_calls[0][2]
    assert pedido["texto"] == "liga o escritório"
    nomes = {f["name"] for f in pedido["ferramentas"]}
    assert "intent__HassTurnOn" in nomes
    assert all(f["input_schema"].get("type") == "object" for f in pedido["ferramentas"])
    assert "Escritório" in pedido["prompt_ha"]  # entidades expostas vão no contexto

    continuacao = aioclient_mock.mock_calls[1][2]
    assert continuacao["rodada"] == "r1"
    assert continuacao["resultados"][0]["id"] == "t1"
    assert continuacao["resultados"][0]["erro"] is False


async def test_pergunta_mantem_conversa_aberta(hass: HomeAssistant, aioclient_mock) -> None:
    await _preparar(hass)
    aioclient_mock.post(f"{URL}/v1/conversa", json={"tipo": "resposta", "texto": "Qual cômodo?", "continuar": True})
    r = await conversation.async_converse(hass, "liga a luz", None, Context(), language="pt-BR",
                                          agent_id="conversation.walter")
    assert r.response.speech["plain"]["speech"] == "Qual cômodo?"
    assert r.continue_conversation is True


async def test_addon_fora_do_ar(hass: HomeAssistant, aioclient_mock) -> None:
    await _preparar(hass)
    aioclient_mock.post(f"{URL}/v1/conversa", status=502)
    r = await conversation.async_converse(hass, "oi", None, Context(), language="pt-BR", agent_id="conversation.walter")
    assert "add-on PureHome" in r.response.speech["plain"]["speech"]


async def test_ferramenta_inexistente_volta_como_erro(hass: HomeAssistant, aioclient_mock) -> None:
    await _preparar(hass)
    aioclient_mock.post(f"{URL}/v1/conversa", json={
        "tipo": "ferramentas", "rodada": "r1", "chamadas": [{"id": "t1", "nome": "NaoExiste", "args": {}}],
    })
    aioclient_mock.post(f"{URL}/v1/continuar", json={"tipo": "resposta", "texto": "Não consegui.", "continuar": False})
    r = await conversation.async_converse(hass, "faz algo", None, Context(), language="pt-BR", agent_id="conversation.walter")
    assert r.response.speech["plain"]["speech"] == "Não consegui."
    assert aioclient_mock.mock_calls[1][2]["resultados"][0]["erro"] is True


async def test_descarregar(hass: HomeAssistant) -> None:
    entry = await _preparar(hass)
    assert hass.states.get("conversation.walter") is not None
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_manda_usuario_e_dispositivo(hass: HomeAssistant, aioclient_mock, hass_admin_user) -> None:
    from homeassistant.helpers import area_registry as ar, device_registry as dr

    entry = await _preparar(hass)
    area = ar.async_get(hass).async_create("Escritório")
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={("walter", "sat1")},
                                                 name="Walter Mac mini")
    dr.async_get(hass).async_update_device(dev.id, area_id=area.id)
    aioclient_mock.post(f"{URL}/v1/conversa", json={"tipo": "resposta", "texto": "Oi!", "continuar": False})

    await conversation.async_converse(hass, "oi", None, Context(user_id=hass_admin_user.id), language="pt-BR",
                                      agent_id="conversation.walter", device_id=dev.id)
    pedido = aioclient_mock.mock_calls[0][2]
    assert pedido["usuario"] == {"id": hass_admin_user.id, "nome": hass_admin_user.name, "admin": True}
    assert pedido["dispositivo"] == {"id": dev.id, "nome": "Walter Mac mini", "area": "Escritório"}

    # sem usuário logado e sem satélite (ex.: automação), os dois vão vazios
    await conversation.async_converse(hass, "oi", None, Context(), language="pt-BR", agent_id="conversation.walter")
    pedido = aioclient_mock.mock_calls[1][2]
    assert (pedido["usuario"], pedido["dispositivo"]) == (None, None)
