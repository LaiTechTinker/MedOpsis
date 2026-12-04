from __future__ import annotations

from threading import RLock

from ai_services.voice.interfaces import ChatMessage


class ConversationContextStore:
    """Process-local bounded conversation history keyed by voice session."""

    def __init__(self, max_messages_per_session: int = 20) -> None:
        if max_messages_per_session < 2:
            raise ValueError("max_messages_per_session must be at least 2")
        self.max_messages_per_session = max_messages_per_session
        self._histories: dict[str, list[ChatMessage]] = {}
        self._lock = RLock()

    def get(self, session_id: str) -> tuple[ChatMessage, ...]:
        with self._lock:
            return tuple(self._histories.get(session_id, ()))

    def add(self, session_id: str, message: ChatMessage) -> None:
        if not session_id.strip():
            raise ValueError("session_id must be non-empty")
        if message.role not in {"user", "assistant"}:
            raise ValueError("message role must be 'user' or 'assistant'")
        if not message.content.strip():
            raise ValueError("message content must be non-empty")

        with self._lock:
            history = self._histories.setdefault(session_id, [])
            history.append(
                ChatMessage(
                    role=message.role,
                    content=message.content.strip(),
                )
            )
            if len(history) > self.max_messages_per_session:
                del history[: len(history) - self.max_messages_per_session]

    def clear(self, session_id: str) -> None:
        with self._lock:
            self._histories.pop(session_id, None)

    def clear_all(self) -> None:
        with self._lock:
            self._histories.clear()
