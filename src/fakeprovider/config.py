from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class FakeSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FAKE_", env_file=".env", extra="ignore")

    host: str = "127.0.0.1"
    port: int = Field(default=8701, ge=1, le=65535)
    models: list[str] = ["sim-small", "sim-large"]
    embedding_models: list[str] = ["sim-embed"]
    embedding_dimensions: int = Field(default=1024, ge=1)
    api_key: str | None = None
    first_token_delay_ms: float = Field(default=200, ge=0)
    tokens_per_second: float = Field(default=50, ge=0)
    completion_tokens: int = Field(default=40, ge=1)
