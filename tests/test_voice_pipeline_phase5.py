from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))
sys.path.insert(0, str(REPOSITORY_ROOT / "backend"))

from ai_services.voice.conversation_context import ConversationContextStore
from ai_services.voice.exceptions import (
    VoicePipelineCancellationError,
    VoicePipelineLanguageError,
    VoicePipelineStageError,
    VoicePipelineTimeoutError,
)
from ai_services.voice.interfaces import (
    ASRSegment,
    ASRProvider,
    ChatMessage,
    LLMProvider,
    TTSProvider,
)
from ai_services.voice.pipeline import VoicePipeline
from ai_services.voice.voice_session_service import VoiceSessionManager


class FakeASR:
    def __init__(
        self,
        text="",
        language=None,
        error=None,
        wait_seconds=0,
    ) -> None:
        self.text = text
        self.language = language
        self.error = error
        self.wait_seconds = wait_seconds
        self.calls = []

    def transcribe_stream(self, audio_frames, *, language=None):
        async def stream():
            self.calls.append(language)
            if self.wait_seconds:
                await asyncio.sleep(self.wait_seconds)
            if self.error is not None:
                raise self.error
            if self.text:
                yield ASRSegment(
                    text=self.text,
                    is_final=True,
                    language=self.language,
                )

        return stream()


class FakeLLM:
    def __init__(self, text="", error=None, wait_seconds=0) -> None:
        self.text = text
        self.error = error
        self.wait_seconds = wait_seconds
        self.calls = []

    def generate_stream(self, messages, *, language=None):
        async def stream():
            self.calls.append((list(messages), language))
            if self.wait_seconds:
                await asyncio.sleep(self.wait_seconds)
            if self.error is not None:
                raise self.error
            if self.text:
                for chunk in (self.text[:3], self.text[3:]):
                    if chunk:
                        yield chunk

        return stream()


class FakeTTS:
    def __init__(self, audio=b"\x00\x01\x02\x03", error=None, wait_seconds=0) -> None:
        self.audio = audio
        self.error = error
        self.wait_seconds = wait_seconds
        self.calls = []

    def synthesize_stream(self, text, *, language):
        async def stream():
            self.calls.append(language)
            if self.wait_seconds:
                await asyncio.sleep(self.wait_seconds)
            if self.error is not None:
                raise self.error
            if self.audio:
                yield self.audio

        return stream()


async def pcm_frames(*chunks):
    for chunk in chunks:
        yield chunk


class VoicePipelineTests(unittest.TestCase):
    def make_pipeline(
        self,
        *,
        asr=None,
        llm=None,
        tts=None,
        context_store=None,
        session_manager=None,
        timeout_seconds=1,
        default_language="en",
    ):
        asr = asr or FakeASR("Hello", "en")
        llm = llm or FakeLLM("Response")
        tts = tts or FakeTTS()
        return VoicePipeline(
            asr=asr,
            llm=llm,
            tts=tts,
            context_store=context_store,
            session_manager=session_manager,
            timeout_seconds=timeout_seconds,
            default_language=default_language,
        )

    def test_successful_pipeline_result(self) -> None:
        pipeline = self.make_pipeline()

        result = asyncio.run(
            pipeline.run(
                session_id="session-1",
                audio_frames=pcm_frames(b"\x00\x01"),
            )
        )

        self.assertEqual(result.session_id, "session-1")
        self.assertEqual(result.transcribed_text, "Hello")
        self.assertEqual(result.language, "en")
        self.assertEqual(result.assistant_response, "Response")
        self.assertEqual(result.audio, b"\x00\x01\x02\x03")
        self.assertEqual(result.audio_format, "pcm16")
        self.assertEqual(result.sample_rate, 24000)
        self.assertGreater(result.timings.total_seconds, 0)

    def test_four_language_flows_and_propagation(self) -> None:
        for language in ("en", "yo", "ha", "ig"):
            asr = FakeASR("Transcription", language)
            llm = FakeLLM("Generated response")
            tts = FakeTTS()
            pipeline = self.make_pipeline(asr=asr, llm=llm, tts=tts)

            result = asyncio.run(
                pipeline.run(
                    session_id=f"session-{language}",
                    audio_frames=pcm_frames(b"\x00\x01"),
                    language=language,
                )
            )

            self.assertEqual(asr.calls, [language])
            self.assertEqual(llm.calls[0][1], language)
            self.assertEqual(tts.calls, [language])
            self.assertEqual(result.language, language)

    def test_detected_language_is_used_when_not_selected(self) -> None:
        asr = FakeASR("Bawo", "yo")
        llm = FakeLLM("Idahun")
        tts = FakeTTS()
        pipeline = self.make_pipeline(asr=asr, llm=llm, tts=tts)

        result = asyncio.run(
            pipeline.run(
                session_id="session-yo",
                audio_frames=pcm_frames(b"\x00\x01"),
            )
        )

        self.assertEqual(result.language, "yo")
        self.assertEqual(llm.calls[0][1], "yo")
        self.assertEqual(tts.calls, ["yo"])

    def test_selected_language_overrides_provider_detection(self) -> None:
        asr = FakeASR("Hello", "ha")
        llm = FakeLLM("Hello response")
        tts = FakeTTS()
        pipeline = self.make_pipeline(asr=asr, llm=llm, tts=tts)

        result = asyncio.run(
            pipeline.run(
                session_id="session-en",
                audio_frames=pcm_frames(b"\x00\x01"),
                language="en",
            )
        )

        self.assertEqual(result.language, "en")

    def test_unsupported_language_is_rejected(self) -> None:
        pipeline = self.make_pipeline(
            asr=FakeASR("Bonjour", "fr"),
        )

        with self.assertRaises(VoicePipelineLanguageError):
            asyncio.run(
                pipeline.run(
                    session_id="session-fr",
                    audio_frames=pcm_frames(b"\x00\x01"),
                )
            )

    def test_asr_failure_does_not_change_context(self) -> None:
        store = ConversationContextStore()
        pipeline = self.make_pipeline(
            asr=FakeASR(error=RuntimeError("asr failed")),
            context_store=store,
        )

        with self.assertRaises(VoicePipelineStageError) as caught:
            asyncio.run(
                pipeline.run(
                    session_id="session-a",
                    audio_frames=pcm_frames(b"\x00\x01"),
                )
            )

        self.assertEqual(caught.exception.stage, "asr")
        self.assertEqual(store.get("session-a"), ())

    def test_llm_failure_does_not_change_context(self) -> None:
        store = ConversationContextStore()
        pipeline = self.make_pipeline(
            llm=FakeLLM(error=RuntimeError("llm failed")),
            context_store=store,
        )

        with self.assertRaises(VoicePipelineStageError) as caught:
            asyncio.run(
                pipeline.run(
                    session_id="session-a",
                    audio_frames=pcm_frames(b"\x00\x01"),
                )
            )

        self.assertEqual(caught.exception.stage, "llm")
        self.assertEqual(store.get("session-a"), ())

    def test_tts_failure_does_not_change_context(self) -> None:
        store = ConversationContextStore()
        pipeline = self.make_pipeline(
            tts=FakeTTS(error=RuntimeError("tts failed")),
            context_store=store,
        )

        with self.assertRaises(VoicePipelineStageError) as caught:
            asyncio.run(
                pipeline.run(
                    session_id="session-a",
                    audio_frames=pcm_frames(b"\x00\x01"),
                )
            )

        self.assertEqual(caught.exception.stage, "tts")
        self.assertEqual(store.get("session-a"), ())

    def test_success_preserves_isolated_conversation_context(self) -> None:
        store = ConversationContextStore()
        pipeline = self.make_pipeline(
            llm=FakeLLM("Answer"),
            context_store=store,
        )

        asyncio.run(
            pipeline.run(
                session_id="session-a",
                audio_frames=pcm_frames(b"\x00\x01"),
                language="en",
            )
        )

        history_a = store.get("session-a")
        history_b = store.get("session-b")
        self.assertEqual(
            [message.role for message in history_a],
            ["user", "assistant"],
        )
        self.assertEqual(history_b, ())

    def test_context_is_included_in_llm_request(self) -> None:
        store = ConversationContextStore()
        store.add("session-a", ChatMessage("user", "First"))
        store.add("session-a", ChatMessage("assistant", "First answer"))
        llm = FakeLLM("Second answer")
        pipeline = self.make_pipeline(
            llm=llm,
            context_store=store,
        )

        asyncio.run(
            pipeline.run(
                session_id="session-a",
                audio_frames=pcm_frames(b"\x00\x01"),
                language="en",
            )
        )

        messages = llm.calls[0][0]
        self.assertEqual(
            [message.content for message in messages],
            ["First", "First answer", "Hello"],
        )

    def test_pipeline_timeout_is_structured(self) -> None:
        pipeline = self.make_pipeline(
            llm=FakeLLM(wait_seconds=0.05),
            timeout_seconds=0.01,
        )

        with self.assertRaises(VoicePipelineTimeoutError):
            asyncio.run(
                pipeline.run(
                    session_id="session-a",
                    audio_frames=pcm_frames(b"\x00\x01"),
                )
            )

    def test_pipeline_cancellation_is_structured(self) -> None:
        pipeline = self.make_pipeline(
            llm=FakeLLM(wait_seconds=60),
        )

        async def run() -> None:
            task = asyncio.create_task(
                pipeline.run(
                    session_id="session-a",
                    audio_frames=pcm_frames(b"\x00\x01"),
                )
            )
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(VoicePipelineCancellationError):
                await task

        asyncio.run(run())

    def test_cleanup_clears_context_and_session(self) -> None:
        manager = VoiceSessionManager(
            max_sessions=2,
            max_duration_seconds=60,
        )
        session = manager.create_session("user-a", "conversation-a")
        store = ConversationContextStore()
        store.add(session.session_id, ChatMessage("user", "Hello"))
        pipeline = self.make_pipeline(
            context_store=store,
            session_manager=manager,
        )

        self.assertTrue(pipeline.cleanup_session(session.session_id))
        self.assertEqual(store.get(session.session_id), ())
        self.assertIsNone(manager.get_session(session.session_id))

    def test_missing_active_session_is_rejected(self) -> None:
        manager = VoiceSessionManager(
            max_sessions=2,
            max_duration_seconds=60,
        )
        pipeline = self.make_pipeline(session_manager=manager)

        with self.assertRaises(VoicePipelineStageError):
            asyncio.run(
                pipeline.run(
                    session_id="missing-session",
                    audio_frames=pcm_frames(b"\x00\x01"),
                )
            )

    def test_two_concurrent_sessions_remain_isolated(self) -> None:
        store = ConversationContextStore()
        pipeline = self.make_pipeline(
            asr=FakeASR("Hello", "en"),
            llm=FakeLLM("Response"),
            tts=FakeTTS(),
            context_store=store,
        )

        async def run_sessions():
            return await asyncio.gather(
                pipeline.run(
                    session_id="session-a",
                    audio_frames=pcm_frames(b"\x00\x01"),
                    language="en",
                ),
                pipeline.run(
                    session_id="session-b",
                    audio_frames=pcm_frames(b"\x00\x01"),
                    language="en",
                ),
            )

        results = asyncio.run(run_sessions())
        self.assertEqual(results[0].session_id, "session-a")
        self.assertEqual(results[1].session_id, "session-b")
        self.assertEqual(
            [message.content for message in store.get("session-a")],
            ["Hello", "Response"],
        )
        self.assertEqual(
            [message.content for message in store.get("session-b")],
            ["Hello", "Response"],
        )

    def test_consecutive_turns_for_one_session_are_serialized(self) -> None:
        store = ConversationContextStore()
        llm = FakeLLM("Response")
        pipeline = self.make_pipeline(
            llm=llm,
            context_store=store,
        )

        async def run_turns():
            return await asyncio.gather(
                pipeline.run(
                    session_id="session-a",
                    audio_frames=pcm_frames(b"\x00\x01"),
                    language="en",
                ),
                pipeline.run(
                    session_id="session-a",
                    audio_frames=pcm_frames(b"\x00\x01"),
                    language="en",
                ),
            )

        asyncio.run(run_turns())
        history = store.get("session-a")
        self.assertEqual(len(history), 4)

    def test_mocked_stage_benchmark_is_measured(self) -> None:
        asr = FakeASR("Hello", "en", wait_seconds=0.001)
        llm = FakeLLM("Response", wait_seconds=0.001)
        tts = FakeTTS(wait_seconds=0.001)
        pipeline = self.make_pipeline(asr=asr, llm=llm, tts=tts)

        result = asyncio.run(
            pipeline.run(
                session_id="benchmark",
                audio_frames=pcm_frames(b"\x00\x01"),
                language="en",
            )
        )

        self.assertGreaterEqual(result.timings.asr_seconds, 0)
        self.assertGreaterEqual(result.timings.llm_seconds, 0)
        self.assertGreaterEqual(result.timings.tts_seconds, 0)
        self.assertGreaterEqual(result.timings.total_seconds, 0)


if __name__ == "__main__":
    unittest.main()
