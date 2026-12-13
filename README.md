# AUX — Real-Time Shared Listening Room Backend

Backend service for **AUX**, built with Python 3.12, FastAPI, WebSockets, SQLAlchemy 2.0 (async), PostgreSQL 16, Redis 7, OpenTelemetry, and Prometheus.

## Architecture

```
app/
  api/          REST routes (auth, rooms, search, health, internal admin)
  realtime/     WebSocket gateway, serialized RoomActor, Redis pub/sub fan-out
  domain/       Pure I/O-free domain logic (queue ordering, voting, skips, playback math, state machines)
  services/     AuthService (Google OAuth + magic link + guest JWTs), LifecycleJobRunner
  adapters/     PlaybackAdapter registry and SearchAdapter (Spotify Web API + Stub)
  persistence/  SQLAlchemy 2.0 async models, repository, Alembic migrations
  infra/        Config, Redis leases/pub-sub/dedupe/revocations, rate limiter, JSON logging, telemetry
  schemas/      Pydantic v2 protocol & REST schemas
```

## Quick Start (Docker Compose)

```bash
cp .env.example .env
docker compose up --build
```

The API will be available at `http://localhost:8000` (`GET /healthz`, `GET /readyz`, `GET /metrics`).

## Local Development (without Docker)

```bash
uv venv
.venv\Scripts\activate  # or source .venv/bin/activate
uv pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload
```

## Environment Variables

See `.env.example` for all configuration options:
- `DATABASE_URL`: PostgreSQL 16 async connection string (`postgresql+asyncpg://...`)
- `REDIS_URL`: Redis 7 connection string
- `JWT_SECRET`: Signing key for host & guest session tokens (required in production)
- `MUSIC_PROVIDER`: `stub` (default) or `spotify`
- `SPOTIFY_CLIENT_ID` / `SPOTIFY_CLIENT_SECRET`: Spotify Web API credentials
- `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` / `GOOGLE_REDIRECT_URI`: Google OAuth credentials
- `ADMIN_API_KEY`: Internal admin endpoints (`/internal/*`)

## Running Tests

```bash
pytest --cov=app --cov-report=term-missing
```

Test suites:
- `tests/unit/` — Pure domain logic, adapters, rate limiter fallback, consistent hashing
- `tests/integration/` — REST API, WebSocket protocol, 1,000-skip concurrency (`FR-VOTE-06`), idempotency (`FR-VOTE-03`)
- `tests/acceptance/` — Automated `AT-01` to `AT-17`
- `tests/chaos/` — Instance crash rehydration (`REL-04`), PostgreSQL outage (`REL-05`), Redis outage (`REL-06`)

## Running Load Tests

Target: 2,000 rooms and 20,000 sockets with p95 command latency < 250 ms (`PERF-01`, `SCALE-01`).

```bash
locust -f loadtests/locustfile.py --headless -u 2000 -r 100 --host http://localhost:8000
```

## Deployment (Render)

`render.yaml` defines the Render Blueprint (`aux-api` Docker web service, `aux-postgres`, and `aux-redis`). Set `SPOTIFY_CLIENT_*`, `GOOGLE_CLIENT_*`, `FRONTEND_URL`, and `BASE_URL` in the Render dashboard.
