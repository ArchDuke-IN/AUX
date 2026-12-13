"""Authentication routes: magic link, Google OAuth callback, logout, /me (SEC-02, SEC-09, PRIV-02)."""

import asyncio
import logging
import smtplib
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from app.api.deps import (
    get_auth_service,
    get_coord,
    get_current_host_claims,
    get_current_user,
    get_repo,
    get_settings_dep,
)
from app.infra.config import Settings
from app.infra.redis_coord import RedisCoordinator
from app.persistence.models import UserModel
from app.persistence.repository import RoomRepository
from app.schemas.rest import MagicLinkRequest, MagicLinkResponse, UserMeResponse
from app.services.auth_service import AuthService, TokenClaims

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1", tags=["auth"])


def _set_host_cookie(response: Response, token: str, settings: Settings) -> None:
    """SEC-09: HttpOnly, Secure, SameSite cookie for hosts."""
    is_prod = settings.app_env == "production"
    samesite = settings.cookie_samesite.lower()
    secure = True if (is_prod or samesite == "none") else settings.cookie_secure
    response.set_cookie(
        key="aux_session",
        value=token,
        httponly=True,
        secure=secure,
        samesite=samesite,
        max_age=86400,
        path="/",
    )


def _clear_host_cookie(response: Response, settings: Settings) -> None:
    is_prod = settings.app_env == "production"
    samesite = settings.cookie_samesite.lower()
    secure = True if (is_prod or samesite == "none") else settings.cookie_secure
    response.delete_cookie(
        key="aux_session",
        path="/",
        httponly=True,
        secure=secure,
        samesite=samesite,
    )


def _send_magic_link_email_sync(settings: Settings, to_email: str, callback_url: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = "Sign in to AUX"
    msg["From"] = settings.email_from
    msg["To"] = to_email
    msg.set_content(
        f"Click this link to sign in to AUX (expires in 15 minutes):\n\n{callback_url}\n"
    )
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
        smtp.starttls()
        if settings.smtp_user and settings.smtp_password:
            smtp.login(settings.smtp_user, settings.smtp_password)
        smtp.send_message(msg)


@router.post("/auth/magic-link", response_model=MagicLinkResponse)
async def request_magic_link(
    body: MagicLinkRequest,
    auth_service: AuthService = Depends(get_auth_service),
    settings: Settings = Depends(get_settings_dep),
) -> MagicLinkResponse:
    token = auth_service.issue_magic_link_token(
        email=body.email,
        display_name=body.display_name,
    )
    frontend_cb = f"{settings.frontend_url.rstrip('/')}/?token={token}"
    callback_url = f"{settings.base_url.rstrip('/')}/v1/auth/callback?token={token}"
    if settings.smtp_host:
        try:
            await asyncio.to_thread(_send_magic_link_email_sync, settings, body.email, frontend_cb)
        except Exception as exc:
            logger.error("Failed to send magic link email to %s: %s", body.email, exc)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"code": "TEMPORARILY_UNAVAILABLE", "message": "Email delivery failed."},
            ) from exc
        logger.info("Magic link emailed to %s", body.email)
        return MagicLinkResponse(
            message="Magic link sent to your email.",
            dev_callback_url=callback_url if settings.app_env != "production" else None,
        )

    logger.info("Magic link issued for %s (SMTP not configured; returning callback URL)", body.email)
    return MagicLinkResponse(
        message="Magic link generated",
        dev_callback_url=callback_url,
    )


@router.get("/auth/callback")
async def auth_callback(
    request: Request,
    response: Response,
    token: str | None = Query(default=None),
    code: str | None = Query(default=None),
    auth_service: AuthService = Depends(get_auth_service),
    coord: RedisCoordinator = Depends(get_coord),
    repo: RoomRepository = Depends(get_repo),
    settings: Settings = Depends(get_settings_dep),
) -> dict:
    email: str
    display_name: str
    provider: str
    subject: str | None = None

    if token:
        verified = auth_service.verify_magic_link_token(token)
        if verified is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired magic link token",
            )
        email, display_name, magic_jti = verified
        if await coord.is_session_revoked(magic_jti) or await repo.is_session_revoked_db(magic_jti):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Magic link token already used",
            )
        await coord.revoke_session(magic_jti, ttl_seconds=900)
        await repo.record_revocation(
            session_id=magic_jti,
            room_id=None,
            reason="magic_link_consumed",
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
        provider = "magic_link"
    elif code:
        oauth_info = await auth_service.exchange_google_code(code)
        if oauth_info is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Google OAuth exchange failed",
            )
        email, display_name, subject = oauth_info
        provider = "google"
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing token or OAuth code",
        )

    user = await repo.upsert_user(
        email=email,
        display_name=display_name,
        auth_provider=provider,
        provider_subject=subject,
    )
    session_jwt, session_id, exp = auth_service.issue_host_token(
        user_id=user.id,
        email=user.email,
        is_admin=user.is_admin,
    )
    await repo.record_session(
        session_id=session_id,
        user_id=user.id,
        room_id=None,
        participant_id=None,
        session_type="host",
        expires_at=exp,
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    _set_host_cookie(response, session_jwt, settings)
    return {
        "user_id": user.id,
        "email": user.email,
        "display_name": user.display_name,
    }


@router.post("/auth/logout")
async def logout(
    response: Response,
    claims: TokenClaims = Depends(get_current_host_claims),
    coord: RedisCoordinator = Depends(get_coord),
    repo: RoomRepository = Depends(get_repo),
    settings: Settings = Depends(get_settings_dep),
) -> dict:
    await coord.revoke_session(claims.session_id)
    await repo.record_revocation(
        session_id=claims.session_id,
        room_id=None,
        reason="logout",
        expires_at=datetime.now(UTC) + timedelta(hours=24),
    )
    _clear_host_cookie(response, settings)
    return {"status": "logged_out"}


@router.get("/me", response_model=UserMeResponse)
async def get_me(user: UserModel = Depends(get_current_user)) -> UserMeResponse:
    return UserMeResponse(
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
    )


@router.delete("/me")
async def delete_me(
    response: Response,
    claims: TokenClaims = Depends(get_current_host_claims),
    user: UserModel = Depends(get_current_user),
    coord: RedisCoordinator = Depends(get_coord),
    repo: RoomRepository = Depends(get_repo),
    settings: Settings = Depends(get_settings_dep),
) -> dict:
    """PRIV-02: Request account deletion (completes within 30 days)."""
    await repo.request_account_deletion(user.id)
    await coord.revoke_session(claims.session_id)
    await repo.record_revocation(
        session_id=claims.session_id,
        room_id=None,
        reason="account_deletion",
        expires_at=datetime.now(UTC) + timedelta(hours=24),
    )
    _clear_host_cookie(response, settings)
    return {"status": "deletion_scheduled", "user_id": user.id}
