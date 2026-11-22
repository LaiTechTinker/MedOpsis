from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
#Protocol allows you to define a set of methods or attributes that a class is expected to have, without forcing that class to inherit from a particular parent class.
#runtime_checkable is a decorator that allows you to check at runtime whether a class conforms to a protocol, even if it doesn't explicitly inherit from that protocol.
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class ASRSegment:
    text: str
    is_final: bool = False
    language: str | None = None
    confidence: float | None = None
    provider_metadata: dict[str, object] | None = None


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: str
    content: str


@runtime_checkable
class ASRProvider(Protocol):
    def transcribe_stream(
        self,
        audio_frames: AsyncIterator[bytes],
        *,
        language: str | None = None,
    ) -> AsyncIterator[ASRSegment]:
        ...


@runtime_checkable
class LLMProvider(Protocol):
    def generate_stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        language: str | None = None,
    ) -> AsyncIterator[str]:
        ...


@runtime_checkable
class TTSProvider(Protocol):
    def synthesize_stream(
        self,
        text: AsyncIterator[str],
        *,
        language: str,
    ) -> AsyncIterator[bytes]:
        ...
