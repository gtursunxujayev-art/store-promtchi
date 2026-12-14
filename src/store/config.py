"""Settings from the environment."""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

_PLAIN_POSTGRES_SCHEMES = ("postgresql://", "postgres://")


def async_database_url(url: str) -> str:
    """Hosts such as Railway hand out `postgres://...`; SQLAlchemy needs the asyncpg driver named."""
    for scheme in _PLAIN_POSTGRES_SCHEMES:
        if url.startswith(scheme):
            return "postgresql+asyncpg://" + url[len(scheme) :]
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", ".env.local"), extra="ignore", env_ignore_empty=True
    )

    database_url: str = "postgresql://store:store@localhost:5432/store"
    # This site's public address: return URLs for the payment page and canonical links.
    public_base_url: str = "https://store.promtchi.uz"

    # Payment service (payment.promtchi.uz, API v2). The store is one registered service there:
    # its API key and signing secret sign our requests, the webhook secret checks its events.
    payment_base_url: str = "https://payment.promtchi.uz"
    payment_api_key: SecretStr = SecretStr("")
    payment_signing_secret: SecretStr = SecretStr("")
    payment_webhook_secret: SecretStr = SecretStr("")
    payment_timeout_seconds: float = 20.0
    # How far a webhook's timestamp may be from our clock.
    webhook_tolerance_seconds: int = 300

    # admin.promtchi.uz calls /api/admin/* with this key (Bearer).
    admin_api_key: SecretStr = SecretStr("")

    # Signs buyer session and cart cookies.
    session_secret: SecretStr = SecretStr("")
    session_days: int = 30
    secure_cookies: bool = True

    # Uploads: the largest file the admin can upload, and the size of one stored chunk
    # (each chunk is one row, kept well under the 512 KB record limit).
    max_file_mb: int = 100
    chunk_bytes: int = 256 * 1024

    # Wrong passwords allowed per phone number or IP address in `login_window_minutes`.
    login_max_failures: int = 8
    login_window_minutes: int = 15

    timezone: str = "Asia/Tashkent"

    # Main site and public contacts (footer, support page).
    main_site_url: str = "https://promtchi.uz"
    widgets_site_url: str = "https://widget.promtchi.uz"
    contact_email: str = "promtchiuz@gmail.com"
    contact_phone: str = "+998993667666"
    contact_phone_display: str = "+998 99 366 76 66"
    contact_telegram: str = "https://t.me/promtchiadmin"
    contact_instagram: str = "https://instagram.com/promtchiuz"

    @property
    def async_database_url(self) -> str:
        return async_database_url(self.database_url)

    @property
    def payments_ready(self) -> bool:
        return bool(
            self.payment_api_key.get_secret_value()
            and self.payment_signing_secret.get_secret_value()
        )

    @property
    def missing(self) -> list[str]:
        need = {
            "SESSION_SECRET": self.session_secret.get_secret_value(),
            "ADMIN_API_KEY": self.admin_api_key.get_secret_value(),
            "PAYMENT_API_KEY": self.payment_api_key.get_secret_value(),
            "PAYMENT_SIGNING_SECRET": self.payment_signing_secret.get_secret_value(),
            "PAYMENT_WEBHOOK_SECRET": self.payment_webhook_secret.get_secret_value(),
        }
        return [k for k, v in need.items() if not v]


@lru_cache
def get_settings() -> Settings:
    return Settings()
