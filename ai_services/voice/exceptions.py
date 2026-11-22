class VoiceProviderError(RuntimeError):
    """Base exception for voice provider lifecycle and streaming failures."""


class VoiceProviderConnectionError(VoiceProviderError):
    """Raised when a voice provider cannot be connected."""


class VoiceProviderClosedError(VoiceProviderError):
    """Raised when a provider operation is attempted after closure."""


class ASRProviderError(VoiceProviderError):
    """Raised when an ASR provider fails before a usable result."""


class ASRProviderTimeoutError(ASRProviderError):
    """Raised when an ASR request exceeds its configured timeout."""


class InvalidAudioError(ValueError):
    """Raised when an audio frame cannot be passed to an ASR provider."""


class LLMProviderError(RuntimeError):
    """Base exception for text-generation provider failures."""


class LLMInputError(ValueError):
    """Raised when text sent to an LLM provider is empty or invalid."""


class LLMConfigurationError(LLMProviderError):
    """Raised when the LLM provider is missing required configuration."""


class LLMProviderTimeoutError(LLMProviderError):
    """Raised when an LLM request exceeds its configured timeout."""


class LLMProviderRateLimitError(LLMProviderError):
    """Raised when the provider rejects a request due to rate limiting."""


class TTSProviderError(RuntimeError):
    """Base exception for text-to-speech provider failures."""


class TTSInputError(ValueError):
    """Raised when text or language supplied to TTS is invalid."""


class TTSConfigurationError(TTSProviderError):
    """Raised when TTS provider configuration is missing or invalid."""


class TTSProviderTimeoutError(TTSProviderError):
    """Raised when TTS synthesis exceeds its configured timeout."""


class TTSProviderRateLimitError(TTSProviderError):
    """Raised when TTS synthesis is temporarily rate limited."""


class TTSAudioError(TTSProviderError):
    """Raised when provider output is not valid usable audio."""


class VoicePipelineError(RuntimeError):
    """Safe, structured base exception for voice pipeline failures."""


class VoicePipelineTimeoutError(VoicePipelineError):
    """Raised when the complete voice pipeline exceeds its deadline."""


class VoicePipelineCancellationError(VoicePipelineError):
    """Raised when the voice pipeline is cancelled."""


class VoicePipelineLanguageError(VoicePipelineError):
    """Raised when a pipeline language combination is unsupported."""


class VoicePipelineStageError(VoicePipelineError):
    """Raised when a provider stage fails during pipeline execution."""

    def __init__(self, stage: str, message: str) -> None:
        self.stage = stage
        super().__init__(message)
