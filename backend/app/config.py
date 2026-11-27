"""Application settings, loaded from environment variables (see .env.example)."""
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", env_prefix="PROPDESK_", extra="ignore")

    env: str = "development"  # development | test | production

    # Postgres server that hosts the Licence Registry and one database per customer.
    # The registry database name is fixed; customer database names come from the registry.
    db_host: str = "localhost"
    db_port: int = 5432
    db_user: str = "propdesk"
    db_password: str = Field(default="", repr=False)
    registry_db: str = "propdesk_registry"
    # Prefix for databases created when a customer is provisioned.
    customer_db_prefix: str = "propdesk_cust_"
    db_pool_size: int = 5
    db_max_overflow: int = 5

    redis_url: str = "redis://localhost:6379/0"

    # Sessions
    session_ttl_hours: int = 12
    cookie_secure: bool = False  # must be true in production (HTTPS)
    session_cookie: str = "pd_session"
    csrf_cookie: str = "pd_csrf"

    # Login protection
    login_rate_limit: int = 10          # attempts per window per IP+email
    login_rate_window_s: int = 900
    lockout_threshold: int = 8          # consecutive failures before temporary lock
    lockout_minutes: int = 15

    # Background jobs
    scheduler_enabled: bool = True
    sla_check_interval_s: int = 60      # HLD: every 5 min; shorter default keeps demo alerts timely
    report_hour_local: int = 7          # daily report time in each customer's timezone

    # AI models (local ONNX files, see docs/AI.md)
    models_dir: Path = BACKEND_DIR / "models"
    ai_enabled: bool = True

    allowed_origins: list[str] = ["http://localhost:3000"]
    max_upload_mb: int = 10

    def dsn(self, database: str) -> str:
        from urllib.parse import quote
        return (f"postgresql+asyncpg://{quote(self.db_user)}:{quote(self.db_password)}"
                f"@{self.db_host}:{self.db_port}/{database}")


@lru_cache
def get_settings() -> Settings:
    return Settings()
