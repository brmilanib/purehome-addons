"""Entidade stt "Walter (voz)": embrulha o STT de verdade da casa e manda uma cópia do áudio ao add-on (1.8.0).

O texto é sempre o do STT escolhido nas opções da integração; nada muda na transcrição. Se o reconhecimento de voz
estiver ligado no add-on, ele transforma a cópia do áudio numa assinatura de voz e devolve um token; o áudio não é
guardado em lugar nenhum. A entidade de conversa manda o token junto com o texto, para o Walter saber quem falou.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterable
from typing import Any

from homeassistant.components import stt
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import VozRecente, WalterConfigEntry, normalizar
from .cliente import ErroConexao
from .const import CONF_STT_BASE, DOMAIN, MAX_AUDIO_BYTES

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: WalterConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([WalterVozSTT(entry)])


class WalterVozSTT(stt.SpeechToTextEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "voz"

    def __init__(self, entry: WalterConfigEntry) -> None:
        self.entry = entry
        self._attr_unique_id = f"{entry.entry_id}_voz"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="Walter", manufacturer="PureHome",
            model="Agente de voz", entry_type=DeviceEntryType.SERVICE,
        )

    def _base(self) -> Any:
        alvo = str(self.entry.options.get(CONF_STT_BASE) or "")
        if not alvo or alvo == self.entity_id:
            return None
        return stt.async_get_speech_to_text_engine(self.hass, alvo)

    def _da_base(self, nome: str, padrao: list[Any]) -> list[Any]:
        base = self._base()
        return list(getattr(base, nome)) if base is not None else padrao

    @property
    def available(self) -> bool:
        return self._base() is not None

    @property
    def supported_languages(self) -> list[str]:
        return self._da_base("supported_languages", ["pt-BR"])

    @property
    def supported_formats(self) -> list[stt.AudioFormats]:
        return self._da_base("supported_formats", [stt.AudioFormats.WAV])

    @property
    def supported_codecs(self) -> list[stt.AudioCodecs]:
        return self._da_base("supported_codecs", [stt.AudioCodecs.PCM])

    @property
    def supported_bit_rates(self) -> list[stt.AudioBitRates]:
        return self._da_base("supported_bit_rates", [stt.AudioBitRates.BITRATE_16])

    @property
    def supported_sample_rates(self) -> list[stt.AudioSampleRates]:
        return self._da_base("supported_sample_rates", [stt.AudioSampleRates.SAMPLERATE_16000])

    @property
    def supported_channels(self) -> list[stt.AudioChannels]:
        return self._da_base("supported_channels", [stt.AudioChannels.CHANNEL_MONO])

    async def async_process_audio_stream(self, metadata: stt.SpeechMetadata,
                                         stream: AsyncIterable[bytes]) -> stt.SpeechResult:
        base = self._base()
        if base is None:
            _LOGGER.error("Walter (voz): escolha o STT de verdade nas opções da integração Walter")
            return stt.SpeechResult(None, stt.SpeechResultState.ERROR)
        copia = bytearray()
        pcm = metadata.codec == stt.AudioCodecs.PCM and metadata.bit_rate == stt.AudioBitRates.BITRATE_16

        async def repassar() -> AsyncIterable[bytes]:
            async for pedaco in stream:
                if pcm and len(copia) < MAX_AUDIO_BYTES:
                    copia.extend(pedaco[: MAX_AUDIO_BYTES - len(copia)])
                yield pedaco

        if isinstance(base, stt.SpeechToTextEntity):
            resultado = await base.internal_async_process_audio_stream(metadata, repassar())
        else:  # provedor antigo (legacy)
            resultado = await base.async_process_audio_stream(metadata, repassar())
        dados = self.entry.runtime_data
        if resultado.text and copia:
            audio = bytes(copia)
            tarefa = asyncio.create_task(self._token(audio, int(metadata.sample_rate), int(metadata.channel)))
            dados.voz = VozRecente(normalizar(resultado.text), tarefa, time.monotonic())
        copia.clear()
        return resultado

    async def _token(self, audio: bytes, taxa: int, canais: int) -> str | None:
        try:
            return await self.entry.runtime_data.cliente.voz_audio(audio, taxa, canais)
        except ErroConexao as err:
            _LOGGER.warning("Walter (voz): add-on não recebeu o áudio: %s", err)
            return None
