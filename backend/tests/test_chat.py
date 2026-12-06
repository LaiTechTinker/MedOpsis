import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google.genai.errors import APIError

from app.api import chat as chat_api
from app.schemas.chat import ChatRequest
from app.services import gemini

LANGUAGES = [
    ("en", "English"),
    ("yo", "Yoruba"),
    ("ha", "Hausa"),
    ("ig", "Igbo"),
]


def _client_with_user(client):
    signup = client.post(
        "/api/auth/signup",
        json={
            "full_name": "Test Patient",
            "email": "patient@example.com",
            "password": "test-password-123",
        },
    )
    assert signup.status_code == 201
    login = client.post(
        "/api/auth/login",
        json={"email": "patient@example.com", "password": "test-password-123"},
    )
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


@pytest.mark.parametrize(("language", "language_name"), LANGUAGES)
def test_gemini_request_uses_selected_language_and_context(
    monkeypatch,
    language: str,
    language_name: str,
) -> None:
    generate_content_stream = Mock(
        return_value=iter(
            [SimpleNamespace(text="A helpful "), SimpleNamespace(text="response.")]
        )
    )
    fake_client = SimpleNamespace(
        models=SimpleNamespace(generate_content_stream=generate_content_stream)
    )
    monkeypatch.setattr(gemini.genai, "Client", lambda **_: fake_client)

    answer = gemini.generate_medical_response(
        "I have a headache.",
        language,
        [
            {"role": "user", "content": "It started yesterday."},
            {"role": "assistant", "content": "Have you noticed other symptoms?"},
        ],
    )

    assert answer == "A helpful response."
    call = generate_content_stream.call_args.kwargs
    assert call["model"] == gemini.settings.gemini_model
    assert language_name in call["config"].system_instruction
    assert "Never claim to provide a confirmed diagnosis" in call["config"].system_instruction
    assert [turn.role for turn in call["contents"]] == ["user", "model", "user"]
    assert [turn.parts[0].text for turn in call["contents"]] == [
        "It started yesterday.",
        "Have you noticed other symptoms?",
        "I have a headache.",
    ]


def test_gemini_api_error_is_reported_as_service_error(monkeypatch) -> None:
    error = APIError(503, {"error": {"message": "temporarily unavailable"}})
    generate_content_stream = Mock(side_effect=error)
    fake_client = SimpleNamespace(
        models=SimpleNamespace(generate_content_stream=generate_content_stream)
    )
    monkeypatch.setattr(gemini.genai, "Client", lambda **_: fake_client)

    with pytest.raises(gemini.GeminiServiceError):
        gemini.generate_medical_response("What can cause a cough?", "en")


def test_gemini_stream_yields_chunks_and_reports_midstream_failure(monkeypatch) -> None:
    error = APIError(503, {"error": {"message": "temporarily unavailable"}})

    def chunks():
        yield SimpleNamespace(text="Half a ")
        raise error

    fake_client = SimpleNamespace(
        models=SimpleNamespace(generate_content_stream=lambda **_: chunks())
    )
    monkeypatch.setattr(gemini.genai, "Client", lambda **_: fake_client)

    stream = gemini.open_medical_response_stream("What can cause a cough?", "en")
    assert next(stream) == "Half a "
    with pytest.raises(gemini.GeminiServiceError):
        next(stream)


def test_service_rejects_unsupported_language() -> None:
    with pytest.raises(ValueError, match="Unsupported language"):
        gemini.generate_medical_response("Question", "fr")


def test_chat_requires_auth_and_valid_request(client) -> None:
    unauthorized = client.post(
        "/api/chat",
        json={"message": "What can cause a headache?", "language": "en"},
    )
    assert unauthorized.status_code == 401

    headers = _client_with_user(client)
    missing_message = client.post("/api/chat", json={"language": "en"}, headers=headers)
    assert missing_message.status_code == 422

    unsupported_language = client.post(
        "/api/chat",
        json={"message": "Question", "language": "fr"},
        headers=headers,
    )
    assert unsupported_language.status_code == 422


def _events(response) -> list[dict]:
    return [
        json.loads(line[len("data: ") :])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


def _stream(monkeypatch, handler):
    monkeypatch.setattr(chat_api, "open_medical_response_stream", handler)


def test_chat_streams_reply_and_reuses_conversation(
    client,
    monkeypatch,
) -> None:
    headers = _client_with_user(client)
    calls = []

    def open_stream(message, language, history):
        calls.append({"message": message, "language": language, "history": history})
        return iter(["First ", "answer."] if len(calls) == 1 else ["Second answer."])

    _stream(monkeypatch, open_stream)

    first = client.post(
        "/api/chat",
        json={"message": "I have a cough.", "language": "en"},
        headers=headers,
    )
    assert first.status_code == 200
    assert first.headers["content-type"].startswith("text/event-stream")
    events = _events(first)
    assert [event["type"] for event in events] == ["delta", "delta", "complete"]
    assert "".join(event["text"] for event in events[:-1]) == "First answer."
    conversation_id = events[-1]["conversation_id"]

    second = client.post(
        "/api/chat",
        json={
            "message": "It began yesterday.",
            "language": "en",
            "conversation_id": conversation_id,
        },
        headers=headers,
    )
    assert second.status_code == 200
    assert _events(second)[-1] == {"type": "complete", "conversation_id": conversation_id}
    assert calls[1]["history"] == [
        {"role": "user", "content": "I have a cough."},
        {"role": "assistant", "content": "First answer."},
    ]


def test_chat_reports_midstream_failure_without_saving(client, monkeypatch) -> None:
    headers = _client_with_user(client)
    saved = Mock()

    def open_stream(*_):
        def chunks():
            yield "Partial "
            raise gemini.GeminiServiceError("upstream failure")

        return chunks()

    _stream(monkeypatch, open_stream)
    monkeypatch.setattr(chat_api, "save_conversation_turn", saved)

    response = client.post(
        "/api/chat",
        json={"message": "I have a cough.", "language": "en"},
        headers=headers,
    )

    assert response.status_code == 200
    events = _events(response)
    assert [event["type"] for event in events] == ["delta", "error"]
    assert events[0]["text"] == "Partial "
    saved.assert_not_called()


def test_chat_reports_empty_stream_as_bad_gateway(client, monkeypatch) -> None:
    headers = _client_with_user(client)
    _stream(monkeypatch, lambda *_: iter(()))

    response = client.post(
        "/api/chat",
        json={"message": "Question", "language": "en"},
        headers=headers,
    )

    assert response.status_code == 502


@pytest.mark.parametrize(
    ("service_error", "expected_status"),
    [
        (gemini.GeminiServiceError("upstream failure"), 502),
        (gemini.GeminiConfigurationError("missing key"), 503),
    ],
)
def test_chat_returns_useful_gemini_errors(
    client,
    monkeypatch,
    service_error: Exception,
    expected_status: int,
) -> None:
    headers = _client_with_user(client)

    def open_stream(*_):
        raise service_error

    _stream(monkeypatch, open_stream)

    response = client.post(
        "/api/chat",
        json={"message": "Question", "language": "en"},
        headers=headers,
    )

    assert response.status_code == expected_status
    assert response.json()["detail"]


def test_existing_auth_and_health_endpoints_still_work(client) -> None:
    assert client.get("/api/health").json() == {"status": "ok"}
    headers = _client_with_user(client)
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["email"] == "patient@example.com"


def test_chat_schema_rejects_blank_message() -> None:
    with pytest.raises(ValueError):
        ChatRequest(message="   ", language="en")
