"""Authentication, signed session tokens, Google OAuth, and magic link service (SEC-01, SEC-02, SEC-09)."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from urllib.parse import urlencode
import uuid

import httpx
import jwt

from app.infra.config import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TokenClaims:
    session_id: str
    token_type: str  # "host" | "guest" | "magic_link"
    user_id: str | None = None
    email: str | None = None
    room_id: str | None = None
    participant_id: str | None = None
    is_admin: bool = False


class AuthService:
    """Issues and verifies signed JWTs for hosts, guests, and magic links."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def issue_host_token(
        self,
        *,
        user_id: str,
        email: str,
        is_admin: bool = False,
        session_id: str | None = None,
        ttl_hours: int = 24,
    ) -> tuple[str, str, datetime]:
        sid = session_id or str(uuid.uuid4())
        exp = datetime.now(timezone.utc) + timedelta(hours=ttl_hours)
        payload = {
            "jti": sid,
            "typ": "host",
            "sub": user_id,
            "email": email,
            "adm": is_admin,
            "exp": exp,
            "iat": datetime.now(timezone.utc),
        }
        token = jwt.encode(payload, self.settings.jwt_secret, algorithm=self.settings.jwt_algorithm)
        return token, sid, exp

    def issue_guest_token(
        self,
        *,
        room_id: str,
        participant_id: str,
        session_id: str | None = None,
        ttl_hours: int = 24,
    ) -> tuple[str, str, datetime]:
        """SEC-01: Room-scoped guest session token, max 24h."""
        sid = session_id or str(uuid.uuid4())
        exp = datetime.now(timezone.utc) + timedelta(hours=min(ttl_hours, 24))
        payload = {
            "jti": sid,
            "typ": "guest",
            "rid": room_id,
            "pid": participant_id,
            "exp": exp,
            "iat": datetime.now(timezone.utc),
        }
        token = jwt.encode(payload, self.settings.jwt_secret, algorithm=self.settings.jwt_algorithm)
        return token, sid, exp

    def issue_magic_link_token(self, *, email: str, display_name: str | None = None) -> str:
        exp = datetime.now(timezone.utc) + timedelta(minutes=15)
        payload = {
            "jti": str(uuid.uuid4()),
            "typ": "magic_link",
            "email": email.lower(),
            "name": display_name or email.split("@")[0],
            "exp": exp,
            "iat": datetime.now(timezone.utc),
        }
        return jwt.encode(payload, self.settings.jwt_secret, algorithm=self.settings.jwt_algorithm)

    def verify_token(self, token: str, expected_type: str | None = None) -> TokenClaims | None:
        try:
            data = jwt.decode(
                token,
                self.settings.jwt_secret,
                algorithms=[self.settings.jwt_algorithm],
            )
        except jwt.PyJWTError:
            return None

        typ = data.get("typ")
        if expected_type and typ != expected_type:
            return None

        return TokenClaims(
            session_id=str(data.get("jti", "")),
            token_type=str(typ or ""),
            user_id=data.get("sub"),
            email=data.get("email"),
            room_id=data.get("rid"),
            participant_id=data.get("pid"),
            is_admin=bool(data.get("adm", False)),
        )

    def verify_magic_link_token(self, token: str) -> tuple[str, str, str] | None:
        try:
            data = jwt.decode(
                token,
                self.settings.jwt_secret,
                algorithms=[self.settings.jwt_algorithm],
            )
        except jwt.PyJWTError:
            return None
        if data.get("typ") != "magic_link":
            return None
        email = data.get("email")
        name = data.get("name") or "Host"
        jti = data.get("jti")
        if not email or not jti:
            return None
        return str(email), str(name), str(jti)

    def google_authorize_url(self, state: str) -> str:
        params = urlencode(
            {
                "client_id": self.settings.google_client_id,
                "redirect_uri": self.settings.google_redirect_uri,
                "response_type": "code",
                "scope": "openid email profile",
                "state": state,
                "access_type": "online",
            }
        )
        return f"https://accounts.google.com/o/oauth2/v2/auth?{params}"

    async def exchange_google_code(self, code: str) -> tuple[str, str, str] | None:
        """Exchange Google OAuth code for (email, display_name, sub)."""
        if not self.settings.google_client_id or not self.settings.google_client_secret:
            return None
        async with httpx.AsyncClient() as client:
            tok_resp = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "code": code,
                    "client_id": self.settings.google_client_id,
                    "client_secret": self.settings.google_client_secret,
                    "redirect_uri": self.settings.google_redirect_uri,
                    "grant_type": "authorization_code",
                },
                timeout=5.0,
            )
            if tok_resp.status_code != 200:
                return None
            access_token = tok_resp.json().get("access_token")
            if not access_token:
                return None
            user_resp = await client.get(
                "https://www.googleapis.com/oauth2/v3/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=5.0,
            )
            if user_resp.status_code != 200:
                return None
            info = user_resp.json()
            email = info.get("email")
            if not email:
                return None
            name = info.get("name") or email.split("@")[0]
            sub = info.get("sub") or ""
            return str(email), str(name), str(sub)
