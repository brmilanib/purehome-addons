"""Testes da integração `walter` dentro de um Home Assistant de teste (pytest-homeassistant-custom-component).

Rodar (na pasta purehome_agent/tests_ha):  pytest -q
O add-on é simulado com o aioclient_mock; a ferramenta HassTurnOn é a do Assist de verdade.
"""
from __future__ import annotations

import asyncio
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


async def test_resposta_demorada_fala_frase_de_espera_antes(hass: HomeAssistant, aioclient_mock) -> None:
    from custom_components.walter import conversation as conv
    from custom_components.walter.const import FRASES_ESPERA

    entry = await _preparar(hass)

    async def devagar(*_a, **_k) -> dict:
        await asyncio.sleep(0.05)
        return {"tipo": "resposta", "texto": "Tem três carros.", "continuar": False}

    entry.runtime_data.cliente.conversar = devagar
    faladas: list[str] = []
    original = conv._Espera.falar

    async def espiar(self, texto: str, espera: bool = False) -> None:
        faladas.append(texto)
        await original(self, texto, espera)

    with patch.object(conv, "ESPERA_FALA_S", 0.01), patch.object(conv._Espera, "falar", espiar):
        r = await conversation.async_converse(hass, "vai chover hoje", None, Context(), language="pt-BR",
                                              agent_id="conversation.walter")
    assert faladas[0] in FRASES_ESPERA and faladas[1] == "Tem três carros."
    assert r.response.speech["plain"]["speech"] == "Tem três carros."


async def test_pergunta_de_camera_fala_na_hora_e_liga_a_fala_em_fluxo(hass: HomeAssistant, aioclient_mock) -> None:
    from homeassistant.helpers import chat_session

    from custom_components.walter.const import FRASES_CAMERA

    entry = await _preparar(hass)

    async def devagar(*_a, **_k) -> dict:
        await asyncio.sleep(0.05)
        return {"tipo": "resposta", "texto": "Tem três carros.", "continuar": False}

    entry.runtime_data.cliente.conversar = devagar
    deltas: list[dict] = []
    # como o pipeline de voz do HA: a frase curta precisa vir seguida de tool_calls para a fala começar na hora
    with chat_session.async_get_chat_session(hass) as sessao, conversation.async_get_chat_log(
        hass, sessao, chat_log_delta_listener=lambda _log, d: deltas.append(d)
    ):
        r = await conversation.async_converse(hass, "quantos carros tem na frente", sessao.conversation_id, Context(),
                                              language="pt-BR", agent_id="conversation.walter")
    falas = [d["content"] for d in deltas if d.get("content")]
    assert falas[0] in FRASES_CAMERA and falas[-1] == "Tem três carros."
    i = next(n for n, d in enumerate(deltas) if d.get("content") == falas[0])
    assert any(d.get("tool_calls") for d in deltas[i:]), deltas
    assert r.response.speech["plain"]["speech"] == "Tem três carros."
    # a conversa segue normal depois (a chamada "aguardar" fica no histórico sem atrapalhar)
    r2 = await conversation.async_converse(hass, "e agora", r.conversation_id, Context(), language="pt-BR",
                                           agent_id="conversation.walter")
    assert r2.response.speech["plain"]["speech"] == "Tem três carros."


def test_frase_de_espera_nao_repete_seguida() -> None:
    from custom_components.walter.conversation import _Espera

    frases = [_Espera.sortear(True) for _ in range(30)]
    assert all(a != b for a, b in zip(frases, frases[1:]))


async def test_resposta_rapida_sem_frase_de_espera(hass: HomeAssistant, aioclient_mock) -> None:
    from custom_components.walter import conversation as conv

    await _preparar(hass)
    aioclient_mock.post(f"{URL}/v1/conversa", json={"tipo": "resposta", "texto": "Oi!", "continuar": False})
    with patch.object(conv._Espera, "falar", side_effect=AssertionError("não devia falar")):
        r = await conversation.async_converse(hass, "oi", None, Context(), language="pt-BR",
                                              agent_id="conversation.walter")
    assert r.response.speech["plain"]["speech"] == "Oi!"


async def test_script_de_acao_dispara_e_responde_sem_esperar(hass: HomeAssistant, aioclient_mock) -> None:
    import time as _t

    await _preparar(hass)
    ligar = async_mock_service(hass, "light", "turn_on")
    assert await async_setup_component(hass, "script", {"script": {
        "luzes_devagar": {"alias": "Luzes devagar", "sequence": [{"delay": {"seconds": 5}},
                                                                    {"action": "light.turn_on"}]},
    }})
    async_expose_entity(hass, conversation.DOMAIN, "script.luzes_devagar", True)
    aioclient_mock.post(f"{URL}/v1/conversa", json={
        "tipo": "ferramentas", "rodada": "r1", "chamadas": [{"id": "t1", "nome": "script__luzes_devagar", "args": {}}]})
    aioclient_mock.post(f"{URL}/v1/continuar", json={"tipo": "resposta", "texto": "Pronto.", "continuar": False})

    inicio = _t.monotonic()
    r = await conversation.async_converse(hass, "apaga as luzes", None, Context(), language="pt-BR",
                                          agent_id="conversation.walter")
    assert _t.monotonic() - inicio < 2  # não esperou os 5 s do script
    assert r.response.speech["plain"]["speech"] == "Pronto."
    resultado = aioclient_mock.mock_calls[1][2]["resultados"][0]
    assert resultado["id"] == "t1" and resultado["erro"] is False and resultado["conteudo"]["success"] is True
    for _ in range(5):
        await asyncio.sleep(0)
    assert hass.states.get("script.luzes_devagar").state == "on" and not ligar  # segue rodando depois da resposta
    await hass.async_block_till_done()
    assert len(ligar) == 1  # e termina sozinho


async def test_script_nao_exposto_nao_e_disparado(hass: HomeAssistant, aioclient_mock) -> None:
    await _preparar(hass)
    ligar = async_mock_service(hass, "light", "turn_on")
    assert await async_setup_component(hass, "script", {"script": {
        "secreto": {"alias": "Secreto", "sequence": [{"action": "light.turn_on"}]}}})
    async_expose_entity(hass, conversation.DOMAIN, "script.secreto", False)
    aioclient_mock.post(f"{URL}/v1/conversa", json={
        "tipo": "ferramentas", "rodada": "r1", "chamadas": [{"id": "t1", "nome": "script__secreto", "args": {}}]})
    aioclient_mock.post(f"{URL}/v1/continuar", json={"tipo": "resposta", "texto": "Não deu.", "continuar": False})
    await conversation.async_converse(hass, "roda o secreto", None, Context(), language="pt-BR",
                                      agent_id="conversation.walter")
    await hass.async_block_till_done()
    assert aioclient_mock.mock_calls[1][2]["resultados"][0]["erro"] is True
    assert not ligar


async def test_comando_com_carro_nao_fala_frase_de_camera(hass: HomeAssistant) -> None:
    from custom_components.walter.conversation import _Espera

    assert _Espera(None, None, "quantos carros tem na frente da loja").camera
    assert _Espera(None, None, "Tem alguém no portão?").camera
    assert not _Espera(None, None, "liga a tomada do carro").camera
    assert not _Espera(None, None, "Walter, acende a luz para alguém").camera


async def test_comando_fala_primeiro_menos_portao_e_porta(hass: HomeAssistant) -> None:
    from custom_components.walter.const import FRASES_COMANDO
    from custom_components.walter.conversation import _Espera

    assert _Espera(None, None, "Ei Walter, desliga a luz e põe uma música").comando
    assert not _Espera(None, None, "abre o portão").comando      # pode voltar com "tem certeza?"
    assert not _Espera(None, None, "fecha a porta de rolo").comando
    assert not _Espera(None, None, "vai chover hoje").comando    # pergunta: segue com a frase de espera dos 2 s
    assert _Espera.sortear(False, True) in FRASES_COMANDO


async def test_falha_na_frase_de_espera_nao_cala_a_resposta(hass: HomeAssistant, aioclient_mock) -> None:
    from custom_components.walter import conversation as conv

    entry = await _preparar(hass)

    async def devagar(*_a, **_k) -> dict:
        await asyncio.sleep(0.05)
        return {"tipo": "resposta", "texto": "Tem três carros.", "continuar": False}

    async def quebrada(self, texto: str, espera: bool = False) -> None:
        raise RuntimeError("fala em fluxo fora")

    entry.runtime_data.cliente.conversar = devagar
    with patch.object(conv, "ESPERA_FALA_S", 0.01), patch.object(conv._Espera, "falar", quebrada):
        r = await conversation.async_converse(hass, "vai chover hoje", None, Context(), language="pt-BR",
                                              agent_id="conversation.walter")
    assert r.response.speech["plain"]["speech"] == "Tem três carros."


def test_so_script_de_acao_e_disparado() -> None:
    from custom_components.walter.conversation import _dispara

    assert _dispara("script__abrir_portao") and not _dispara("script__verificar_portao")
    assert not _dispara("HassTurnOn")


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


# ───────────── 1.8.0: entidade "Walter (voz)" ─────────────

async def _stt_base(hass: HomeAssistant) -> object:
    from homeassistant.components import stt

    class STTFalso(stt.SpeechToTextEntity):
        _attr_name = "STT de teste"
        _attr_unique_id = "stt_teste"
        recebido = b""

        supported_languages = ["pt-BR"]
        supported_formats = [stt.AudioFormats.WAV]
        supported_codecs = [stt.AudioCodecs.PCM]
        supported_bit_rates = [stt.AudioBitRates.BITRATE_16]
        supported_sample_rates = [stt.AudioSampleRates.SAMPLERATE_16000]
        supported_channels = [stt.AudioChannels.CHANNEL_MONO]

        async def async_process_audio_stream(self, metadata, stream):
            async for pedaco in stream:
                self.recebido += pedaco
            return stt.SpeechResult("Abre o portão", stt.SpeechResultState.SUCCESS)

    base = STTFalso()
    await hass.data[stt.DATA_COMPONENT].async_add_entities([base])
    return base


async def test_opcoes_escolhem_o_stt_de_verdade(hass: HomeAssistant) -> None:
    entry = await _preparar(hass)
    base = await _stt_base(hass)
    r = await hass.config_entries.options.async_init(entry.entry_id)
    assert r["type"] is FlowResultType.FORM
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"stt_base": base.entity_id})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {"stt_base": base.entity_id, "stt_nuvem": False}


async def test_stt_do_walter_repassa_o_audio_e_a_conversa_leva_o_token(hass: HomeAssistant, aioclient_mock) -> None:
    import base64

    from homeassistant.components import stt
    from homeassistant.helpers import entity_registry as er

    entry = await _preparar(hass)
    base = await _stt_base(hass)
    hass.config_entries.async_update_entry(entry, options={"stt_base": base.entity_id})
    await hass.async_block_till_done()  # recarrega com a opção nova
    entry = hass.config_entries.async_get_entry(entry.entry_id)
    voz_id = er.async_get(hass).async_get_entity_id("stt", "walter", f"{entry.entry_id}_voz")
    walter = stt.async_get_speech_to_text_entity(hass, voz_id)
    assert walter is not None and walter.available
    assert walter.supported_languages == ["pt-BR"]

    aioclient_mock.post(f"{URL}/v1/voz/audio", json={"token": "tok-voz"})
    aioclient_mock.post(f"{URL}/v1/conversa", json={"tipo": "resposta", "texto": "Oi!", "continuar": False})
    audio = bytes(range(256)) * 50

    async def pedacos():
        for i in range(0, len(audio), 1000):
            yield audio[i: i + 1000]

    meta = stt.SpeechMetadata(language="pt-BR", format=stt.AudioFormats.WAV, codec=stt.AudioCodecs.PCM,
                              bit_rate=stt.AudioBitRates.BITRATE_16, sample_rate=stt.AudioSampleRates.SAMPLERATE_16000,
                              channel=stt.AudioChannels.CHANNEL_MONO)
    r = await walter.internal_async_process_audio_stream(meta, pedacos())
    assert r.text == "Abre o portão"                # o texto é o do STT de verdade
    assert base.recebido == audio                    # que recebeu o áudio inteiro
    await conversation.async_converse(hass, "Abre o portão.", None, Context(), language="pt-BR",
                                      agent_id="conversation.walter")
    chamadas = {str(c[1]).rsplit("/", 1)[-1]: c[2] for c in aioclient_mock.mock_calls}
    assert base64.b64decode(chamadas["audio"]["audio"]) == audio
    assert chamadas["audio"]["taxa"] == 16000
    assert chamadas["conversa"]["voz_token"] == "tok-voz"

    # outro texto (não veio deste áudio) e token já usado: vai sem token
    await conversation.async_converse(hass, "Abre o portão.", None, Context(), language="pt-BR",
                                      agent_id="conversation.walter")
    assert aioclient_mock.mock_calls[-1][2]["voz_token"] is None


async def test_stt_do_walter_sem_base_configurada(hass: HomeAssistant) -> None:
    from homeassistant.helpers import entity_registry as er

    entry = await _preparar(hass)
    voz_id = er.async_get(hass).async_get_entity_id("stt", "walter", f"{entry.entry_id}_voz")
    assert hass.states.get(voz_id).state == "unavailable"


# ───────────── 1.9.0: fala na nuvem, com o STT de verdade como reserva ─────────────

async def _walter_na_nuvem(hass: HomeAssistant, com_base: bool = True):
    from homeassistant.components import stt
    from homeassistant.helpers import entity_registry as er

    entry = await _preparar(hass)
    base = await _stt_base(hass) if com_base else None
    hass.config_entries.async_update_entry(
        entry, options={"stt_base": base.entity_id if base else "", "stt_nuvem": True})
    await hass.async_block_till_done()
    voz_id = er.async_get(hass).async_get_entity_id("stt", "walter", f"{entry.entry_id}_voz")
    return stt.async_get_speech_to_text_entity(hass, voz_id), base


def _meta_e_audio():
    from homeassistant.components import stt

    meta = stt.SpeechMetadata(language="pt-BR", format=stt.AudioFormats.WAV, codec=stt.AudioCodecs.PCM,
                              bit_rate=stt.AudioBitRates.BITRATE_16, sample_rate=stt.AudioSampleRates.SAMPLERATE_16000,
                              channel=stt.AudioChannels.CHANNEL_MONO)
    audio = bytes(range(256)) * 50

    async def pedacos():
        for i in range(0, len(audio), 1000):
            yield audio[i: i + 1000]

    return meta, audio, pedacos


async def test_nuvem_responde_e_o_stt_local_nem_e_chamado(hass: HomeAssistant, aioclient_mock) -> None:
    import base64

    walter, base = await _walter_na_nuvem(hass)
    aioclient_mock.post(f"{URL}/v1/voz/texto", json={"texto": "Liga a luz da sala"})
    aioclient_mock.post(f"{URL}/v1/voz/audio", json={"token": None})
    meta, audio, pedacos = _meta_e_audio()
    r = await walter.internal_async_process_audio_stream(meta, pedacos())
    assert r.text == "Liga a luz da sala"
    assert base.recebido == b""
    corpo = next(c[2] for c in aioclient_mock.mock_calls if str(c[1]).endswith("/v1/voz/texto"))
    assert base64.b64decode(corpo["audio"]) == audio and corpo["taxa"] == 16000


async def test_nuvem_falha_e_o_stt_local_recebe_o_audio_inteiro(hass: HomeAssistant, aioclient_mock) -> None:
    walter, base = await _walter_na_nuvem(hass)
    aioclient_mock.post(f"{URL}/v1/voz/texto", status=502, json={"erro": "Groq fora"})
    aioclient_mock.post(f"{URL}/v1/voz/audio", json={"token": None})
    meta, audio, pedacos = _meta_e_audio()
    r = await walter.internal_async_process_audio_stream(meta, pedacos())
    assert r.text == "Abre o portão"
    assert base.recebido == audio


async def test_nuvem_sem_reserva_fica_disponivel_e_erro_quando_falha(hass: HomeAssistant, aioclient_mock) -> None:
    from homeassistant.components import stt

    walter, _ = await _walter_na_nuvem(hass, com_base=False)
    assert walter.available
    aioclient_mock.post(f"{URL}/v1/voz/texto", status=503, json={"erro": "x"})
    meta, _, pedacos = _meta_e_audio()
    r = await walter.internal_async_process_audio_stream(meta, pedacos())
    assert r.result is stt.SpeechResultState.ERROR


async def test_buscar_youtube_devolve_lista(hass: HomeAssistant, aioclient_mock) -> None:
    """1.16.31: o cartão do telão chama walter.buscar_youtube e recebe a lista de vídeos."""
    import json as _json

    await _preparar(hass)
    dados = {"contents": [{"videoRenderer": {"videoId": "Abc-_123XYZ", "title": {"runs": [{"text": "Show"}]},
                                             "ownerText": {"runs": [{"text": "Canal"}]},
                                             "lengthText": {"simpleText": "4:05"}}}]}
    aioclient_mock.get("https://www.youtube.com/results", text="var ytInitialData = " + _json.dumps(dados) + ";")
    r = await hass.services.async_call("walter", "buscar_youtube", {"termo": "show"}, blocking=True,
                                       return_response=True)
    assert r["videos"][0]["id"] == "Abc-_123XYZ"
    assert r["videos"][0]["segundos"] == 245
