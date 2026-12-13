"""FastAPI application entrypoint for AUX."""

import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from redis.asyncio import from_url as redis_from_url

from app.adapters.search import (
    AudiusSearchAdapter,
    SearchAdapter,
    SpotifySearchAdapter,
    StubSearchAdapter,
    YtDlpSearchAdapter,
)
from app.api.auth import router as auth_router
from app.api.health import router as health_router
from app.api.internal import router as internal_router
from app.api.rooms import router as rooms_router
from app.api.search import router as search_router
from app.infra.config import Settings, get_settings
from app.infra.logging import configure_logging, correlation_id_var
from app.infra.rate_limiter import RateLimiter
from app.infra.redis_coord import RedisCoordinator
from app.infra.telemetry import configure_telemetry
from app.persistence.db import create_engine_and_sessionmaker
from app.persistence.repository import RoomRepository
from app.realtime.gateway import RoomManager, ws_router
from app.services.auth_service import AuthService
from app.services.lifecycle_jobs import LifecycleJobRunner

logger = logging.getLogger(__name__)


def _build_search_adapter(settings: Settings) -> SearchAdapter:
    if settings.music_provider == "ytdlp":
        return YtDlpSearchAdapter()
    if settings.music_provider == "audius":
        return AudiusSearchAdapter()
    if settings.music_provider == "spotify":
        return SpotifySearchAdapter(
            client_id=settings.spotify_client_id,
            client_secret=settings.spotify_client_secret,
            market=settings.spotify_market,
        )
    return StubSearchAdapter()


def _validate_production_settings(cfg: Settings) -> None:
    if cfg.app_env != "production":
        return
    if (
        cfg.jwt_secret.startswith("dev-only-")
        or len(cfg.jwt_secret.encode("utf-8")) < 32
    ):
        raise RuntimeError("Production requires a strong JWT_SECRET (>= 32 bytes)")
    if cfg.admin_api_key.startswith("dev-admin-") or not cfg.admin_api_key:
        raise RuntimeError("Production requires a non-default ADMIN_API_KEY")


def create_app(
    settings: Settings | None = None,
    *,
    redis_client_override=None,
    search_adapter_override: SearchAdapter | None = None,
    enable_lifecycle_jobs: bool = True,
) -> FastAPI:
    cfg = settings or get_settings()
    _validate_production_settings(cfg)
    configure_logging(cfg.log_level)
    configure_telemetry()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine, session_factory = create_engine_and_sessionmaker(cfg.async_database_url)
        repo = RoomRepository(session_factory)

        if redis_client_override is not None:
            redis_client = redis_client_override
        elif cfg.redis_url == "memory://":
            import fakeredis.aioredis

            redis_client = fakeredis.aioredis.FakeRedis(decode_responses=False)
        else:
            redis_client = redis_from_url(cfg.redis_url, decode_responses=False)

        if cfg.database_url.startswith("sqlite"):
            from app.persistence.db import Base

            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)

        coord = RedisCoordinator(
            redis_client=redis_client,
            instance_id=cfg.instance_id,
            lease_ttl_s=cfg.room_lease_ttl_seconds,
        )
        rate_limiter = RateLimiter(redis_client=redis_client)
        auth_service = AuthService(cfg)
        room_manager = RoomManager(
            repo=repo,
            coord=coord,
            rate_limiter=rate_limiter,
            inactivity_pause_s=cfg.inactivity_pause_seconds,
            presence_grace_s=cfg.presence_offline_grace_seconds,
        )
        search_adapter = search_adapter_override or _build_search_adapter(cfg)

        app.state.settings = cfg
        app.state.db_engine = engine
        app.state.session_factory = session_factory
        app.state.repo = repo
        app.state.redis_client = redis_client
        app.state.coord = coord
        app.state.rate_limiter = rate_limiter
        app.state.auth_service = auth_service
        app.state.room_manager = room_manager
        app.state.search_adapter = search_adapter

        keepalive_targets = []
        if cfg.keepalive_url:
            keepalive_targets.append(cfg.keepalive_url)
        elif cfg.base_url and not cfg.base_url.startswith("http://localhost"):
            keepalive_targets.append(f"{cfg.base_url.rstrip('/')}/healthz")
        if cfg.frontend_url and not cfg.frontend_url.startswith("http://localhost"):
            keepalive_targets.append(cfg.frontend_url)

        jobs = LifecycleJobRunner(
            repo=repo,
            room_manager=room_manager,
            room_expiry_seconds=cfg.room_expiry_seconds,
            command_log_retention_days=cfg.command_log_retention_days,
            ip_retention_days=cfg.ip_retention_days,
            keepalive_enabled=cfg.keepalive_enabled,
            keepalive_interval_seconds=cfg.keepalive_interval_seconds,
            keepalive_urls=keepalive_targets,
        )
        app.state.lifecycle_jobs = jobs
        if enable_lifecycle_jobs:
            jobs.start()

        try:
            yield
        finally:
            await jobs.stop()
            await room_manager.stop_all()
            if redis_client_override is None and redis_client is not None:
                await redis_client.aclose()
            await engine.dispose()

    is_prod = cfg.app_env == "production"
    app = FastAPI(
        title="AUX — Real-Time Shared Listening Room API",
        version="1.0.0",
        docs_url=None if is_prod else "/docs",
        redoc_url=None if is_prod else "/redoc",
        openapi_url=None if is_prod else "/openapi.json",
        lifespan=lifespan,
    )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={
                "detail": {
                    "code": "INTERNAL_ERROR",
                    "message": f"{type(exc).__name__}: {exc}" if not is_prod else f"Internal error ({type(exc).__name__})",
                }
            },
        )

    @app.middleware("http")
    async def correlation_and_security_headers(request: Request, call_next) -> Response:
        cid = request.headers.get("x-correlation-id") or str(uuid.uuid4())
        tok = correlation_id_var.set(cid)
        try:
            response: Response = await call_next(request)
        finally:
            correlation_id_var.reset(tok)

        # SEC-07, SEC-08: Security headers on all HTTP responses
        response.headers["X-Correlation-ID"] = cid
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' https: data:; "
            "media-src 'self' https:; object-src 'none'; base-uri 'none'; "
            "connect-src 'self' wss: https:; frame-ancestors 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Strict-Transport-Security"] = (
            "max-age=15552000; includeSubDomains"  # >= 6 months (180 days)
        )
        return response

    allowed_origin = cfg.frontend_url.rstrip("/")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[allowed_origin] if allowed_origin else [],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(rooms_router)
    app.include_router(search_router)
    app.include_router(internal_router)
    app.include_router(ws_router)

    FastAPIInstrumentor.instrument_app(app)
    return app


app = create_app()
