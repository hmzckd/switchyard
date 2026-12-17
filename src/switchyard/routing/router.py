import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace
from typing import Any

from switchyard.errors import invalid_request, model_not_allowed, model_not_found
from switchyard.openai.schemas import ChatCompletionRequest, EmbeddingRequest
from switchyard.providers.base import Provider
from switchyard.routing.breaker import Breaker
from switchyard.routing.catalog import Catalog, Kind, ModelPrice, ProviderConfig, Target
from switchyard.streaming import StreamTimeouts

WHERE_TO_USE = {
    "chat": "a chat model; use /v1/chat/completions",
    "embedding": "an embedding model; use /v1/embeddings",
}


def label(target: Target) -> str:
    return f"{target.provider}/{target.model}"


@dataclass(frozen=True)
class Candidate:
    target: Target
    provider: Provider
    timeouts: StreamTimeouts
    price: ModelPrice
    breaker: Breaker

    @property
    def label(self) -> str:
        return label(self.target)

    def headers(self) -> dict[str, str]:
        return {
            "x-switchyard-provider": self.provider.name,
            "x-switchyard-model": self.target.model,
        }


@dataclass(frozen=True)
class Route:
    alias: str
    max_tokens: int
    candidates: tuple[Candidate, ...]

    def chat_body(self, request: ChatCompletionRequest, candidate: Candidate) -> dict[str, Any]:
        body = {**candidate.target.params, **request.upstream_body()}
        body.pop("max_completion_tokens", None)
        body["model"] = candidate.target.model
        body["max_tokens"] = self.allowed_tokens(request)
        if request.stream:
            body["stream_options"] = {**(body.get("stream_options") or {}), "include_usage": True}
        return body

    def embedding_body(self, request: EmbeddingRequest, candidate: Candidate) -> dict[str, Any]:
        return {
            **candidate.target.params,
            **request.upstream_body(),
            "model": candidate.target.model,
        }

    def allowed_tokens(self, request: ChatCompletionRequest) -> int:
        if request.max_completion_tokens is not None:
            param, requested = "max_completion_tokens", request.max_completion_tokens
        elif request.max_tokens is not None:
            param, requested = "max_tokens", request.max_tokens
        else:
            return self.max_tokens
        if requested > self.max_tokens:
            raise invalid_request(
                f"{param} is {requested}, but the model '{self.alias}' allows at most "
                f"{self.max_tokens}.",
                param,
            )
        return requested


def provider_timeouts(config: ProviderConfig, defaults: StreamTimeouts) -> StreamTimeouts:
    if config.first_token_timeout_seconds is None:
        return defaults
    return replace(defaults, first_token=config.first_token_timeout_seconds)


class Router:
    def __init__(
        self,
        catalog: Catalog,
        providers: Mapping[str, Provider],
        defaults: StreamTimeouts,
        breaker_failures: int = 5,
        breaker_open_seconds: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.catalog = catalog
        self.providers = providers
        self.timeouts = {
            name: provider_timeouts(config, defaults) for name, config in catalog.providers.items()
        }
        self.breakers = {
            label(target): Breaker(label(target), breaker_failures, breaker_open_seconds, clock)
            for alias in catalog.aliases.values()
            for target in alias.targets
        }
        self.created = int(time.time())

    def aliases(self, allowed: Collection[str] | None = None) -> list[str]:
        return [name for name in self.catalog.aliases if allowed is None or name in allowed]

    def candidate(self, target: Target) -> Candidate:
        return Candidate(
            target=target,
            provider=self.providers[target.provider],
            timeouts=self.timeouts[target.provider],
            price=self.catalog.price(target),
            breaker=self.breakers[label(target)],
        )

    def route(self, name: str, kind: Kind, allowed: Collection[str]) -> Route:
        alias = self.catalog.aliases.get(name)
        if alias is None:
            raise model_not_found(name)
        if name not in allowed:
            raise model_not_allowed(name)
        if alias.kind != kind:
            raise invalid_request(f"The model '{name}' is {WHERE_TO_USE[alias.kind]}.", "model")
        return Route(
            alias=name,
            max_tokens=alias.max_tokens,
            candidates=tuple(self.candidate(target) for target in alias.targets),
        )
