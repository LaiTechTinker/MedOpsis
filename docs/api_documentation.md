# API documentation

The backend API is served from `http://127.0.0.1:8000`.

## Health

`GET /api/health` returns `{"status": "ok"}`.

## Authentication

- `POST /api/auth/signup` accepts `full_name`, `email`, and `password`.
- `POST /api/auth/login` accepts `email` and `password`; it returns a bearer
  access token.
- `GET /api/auth/me` requires `Authorization: Bearer <token>`.
- `POST /api/auth/logout` returns a confirmation. Tokens are stateless, so the
  frontend must remove its locally stored token.

## Medical chat

`POST /api/chat` requires a valid bearer token.

Example request:

```json
{
  "message": "What can cause a headache?",
  "language": "en"
}
```

Supported `language` values are `en` (English), `yo` (Yoruba), `ha` (Hausa),
and `ig` (Igbo). The reply is streamed as Server-Sent Events
(`text/event-stream`); each frame is a `data:` line holding one JSON object:

```
data: {"type":"delta","text":"Headaches can"}

data: {"type":"complete","conversation_id":"returned-uuid"}
```

`delta` frames carry the reply text as it is generated. A single `complete`
frame ends a successful turn and carries the `conversation_id`; it is sent only
after the turn is saved. A failure after streaming has started arrives as
`{"type":"error","message":"..."}` with no `complete` frame, and no turn is
saved. Send the `conversation_id` with later requests to continue the
conversation:

```json
{
  "message": "It started yesterday.",
  "language": "en",
  "conversation_id": "returned-uuid"
}
```

User and assistant messages are stored in SQLite and scoped to the authenticated
user. Up to the previous 20 messages are sent to Gemini as conversation context.
Invalid requests return HTTP 422, missing/invalid authentication returns HTTP
401, missing Gemini configuration returns HTTP 503, and Gemini service failures
return HTTP 502.

Chat responses are informational and do not replace assessment by a qualified
healthcare professional. In emergencies, contact local emergency services.

## Live voice

`/ws/voice` provides authenticated voice conversations. Connect using
`ws://127.0.0.1:8000/ws/voice` (use `wss://` when deployed with TLS). The client
must send its JWT as the first text message:

```json
{"type": "auth", "token": "USER_JWT"}
```

The token is validated with the same JWT service used by the HTTP endpoints,
and the user must exist in the database. Invalid, expired, missing, or malformed
authentication closes the socket with code `4401`. No speech provider is
connected until authentication succeeds.

After authentication, select a language. If this message is omitted, the
backend defaults to English for compatibility:

```json
{"type": "configure", "language": "yo"}
```

Supported values are `en` (English), `yo` (Yoruba), `ha` (Hausa), and `ig`
(Igbo). An optional `conversation_id` UUID may be supplied to continue that
user's stored conversation. The server sends a `ready` event with the selected
language and provider after setup.

### English

English uses Gemini Live directly. The default model is `gemini-3.8-live`;
set `GEMINI_LIVE_MODEL` to choose another supported model. Send microphone data
as binary raw signed 16-bit little-endian PCM frames at 16,000 Hz, mono. Audio
is forwarded with MIME type `audio/pcm;rate=16000`. Receive assistant audio as
binary raw PCM frames at 24,000 Hz, mono, without a WAV header. The client may
send `{"type":"end"}` to end the stream; `{"type":"end_turn"}` signals the end
of a turn while keeping the connection open.

### Yoruba, Hausa, and Igbo

These languages use the YarnGPT ASR → Gemini medical reasoning → YarnGPT TTS
pipeline. YarnGPT speech-to-speech is not used: Gemini generates the answer
before YarnGPT synthesizes it. Set `YARNGPT_API_KEY` and, optionally,
`YARNGPT_BASE_URL` (defaults to `https://api.yarngpt.ai`). Gemini uses the
existing `GEMINI_API_KEY` and `GEMINI_MODEL` settings.
See the current [YarnGPT API documentation](https://yarngpt.ai/api-docs) for
provider protocol and account limits.

Each `start_turn` opens a new YarnGPT ASR WebSocket. The backend closes that
provider connection after `done`; the authenticated application WebSocket stays
open for the next turn. Wait for `turn_started` before sending audio. Start a
new turn only after the previous `audio_end`.

Start a turn with:

```json
{"type": "start_turn"}
```

Send binary mono PCM signed 16-bit little-endian frames at 16,000 Hz, without
WAV headers. Frames must be even-sized and no larger than 65,536 bytes; the
backend splits them into playback-paced chunks and applies the limits reported
in YarnGPT's `started.limits`. Send `{"type":"end_turn"}` to finalize ASR. The
server forwards partial and final transcript events, then a completed
`transcript` event and the Gemini `response_text` event. TTS accepts up to
5,000 characters and is sent as binary PCM frames between JSON `audio_start`
and `audio_end` events. `audio_start.sample_rate` comes from the YarnGPT
response header and must be used for playback; no output sample rate is
assumed. After `audio_end`, another `start_turn` may be sent. Overlapping turns
are rejected.

No language-specific voice ID is configured by default. The server omits the
`voice` request field and uses YarnGPT's default voice unless a verified ID is
configured. The provider voice catalogue requires an authenticated API request;
verify the current catalogue and language metadata before setting any optional
`YARNGPT_VOICE_YO`, `YARNGPT_VOICE_HA`, or `YARNGPT_VOICE_IG` value.
The authenticated voice catalogue and ASR language endpoint were unavailable
in this environment, so provider-specific voice availability and transcription
coverage for these languages have not been verified.

Example event sequence:

```json
{"type": "transcript", "text": "Mo ti n sunkun ori", "language": "yo", "partial": true}
{"type": "transcript", "text": "Mo ti n sunkun ori", "language": "yo", "complete": true}
{"type": "response_text", "text": "Mo ye. Igba wo ni...", "language": "yo"}
```

Binary audio frames follow `audio_start`, then the server sends
`{"type":"audio_end"}`. Recoverable errors are sent as
`{"type":"error","message":"..."}`. Raw input and generated audio are not
stored in SQLite. Provider credentials and provider error details are never
sent to the client. The `audio_start.sample_rate` is supplied by the YarnGPT
response header and is intentionally not fixed in this example.

## AI avatar consultation

The avatar page is protected by the same MedOpsis login as chat and voice. The
frontend requests a LiveKit session with:

```http
POST /api/avatar/session
Authorization: Bearer <MEDOPSIS_JWT>
```

The backend creates a unique room, returns a short-lived participant token
scoped to that room, and dispatches the `medopsis-avatar` worker. The response
contains the public LiveKit server URL, room name, and participant token; it
does not contain LiveKit API credentials:

```json
{
  "server_url": "wss://your-livekit-project",
  "room_name": "medopsis-u1-<random-id>",
  "participant_token": "<short-lived-room-token>"
}
```

The browser joins that room using the official LiveKit client, publishes its
microphone and camera, and renders remote audio/video tracks. The Beyond
Presence avatar video is expected to arrive as a subscribed remote video track.
The backend accepts:

```http
DELETE /api/avatar/session/<room_name>
Authorization: Bearer <MEDOPSIS_JWT>
```

Only the authenticated room owner can close a room. Both routes require
`LIVEKIT_URL`, `LIVEKIT_API_KEY`, and `LIVEKIT_API_SECRET` in the backend's
server-side environment. The named worker must also be running against the same
LiveKit project; a room token alone does not start it. See the
[avatar worker setup](../ai_services/README.md) for startup instructions.