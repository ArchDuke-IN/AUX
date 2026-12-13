"""FastAPI dependencies for authentication, authorization, and app state."""

import hmac

from fastapi import Depends, HTTPException, Request, status

from app.adapters.search import SearchAdapter
from app.infra.config import Settings
from app.infra.rate_limiter import RateLimiter
from app.infra.redis_coord import RedisCoordinator
from app.persistence.models import UserModel
from app.persistence.repository import RoomRepository
from app.realtime.gateway import RoomManager
from app.services.auth_service import AuthService, TokenClaims


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_repo(request: Request) -> RoomRepository:
    return request.app.state.repo


def get_coord(request: Request) -> RedisCoordinator:
    return request.app.state.coord


def get_rate_limiter(request: Request) -> RateLimiter:
    return request.app.state.rate_limiter


def get_auth_service(request: Request) -> AuthService:
    return request.app.state.auth_service


def get_room_manager(request: Request) -> RoomManager:
    return request.app.state.room_manager


def get_search_adapter(request: Request) -> SearchAdapter:
    return request.app.state.search_adapter


async def get_current_host_claims(
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),
    coord: RedisCoordinator = Depends(get_coord),
    repo: RoomRepository = Depends(get_repo),
) -> TokenClaims:
    token = request.cookies.get("aux_session")
    if not token:
        auth_hdr = request.headers.get("authorization", "")
        if auth_hdr.lower().startswith("bearer "):
            token = auth_hdr[7:].strip()
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")

    claims = auth_service.verify_token(token, expected_type="host")
    if claims is None or not claims.user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session")

    if await coord.is_session_revoked(claims.session_id) or await repo.is_session_revoked_db(
        claims.session_id
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session revoked")

    return claims


async def get_current_user(
    claims: TokenClaims = Depends(get_current_host_claims),
    repo: RoomRepository = Depends(get_repo),
) -> UserModel:
    assert claims.user_id is not None
    user = await repo.get_user(claims.user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return user


async def require_admin(
    request: Request,
    settings: Settings = Depends(get_settings_dep),
    auth_service: AuthService = Depends(get_auth_service),
    coord: RedisCoordinator = Depends(get_coord),
    repo: RoomRepository = Depends(get_repo),
) -> None:
    """Internal admin role check (OPS-05, OPS-06)."""
    api_key = request.headers.get("x-admin-key")
    if (
        api_key
        and settings.admin_api_key
        and hmac.compare_digest(api_key, settings.admin_api_key)
    ):
        return

    token = request.cookies.get("aux_session")
    if not token:
        auth_hdr = request.headers.get("authorization", "")
        if auth_hdr.lower().startswith("bearer "):
            token = auth_hdr[7:].strip()
    if token:
        claims = auth_service.verify_token(token, expected_type="host")
        if claims and claims.user_id:
            if await coord.is_session_revoked(claims.session_id) or await repo.is_session_revoked_db(
                claims.session_id
            ):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED, detail="Session revoked"
                )
            user = await repo.get_user(claims.user_id)
            if user and user.is_admin:
                return

    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required")
