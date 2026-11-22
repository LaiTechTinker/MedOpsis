# Phase 5: Voice Pipeline Orchestrator Report

## 1. Pipeline architecture

The independent pipeline is implemented in
[pipeline.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/voice/pipeline.py>)
and follows:

```text
Incoming PCM audio
  -> ASRProvider.transcribe_stream()
  -> final transcript + optional detected language
  -> session-isolated ConversationContextStore
  -> LLMProvider.generate_stream()
  -> assistant text
  -> TTSProvider.synthesize_stream()
  -> ordered 24 kHz mono PCM16 chunks
  -> VoicePipelineResult
```

The orchestrator does not duplicate ASR, LLM, or TTS internals.

## 2. Structured result

`VoicePipelineResult` contains:

- Session identifier.
- Final transcribed text.
- Resolved language.
- Generated assistant response.
- Combined PCM16 audio bytes.
- Audio format and content type.
- Sample rate and channel count.
- ASR, LLM, TTS, and total timings.
- Non-sensitive provider metadata.

The result is independent of the existing WebSocket protocol.

## 3. Language propagation

Supported identifiers:

- `en`
- `yo`
- `ha`
- `ig`

The pipeline applies language in this priority:

1. Explicit selected language.
2. Final ASR segment detected language.
3. Pipeline default language (`en`).

The resolved language is passed to both LLM and TTS. Unsupported selected or
detected languages raise `VoicePipelineLanguageError`.

This structure does not claim real Yoruba, Hausa, Igbo, or Nigerian-English
quality for providers where measured support is unavailable.

## 4. Session and conversation context

The orchestrator uses `ConversationContextStore`, keyed by `session_id`.

Context behavior:

- Existing history is read before the LLM call.
- The transcribed user message is appended to the call context.
- User and assistant messages are added to persistent context only after ASR,
  LLM, and TTS all succeed.
- ASR, LLM, or TTS failures leave context unchanged.
- Session cleanup clears context.
- An optional `VoiceSessionManager` validates active voice sessions.

Messages and histories are not shared across session IDs.

## 5. Error and cancellation handling

Dedicated pipeline exceptions cover:

- Overall timeout.
- User/request cancellation.
- Unsupported language.
- Missing/inactive sessions.
- ASR stage failure.
- LLM stage failure.
- TTS stage failure.
- Invalid provider result data.

Exceptions expose stage names and safe messages rather than raw provider details
or credentials.

The pipeline is protected by `VOICE_PIPELINE_TIMEOUT_SECONDS`, defaulting to 90
seconds. Stage operations remain responsible for provider-specific internal
cancellation and cleanup.

## 6. Observability

Structured log messages report:

- Pipeline started.
- ASR completed with duration.
- LLM completed with duration.
- TTS completed with duration.
- Pipeline completed with total duration.
- Pipeline failed with session and stage context.

Raw audio, transcripts, API keys, and sensitive provider errors are not logged.

## 7. Files created and modified

Created:

- [pipeline.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/voice/pipeline.py>)
- [test_voice_pipeline_phase5.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/tests/test_voice_pipeline_phase5.py>)

Modified:

- [exceptions.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/voice/exceptions.py>)
- [config.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/core/config.py>)
- [.env.example](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/.env.example>)
- [voice/__init__.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/voice/__init__.py>)
- [voice_feature.md](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/docs/voice_feature.md>)

## 8. Tests

Command:

```text
python -m unittest discover -s tests -v
```

Actual result:

- 66 tests passed.
- Successful end-to-end mocked execution passed.
- English, Yoruba, Hausa, and Igbo flows passed.
- Language propagation passed.
- ASR, LLM, and TTS failure isolation passed.
- Unsupported language passed.
- Session isolation and context preservation passed.
- Timeout and cancellation passed.
- Successful/failed history integrity passed.
- Session cleanup passed.
- Audio result structure passed.

The suite uses mocked providers and does not require provider credentials or
real ASR, LLM, or TTS calls.

## 9. Known limitations

- The pipeline is independent and is not integrated into `/ws/voice`.
- Conversation context remains process-local.
- No Redis or database-backed session coordination was introduced.
- ASR, LLM, and TTS language quality remains subject to provider benchmarks.
- Provider calls run sequentially; this is intentional because pipeline stages
  depend on prior stage output.
- The TTS provider's text is accepted after the complete LLM response is
  collected. Provider audio streaming remains active inside the TTS stage.

## 10. Replaceability and Phase 6 readiness

ASR, LLM, and TTS remain independently replaceable through their Phase 1
Protocol interfaces.

Gemini Live remains unchanged.

The project is ready for Phase 6, which can integrate this independent pipeline
with the WebSocket route or another transport, but no route integration was
implemented in Phase 5.
