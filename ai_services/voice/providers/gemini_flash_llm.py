from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any

from google import genai
from google.genai import types

from ai_services.core.config import settings
from ai_services.voice.exceptions import (
    LLMConfigurationError,
    LLMInputError,
    LLMProviderError,
    LLMProviderRateLimitError,
    LLMProviderTimeoutError,
)
from ai_services.voice.interfaces import ChatMessage


logger = logging.getLogger(__name__)

SUPPORTED_LANGUAGES = {"en", "yo", "ha", "ig"}
LANGUAGE_NAMES = {
    "en": "English",
    "yo": "Yoruba",
    "ha": "Hausa",
    "ig": "Igbo",
}


@dataclass(frozen=True, slots=True)
class GeminiLLMResponse:
    text: str
    language: str | None
    is_complete: bool
    provider_metadata: dict[str, object]


class GeminiFlashLLMProvider:
    """Gemini text-generation adapter for the  LLMProvider interface."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: float | None = None,
        max_output_tokens: int | None = None,
        max_retries: int | None = None,
        client: Any | None = None,
    ) -> None:
        self.api_key = (api_key or settings.GEMINI_API_KEY).strip()
        if not self.api_key:
            raise LLMConfigurationError(
                "GEMINI_API_KEY is required for Gemini text generation."
            )

        self.model = model or settings.GEMINI_LLM_MODEL
        self.timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else settings.GEMINI_LLM_REQUEST_TIMEOUT_SECONDS
        )
        self.max_output_tokens = (
            max_output_tokens
            if max_output_tokens is not None
            else settings.GEMINI_LLM_MAX_OUTPUT_TOKENS
        )
        self.max_retries = (
            max_retries
            if max_retries is not None
            else settings.GEMINI_LLM_MAX_RETRIES
        )
        self.client = client or genai.Client(api_key=self.api_key)

    def _normalize_language(self, language: str | None) -> str | None:
        if language is None:
            return None
        normalized = language.strip().lower()
        if not normalized:
            return None
        if normalized not in SUPPORTED_LANGUAGES:
            raise LLMInputError(
                "language must be one of: en, yo, ha, ig, or None"
            )
        return normalized

    def _build_contents(
        self,
        messages: Sequence[ChatMessage],
    ) -> list[types.Content]:
        contents: list[types.Content] = []
        for message in messages:
            if not isinstance(message, ChatMessage):
                raise LLMInputError("messages must contain ChatMessage values.")
            if message.role not in {"user", "assistant"}:
                raise LLMInputError(
                    "message role must be 'user' or 'assistant'"
                )
            if not message.content.strip():
                raise LLMInputError("message content must be non-empty")

            contents.append(
                types.Content(
                    role="user" if message.role == "user" else "model",
                    parts=[types.Part(text=message.content.strip())],
                )
            )

        if not contents:
            raise LLMInputError("At least one message is required.")

        return contents

    def _system_instruction(self, language: str | None) -> str:
        language_instruction = ""
        if language is not None:
            language_instruction = (
                f" Respond primarily and naturally in "
                f"{LANGUAGE_NAMES[language]}."
            )

        return (
            settings.GEMINI_LLM_SYSTEM_INSTRUCTION
            + language_instruction
            + " Preserve the meaning of the user's message. Do not invent "
            "facts, medical treatments, diagnoses, or local requirements."
        )

    def _is_retryable(self, error: BaseException) -> bool:
        code = getattr(error, "code", None)
        if code in {429, 500, 502, 503, 504}:
            return True

        status = getattr(error, "status", None)
        if status in {"RESOURCE_EXHAUSTED", "UNAVAILABLE", "INTERNAL"}:
            return True
        return False

    async def generate_stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        language: str | None = None,
    ) -> AsyncIterator[str]:
        normalized_language = self._normalize_language(language)
        contents = self._build_contents(messages)
        config = types.GenerateContentConfig(
            system_instruction=self._system_instruction(normalized_language),
            max_output_tokens=self.max_output_tokens,
        )

        for attempt in range(self.max_retries + 1):
            try:
                async with asyncio.timeout(self.timeout_seconds):
                    response_stream = self.client.aio.models.generate_content_stream(
                        model=self.model,
                        contents=contents,
                        config=config,
                    )
                    async for response in response_stream:
                        text = getattr(response, "text", None)
                        if text:
                            yield text
                return
            except TimeoutError as exc:
                raise LLMProviderTimeoutError(
                    f"Gemini text generation timed out after "
                    f"{self.timeout_seconds} seconds."
                ) from exc
            except BaseException as exc:
                if isinstance(exc, (GeneratorExit, asyncio.CancelledError)):
                    raise
                if getattr(exc, "code", None) == 429:
                    if attempt < self.max_retries:
                        await asyncio.sleep(
                            (2 ** attempt) + random.uniform(0, 0.25)
                        )
                        continue
                    raise LLMProviderRateLimitError(
                        "Gemini text generation is temporarily rate limited."
                    ) from exc
                if self._is_retryable(exc) and attempt < self.max_retries:
                    await asyncio.sleep(
                        (2 ** attempt) + random.uniform(0, 0.25)
                    )
                    continue
                raise LLMProviderError(
                    f"Gemini text generation failed: {exc}"
                ) from exc

    async def generate_response(
        self,
        messages: Sequence[ChatMessage],
        *,
        language: str | None = None,
    ) -> GeminiLLMResponse:
        chunks: list[str] = []
        async for chunk in self.generate_stream(
            messages,
            language=language,
        ):
            chunks.append(chunk)

        text = "".join(chunks).strip()
        if not text:
            raise LLMProviderError(
                "Gemini text generation returned an empty response."
            )

        return GeminiLLMResponse(
            text=text,
            language=self._normalize_language(language),
            is_complete=True,
            provider_metadata={
                "provider": "gemini",
                "model": self.model,
                "streamed": True,
            },
        )
