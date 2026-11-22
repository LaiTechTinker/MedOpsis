from __future__ import annotations


def validate_pcm16(
    audio: bytes,
    *,
    sample_rate: int,
    channels: int = 1,
) -> None:
    if not isinstance(audio, bytes):
        raise TypeError("PCM16 audio must be bytes.")
    if not audio:
        raise ValueError("PCM16 audio must not be empty.")
    if len(audio) % 2 != 0:
        raise ValueError("PCM16 audio must contain complete 16-bit samples.")
    if sample_rate <= 0:
        raise ValueError("sample_rate must be positive.")
    if channels != 1:
        raise ValueError("Only mono PCM16 audio is supported.")
