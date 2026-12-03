from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "Msingi Pro API"
    environment: str = "development"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/msingi"
    db_pool_size: int = 10
    db_max_overflow: int = 10
    db_pool_timeout: float = 5.0
    db_statement_timeout_ms: int = 15_000

    # Migrations and provisioning connect as the schema-owning role.
    # Falls back to `database_url` when unset (local development).
    migration_database_url: str | None = None
    migration_lock_timeout_ms: int = 5_000

    # Used once by `bootstrap-db` to create the database and the two roles.
    admin_database_url: str | None = None
    db_name: str = "msingi"
    db_migrator_role: str = "msingi_migrator"
    db_migrator_password: str | None = None
    db_api_role: str = "msingi_api"
    db_api_password: str | None = None

    redis_url: str = "redis://localhost:6379/0"
    redis_max_connections: int = 100

    jwt_secret: str = "dev-insecure-change-me"
    jwt_issuer: str = "msingipro"
    access_token_ttl_s: int = 15 * 60
    refresh_token_ttl_s: int = 30 * 24 * 3600
    login_max_attempts: int = 10
    login_window_s: int = 15 * 60

    # The admin API and school signup are served at <base_domain>; schools at <slug>.<base_domain>.
    base_domain: str = "msingipro.co.ke"
    # Production: each route answers only on its own host (404 elsewhere) and X-Tenant-ID is ignored.
    # Off (development): every route answers on any host and X-Tenant-ID: <slug> picks the school.
    enforce_hosts: bool = False

    otp_ttl_s: int = 5 * 60
    otp_max_attempts: int = 5
    otp_sends_per_hour: int = 5
    support_session_max_minutes: int = 60

    # "console" writes messages to the log (development only); otherwise the primary
    # aggregator ("africastalking"), switchable at runtime by the ops flag sms.provider.primary.
    sms_provider: str = "console"
    # Failed messages are retried once through this provider (unset: no failover).
    sms_backup_provider: str | None = None
    # Sender ID for schools without an approved one of their own.
    sms_shared_sender_id: str | None = None
    at_username: str | None = None
    at_api_key: str | None = None
    at_base_url: str = "https://api.africastalking.com"
    # Delivery-report webhooks: /v1/webhooks/sms/{provider}/dlr/{secret}, from these IPs
    # (comma-separated; empty allows any, for development).
    sms_webhook_secret: str | None = None
    sms_webhook_allowed_ips: str = ""

    # Absolute address of a school, for links sent outside the app (SMS). Development:
    # http://{slug}.localhost:8000
    school_url_template: str = "https://{slug}.msingipro.co.ke"

    # Private object storage for generated files. "local" (development) keeps them under
    # storage_local_path and serves them through signed /files/ links; "s3" uses any
    # S3-compatible bucket with presigned URLs.
    storage_backend: str = "local"
    storage_local_path: str = "var/storage"
    storage_url_ttl_s: int = 15 * 60
    storage_s3_bucket: str | None = None
    storage_s3_endpoint_url: str | None = None
    storage_s3_region: str | None = None
    storage_s3_access_key: str | None = None
    storage_s3_secret_key: str | None = None

    def school_url(self, slug: str) -> str:
        return self.school_url_template.format(slug=slug)

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
