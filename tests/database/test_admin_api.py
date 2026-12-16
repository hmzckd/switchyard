import asyncio
import uuid
from typing import Any

from httpx2 import ASGITransport, AsyncClient

from switchyard.app import create_app
from tests.support.catalog import fake_catalog
from tests.support.keys import ADMIN_KEY, auth, make_settings
from tests.support.limits import MemoryLimiter
from tests.support.recording import RecordingTransport

ADMIN = auth(ADMIN_KEY)
CHAT = {"model": "cloud-sim", "messages": [{"role": "user", "content": "hi"}]}


async def create_key(client: AsyncClient, **fields: Any) -> dict[str, Any]:
    body = {"name": "mobile app", "allowed_aliases": ["cloud-sim"], **fields}
    response = await client.post("/admin/keys", json=body, headers=ADMIN)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


async def test_the_admin_api_needs_the_admin_key(client: AsyncClient) -> None:
    response = await client.get("/admin/keys", headers=auth("wrong-admin-key-0123456789"))

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_api_key"


async def test_a_new_key_is_shown_once_with_its_defaults(client: AsyncClient) -> None:
    created = await create_key(client, allowed_aliases=["embed", "cloud-sim", "embed"])

    assert created["key"].startswith("sk-sy-")
    assert created["key_prefix"] == created["key"][:10]
    assert created["allowed_aliases"] == ["cloud-sim", "embed"]
    assert created["rpm_limit"] == 60
    assert created["daily_token_limit"] == 200_000
    assert created["max_concurrent_streams"] == 4
    assert created["revoked_at"] is None

    listed = (await client.get("/admin/keys", headers=ADMIN)).json()["data"]
    assert [item["id"] for item in listed] == [created["id"]]
    assert "key" not in listed[0]
    assert "key_hash" not in listed[0]


async def test_a_new_key_works_right_away(client: AsyncClient) -> None:
    created = await create_key(client)

    chat = await client.post("/v1/chat/completions", json=CHAT, headers=auth(created["key"]))
    models = await client.get("/v1/models", headers=auth(created["key"]))

    assert chat.status_code == 200
    assert [model["id"] for model in models.json()["data"]] == ["cloud-sim"]


async def test_an_unknown_alias_is_refused_and_nothing_is_stored(client: AsyncClient) -> None:
    response = await client.post(
        "/admin/keys",
        json={"name": "typo", "allowed_aliases": ["cloud-sim", "chat-fats"]},
        headers=ADMIN,
    )

    assert response.status_code == 400
    error = response.json()["error"]
    assert error["param"] == "allowed_aliases"
    assert "chat-fats" in error["message"]
    assert (await client.get("/admin/keys", headers=ADMIN)).json()["data"] == []


async def test_a_key_needs_at_least_one_alias(client: AsyncClient) -> None:
    response = await client.post(
        "/admin/keys", json={"name": "empty", "allowed_aliases": []}, headers=ADMIN
    )

    assert response.status_code == 400
    assert response.json()["error"]["param"] == "allowed_aliases"


async def test_changing_the_aliases_takes_effect_at_once(client: AsyncClient) -> None:
    created = await create_key(client)
    assert (
        await client.post("/v1/chat/completions", json=CHAT, headers=auth(created["key"]))
    ).status_code == 200

    response = await client.patch(
        f"/admin/keys/{created['id']}", json={"allowed_aliases": ["embed"]}, headers=ADMIN
    )

    assert response.status_code == 200
    assert response.json()["allowed_aliases"] == ["embed"]
    assert response.json()["name"] == "mobile app"
    after = await client.post("/v1/chat/completions", json=CHAT, headers=auth(created["key"]))
    assert after.status_code == 403


async def test_a_revoked_key_stops_working_at_once(client: AsyncClient) -> None:
    created = await create_key(client)
    assert (await client.get("/v1/models", headers=auth(created["key"]))).status_code == 200

    response = await client.post(f"/admin/keys/{created['id']}/revoke", headers=ADMIN)

    assert response.status_code == 200
    assert response.json()["revoked_at"] is not None
    after = await client.get("/v1/models", headers=auth(created["key"]))
    assert after.status_code == 401
    assert after.json()["error"]["message"] == "This API key has been revoked."


async def test_another_gateway_notices_a_revoke_after_its_cache_expires(
    database_url: str, client: AsyncClient, upstream: RecordingTransport
) -> None:
    other = create_app(
        make_settings(database_url=database_url, key_cache_seconds=0.3),
        catalog=fake_catalog(),
        upstream_transport=upstream,
        limiter=MemoryLimiter(),
    )
    created = await create_key(client)
    headers = auth(created["key"])
    async with (
        other.router.lifespan_context(other),
        AsyncClient(transport=ASGITransport(app=other), base_url="http://other") as second,
    ):
        assert (await second.get("/v1/models", headers=headers)).status_code == 200

        await client.post(f"/admin/keys/{created['id']}/revoke", headers=ADMIN)

        assert (await second.get("/v1/models", headers=headers)).status_code == 200
        await asyncio.sleep(0.35)
        assert (await second.get("/v1/models", headers=headers)).status_code == 401


async def test_an_unknown_key_id_is_a_404(client: AsyncClient) -> None:
    missing = uuid.uuid7()

    patch = await client.patch(f"/admin/keys/{missing}", json={"rpm_limit": 5}, headers=ADMIN)
    revoke = await client.post(f"/admin/keys/{missing}/revoke", headers=ADMIN)

    assert patch.status_code == 404
    assert revoke.status_code == 404
    assert patch.json()["error"]["code"] == "not_found"


async def test_an_empty_patch_changes_nothing(client: AsyncClient) -> None:
    created = await create_key(client)

    response = await client.patch(f"/admin/keys/{created['id']}", json={}, headers=ADMIN)

    assert response.status_code == 200
    assert response.json()["rpm_limit"] == created["rpm_limit"]


async def test_unknown_fields_are_refused(client: AsyncClient) -> None:
    response = await client.post(
        "/admin/keys",
        json={"name": "x", "allowed_aliases": ["cloud-sim"], "key_hash": "0" * 64},
        headers=ADMIN,
    )

    assert response.status_code == 400
