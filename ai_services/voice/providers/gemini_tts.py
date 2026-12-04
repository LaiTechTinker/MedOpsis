from __future__ import annotations

import asyncio
import base64
import logging
import random
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from google import genai

from ai_services.core.config import settings
from ai_services.voice.audio_pcm import validate_pcm16
from ai_services.voice.exceptions import (
    TTSAudioError,
    TTSConfigurationError,
    TTSInputError,
    TTSProviderError,
    TTSProviderRateLimitError,
    TTSProviderTimeoutError,
)


logger = logging.getLogger(__name__)

SUPPORTED_LANGUAGES = {"en", "yo", "ha", "ig"}


@dataclass(frozen=True, slots=True)
class GeminiTTSAudio:
    audio: bytes
    audio_format: str
    sample_rate: int
    channels: int
    language: str
    provider_metadata: dict[str, object]


class GeminiTTSProvider:
    """Streaming Gemini 3.8 TTS provider adapter."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        voice: str | None = None,
        timeout_seconds: float | None = None,
        max_text_chars: int | None = None,
        max_retries: int | None = None,
        client: Any | None = None,
    ) -> None:
        self.api_key = (api_key or settings.GEMINI_API_KEY).strip()
        if not self.api_key:
            raise TTSConfigurationError(
                "GEMINI_API_KEY is required for Gemini TTS."
            )

        self.model = model or settings.GEMINI_TTS_MODEL
        self.voice = voice or settings.GEMINI_TTS_VOICE
        self.timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else settings.GEMINI_TTS_REQUEST_TIMEOUT_SECONDS
        )
        self.max_text_chars = (
            max_text_chars
            if max_text_chars is not None
            else settings.GEMINI_TTS_MAX_TEXT_CHARS
        )
        self.max_retries = (
            max_retries
            if max_retries is not None
            else settings.GEMINI_TTS_MAX_RETRIES
        )
        self.client = client or genai.Client(api_key=self.api_key)

    def _normalize_language(self, language: str) -> str:
        normalized = language.strip().lower()
        if normalized not in SUPPORTED_LANGUAGES:
            raise TTSInputError(
                "language must be one of: en, yo, ha, ig"
            )
        return normalized

    async def _collect_text(self, text: AsyncIterator[str]) -> str:
        chunks: list[str] = []
        total = 0
        async for chunk in text:
            if not isinstance(chunk, str):
                raise TTSInputError("TTS text chunks must be strings.")
            total += len(chunk)
            if total > self.max_text_chars:
                raise TTSInputError(
                    f"TTS text exceeds GEMINI_TTS_MAX_TEXT_CHARS "
                    f"({self.max_text_chars})."
                )
            chunks.append(chunk)

        complete_text = "".join(chunks).strip()
        if not complete_text:
            raise TTSInputError("TTS text must be non-empty.")
        return complete_text
   #this code block receives an event from Gemini and extracts the actual audio data from it.
    def _event_audio(self, event: Any) -> bytes | None:
        """
        this code section extract the audio data from the event received from Gemini TTS.
        It checks if the event is a dictionary or an object with attributes, and then looks for
        for example:
        event = {
    "event_type": "step.delta",
    "delta": {
        "type": "audio",
        "data": "SGVsbG8..."
    }
}
        """
        if isinstance(event, dict):
            event_type = event.get("event_type")
            delta = event.get("delta")
            if isinstance(delta, dict):
                delta_type = delta.get("type")
                data = delta.get("data")
            else:
                delta_type = None
                data = None
        else:
            event_type = getattr(event, "event_type", None)
            delta = getattr(event, "delta", None)
            delta_type = getattr(delta, "type", None)
            data = getattr(delta, "data", None)

        if event_type != "step.delta" or delta_type != "audio":
            return None
        if not data:
            return None

        if isinstance(data, bytes):
            return data
        if isinstance(data, str):
            try:
                return base64.b64decode(data, validate=True)
            except Exception as exc:
                raise TTSAudioError(
                    "Gemini TTS returned invalid base64 audio."
                ) from exc
        raise TTSAudioError(
            "Gemini TTS returned an unsupported audio payload."
        )

    def _is_rate_limit(self, error: BaseException) -> bool:
        code = getattr(error, "code", None)
        status = getattr(error, "status", None)
        return code == 429 or status == "RESOURCE_EXHAUSTED"

    async def synthesize_stream(
        self,
        text: AsyncIterator[str],
        *,
        language: str,
    ) -> AsyncIterator[bytes]:
        normalized_language = self._normalize_language(language)
        complete_text = await self._collect_text(text)

        body = {
            "model": self.model,
            "input": [
                {
                    "type": "user_input",
                    "content": [
                        {
                            "type": "text",
                            "text": complete_text,
                            "annotations": [
                                {
                                    "type": "speech_metadata",
                                    "style": "natural and clear",
                                }
                            ],
                        }
                    ],
                }
            ],
            "response_format": {"type": "audio"},
            "generation_config": {
                "speech_config": [
                    {"voice": self.voice}
                ]
            },
            "stream": True,
        }

        yielded_audio = False
        for attempt in range(self.max_retries + 1):
            try:
                async with asyncio.timeout(self.timeout_seconds):
                    stream = await self.client.aio.interactions.create(
                        model=self.model,
                        input=body["input"],
                        response_format=body["response_format"],
                        generation_config=body["generation_config"],
                        stream=True,
                        timeout=self.timeout_seconds,
                    )

                    async for event in stream:
                        audio = self._event_audio(event)
                        if audio is None:
                            continue
                        try:
                            validate_pcm16(
                                audio,
                                sample_rate=24000,
                                channels=1,
                            )
                        except (TypeError, ValueError) as exc:
                            raise TTSAudioError(
                                f"Invalid Gemini TTS audio: {exc}"
                            ) from exc
                        yielded_audio = True
                        yield audio

                    if not yielded_audio:
                        raise TTSAudioError(
                            "Gemini TTS returned no usable audio."
                        )
                return
            except TimeoutError as exc:
                raise TTSProviderTimeoutError(
                    f"Gemini TTS timed out after {self.timeout_seconds} seconds."
                ) from exc
            except (TTSInputError, TTSAudioError, TTSProviderError):
                raise
            except asyncio.CancelledError:
                raise
            except BaseException as exc:
                if yielded_audio:
                    raise TTSProviderError(
                        "Gemini TTS stream interrupted after audio began."
                    ) from exc
                if self._is_rate_limit(exc):
                    if attempt < self.max_retries:
                        await asyncio.sleep(
                            (2 ** attempt) + random.uniform(0, 0.25)
                        )
                        continue
                    raise TTSProviderRateLimitError(
                        "Gemini TTS is temporarily rate limited."
                    ) from exc
                if attempt < self.max_retries:
                    await asyncio.sleep(
                        (2 ** attempt) + random.uniform(0, 0.25)
                    )
                    continue
                raise TTSProviderError(
                    f"Gemini TTS provider failed: {exc}"
                ) from exc

    async def synthesize(
        self,
        text: str,
        *,
        language: str,
    ) -> GeminiTTSAudio:
        async def text_stream():
            yield text

        chunks: list[bytes] = []
        async for chunk in self.synthesize_stream(
            text_stream(),
            language=language,
        ):
            chunks.append(chunk)

        audio = b"".join(chunks)
        validate_pcm16(audio, sample_rate=24000, channels=1)
        return GeminiTTSAudio(
            audio=audio,
            audio_format="pcm16",
            sample_rate=24000,
            channels=1,
            language=self._normalize_language(language),
            provider_metadata={
                "provider": "gemini",
                "model": self.model,
                "voice": self.voice,
                "streaming": True,
                "sample_format": "24 kHz mono signed little-endian PCM16",
            },
        )
