import os
from pathlib import Path
from urllib.parse import urlsplit
from dotenv import load_dotenv
from dataclasses import dataclass

ai_service_root= Path(__file__).resolve().parents[2]
load_dotenv(ai_service_root / ".env")



def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_origins(value: str) -> tuple[str, ...]:
    return tuple(origin.strip().rstrip("/") for origin in value.split(",") if origin.strip())


@dataclass(frozen=True)
class Settings:
    APP_ENV: str = os.getenv("APP_ENV", "development")
    APP_NAME: str = os.getenv("APP_NAME", "avrum")
    DEBUG: bool = _as_bool(os.getenv("DEBUG"), default=False)
    APP_PORT: int = int(os.getenv("APP_PORT", 8000))
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
    OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "")
    GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "")
    LANGCHAIN_API_KEY: str = os.getenv("LANGCHAIN_API_KEY", "")
    JWT_ACCESS_TOKEN_TTL_MINUTES: int = int(os.getenv("JWT_ACCESS_TOKEN_TTL_MINUTES", 60))#How long a user's access token remains valid.
    JWT_SECRET_KEY: str = os.getenv("JWT_SECRET_KEY", "")#The secret key used to sign the token.
    JWT_ALGORITHM: str = os.getenv("JWT_ALGORITHM", "HS256")#The algorithm used to sign the token. Common algorithms include HS256, RS256, and ES256.
    JWT_ISSUER: str = os.getenv("JWT_ISSUER", "")#Identifies who created the token.
    JWT_AUDIENCE: str = os.getenv("JWT_AUDIENCE", "")#Identifies which application or service the token is intended for.i.e the frontend application or the AI service
    WEBSOCKET_TICKET_TTL_SECONDS: int = int(
        os.getenv("WEBSOCKET_TICKET_TTL_SECONDS", 30)
    )#How long a WebSocket authentication ticket remains valid.
    WEBSOCKET_REQUIRE_ORIGIN: bool = _as_bool(
        os.getenv("WEBSOCKET_REQUIRE_ORIGIN"),
        default=False,
    )#	Determines whether the backend must verify the connection's origin.
    WEBSOCKET_CONNECTION_RATE_LIMIT: int = int(
        os.getenv("WEBSOCKET_CONNECTION_RATE_LIMIT", 10)
    )#Maximum number of connection attempts allowed within a time window.
    WEBSOCKET_CONNECTION_RATE_WINDOW_SECONDS: int = int(
        os.getenv("WEBSOCKET_CONNECTION_RATE_WINDOW_SECONDS", 60)
    )#The time window (in seconds) for connection rate limiting.
    GEMINI_MODEL_NAME: str = os.getenv("GEMINI_MODEL_NAME", "gemini-3.5-flash")
    GEMINI_LIVE_MODEL: str = os.getenv(
        "GEMINI_LIVE_MODEL",
        "gemini-2.5-flash-native-audio-preview-09-2025",
    )
    GEMINI_LLM_MODEL: str = os.getenv("GEMINI_LLM_MODEL", "gemini-3.8-flash")
    GEMINI_LLM_REQUEST_TIMEOUT_SECONDS: float = float(
        os.getenv("GEMINI_LLM_REQUEST_TIMEOUT_SECONDS", 30)
    )
    GEMINI_LLM_MAX_OUTPUT_TOKENS: int = int(
        os.getenv("GEMINI_LLM_MAX_OUTPUT_TOKENS", 512)
    )
    GEMINI_LLM_HISTORY_LIMIT: int = int(
        os.getenv("GEMINI_LLM_HISTORY_LIMIT", 20)
    )
    GEMINI_LLM_MAX_RETRIES: int = int(
        os.getenv("GEMINI_LLM_MAX_RETRIES", 2)
    ) 
    GEMINI_LLM_SYSTEM_INSTRUCTION: str = os.getenv(
        "GEMINI_LLM_SYSTEM_INSTRUCTION",
        "You are Avram, a multilingual assistant. Be concise, natural, and "
        "accurate. Answer the user's actual question, preserve its meaning, "
        "and respond in the user's selected language. If it is an agricultural "
        "question, provide practical general guidance and recommend a qualified "
        "local expert when specialist advice is needed.",
    )
    TTS_PROVIDER: str = os.getenv("TTS_PROVIDER", "gemini")
    GEMINI_TTS_MODEL: str = os.getenv(
        "GEMINI_TTS_MODEL",
        "gemini-3.8-flash-tts",
    )
    GEMINI_TTS_VOICE: str = os.getenv("GEMINI_TTS_VOICE", "Kore")
    GEMINI_TTS_REQUEST_TIMEOUT_SECONDS: float = float(
        os.getenv("GEMINI_TTS_REQUEST_TIMEOUT_SECONDS", 30)
    )
    GEMINI_TTS_MAX_TEXT_CHARS: int = int(
        os.getenv("GEMINI_TTS_MAX_TEXT_CHARS", 12000)
    )
    GEMINI_TTS_MAX_RETRIES: int = int(
        os.getenv("GEMINI_TTS_MAX_RETRIES", 2)
    )
    VOICE_PIPELINE_TIMEOUT_SECONDS: float = float(
        os.getenv("VOICE_PIPELINE_TIMEOUT_SECONDS", 90)
    )
    VOICE_MODE: str = os.getenv("VOICE_MODE", "gemini_live").strip().lower()
    VOICE_PIPELINE_MAX_AUDIO_BYTES: int = int(
        os.getenv("VOICE_PIPELINE_MAX_AUDIO_BYTES", 10485760)
    )#controls  the maximum audio file size allowed (10,485,760 bytes = 10 MB).
    GROQ_MODEL_NAME: str = os.getenv("GROQ_MODEL_NAME", "qwen/qwen3.8-27b")
    OPENAI_MODEL_NAME: str = os.getenv("OPENAI_MODEL_NAME", "gpt-4.1-mini")
    VOICE_SYSTEM_INSTRUCTION: str = os.getenv(
        "VOICE_SYSTEM_INSTRUCTION",
        "You are a concise, friendly voice assistant. "
        "Answer clearly, ask clarifying questions when needed, and avoid inventing facts. "
        "Do not present uncertain information as fact.",
    )
    VOICE_INPUT_SAMPLE_RATE: int = int(os.getenv("VOICE_INPUT_SAMPLE_RATE", 16000))#the expected sample rate for icoming audio for user
    VOICE_OUTPUT_SAMPLE_RATE: int = int(os.getenv("VOICE_OUTPUT_SAMPLE_RATE", 24000))#the sample rate for outgoing audio to the user
    VOICE_WEBSOCKET_CLEANUP_TIMEOUT_SECONDS: float = float(
        os.getenv("VOICE_WEBSOCKET_CLEANUP_TIMEOUT_SECONDS", 5)
    )
    #ASR stands for Automatic Speech Recognition, which is the technology that converts spoken language into text. The following settings are related to the ASR functionality of the application.
    ASR_PROVIDER: str = os.getenv("ASR_PROVIDER", "gemini_live")#The ASR provider is set to "gemini_live", indicating that the application uses the Gemini Live service for speech recognition.
    ASR_MODEL: str = os.getenv("ASR_MODEL", "gemini-3.5-transcribe-live")#the model used for ASR is set to "gemini-3.5-transcribe-live", which is likely a specific model provided by the Gemini Live service for transcribing live audio.
    ASR_DEFAULT_LANGUAGE: str = os.getenv("ASR_DEFAULT_LANGUAGE", "").strip().lower()#the default language for ASR is set to an empty string, which may imply that the application can handle multiple languages or that the language will be determined dynamically based on the input audio.
    ASR_REQUEST_TIMEOUT_SECONDS: float = float(
        os.getenv("ASR_REQUEST_TIMEOUT_SECONDS", 30)
    )
    ASR_MAX_AUDIO_BYTES: int = int(os.getenv("ASR_MAX_AUDIO_BYTES", 10485760))#Maximum audio size accepted by the ASR component (10,485,760 bytes = 10 MB).
 
    DATABASE_URI: str = os.getenv("DATABASE_URI", "sqlite:///./medopsis.db")
    CORS_ALLOWED_ORIGINS: tuple[str, ...] = _parse_origins(
        os.getenv(
            "CORS_ALLOWED_ORIGINS",
            ""
            if APP_ENV.strip().lower() in {"prod", "production"}
            else (
                "http://localhost:5173,http://127.0.0.1:5173,"
                "http://localhost:4173"
            ),
        )
    )
    DATABASE_NAME: str = os.getenv("DATABASE_NAME", "MedOPsis")
    VOICE_SESSION_MAX_DURATION_SECONDS: int = int(os.getenv("VOICE_SESSION_MAX_DURATION_SECONDS", 1800))#Maximum duration of one voice session.
    VOICE_MAX_CONCURRENT_SESSIONS_PER_USER: int = int(os.getenv("VOICE_MAX_CONCURRENT_SESSIONS_PER_USER", 1))#Maximum simultaneous voice sessions allowed per user.
    VOICE_MAX_CONCURRENT_SESSIONS: int = int(os.getenv("VOICE_MAX_CONCURRENT_SESSIONS", 100))#Maximum simultaneous voice sessions allowed across the application.
  
    def __post_init__(self) -> None:
        if self.VOICE_SESSION_MAX_DURATION_SECONDS <= 0:
            raise RuntimeError("VOICE_SESSION_MAX_DURATION_SECONDS must be positive")
        if self.VOICE_MAX_CONCURRENT_SESSIONS_PER_USER != 1:
            raise RuntimeError(
                "VOICE_MAX_CONCURRENT_SESSIONS_PER_USER must be 1"
            )
        if self.VOICE_MAX_CONCURRENT_SESSIONS <= 0:
            raise RuntimeError("VOICE_MAX_CONCURRENT_SESSIONS must be positive")
        if self.VOICE_INPUT_SAMPLE_RATE <= 0:
            raise RuntimeError("VOICE_INPUT_SAMPLE_RATE must be positive")
        if self.VOICE_OUTPUT_SAMPLE_RATE <= 0:
            raise RuntimeError("VOICE_OUTPUT_SAMPLE_RATE must be positive")
        if self.VOICE_WEBSOCKET_CLEANUP_TIMEOUT_SECONDS <= 0:
            raise RuntimeError(
                "VOICE_WEBSOCKET_CLEANUP_TIMEOUT_SECONDS must be positive"
            )
        if self.ASR_PROVIDER != "gemini_live":
            raise RuntimeError("ASR_PROVIDER must be 'gemini_live'")
        if not self.ASR_MODEL.strip():
            raise RuntimeError("ASR_MODEL must be set")
        if self.ASR_DEFAULT_LANGUAGE not in {"", "en", "yo", "ha", "ig"}:
            raise RuntimeError(
                "ASR_DEFAULT_LANGUAGE must be one of: en, yo, ha, ig, or empty"
            )
        if self.ASR_REQUEST_TIMEOUT_SECONDS <= 0:
            raise RuntimeError("ASR_REQUEST_TIMEOUT_SECONDS must be positive")
        if self.ASR_MAX_AUDIO_BYTES <= 0:
            raise RuntimeError("ASR_MAX_AUDIO_BYTES must be positive")
        if not self.GEMINI_LLM_MODEL.strip():
            raise RuntimeError("GEMINI_LLM_MODEL must be set")
        if self.GEMINI_LLM_REQUEST_TIMEOUT_SECONDS <= 0:
            raise RuntimeError("GEMINI_LLM_REQUEST_TIMEOUT_SECONDS must be positive")
        if self.GEMINI_LLM_MAX_OUTPUT_TOKENS <= 0:
            raise RuntimeError("GEMINI_LLM_MAX_OUTPUT_TOKENS must be positive")
        if self.GEMINI_LLM_HISTORY_LIMIT < 2:
            raise RuntimeError("GEMINI_LLM_HISTORY_LIMIT must be at least 2")
        if self.GEMINI_LLM_MAX_RETRIES < 0:
            raise RuntimeError("GEMINI_LLM_MAX_RETRIES must not be negative")
        if self.TTS_PROVIDER != "gemini":
            raise RuntimeError("TTS_PROVIDER must be 'gemini'")
        if not self.GEMINI_TTS_MODEL.strip():
            raise RuntimeError("GEMINI_TTS_MODEL must be set")
        if not self.GEMINI_TTS_VOICE.strip():
            raise RuntimeError("GEMINI_TTS_VOICE must be set")
        if self.GEMINI_TTS_REQUEST_TIMEOUT_SECONDS <= 0:
            raise RuntimeError(
                "GEMINI_TTS_REQUEST_TIMEOUT_SECONDS must be positive"
            )
        if self.GEMINI_TTS_MAX_TEXT_CHARS <= 0:
            raise RuntimeError("GEMINI_TTS_MAX_TEXT_CHARS must be positive")
        if self.GEMINI_TTS_MAX_RETRIES < 0:
            raise RuntimeError("GEMINI_TTS_MAX_RETRIES must not be negative")
        if self.VOICE_PIPELINE_TIMEOUT_SECONDS <= 0:
            raise RuntimeError("VOICE_PIPELINE_TIMEOUT_SECONDS must be positive")
        if self.VOICE_MODE not in {"gemini_live", "pipeline"}:
            raise RuntimeError("VOICE_MODE must be 'gemini_live' or 'pipeline'")
        if self.VOICE_PIPELINE_MAX_AUDIO_BYTES <= 0:
            raise RuntimeError("VOICE_PIPELINE_MAX_AUDIO_BYTES must be positive")
        if self.WEBSOCKET_TICKET_TTL_SECONDS <= 0:
            raise RuntimeError("WEBSOCKET_TICKET_TTL_SECONDS must be positive")
        if self.WEBSOCKET_CONNECTION_RATE_LIMIT <= 0:
            raise RuntimeError("WEBSOCKET_CONNECTION_RATE_LIMIT must be positive")
        if self.WEBSOCKET_CONNECTION_RATE_WINDOW_SECONDS <= 0:
            raise RuntimeError("WEBSOCKET_CONNECTION_RATE_WINDOW_SECONDS must be positive")

        if self.APP_ENV.strip().lower() not in {"prod", "production"}:
            return

        errors: list[str] = []

        if not self.JWT_SECRET_KEY.strip():
            errors.append("JWT_SECRET_KEY must be set")
        if self.JWT_ALGORITHM != "HS256":
            errors.append("JWT_ALGORITHM must be HS256")
        if not self.JWT_ISSUER.strip():
            errors.append("JWT_ISSUER must be set")
        if not self.JWT_AUDIENCE.strip():
            errors.append("JWT_AUDIENCE must be set")
        if not self.WEBSOCKET_REQUIRE_ORIGIN:
            errors.append("WEBSOCKET_REQUIRE_ORIGIN must be true")
        if not self.DATABASE_URI.strip():
            errors.append("DATABASE_URI must be set")
        if not self.CORS_ALLOWED_ORIGINS:
            errors.append("CORS_ALLOWED_ORIGINS must list trusted frontend origins")
        elif any(
            origin == "*"
            or (parsed := urlsplit(origin)).scheme != "https"
            or not parsed.netloc
            or parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.username
            or parsed.password
            for origin in self.CORS_ALLOWED_ORIGINS
        ):
            errors.append(
                "CORS_ALLOWED_ORIGINS must contain only explicit HTTPS origins"
            )
        if not any(
            key.strip()
            for key in (
                self.GEMINI_API_KEY,
                self.OPENAI_API_KEY,
                self.GROQ_API_KEY,
            )
        ):
            errors.append(
                "At least one of GEMINI_API_KEY, OPENAI_API_KEY, or GROQ_API_KEY must be set"
            )

        if errors:
            raise RuntimeError(
                "Invalid production configuration: " + "; ".join(errors)
            )

    def require_google_api_key(self) -> str:
        api_key = self.GEMINI_API_KEY.strip()
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is required for Google AI operations.")
        return api_key

settings = Settings()