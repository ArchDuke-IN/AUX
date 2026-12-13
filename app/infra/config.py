"""Application settings loaded from environment variables (SEC-11)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    base_url: str = "http://localhost:8000"
    frontend_url: str = "http://localhost:3000"
    instance_id: str = "aux-local-1"

    # Security (SEC-11)
    jwt_secret: str = "dev-only-change-in-production-32-bytes-minimum-key"
    jwt_algorithm: str = "HS256"
    cookie_secure: bool = False
    cookie_samesite: str = "lax"
    admin_api_key: str = "dev-admin-key-change-in-production"

    # Database & Redis
    database_url: str = "postgresql+asyncpg://aux:aux@localhost:5432/aux"
    redis_url: str = "redis://localhost:6379/0"

    # Music Provider (Spotify Web API behind SearchAdapter)
    music_provider: str = "stub"  # "stub" | "spotify"
    spotify_client_id: str = ""
    spotify_client_secret: str = ""
    spotify_market: str = "US"

    # Auth: Google OAuth + Magic Link
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/v1/auth/callback"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    email_from: str = "noreply@aux.local"

    # Lifecycle & Retention
    inactivity_pause_seconds: int = 600  # 10 min (FR-ROOM-03)
    room_expiry_seconds: int = 86400  # 24 h (FR-ROOM-03)
    presence_offline_grace_seconds: int = 10  # FR-PRES-01
    room_lease_ttl_seconds: int = 10  # SCALE-02
    command_log_retention_days: int = 90  # PRIV-01
    ip_retention_days: int = 7  # PRIV-01

    # Observability & Keep-Alive
    otel_exporter_otlp_endpoint: str = ""
    log_level: str = "INFO"
    keepalive_enabled: bool = False
    keepalive_interval_seconds: int = 180  # 3 minutes
    keepalive_url: str = ""  # Defaults to {base_url}/healthz if empty

    @property
    def async_database_url(self) -> str:
        """Normalize Render's postgres:// or postgresql:// to postgresql+asyncpg://."""
        url = self.database_url
        if url.startswith("postgres://"):
            return "postgresql+asyncpg://" + url[len("postgres://") :]
        if url.startswith("postgresql://") and "+asyncpg" not in url:
            return "postgresql+asyncpg://" + url[len("postgresql://") :]
        return url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
