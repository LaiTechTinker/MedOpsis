from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

Language = Literal["en", "yo", "ha", "ig"]


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    language: Language
    conversation_id: UUID | None = None

    @field_validator("message")
    @classmethod
    def message_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Message cannot be blank")
        return normalized
