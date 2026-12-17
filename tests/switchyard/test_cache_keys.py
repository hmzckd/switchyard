from typing import Any

import pytest

from switchyard.cache.answers import wants_cache
from switchyard.cache.fingerprint import fingerprint
from switchyard.routing.catalog import Catalog
from switchyard.routing.router import Route, Router
from switchyard.streaming import StreamTimeouts
from tests.support.catalog import fake_document
from tests.support.keys import EVERY_ALIAS

QUESTION: dict[str, Any] = {
    "model": "chat-smart",
    "messages": [{"role": "user", "content": "is the train late?"}],
    "temperature": 0,
}


class NamedProvider:
    def __init__(self, name: str) -> None:
        self.name = name


def route(alias: str = "chat-smart", **chat_smart: Any) -> Route:
    document = fake_document("http://fake/v1")
    document["aliases"]["chat-smart"] |= chat_smart
    catalog = Catalog.model_validate(document)
    providers: dict[str, Any] = {name: NamedProvider(name) for name in catalog.providers}
    router = Router(catalog, providers, StreamTimeouts(30, 15, 300))
    return router.route(alias, "chat", EVERY_ALIAS)


def digest(body: dict[str, Any], max_tokens: int = 64, on: Route | None = None) -> str:
    return fingerprint(on or route(), body, max_tokens)


def test_the_fingerprint_is_a_sha256_in_hex() -> None:
    value = digest(QUESTION)

    assert len(value) == 64
    assert int(value, 16) >= 0


def test_the_order_of_fields_does_not_matter() -> None:
    reordered = dict(reversed(list(QUESTION.items())))

    assert digest(reordered) == digest(QUESTION)


@pytest.mark.parametrize(
    "changes",
    [
        {"stream": True},
        {"stream_options": {"include_usage": True}},
        {"user": "station-app"},
        {"model": "another-spelling"},
        {"max_tokens": 64},
        {"max_completion_tokens": 64},
    ],
)
def test_fields_that_do_not_shape_the_answer_are_left_out(changes: dict[str, Any]) -> None:
    assert digest({**QUESTION, **changes}) == digest(QUESTION)


@pytest.mark.parametrize(
    "changes",
    [
        {"messages": [{"role": "user", "content": "is the train on time?"}]},
        {"messages": [{"role": "system", "content": "be brief"}, *QUESTION["messages"]]},
        {"top_p": 0.9},
        {"seed": 42},
        {"stop": ["."]},
        {"response_format": {"type": "json_object"}},
        {"presence_penalty": 0.5},
    ],
)
def test_every_other_field_is_part_of_the_question(changes: dict[str, Any]) -> None:
    assert digest({**QUESTION, **changes}) != digest(QUESTION)


def test_the_token_limit_the_gateway_sends_is_part_of_the_question() -> None:
    assert digest(QUESTION, max_tokens=32) != digest(QUESTION, max_tokens=64)


def test_the_alias_is_part_of_the_question() -> None:
    assert digest(QUESTION, on=route("cloud-sim")) != digest(QUESTION, on=route("chat-smart"))


def test_a_new_model_or_new_params_behind_the_alias_start_a_fresh_cache() -> None:
    before = digest(QUESTION)
    new_params = route(targets=[{"provider": "fake", "model": "sim-small", "params": {}}])
    new_model = route(targets=[{"provider": "fake", "model": "sim-large"}])

    assert digest(QUESTION, on=new_params) != before
    assert digest(QUESTION, on=new_model) != before


def test_only_the_first_target_counts() -> None:
    with_other_backup = route(
        targets=[
            {"provider": "fake", "model": "sim-small", "params": {"reasoning_effort": "none"}},
            {"provider": "fake", "model": "sim-embed"},
        ]
    )

    assert digest(QUESTION, on=with_other_backup) == digest(QUESTION)


@pytest.mark.parametrize(
    ("headers", "body", "expected"),
    [
        ({}, {"temperature": 0}, True),
        ({}, {"temperature": 0.0}, True),
        ({}, {"temperature": 0, "tools": []}, True),
        ({}, {}, False),
        ({}, {"temperature": 0.2}, False),
        ({}, {"temperature": 0, "tools": [{"type": "function"}]}, False),
        ({}, {"temperature": 0, "functions": [{"name": "timetable"}]}, False),
        ({}, {"temperature": 0, "logprobs": True}, False),
        ({}, {"temperature": 0, "logprobs": False}, True),
        ({"x-switchyard-cache": "no-store"}, {"temperature": 0}, False),
        ({"x-switchyard-cache": "No-Store"}, {"temperature": 0}, False),
        ({"x-switchyard-cache": "please"}, {"temperature": 0}, True),
    ],
)
def test_which_requests_may_use_the_cache(
    headers: dict[str, str], body: dict[str, Any], expected: bool
) -> None:
    assert wants_cache(headers, body) is expected
