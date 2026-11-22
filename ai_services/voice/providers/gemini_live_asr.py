from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

from google import genai
from google.genai import types

from ai_services.core.config import settings
from ai_services.voice.exceptions import (
    ASRProviderError,
    ASRProviderTimeoutError,
    InvalidAudioError,
)
from ai_services.voice.interfaces import ASRSegment


logger = logging.getLogger(__name__)

SUPPORTED_LANGUAGES = {"en", "yo", "ha", "ig"}


class GeminiLiveASRProvider:
    """Native streaming ASR adapter using Gemini Live transcription."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: float | None = None,
        max_audio_bytes: int | None = None,
        client: Any | None = None,
    ) -> None:
        self.api_key = (api_key or settings.GEMINI_API_KEY).strip()
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY is required for Gemini Live ASR.")

        self.model = model or settings.ASR_MODEL
        self.timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else settings.ASR_REQUEST_TIMEOUT_SECONDS
        )
        self.max_audio_bytes = (
            max_audio_bytes
            if max_audio_bytes is not None
            else settings.ASR_MAX_AUDIO_BYTES
        )
        self.client = client or genai.Client(api_key=self.api_key)
        self.session_cm: Any | None = None
        self.session: Any | None = None

    def _language_codes(self, language: str | None) -> list[str]:
        selected = (language or settings.ASR_DEFAULT_LANGUAGE or "").strip().lower()
        if selected == "":
            return []
        if selected not in SUPPORTED_LANGUAGES:
            raise ValueError(
                "language must be one of: en, yo, ha, ig, or None"
            )
        return [selected]

    async def _validate_and_send(
        self,
        session: Any,
        audio_frames: AsyncIterator[bytes],
        audio_bytes_sent: list[int],
    ) -> None:
        async for frame in audio_frames:
            if not isinstance(frame, bytes):
                raise InvalidAudioError("Each ASR audio frame must be bytes.")
            if not frame:
                continue
            if len(frame) % 2 != 0:
                raise InvalidAudioError(
                    "PCM16 audio frames must contain complete 16-bit samples."
                )

            audio_bytes_sent[0] += len(frame)
            if audio_bytes_sent[0] > self.max_audio_bytes:
                raise InvalidAudioError(
                    f"ASR audio exceeds ASR_MAX_AUDIO_BYTES ({self.max_audio_bytes})."
                )

            await session.send_realtime_input(
                audio=types.Blob(
                    data=frame,
                    mime_type="audio/pcm;rate=16000",
                )
            )

        await session.send_realtime_input(audio_stream_end=True)

    async def _receive_segments(
        self,
        session: Any,
        queue: asyncio.Queue[ASRSegment | BaseException | None],#A temporary storage area where received transcription results are placed.
        language: str | None,
    ) -> None:
        try:
            async for response in session.receive():
                server_content = getattr(response, "server_content", None)
                if server_content is None:
                    continue

                interim = getattr(
                    server_content,
                    "interim_input_transcription",
                    None,
                ) #It is a temporary transcription of what the farmer is saying.
                if interim is not None:
                    text = getattr(interim, "text", None)
                    if text:
                        await queue.put(
                            ASRSegment(
                                text=text,
                                is_final=False,
                                language=language,
                                provider_metadata={
                                    "provider": "gemini_live",
                                    "model": self.model,
                                    "field": "interim_input_transcription",
                                },
                            )
                        )

                final = getattr(
                    server_content,
                    "input_transcription",
                    None,
                )
                if final is not None:
                    text = getattr(final, "text", None)
                    if text:
                        await queue.put(
                            ASRSegment(
                                text=text,
                                is_final=True,
                                language=language,
                                provider_metadata={
                                    "provider": "gemini_live",
                                    "model": self.model,
                                    "field": "input_transcription",
                                },
                            )
                        )

                if getattr(server_content, "turn_complete", False):
                    break
        except BaseException as exc:
            await queue.put(exc)
        finally:
            await queue.put(None)#Signal that receiving has finished

    async def transcribe_stream(
        self,
        audio_frames: AsyncIterator[bytes],#A continuous stream of audio chunks coming from the frontend or another audio source.
        *,
        language: str | None = None,#The language the transcription should use, if specified.
    ) -> AsyncIterator[ASRSegment]:
        language_codes = self._language_codes(language)

        try:
            async with asyncio.timeout(self.timeout_seconds):
                self.session_cm = self.client.aio.live.connect(
                    model=self.model,
                    config={
                        "response_modalities": ["TEXT"],
                        "input_audio_transcription": {
                            "language_codes": language_codes,
                        },
                    },
                )
                self.session = await self.session_cm.__aenter__()
                audio_bytes_sent = [0]
                queue: asyncio.Queue[ASRSegment | BaseException | None] = (
                    asyncio.Queue()
                )

                async def send_audio() -> None:
                    try:
                        """
                        this fucntion is responsible for validating audio frame format, before sending and sending audio to gemini live  
                        """
                      
                    
                        await self._validate_and_send(
                            self.session,
                            audio_frames,
                            audio_bytes_sent,
                        )
                    except BaseException as exc:
                        await queue.put(exc)
                """
                this secction of the code is responsible for both sending audio frame to gemini
                and getting the trascription results from gemini live concurrently
                """
                sender_task = asyncio.create_task(send_audio())
                receiver_task = asyncio.create_task(
                    self._receive_segments(
                        self.session,
                        queue,
                        language,
                    )
                )

                try:
                    while True:
                        item = await queue.get()
                        if item is None:
                            break #break the loop if we receive a None, which indicates that receiving has finished
                        if isinstance(item, BaseException):
                            raise item #raise the exception if we receive an exception from the queue
                        yield item 

                        if sender_task.done():
                            exception = sender_task.exception()
                            if isinstance(
                                exception,
                                BaseException,
                            ):
                                raise exception
                finally:
                    """This ensures that unfinished tasks are 
                    cancelled when the main processing
                      loop exits or encounters an error."""
                    if not sender_task.done():
                        sender_task.cancel()
                    if not receiver_task.done():
                        receiver_task.cancel()
                    await asyncio.gather(
                        sender_task,
                        receiver_task,
                        return_exceptions=True,
                    )
        except TimeoutError as exc:
            raise ASRProviderTimeoutError(
                f"Gemini Live ASR timed out after {self.timeout_seconds} seconds."
            ) from exc
        except InvalidAudioError:
            raise
        except ASRProviderError:
            raise
        except (RuntimeError, ConnectionError, OSError) as exc:
            raise ASRProviderError(
                f"Gemini Live ASR provider failed: {exc}"
            ) from exc
        except BaseException as exc:
            if isinstance(exc, (GeneratorExit, asyncio.CancelledError)):
                raise
            raise ASRProviderError(
                f"Gemini Live ASR provider failed: {exc}"
            ) from exc
        finally:
            if self.session_cm is not None:
                try:
                    """
                    This is responsible for closing the Gemini Live connection.

Think of it as hanging up the telephone after the conversation.

asyncio.wait_for() ensures that closing the connection does not wait indefinitely.
                    """
                    await asyncio.wait_for(
                        self.session_cm.__aexit__(None, None, None),
                        timeout=min(5, self.timeout_seconds),
                    )
                except Exception:
                    logger.exception("Failed to close Gemini Live ASR session")
                finally:
                    self.session = None
                    self.session_cm = None
