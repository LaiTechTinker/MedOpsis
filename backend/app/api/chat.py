import json
from collections.abc import Iterator
from itertools import chain
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.database.database import get_db
from app.models import User
from app.schemas.chat import ChatRequest
from app.services.conversations import (
    load_conversation_history,
    save_conversation_turn,
)
from app.services.gemini import (
    GeminiConfigurationError,
    GeminiServiceError,
    open_medical_response_stream,
)

router = APIRouter(tags=["medical chat"])

UNAVAILABLE = "The medical AI service is temporarily unavailable."


def _event(payload: dict[str, str]) -> str:
    return f"data: {json.dumps(payload)}\n\n"


@router.post("/api/chat")
def chat(
    request: ChatRequest,
    current_user: User = Depends(get_current_user),
    database: Session = Depends(get_db),
) -> StreamingResponse:
    conversation_id = request.conversation_id or uuid4()
    history = load_conversation_history(database, current_user.id, conversation_id)

    # Pull the first chunk before returning so setup failures keep a real status code.
    try:
        chunks = open_medical_response_stream(request.message, request.language, history)
        first = next(chunks)
    except StopIteration:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=UNAVAILABLE,
        ) from None
    except GeminiConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except GeminiServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=UNAVAILABLE,
        ) from exc

    user_id = current_user.id

    def events() -> Iterator[str]:
        answer: list[str] = []
        try:
            for text in chain((first,), chunks):
                answer.append(text)
                yield _event({"type": "delta", "text": text})
            save_conversation_turn(
                database=database,
                user_id=user_id,
                conversation_id=conversation_id,
                user_message=request.message,
                assistant_response="".join(answer).strip(),
                language=request.language,
            )
        except (GeminiServiceError, SQLAlchemyError):
            # The status line is already sent, so the failure has to travel as an event.
            yield _event({"type": "error", "message": UNAVAILABLE})
            return
        yield _event({"type": "complete", "conversation_id": str(conversation_id)})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
