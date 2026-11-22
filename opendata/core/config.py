"""Application configuration management.

Uses pydantic-settings for environment-based configuration with validation.
Integrates with cloud_quant database configuration.
"""

import json
import os
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import quote_plus

from pydantic import AliasChoices, Field, SecretStr, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from opendata.utils.constants import DEFAULT_SECRET_KEY


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application Settings
    app_name: str = Field(default="opendata", description="Application name")
    app_env: Literal["development", "testing", "production"] = Field(
        default="development", description="Application environment"
    )
    app_debug: bool = Field(default=False, description="Debug mode")
    app_version: str = Field(default="0.1.0", description="Application version")

    # Server Settings (0.0.0.0 intentional for Docker/cloud - listen on all interfaces)
    host: str = Field(
        default="0.0.0.0",  # noqa: S104  # nosec B104  # container bind must cover all interfaces; env file overrides this default
        description="Server host",
    )  # B104 skipped in bandit.yaml (Docker)
    port: int = Field(default=8000, description="Server port")
    workers: int = Field(default=1, description="Number of worker processes")

    provider_source_policy_file: Path | None = Field(
        default=None,
        description=(
            "PROVIDER_SOURCE_POLICY_FILE: absolute path to the source policy document; "
            "unset or empty disables source-policy grants"
        ),
    )

    # Database Settings (Shared with cloud_quant)
    mysql_host: str = Field(default="localhost", description="MySQL host")
    mysql_port: int = Field(default=3306, description="MySQL port")
    mysql_user: str = Field(default="root", description="MySQL user")
    mysql_password: str = Field(default="", repr=False, exclude=True, description="MySQL password")
    mysql_database: str = Field(
        default="opendata", description="Main database name for opendata business tables"
    )

    # Data warehouse DB for opendata data pipelines
    data_mysql_host: str = Field(default="localhost", description="Data MySQL host")
    data_mysql_port: int = Field(default=3306, description="Data MySQL port")
    data_mysql_user: str = Field(default="root", description="Data MySQL user")
    data_mysql_password: str = Field(
        default="", repr=False, exclude=True, description="Data MySQL password"
    )
    data_mysql_database: str = Field(
        default="opendata_data", description="Data warehouse database name"
    )

    # A separately configured, read-only source for the financial observation
    # archive API. Never derive this URL from either application database.
    financial_archive_database_url: SecretStr | None = Field(
        default=None,
        repr=False,
        description=(
            "FINANCIAL_ARCHIVE_DATABASE_URL: dedicated archive database URL using a "
            "SELECT-only service account; unset disables financial archive reads"
        ),
    )

    # Publication visibility sealing remains disabled until an operator verifies
    # the trusted UTC clock and the commit-visibility boundary in the target
    # environment. While it is off, no seal row is written and the research
    # cutoff query surface stays closed.
    visibility_seal_enabled: bool = Field(
        default=False,
        description=(
            "VISIBILITY_SEAL_ENABLED: explicitly enable post-commit publication visibility "
            "sealing; false writes no seal"
        ),
    )

    # Temporal identity snapshot reads remain disabled until an operator
    # explicitly supplies a digest-pinned registry and a dedicated read-only
    # warehouse target. The MySQL acknowledgement is a deployment declaration;
    # the runtime cannot inspect database grants.
    temporal_identity_enabled: bool = Field(
        default=False,
        description=(
            "TEMPORAL_IDENTITY_ENABLED: explicitly enable the read-only temporal identity API; "
            "false performs no pin-file or warehouse I/O"
        ),
    )
    temporal_identity_pin_file: str | None = Field(
        default=None,
        repr=False,
        description="TEMPORAL_IDENTITY_PIN_FILE: absolute path to operator-owned pin JSON",
    )
    temporal_identity_pin_sha256: str | None = Field(
        default=None,
        repr=False,
        description="TEMPORAL_IDENTITY_PIN_SHA256: independently supplied pin-file digest",
    )
    temporal_identity_warehouse_sqlite_path: str | None = Field(
        default=None,
        repr=False,
        description=(
            "TEMPORAL_IDENTITY_WAREHOUSE_SQLITE_PATH: existing SQLite warehouse file "
            "opened read-only"
        ),
    )
    temporal_identity_warehouse_url: SecretStr | None = Field(
        default=None,
        repr=False,
        exclude=True,
        description=(
            "TEMPORAL_IDENTITY_WAREHOUSE_URL: verified-TLS MySQL URL for a SELECT-only account"
        ),
    )
    temporal_identity_mysql_select_only_account_acknowledged: bool = Field(
        default=False,
        description=(
            "TEMPORAL_IDENTITY_MYSQL_SELECT_ONLY_ACCOUNT_ACKNOWLEDGED: operator declaration only; "
            "database grants are not verified by the application"
        ),
    )

    # Database Connection Pool
    database_pool_size: int = Field(
        default=5,
        ge=1,
        le=100,
        description="Database connection pool size",
    )
    database_max_overflow: int = Field(
        default=10,
        ge=0,
        le=100,
        description="Database pool max overflow",
    )

    # Redis Settings (optional)
    redis_url: str | None = Field(default=None, description="Redis connection URL")

    # Authentication Settings
    secret_key: str = Field(
        default=DEFAULT_SECRET_KEY,
        # Run the production guard on the default too: without validate_default the
        # after-validator is skipped when no SECRET_KEY is supplied, so the shipped
        # DEFAULT_SECRET_KEY would be accepted in production (P0-01).
        validate_default=True,
        # Never render the signing key in repr(settings)/model dumps/logs.
        repr=False,
        exclude=True,
        description="JWT secret key",
    )
    access_token_expire_minutes: int = Field(
        default=1440, description="Access token expiration in minutes (24 hours)"
    )
    refresh_token_expire_days: int = Field(
        default=30, description="Refresh token expiration in days"
    )
    algorithm: str = Field(default="HS256", description="JWT algorithm")

    # Bootstrap admin credential. Read through pydantic-settings so a value in
    # ``.env`` works (os.getenv cannot see env_file values). Used by init_db.
    admin_default_password: str | None = Field(
        default=None,
        repr=False,
        exclude=True,
        description="ADMIN_DEFAULT_PASSWORD: bootstrap admin password; fail-closed if unset",
    )

    # Email Settings
    smtp_host: str | None = Field(default=None, description="SMTP server host")
    smtp_port: int = Field(default=587, description="SMTP server port")
    smtp_user: str | None = Field(default=None, description="SMTP username")
    smtp_password: str | None = Field(
        default=None, repr=False, exclude=True, description="SMTP password"
    )
    emails_from_email: str | None = Field(default=None, description="From email address")
    emails_from_name: str = Field(default="opendata", description="From email name")
    key_health_notification_emails: list[str] = Field(
        default_factory=list,
        description=(
            "KEY_HEALTH_NOTIFICATION_EMAILS: explicit recipients for upstream key health alerts"
        ),
    )

    # Task Scheduler Settings
    enable_scheduler: bool | None = Field(
        default=None,
        description=(
            "ENABLE_SCHEDULER: explicit scheduler ownership (design §9.3). "
            "Required in production; unset means the scheduler must not start."
        ),
    )
    scheduler_bootstrap_on_startup: bool = Field(
        default=True, description="Bootstrap scheduler on startup"
    )
    scheduler_max_workers: int = Field(
        default=3, description="Maximum number of concurrent task workers"
    )
    patrol_enabled: bool = Field(
        default=False,
        description=(
            "PATROL_ENABLED: allow scheduled provider probes; false reports disabled without I/O"
        ),
    )
    patrol_failure_alert_threshold: int = Field(
        default=2,
        ge=1,
        description=(
            "PATROL_FAILURE_ALERT_THRESHOLD: consecutive failed daily runs before a WS alert"
        ),
    )
    task_retry_max_attempts: int = Field(
        default=3, description="Maximum number of task retry attempts"
    )
    task_retry_base_delay: int = Field(default=60, description="Base delay for retry in seconds")

    # fuyao (同花顺扶摇) transport credentials (A3.1/A3.2). Read from .env by
    # pydantic-settings so the app path has the key without exporting it.
    fuyao_api_key: str | None = Field(
        default=None,
        repr=False,
        exclude=True,
        description="FUYAO_API_KEY: fuyao (THS) API key; unset disables fuyao",
    )
    fuyao_api_base_url: str | None = Field(
        default=None,
        description="FUYAO_API_BASE_URL: override the fuyao base URL (default fuyao.aicubes.cn)",
    )

    # fred transport credentials (C1 P0). Read from .env by pydantic-settings;
    # unset disables fred routing (R2: implemented first, verified when the
    # key is provided).
    fred_api_key: str | None = Field(
        default=None,
        repr=False,
        exclude=True,
        description="FRED_API_KEY: FRED web service key; unset disables fred",
    )
    fuyao_api_key_expires_at: date | None = Field(
        default=None,
        description=(
            "FUYAO_API_KEY_EXPIRES_AT: issuer-supplied expiry date (ISO 8601); unset means unknown"
        ),
    )
    fred_api_key_expires_at: date | None = Field(
        default=None,
        description=(
            "FRED_API_KEY_EXPIRES_AT: issuer-supplied expiry date (ISO 8601); unset means unknown"
        ),
    )
    key_expiry_warning_days: int = Field(
        default=14,
        ge=1,
        description="KEY_EXPIRY_WARNING_DAYS: days before expiry to raise a warning",
    )

    key_health_observation_ttl_hours: int = Field(
        default=24,
        ge=1,
        description=(
            "KEY_HEALTH_OBSERVATION_TTL_HOURS: age after which passive patrol observations expire"
        ),
    )
    fred_api_base_url: str | None = Field(
        default=None,
        description="FRED_API_BASE_URL: override the FRED base URL (default api.stlouisfed.org)",
    )

    # ecb transport endpoint (C1 P0). The ECB Data Portal is public (no key);
    # the override exists for tests and proxies.
    ecb_api_base_url: str | None = Field(
        default=None,
        description="ECB_API_BASE_URL: override the ECB Data Portal base URL",
    )

    # imf transport endpoint (C1 P0). The DataMapper is public (no key);
    # the override exists for tests and proxies.
    imf_api_base_url: str | None = Field(
        default=None,
        description="IMF_API_BASE_URL: override the IMF DataMapper base URL",
    )

    # oecd transport endpoint (C1 P0). The OECD SDMX API is public (no
    # key); the flow override exists because the CPI family may move from
    # the HICP dataflow to the all-measures one (DF_PRICES_ALL).
    oecd_api_base_url: str | None = Field(
        default=None,
        description="OECD_API_BASE_URL: override the OECD SDMX base URL",
    )
    oecd_cpi_flow: str | None = Field(
        default=None,
        description="OECD_CPI_FLOW: override the CPI dataflow id (default HICP)",
    )

    # Consumer API keys (design §10.3, FR-19)
    api_key_pepper: str | None = Field(
        default=None,
        repr=False,
        exclude=True,
        description=(
            "API_KEY_PEPPER: additional secret mixed into the api_keys "
            "hash; falls back to SECRET_KEY when unset"
        ),
    )
    api_key_failure_delay_seconds: float = Field(
        default=0.05,
        description=(
            "API_KEY_FAILURE_DELAY_SECONDS: constant delay on failed API-key "
            "authentication, flattening the timing signal used for enumeration"
        ),
    )

    # Retention (design §8.5, milestone A4.10)
    cache_dir: Path = Field(
        default=Path(os.environ.get("LOCALAPPDATA", Path.home() / ".cache")) / "opendata",
        validation_alias=AliasChoices("CACHE_DIR", "OPENDATA_CACHE_DIR", "cache_dir"),
        description="CACHE_DIR: root for raw-response cache files (never versioned)",
    )
    raw_response_cache_enabled: bool = Field(
        default=False,
        description="RAW_RESPONSE_CACHE_ENABLED: opt in to raw successful GET response caching",
    )
    cache_ttl_seconds: int = Field(
        default=900, description="CACHE_TTL_SECONDS: raw-response cache TTL in seconds"
    )
    retention_diff_report_days: int = Field(
        default=90,
        description="RETENTION_DIFF_REPORT_DAYS: dq_diff_report aggregate retention in days",
    )
    retention_minute_years: int = Field(
        default=10,
        description="RETENTION_MINUTE_YEARS: minute-line archive retention in years",
    )
    retention_execution_enabled: bool = Field(
        default=False,
        description=(
            "RETENTION_EXECUTION_ENABLED: allow scheduled retention to delete expired assets; "
            "otherwise report candidates only"
        ),
    )

    # Rate Limiting
    rate_limit_per_minute: int = Field(default=100, description="Rate limit per minute per user")
    rate_limit_burst: int = Field(default=200, description="Rate limit burst size")

    # CORS Settings
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://localhost:3000",
            "http://localhost:6600",
        ],
        description="Allowed CORS origins",
    )
    cors_allow_credentials: bool = Field(default=True, description="Allow CORS credentials")

    # Logging
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = Field(
        default="INFO", description="Logging level"
    )
    log_file: str = Field(default="logs/app.log", description="Log file path")
    log_json: bool = Field(
        default=False,
        description="Output logs in JSON format (recommended for production log aggregators)",
    )

    # Error Tracking (Sentry)
    sentry_dsn: str | None = Field(
        default=None,
        description="Sentry DSN for error tracking. Leave empty to disable.",
    )
    sentry_traces_sample_rate: float = Field(
        default=0.1,
        ge=0.0,
        le=1.0,
        description="Sentry performance traces sample rate (0.0 to 1.0)",
    )

    # Data Storage
    data_dir: Path = Field(default=Path("./data"), description="Data storage directory")
    upload_dir: Path = Field(default=Path("./uploads"), description="Upload directory")

    # akshare Settings
    akshare_timeout: int = Field(default=120, description="akshare request timeout")
    akshare_call_timeout: int = Field(default=120, description="akshare call timeout")
    akshare_retry_attempts: int = Field(default=3, description="akshare retry attempts")
    akshare_script_root: str = Field(
        default="opendata/data_fetch/scripts",
        description=(
            "AKSHARE_SCRIPT_ROOT: root directory holding the ported akshare collection "
            "scripts; relative paths resolve against the repository root"
        ),
    )
    akshare_scheduler_timezone: str = Field(
        default="Asia/Shanghai",
        description="AKSHARE_SCHEDULER_TIMEZONE: timezone for the ported akshare task triggers",
    )
    akshare_scheduler_max_concurrent_tasks: int = Field(
        default=1,
        ge=1,
        description=(
            "AKSHARE_SCHEDULER_MAX_CONCURRENT_TASKS: semaphore size for scheduler-triggered "
            "akshare task runs"
        ),
    )
    akshare_scheduler_per_source_concurrent_tasks: int = Field(
        default=1,
        ge=1,
        description=(
            "AKSHARE_SCHEDULER_PER_SOURCE_CONCURRENT_TASKS: per-source run cap enforced by "
            "the run coordinator"
        ),
    )
    akshare_scheduler_lease_seconds: int = Field(
        default=1800,
        ge=30,
        description="AKSHARE_SCHEDULER_LEASE_SECONDS: coordinator claim lease duration",
    )
    akshare_scheduler_source_min_interval_seconds: float = Field(
        default=0.0,
        ge=0.0,
        description=(
            "AKSHARE_SCHEDULER_SOURCE_MIN_INTERVAL_SECONDS: minimum gap between runs of one "
            "source; zero disables the gate"
        ),
    )
    akshare_scheduler_enabled: bool = Field(
        default=False,
        description=(
            "AKSHARE_SCHEDULER_ENABLED: explicit ownership switch for the ported AFI akshare "
            "scheduler. Defaults to False (fail-closed): OpenData never starts a second "
            "scheduler alongside AFI until cutover deliberately flips this on."
        ),
    )

    @field_validator("secret_key", mode="after")
    @classmethod
    def validate_secret_key(cls, v: str, info: ValidationInfo) -> str:
        """Reject empty/default signing keys in production.

        Reads the already-validated ``app_env`` field instead of ``os.getenv``:
        pydantic-settings loads ``.env`` without exporting into ``os.environ``,
        so an ``APP_ENV=production`` supplied only via ``.env`` was previously
        ignored and the shipped DEFAULT_SECRET_KEY was accepted (P0-01).
        """
        if not v or not v.strip():
            raise ValueError("SECRET_KEY must not be empty")
        if v == DEFAULT_SECRET_KEY:
            env = info.data.get("app_env", "development")
            if env == "production":
                raise ValueError(
                    "SECURITY ERROR: Default secret key detected in production! "
                    "Set SECRET_KEY to a unique random value."
                )
        return v

    @field_validator("provider_source_policy_file", mode="before")
    @classmethod
    def validate_provider_source_policy_file(cls, value: object) -> Path | None:
        """Accept only an absolute policy path; unset or empty disables it."""
        if value is None or value == "":
            return None
        if isinstance(value, Path):
            path = value
        elif isinstance(value, str):
            path = Path(value)
        else:
            raise ValueError("must be an absolute path")
        if not path.is_absolute():
            raise ValueError("must be an absolute path")
        return path

    @field_validator(
        "cache_ttl_seconds",
        "retention_diff_report_days",
        "retention_minute_years",
        mode="after",
    )
    @classmethod
    def validate_positive_retention(cls, v: int, info: ValidationInfo) -> int:
        """Reject non-positive retention limits (a zero would purge everything)."""
        if v <= 0:
            raise ValueError(f"{info.field_name} must be positive, got {v}")
        return v

    @field_validator("fuyao_api_key_expires_at", "fred_api_key_expires_at", mode="before")
    @classmethod
    def parse_issuer_key_expiry(cls, value: object) -> date | None:
        """Parse optional issuer-supplied expiry metadata as a calendar date."""
        if value is None or value == "":
            return None
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            try:
                return date.fromisoformat(value)
            except ValueError:
                try:
                    return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
                except ValueError as exc:
                    raise ValueError("must be an ISO 8601 date or timestamp") from exc
        raise ValueError("must be an ISO 8601 date or timestamp")

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: str | list[str]) -> list[str]:
        """Parse CORS origins from string or list."""
        if isinstance(v, str):
            try:
                parsed: list[str] = json.loads(v)
                return parsed
            except json.JSONDecodeError:
                return [origin.strip() for origin in v.split(",")]
        return list(v)

    @property
    def is_development(self) -> bool:
        """Check if running in development mode."""
        return self.app_env == "development"

    @property
    def is_production(self) -> bool:
        """Check if running in production mode."""
        return self.app_env == "production"

    @property
    def database_url(self) -> str:
        """Get async database URL for SQLAlchemy."""
        password = quote_plus(self.mysql_password)
        host = f"{self.mysql_host}:{self.mysql_port}"
        return f"mysql+aiomysql://{self.mysql_user}:{password}@{host}/{self.mysql_database}"

    @property
    def database_url_sync(self) -> str:
        """Get synchronous database URL for Alembic."""
        password = quote_plus(self.mysql_password)
        host = f"{self.mysql_host}:{self.mysql_port}"
        return f"mysql+pymysql://{self.mysql_user}:{password}@{host}/{self.mysql_database}"

    @property
    def data_database_url(self) -> str:
        """Get data warehouse database URL (sync, for akshare scripts)."""
        password = quote_plus(self.data_mysql_password)
        host = f"{self.data_mysql_host}:{self.data_mysql_port}"
        return (
            f"mysql+pymysql://{self.data_mysql_user}:{password}@{host}/{self.data_mysql_database}"
        )

    @property
    def data_database_url_async(self) -> str:
        """Get data warehouse async database URL."""
        password = quote_plus(self.data_mysql_password)
        host = f"{self.data_mysql_host}:{self.data_mysql_port}"
        return (
            f"mysql+aiomysql://{self.data_mysql_user}:{password}@{host}/{self.data_mysql_database}"
        )


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()


settings = get_settings()
