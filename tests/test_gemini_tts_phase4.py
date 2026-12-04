from __future__ import annotations

import asyncio
import base64
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))
sys.path.insert(0, str(REPOSITORY_ROOT / "backend"))

from ai_services.voice.audio_pcm import validate_pcm16
from ai_services.voice.exceptions import (
    TTSAudioError,
    TTSConfigurationError,
    TTSInputError,
    TTSProviderError,
    TTSProviderRateLimitError,
    TTSProviderTimeoutError,
)
from ai_services.voice.interfaces import TTSProvider
from ai_services.voice.providers.gemini_tts import GeminiTTSProvider


class FakeAsyncStream:
    def __init__(self, events=None) -> None:
        self.events = events or []

    def __aiter__(self):
        return self._iterate()

    async def _iterate(self):
        for event in self.events:
            yield event


class FakeInteractions:
    def __init__(self, events=None, error=None, wait_seconds=0) -> None:
        self.events = events or []
        self.error = error
        self.wait_seconds = wait_seconds
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.wait_seconds:
            await asyncio.sleep(self.wait_seconds)
        if self.error is not None:
            raise self.error
        return FakeAsyncStream(self.events)


class FakeClient:
    def __init__(self, interactions) -> None:
        self.aio = SimpleNamespace(
            interactions=interactions
        )


class FakeRateLimitError(RuntimeError):
    def __init__(self) -> None:
        super().__init__("rate limited")
        self.code = 429


class GeminiTTSPhase4Tests(unittest.TestCase):
    @staticmethod
    def audio_event(audio=b"\x00\x01\x02\x03"):
        return {
            "event_type": "step.delta",
            "delta": {
                "type": "audio",
                "data": base64.b64encode(audio).decode("ascii"),
            },
        }

    async def text_stream(self, *chunks):
        for chunk in chunks:
            yield chunk

    def test_provider_follows_tts_interface(self) -> None:
        provider = GeminiTTSProvider(
            api_key="test-key",
            client=FakeClient(FakeInteractions()),
        )
        self.assertIsInstance(provider, TTSProvider)

    def test_successful_audio_generation(self) -> None:
        interactions = FakeInteractions([self.audio_event()])
        provider = GeminiTTSProvider(
            api_key="test-key",
            client=FakeClient(interactions),
            max_retries=0,
        )

        result = asyncio.run(
            provider.synthesize(
                "Welcome to Avram",
                language="en",
            )
        )

        self.assertEqual(result.audio_format, "pcm16")
        self.assertEqual(result.sample_rate, 24000)
        self.assertEqual(result.channels, 1)
        self.assertEqual(result.language, "en")
        self.assertEqual(result.audio, b"\x00\x01\x02\x03")
        self.assertTrue(interactions.calls)
        self.assertTrue(interactions.calls[0]["stream"])

    def test_streaming_chunks_are_yielded_in_order(self) -> None:
        interactions = FakeInteractions([
            self.audio_event(b"\x00\x01"),
            self.audio_event(b"\x02\x03"),
        ])
        provider = GeminiTTSProvider(
            api_key="test-key",
            client=FakeClient(interactions),
        )

        async def run():
            return [
                chunk
                async for chunk in provider.synthesize_stream(
                    self.text_stream("Hello"),
                    language="en",
                )
            ]

        chunks = asyncio.run(run())
        self.assertEqual(chunks, [b"\x00\x01", b"\x02\x03"])

    def test_language_selection_for_four_languages(self) -> None:
        for language in ("en", "yo", "ha", "ig"):
            interactions = FakeInteractions([self.audio_event()])
            provider = GeminiTTSProvider(
                api_key="test-key",
                client=FakeClient(interactions),
            )
            result = asyncio.run(
                provider.synthesize(
                    "Test response",
                    language=language,
                )
            )
            self.assertEqual(result.language, language)

    def test_unsupported_language_is_rejected(self) -> None:
        provider = GeminiTTSProvider(
            api_key="test-key",
            client=FakeClient(FakeInteractions([self.audio_event()])),
        )

        with self.assertRaises(TTSInputError):
            asyncio.run(
                provider.synthesize(
                    "Bonjour",
                    language="fr",
                )
            )

    def test_empty_text_is_rejected(self) -> None:
        provider = GeminiTTSProvider(
            api_key="test-key",
            client=FakeClient(FakeInteractions([self.audio_event()])),
        )

        with self.assertRaises(TTSInputError):
            asyncio.run(
                provider.synthesize(
                    " ",
                    language="en",
                )
            )

    def test_missing_credentials_are_rejected(self) -> None:
        with self.assertRaises(TTSConfigurationError):
            GeminiTTSProvider(
                api_key="",
                client=FakeClient(FakeInteractions()),
            )

    def test_provider_failure_is_wrapped(self) -> None:
        interactions = FakeInteractions(error=RuntimeError("provider unavailable"))
        provider = GeminiTTSProvider(
            api_key="test-key",
            client=FakeClient(interactions),
            max_retries=0,
        )

        with self.assertRaises(TTSProviderError):
            asyncio.run(
                provider.synthesize("Hello", language="en")
            )

    def test_rate_limit_is_structured(self) -> None:
        interactions = FakeInteractions(error=FakeRateLimitError())
        provider = GeminiTTSProvider(
            api_key="test-key",
            client=FakeClient(interactions),
            max_retries=0,
        )

        with self.assertRaises(TTSProviderRateLimitError):
            asyncio.run(
                provider.synthesize("Hello", language="en")
            )

    def test_timeout_is_structured(self) -> None:
        interactions = FakeInteractions(wait_seconds=0.05)
        provider = GeminiTTSProvider(
            api_key="test-key",
            timeout_seconds=0.01,
            client=FakeClient(interactions),
        )

        with self.assertRaises(TTSProviderTimeoutError):
            asyncio.run(
                provider.synthesize("Hello", language="en")
            )

    def test_empty_audio_response_is_rejected(self) -> None:
        interactions = FakeInteractions([
            {
                "event_type": "step.delta",
                "delta": {"type": "audio", "data": ""},
            }
        ])
        provider = GeminiTTSProvider(
            api_key="test-key",
            client=FakeClient(interactions),
        )

        with self.assertRaises(TTSAudioError):
            asyncio.run(
                provider.synthesize("Hello", language="en")
            )

    def test_invalid_odd_sized_pcm16_is_rejected(self) -> None:
        interactions = FakeInteractions([self.audio_event(b"\x00")])
        provider = GeminiTTSProvider(
            api_key="test-key",
            client=FakeClient(interactions),
        )

        with self.assertRaises(TTSAudioError):
            asyncio.run(
                provider.synthesize("Hello", language="en")
            )

    def test_invalid_base64_is_rejected(self) -> None:
        interactions = FakeInteractions([
            {
                "event_type": "step.delta",
                "delta": {"type": "audio", "data": "!!!!"},
            }
        ])
        provider = GeminiTTSProvider(
            api_key="test-key",
            client=FakeClient(interactions),
        )

        with self.assertRaises(TTSAudioError):
            asyncio.run(
                provider.synthesize("Hello", language="en")
            )

    def test_pcm16_validation_rejects_empty_and_odd_audio(self) -> None:
        with self.assertRaises(ValueError):
            validate_pcm16(b"", sample_rate=24000)
        with self.assertRaises(ValueError):
            validate_pcm16(b"\x00", sample_rate=24000)


if __name__ == "__main__":
    unittest.main()
