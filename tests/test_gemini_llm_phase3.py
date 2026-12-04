from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))
sys.path.insert(0, str(REPOSITORY_ROOT / "backend"))

from ai_services.voice.conversation_context import ConversationContextStore
from ai_services.voice.exceptions import (
    LLMConfigurationError,
    LLMInputError,
    LLMProviderError,
    LLMProviderRateLimitError,
    LLMProviderTimeoutError,
)
from ai_services.voice.interfaces import ChatMessage, LLMProvider
from ai_services.voice.providers.gemini_flash_llm import (
    GeminiFlashLLMProvider,
    GeminiLLMResponse,
)


class FakeAsyncModels:
    def __init__(self, chunks=None, error=None, wait_seconds=0) -> None:
        self.chunks = chunks or ["Hello"]
        self.error = error
        self.wait_seconds = wait_seconds
        self.calls = []

    def generate_content_stream(self, **kwargs):
        self.calls.append(kwargs)

        async def stream():
            if self.wait_seconds:
                await asyncio.sleep(self.wait_seconds)
            if self.error is not None:
                raise self.error
            for chunk in self.chunks:
                yield SimpleNamespace(text=chunk)

        return stream()


class FakeGeminiClient:
    def __init__(self, models) -> None:
        self.aio = SimpleNamespace(models=models)


class FakeAPIError(RuntimeError):
    def __init__(self, code) -> None:
        super().__init__(f"provider error {code}")
        self.code = code


class ConversationContextTests(unittest.TestCase):
    def test_context_is_isolated_by_session(self) -> None:
        store = ConversationContextStore(max_messages_per_session=6)
        store.add("session-a", ChatMessage("user", "Hello"))
        store.add("session-b", ChatMessage("user", "Bawo"))

        self.assertEqual(
            [message.content for message in store.get("session-a")],
            ["Hello"],
        )
        self.assertEqual(
            [message.content for message in store.get("session-b")],
            ["Bawo"],
        )

    def test_history_limit_is_enforced(self) -> None:
        store = ConversationContextStore(max_messages_per_session=4)
        for index in range(5):
            store.add(
                "session-a",
                ChatMessage("user", f"Message {index}"),
            )

        history = store.get("session-a")
        self.assertEqual(len(history), 4)
        self.assertEqual(history[0].content, "Message 1")

    def test_clear_removes_only_requested_session(self) -> None:
        store = ConversationContextStore()
        store.add("session-a", ChatMessage("user", "A"))
        store.add("session-b", ChatMessage("user", "B"))

        store.clear("session-a")

        self.assertEqual(store.get("session-a"), ())
        self.assertEqual(len(store.get("session-b")), 1)

    def test_invalid_context_values_are_rejected(self) -> None:
        store = ConversationContextStore()
        with self.assertRaisesRegex(ValueError, "session_id"):
            store.add("", ChatMessage("user", "Hello"))
        with self.assertRaisesRegex(ValueError, "role"):
            store.add("session-a", ChatMessage("system", "Hello"))
        with self.assertRaisesRegex(ValueError, "content"):
            store.add("session-a", ChatMessage("user", ""))


class GeminiFlashLLMTests(unittest.TestCase):
    def test_provider_follows_llm_interface(self) -> None:
        models = FakeAsyncModels(["Hello"])
        provider = GeminiFlashLLMProvider(
            api_key="test-key",
            client=FakeGeminiClient(models),
            max_retries=0,
        )
        self.assertIsInstance(provider, LLMProvider)

    def test_successful_generation_and_structured_response(self) -> None:
        models = FakeAsyncModels(["Good ", "morning"])
        provider = GeminiFlashLLMProvider(
            api_key="test-key",
            client=FakeGeminiClient(models),
            max_retries=0,
        )

        response = asyncio.run(
            provider.generate_response(
                [ChatMessage("user", "Hello")],
                language="en",
            )
        )

        self.assertEqual(response.text, "Good morning")
        self.assertEqual(response.language, "en")
        self.assertTrue(response.is_complete)
        self.assertEqual(response.provider_metadata["provider"], "gemini")
        self.assertTrue(models.calls)

    def test_streamed_interface_returns_text_chunks(self) -> None:
        models = FakeAsyncModels(["First ", "second"])
        provider = GeminiFlashLLMProvider(
            api_key="test-key",
            client=FakeGeminiClient(models),
            max_retries=0,
        )

        async def run() -> list[str]:
            return [
                chunk
                async for chunk in provider.generate_stream(
                    [ChatMessage("user", "Hello")],
                    language="en",
                )
            ]

        self.assertEqual(asyncio.run(run()), ["First ", "second"])

    def test_language_instructions_for_supported_languages(self) -> None:
        for language, name in (
            ("en", "English"),
            ("yo", "Yoruba"),
            ("ha", "Hausa"),
            ("ig", "Igbo"),
        ):
            models = FakeAsyncModels(["Answer"])
            provider = GeminiFlashLLMProvider(
                api_key="test-key",
                client=FakeGeminiClient(models),
                max_retries=0,
            )
            asyncio.run(
                provider.generate_response(
                    [ChatMessage("user", "Question")],
                    language=language,
                )
            )
            config = models.calls[-1]["config"]
            instruction = config.system_instruction
            self.assertIn(name, instruction)

    def test_empty_input_is_rejected(self) -> None:
        provider = GeminiFlashLLMProvider(
            api_key="test-key",
            client=FakeGeminiClient(FakeAsyncModels()),
            max_retries=0,
        )

        with self.assertRaises(LLMInputError):
            asyncio.run(
                provider.generate_response(
                    [ChatMessage("user", "")],
                    language="en",
                )
            )

    def test_missing_api_key_is_rejected(self) -> None:
        module_settings = SimpleNamespace(
            GEMINI_API_KEY="",
            GEMINI_LLM_MODEL="gemini-3.8-flash",
            GEMINI_LLM_REQUEST_TIMEOUT_SECONDS=30,
            GEMINI_LLM_MAX_OUTPUT_TOKENS=512,
            GEMINI_LLM_MAX_RETRIES=2,
            GEMINI_LLM_SYSTEM_INSTRUCTION="You are Avram.",
        )

        with patch(
            "ai_services.voice.providers.gemini_flash_llm.settings",
            module_settings,
        ):
            with self.assertRaises(LLMConfigurationError):
                GeminiFlashLLMProvider(
                    api_key="",
                    client=FakeGeminiClient(FakeAsyncModels()),
                )

    def test_invalid_language_is_rejected(self) -> None:
        provider = GeminiFlashLLMProvider(
            api_key="test-key",
            client=FakeGeminiClient(FakeAsyncModels()),
            max_retries=0,
        )

        with self.assertRaises(LLMInputError):
            asyncio.run(
                provider.generate_response(
                    [ChatMessage("user", "Question")],
                    language="fr",
                )
            )

    def test_provider_error_is_wrapped(self) -> None:
        models = FakeAsyncModels(error=RuntimeError("provider unavailable"))
        provider = GeminiFlashLLMProvider(
            api_key="test-key",
            client=FakeGeminiClient(models),
            max_retries=0,
        )

        with self.assertRaises(LLMProviderError):
            asyncio.run(
                provider.generate_response(
                    [ChatMessage("user", "Question")],
                    language="en",
                )
            )

    def test_rate_limit_error_is_structured(self) -> None:
        models = FakeAsyncModels(error=FakeAPIError(429))
        provider = GeminiFlashLLMProvider(
            api_key="test-key",
            client=FakeGeminiClient(models),
            max_retries=0,
        )

        with self.assertRaises(LLMProviderRateLimitError):
            asyncio.run(
                provider.generate_response(
                    [ChatMessage("user", "Question")],
                    language="en",
                )
            )

    def test_temporary_error_is_retried(self) -> None:
        models = FakeAsyncModels()

        def first_then_success(**kwargs):
            models.calls.append(kwargs)
            if len(models.calls) == 1:
                raise FakeAPIError(503)

            async def stream():
                yield SimpleNamespace(text="Recovered")

            return stream()

        models.generate_content_stream = first_then_success
        provider = GeminiFlashLLMProvider(
            api_key="test-key",
            client=FakeGeminiClient(models),
            max_retries=1,
        )

        async def run() -> GeminiLLMResponse:
            return await provider.generate_response(
                [ChatMessage("user", "Question")],
                language="en",
            )

        response = asyncio.run(run())
        self.assertEqual(response.text, "Recovered")
        self.assertEqual(len(models.calls), 2)

    def test_timeout_is_structured(self) -> None:
        models = FakeAsyncModels(wait_seconds=0.05)
        provider = GeminiFlashLLMProvider(
            api_key="test-key",
            client=FakeGeminiClient(models),
            timeout_seconds=0.01,
            max_retries=0,
        )

        with self.assertRaises(LLMProviderTimeoutError):
            asyncio.run(
                provider.generate_response(
                    [ChatMessage("user", "Question")],
                    language="en",
                )
            )

    def test_empty_provider_response_is_rejected(self) -> None:
        models = FakeAsyncModels(chunks=["", ""])
        provider = GeminiFlashLLMProvider(
            api_key="test-key",
            client=FakeGeminiClient(models),
            max_retries=0,
        )

        with self.assertRaises(LLMProviderError):
            asyncio.run(
                provider.generate_response(
                    [ChatMessage("user", "Question")],
                    language="en",
                )
            )


if __name__ == "__main__":
    unittest.main()
