"""Shared pytest fixtures using in-memory/temp SQLite + FakeRedis."""

import fakeredis.aioredis
from httpx import ASGITransport, AsyncClient
import pytest

from app.infra.config import Settings
from app.main import create_app
from app.persistence.db import Base


@pytest.fixture
async def test_app(tmp_path):
    db_file = tmp_path / "test_aux.db"
    settings = Settings(
        app_env="test",
        database_url=f"sqlite+aiosqlite:///{db_file}",
        redis_url="redis://localhost:6379/0",
        jwt_secret="test-secret-key-at-least-32-bytes-long",
        admin_api_key="test-admin-key",
        music_provider="stub",
        cookie_secure=False,
    )
    fake_redis = fakeredis.aioredis.FakeRedis(decode_responses=False)
    app = create_app(
        settings=settings,
        redis_client_override=fake_redis,
        enable_lifecycle_jobs=False,
    )

    async with app.router.lifespan_context(app):
        async with app.state.db_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield app

    await fake_redis.aclose()


@pytest.fixture
async def client(test_app):
    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
