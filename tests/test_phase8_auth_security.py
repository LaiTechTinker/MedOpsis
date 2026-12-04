from __future__ import annotations

import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import jwt
from fastapi.testclient import TestClient


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))
sys.path.insert(0, str(REPOSITORY_ROOT / "backend"))

from app.main import app
from backend.app.auth import AuthenticationError, AuthenticationState
from ai_services.voice.voice_session_service import VoiceSessionManager


class Phase8AuthSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        app.state.auth_state = AuthenticationState()
        app.state.auth_state.jwt_secret = (
            "test-secret-that-is-at-least-32-bytes"
        )

    def tearDown(self) -> None:
        if hasattr(app.state, "auth_state"):
            del app.state.auth_state
        if hasattr(app.state, "voice_session_manager"):
            del app.state.voice_session_manager
        if hasattr(app.state, "voice_pipeline"):
            del app.state.voice_pipeline
        if hasattr(app.state, "voice_pipelines"):
            del app.state.voice_pipelines

    def encode(
        self,
        *,
        subject="user-a",
        expires=None,
        jti="jti-a",
    ) -> str:
        if expires is None:
            expires = datetime.now(timezone.utc) + timedelta(minutes=5)
        payload = {
            "sub": subject,
            "exp": expires,
            "iat": datetime.now(timezone.utc),
            "jti": jti,
        }
        return jwt.encode(
            payload,
            app.state.auth_state.jwt_secret,
            algorithm="HS256",
        )

    def test_valid_access_token_and_voice_ticket(self) -> None:
        token = self.encode()
        with TestClient(app) as client:
            response = client.post(
                "/auth/voice-ticket",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Origin": "http://localhost:5173",
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn("ticket", response.json())
        self.assertGreater(response.json()["expires_in"], 0)

    def test_missing_access_token_is_rejected(self) -> None:
        with TestClient(app) as client:
            response = client.post("/auth/voice-ticket")
        self.assertEqual(response.status_code, 401)

    def test_invalid_access_token_is_rejected(self) -> None:
        with TestClient(app) as client:
            response = client.post(
                "/auth/voice-ticket",
                headers={"Authorization": "Bearer invalid-token"},
            )
        self.assertEqual(response.status_code, 401)

    def test_expired_access_token_is_rejected(self) -> None:
        token = self.encode(
            expires=datetime.now(timezone.utc) - timedelta(minutes=1)
        )
        with TestClient(app) as client:
            response = client.post(
                "/auth/voice-ticket",
                headers={"Authorization": f"Bearer {token}"},
            )
        self.assertEqual(response.status_code, 401)

    def test_revoked_access_token_is_rejected(self) -> None:
        token = self.encode(jti="jti-revoke")
        with TestClient(app) as client:
            logout = client.post(
                "/auth/logout",
                headers={"Authorization": f"Bearer {token}"},
            )
            replay = client.post(
                "/auth/voice-ticket",
                headers={"Authorization": f"Bearer {token}"},
            )
        self.assertEqual(logout.status_code, 200)
        self.assertEqual(replay.status_code, 401)

    def test_ticket_replay_is_rejected(self) -> None:
        token = self.encode(subject="user-a")
        with TestClient(app) as client:
            issued = client.post(
                "/auth/voice-ticket",
                headers={"Authorization": f"Bearer {token}"},
            )
            ticket = issued.json()["ticket"]
            first = app.state.auth_state.tickets.consume(ticket, None)
            with self.assertRaises(AuthenticationError):
                app.state.auth_state.tickets.consume(ticket, None)
        self.assertEqual(first, "user-a")

    def test_untrusted_origin_is_rejected_for_websocket(self) -> None:
        fake_settings = type(
            "FakeSettings",
            (),
            {
                "CORS_ALLOWED_ORIGINS": ("http://trusted.example",),
                "WEBSOCKET_REQUIRE_ORIGIN": True,
            },
        )()

        with patch("backend.app.api.voice.settings", fake_settings):
            from backend.app.api.voice import _origin_is_trusted
            self.assertFalse(
                _origin_is_trusted("http://evil.example")
            )
            self.assertTrue(
                _origin_is_trusted("http://trusted.example")
            )

    def test_missing_ticket_is_rejected_by_websocket(self) -> None:
        fake_settings = type(
            "FakeSettings",
            (),
            {
                "CORS_ALLOWED_ORIGINS": ("http://localhost:5173",),
                "WEBSOCKET_REQUIRE_ORIGIN": False,
            },
        )()
        with patch("backend.app.api.voice.settings", fake_settings):
            with TestClient(app) as client:
                with client.websocket_connect(
                    "/ws/voice"
                    "?conversation_id=conversation-a"
                ) as websocket:
                    message = websocket.receive_json()
                    self.assertEqual(message["code"], "missing_ticket")

    def test_invalid_ticket_is_rejected_by_websocket(self) -> None:
        fake_settings = type(
            "FakeSettings",
            (),
            {
                "CORS_ALLOWED_ORIGINS": ("http://localhost:5173",),
                "WEBSOCKET_REQUIRE_ORIGIN": False,
            },
        )()
        with patch("backend.app.api.voice.settings", fake_settings):
            with TestClient(app) as client:
                with client.websocket_connect(
                    "/ws/voice"
                    "?conversation_id=conversation-a&ticket=invalid"
                ) as websocket:
                    message = websocket.receive_json()
                    self.assertEqual(message["code"], "invalid_ticket")

    def test_query_user_id_cannot_impersonate(self) -> None:
        fake_settings = type(
            "FakeSettings",
            (),
            {
                "CORS_ALLOWED_ORIGINS": ("http://localhost:5173",),
                "WEBSOCKET_REQUIRE_ORIGIN": False,
                "VOICE_MODE": "gemini_live",
                "VOICE_MAX_CONCURRENT_SESSIONS": 100,
                "VOICE_SESSION_MAX_DURATION_SECONDS": 1800,
                "VOICE_WEBSOCKET_CLEANUP_TIMEOUT_SECONDS": 5,
            },
        )()
        token = self.encode(subject="authenticated-user")
        issued_ticket = app.state.auth_state.tickets.issue(
            "authenticated-user",
            None,
        )[0]

        async def fake_gemini_live(
            websocket,
            session,
            manager,
            user_id,
            conversation_id,
        ) -> None:
            return None

        with patch("app.api.voice.settings", fake_settings):
            with patch(
                "app.api.voice._gemini_live_websocket",
                fake_gemini_live,
            ):
                with TestClient(app) as client:
                    with client.websocket_connect(
                        (
                            "/ws/voice"
                            "?conversation_id=conversation-a"
                            "&ticket="
                            + issued_ticket
                            + "&user_id=attacker"
                        )
                    ):
                        pass

        manager = app.state.voice_session_manager
        session = manager.get_active_session_for_user(
            "authenticated-user"
        )
        self.assertIsNotNone(session)
        self.assertEqual(session.user_id, "authenticated-user")


class Phase8SessionIsolationTests(unittest.TestCase):
    def test_session_owner_cannot_be_used_by_another_user(self) -> None:
        manager = VoiceSessionManager(
            max_sessions=10,
            max_duration_seconds=60,
        )
        session = manager.create_session("user-a", "conversation-a")

        self.assertIsNotNone(
            manager.get_session_for_user(session.session_id, "user-a")
        )
        self.assertIsNone(
            manager.get_session_for_user(session.session_id, "user-b")
        )
        self.assertFalse(
            manager.close_session_for_user(session.session_id, "user-b")
        )
        self.assertTrue(
            manager.close_session_for_user(session.session_id, "user-a")
        )


if __name__ == "__main__":
    unittest.main()
