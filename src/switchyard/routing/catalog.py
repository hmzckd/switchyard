import os
import re
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)

Kind = Literal["chat", "embedding"]

VARIABLE = re.compile(r"\$\{(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?::-(?P<default>[^}]*))?\}")


class CatalogError(Exception):
    pass


class ProviderConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: AnyHttpUrl
    api_key: SecretStr | None = None
    first_token_timeout_seconds: float | None = Field(default=None, gt=0)

    @field_validator("api_key", mode="before")
    @classmethod
    def empty_key_means_no_key(cls, value: object) -> object:
        return None if value == "" else value


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str
    model: str = Field(min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)


class Rate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_per_mtok: Decimal = Field(ge=0)
    output_per_mtok: Decimal = Field(default=Decimal(0), ge=0)


class ReferenceRate(Rate):
    name: str = Field(min_length=1)
    source: str = Field(min_length=1)
    as_of: date


class ModelPrice(Rate):
    reference: ReferenceRate | None = None

    def reference_rate(self) -> Rate:
        return self.reference or self


class Alias(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Kind = "chat"
    max_tokens: int = Field(default=1024, ge=1)
    targets: list[Target] = Field(min_length=1)
    semantic_cache: bool = False

    @model_validator(mode="after")
    def semantic_cache_is_for_chat(self) -> Alias:
        if self.semantic_cache and self.kind != "chat":
            raise ValueError("semantic_cache can only be turned on for chat aliases")
        return self


class Catalog(BaseModel):
    model_config = ConfigDict(extra="forbid")

    providers: dict[str, ProviderConfig]
    aliases: dict[str, Alias]
    prices: dict[str, dict[str, ModelPrice]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def targets_use_known_providers(self) -> Catalog:
        for name, alias in self.aliases.items():
            for target in alias.targets:
                if target.provider not in self.providers:
                    raise ValueError(f"alias '{name}' uses unknown provider '{target.provider}'")
        return self

    @model_validator(mode="after")
    def every_target_has_a_price(self) -> Catalog:
        for provider in self.prices:
            if provider not in self.providers:
                raise ValueError(f"prices list unknown provider '{provider}'")
        for alias in self.aliases.values():
            for target in alias.targets:
                if target.model not in self.prices.get(target.provider, {}):
                    raise ValueError(f"no price for {target.provider}/{target.model}")
        return self

    def semantic_aliases(self) -> list[str]:
        return [name for name, alias in self.aliases.items() if alias.semantic_cache]

    def price(self, target: Target) -> ModelPrice:
        return self.prices[target.provider][target.model]


def expand_variables(text: str, environ: Mapping[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        name, default = match["name"], match["default"]
        if name in environ:
            return environ[name]
        if default is None:
            raise CatalogError(f"the environment variable {name} is not set and has no default")
        return default

    return VARIABLE.sub(replace, text)


def expand(value: Any, environ: Mapping[str, str]) -> Any:
    match value:
        case str():
            return expand_variables(value, environ)
        case dict():
            return {key: expand(item, environ) for key, item in value.items()}
        case list():
            return [expand(item, environ) for item in value]
        case _:
            return value


def load_catalog(path: Path, environ: Mapping[str, str] | None = None) -> Catalog:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise CatalogError(f"cannot read {path}: {error.strerror}") from error
    document = expand(yaml.safe_load(text), os.environ if environ is None else environ)
    try:
        return Catalog.model_validate(document)
    except ValidationError as error:
        raise CatalogError(f"{path} is invalid: {error}") from error
