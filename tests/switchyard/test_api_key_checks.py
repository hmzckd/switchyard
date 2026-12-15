import pytest
from httpx2 import AsyncClient

from tests.support.keys import ADMIN_KEY, StaticKeys, auth, key_record
from tests.support.recording import RecordingTransport

CHAT = {"model": "cloud-sim", "messages": [{"role": "user", "content": "hi"}]}
REVOKED_KEY = "sk-sy-revoked000000000000000000000000000000000"
CHAT_ONLY_KEY = "sk-sy-chatonly00000000000000000000000000000000"


@pytest.fixture
def keys() -> StaticKeys:
    return StaticKeys(
        {
            REVOKED_KEY: key_record(revoked=True),
            CHAT_ONLY_KEY: key_record(allowed_aliases=frozenset({"cloud-sim"})),
        }
    )


@pytest.mark.parametrize(
    ("headers", "message"),
    [
        ({}, "No API key provided"),
        ({"authorization": "Basic dXNlcjpwYXNz"}, "No API key provided"),
        ({"authorization": "Bearer "}, "No API key provided"),
        (auth("sk-sy-unknown"), "Incorrect API key provided"),
        (auth(REVOKED_KEY), "This API key has been revoked"),
    ],
    ids=["missing", "basic", "empty", "unknown", "revoked"],
)
async def test_a_request_without_a_valid_key_is_a_401(
    client: AsyncClient,
    upstream: RecordingTransport,
    headers: dict[str, str],
    message: str,
) -> None:
    client.headers.pop("authorization")

    response = await client.post("/v1/chat/completions", json=CHAT, headers=headers)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    error = response.json()["error"]
    assert error["code"] == "invalid_api_key"
    assert error["type"] == "invalid_request_error"
    assert error["message"].startswith(message)
    assert upstream.requests == []


async def test_the_key_is_checked_before_the_body(client: AsyncClient) -> None:
    client.headers.pop("authorization")

    response = await client.post("/v1/chat/completions", json={"model": "cloud-sim"})

    assert response.status_code == 401


@pytest.mark.parametrize("path", ["/v1/models", "/v1/embeddings"])
async def test_every_v1_endpoint_needs_a_key(client: AsyncClient, path: str) -> None:
    client.headers.pop("authorization")

    response = await client.request(
        "GET" if path == "/v1/models" else "POST", path, json={"model": "embed", "input": "a"}
    )

    assert response.status_code == 401


async def test_health_needs_no_key(client: AsyncClient) -> None:
    client.headers.pop("authorization")

    response = await client.get("/health")

    assert response.status_code == 200


async def test_a_key_cannot_use_an_alias_it_is_not_allowed(
    client: AsyncClient, upstream: RecordingTransport
) -> None:
    response = await client.post(
        "/v1/chat/completions", json={**CHAT, "model": "chat-smart"}, headers=auth(CHAT_ONLY_KEY)
    )

    assert response.status_code == 403
    error = response.json()["error"]
    assert error["code"] == "model_not_allowed"
    assert error["param"] == "model"
    assert upstream.requests == []


async def test_a_key_cannot_embed_with_an_alias_it_is_not_allowed(client: AsyncClient) -> None:
    response = await client.post(
        "/v1/embeddings", json={"model": "embed", "input": "a"}, headers=auth(CHAT_ONLY_KEY)
    )

    assert response.status_code == 403


async def test_an_allowed_alias_goes_through(client: AsyncClient) -> None:
    response = await client.post("/v1/chat/completions", json=CHAT, headers=auth(CHAT_ONLY_KEY))

    assert response.status_code == 200


async def test_the_model_list_shows_only_the_allowed_aliases(client: AsyncClient) -> None:
    response = await client.get("/v1/models", headers=auth(CHAT_ONLY_KEY))

    assert [model["id"] for model in response.json()["data"]] == ["cloud-sim"]


async def test_a_key_is_read_once_and_then_served_from_the_cache(
    client: AsyncClient, keys: StaticKeys
) -> None:
    for _ in range(3):
        await client.get("/v1/models")

    assert keys.lookups == 1


async def test_a_client_key_is_not_an_admin_key(client: AsyncClient) -> None:
    response = await client.get("/admin/keys")

    assert response.status_code == 401
    assert response.json()["error"]["message"] == "Incorrect admin key provided."


async def test_the_admin_key_is_not_a_client_key(client: AsyncClient) -> None:
    response = await client.get("/v1/models", headers=auth(ADMIN_KEY))

    assert response.status_code == 401
