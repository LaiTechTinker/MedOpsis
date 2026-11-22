# Phase 7: Testing, Performance, and Reliability Report

## 1. Problems discovered

- Pipeline ASR providers could hold mutable provider session state in a
  process-wide pipeline instance.
- Unsupported pipeline language validation could leave a session registered.
- Concurrent calls to the same session were not serialized.
- Pipeline context and turn state were not scoped clearly enough for concurrent
  sessions.
- TTS retries were not bounded or jittered.
- The repository had no frontend source or frontend test command.
- Real provider accuracy and latency had not been measured.

## 2. Bugs fixed

- Pipeline ASR, LLM, and TTS providers are now created per session in
  `get_voice_pipeline`.
- Same-session pipeline calls are serialized with an `asyncio.Lock`.
- Unsupported pipeline languages close and release the session.
- Pipeline initialization failures release the session and close with code
  `1011`.
- TTS provider retries are bounded and use exponential delay with jitter.
- LLM retries use exponential delay with jitter.
- Pipeline cleanup removes per-session providers and context.

## 3. Files created or modified

Created or strengthened:

- [test_voice_pipeline_phase5.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/tests/test_voice_pipeline_phase5.py>)
- [pipeline.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/voice/pipeline.py>)
- [gemini_tts.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/voice/providers/gemini_tts.py>)
- [PHASE7_RELIABILITY_REPORT.md](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/docs/PHASE7_RELIABILITY_REPORT.md>)

Modified:

- [config.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/core/config.py>)
- [.env.example](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/.env.example>)
- [voice.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/app/api/voice.py>)
- [gemini_flash_llm.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/voice/providers/gemini_flash_llm.py>)

## 4. Test commands

All backend tests:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Voice-specific tests:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*voice*.py" -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*pipeline*.py" -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_gemini*.py" -v
```

There is no frontend source or frontend test runner in this repository.
Real-provider tests are not included in the normal suite.

## 5. Test results

The complete suite was run with:

```text
Ran 71 tests
OK
```

Coverage includes:

- Phase 1–6 unit and WebSocket behavior.
- English, Yoruba, Hausa, and Igbo mocked language propagation.
- ASR, LLM, and TTS failures.
- Empty, invalid, and oversized audio handling.
- Session isolation.
- Same-session turn serialization.
- Two concurrent sessions.
- Timeout and cancellation.
- Gemini Live fallback behavior.
- Pipeline cleanup.

Mocked tests do not establish language accuracy or real provider quality.

## 6. Audio compatibility

Verified implementation formats:

- Pipeline input: mono signed 16-bit little-endian PCM at 16 kHz.
- Pipeline output: mono signed 16-bit little-endian PCM at 24 kHz.
- Gemini Live input: mono signed 16-bit little-endian PCM at 16 kHz.
- Gemini Live output: 24 kHz PCM16.
- Base64 JSON audio is decoded and validated.
- Odd-sized PCM16 frames are rejected.
- Empty and oversized audio are rejected.

No frontend source exists, so frontend decode/playback compatibility could not
be verified with an actual browser build.

## 7. Measured mocked performance

| Metric | Measurement | Source |
|---|---:|---|
| ASR latency | 12.37 ms | Mocked local pipeline with 1 ms provider sleep |
| LLM latency | 16.10 ms | Mocked local pipeline with 1 ms provider sleep |
| TTS latency | 15.77 ms | Mocked local pipeline with 1 ms provider sleep |
| Total pipeline latency | 44.36 ms | Mocked local pipeline |
| Concurrent sessions tested | 2 | Mocked local concurrency test |
| Mock context memory | 126,310 bytes current / 126,434 bytes peak | Local Python tracemalloc, 100 sessions x 20 short messages |

These are mocked benchmark measurements, not production provider measurements.
No real Gemini API key or real ASR/LLM/TTS latency test was performed.

## 8. Reliability improvements

- Provider ASR state is no longer shared across pipeline sessions.
- Provider turn calls are serialized for one session.
- Pipeline context is bounded and isolated.
- Failed stages do not update conversation history.
- Bounded retries and exponential jitter were added to Gemini LLM and TTS.
- Partial TTS output is not re-requested after synthesis has begun.
- Session cleanup removes provider pipelines and context.
- Pipeline WebSocket mode rejects unsupported languages and invalid audio.
- Gemini Live remains the default fallback mode.

## 9. Remaining limitations

- Real provider latency and Yoruba/Hausa/Igbo accuracy are unmeasured.
- Pipeline WebSocket mode sends complete utterances only.
- Conversation context is process-local.
- No Redis or distributed session coordination exists.
- SQLite is not suitable for distributed transcript/session coordination.
- No authentication or authorization is implemented.
- `user_id` is still accepted from the query string.
- Frontend source is absent.
- No real API-key integration test is included.
- TTS text is collected completely before synthesis begins.

## 10. Security status

No API-key pattern or secret was found in repository source or the example file.

The WebSocket is not production-authenticated. Remaining security work includes:

- JWT or equivalent authentication.
- Server-side user/session authorization.
- Origin and token validation.
- Rate limiting.
- Distributed session ownership.
- Transcript retention controls.
- Provider credential secret management.

## 11. Phase 8 readiness

The implementation is ready for controlled internal Phase 8 work such as
production authentication, deployment hardening, or LiveKit integration.
It is not production-ready for public deployment until authentication,
distributed state, real-provider benchmarks, and frontend playback verification
are completed.
