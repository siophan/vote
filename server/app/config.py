from functools import lru_cache
from pathlib import Path

from typing import Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

SERVER_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = SERVER_DIR / "static"
ASSETS_DIR = STATIC_DIR / "assets"
UPLOADS_DIR = STATIC_DIR / "uploads"
ADMIN_DIR = SERVER_DIR / "admin"


MERCHANT_KEYS = (
    "WECHAT_APPID",  # prepay, paySign and the notify appid check
    "WECHAT_PAY_MCHID",
    "WECHAT_PAY_APIV3_KEY",
    "WECHAT_PAY_CERT_SERIAL",
    "WECHAT_PAY_PRIVATE_KEY_PATH",
    "WECHAT_PAY_PUBLIC_KEY_ID",
    "WECHAT_PAY_PUBLIC_KEY_PATH",
    "WECHAT_PAY_NOTIFY_BASE",
)

# Published placeholders (the old default and .env.example): never sign tokens with them.
PLACEHOLDER_JWT_SECRETS = {"change-me", "please-change-me-to-a-long-random-string"}
JWT_SECRET_MIN_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=SERVER_DIR / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    DATABASE_URL: str = "postgresql+psycopg://localhost/linghuali"
    JWT_SECRET: str = "change-me"
    JWT_EXPIRE_DAYS: int = 30
    SMS_ENCRYPTION_KEY: str = ""
    # Keys the hash that a deleted account's openid becomes (services/invitations.py), which is
    # how signing up again with the same WeChat account is recognised. Never change it once set:
    # every earlier deletion would stop being recognised. Empty: JWT_SECRET, as before (so set
    # this to the current JWT_SECRET before ever rotating that).
    DELETED_ID_KEY: str = ""
    WECHAT_APPID: str = ""
    WECHAT_SECRET: str = ""
    WECHAT_MOCK_LOGIN: bool = False
    ASSET_BASE_URL: str = "http://127.0.0.1:8001/static/assets/"
    UPLOAD_BASE_URL: str = "http://127.0.0.1:8001/static/uploads/"
    ADMIN_TOKEN_EXPIRE_HOURS: int = 12
    # Comma separated list, or "*".
    CORS_ORIGINS: str = "*"

    # off: no new cash sales (cash products hidden, quote / order / pay refuse); notifies,
    # closing and refunds of existing orders keep working while the merchant config is
    # complete. mock: local/tests only, never production. live: WeChat Pay v3.
    WECHAT_PAY_MODE: Literal["off", "mock", "live"] = "off"
    WECHAT_PAY_MCHID: str = ""
    WECHAT_PAY_APIV3_KEY: str = ""
    WECHAT_PAY_CERT_SERIAL: str = ""
    WECHAT_PAY_PRIVATE_KEY_PATH: str = ""
    WECHAT_PAY_PUBLIC_KEY_ID: str = ""
    WECHAT_PAY_PUBLIC_KEY_PATH: str = ""
    WECHAT_PAY_NOTIFY_BASE: str = ""
    ORDER_PAY_TIMEOUT_MINUTES: int = 15
    # Mini-program builds from before price confirmation send no `expected_quote` (cash) and
    # no `request_id` / `expected_price` (charity). While true such orders are still taken,
    # priced under the locks as before; set false once those builds are gone.
    LEGACY_ORDER_CLIENTS: bool = True

    @property
    def merchant_configured(self) -> bool:
        """Every WeChat Pay merchant setting is filled in (they are all required in live).
        In off mode this keeps notifies, closing and refunds of existing orders working."""
        return all(getattr(self, k) for k in MERCHANT_KEYS)

    @model_validator(mode="after")
    def _live_pay_needs_merchant_config(self) -> "Settings":
        if self.WECHAT_PAY_MODE == "live":
            missing = [k for k in MERCHANT_KEYS if not getattr(self, k)]
            if missing:
                raise ValueError("WECHAT_PAY_MODE=live requires: " + ", ".join(missing))
        return self

    @model_validator(mode="after")
    def _auth_is_not_forgeable(self) -> "Settings":
        """Refuse to start with a guessable token key or with mock login on a real
        deployment: either lets anyone sign in as any user (or operator)."""
        if self.JWT_SECRET in PLACEHOLDER_JWT_SECRETS or len(self.JWT_SECRET) < JWT_SECRET_MIN_LENGTH:
            raise ValueError(
                f"JWT_SECRET must be a random string of at least {JWT_SECRET_MIN_LENGTH} characters, "
                "not a placeholder"
            )
        if self.DELETED_ID_KEY and len(self.DELETED_ID_KEY) < JWT_SECRET_MIN_LENGTH:
            raise ValueError(f"DELETED_ID_KEY must be at least {JWT_SECRET_MIN_LENGTH} characters")
        if self.WECHAT_MOCK_LOGIN and (self.WECHAT_SECRET or self.WECHAT_PAY_MODE == "live"):
            raise ValueError("WECHAT_MOCK_LOGIN=true is for local development only: "
                             "turn it off when WECHAT_SECRET is set or WECHAT_PAY_MODE=live")
        return self

    @field_validator("ASSET_BASE_URL", "UPLOAD_BASE_URL")
    @classmethod
    def _trailing_slash(cls, v: str) -> str:
        return v if v.endswith("/") else v + "/"

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()] or ["*"]


@lru_cache
def get_settings() -> Settings:
    return Settings()
