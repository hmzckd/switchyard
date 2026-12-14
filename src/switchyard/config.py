from typing import Literal

from pydantic import AnyHttpUrl, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["debug", "info", "warning", "error"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SWITCHYARD_", env_file=".env", extra="ignore")

    host: str = "127.0.0.1"
    port: int = Field(default=8700, ge=1, le=65535)
    log_level: LogLevel = "info"

    upstream_base_url: AnyHttpUrl = AnyHttpUrl("http://127.0.0.1:8701/v1")
    upstream_api_key: SecretStr | None = None
    upstream_connect_timeout_seconds: float = Field(default=2.0, gt=0)
    upstream_first_token_timeout_seconds: float = Field(default=30.0, gt=0)
    upstream_idle_timeout_seconds: float = Field(default=15.0, gt=0)
    upstream_total_timeout_seconds: float = Field(default=300.0, gt=0)
