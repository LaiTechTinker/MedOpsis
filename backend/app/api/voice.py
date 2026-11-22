from __future__ import annotations

import asyncio
import base64
import json
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

try:
    from app.database import save_voice_message
    from app.auth import AuthenticationError, ensure_auth_state
except ModuleNotFoundError:
    from backend.app.database import save_voice_message
    from backend.app.auth import AuthenticationError, ensure_auth_state
from ai_services.voice.gemini_service import Gemini_Voice_Service
from ai_services.voice.voice_session_service import VoiceSessionManager
from ai_services.voice.conversation_context import ConversationContextStore
from ai_services.voice.pipeline import VoicePipeline
from ai_services.voice.providers.gemini_live_asr import GeminiLiveASRProvider
from ai_services.voice.providers.gemini_flash_llm import GeminiFlashLLMProvider
from ai_services.voice.providers.gemini_tts import GeminiTTSProvider
from ai_services.voice.exceptions import (
    VoicePipelineCancellationError,
    VoicePipelineLanguageError,
    VoicePipelineTimeoutError,
)
from ai_services.core.config import settings

logger=logging.getLogger(__name__)
router=APIRouter(tags=["voice"])


def get_voice_session_manager(app) ->VoiceSessionManager:
    manager= getattr(app.state, "voice_session_manager", None)
    if manager is None:
        manager = VoiceSessionManager(
            max_sessions=settings.VOICE_MAX_CONCURRENT_SESSIONS,
            max_duration_seconds=settings.VOICE_SESSION_MAX_DURATION_SECONDS,
        )
        app.state.voice_session_manager = manager
    return manager


def _origin_is_trusted(origin: str | None) -> bool:
    if origin is None:
        return not settings.WEBSOCKET_REQUIRE_ORIGIN
    normalized = origin.rstrip("/")
    return normalized in {
        allowed_origin.rstrip("/")
        for allowed_origin in settings.CORS_ALLOWED_ORIGINS
    }


def _consume_voice_ticket(
    app,
    ticket: str,
    origin: str | None,
) -> str:
    auth_state = ensure_auth_state(app)
    return auth_state.tickets.consume(ticket, origin)


def _content_from_event(event: object) -> tuple[list[bytes], str | None, str | None]:
    audio_chunks: list[bytes] = []
    input_text: str | None = None
    output_text: str | None = None

    server_content = getattr(event, "server_content", None)
    if server_content is None:
        return audio_chunks, input_text, output_text

    input_transcription = getattr(server_content, "input_transcription", None)
    if input_transcription is not None:
        input_text = getattr(input_transcription, "text", None)

    output_transcription = getattr(server_content, "output_transcription", None)
    if output_transcription is not None:
        output_text = getattr(output_transcription, "text", None)

    model_turn = getattr(server_content, "model_turn", None)
    if model_turn is not None:
        for part in getattr(model_turn, "parts", []) or []:
            inline_data = getattr(part, "inline_data", None)
            data = getattr(inline_data, "data", None) if inline_data else None
            if data:
                audio_chunks.append(data if isinstance(data, bytes) else bytes(data))

    return audio_chunks, input_text, output_text


def get_voice_pipeline(
    app,
    session_manager: VoiceSessionManager,
    session_id: str,
    owner_user_id: str,
) -> VoicePipeline:
    configured_pipeline = getattr(app.state, "voice_pipeline", None)
    if configured_pipeline is not None:
        return configured_pipeline

    pipelines = getattr(app.state, "voice_pipelines", None)
    if pipelines is None:
        pipelines = {}
        app.state.voice_pipelines = pipelines

    pipeline = pipelines.get(session_id)
    if pipeline is None:
        pipeline = VoicePipeline(
            asr=GeminiLiveASRProvider(),
            llm=GeminiFlashLLMProvider(),
            tts=GeminiTTSProvider(),
            context_store=ConversationContextStore(
                max_messages_per_session=settings.GEMINI_LLM_HISTORY_LIMIT
            ),
            session_manager=session_manager,
            timeout_seconds=settings.VOICE_PIPELINE_TIMEOUT_SECONDS,
            owner_user_id=owner_user_id,
            default_language=(
                settings.ASR_DEFAULT_LANGUAGE
                if settings.ASR_DEFAULT_LANGUAGE in {"en", "yo", "ha", "ig"}
                else "en"
            ),
        )
        pipelines[session_id] = pipeline
    return pipeline


async def _pipeline_websocket(
    websocket: WebSocket,
    session_id: str,
    owner_user_id: str,
) -> None:
    manager = get_voice_session_manager(websocket.app)
    try:
        pipeline = get_voice_pipeline(
            websocket.app,
            manager,
            session_id,
            owner_user_id,
        )
    except Exception as exc:
        await websocket.send_json({
            "type": "error",
            "code": "pipeline_unavailable",
            "message": "The multilingual voice pipeline could not be initialized.",
        })
        logger.warning(
            "Pipeline initialization failed for session %s: %s",
            session_id,
            exc,
        )
        manager.close_session(session_id)
        await websocket.close(code=1011)
        return

    selected_language = websocket.query_params.get("language", "").strip().lower()
    if selected_language not in {"en", "yo", "ha", "ig", ""}:
        await websocket.send_json({
            "type": "error",
            "code": "unsupported_language",
            "message": "language must be en, yo, ha, or ig.",
        })
        await websocket.close(code=1008)
        manager.close_session(session_id)
        pipelines = getattr(websocket.app.state, "voice_pipelines", None)
        if pipelines is not None:
            pipelines.pop(session_id, None)
        return

    selected_language = selected_language or None
    await websocket.send_json({
        "type": "ready",
        "mode": "pipeline",
        "session_id": session_id,
        "input_audio": "pcm16/16000",
        "output_audio": "pcm16/24000",
        "language": selected_language,
    })

    audio_chunks: list[bytes] = []
    total_audio_bytes = 0
    processing_task: asyncio.Task | None = None

    async def process_audio() -> None:
        if not audio_chunks:
            await websocket.send_json({
                "type": "error",
                "code": "empty_audio",
                "message": "No audio was received for this utterance.",
            })
            return

        utterance = b"".join(audio_chunks)
        audio_chunks.clear()

        async def audio_frames():
            yield utterance

        try:
            result = await pipeline.run(
                session_id=session_id,
                audio_frames=audio_frames(),
                language=selected_language,
            )
        except VoicePipelineLanguageError:
            await websocket.send_json({
                "type": "error",
                "code": "unsupported_language",
                "message": "The requested language is not supported.",
            })
            return
        except VoicePipelineTimeoutError:
            await websocket.send_json({
                "type": "error",
                "code": "pipeline_timeout",
                "message": "The voice pipeline timed out.",
            })
            return
        except VoicePipelineCancellationError:
            return
        except Exception as exc:
            stage = getattr(exc, "stage", "pipeline")
            await websocket.send_json({
                "type": "error",
                "code": f"{stage}_failure",
                "message": f"The voice pipeline failed during {stage}.",
            })
            logger.warning(
                "Voice pipeline failed in session %s at stage %s",
                session_id,
                stage,
            )
            return

        await websocket.send_json({
            "type": "transcript",
            "role": "user",
            "text": result.transcribed_text,
            "language": result.language,
        })
        await websocket.send_json({
            "type": "response",
            "role": "assistant",
            "text": result.assistant_response,
            "language": result.language,
        })
        await websocket.send_bytes(result.audio)
        await websocket.send_json({
            "type": "turn_complete",
            "timings": {
                "asr_seconds": result.timings.asr_seconds,
                "llm_seconds": result.timings.llm_seconds,
                "tts_seconds": result.timings.tts_seconds,
                "total_seconds": result.timings.total_seconds,
            },
        })

        user_id = websocket.query_params.get("user_id", "").strip()
        conversation_id = websocket.query_params.get("conversation_id", "").strip()
        try:
            await save_voice_message(
                conversation_id,
                user_id,
                "user",
                result.transcribed_text,
            )
            await save_voice_message(
                conversation_id,
                user_id,
                "assistant",
                result.assistant_response,
            )
        except Exception:
            logger.exception(
                "Failed to persist pipeline transcripts for session %s",
                session_id,
            )

    try:
        while True:
            if processing_task is not None and processing_task.done():
                processing_task = None
            if manager.is_expired(session_id):
                await websocket.send_json({
                    "type": "error",
                    "code": "session_expired",
                    "message": "The voice session reached its maximum duration.",
                })
                break

            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break

            if "bytes" in message:
                if processing_task is not None and not processing_task.done():
                    await websocket.send_json({
                        "type": "error",
                        "code": "processing",
                        "message": "Wait for the current utterance to complete.",
                    })
                    continue
                chunk = message["bytes"]
                if not chunk:
                    continue
                if len(chunk) % 2 != 0:
                    await websocket.send_json({
                        "type": "error",
                        "code": "invalid_audio",
                        "message": "Audio chunks must contain complete PCM16 samples.",
                    })
                    continue
                if total_audio_bytes + len(chunk) > settings.VOICE_PIPELINE_MAX_AUDIO_BYTES:
                    await websocket.send_json({
                        "type": "error",
                        "code": "audio_too_large",
                        "message": "The utterance exceeds the maximum audio size.",
                    })
                    continue
                audio_chunks.append(chunk)
                total_audio_bytes += len(chunk)
                continue

            if "text" not in message:
                continue

            try:
                payload = json.loads(message["text"])
            except json.JSONDecodeError:
                await websocket.send_json({
                    "type": "error",
                    "code": "invalid_json",
                    "message": "Expected a JSON control message.",
                })
                continue

            message_type = payload.get("type")
            if message_type == "set_language":
                language = payload.get("language")
                if language not in {"en", "yo", "ha", "ig"}:
                    await websocket.send_json({
                        "type": "error",
                        "code": "unsupported_language",
                        "message": "language must be en, yo, ha, or ig.",
                    })
                else:
                    selected_language = language
                    await websocket.send_json({
                        "type": "language_selected",
                        "language": language,
                    })
            elif message_type == "audio":
                encoded = payload.get("data")
                if not isinstance(encoded, str):
                    await websocket.send_json({
                        "type": "error",
                        "code": "invalid_audio",
                        "message": "audio data must be a base64 string.",
                    })
                    continue
                try:
                    chunk = base64.b64decode(encoded, validate=True)
                except Exception:
                    await websocket.send_json({
                        "type": "error",
                        "code": "invalid_audio",
                        "message": "audio data must be valid base64.",
                    })
                    continue
                if not chunk or len(chunk) % 2 != 0:
                    await websocket.send_json({
                        "type": "error",
                        "code": "invalid_audio",
                        "message": "audio data must contain complete PCM16 samples.",
                    })
                    continue
                if total_audio_bytes + len(chunk) > settings.VOICE_PIPELINE_MAX_AUDIO_BYTES:
                    await websocket.send_json({
                        "type": "error",
                        "code": "audio_too_large",
                        "message": "The utterance exceeds the maximum audio size.",
                    })
                    continue
                audio_chunks.append(chunk)
                total_audio_bytes += len(chunk)
            elif message_type == "audio_end":
                if processing_task is not None and not processing_task.done():
                    await websocket.send_json({
                        "type": "error",
                        "code": "processing",
                        "message": "Wait for the current utterance to complete.",
                    })
                    continue
                processing_task = asyncio.create_task(process_audio())
                total_audio_bytes = 0
            elif message_type == "ping":
                await websocket.send_json({"type": "pong"})
            elif message_type == "close":
                break
            else:
                await websocket.send_json({
                    "type": "error",
                    "code": "unsupported_message",
                    "message": f"Unsupported message type: {message_type}",
                })
    except WebSocketDisconnect:
        logger.info("Pipeline voice websocket disconnected: %s", session_id)
    finally:
        if processing_task is not None:
            processing_task.cancel()
            await asyncio.gather(processing_task, return_exceptions=True)
        pipeline.cleanup_session(session_id)
        pipelines = getattr(websocket.app.state, "voice_pipelines", None)
        if pipelines is not None:
            pipelines.pop(session_id, None)


async def _gemini_live_websocket(
    websocket: WebSocket,
    session,
    manager: VoiceSessionManager,
    user_id: str,
    conversation_id: str,
) -> None:
    provider: Gemini_Voice_Service | None = None

    try:
        provider = Gemini_Voice_Service()
        session.provider_session = provider
        await provider.connect()
        await websocket.send_json({
            "type": "ready",
            "mode": "gemini_live",
            "session_id": session.session_id,
            "input_audio": "pcm16/16000",
            "output_audio": "pcm16/24000",
        })

        async def receive_from_gemini() -> None:
            async for event in provider.receive_events():
                if not session.active:
                    break

                audio_chunks, input_text, output_text = _content_from_event(event)
                for chunk in audio_chunks:
                    await websocket.send_bytes(chunk)

                if input_text:
                    await websocket.send_json({"type": "transcript", "role": "user", "text": input_text})
                    try:
                        await save_voice_message(conversation_id, user_id, "user", input_text)
                    except Exception:
                        logger.exception("Failed to persist user voice transcript")

                if output_text:
                    await websocket.send_json({"type": "transcript", "role": "assistant", "text": output_text})
                    try:
                        await save_voice_message(conversation_id, user_id, "assistant", output_text)
                    except Exception:
                        logger.exception("Failed to persist assistant voice transcript")

                server_content = getattr(event, "server_content", None)
                if getattr(server_content, "turn_complete", False):
                    await websocket.send_json({"type": "turn_complete"})

        provider_task = asyncio.create_task(receive_from_gemini())
        session.provider_task = provider_task

        while session.active:
            if manager.is_expired(session.session_id):
                await websocket.send_json({
                    "type": "error",
                    "code": "session_expired",
                    "message": "The voice session reached its maximum duration.",
                })
                break
            message = await websocket.receive()
            session.last_activity_at = datetime.now(timezone.utc)

            if message["type"] == "websocket.disconnect":
                break

            if "bytes" in message:
                chunk = message["bytes"]
                if not chunk:
                    continue
                if len(chunk) % 2 != 0:
                    await websocket.send_json({
                        "type": "error",
                        "code": "invalid_audio",
                        "message": "Audio chunks must contain complete PCM16 samples.",
                    })
                    continue
                if len(chunk) > settings.VOICE_PIPELINE_MAX_AUDIO_BYTES:
                    await websocket.send_json({
                        "type": "error",
                        "code": "audio_too_large",
                        "message": "The audio message exceeds the maximum size.",
                    })
                    continue
                await provider.send_audio(chunk)
                continue

            if "text" not in message:
                continue

            try:
                payload = json.loads(message["text"])
            except json.JSONDecodeError:
                await websocket.send_json({
                    "type": "error",
                    "code": "invalid_json",
                    "message": "Expected a JSON control message.",
                })
                continue

            message_type = payload.get("type")
            if message_type == "audio":
                encoded = payload.get("data")
                if not isinstance(encoded, str):
                    raise ValueError("audio data must be a base64 string")
                try:
                    chunk = base64.b64decode(encoded, validate=True)
                except Exception:
                    raise ValueError("audio data must be valid base64")
                if not chunk or len(chunk) % 2 != 0:
                    raise ValueError(
                        "audio data must contain complete PCM16 samples"
                    )
                if len(chunk) > settings.VOICE_PIPELINE_MAX_AUDIO_BYTES:
                    raise ValueError("audio message exceeds the maximum size")
                await provider.send_audio(chunk)
            elif message_type == "text":
                text = payload.get("text")
                if not isinstance(text, str) or not text.strip():
                    raise ValueError("text must be a non-empty string")
                await provider.send_text(text.strip())
                try:
                    await save_voice_message(conversation_id, user_id, "user", text.strip())
                except Exception:
                    logger.exception("Failed to persist text voice message")
            elif message_type == "audio_end":
                await provider.send_audio_stream_end()
            elif message_type == "ping":
                await websocket.send_json({"type": "pong"})
            elif message_type == "close":
                break
            else:
                await websocket.send_json({
                    "type": "error",
                    "code": "unsupported_message",
                    "message": f"Unsupported message type: {message_type}",
                })
    except WebSocketDisconnect:
        logger.info("Voice websocket disconnected: %s", session.session_id)
    except ValueError as exc:
        await websocket.send_json({
            "type": "error",
            "code": "invalid_message",
            "message": str(exc),
        })
    except Exception:
        logger.exception("Voice websocket failed: %s", session.session_id)
        try:
            await websocket.send_json({
                "type": "error",
                "code": "provider_error",
                "message": "The voice provider connection failed.",
            })
        except Exception:
            pass
    finally:
        session.active = False
        provider_task = getattr(session, "provider_task", None)
        if provider_task is not None:
            provider_task.cancel()
            try:
                await asyncio.wait_for(
                    asyncio.gather(provider_task, return_exceptions=True),
                    timeout=settings.VOICE_WEBSOCKET_CLEANUP_TIMEOUT_SECONDS,
                )
            except asyncio.TimeoutError:
                logger.warning("Timed out cancelling Gemini receive task")
        if provider is not None:
            try:
                await asyncio.wait_for(
                    provider.close(),
                    timeout=settings.VOICE_WEBSOCKET_CLEANUP_TIMEOUT_SECONDS,
                )
            except asyncio.TimeoutError:
                logger.warning("Timed out closing Gemini Live session")
        manager.close_session(session.session_id)
    

@router.websocket("/ws/voice")
async def voice_websocket(websocket: WebSocket) -> None:
    conversation_id = websocket.query_params.get("conversation_id", "").strip()
    ticket = websocket.query_params.get("ticket", "").strip()
    origin = websocket.headers.get("origin")

    if not _origin_is_trusted(origin):
        await websocket.close(code=1008)
        return

    if not ticket:
        await websocket.accept()
        await websocket.send_json({
            "type": "error",
            "code": "missing_ticket",
            "message": "A valid short-lived voice ticket is required.",
        })
        await websocket.close(code=1008)
        return

    try:
        user_id = _consume_voice_ticket(
            websocket.app,
            ticket,
            origin,
        )
    except Exception:
        await websocket.accept()
        await websocket.send_json({
            "type": "error",
            "code": "invalid_ticket",
            "message": "The voice ticket is invalid, expired, or already used.",
        })
        await websocket.close(code=1008)
        return

    auth_state = ensure_auth_state(websocket.app)
    if not auth_state.connection_limiter.check(f"ws:{user_id}"):
        await websocket.accept()
        await websocket.send_json({
            "type": "error",
            "code": "connection_rate_limited",
            "message": "Too many voice connections.",
        })
        await websocket.close(code=1008)
        return

    await websocket.accept()

    if not conversation_id:
        await websocket.send_json({
            "type": "error",
            "code": "missing_params",
            "message": "conversation_id query parameter is required.",
        })
        await websocket.close(code=1008)
        return

    requested_mode = (
        websocket.query_params.get("voice_mode")
        or websocket.query_params.get("mode")
        or settings.VOICE_MODE
    ).strip().lower()

    if requested_mode not in {"gemini_live", "pipeline"}:
        await websocket.send_json({
            "type": "error",
            "code": "unsupported_voice_mode",
            "message": "voice_mode must be gemini_live or pipeline.",
        })
        await websocket.close(code=1008)
        return

    manager = get_voice_session_manager(websocket.app)
    try:
        session = manager.create_session(user_id, conversation_id)
    except ValueError as exc:
        await websocket.send_json({
            "type": "error",
            "code": "session_unavailable",
            "message": str(exc),
        })
        await websocket.close(code=1008)
        return

    if requested_mode == "pipeline":
        await _pipeline_websocket(
            websocket,
            session.session_id,
            user_id,
        )
    else:
        await _gemini_live_websocket(
            websocket,
            session,
            manager,
            user_id,
            conversation_id,
        )