# Phase 4: Multilingual TTS Implementation Report

## 1. TTS provider selected

Gemini 3.8 Flash TTS was selected:

- It is documented for text-to-speech generation.
- It supports genuine streaming with `stream: true`.
- Streaming output is documented as headerless mono signed 16-bit little-endian
  PCM at 24 kHz.
- It uses the same Gemini API-key authentication as the rest of the project.
- The SDK is already part of the backend dependency set.
- It does not require a separate provider SDK or credentials system.

The adapter is provider-specific and replaceable through `TTSProvider`.

## 2. Official documentation used

- [Gemini speech generation](https://ai.google.dev/gemini-api/docs/speech-generation)
- [Gemini TTS streaming](https://ai.google.dev/gemini-api/docs/speech-generation#streaming)
- [Gemini TTS audio formats](https://ai.google.dev/gemini-api/docs/speech-generation#audio-output-formats)
- [Gemini TTS pricing](https://cloud.google.com/text-to-speech/pricing)
- [Gemini API models](https://ai.google.dev/gemini-api/docs/models)

Google Cloud Text-to-Speech bidirectional streaming and pricing documentation
was also reviewed. Google Cloud Chirp 3 streaming is genuine, but Gemini 3.8
Flash TTS was selected because the repository already uses Gemini credentials
and the SDK provides streaming PCM output directly aligned with the existing
24 kHz architecture.

## 3. Language support

Application language codes:

| Code | Language |
|---|---|
| `en` | English |
| `yo` | Yoruba |
| `ha` | Hausa |
| `ig` | Igbo |

The adapter accepts all four codes and sends text as a Gemini TTS transcript
without translation or provider-specific voice substitution.

The official material verifies the Gemini TTS API and streaming behavior but
does not provide repository-verifiable, measured Yoruba, Hausa, Igbo, or
Nigerian English voice-quality coverage. Those language qualities remain
unverified and should not be claimed as production-validated.

The service does not use a fallback provider when a language is unsupported or
poorly pronounced.

## 4. Voice and model identifiers

- Model: `gemini-3.8-flash-tts`
- Default voice: `Kore`
- Provider: `gemini`

The voice and model are configurable. Voice names and provider support should
be rechecked if the Gemini TTS model is upgraded.

## 5. Streaming and audio formats

Streaming is genuinely provider-backed:

- Input text is aggregated from the existing `TTSProvider` text iterator.
- Gemini is called with `stream=True`.
- Provider audio delta events are decoded as base64.
- Provider chunks are returned in order.
- Output is headerless mono signed little-endian PCM16.
- Output sample rate is 24 kHz.
- Existing architecture already expects 24 kHz PCM16 output.

Text streaming is not yet available to the provider before synthesis starts;
the adapter waits for the text iterator to finish and sends complete text.
Provider audio streaming is genuine and not simulated by splitting a complete
WAV or MP3 response.

Unary WAV generation was not implemented.

## 6. Audio validation

The adapter validates:

- Empty audio.
- Complete 16-bit PCM samples.
- Mono channel count.
- Positive sample rate.
- Non-empty text.
- Maximum text character count.
- Invalid base64 provider payloads.

No conversion utility is needed for the streaming Gemini format because it
already matches the existing 24 kHz mono PCM16 architecture.

## 7. Files created and modified

Created:

- [gemini_tts.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/voice/providers/gemini_tts.py>)
- [audio_pcm.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/voice/audio_pcm.py>)
- [test_gemini_tts_phase4.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/tests/test_gemini_tts_phase4.py>)

Modified:

- [exceptions.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/voice/exceptions.py>)
- [interfaces.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/voice/interfaces.py>)
- [providers/__init__.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/voice/providers/__init__.py>)
- [config.py](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/core/config.py>)
- [.env.example](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/.env.example>)
- [backend/requirements.txt](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/backend/requirements.txt>)
- [ai_services/requirements.txt](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/ai_services/requirements.txt>)
- [voice_feature.md](</C:/Users/USER/Desktop/Allproject/AI-engineering/MedOpsis/docs/voice_feature.md>)

The Google Gemini SDK was upgraded from `>=1.0,<2` to `>=2.25,<3` to support
the verified Gemini TTS Interactions streaming API.

## 8. Configuration

Required:

- `GEMINI_API_KEY`

TTS settings:

- `TTS_PROVIDER=gemini`
- `GEMINI_TTS_MODEL=gemini-3.8-flash-tts`
- `GEMINI_TTS_VOICE=Kore`
- `GEMINI_TTS_REQUEST_TIMEOUT_SECONDS=30`
- `GEMINI_TTS_MAX_TEXT_CHARS=12000`

No secrets are committed.

## 9. Error handling

Dedicated errors cover:

- Missing credentials.
- Unsupported languages.
- Empty text.
- Text exceeding the configured maximum.
- Provider failures.
- Rate limiting.
- Timeouts.
- Cancellation.
- Invalid base64 audio.
- Empty or odd-sized PCM16 audio.

Raw provider error details are wrapped instead of exposed as provider strings.

## 10. Tests

Command:

```text
python -m unittest discover -s tests -v
```

Actual result:

- 52 tests passed.
- Successful text-to-audio generation passed.
- English, Yoruba, Hausa, and Igbo selection passed.
- Unsupported language passed.
- Empty text passed.
- Missing credentials passed.
- Provider failures passed.
- Rate limiting passed.
- Timeout passed.
- Empty and invalid audio passed.
- Base64 validation passed.
- Ordered streaming chunk behavior passed.
- Existing ASR, LLM, session, and WebSocket tests remained passing.

Mocked tests do not prove naturalness or Nigerian-language accuracy.

## 11. Known limitations and costs

- Yoruba, Hausa, Igbo, and Nigerian English quality has not been benchmarked.
- No fallback TTS provider is implemented.
- Text is not streamed into Gemini as it arrives from the LLM; provider audio
  streaming is genuine.
- Gemini TTS is preview and pricing, availability, and usage limits can change.
- Official Gemini TTS preview pricing is token-based for text and audio output.
- Provider usage can incur cost and is not controlled by a local cost estimate.
- No real TTS provider call is required by normal tests.

## 12. Compatibility and Phase 5 readiness

Phase 1 `TTSProvider` compatibility remains intact.

Phase 2 ASR and Phase 3 LLM providers remain independent and passing.

The existing `/ws/voice` route is unchanged and Gemini Live is unchanged.

The project is ready for Phase 5 only when full pipeline orchestration is
explicitly requested. Phase 5 was not implemented in this phase.
