"""Entidade stt "Walter (voz)": embrulha o STT de verdade da casa e manda uma cópia do áudio ao add-on (1.8.0).

O texto é sempre o do STT escolhido nas opções da integração; nada muda na transcrição. Se o reconhecimento de voz
estiver ligado no add-on, ele transforma a cópia do áudio numa assinatura de voz e devolve um token; o áudio não é
guardado em lugar nenhum. A entidade de conversa manda o token junto com o texto, para o Walter saber quem falou.

1.9.0: com "Fala na nuvem" ligada nas opções, o áudio inteiro do pedido vai ao add-on, que o manda pelo portal ao Whisper
na nuvem (Groq). Se a nuvem falhar ou demorar, o mesmo áudio é entregue ao STT de verdade, como antes.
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
from .const import CONF_NUVEM, CONF_STT_BASE, DOMAIN, MAX_AUDIO_BYTES, MAX_NUVEM_BYTES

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

    def _nuvem(self) -> bool:
        return bool(self.entry.options.get(CONF_NUVEM))

    @property
    def available(self) -> bool:
        return self._nuvem() or self._base() is not None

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
        pcm = metadata.codec == stt.AudioCodecs.PCM and metadata.bit_rate == stt.AudioBitRates.BITRATE_16
        taxa, canais = int(metadata.sample_rate), int(metadata.channel)

        if self._nuvem() and pcm:
            audio = bytearray()
            async for pedaco in stream:
                audio.extend(pedaco)
            resultado = await self._pela_nuvem(bytes(audio), taxa, canais)
            if resultado is None:
                if base is None:
                    _LOGGER.error("Walter (voz): a nuvem falhou e não há STT de reserva nas opções da integração")
                    return stt.SpeechResult(None, stt.SpeechResultState.ERROR)
                resultado = await self._na_base(base, metadata, _repetir(bytes(audio)))
            self._lembrar_voz(resultado, bytes(audio[:MAX_AUDIO_BYTES]), taxa, canais)
            return resultado

        if base is None:
            _LOGGER.error("Walter (voz): escolha o STT de verdade nas opções da integração Walter")
            return stt.SpeechResult(None, stt.SpeechResultState.ERROR)
        copia = bytearray()

        async def repassar() -> AsyncIterable[bytes]:
            async for pedaco in stream:
                if pcm and len(copia) < MAX_AUDIO_BYTES:
                    copia.extend(pedaco[: MAX_AUDIO_BYTES - len(copia)])
                yield pedaco

        resultado = await self._na_base(base, metadata, repassar())
        self._lembrar_voz(resultado, bytes(copia), taxa, canais)
        return resultado

    async def _pela_nuvem(self, audio: bytes, taxa: int, canais: int) -> stt.SpeechResult | None:
        """Texto da nuvem; None = usar o STT de reserva (falhou, demorou ou o áudio é longo demais)."""
        if not audio or len(audio) > MAX_NUVEM_BYTES:
            return None
        inicio = time.monotonic()
        try:
            texto = await self.entry.runtime_data.cliente.voz_texto(audio, taxa, canais)
        except ErroConexao as err:
            _LOGGER.warning("Walter (voz): fala na nuvem falhou (%s); usando o STT de reserva", err)
            return None
        _LOGGER.debug("Walter (voz): nuvem em %.2f s", time.monotonic() - inicio)
        return stt.SpeechResult(texto, stt.SpeechResultState.SUCCESS)

    @staticmethod
    async def _na_base(base: Any, metadata: stt.SpeechMetadata, audio: AsyncIterable[bytes]) -> stt.SpeechResult:
        if isinstance(base, stt.SpeechToTextEntity):
            return await base.internal_async_process_audio_stream(metadata, audio)
        return await base.async_process_audio_stream(metadata, audio)  # provedor antigo (legacy)

    def _lembrar_voz(self, resultado: stt.SpeechResult, audio: bytes, taxa: int, canais: int) -> None:
        if resultado.text and audio:
            tarefa = asyncio.create_task(self._token(audio, taxa, canais))
            self.entry.runtime_data.voz = VozRecente(normalizar(resultado.text), tarefa, time.monotonic())

    async def _token(self, audio: bytes, taxa: int, canais: int) -> str | None:
        try:
            return await self.entry.runtime_data.cliente.voz_audio(audio, taxa, canais)
        except ErroConexao as err:
            _LOGGER.warning("Walter (voz): add-on não recebeu o áudio: %s", err)
            return None


async def _repetir(audio: bytes, pedaco: int = 3200) -> AsyncIterable[bytes]:
    """Entrega de novo, em pedaços de 100 ms, o áudio já recebido (para o STT de reserva)."""
    for i in range(0, len(audio), pedaco):
        yield audio[i: i + pedaco]
