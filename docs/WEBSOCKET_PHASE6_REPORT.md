# Phase 6: FastAPI WebSocket Integration Report

## 1. Integration architecture

`/ws/voice` is now a dual-mode dispatcher:

- `gemini_live`: existing continuous Gemini Live implementation.
- `pipeline`: independent ASR → LLM → TTS orchestration.

Default behavior is `gemini_live`. This preserves existing frontend behavior
and provides an opt-in fallback-safe migration path.

Mode selection:

```text
?voice_mode=gemini_live
?voice_mode=pipeline
?mode=pipeline
```

`voice_mode` is preferred. `mode` is accepted as a compatibility alias.

## 2. Existing frontend protocol

No React frontend source or WebSocket client implementation exists in this
repository.

The existing documented protocol is preserved:

- 16 kHz mono PCM16 binary input.
- 24 kHz mono PCM16 binary output.
- Raw binary WebSocket audio frames.
- JSON `text`, `audio`, `audio_end`, `ping`, and `close` messages.
- JSON transcripts and `turn_complete`.

No frontend files were modified.

## 3. Pipeline WebSocket behavior

Pipeline mode supports complete utterances:

1. Browser sends raw PCM16 chunks or JSON base64 `audio` chunks.
2. Browser sends `{"type":"audio_end"}`.
3. The server sends one ASR transcript.
4. The server sends one assistant response.
5. The server sends one combined 24 kHz PCM16 audio frame.
6. The server sends `turn_complete`.

Pipeline mode does not provide continuous ASR partials or incremental LLM/TTS
streaming over the WebSocket; provider and Phase 5 stage behavior is currently
request-complete.

Pipeline JSON extension:

```json
{"type":"set_language","language":"yo"}
```

Returns:

```json
{"type":"language_selected","language":"yo"}
```

## 4. Session management

The existing `VoiceSessionManager` creates one session per connection/user.
Gemini Live mode closes Gemini and the session on disconnect or provider cleanup.

Pipeline mode:

- Uses the generated session ID for context isolation.
- Stores context by session ID.
- Clears context and closes the session after disconnect or cleanup.
- Cancels an in-progress pipeline task during disconnect.
- Rejects processing a second utterance while one is in progress.

No Redis or PostgreSQL session state was introduced.

## 5. Audio validation

The pipeline mode validates:

- Complete PCM16 16-bit samples.
- Base64 encoding.
- Maximum configured utterance size.
- Empty utterances.
- Provider text and output audio.

The default maximum is 10 MiB.

Oversized or invalid chunks return structured errors and do not enter provider
processing.

## 6. Error handling

Examples:

- `unsupported_voice_mode`
- `missing_params`
- `session_unavailable`
- `pipeline_unavailable`
- `unsupported_language`
- `empty_audio`
- `invalid_audio`
- `audio_too_large`
- `processing`
- `session_expired`
- `asr_failure`
- `llm_failure`
- `tts_failure`
- `pipeline_timeout`

Provider credentials and raw provider exceptions are not returned to clients.

## 7. Tests

Command:

```text
python -m unittest discover -s tests -v
```

Actual result:

- 68 tests passed.
- Gemini Live route and provider-failure fallback tests passed.
- Pipeline WebSocket ready and language tests passed.
- Pipeline complete audio response test passed.
- Existing ASR, LLM, TTS, session, and pipeline tests remained passing.

No real provider credentials or live external provider calls are required.

## 8. Security and remaining limitations

The existing route still uses `user_id` from the query string. Authentication,
authorization, origin enforcement at the WebSocket layer, and per-user room
ownership are not implemented.

The route should not be described as production-authenticated.

Remaining resource notes:

- Context is process-local.
- Multiple workers do not share pipeline context.
- SQLite transcript writes can be non-atomic with provider response timing.
- The pipeline mode does not support continuous ASR.
- No reconnection or replay protocol is implemented.

## 9. Compatibility and Phase 7 readiness

Gemini Live remains available and is the default.

The existing audio protocol remains backward-compatible.

The project is ready for a later transport/production-hardening phase, but
authentication and distributed session coordination must be addressed before
production deployment.
