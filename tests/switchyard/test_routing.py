from typing import Any

import pytest

from switchyard.errors import GatewayError
from switchyard.openai.schemas import ChatCompletionRequest, EmbeddingRequest
from switchyard.routing.router import Router
from switchyard.streaming import StreamTimeouts
from tests.support.catalog import fake_catalog

DEFAULTS = StreamTimeouts(first_token=30, idle=15, total=300)
ALL = {"cloud-sim", "chat-smart", "faq", "broken", "embed"}


class NamedProvider:
    def __init__(self, name: str) -> None:
        self.name = name


def router(**fake_provider: Any) -> Router:
    catalog = fake_catalog(**fake_provider)
    providers: dict[str, Any] = {name: NamedProvider(name) for name in catalog.providers}
    return Router(catalog, providers, DEFAULTS)


def chat_body(**fields: Any) -> dict[str, Any]:
    route = router().route("chat-smart", "chat", ALL)
    return route.chat_body(chat(**fields), route.candidates[0])


def chat(**fields: Any) -> ChatCompletionRequest:
    return ChatCompletionRequest.model_validate(
        {"model": "chat-smart", "messages": [{"role": "user", "content": "hi"}], **fields}
    )


def test_an_alias_resolves_to_its_targets_in_order() -> None:
    route = router().route("chat-smart", "chat", ALL)

    assert route.alias == "chat-smart"
    assert [c.label for c in route.candidates] == ["fake/sim-small", "fake/sim-large"]
    assert route.candidates[0].provider.name == "fake"


def test_aliases_that_share_a_target_share_its_breaker() -> None:
    routes = router()

    smart = routes.route("chat-smart", "chat", ALL)
    cloud = routes.route("cloud-sim", "chat", ALL)

    assert smart.candidates[1].breaker is cloud.candidates[0].breaker
    assert smart.candidates[0].breaker is not smart.candidates[1].breaker


def test_lists_every_alias() -> None:
    assert router().aliases() == ["cloud-sim", "chat-smart", "faq", "broken", "embed"]


def test_lists_only_the_allowed_aliases_in_catalog_order() -> None:
    assert router().aliases({"embed", "cloud-sim"}) == ["cloud-sim", "embed"]


def test_an_alias_the_key_may_not_use_is_a_403() -> None:
    with pytest.raises(GatewayError) as caught:
        router().route("chat-smart", "chat", {"cloud-sim"})

    assert caught.value.status == 403
    assert caught.value.code == "model_not_allowed"


def test_an_unknown_alias_is_a_404_even_when_nothing_is_allowed() -> None:
    with pytest.raises(GatewayError) as caught:
        router().route("gpt-9", "chat", set())

    assert caught.value.status == 404


def test_an_unknown_alias_is_a_404() -> None:
    with pytest.raises(GatewayError) as caught:
        router().route("gpt-9", "chat", ALL)

    assert caught.value.status == 404
    assert caught.value.code == "model_not_found"
    assert caught.value.param == "model"


@pytest.mark.parametrize(("name", "kind"), [("embed", "chat"), ("chat-smart", "embedding")])
def test_an_alias_of_the_other_kind_is_a_400(name: str, kind: Any) -> None:
    with pytest.raises(GatewayError) as caught:
        router().route(name, kind, ALL)

    assert caught.value.status == 400
    assert caught.value.param == "model"


def test_the_body_names_the_real_model_and_adds_the_target_defaults() -> None:
    body = chat_body(temperature=0.5)

    assert body["model"] == "sim-small"
    assert body["reasoning_effort"] == "none"
    assert body["temperature"] == 0.5


def test_the_client_can_override_a_target_default() -> None:
    body = chat_body(reasoning_effort="low")

    assert body["reasoning_effort"] == "low"


def test_max_tokens_defaults_to_the_alias_cap() -> None:
    body = chat_body()

    assert body["max_tokens"] == 64


def test_a_smaller_max_tokens_is_kept() -> None:
    body = chat_body(max_tokens=10)

    assert body["max_tokens"] == 10


def test_max_completion_tokens_is_sent_as_max_tokens() -> None:
    body = chat_body(max_completion_tokens=10)

    assert body["max_tokens"] == 10
    assert "max_completion_tokens" not in body


@pytest.mark.parametrize("param", ["max_tokens", "max_completion_tokens"])
def test_asking_for_more_than_the_cap_is_a_400(param: str) -> None:
    with pytest.raises(GatewayError) as caught:
        chat_body(**{param: 65})

    assert caught.value.status == 400
    assert caught.value.param == param
    assert "64" in caught.value.message


def test_a_stream_always_asks_the_provider_for_usage() -> None:
    body = chat_body(stream=True, stream_options={"include_usage": False})

    assert body["stream_options"] == {"include_usage": True}


def test_the_embedding_body_names_the_real_model() -> None:
    request = EmbeddingRequest(model="embed", input=["a", "b"])

    route = router().route("embed", "embedding", ALL)

    body = route.embedding_body(request, route.candidates[0])

    assert body == {"model": "sim-embed", "input": ["a", "b"]}


def test_a_provider_can_wait_longer_for_the_first_token() -> None:
    assert router().route("chat-smart", "chat", ALL).candidates[0].timeouts == DEFAULTS

    slow = router(first_token_timeout_seconds=180).route("chat-smart", "chat", ALL)

    assert slow.candidates[0].timeouts == StreamTimeouts(first_token=180, idle=15, total=300)
