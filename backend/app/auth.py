from __future__ import annotations

import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

from ai_services.core.config import settings


router = APIRouter(prefix="/auth", tags=["authentication"])


class VoiceTicketResponse(BaseModel):
    ticket: str
    expires_in: int


class AuthenticatedIdentity(BaseModel):
    user_id: str
    jti: str | None = None


class AuthenticationError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class VoiceTicket:
    user_id: str
    origin: str | None
    expires_at: float


class VoiceTicketStore:
    def __init__(self, ttl_seconds: int) -> None:
        self.ttl_seconds = ttl_seconds
        self._tickets: dict[str, VoiceTicket] = {}
        self._lock = threading.Lock()

    def issue(self, user_id: str, origin: str | None) -> tuple[str, float]:
        token = secrets.token_urlsafe(32)
        expires_at = time.monotonic() + self.ttl_seconds
        with self._lock:
            self._purge_locked()
            self._tickets[token] = VoiceTicket(
                user_id=user_id,
                origin=origin,
                expires_at=expires_at,
            )
        return token, expires_at

    def consume(
        self,
        ticket: str,
        origin: str | None,
    ) -> str:
        with self._lock:
            self._purge_locked()
            record = self._tickets.pop(ticket, None)

        if record is None:
            raise AuthenticationError("Voice ticket is invalid or expired.")
        if record.origin is not None and record.origin != origin:
            raise AuthenticationError("Voice ticket origin does not match.")
        return record.user_id

    def _purge_locked(self) -> None:
        now = time.monotonic()
        expired = [
            ticket
            for ticket, record in self._tickets.items()
            if record.expires_at <= now
        ]
        for ticket in expired:
            self._tickets.pop(ticket, None)


class ConnectionRateLimiter:
    def __init__(self, limit: int, window_seconds: int) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._attempts: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            attempts = self._attempts.setdefault(key, deque())
            while attempts and now - attempts[0] >= self.window_seconds:
                attempts.popleft()
            if len(attempts) >= self.limit:
                return False
            attempts.append(now)
            return True


class AuthenticationState:
    def __init__(self) -> None:
        self.jwt_secret = settings.JWT_SECRET_KEY.strip() or secrets.token_hex(32)
        self.revoked_jtis: set[str] = set()
        self._revoked_lock = threading.Lock()
        self.tickets = VoiceTicketStore(settings.WEBSOCKET_TICKET_TTL_SECONDS)
        self.connection_limiter = ConnectionRateLimiter(
            settings.WEBSOCKET_CONNECTION_RATE_LIMIT,
            settings.WEBSOCKET_CONNECTION_RATE_WINDOW_SECONDS,
        )

    def revoke(self, jti: str) -> None:
        with self._revoked_lock:
            self.revoked_jtis.add(jti)

    def is_revoked(self, jti: str | None) -> bool:
        if jti is None:
            return False
        with self._revoked_lock:
            return jti in self.revoked_jtis


def get_auth_state(request: Request) -> AuthenticationState:
    state = getattr(request.app.state, "auth_state", None)
    if state is None:
        state = AuthenticationState()
        request.app.state.auth_state = state
    return state


def ensure_auth_state(app: Any) -> AuthenticationState:
    state = getattr(app.state, "auth_state", None)
    if state is None:
        state = AuthenticationState()
        app.state.auth_state = state
    return state


def decode_access_token(
    token: str,
    state: AuthenticationState,
) -> AuthenticatedIdentity:
    if not token:
        raise AuthenticationError("Missing access token.")

    options: dict[str, Any] = {
        "require": ["sub", "exp"],
        "verify_signature": True,
        "verify_exp": True,
    }
    if settings.JWT_ISSUER.strip():
        options["verify_iss"] = True
    if settings.JWT_AUDIENCE.strip():
        options["verify_aud"] = True

    try:
        payload = jwt.decode(
            token,
            state.jwt_secret,
            algorithms=[settings.JWT_ALGORITHM],
            issuer=settings.JWT_ISSUER.strip() or None,
            audience=settings.JWT_AUDIENCE.strip() or None,
            options=options,
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Access token has expired.") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthenticationError("Access token is invalid.") from exc

    user_id = str(payload.get("sub", "")).strip()
    if not user_id:
        raise AuthenticationError("Access token has no authenticated subject.")

    jti = payload.get("jti")
    jti = str(jti).strip() if jti is not None else None
    if state.is_revoked(jti):
        raise AuthenticationError("Access token has been revoked.")

    return AuthenticatedIdentity(user_id=user_id, jti=jti)


def bearer_identity(
    request: Request,
    state: AuthenticationState = Depends(get_auth_state),
) -> AuthenticatedIdentity:
    authorization = request.headers.get("authorization", "")
    scheme, _, credentials = authorization.partition(" ")
    if scheme.lower() != "bearer" or not credentials.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials are required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        return decode_access_token(credentials.strip(), state)
    except AuthenticationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials are invalid or expired.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


@router.post("/voice-ticket", response_model=VoiceTicketResponse)
async def issue_voice_ticket(
    request: Request,
    identity: AuthenticatedIdentity = Depends(bearer_identity),
    state: AuthenticationState = Depends(get_auth_state),
) -> VoiceTicketResponse:
    origin = request.headers.get("origin")
    if settings.WEBSOCKET_REQUIRE_ORIGIN:
        if origin is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="An Origin header is required.",
            )
        allowed = {
            value.rstrip("/")
            for value in settings.CORS_ALLOWED_ORIGINS
        }
        if origin.rstrip("/") not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Origin is not trusted.",
            )
    if not state.connection_limiter.check(identity.user_id):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many voice ticket requests.",
        )
    ticket, expires_at = state.tickets.issue(identity.user_id, origin)
    return VoiceTicketResponse(
        ticket=ticket,
        expires_in=max(
            1,
            int(expires_at - time.monotonic()),
        ),
    )


@router.post("/logout")
async def revoke_access_token(
    identity: AuthenticatedIdentity = Depends(bearer_identity),
    state: AuthenticationState = Depends(get_auth_state),
) -> dict[str, bool]:
    if identity.jti is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The access token does not support revocation.",
        )
    state.revoke(identity.jti)
    return {"revoked": True}
