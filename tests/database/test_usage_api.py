from typing import Any

from httpx2 import AsyncClient

from tests.support.keys import ADMIN_KEY, auth
from tests.support.polling import eventually

ADMIN = auth(ADMIN_KEY)


async def new_key(client: AsyncClient, *aliases: str) -> dict[str, Any]:
    response = await client.post(
        "/admin/keys", json={"name": "team", "allowed_aliases": list(aliases)}, headers=ADMIN
    )
    created: dict[str, Any] = response.json()
    return created


async def usage(client: AsyncClient, **params: str) -> dict[str, Any]:
    response = await client.get("/admin/usage", params=params, headers=ADMIN)
    assert response.status_code == 200, response.text
    report: dict[str, Any] = response.json()
    return report


async def test_requests_through_the_gateway_show_up_in_the_report(client: AsyncClient) -> None:
    key = await new_key(client, "cloud-sim", "chat-smart", "embed")
    headers = auth(key["key"])
    message = [{"role": "user", "content": "hello"}]
    chat = await client.post(
        "/v1/chat/completions", json={"model": "cloud-sim", "messages": message}, headers=headers
    )
    await client.post(
        "/v1/chat/completions", json={"model": "chat-smart", "messages": message}, headers=headers
    )
    await client.post("/v1/embeddings", json={"model": "embed", "input": "hello"}, headers=headers)

    async def all_written() -> bool:
        requests: int = (await usage(client))["total"]["requests"]
        return requests == 3

    await eventually(all_written)
    report = await usage(client, group_by="model", key_id=key["id"])

    tokens = chat.json()["usage"]
    expected_cost = tokens["prompt_tokens"] * 1 + tokens["completion_tokens"] * 5
    lines = {line["group"]: line for line in report["data"]}
    assert set(lines) == {"fake/sim-large", "fake/sim-small", "fake/sim-embed"}
    assert lines["fake/sim-large"]["cost_usd"] == f"{expected_cost / 1_000_000:.6f}"
    assert lines["fake/sim-small"]["cost_usd"] == "0.000000"
    assert lines["fake/sim-small"]["reference_cost_usd"] != "0.000000"
    assert report["total"]["group"] == "total"
    assert report["total"]["requests"] == 3
    assert report["total"]["fallbacks"] == 0
    assert report["total"]["cache_hits"] == 0
    assert report["total"]["saved_usd"] == "0.000000"


async def test_a_cache_hit_shows_up_with_the_cost_it_saved(client: AsyncClient) -> None:
    key = await new_key(client, "cloud-sim")
    question = {
        "model": "cloud-sim",
        "messages": [{"role": "user", "content": "hello"}],
        "temperature": 0,
    }
    miss = await client.post("/v1/chat/completions", json=question, headers=auth(key["key"]))
    hit = await client.post("/v1/chat/completions", json=question, headers=auth(key["key"]))

    async def both_written() -> bool:
        requests: int = (await usage(client))["total"]["requests"]
        return requests == 2

    await eventually(both_written)
    total = (await usage(client))["total"]

    tokens = miss.json()["usage"]
    cost = tokens["prompt_tokens"] * 1 + tokens["completion_tokens"] * 5
    assert hit.headers["x-switchyard-cache"] == "hit"
    assert total["cache_hits"] == 1
    assert total["cost_usd"] == f"{cost / 1_000_000:.6f}"
    assert total["saved_usd"] == f"{cost / 1_000_000:.6f}"
    assert total["prompt_tokens"] == tokens["prompt_tokens"]


async def test_the_report_needs_the_admin_key(client: AsyncClient) -> None:
    response = await client.get("/admin/usage", headers=auth("sk-sy-not-an-admin"))

    assert response.status_code == 401


async def test_an_empty_range_is_refused(client: AsyncClient) -> None:
    response = await client.get(
        "/admin/usage",
        params={"from": "2026-12-16", "to": "2026-12-15"},
        headers=ADMIN,
    )

    assert response.status_code == 400
    assert response.json()["error"]["param"] == "from"


async def test_an_unknown_grouping_is_refused(client: AsyncClient) -> None:
    response = await client.get("/admin/usage", params={"group_by": "week"}, headers=ADMIN)

    assert response.status_code == 400


async def test_without_usage_the_report_is_empty_with_a_zero_total(client: AsyncClient) -> None:
    report = await usage(client)

    assert report["data"] == []
    assert report["total"]["requests"] == 0
    assert report["total"]["cost_usd"] == "0.000000"
