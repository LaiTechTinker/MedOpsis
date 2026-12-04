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

from ai_services.core.config import settings
from ai_services.voice.interfaces import (
    ASRProvider,
    ASRSegment,
    ChatMessage,
    LLMProvider,
    TTSProvider,
)
from ai_services.voice.exceptions import (
    ASRProviderError,
    ASRProviderTimeoutError,
    InvalidAudioError,
)
from ai_services.voice.providers.gemini_live_asr import GeminiLiveASRProvider
from ai_services.voice.voice_session_service import VoiceSessionManager
from backend.app.api.voice import _content_from_event

from backend.app.auth import AuthenticationState


def issue_test_voice_ticket(app, user_id="test-user"):
    state = getattr(app.state, "auth_state", None)
    if state is None:
        state = AuthenticationState()
        app.state.auth_state = state
    return state.tickets.issue(user_id, None)[0]


class ASRFake:
    async def transcribe_stream(self, audio_frames):
        async for _ in audio_frames:
            yield ASRSegment(text="hello", is_final=True, language="en")


class LLMFake:
    async def generate_stream(self, messages, *, language=None):
        for message in messages:
            yield message.content


class TTSFake:
    async def synthesize_stream(self, text, *, language):
        async for chunk in text:
            yield chunk.encode("utf-8")


class ProviderInterfaceTests(unittest.TestCase):
    def test_protocols_accept_async_future_provider_shapes(self) -> None:
        self.assertIsInstance(ASRFake(), ASRProvider)
        self.assertIsInstance(LLMFake(), LLMProvider)
        self.assertIsInstance(TTSFake(), TTSProvider)

    def test_provider_interfaces_do_not_require_gemini_live(self) -> None:
        self.assertTrue(hasattr(ASRFake(), "transcribe_stream"))
        self.assertTrue(hasattr(LLMFake(), "generate_stream"))
        self.assertTrue(hasattr(TTSFake(), "synthesize_stream"))


class VoiceSessionTests(unittest.TestCase):
    def test_create_close_and_user_slot(self) -> None:
        manager = VoiceSessionManager(max_sessions=2, max_duration_seconds=60)
        session = manager.create_session("user-1", "conversation-1")

        self.assertEqual(manager.get_session(session.session_id), session)
        self.assertEqual(manager.get_active_session_for_user("user-1"), session)
        self.assertTrue(manager.close_session(session.session_id))
        self.assertIsNone(manager.get_session(session.session_id))
        self.assertIsNone(manager.get_active_session_for_user("user-1"))

    def test_user_cannot_create_second_session(self) -> None:
        manager = VoiceSessionManager(max_sessions=2, max_duration_seconds=60)
        manager.create_session("user-1", "conversation-1")

        with self.assertRaisesRegex(ValueError, "active voice session"):
            manager.create_session("user-1", "conversation-2")

    def test_capacity_limit_is_enforced(self) -> None:
        manager = VoiceSessionManager(max_sessions=1, max_duration_seconds=60)
        manager.create_session("user-1", "conversation-1")

        with self.assertRaisesRegex(ValueError, "capacity"):
            manager.create_session("user-2", "conversation-2")

    def test_expired_session_is_closed(self) -> None:
        manager = VoiceSessionManager(max_sessions=2, max_duration_seconds=60)
        session = manager.create_session("user-1", "conversation-1")
        session.expires_at_monotonic = 0

        self.assertTrue(manager.is_expired(session.session_id))
        self.assertFalse(session.active)

    def test_close_session_cancels_provider_task(self) -> None:
        async def run() -> None:
            manager = VoiceSessionManager(max_sessions=2, max_duration_seconds=60)
            session = manager.create_session("user-1", "conversation-1")

            async def wait_forever() -> None:
                await asyncio.sleep(60)

            session.provider_task = asyncio.create_task(wait_forever())
            manager.close_session(session.session_id)
            await asyncio.sleep(0)

            self.assertTrue(session.provider_task.cancelled())

        asyncio.run(run())


class ConfigurationTests(unittest.TestCase):
    def test_existing_voice_audio_configuration_is_positive(self) -> None:
        self.assertGreater(settings.VOICE_INPUT_SAMPLE_RATE, 0)
        self.assertGreater(settings.VOICE_OUTPUT_SAMPLE_RATE, 0)
        self.assertGreater(settings.VOICE_WEBSOCKET_CLEANUP_TIMEOUT_SECONDS, 0)


class VoiceEventTests(unittest.TestCase):
    def test_content_from_event_extracts_audio_and_transcripts(self) -> None:
        event = SimpleNamespace(
            server_content=SimpleNamespace(
                input_transcription=SimpleNamespace(text="user text"),
                output_transcription=SimpleNamespace(text="assistant text"),
                model_turn=SimpleNamespace(
                    parts=[
                        SimpleNamespace(
                            inline_data=SimpleNamespace(data=b"\x01\x02")
                        )
                    ]
                ),
            )
        )

        audio, input_text, output_text = _content_from_event(event)
        self.assertEqual(audio, [b"\x01\x02"])
        self.assertEqual(input_text, "user text")
        self.assertEqual(output_text, "assistant text")


class FakeASRSession:
    def __init__(self, responses=None, send_error=None) -> None:
        self.responses = responses or []
        self.send_error = send_error
        self.sent_audio = []
        self.audio_stream_ended = False

    async def send_realtime_input(self, **kwargs) -> None:
        if self.send_error is not None:
            raise self.send_error
        if kwargs.get("audio") is not None:
            blob = kwargs["audio"]
            self.sent_audio.append(blob.data)
        if kwargs.get("audio_stream_end"):
            self.audio_stream_ended = True

    async def receive(self):
        for response in self.responses:
            yield response


class FakeLiveContext:
    def __init__(self, session) -> None:
        self.session = session
        self.connect_config = None

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        return None


class FakeLiveAIO:
    def __init__(self, context) -> None:
        self.context = context

    def live(self):
        return None


class FakeGeminiClient:
    class _AIO:
        def __init__(self, context) -> None:
            self.context = context

        def live_connect(self, **kwargs):
            self.context.connect_config = kwargs
            return self.context

    def __init__(self, context) -> None:
        self.aio = SimpleNamespace(
            live=SimpleNamespace(
                connect=lambda **kwargs: self._connect(context, kwargs)
            )
        )

    def _connect(self, context, kwargs):
        context.connect_config = kwargs
        return context


class GeminiLiveASRTests(unittest.TestCase):
    @staticmethod
    def _segment(text, is_final, interim=False):
        transcription = SimpleNamespace(text=text)
        server_content = SimpleNamespace(
            interim_input_transcription=transcription if interim else None,
            input_transcription=None if interim else transcription,
            turn_complete=not interim,
        )
        return SimpleNamespace(server_content=server_content)

    async def _transcribe(
        self,
        responses,
        *,
        language="en",
        frames=None,
        send_error=None,
        timeout=1,
        max_audio_bytes=10485760,
    ):
        session = FakeASRSession(responses, send_error)
        context = FakeLiveContext(session)
        client = FakeGeminiClient(context)
        provider = GeminiLiveASRProvider(
            api_key="test-key",
            model="gemini-3.5-transcribe-live",
            timeout_seconds=timeout,
            max_audio_bytes=max_audio_bytes,
            client=client,
        )

        async def audio_frames():
            for frame in frames or [b"\x00\x01" * 100]:
                yield frame

        results = [
            result
            async for result in provider.transcribe_stream(
                audio_frames(),
                language=language,
            )
        ]
        return results, context, session

    def test_interface_supports_native_gemini_streaming_shape(self) -> None:
        from ai_services.voice.interfaces import ASRProvider

        self.assertTrue(hasattr(GeminiLiveASRProvider, "transcribe_stream"))
        self.assertIsInstance(GeminiLiveASRProvider, type)
        provider = GeminiLiveASRProvider.__dict__["transcribe_stream"]
        self.assertTrue(callable(provider))

    def test_english_transcription_is_streamed(self) -> None:
        responses = [self._segment("Hello", is_final=False, interim=True)]
        results, _, session = asyncio.run(
            self._transcribe(responses, language="en")
        )
        self.assertEqual(results[0].text, "Hello")
        self.assertFalse(results[0].is_final)
        self.assertEqual(results[0].language, "en")
        self.assertEqual(session.sent_audio, [b"\x00\x01" * 100])

    def test_yoruba_language_selection(self) -> None:
        _, context, _ = asyncio.run(
            self._transcribe([], language="yo")
        )
        language_codes = context.connect_config["config"][
            "input_audio_transcription"
        ]["language_codes"]
        self.assertEqual(language_codes, ["yo"])

    def test_hausa_language_selection(self) -> None:
        _, context, _ = asyncio.run(
            self._transcribe([], language="ha")
        )
        language_codes = context.connect_config["config"][
            "input_audio_transcription"
        ]["language_codes"]
        self.assertEqual(language_codes, ["ha"])

    def test_igbo_language_selection(self) -> None:
        _, context, _ = asyncio.run(
            self._transcribe([], language="ig")
        )
        language_codes = context.connect_config["config"][
            "input_audio_transcription"
        ]["language_codes"]
        self.assertEqual(language_codes, ["ig"])

    def test_automatic_language_detection_can_be_selected(self) -> None:
        _, context, _ = asyncio.run(
            self._transcribe([], language=None)
        )
        language_codes = context.connect_config["config"][
            "input_audio_transcription"
        ]["language_codes"]
        self.assertEqual(language_codes, [])

    def test_final_transcription_is_marked_final(self) -> None:
        responses = [self._segment("Finished", is_final=True)]
        results, _, _ = asyncio.run(
            self._transcribe(responses, language="en")
        )
        self.assertEqual(results[0].text, "Finished")
        self.assertTrue(results[0].is_final)

    def test_invalid_odd_sized_pcm16_is_rejected(self) -> None:
        async def run() -> None:
            session = FakeASRSession([])
            context = FakeLiveContext(session)
            client = FakeGeminiClient(context)
            provider = GeminiLiveASRProvider(
                api_key="test-key",
                client=client,
                timeout_seconds=1,
            )

            async def audio_frames():
                yield b"\x00"

            results = [
                result
                async for result in provider.transcribe_stream(
                    audio_frames(),
                    language="en",
                )
            ]
            return results

        with self.assertRaises(InvalidAudioError):
            asyncio.run(run())

    def test_audio_size_limit_is_enforced(self) -> None:
        async def run() -> None:
            _, _, _ = await self._transcribe(
                [],
                language="en",
                frames=[b"\x00\x01" * 3],
                max_audio_bytes=4,
            )

        with self.assertRaises(InvalidAudioError):
            asyncio.run(run())

    def test_provider_failure_is_wrapped(self) -> None:
        async def run() -> None:
            await self._transcribe(
                [],
                language="en",
                send_error=RuntimeError("provider unavailable"),
            )

        with self.assertRaises(ASRProviderError):
            asyncio.run(run())

    def test_provider_timeout_is_wrapped(self) -> None:
        session = FakeASRSession([])
        context = FakeLiveContext(session)

        async def receive_forever():
            await asyncio.sleep(60)
            yield None

        session.receive = receive_forever
        client = FakeGeminiClient(context)
        provider = GeminiLiveASRProvider(
            api_key="test-key",
            client=client,
            timeout_seconds=0.01,
        )

        async def audio_frames():
            yield b"\x00\x01"

        async def run() -> None:
            async for _ in provider.transcribe_stream(
                audio_frames(),
                language="en",
            ):
                pass

        with self.assertRaises(ASRProviderTimeoutError):
            asyncio.run(run())


class PipelineWebSocketTests(unittest.TestCase):
    def test_pipeline_mode_returns_structured_result(self) -> None:
        from fastapi.testclient import TestClient
        from app.main import app

        class FakeTiming:
            asr_seconds = 0.1
            llm_seconds = 0.2
            tts_seconds = 0.3
            total_seconds = 0.6

        class FakeResult:
            transcribed_text = "Hello"
            assistant_response = "Hi"
            language = "en"
            audio = b"\x00\x01\x02\x03"
            timings = FakeTiming()

        class FakePipeline:
            def __init__(self) -> None:
                self.runs = []

            async def run(self, **kwargs):
                self.runs.append(kwargs)
                async for _ in kwargs["audio_frames"]:
                    pass
                return FakeResult()

            def cleanup_session(self, session_id):
                return True

        fake_pipeline = FakePipeline()
        app.state.voice_pipeline = fake_pipeline
        ticket = issue_test_voice_ticket(app, "pipeline-user")

        try:
            with TestClient(app) as client:
                with client.websocket_connect(
                    (
                        "/ws/voice?ticket=" + ticket
                        + "&conversation_id=pipeline-conversation"
                        + "&voice_mode=pipeline&language=en"
                    )
                ) as websocket:
                    ready = websocket.receive_json()
                    self.assertEqual(ready["mode"], "pipeline")
                    websocket.send_bytes(b"\x00\x01")
                    websocket.send_json({"type": "audio_end"})
                    transcript = websocket.receive_json()
                    response = websocket.receive_json()
                    audio = websocket.receive_bytes()
                    complete = websocket.receive_json()

                    self.assertEqual(transcript["role"], "user")
                    self.assertEqual(response["role"], "assistant")
                    self.assertEqual(audio, b"\x00\x01\x02\x03")
                    self.assertEqual(complete["type"], "turn_complete")
                    self.assertEqual(len(fake_pipeline.runs), 1)
        finally:
            if hasattr(app.state, "voice_pipeline"):
                del app.state.voice_pipeline

    def test_pipeline_language_extension(self) -> None:
        from fastapi.testclient import TestClient
        from app.main import app

        class FakePipeline:
            async def run(self, **kwargs):
                raise RuntimeError("not used")

            def cleanup_session(self, session_id):
                return True

        app.state.voice_pipeline = FakePipeline()
        ticket = issue_test_voice_ticket(app, "user")
        try:
            with TestClient(app) as client:
                with client.websocket_connect(
                    (
                        "/ws/voice?ticket=" + ticket
                        + "&conversation_id=conversation"
                        + "&voice_mode=pipeline"
                    )
                ) as websocket:
                    websocket.receive_json()
                    websocket.send_json(
                        {"type": "set_language", "language": "yo"}
                    )
                    selected = websocket.receive_json()
                    self.assertEqual(selected["type"], "language_selected")
                    self.assertEqual(selected["language"], "yo")
        finally:
            if hasattr(app.state, "voice_pipeline"):
                del app.state.voice_pipeline


class WebSocketTests(unittest.TestCase):
    def test_missing_parameters_are_rejected(self) -> None:
        from fastapi.testclient import TestClient
        from app.main import app

        ticket = issue_test_voice_ticket(app)
        with TestClient(app) as client:
            with client.websocket_connect(
                "/ws/voice?ticket=" + ticket
            ) as websocket:
                message = websocket.receive_json()
                self.assertEqual(message["code"], "missing_params")

    def test_provider_connection_failure_is_reported(self) -> None:
        from fastapi.testclient import TestClient
        from app.main import app

        class FailingProvider:
            def __init__(self) -> None:
                pass

            async def connect(self) -> None:
                raise RuntimeError("provider unavailable")

            async def close(self) -> None:
                return None

        ticket = issue_test_voice_ticket(app)
        with patch(
            "app.api.voice.Gemini_Voice_Service",
            FailingProvider,
        ):
            with TestClient(app) as client:
                with client.websocket_connect(
                    "/ws/voice?ticket="
                    + ticket
                    + "&conversation_id=test-conversation"
                ) as websocket:
                    message = websocket.receive_json()
                    self.assertEqual(message["code"], "provider_error")


if __name__ == "__main__":
    unittest.main()
