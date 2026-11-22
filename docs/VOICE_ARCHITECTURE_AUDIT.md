# VOICE_ARCHITECTURE_AUDIT.md

**Application:** Avram / MedOpsis  
**Audit scope:** Repository-backed backend architecture and voice integration assessment  
**Audit date:** 20 November 2026

## 1. Executive Summary

The repository contains a small FastAPI proof of concept for real-time voice communication. It is not a complete production backend.

Confirmed implementation:

- FastAPI application entry point.
- One health endpoint.
- One WebSocket voice endpoint.
- Gemini Live provider integration.
- In-memory voice session management.
- SQLite transcript persistence.
- Basic CORS configuration.
- Environment-based configuration.

The voice implementation sends 16 kHz PCM16 audio from the client to Gemini Live and returns Gemini Live output as 24 kHz PCM16 binary WebSocket frames. Gemini input/output transcriptions and SQLite transcript storage are also implemented.

Production gaps include:

- No authentication or authorization.
- No LiveKit or WebRTC infrastructure.
- No separate Nigerian ASR/TTS provider integration.
- No Redis-backed session coordination.
- No conversation-history reconstruction.
- No prompt-history model.
- No rate limiting or provider circuit breaker.
- No metrics or distributed tracing.
- No deployment or worker configuration.
- SQLite is unsuitable for distributed session coordination.
- Voice sessions exist only inside the current Python process.

The recommended target architecture is:

```text
React/Android
  -> LiveKit WebRTC
  -> Dedicated voice-agent worker
     -> VAD
     -> Streaming ASR
     -> Gemini Flash
     -> Streaming Nigerian-language TTS
  -> Redis session state
  -> Relational database

FastAPI
  -> Authentication
  -> LiveKit tokens
  -> Conversation APIs
  -> Session metadata
```

The current Gemini Live WebSocket route is suitable for a low-volume prototype or fallback transport, but an explicit ASR/LLM/TTS pipeline with LiveKit is more appropriate for production Nigerian-language voice.

---

## 2. Existing Backend Architecture

### 2.1 Repository Structure

The effective backend and AI implementation consists of:

```text
backend/
├── requirements.txt
└── app/
    ├── main.py
    ├── database.py
    └── api/
        └── voice.py

ai_services/
├── requirements.txt
├── core/
│   └── config.py
└── voice/
    ├── gemini_service.py
    └── voice_session_service.py
```

No REST conversation/user modules exist beyond the voice router and health route. No React frontend source, Android implementation, test suite, Docker configuration, worker configuration, or infrastructure-as-code exists in the repository.

### 2.2 Application Entry Point

[backend/app/main.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/app/main.py>) is the application entry point.

The lifespan handler:

- Calls `init_database()`.
- Yields application lifetime control.
- Calls `close_database()` during shutdown.

The application creates:

- `FastAPI`
- CORS middleware
- The voice API router
- `/health`

Confirmed start command:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

### 2.3 Request and WebSocket Flows

HTTP flow:

```text
Uvicorn -> FastAPI middleware -> route matching -> endpoint -> provider/database -> response
```

The only confirmed HTTP operation is:

```text
GET /health -> {"status": "ok"}
```

Voice WebSocket flow:

```text
Browser
  -> /ws/voice query parameters
  -> parameter validation
  -> VoiceSessionManager.create_session()
  -> Gemini_Voice_Service.connect()
  -> Gemini Live receive/send loop
  -> JSON/text and binary audio output
  -> SQLite transcript writes
  -> cleanup
```

The implementation starts in [voice.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/app/api/voice.py:64>).

### 2.4 Routing

[backend/app/api/voice.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/app/api/voice.py>) creates an `APIRouter` and exposes `/ws/voice`.

[backend/app/main.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/app/main.py>) includes that router.

No API versioning or additional REST modules are present.

### 2.5 Middleware

Only CORS middleware is present. It reads `CORS_ALLOWED_ORIGINS`, allows credentials, all methods, and all headers.

CORS is not authentication and does not provide WebSocket identity validation.

No middleware exists for:

- Authentication
- Request IDs
- Rate limiting
- Security headers
- Structured logging
- Metrics
- Tracing
- Request cancellation
- Provider latency monitoring

### 2.6 Authentication and Authorization

No authentication implementation exists.

[backend/app/api/voice.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/app/api/voice.py:66>) trusts `user_id` supplied as a query parameter.

It does not verify that:

- The caller is authenticated.
- The caller owns `conversation_id`.
- The caller can join the room/session.
- One user cannot manipulate another user's session.

Although [ai_services/core/config.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/core/config.py:32>) declares `JWT_ACCESS_TOKEN_TTL_MINUTES`, no JWT verification exists.

### 2.7 Database Configuration

SQLite is the only database implementation.

[backend/app/database.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/app/database.py>):

- Resolves `DATABASE_URI`.
- Supports only SQLite URIs.
- Opens a new connection for each operation.
- Creates `voice_messages`.
- Uses `asyncio.to_thread()` for writes.

Schema:

```text
voice_messages
  id
  conversation_id
  user_id
  role
  content
  created_at
```

Audio is not persisted. Transcript text is stored in plaintext.

There is no migration framework, ORM, user model, voice-session audit model, encryption policy, or retention policy.

### 2.8 Configuration

[ai_services/core/config.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/core/config.py>) centralizes environment settings and loads `ai_services/.env`.

Important variables:

- `GEMINI_API_KEY`
- `GEMINI_LIVE_MODEL`
- `VOICE_SYSTEM_INSTRUCTION`
- `VOICE_SESSION_MAX_DURATION_SECONDS`
- `VOICE_MAX_CONCURRENT_SESSIONS`
- `DATABASE_URI`
- `CORS_ALLOWED_ORIGINS`

The configured Gemini Live model is a preview model:

```text
gemini-2.5-flash-native-audio-preview-09-2025
```

Availability and future support require external verification.

### 2.9 Error Handling

[backend/app/api/voice.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/app/api/voice.py:181>) catches WebSocket disconnects, `ValueError`, and general exceptions.

Missing retryability metadata, backoff, circuit breaking, provider timeout, and structured metrics are significant gaps.

### 2.10 Logging and Monitoring

Standard Python logging provides Gemini connection and exception output.

There is no metrics system, distributed tracing, request IDs, latency histograms, session counters, or provider usage telemetry.

---

## 3. Existing AI Architecture

### 3.1 Gemini Integration

[ai_services/voice/gemini_service.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/voice/gemini_service.py>) implements Gemini Live.

It:

- Reads `GEMINI_API_KEY`.
- Creates `genai.Client`.
- Opens `client.aio.live.connect()`.
- Sends PCM audio.
- Sends text.
- Signals audio stream end.
- Receives Gemini Live events asynchronously.
- Closes the provider context manager.

The session requests:

- Audio response modality.
- System instructions.
- Input/output transcription.
- Automatic activity detection.

This is one provider session combining ASR, LLM, and TTS behavior.

### 3.2 Prompt Construction

The only prompt-like configuration is `VOICE_SYSTEM_INSTRUCTION`.

No prompt templates, versioning, locale-specific prompts, or language-selection prompt exists.

### 3.3 Conversation History

The database stores raw transcript rows, but no history is loaded when a new voice session starts.

The implementation does not:

- Retrieve prior messages.
- Supply conversation history to Gemini.
- Summarize prior turns.
- Persist provider-neutral conversation state.

A reconnect starts a provider session without previous conversation context.

### 3.4 Streaming

Gemini Live event streaming uses `session.receive()` and `receive_events()`.

The FastAPI route separately streams provider events to the WebSocket.

The implementation does not classify partial/final transcripts or interruption events separately.

### 3.5 Asynchronous Processing

The voice route and Gemini operations are asynchronous.

SQLite writes use `asyncio.to_thread()`.

Future VAD/resampling/audio-processing code must avoid blocking the event loop or execute in dedicated worker processes.

### 3.6 Credentials

The Gemini key is loaded from `GEMINI_API_KEY` on the backend.

No secret manager, key rotation, provider pool, or provider credential isolation exists.

---

## 4. Existing Real-Time Infrastructure

### 4.1 WebSockets

A direct FastAPI WebSocket is confirmed.

Characteristics:

- 16 kHz PCM16 binary client input.
- JSON text/control input.
- 24 kHz PCM16 binary server output.
- JSON transcript/control output.
- One provider receive task per session.
- In-process session bookkeeping.
- Cleanup on disconnect.

This is browser-to-FastAPI transport, not LiveKit/WebRTC media infrastructure.

### 4.2 WebRTC and LiveKit

Neither LiveKit nor WebRTC is present.

No room creation, participant authentication, agent dispatch, token generation, media tracks, or LiveKit dependency exists.

### 4.3 Audio Processing

No resampling, channel mixing, codec conversion, noise reduction, echo cancellation, or frame buffering exists.

The client is responsible for producing the required PCM format.

### 4.4 Streaming HTTP and SSE

No `StreamingResponse` or server-sent events implementation exists.

### 4.5 Background Workers

No Celery, RQ, Dramatiq, FastStream, ARQ, or dedicated process worker exists.

### 4.6 Queues and Redis

No Redis, Kafka, RabbitMQ, SQS, or media queue exists.

Redis is not configured. The session implementation cannot coordinate sessions across multiple Uvicorn workers or application instances.

---

## 5. Proposed Voice System Architecture

### Recommended target

```text
React/Android Client
  |
  | LiveKit room/media
  v
LiveKit Server
  |
  | LiveKit audio track
  v
Voice Agent Worker
  |
  ├── VAD
  ├── Streaming ASR
  ├── Gemini Flash
  └── Streaming Nigerian-language TTS
  |
  ├── Redis session state
  └── PostgreSQL transcript storage
```

FastAPI should remain the control plane for:

- Authentication.
- LiveKit room/token creation.
- Business APIs.
- Session metadata.
- Conversation persistence.
- Provider configuration.
- Rate limiting.
- Health and metrics.

The dedicated voice worker should handle:

- LiveKit room participation.
- VAD.
- ASR streaming.
- LLM response streaming.
- TTS streaming.
- Interruption and cancellation.
- Media buffering.

### Interim Gemini Live option

The existing architecture can remain an interim proof of concept:

```text
Client -> FastAPI WebSocket -> Gemini Live -> FastAPI -> Client
```

This is appropriate for rapid development or low-volume fallback.

It is not the preferred long-term architecture if Nigerian ASR/TTS quality, room-based calls, failover, or distributed scaling are required.

---

## 6. Recommended ASR Integration

### Initial recommendation

1. Evaluate Gemini Live for English, Yoruba, Hausa, and Igbo.
2. Run a benchmark with representative speakers and noisy environments.
3. Add a dedicated Nigerian ASR provider if Gemini misses quality or latency targets.

NCAIR/N-ATLaS, NaijaVox, and Orinode are proposed providers, not repository dependencies.

Verify:

- Streaming API availability.
- Yoruba, Hausa, Igbo and Nigerian English support.
- Code-switching behavior.
- Partial-result support.
- Punctuation and turn behavior.
- Deployment region.
- Latency.
- Pricing.
- Rate limits.
- Licensing.
- Data handling and retention.
- SDK availability.

These capabilities cannot be confirmed from the repository.

### VAD recommendation

The existing Gemini Live route already configures provider VAD behavior.

For a separate pipeline, Silero VAD is suitable as an initial candidate.

Silero licensing, runtime behavior, and accuracy for Nigerian accents require independent validation.

VAD should run in a dedicated voice worker rather than in FastAPI API workers.

---

## 7. Recommended LLM Integration

Gemini Flash should remain the LLM candidate.

For a split pipeline, introduce a provider-independent LLM service responsible for:

- Prompt assembly.
- Language selection.
- Conversation history.
- Streaming text generation.
- Safety instructions.
- Timeout and cancellation.
- Usage accounting.

Recommended flow:

```text
Final ASR text
  -> language normalization
  -> conversation state load
  -> prompt assembly
  -> Gemini Flash stream
  -> sentence/chunk segmentation
  -> TTS queue
```

Stream sentence or clause chunks rather than character-by-character text.

---

## 8. Recommended TTS Integration

No Nigerian-language TTS provider is currently implemented.

Measure:

- Yoruba pronunciation.
- Hausa pronunciation.
- Igbo pronunciation.
- Nigerian English pronunciation.
- Voice naturalness.
- Streaming support.
- Output format.
- Latency.
- Pricing.
- Licensing.
- Data retention.
- Regional availability.

Orinode and other providers remain proposals until verified.

Gemini Live is useful for an interim pipeline because it outputs audio directly. An explicit TTS service provides greater control over voice, language, cancellation, and provider fallback.

---

## 9. Audio Processing and Streaming Design

### 9.1 Transport

LiveKit/WebRTC is recommended for browser audio.

Benefits:

- NAT traversal.
- Jitter buffering.
- Packet-loss recovery.
- Built-in media rooms.
- Track lifecycle.
- Mobile support.

FastAPI should issue LiveKit credentials, not transport production media.

### 9.2 Input

The voice worker should:

- Subscribe to the participant audio track.
- Convert provider-native audio to ASR frame format.
- Frame audio in 20–40 ms blocks.
- Feed VAD and ASR asynchronously.
- Apply interruption cancellation.

### 9.3 Gemini Live prototype input/output

The current client format is:

- Input: mono signed 16-bit PCM at 16 kHz.
- Output: signed 16-bit PCM at 24 kHz.

Raw PCM does not require an audio container. The browser must:

- Down-mix and resample microphone audio.
- Convert to PCM16.
- Queue 24 kHz response frames.
- Use the Web Audio API for playback.

Do not use `decodeAudioData()` directly for raw PCM frames.

### 9.4 Backpressure

Use bounded queues with:

- Maximum queued input milliseconds.
- Maximum queued output milliseconds.
- Sequence numbers.
- Drop policy for stale audio.
- Cancellation state.
- Queue-depth telemetry.

---

## 10. Voice Session Management

### 10.1 Current Session Manager

[ai_services/voice/voice_session_service.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/voice/voice_session_service.py>) stores sessions in:

- `_sessions_by_id`
- `_sessions_by_user`

It enforces:

- One active session per user.
- Maximum global sessions.
- Maximum duration.

This state is process-local.

After a Uvicorn restart or with multiple workers:

- Existing provider sessions are lost or invisible.
- Session dictionaries reset.
- Active-session limits can become inconsistent.

### 10.2 Production Session State

Store:

- Session ID.
- User ID.
- Conversation ID.
- Room ID.
- Provider session ID.
- Selected language.
- Lifecycle state.
- Current turn ID.
- Cancellation state.
- Created and expiration timestamps.

Redis can coordinate distributed ownership. LiveKit should own media-room lifecycle. Relational storage should persist completed conversations and usage.

### 10.3 Interruption Handling

Implement states:

```text
idle -> listening/speaking -> interrupted -> cancelling -> ready
```

On interruption:

1. Cancel provider text generation.
2. Stop TTS synthesis.
3. Clear pending TTS/audio queues.
4. Cancel or invalidate the provider turn.
5. Increment turn sequence.
6. Ignore stale provider frames.
7. Begin a new user turn.

The current route has no explicit interruption state machine.

---

## 11. Latency Optimisation Strategy

### Targets

These are targets, not measured results:

| Stage | Target |
|---|---:|
| WebRTC/audio transport | 100–250 ms |
| VAD end-of-speech detection | 100–300 ms |
| ASR final result | 300–800 ms |
| Gemini Flash first text token | 300–700 ms |
| TTS first audio | 150–300 ms |
| End-to-end conversational response | 1.5–3.0 s |

### Required metrics

- `voice_session_connect_ms`
- `vad_end_detect_ms`
- `asr_partial_ms`
- `asr_final_ms`
- `llm_ttft_ms`
- `llm_total_ms`
- `tts_ttft_ms`
- `room_publish_ms`
- `end_to_end_turn_ms`
- `provider_error_count`
- `audio_queue_depth_ms`
- `session_duration_seconds`

### Optimizations

- Stream ASR and TTS rather than wait for completed files.
- Segment Gemini output into sentence/clause chunks.
- Start TTS on the first complete chunk.
- Cancel stale generations immediately.
- Batch or queue transcript writes away from the media hot path.
- Use bounded audio queues.
- Keep provider connections warm where supported.
- Separate CPU-heavy audio work from API workers.
- Measure regional latency before provider selection.

---

## 12. Security and Reliability Considerations

### Authentication

Before production:

- Authenticate REST and voice-room requests.
- Issue short-lived LiveKit tokens.
- Bind room participant identity to the authenticated user.
- Bind `conversation_id` to the authenticated user's account.
- Reject mismatched room/user/session data.

The current `user_id` query parameter is not authentication.

### LiveKit tokens

A token should include:

- User identity.
- Room name.
- Participant name.
- Limited publish permissions.
- Limited subscribe permissions.
- Short expiration.

Never expose LiveKit server credentials to the frontend.

### API key security

Gemini and provider keys must remain backend-only.

Use environment variables or a secret manager and rotate credentials.

### Privacy

Define:

- Audio consent.
- Transcript retention.
- Deletion behavior.
- Provider retention settings.
- Backup encryption.
- Access control.
- Audit logging.

SQLite currently stores plaintext transcripts.

### Session isolation

Do not share:

- Gemini/provider sessions.
- Redis conversation state.
- TTS/ASR state.
- Prompt history.
- Transcript buffers.

Every session must validate user, room, conversation, and turn identifiers.

### Reliability

Implement:

- Provider health checks.
- Retry only for retryable failures.
- Exponential backoff.
- Maximum retry counts.
- Circuit breakers.
- Clear user-facing errors.
- Provider usage telemetry.
- Request cancellation.
- Resource limits.

Every disconnect or interruption must cancel provider work and ignore stale responses.

Set limits for:

- Open provider sessions.
- Concurrent rooms.
- Audio queue memory.
- ASR and TTS workers.
- Gemini requests.
- Session duration.
- WebSocket idle duration.
- Audio bandwidth.

---

## 13. Deployment and Infrastructure Requirements

### Confirmed deployment evidence

No hosting provider or deployment configuration exists.

No Dockerfile, process manager, worker count, CI pipeline, reverse proxy, or Kubernetes configuration exists.

### Recommended infrastructure

- FastAPI API deployment.
- LiveKit Cloud or dedicated LiveKit servers.
- Dedicated voice-agent workers.
- Redis.
- PostgreSQL or another managed relational database.
- Secret manager.
- Centralized logging.
- Metrics and tracing.
- Optional encrypted object storage.

### FastAPI deployment

Run FastAPI as the control plane:

- Scale API instances independently.
- Run Uvicorn multiple workers safely.
- Do not retain live provider state only in process memory.
- Do not serve raw media directly through API workers.

### SQLite

SQLite is acceptable only for local/prototype use.

Production transcript and session coordination should use PostgreSQL or another managed relational database.

### Redis

Redis should store:

- Active session ownership.
- Short-lived turn state.
- Cancellation flags.
- Worker assignments.
- Rate-limit counters.

Redis should not contain raw audio or complete transcripts unless explicitly designed and retention-controlled.

### GPU

No GPU requirement is confirmed.

GPU infrastructure would be needed only for self-hosted ASR, VAD, or TTS models.

No evidence indicates that the current environment supports GPU inference or persistent voice workers.

---

## 14. Required Dependencies

### Confirmed dependencies

From [backend/requirements.txt](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/requirements.txt>):

- FastAPI
- Uvicorn
- Google Gen AI SDK
- python-dotenv

From [ai_services/requirements.txt](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/requirements.txt>):

- Google Gen AI SDK
- python-dotenv

### Likely production dependencies

These require separate provider and package verification:

- LiveKit server SDK.
- LiveKit Agents SDK.
- Redis async client.
- PostgreSQL async driver or ORM.
- Authentication library.
- Audio resampling library.
- ASR provider SDK.
- TTS provider SDK.
- Metrics/tracing SDK.
- Structured logging package.

No package installation or version selection was performed during this audit.

---

## 15. Potential Architectural Conflicts

### Direct WebSocket versus LiveKit

The current route bypasses LiveKit.

Migrating to LiveKit changes:

- Media protocol.
- Frontend integration.
- Connection lifecycle.
- Authentication.
- Session creation.
- Audio handling.

Keep the WebSocket route temporarily for text/fallback clients.

### Gemini Live versus split pipeline

Gemini Live combines ASR, LLM, and TTS.

A split pipeline improves provider control but adds queues, timing synchronization, provider failures, credentials, and infrastructure.

Use a split pipeline once Nigerian ASR/TTS quality becomes mandatory.

### SQLite versus distributed sessions

SQLite transcript storage is simple, but session state is process-local.

A second Uvicorn worker will not see a session created by another worker.

### Nigerian language support

The repository has no verified Nigerian ASR/TTS implementation.

Do not assume any provider supports Yoruba, Hausa, Igbo, or Nigerian English at the required quality.

---

## 16. Recommended Implementation Roadmap

### Phase 1: Secure the prototype

Likely existing-file changes:

- [backend/app/main.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/app/main.py>)
- [backend/app/api/voice.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/app/api/voice.py>)
- [ai_services/core/config.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/core/config.py>)
- [ai_services/voice/voice_session_service.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/voice/voice_session_service.py>)
- [backend/app/database.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/app/database.py>)

Tasks:

- Add authenticated identity.
- Remove trust in query-string `user_id`.
- Add session authorization.
- Add rate limiting.
- Add idle timeout.
- Add provider timeout.
- Add metrics and tracing.
- Add session cleanup independent of incoming traffic.

### Phase 2: Add LiveKit prototype

Existing files that require modification:

- [backend/app/main.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/app/main.py>)
- [backend/app/api/voice.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/app/api/voice.py>)
- [ai_services/core/config.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/core/config.py>)
- [backend/requirements.txt](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/requirements.txt>)
- [ai_services/requirements.txt](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/requirements.txt>)

New files not present in the repository:

- `backend/app/api/livekit.py`
  - LiveKit room creation.
  - Token generation.
  - Session authorization.

- `ai_services/voice/livekit_voice_worker.py`
  - LiveKit room participation.
  - Audio-track subscription/publication.

- `ai_services/voice/audio_pipeline.py`
  - Frame conversion.
  - Queue and backpressure management.

- `ai_services/voice/vad_service.py`
  - VAD abstraction.
  - Speech boundary detection.

- `ai_services/voice/asr_service.py`
  - Streaming ASR provider abstraction.
  - Partial/final transcript handling.

- `ai_services/voice/tts_service.py`
  - Streaming TTS provider abstraction.
  - Audio frame production.

- `ai_services/voice/llm_service.py`
  - Gemini text generation.
  - Prompt and history assembly.

- `ai_services/voice/conversation_service.py`
  - History assembly.
  - Transcript persistence.
  - Turn state.

- `ai_services/voice/session_store.py`
  - Redis-backed distributed session state.

### Phase 3: Provider evaluation

Benchmark:

- English.
- Yoruba.
- Hausa.
- Igbo.
- Code switching.
- Nigerian accents.
- Noisy environments.
- Low-bandwidth networks.
- Interruption behavior.
- Regional latency.

### Phase 4: Production persistence

Replace ad hoc transcripts with modeled records:

- User.
- Conversation.
- Turn.
- Transcript segment.
- Voice-session audit record.
- Provider usage record.
- Consent and retention record.

Use PostgreSQL or another managed relational database.

### Phase 5: Production hardening

Add:

- Load testing.
- Session leak testing.
- Multi-worker testing.
- Cancellation testing.
- Provider failover tests.
- Transcript isolation tests.
- Prompt-safety tests.
- Audio codec/resampling tests.
- Monitoring dashboards.
- Runbooks.

---

## 17. File-Level Implementation Planning

| Existing file | Responsibility | Recommended change |
|---|---|---|
| [backend/app/main.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/app/main.py>) | FastAPI initialization and lifespan | Add authentication, LiveKit routes, Redis startup/shutdown, metrics, and dependency health checks. |
| [backend/app/api/voice.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/app/api/voice.py>) | Current WebSocket voice route | Replace query-string identity, add authentication, session validation, idle timeout, and metrics. |
| [backend/app/database.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/app/database.py>) | SQLite initialization and writes | Add migrations or replace with PostgreSQL and add conversation/turn models. |
| [ai_services/core/config.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/core/config.py>) | Environment settings | Add LiveKit, Redis, ASR/TTS, database, timeout, and language settings. |
| [ai_services/voice/gemini_service.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/voice/gemini_service.py>) | Gemini Live provider | Keep for the prototype or extract text-generation behavior for a split pipeline. |
| [ai_services/voice/voice_session_service.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/voice/voice_session_service.py>) | In-memory session manager | Replace process-local state with distributed session state or use an adapter over Redis. |
| [backend/requirements.txt](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/requirements.txt>) | Backend dependencies | Add LiveKit, Redis, database/auth/metrics dependencies after approval. |
| [ai_services/requirements.txt](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/requirements.txt>) | AI dependencies | Add provider SDK and audio dependencies after provider decisions are verified. |

---

## 18. Architectural Decision Recommendations

| Decision | Recommendation | Evidence level |
|---|---|---|
| Real-time transport | LiveKit/WebRTC | Recommended; LiveKit is not implemented |
| Interim prototype transport | Existing FastAPI WebSocket | Confirmed implementation |
| ASR | Gemini Live evaluation, then Nigerian-provider benchmark | Gemini confirmed; provider support unknown |
| VAD | Gemini VAD initially; Silero for split pipeline | Gemini VAD confirmed; Silero proposed |
| LLM | Gemini Flash | Provider selected; exact availability requires verification |
| TTS | No decision until language benchmark | Provider support unknown |
| Async architecture | Separate voice worker from FastAPI API | Recommended |
| Session management | Redis plus LiveKit room state | Redis absent; required for scaling |
| Database | PostgreSQL or managed relational database | SQLite confirmed only |
| Deployment | Managed or dedicated LiveKit with separate API and voice workers | Recommended; no deployment confirmed |

### Confirmed facts

- FastAPI and Uvicorn are configured.
- Gemini Live is implemented.
- SQLite transcript persistence is implemented.
- Direct WebSockets are implemented.
- Session state is in memory.
- Authentication is absent.
- LiveKit, Redis, Silero, Nigerian ASR/TTS, background workers, and deployment configuration are absent.

### Assumptions

- The frontend is not contained in this repository.
- Gemini preview availability and Nigerian-language quality require verification.
- The current implementation is prototype-level rather than production-grade.

### Recommendations requiring verification

- NCAIR/N-ATLaS or NaijaVox ASR streaming support.
- Orinode TTS streaming support.
- Yoruba, Hausa, Igbo, and code-switching quality.
- Provider commercial terms and pricing.
- Provider regional latency and data handling.
- LiveKit deployment model.
- GPU infrastructure requirements.
