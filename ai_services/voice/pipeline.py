from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from ai_services.core.config import settings
from ai_services.voice.conversation_context import ConversationContextStore
from ai_services.voice.exceptions import (
    VoicePipelineCancellationError,
    VoicePipelineLanguageError,
    VoicePipelineStageError,
    VoicePipelineTimeoutError,
)
from ai_services.voice.interfaces import (
    ASRProvider,
    ASRSegment,
    ChatMessage,
    LLMProvider,
    TTSProvider,
)
from ai_services.voice.voice_session_service import VoiceSessionManager


logger = logging.getLogger(__name__)
SUPPORTED_LANGUAGES = {"en", "yo", "ha", "ig"}


@dataclass(frozen=True, slots=True)
class VoicePipelineTiming:
    asr_seconds: float
    llm_seconds: float
    tts_seconds: float
    total_seconds: float


@dataclass(frozen=True, slots=True)
class VoicePipelineResult:
    session_id: str
    transcribed_text: str
    language: str
    assistant_response: str
    audio: bytes
    audio_format: str = "pcm16"
    audio_content_type: str = "audio/l16"
    sample_rate: int = 24000
    channels: int = 1
    timings: VoicePipelineTiming = field(
        default_factory=lambda: VoicePipelineTiming(0, 0, 0, 0)
    )
    provider_metadata: dict[str, Any] = field(default_factory=dict)


class VoicePipeline:
    """Coordinates ASR, LLM, and TTS without owning provider internals."""

    def __init__(
        self,
        asr: ASRProvider,
        llm: LLMProvider,
        tts: TTSProvider,
        context_store: ConversationContextStore | None = None,
        session_manager: VoiceSessionManager | None = None,
        timeout_seconds: float | None = None,
        default_language: str = "en",
        owner_user_id: str | None = None,
    ) -> None:
        if isinstance(asr, type):
            raise TypeError("asr must be a provider instance")
        if isinstance(llm, type):
            raise TypeError("llm must be a provider instance")
        if isinstance(tts, type):
            raise TypeError("tts must be a provider instance")

        if default_language not in SUPPORTED_LANGUAGES:
            raise VoicePipelineLanguageError(
                "default_language must be en, yo, ha, or ig"
            )

        self.asr = asr
        self.llm = llm
        self.tts = tts
        self.context_store = context_store or ConversationContextStore(
            max_messages_per_session=settings.GEMINI_LLM_HISTORY_LIMIT
        )
        self.session_manager = session_manager
        self.timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else settings.VOICE_PIPELINE_TIMEOUT_SECONDS
        )
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.default_language = default_language
        self.owner_user_id = owner_user_id
        self._turn_locks: dict[str, asyncio.Lock] = {}
        self._turn_locks_guard = asyncio.Lock()
    """
    It makes sure that two voice requests 
    belonging to the same conversation session do not
      run through the voice pipeline at the same time.
    """
    async def _get_turn_lock(self, session_id: str) -> asyncio.Lock:
        async with self._turn_locks_guard:
            lock = self._turn_locks.get(session_id)
            if lock is None:
                lock = asyncio.Lock()
                self._turn_locks[session_id] = lock
            return lock

    def _validate_session(self, session_id: str) -> None:
        if not session_id.strip():
            raise ValueError("session_id must be non-empty")
        if self.session_manager is not None:
            session = self.session_manager.get_session(session_id)
            if session is None or not session.active:
                raise VoicePipelineStageError(
                    "session",
                    "Voice session is missing or inactive.",
                )
            if (
                self.owner_user_id is not None
                and session.user_id != self.owner_user_id
            ):
                raise VoicePipelineStageError(
                    "session",
                    "Voice session does not belong to the authenticated user.",
                )

    def _normalize_language(
        self,
        selected_language: str | None,
        detected_language: str | None,
    ) -> str:
        language = (
            selected_language
            or detected_language
            or self.default_language
        )
        normalized = language.strip().lower() if language else ""
        if normalized not in SUPPORTED_LANGUAGES:
            raise VoicePipelineLanguageError(
                "Unsupported language. Use en, yo, ha, or ig."
            )
        return normalized

    async def _run_asr(
        self,
        audio_frames: AsyncIterator[bytes],
        language: str | None,
    ) -> tuple[str, str | None]:
        final_segments: list[ASRSegment] = []
        detected_language: str | None = None

        try:
            async for segment in self.asr.transcribe_stream(
                audio_frames,
                language=language,
            ):
                if not isinstance(segment, ASRSegment):
                    raise VoicePipelineStageError(
                        "asr",
                        "ASR returned an invalid result.",
                    )
                if segment.is_final:
                    final_segments.append(segment)
                    if segment.language:
                        detected_language = segment.language
        except asyncio.CancelledError:
            raise
        except VoicePipelineStageError:
            raise
        except Exception as exc:
            raise VoicePipelineStageError(
                "asr",
                "Speech recognition failed.",
            ) from exc

        transcribed = " ".join(
            segment.text.strip()
            for segment in final_segments
            if segment.text.strip()
        ).strip()
        if not transcribed:
            raise VoicePipelineStageError(
                "asr",
                "Speech recognition produced no final transcript.",
            )
        return transcribed, detected_language

    async def _run_llm(
        self,
        messages: list[ChatMessage],
        language: str,
    ) -> str:
        chunks: list[str] = []
        try:
            async for chunk in self.llm.generate_stream(
                messages,
                language=language,
            ):
                if not isinstance(chunk, str):
                    raise VoicePipelineStageError(
                        "llm",
                        "LLM returned an invalid result.",
                    )
                chunks.append(chunk)
        except asyncio.CancelledError:
            raise
        except VoicePipelineStageError:
            raise
        except Exception as exc:
            raise VoicePipelineStageError(
                "llm",
                "Response generation failed.",
            ) from exc

        response = "".join(chunks).strip()
        if not response:
            raise VoicePipelineStageError(
                "llm",
                "Response generation produced no text.",
            )
        return response

    async def _run_tts(
        self,
        text: str,
        language: str,
    ) -> tuple[bytes, dict[str, Any]]:
        async def text_stream() -> AsyncIterator[str]:
            yield text

        chunks: list[bytes] = []
        try:
            async for chunk in self.tts.synthesize_stream(
                text_stream(),
                language=language,
            ):
                if not isinstance(chunk, bytes):
                    raise VoicePipelineStageError(
                        "tts",
                        "TTS returned invalid audio.",
                    )
                if chunk:
                    chunks.append(chunk)
        except asyncio.CancelledError:
            raise
        except VoicePipelineStageError:
            raise
        except Exception as exc:
            raise VoicePipelineStageError(
                "tts",
                "Speech synthesis failed.",
            ) from exc

        audio = b"".join(chunks)
        if not audio:
            raise VoicePipelineStageError(
                "tts",
                "Speech synthesis produced no audio.",
            )
        if len(audio) % 2 != 0:
            raise VoicePipelineStageError(
                "tts",
                "Speech synthesis returned invalid PCM16 audio.",
            )

        return audio, {
            "provider": "tts",
            "streaming": True,
        }

    async def run(
        self,
        *,
        session_id: str,
        audio_frames: AsyncIterator[bytes],
        language: str | None = None,
    ) -> VoicePipelineResult:
        turn_lock = await self._get_turn_lock(session_id)
        async with turn_lock:
            return await self._run_locked(
                session_id=session_id,
                audio_frames=audio_frames,
                language=language,
            )

    async def _run_locked(
        self,
        *,
        session_id: str,
        audio_frames: AsyncIterator[bytes],
        language: str | None,
    ) -> VoicePipelineResult:
        started = time.perf_counter()
        asr_seconds = 0.0
        llm_seconds = 0.0
        tts_seconds = 0.0

        self._validate_session(session_id)
        logger.info(
            "voice_pipeline.started session_id=%s",
            session_id,
        )

        try:
            async with asyncio.timeout(self.timeout_seconds):
                asr_started = time.perf_counter()
                transcribed_text, detected_language = await self._run_asr(
                    audio_frames,
                    language,
                )
                asr_seconds = time.perf_counter() - asr_started
                logger.info(
                    "voice_pipeline.asr_completed "
                    "session_id=%s duration_seconds=%.3f",
                    session_id,
                    asr_seconds,
                )

                resolved_language = self._normalize_language(
                    language,
                    detected_language,
                )

                existing_history = list(
                    self.context_store.get(session_id)
                )
                llm_messages = existing_history + [
                    ChatMessage(role="user", content=transcribed_text)
                ]

                llm_started = time.perf_counter()
                assistant_response = await self._run_llm(
                    llm_messages,
                    resolved_language,
                )
                llm_seconds = time.perf_counter() - llm_started
                logger.info(
                    "voice_pipeline.llm_completed "
                    "session_id=%s duration_seconds=%.3f",
                    session_id,
                    llm_seconds,
                )

                tts_started = time.perf_counter()
                audio, provider_metadata = await self._run_tts(
                    assistant_response,
                    resolved_language,
                )
                tts_seconds = time.perf_counter() - tts_started
                logger.info(
                    "voice_pipeline.tts_completed "
                    "session_id=%s duration_seconds=%.3f",
                    session_id,
                    tts_seconds,
                )

                self.context_store.add(
                    session_id,
                    ChatMessage(role="user", content=transcribed_text),
                )
                self.context_store.add(
                    session_id,
                    ChatMessage(role="assistant", content=assistant_response),
                )
        except asyncio.TimeoutError as exc:
            logger.warning(
                "voice_pipeline.failed session_id=%s stage=timeout",
                session_id,
            )
            raise VoicePipelineTimeoutError(
                "The voice pipeline timed out."
            ) from exc
        except asyncio.CancelledError as exc:
            logger.info(
                "voice_pipeline.failed session_id=%s stage=cancelled",
                session_id,
            )
            raise VoicePipelineCancellationError(
                "The voice pipeline was cancelled."
            ) from exc
        except (VoicePipelineLanguageError, VoicePipelineStageError):
            logger.warning(
                "voice_pipeline.failed session_id=%s",
                session_id,
            )
            raise
        except Exception as exc:
            logger.warning(
                "voice_pipeline.failed session_id=%s",
                session_id,
            )
            raise VoicePipelineStageError(
                "pipeline",
                "The voice pipeline failed.",
            ) from exc

        total_seconds = time.perf_counter() - started
        timings = VoicePipelineTiming(
            asr_seconds=asr_seconds,
            llm_seconds=llm_seconds,
            tts_seconds=tts_seconds,
            total_seconds=total_seconds,
        )
        logger.info(
            "voice_pipeline.completed "
            "session_id=%s total_seconds=%.3f",
            session_id,
            total_seconds,
        )

        return VoicePipelineResult(
            session_id=session_id,
            transcribed_text=transcribed_text,
            language=resolved_language,
            assistant_response=assistant_response,
            audio=audio,
            timings=timings,
            provider_metadata=provider_metadata,
        )

    def cleanup_session(self, session_id: str) -> bool:
        self.context_store.clear(session_id)
        self._turn_locks.pop(session_id, None)
        if self.session_manager is None:
            return True
        if self.owner_user_id is not None:
            return self.session_manager.close_session_for_user(
                session_id,
                self.owner_user_id,
            )
        return self.session_manager.close_session(session_id)
